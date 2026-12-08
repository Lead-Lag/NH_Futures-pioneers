"""해외 미체결 주문 → 취소 때 실시간 통보(O1) 원본이 어떻게 오는지 기록한다(1분, 모의서버 전용).

해외 주문내역(inq_div 0·1·2·3)에 취소된 주문이 나오지 않아서(12/8 확인), 취소 확인을 통보로 할 수 있는지 보려는 것.
  1) 잔고가 0인지 확인(아니면 멈춤)
  2) 시장과 먼 지정가로 A50 매수 1 → 3초 대기 → 취소 → 8초 대기
  3) 통보 원본 · 주문 응답 · 취소 응답 · 주문내역 · 잔고를 저장(계좌번호·사용자 ID·IP 칸은 지움)

    # week08/trading_engine 에서, 해외 모의 키를 이 터미널에만
    python -m tools.probe_overseas_cancel                 # 기본 지정가 12000
    python -m tools.probe_overseas_cancel --price 11500

결과: results/overseas_cancel_probe_<시각>/  o1_raw.jsonl · steps.json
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

from engine.journal import KST, scrub  # noqa: E402
from engine.nh_overseas import NHOverseasConnection  # noqa: E402
from shared.contract import ENV_NH_DEMO, Order  # noqa: E402

DEMO_URL = "https://apidemo.futures.co.kr"
SYM = "SFCZ26"


class Recording(NHOverseasConnection):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.o1: list[dict] = []

    def _ws_handle(self, ws, raw):
        try:
            m = json.loads(raw)
            if str((m.get("header") or {}).get("action_code")) == "O1":
                self.o1.append({"recv_ts": datetime.now(KST).isoformat(timespec="milliseconds"), **m})
        except ValueError:
            pass
        super()._ws_handle(ws, raw)


def history_rows(conn) -> list[dict]:
    rows, key = [], ""
    for _ in range(conn.HISTORY_PAGES):
        body = conn._read("order-history", {"inq_div": "0", "trd_div_cd": "0", "nxt_key": key})
        rows.extend(body.get("Occurs1") or [])
        key = str(body.get("nxt_key") or "").strip()
        if not key:
            break
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--price", type=float, default=12000.0)
    a = ap.parse_args()
    k, s = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
    if not k or not s:
        raise SystemExit("해외 키가 없습니다. $env:NH_OVS_APP_KEY / $env:NH_OVS_APP_SECRET 를 설정하세요.")
    conn = Recording(DEMO_URL, k, s, env=ENV_NH_DEMO)
    steps: dict = {}
    out = ROOT / "results" / f"overseas_cancel_probe_{datetime.now(KST):%Y%m%d_%H%M%S}"
    try:
        conn.subscribe_orders(lambda f: None)
        if not conn.wait_ws(15):
            raise SystemExit("통보 연결 실패 — 주문을 보내지 않았습니다.")
        start = conn.balance().get(SYM, 0)
        steps["balance_start"] = start
        if start != 0:
            raise SystemExit(f"{SYM} 잔고가 0이 아닙니다({start}). 주문을 보내지 않았습니다.")
        order = Order("overseas", SYM, "BUY", 1, type="LMT", price=a.price)
        p = conn.place(order, 2.5)
        steps["place"] = {"status": p.status.value if hasattr(p.status, "value") else str(p.status),
                          "order_id": p.order_id, "body": p.raw.body if p.raw else None}
        print(f"주문: {steps['place']['status']} 주문번호 {p.order_id}")
        if not p.order_id:
            raise SystemExit("주문번호가 없어 취소하지 않았습니다. 앱에서 미체결 주문을 확인하세요.")
        time.sleep(3)
        c = conn.cancel(order, p.order_id, 1, 2.5)
        steps["cancel"] = {"status": c.status.value if hasattr(c.status, "value") else str(c.status),
                           "body": c.raw.body if c.raw else None}
        print(f"취소: {steps['cancel']['status']}")
        time.sleep(8)
        steps["history_after"] = history_rows(conn)
        steps["balance_end"] = conn.balance().get(SYM, 0)
        print(f"끝 잔고 {SYM}: {steps['balance_end']}   (0이 아니면 run_live --flatten 으로 정리하세요)")
    finally:
        conn.close()
        out.mkdir(parents=True, exist_ok=True)
        (out / "o1_raw.jsonl").write_text("".join(json.dumps(scrub(m), ensure_ascii=False) + "\n" for m in conn.o1),
                                          encoding="utf-8")
        (out / "steps.json").write_text(json.dumps(scrub(steps), ensure_ascii=False, indent=1, default=str),
                                        encoding="utf-8")
        print(f"통보 {len(conn.o1)}건 → {out.relative_to(ROOT)}")
        for m in conn.o1:
            b = m.get("body") or {}
            print("  " + " | ".join(f"{f}={str(b.get(f, '')).strip()}" for f in
                                    ("ord_no", "org_ord_no", "mod_tp", "ord_sts", "ord_qty", "exec_qty",
                                     "cxl_qty", "rem_ord_qty", "err_cd")))


if __name__ == "__main__":
    main()
