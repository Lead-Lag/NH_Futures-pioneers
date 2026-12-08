"""새 실행 엔진을 실제 NH 모의서버(국내·해외 모의계좌)에 붙여 진입 → 청산 왕복을 한 번 실행한다.

시험 서버(run_lab_case.py)와 같은 엔진·같은 연결 코드를 쓰고, 바뀌는 것은 주소와 키뿐이다.
모의서버 주소(apidemo)로 고정되어 실전 서버에는 접속하지 않는다.

    # week07/trading_engine 에서. 키는 이 터미널의 환경변수로만(파일에 쓰지 않음)
    $env:NH_APP_KEY="국내 모의 APP Key";  $env:NH_APP_SECRET="국내 모의 APP Secret"
    $env:NH_OVS_APP_KEY="해외 모의 APP Key"; $env:NH_OVS_APP_SECRET="해외 모의 APP Secret"   # 해외 다리가 있을 때만

    python -m tools.run_live --check                                   # 주문 없이 접속·잔고·통보 연결만 확인
    python -m tools.run_live                                           # 국내 2다리(하이닉스 매도 1 → 삼성 매수 1) 왕복
    python -m tools.run_live --legs "domestic:A506C000:SELL:1,domestic:A116C000:BUY:1,overseas:SFCZ26:BUY:1"
    python -m tools.run_live --flatten                                 # 비상용: --legs 종목의 잔고를 시장가로 0으로

다리 형식: 계좌:종목코드:BUY|SELL:수량[:지정가]  (앞에 쓴 다리부터 전송 — 거래가 얇은 다리를 앞에)
    지정가를 시장과 먼 값으로 주면 「미체결 → 8초 뒤 취소 → 최종 수량 확인」 경로를,
    거래소가 받지 않는 값(예: 1)으로 주면 「거부 → 앞 다리 되돌리기」 경로를 실제 서버에서 확인할 수 있다.
결과: results/live_<시각>/ events.jsonl · engine_state.json · api_calls.jsonl · summary.json (계좌·사용자 정보는 기록 안 함)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.executor import Executor, Leg, TradeIntent  # noqa: E402
from engine.journal import KST, Journal, scrub  # noqa: E402
from engine.nh_domestic import NHDomesticConnection  # noqa: E402
from engine.nh_overseas import NHOverseasConnection  # noqa: E402
from shared.contract import ENV_NH_DEMO, Order, Rules, TradeState  # noqa: E402

DEMO_URL = "https://apidemo.futures.co.kr"          # NH 모의서버. 실전 주소로는 바꿀 수 없게 고정
DEFAULT_LEGS = "domestic:A506C000:SELL:1,domestic:A116C000:BUY:1"
KEYS = {"domestic": ("NH_APP_KEY", "NH_APP_SECRET"), "overseas": ("NH_OVS_APP_KEY", "NH_OVS_APP_SECRET")}
MAX_QTY = 2                                         # 모의 시험용 안전 한도


def parse_legs(text: str) -> list[Leg]:
    """계좌:종목:BUY|SELL:수량[:지정가]. 지정가를 쓰면 지정가 주문(안 쓰면 시장가)."""
    legs = []
    for i, part in enumerate(x.strip() for x in text.split(",") if x.strip()):
        fields = [p.strip() for p in part.split(":")]
        if len(fields) not in (4, 5):
            raise SystemExit(f"다리 형식 오류: {part}  (계좌:종목:BUY|SELL:수량[:지정가])")
        acct, sym, side, qty = fields[:4]
        side, q = side.upper(), int(qty)
        price = float(fields[4]) if len(fields) == 5 else None
        if acct not in KEYS or side not in ("BUY", "SELL") or not 1 <= q <= MAX_QTY or (price is not None and price <= 0):
            raise SystemExit(f"다리 형식 오류: {part}  (계좌 domestic|overseas, BUY|SELL, 수량 1~{MAX_QTY}, 지정가 > 0)")
        legs.append(Leg(f"{acct[:3]}{i + 1}_{sym}",
                        Order(acct, sym, side, q, type="LMT" if price else "MKT", price=price)))
    return legs


def make_conns(accounts: set[str], calls: list[dict]) -> dict:
    conns = {}
    for a in sorted(accounts):
        k, s = (os.getenv(n, "") for n in KEYS[a])
        if not k or not s:
            raise SystemExit(f"{a} 키가 없습니다. 이 터미널에서 ${KEYS[a][0]} / ${KEYS[a][1]} 를 설정하세요.")
        cls = NHDomesticConnection if a == "domestic" else NHOverseasConnection
        conns[a] = cls(DEMO_URL, k, s, env=ENV_NH_DEMO, call_log=calls.append)
    return conns


def balances(conns: dict, symbols: dict[str, set[str]]) -> dict[str, dict[str, int]]:
    out = {}
    for a, c in conns.items():
        b = c.balance()
        out[a] = {s: b.get(s, 0) for s in sorted(symbols[a])}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--legs", default=DEFAULT_LEGS)
    ap.add_argument("--check", action="store_true", help="주문 없이 접속·잔고·통보 연결만 확인")
    ap.add_argument("--flatten", action="store_true", help="비상용: --legs 종목 잔고를 시장가로 정리")
    ap.add_argument("--hold-s", type=float, default=5.0, help="진입 체결 후 청산까지 기다릴 초")
    ap.add_argument("--yes", action="store_true", help="확인 질문 생략")
    ap.add_argument("--shared-account", action="store_true",
                    help="공용 계좌로 보고 실행(주문을 특정 못 하면 멈춤). 기본은 엔진 전용 계좌 — 시작 잔고 0 확인이 그 점검")
    ap.add_argument("--out", default=str(ROOT / "results"))
    a = ap.parse_args()

    legs = parse_legs(a.legs)
    accounts = {l.order.account for l in legs}
    symbols = {acct: {l.order.symbol for l in legs if l.order.account == acct} for acct in accounts}
    calls: list[dict] = []
    conns = make_conns(accounts, calls)
    run_id = "live_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    out = Path(a.out)
    journal = Journal(out, run_id, ENV_NH_DEMO)
    # 모의계좌는 이 엔진만 주문한다(엔진 전용 계좌). 시작 잔고가 0이 아니면 아래에서 실행을 거부해 이 조건을 점검한다.
    ex = Executor(conns, journal, Rules(dedicated_account=not a.shared_account))   # 엔진이 여기서 O1 통보를 구독한다
    ws = {acct: c.wait_ws(15) for acct, c in conns.items()}
    before = balances(conns, symbols)
    print(f"[연결] 모의서버 {DEMO_URL} · 실시간 통보 {ws} · 시작 잔고 {before}")

    summary: dict = {"run_id": run_id, "env": ENV_NH_DEMO, "legs": a.legs, "ws_o1": ws, "balance_before": before,
                     "account_mode": "shared" if a.shared_account else "dedicated"}
    try:
        if a.check:
            summary["mode"] = "check"
            print("[확인] 주문 없이 끝냅니다.")
            return 0

        if a.flatten:
            summary["mode"] = "flatten"
            todo = [(acct, s, q) for acct, d in before.items() for s, q in d.items() if q]
            if not todo:
                print("[정리] 정리할 잔고가 없습니다.")
                return 0
            print(f"[정리] 시장가로 0 만들 잔고: {todo}")
            if not a.yes and input("진행하려면 yes 입력: ").strip() != "yes":
                return 1
            for acct, s, q in todo:
                pr = conns[acct].place(Order(acct, s, "SELL" if q > 0 else "BUY", abs(q)), 2.5)
                print(f"  {acct} {s} {'매도' if q > 0 else '매수'} {abs(q)} → {pr.status.value} {pr.order_id}")
            time.sleep(3)
            summary["balance_after"] = balances(conns, symbols)
            print(f"[정리] 끝 잔고 {summary['balance_after']}")
            return 0

        summary["mode"] = "round_trip"
        dirty = {acct: {s: q for s, q in d.items() if q} for acct, d in before.items() if any(d.values())}
        if dirty:
            print(f"[중단] 시험 종목에 이미 잔고가 있습니다 {dirty} — 먼저 --flatten 으로 정리하세요.")
            summary["aborted"] = f"시작 잔고가 0이 아님 {dirty}"
            return 1
        now = datetime.now(KST).time()
        if "domestic" in accounts and not (now.hour * 60 + now.minute) in range(8 * 60 + 45, 15 * 60 + 40):
            print("[주의] 국내 주간장(08:45~15:45) 밖입니다. 주문이 거부될 수 있습니다.")
        plan = " → ".join(f"{l.order.account} {l.order.symbol} {l.order.side} {l.order.qty}"
                          + (f" 지정가 {l.order.price:g}" if l.order.type == "LMT" else "") for l in legs)
        print(f"[계획] 진입: {plan}\n        체결 확인 뒤 {a.hold_s:.0f}초 기다렸다가 반대로 청산(나중 다리부터)")
        if not a.yes and input("모의계좌에 주문을 보냅니다. 진행하려면 yes 입력: ").strip() != "yes":
            summary["aborted"] = "사용자 취소"
            return 1

        entry = ex.execute(TradeIntent(f"{run_id}-entry", legs, "진입"))
        trades = [entry]
        print(f"[진입] {entry.state.value} · 한쪽 노출 {entry.one_leg_ms if entry.one_leg_ms is not None else '–'}ms · {entry.message}")
        if entry.state == TradeState.COMPLETE:
            time.sleep(a.hold_s)
            back = [Leg(f"exit_{l.name}", Order(l.order.account, l.order.symbol,
                                               "BUY" if l.order.side == "SELL" else "SELL", l.order.qty))
                    for l in reversed(legs)]
            exit_ = ex.execute(TradeIntent(f"{run_id}-exit", back, "청산"))
            trades.append(exit_)
            print(f"[청산] {exit_.state.value} · 한쪽 노출 {exit_.one_leg_ms if exit_.one_leg_ms is not None else '–'}ms · {exit_.message}")
        time.sleep(2)
        after = balances(conns, symbols)
        flat = all(q == 0 for d in after.values() for q in d.values())
        print(f"[끝] 끝 잔고 {after} → {'모두 0' if flat else '잔고 남음 — --flatten 으로 정리하세요'}")
        summary.update(
            balance_after=after, flat_after=flat, engine_blocked=ex.blocked,
            trades=[{"trade": t.trade_id, "state": t.state.value, "one_leg_ms": t.one_leg_ms, "message": t.message,
                     "legs": [{"leg": r.name, "account": r.order.account, "symbol": r.order.symbol,
                               "side": r.order.side, "qty": r.order.qty, "state": r.state.value, "filled": r.filled,
                               "avg_price": r.avg_price, "confirm": r.confirm, "message": r.message}
                              for r in t.legs + t.unwinds]} for t in trades])
        return 0 if flat and all(t.state == TradeState.COMPLETE for t in trades) else 2
    finally:
        for c in conns.values():
            c.close()
        journal.close()
        folder = out / run_id
        (folder / "api_calls.jsonl").write_text("".join(json.dumps(scrub(c), ensure_ascii=False) + "\n" for c in calls),
                                               encoding="utf-8")
        summary["api_calls"] = {k: sum(1 for c in calls if c["api"] == k) for k in sorted({c["api"] for c in calls})}
        summary["api_errors"] = [c for c in calls if c.get("error_code")]
        (folder / "summary.json").write_text(json.dumps(scrub(summary), ensure_ascii=False, indent=2, default=str),
                                             encoding="utf-8")
        print(f"결과: {folder}")


if __name__ == "__main__":
    raise SystemExit(main())
