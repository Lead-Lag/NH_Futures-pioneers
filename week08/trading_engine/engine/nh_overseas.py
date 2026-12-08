"""NH 해외선물 연결 — 연결 규격(shared/contract.py)의 Connection 구현.

국내 연결(nh_domestic.py)과 같은 구조이고, 12/4 해외 모의계좌 실측(results/overseas_probe_20261204)과
3주차 해외 클라이언트(tools/nh_overseas.py)에서 확인한 차이만 바꿨다.

  · 경로: /trade/v1/overseas/... , 신규·취소가 order 하나(qt_div_cd 1 신규 · 3 취소)
  · 키: 해외용 APP Key 를 따로 씀
  · 주문 성공 응답: err_cd "00000" → 0 으로만 된 코드는 정상(공통 _body_failure 에서 처리)
  · 주문내역 칸: 방향 occurs1_trd_tp · 접수 시각 occurs1_ord_rcv_tm(YYYYMMDDHHMMSS) · 거부 occurs1_rejt_rsn ·
    체결번호 occurs1_exec_no · 평균가 occurs1_ord_avg_pric. 주문당 누적 한 줄로 옴 → 줄을 더하지 않음
  · 잔고: 방향 occurs1_trd_tp
  · O1 통보: 국내와 같은 칸 이름·상태 코드. 시각은 14자리(공통 _hhmmss_today 가 읽음)

재전송 금지·토큰 거절 1회 재발급·조회만 짧게 재시도 등 규칙은 국내 연결과 같다.
"""
from __future__ import annotations

from typing import Any

from engine.nh_domestic import NHDomesticConnection, _price_str
from shared.contract import Order

OVERSEAS_PATHS = {
    "order": "/trade/v1/overseas/order",
    "cancel": "/trade/v1/overseas/order",          # 취소도 같은 주소(qt_div_cd=3)
    "order-history": "/trade/v1/overseas/order-history",
    "open-interest": "/trade/v1/overseas/open-interest",
}
OVERSEAS_FIELDS = {"side": "occurs1_trd_tp", "rcv_tm": "occurs1_ord_rcv_tm", "reject": "occurs1_rejt_rsn",
                   "exec_no": "occurs1_exec_no", "avg": "occurs1_ord_avg_pric", "cumulative": True}


class NHOverseasConnection(NHDomesticConnection):
    account = "overseas"
    PATHS = OVERSEAS_PATHS
    FIELDS = OVERSEAS_FIELDS
    POSITION_SIDE = "occurs1_trd_tp"
    HISTORY_PAGES = 10

    def _history_payload(self, key: str) -> dict[str, Any]:
        return {"inq_div": "0", "trd_div_cd": "0", "nxt_key": key}

    def _order_payload(self, order: Order) -> dict[str, Any]:
        mkt = order.type == "MKT"
        return {"qt_div_cd": "1", "sym": order.symbol, "trd_div_cd": "1" if order.side == "BUY" else "2",
                "glb_ord_tp_cd": "1" if mkt else "2", "ord_qty": str(order.qty),
                "ord_pric": "0" if mkt else _price_str(order.price), "stop_pric": "", "org_ord_no": "0"}

    def _cancel_payload(self, order: Order, order_id: str, qty: int) -> dict[str, Any]:
        return {"qt_div_cd": "3", "sym": order.symbol, "trd_div_cd": "1" if order.side == "BUY" else "2",
                "glb_ord_tp_cd": "2", "ord_qty": str(qty), "ord_pric": "0", "stop_pric": "",
                "org_ord_no": order_id.zfill(10)}
