"""엔진 단위 시험용 가짜 연결과 가상 시계.

이것은 판정기가 아니다. 엔진이 연결 규격대로 움직이는지 키 없이 빠르게 확인하는 용도다.
장애 시험·독립 판정은 팀원의 시험 서버(harness/)가 맡는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable

from engine.journal import KST
from shared.contract import (ENV_LOCAL_TEST, CancelResult, CancelStatus, Fill, Order, OrderRow, OrderState,
                             PlaceResult, PlaceStatus, Raw)


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self.t = start or datetime(2026, 12, 3, 10, 0, 0, tzinfo=KST)
        self.slept = 0.0

    def now(self) -> datetime:
        return self.t

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.t += timedelta(seconds=seconds)
            self.slept += seconds


@dataclass
class _Ord:
    order: Order
    order_id: str
    filled: int = 0
    cancelled: int = 0
    rejected: str = ""
    exch_time: datetime | None = None


@dataclass
class FakeConnection:
    account: str
    clock: FakeClock
    env: str = ENV_LOCAL_TEST
    fill_mode: dict[str, str] = field(default_factory=dict)   # 종목 → immediate | never | fill_on_cancel
    reject_symbols: set[str] = field(default_factory=set)
    drop_response_next: int = 0          # 다음 n번 주문: 서버엔 넣고 응답만 버림 (접수 후 응답 유실)
    lose_before_accept_next: int = 0     # 다음 n번 주문: 서버에 닿기 전에 실패 (주문 없음)
    duplicate_notify: bool = False
    notify: bool = True
    id_prefix: str | None = None         # None 이면 계좌 첫 글자(D1001…). "" 이면 숫자만 → 두 계좌에 같은 번호가 생김
    exch_time_shift_s: float = 0.0       # 거래소 접수 시각 = 전송 시각 + shift, 초 단위로 자름
    price: float = 100.0
    late_response_after_s: float | None = None   # 응답 유실 주문의 응답이 전송 후 이 초 뒤 늦게 도착(None 이면 안 옴)
    hide_from_history: bool = False      # 주문내역 조회에 아무것도 안 보이게 (접수됐지만 조회 반영이 늦는 상황)
    fill_delay_s: float = 0.0            # fill_mode "delayed": 전송 후 이 초가 지나면(다음 조회 때) 체결 + 통보

    def __post_init__(self):
        self.ledger: dict[str, _Ord] = {}
        self.place_calls = 0
        self._next = 1000
        self._subs: list[Callable[[Fill], None]] = []
        self.positions: dict[str, int] = {}

    # 시험에서 직접 원장에 주문을 넣을 때 (후보가 여럿인 상황 만들기)
    def inject_order(self, order: Order, filled: int | None = None) -> str:
        oid = self._new_id()
        o = _Ord(order, oid, exch_time=self._exch(self.clock.now()))
        self.ledger[oid] = o
        if filled:
            self._fill(o, filled, notify=False)
        return oid

    def _new_id(self) -> str:
        self._next += 1
        prefix = self.account[:1].upper() if self.id_prefix is None else self.id_prefix
        return f"{prefix}{self._next}"

    def _exch(self, ts: datetime) -> datetime:
        t = ts + timedelta(seconds=self.exch_time_shift_s)
        return t.replace(microsecond=0)

    def _fill(self, o: _Ord, qty: int, notify: bool = True) -> None:
        o.filled += qty
        sign = qty if o.order.side == "BUY" else -qty
        self.positions[o.order.symbol] = self.positions.get(o.order.symbol, 0) + sign
        if notify and self.notify:
            f = Fill(o.order_id, f"X{o.order_id}-{o.filled}", qty, o.filled, self.price, self.clock.now(),
                     self.clock.now(), "6")
            for cb in self._subs:
                cb(f)
                if self.duplicate_notify:
                    cb(f)

    # ── 연결 규격 ──
    def place(self, order: Order, timeout_s: float) -> PlaceResult:
        self.place_calls += 1
        sent = self.clock.now()
        if self.lose_before_accept_next:
            self.lose_before_accept_next -= 1
            self.clock.sleep(timeout_s)
            return PlaceResult(PlaceStatus.UNKNOWN, raw=Raw(exception="Timeout"), sent_ts=sent, recv_ts=self.clock.now())
        if order.symbol in self.reject_symbols:
            return PlaceResult(PlaceStatus.REJECTED, raw=Raw(http_status=200, code="9999", message="거부(시험)"),
                               sent_ts=sent, recv_ts=sent)
        oid = self._new_id()
        o = _Ord(order, oid, exch_time=self._exch(sent))
        self.ledger[oid] = o
        if self.fill_mode.get(order.symbol, "immediate") == "immediate":
            self._fill(o, order.qty)
        if self.drop_response_next:
            self.drop_response_next -= 1
            self.clock.sleep(timeout_s)
            late = None
            if self.late_response_after_s is not None:
                due = sent + timedelta(seconds=self.late_response_after_s)
                late = lambda: (PlaceResult(PlaceStatus.ACCEPTED, oid, Raw(http_status=200), sent, due)
                                if self.clock.now() >= due else None)
            return PlaceResult(PlaceStatus.UNKNOWN, raw=Raw(exception="Timeout"), sent_ts=sent, recv_ts=self.clock.now(),
                               late=late)
        return PlaceResult(PlaceStatus.ACCEPTED, oid, Raw(http_status=200), sent, sent)

    def cancel(self, order: Order, order_id: str, qty: int, timeout_s: float) -> CancelResult:
        self._due_fills()
        o = self.ledger[order_id]
        if self.fill_mode.get(order.symbol) == "fill_on_cancel":
            self._fill(o, o.order.qty - o.filled, notify=False)     # 취소 직전 체결 (통보도 늦음)
            return CancelResult(CancelStatus.REJECTED, Raw(code="취소불가", message="이미 체결"))
        o.cancelled += o.order.qty - o.filled
        return CancelResult(CancelStatus.CANCEL_ACCEPTED, Raw(http_status=200))

    def _due_fills(self) -> None:
        for o in self.ledger.values():
            if (self.fill_mode.get(o.order.symbol) == "delayed" and not o.cancelled and o.filled < o.order.qty
                    and o.exch_time and self.clock.now() >= o.exch_time + timedelta(seconds=self.fill_delay_s)):
                self._fill(o, o.order.qty - o.filled)

    def orders(self, since: datetime | None = None) -> list[OrderRow]:
        self._due_fills()
        out = []
        if self.hide_from_history:
            return out
        for o in self.ledger.values():
            st = (OrderState.REJECTED if o.rejected else OrderState.FILLED if o.filled >= o.order.qty
                  else OrderState.CANCELED if o.cancelled else OrderState.PARTIAL if o.filled else OrderState.ACCEPTED)
            out.append(OrderRow(o.order_id, o.order.account, o.order.symbol, o.order.side, o.order.qty, o.filled,
                                o.cancelled, self.price if o.filled else 0.0, st, o.exch_time, o.rejected))
        return out

    def balance(self) -> dict[str, int]:
        return {k: v for k, v in self.positions.items() if v}

    def subscribe_quotes(self, symbols: Iterable[str], cb) -> None:
        pass

    def subscribe_orders(self, cb: Callable[[Fill], None]) -> None:
        self._subs.append(cb)
