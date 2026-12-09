"""해외(MKU) 지정가 경로 실서버 확인 — 엔진을 그대로 써서 「지정가 → 대기 → 취소 → 최종 수량 확인」을 본다.

국내 장이 닫힌 시간에도 돌 수 있게 해외 다리 하나만 쓴다. 지정가 데모(demo_leadlag --limit)의 첫 다리와 같은 경로.

  ① 먼 지정가 1회: 내 쪽 1호가에서 20틱 떨어진 가격 → 체결될 수 없음 → 대기 끝에 엔진이 취소하고
     취소 통보(O1)로 최종 「취소」를 확인해야 함 (CANCELED · 노출 없음)
  ② 1호가 지정가 N회: 매수·매도 번갈아 내 쪽 1호가에 줄 서기 → wait 초 기다림
     체결되면 바로 시장가 반대 주문으로 정리(잔고 0 복귀), 안 체결되면 취소 확인
  시작·끝 잔고가 0이어야 함(엔진 전용 계좌). 시작 잔고가 0이 아니면 실행 거부.

    # week08/trading_engine 에서, 해외 모의 키 2개만 이 터미널에
    python -m tools.limit_probe_overseas --rounds 4 --wait 30

결과: results/limit_probe_<시각>/ events.jsonl · engine_state.json · api_calls.jsonl · summary.json · summary.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.executor import Executor, Leg, TradeIntent  # noqa: E402
from engine.journal import KST, Journal, scrub  # noqa: E402
from shared.contract import ENV_NH_DEMO, Order, Rules  # noqa: E402
from tools.check_demo_products import DEMO_URL, OvsQuote  # noqa: E402
from tools.demo_leadlag import MKU_EXCH, MKU_SYM, MKU_TICK, book, passive_price  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=4, help="1호가 지정가 시도 횟수")
    ap.add_argument("--wait", type=float, default=30.0, help="지정가 체결 대기(초)")
    ap.add_argument("--far-ticks", type=int, default=20, help="먼 지정가가 1호가에서 떨어진 틱 수")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "results"))
    a = ap.parse_args()

    key, secret = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
    if not (key and secret):
        raise SystemExit("해외 모의 키를 이 터미널에서 설정하세요 (NH_OVS_APP_KEY / NH_OVS_APP_SECRET).")
    calls: list[dict] = []
    ovs = OvsQuote(DEMO_URL, key, secret, env=ENV_NH_DEMO, call_log=calls.append)
    run_id = "limit_probe_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    out = Path(a.out)
    journal = Journal(out, run_id, ENV_NH_DEMO)
    folder = out / run_id
    ex = Executor({"overseas": ovs}, journal, Rules(dedicated_account=True))
    summary: dict[str, Any] = {"run_id": run_id, "env": ENV_NH_DEMO, "symbol": MKU_SYM, "params": vars(a) | {"out": None},
                               "attempts": []}

    def quote() -> dict[str, Any]:
        return book(ovs._read("price", {"Iccurs1": [{"iccurs1_exch_cd": MKU_EXCH, "iccurs1_sym": MKU_SYM}]}))

    def attempt(kind: str, side: str, price: float, q: dict[str, Any], n: int) -> dict[str, Any]:
        tid = f"{run_id}-{kind}{n}"
        res = ex.execute(TradeIntent(tid, [Leg("mku", Order("overseas", MKU_SYM, side, 1, "LMT", price), a.wait)],
                                     f"지정가 확인({kind})"))
        m = res.legs[0] if res.legs else None
        rec = {"kind": kind, "side": side, "price": price, "bid": q["bid"], "ask": q["ask"],
               "trade_state": res.state.value, "mku_state": m.state.value if m else "–",
               "confirm": m.confirm if m else "", "filled": m.filled if m else 0, "message": m.message if m else res.message,
               "wait_ms": round((m.done_ts - m.sent_ts).total_seconds() * 1000) if m and m.done_ts else None}
        print(f"[{kind} {n}] {side} 지정가 {price} (1호가 {q['bid']}/{q['ask']}) → {rec['mku_state']} · "
              f"{rec['wait_ms']}ms · 확인 {rec['confirm'] or '–'} · {rec['message']}")
        if m and m.filled and not ex.blocked:            # 체결됐으면 바로 시장가로 정리
            back = "SELL" if side == "BUY" else "BUY"
            fl = ex.execute(TradeIntent(f"{tid}-flat", [Leg("flat", Order("overseas", MKU_SYM, back, m.filled))], "정리"))
            rec["flatten"] = fl.state.value
            print(f"   └ 정리(시장가 {back} {m.filled}) → {fl.state.value}")
        summary["attempts"].append(rec)
        return rec

    try:
        ws = ovs.wait_ws(15)
        bal = ovs.balance().get(MKU_SYM, 0)
        summary.update(ws_o1=ws, balance_before=bal)
        print(f"[연결] 실시간 통보 {ws} · 시작 잔고 {MKU_SYM} {bal}")
        if bal:
            summary["aborted"] = f"시작 잔고가 0이 아님({bal})"
            print(f"[중단] {summary['aborted']}")
            return 1
        ex.sync_from_balance()
        q = quote()
        if q["bid"] is None:
            summary["aborted"] = f"MKU 호가 없음(장 시간 확인) {q}"
            print(f"[중단] {summary['aborted']}")
            return 1
        print(f"[계획] 먼 지정가 1회({a.far_ticks}틱) + 1호가 지정가 {a.rounds}회 · 대기 {a.wait:g}초 · 1계약 · 현재 호가 {q['bid']}/{q['ask']}")
        if not a.yes and input("해외 모의계좌에 지정가 주문을 보냅니다. 진행하려면 yes 입력: ").strip() != "yes":
            summary["aborted"] = "사용자 취소"
            return 1

        attempt("far", "BUY", round(q["bid"] - a.far_ticks * MKU_TICK, 4), q, 1)
        for i in range(1, a.rounds + 1):
            if ex.blocked:
                print(f"[중단] 엔진이 신규 주문을 막았습니다: {ex.blocked}")
                break
            q = quote()
            side = "BUY" if i % 2 else "SELL"
            p = passive_price(side, q["bid"], q["ask"])
            if p is None:
                print(f"[건너뜀] 호가 없음 {q}")
                continue
            attempt("join", side, p, q, i)
            time.sleep(1)
        return 0
    finally:
        time.sleep(2)
        try:
            summary["balance_after"] = ovs.balance().get(MKU_SYM, 0)
        except Exception as exc:
            summary["balance_after_error"] = str(exc)[:200]
        summary["engine_blocked"] = ex.blocked
        ovs.close()
        journal.close()
        (folder / "api_calls.jsonl").write_text("".join(json.dumps(scrub(c), ensure_ascii=False) + "\n" for c in calls),
                                               encoding="utf-8")
        (folder / "summary.json").write_text(json.dumps(scrub(summary), ensure_ascii=False, indent=2, default=str),
                                             encoding="utf-8")
        md = [f"# {run_id} · 해외(MKU) 지정가 경로 확인", "",
              f"- 시작 잔고 {summary.get('balance_before', '–')} · 끝 잔고 {summary.get('balance_after', '–')} · "
              f"엔진 차단 {summary.get('engine_blocked') or '없음'}", "",
              "| 종류 | 방향 | 지정가 | 1호가(매수/매도) | MKU 결과 | 확인 | 대기(ms) | 거래 상태 | 정리 |",
              "|---|---|---|---|---|---|---|---|---|"]
        for r in summary["attempts"]:
            md.append(f"| {r['kind']} | {r['side']} | {r['price']} | {r['bid']} / {r['ask']} | {r['mku_state']} | "
                      f"{r['confirm'] or '–'} | {r['wait_ms']} | {r['trade_state']} | {r.get('flatten', '–')} |")
        (folder / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        print("\n".join(md))
        print(f"결과: {folder}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Ctrl+C 로 멈춤 — 요약은 저장됨")
        raise SystemExit(130)
