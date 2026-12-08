"""남아 있을 수 있는 해외 모의 주문 하나를 주문번호로 취소하고, 그 뒤 통보를 보여 준다(모의서버 전용).

엔진이 BROKEN 으로 멈춘 뒤 정리용. 새 주문은 보내지 않는다.

    python -m tools.cancel_overseas_order --order 201            # 기본: SFCZ26 매수 1계약
    python -m tools.cancel_overseas_order --order 201 --side SELL

결과: results/overseas_cancel_<주문번호>_<시각>.json (계좌번호·사용자 ID·IP 칸은 지움)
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
from shared.contract import ENV_NH_DEMO, Order  # noqa: E402
from tools.probe_overseas_cancel import DEMO_URL, Recording  # noqa: E402

FIELDS = ("ord_no", "org_ord_no", "mod_tp", "ord_sts", "ord_qty", "exec_qty", "cxl_qty", "rem_ord_qty", "err_cd")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--order", required=True)
    ap.add_argument("--symbol", default="SFCZ26")
    ap.add_argument("--side", default="BUY", choices=["BUY", "SELL"])
    ap.add_argument("--qty", type=int, default=1)
    a = ap.parse_args()
    k, s = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
    if not k or not s:
        raise SystemExit("해외 키가 없습니다. $env:NH_OVS_APP_KEY / $env:NH_OVS_APP_SECRET 를 설정하세요.")
    conn = Recording(DEMO_URL, k, s, env=ENV_NH_DEMO)
    rec: dict = {}
    try:
        conn.subscribe_orders(lambda f: None)
        if not conn.wait_ws(15):
            raise SystemExit("통보 연결 실패 — 취소를 보내지 않았습니다.")
        order = Order("overseas", a.symbol, a.side, a.qty, type="LMT", price=1.0)
        c = conn.cancel(order, a.order, a.qty, 2.5)
        rec["cancel"] = {"status": c.status.value, "code": c.raw.code, "message": c.raw.message, "body": c.raw.body}
        print(f"취소 {a.order}: {c.status.value}  {c.raw.code} {c.raw.message}")
        time.sleep(5)
        rec["balance"] = conn.balance().get(a.symbol, 0)
        print(f"잔고 {a.symbol}: {rec['balance']}")
    finally:
        conn.close()
        rec["o1"] = conn.o1
        out = ROOT / "results" / f"overseas_cancel_{a.order}_{datetime.now(KST):%Y%m%d_%H%M%S}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(scrub(rec), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"통보 {len(conn.o1)}건 → {out.relative_to(ROOT)}")
        for m in conn.o1:
            b = m.get("body") or {}
            print("  " + " | ".join(f"{f}={str(b.get(f, '')).strip()}" for f in FIELDS))


if __name__ == "__main__":
    main()
