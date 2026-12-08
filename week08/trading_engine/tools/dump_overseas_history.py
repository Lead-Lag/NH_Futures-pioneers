"""해외 모의계좌의 오늘 주문내역 원본을 저장한다(조회만 — 주문·취소를 보내지 않음).

해외 취소가 주문내역에 어떤 모양으로 남는지(원주문 줄이 바뀌는지, 취소가 새 주문번호 줄로 따로 남는지)
확인하려는 도구. 계좌번호·사용자 ID·IP 칸은 저장 전에 지운다(engine.journal.scrub).

    # week08/trading_engine 에서, 이 터미널에만 해외 모의 키를 넣고
    $env:NH_OVS_APP_KEY="..."; $env:NH_OVS_APP_SECRET="..."
    python -m tools.dump_overseas_history

조회구분(inq_div) 0·1·2·3을 모두 조회해 저장한다.
결과: results/overseas_history_<시각>.json  + 화면에 구분별 줄 수와 176번 이후 주문 요약
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.journal import KST, scrub  # noqa: E402
from engine.nh_overseas import NHOverseasConnection  # noqa: E402
from shared.contract import ENV_NH_DEMO  # noqa: E402

DEMO_URL = "https://apidemo.futures.co.kr"
SHOW = ["ord_no", "org_ord_no", "mo_ord_no", "qt_tp", "ord_tp", "ord_sts", "trd_tp",
        "ord_qty", "exec_qty", "cxl_qty", "mod_qty", "ord_rem_qty", "rejt_rsn", "ord_rcv_tm"]
INQ_DIVS = ["0", "1", "2", "3"]
WATCH_FROM = 176          # 오늘 10:35 이후 주문(②의 190·191 포함)만 자세히 출력


def main() -> None:
    k, s = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
    if not k or not s:
        raise SystemExit("해외 키가 없습니다. 이 터미널에서 $env:NH_OVS_APP_KEY / $env:NH_OVS_APP_SECRET 를 설정하세요.")
    conn = NHOverseasConnection(DEMO_URL, k, s, env=ENV_NH_DEMO)
    saved: dict[str, list] = {}
    try:
        for div in INQ_DIVS:                       # 0 전체 · 1 주문 · 2 체결 · 3 미체결 (3주차 클라이언트 주석)
            pages, key = [], ""
            for _ in range(conn.HISTORY_PAGES):
                body = conn._read("order-history", {"inq_div": div, "trd_div_cd": "0", "nxt_key": key})
                pages.append(body)
                key = str(body.get("nxt_key") or "").strip()
                if not key:
                    break
            saved[div] = pages
    finally:
        conn.close()
    out = ROOT / "results" / f"overseas_history_{datetime.now(KST):%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scrub(saved), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장 → {out.relative_to(ROOT)}")

    for div, pages in saved.items():
        rows = [r for b in pages for r in (b.get("Occurs1") or [])]
        nos = sorted(int(str(r.get("occurs1_ord_no") or "0").strip() or 0) for r in rows)
        print(f"\n[inq_div={div}] {len(rows)}줄, 주문번호 {nos[0] if nos else '-'} ~ {nos[-1] if nos else '-'}")
        new = [r for r in rows if int(str(r.get("occurs1_ord_no") or "0").strip() or 0) >= WATCH_FROM]
        if new:
            print("  " + " | ".join(SHOW))
            for r in new:
                print("  " + " | ".join(str(r.get("occurs1_" + c, "")).strip().lstrip("0") or "0" for c in SHOW))


if __name__ == "__main__":
    main()
