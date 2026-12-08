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
  · 취소(12/8 실측): 해외 주문내역에는 취소된 미체결 주문이 아예 나오지 않는다(inq_div 0·1·2·3 모두).
    취소는 새 주문번호의 통보로 온다 — ord_no=취소번호 · org_ord_no=원주문 · mod_tp=3 · ord_sts=3(확인) ·
    cxl_qty=취소 수량 · rem_ord_qty=0 (results/overseas_cancel_probe_20261208_114243).
    → 주문내역에 없는 주문은 받은 통보로 최종 상태를 만든다(_notice_rows). 확인된 취소 통보가 있을 때만
      「취소됨」이고, 없으면 지금처럼 주문내역에 없음 → 엔진이 추측하지 않고 멈춤. 거래 끝의 잔고 대조는 그대로.

재전송 금지·토큰 거절 1회 재발급·조회만 짧게 재시도 등 규칙은 국내 연결과 같다.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from engine.journal import KST
from engine.nh_domestic import NHDomesticConnection, _err, _hhmmss_today, _num, _price_str
from shared.contract import Order, OrderRow, OrderState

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

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._notices: list[dict[str, Any]] = []
        self._nlock = threading.Lock()

    def _ws_handle(self, ws: Any, raw: str) -> None:
        try:
            m = json.loads(raw)
            if isinstance(m, dict) and str((m.get("header") or {}).get("action_code")) == "O1":
                with self._nlock:
                    self._notices.append(dict(m.get("body") or {}))
        except ValueError:
            pass
        super()._ws_handle(ws, raw)

    def orders(self, since: datetime | None = None) -> list[OrderRow]:
        out = super().orders(since)
        seen = {x.order_id for x in out}
        with self._nlock:
            notices = list(self._notices)
        extra = [x for x in notice_rows(notices, self.account, datetime.now(KST)) if x.order_id not in seen]
        if since is not None:
            extra = [x for x in extra if x.exch_time is None or x.exch_time >= since]
        return out + extra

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


def _no(v: Any) -> str:
    return str(v or "").strip().lstrip("0")


def notice_rows(notices: list[dict[str, Any]], account: str, now: datetime) -> list[OrderRow]:
    """주문내역에 안 나오는 해외 주문(취소된 미체결)의 최종 상태를 O1 통보로 만든다.
    「취소됨」은 원주문을 가리키는 확인된 취소 통보(mod_tp 3 · ord_sts 3 · 오류 없음 · cxl_qty > 0)가 있을 때만.
    체결 수량은 원주문 통보의 누적 exec_qty 중 가장 큰 값. 확인된 취소가 없으면 만들지 않는다(추측 금지)."""
    orig: dict[str, list[dict[str, Any]]] = {}
    cancels: dict[str, list[dict[str, Any]]] = {}
    for b in notices:
        no = _no(b.get("ord_no"))
        if not no:
            continue
        if str(b.get("mod_tp") or "").strip() == "3":
            parent = _no(b.get("org_ord_no"))
            if parent and str(b.get("ord_sts") or "").strip() == "3" and not _err(b.get("err_cd")) \
                    and _num(b.get("cxl_qty")) > 0:
                cancels.setdefault(parent, []).append(b)
        else:
            orig.setdefault(no, []).append(b)
    out: list[OrderRow] = []
    for no, cs in cancels.items():
        mine = orig.get(no)
        if not mine:
            continue                                   # 원주문 통보를 못 받았으면 수량을 모름 → 만들지 않음
        qty = int(max(_num(b.get("ord_qty")) for b in mine))
        filled = int(max(_num(b.get("exec_qty")) for b in mine))
        cancelled = int(max(_num(c.get("cxl_qty")) for c in cs))
        if qty <= 0 or filled + cancelled < qty:
            continue                                   # 수량이 맞지 않으면 확정하지 않음
        priced = [b for b in mine if _num(b.get("exec_qty")) > 0]
        avg = _num(max(priced, key=lambda b: _num(b.get("exec_qty"))).get("exec_avg_pric")) if priced else 0.0
        times = [t for t in (_hhmmss_today(b.get("rcv_tm"), now) for b in mine) if t]
        first = mine[0]
        out.append(OrderRow(order_id=no, account=account, symbol=str(first.get("sym") or "").strip(),
                            side="BUY" if str(first.get("trd_div") or "").strip() == "1" else "SELL",
                            qty=qty, filled=filled, cancelled=cancelled, avg_price=round(avg, 4),
                            state=OrderState.CANCELED if filled == 0 else OrderState.PARTIAL,
                            exch_time=min(times) if times else None, reject_reason=""))
    return out
