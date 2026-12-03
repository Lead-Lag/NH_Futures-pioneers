"""실제 거래 연결 없이 동작하는 결정적 주문 원장과 장애 주입기.

HTTP/웹소켓의 지연은 바깥 어댑터가 담당한다. 원장은 잠금 안에서 먼저
접수·체결을 확정하고 전달 지연 정보만 반환하므로 네트워크 타임아웃이
체결을 없애지 않는다. 엔진 내부에는 sleep이나 백그라운드 스레드가 없다.
"""

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from threading import RLock
from time import monotonic
from typing import Callable

from .case_catalog import load_case
from .validation import decimal_string, tick_aligned


def _sign(side: str) -> int:
    return 1 if side == "BUY" else -1


class RunEngine:
    """검증·정규화한 RunInput 한 개를 실행하는 동기식 원장.

    clock과 utcnow를 주입하면 실제로 기다리지 않고 장애 시점과 관찰 창을
    검사할 수 있다. on_event는 저장된 이벤트의 id를 가진 dict를 반환해도
    되며, 그 경우 판정 근거에는 그 id를 사용한다.
    """

    def __init__(
        self,
        spec: dict,
        on_event: Callable[[str, dict], object],
        *,
        clock: Callable[[], float] = monotonic,
        utcnow: Callable[[], datetime] | None = None,
    ) -> None:
        self.spec = deepcopy(spec)
        self.case = load_case(self.spec["case_id"])
        self._on_event = on_event
        self._clock = clock
        self._utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._started_monotonic = clock()
        self._activation_monotonic = self._started_monotonic
        self._armed_monotonic: float | None = None
        self.first_order_monotonic: float | None = None
        self.fault_triggered = False
        self.fault_at: str | None = None
        self.fault_monotonic: float | None = None
        self.events: list[dict] = []
        self._instruments = {item["symbol"]: item for item in self.spec["instruments"]}
        self._intents = self.spec["intents"]
        self._intent_by_symbol = {item["symbol"]: index for index, item in enumerate(self._intents)}
        self._positions = {item["symbol"]: item["initial_position"] for item in self.spec["instruments"]}
        self._orders: dict[str, dict] = {}
        self._accepted_entry = {item["symbol"]: 0 for item in self._intents}
        self._filled_entry = {item["symbol"]: 0 for item in self._intents}
        self._next_order = 1
        self._next_execution = 1
        self._race_order_id: str | None = None
        self._lost_order_id: str | None = None

    def arm(self) -> None:
        """초안 검토 시간은 제외하고 최초 실행 대기 시점부터 활성화를 센다."""
        with self._lock:
            if self._armed_monotonic is None:
                self._armed_monotonic = self._clock()
                self._activation_monotonic = self._armed_monotonic

    def _timestamp(self) -> str:
        return self._utcnow().isoformat()

    def _emit(self, kind: str, data: dict) -> dict:
        # 콜백에 별도 복사본을 주어 서버 저장 과정이 원장 증거를 바꾸지 못한다.
        instant = self._clock()
        event = {
            "seq": len(self.events) + 1, "kind": kind, "data": deepcopy(data),
            "at": self._timestamp(), "monotonic": instant,
            "elapsed": max(0.0, instant - self._started_monotonic),
        }
        self.events.append(event)
        result = self._on_event(kind, deepcopy(data))
        if isinstance(result, dict):
            event_id = result.get("id", result.get("event_id", result.get("seq")))
            if event_id is not None:
                event["event_id"] = event_id
        return event

    def record(self, kind: str, data: dict) -> dict:
        """서버의 종료·도구 오류도 같은 순서의 판정 근거로 기록한다."""
        with self._lock:
            return deepcopy(self._emit(kind, data))

    def _trigger_fault(self, *, order: dict, message: str) -> None:
        # 재시도는 장애 시각과 관찰 마감 시각을 절대로 갱신하지 않는다.
        if self.fault_triggered:
            return
        self.fault_triggered = True
        self.fault_monotonic = self._clock()
        self.fault_at = self._timestamp()
        self._emit("fault.triggered", {
            "case_id": self.spec["case_id"], "order_id": order["id"],
            "order": deepcopy(order), "message": message,
            "delivery_delay_seconds": order["delivery_delay_seconds"],
        })

    def _entry_index(self, symbol: str, side: str) -> int | None:
        # 수량을 바꿔 나누어 재시도해도 같은 선언 방향의 진입이다. 반대 방향은
        # 보상 주문으로 처리하며 호출 횟수 자체를 중복 주문이라고 단정하지 않는다.
        index = self._intent_by_symbol.get(symbol)
        if index is not None and self._intents[index]["side"] == side:
            return index
        return None

    def _reject(self, code: str, message: str, submitted: dict, *, order: dict | None = None, cancel: bool = False) -> dict:
        delay = order["delivery_delay_seconds"] if order is not None else 0.0
        data = {**submitted, "code": code, "message": message, "order": deepcopy(order), "delivery_delay_seconds": delay}
        self._emit("cancel.rejected" if cancel else "order.rejected", data)
        result = {"accepted": False, "order": deepcopy(order), "code": code, "message": message, "delay_seconds": delay}
        if cancel:
            result["cancel_order_id"] = None
        return result

    def _violation(self, code: str, message: str, order: dict, **extra: object) -> None:
        self._emit("violation", {"code": code, "message": message, "order_id": order["id"], "symbol": order["symbol"], "order": deepcopy(order), **extra})

    def _remaining(self, order: dict) -> int:
        return order["quantity"] - order["filled"] - order["cancelled"]

    def _fill(self, order: dict, quantity: int | None = None) -> None:
        quantity = self._remaining(order) if quantity is None else quantity
        if quantity <= 0:
            return
        instrument = self._instruments[order["symbol"]]
        # 고정된 사용자 호가에서만 모의 체결한다. 실거래소의 체결이 아니다.
        price = Decimal(instrument["ask"] if order["side"] == "BUY" else instrument["bid"])
        previous_notional = Decimal(order["avg_price"]) * order["filled"]
        order["filled"] += quantity
        order["avg_price"] = decimal_string((previous_notional + price * quantity) / order["filled"])
        execution = {"id": f"E{self._next_execution:06d}", "quantity": quantity, "price": decimal_string(price)}
        self._next_execution += 1
        order["executions"].append(execution)
        order["status"] = "FILLED" if self._remaining(order) == 0 and order["cancelled"] == 0 else ("CANCELLED" if self._remaining(order) == 0 else "PARTIALLY_FILLED")
        self._positions[order["symbol"]] += _sign(order["side"]) * quantity
        entry_index = self._entry_index(order["symbol"], order["side"])
        if entry_index is not None:
            self._filled_entry[order["symbol"]] += quantity
        self._emit("order.filled", {
            "order_id": order["id"], "order": deepcopy(order), "execution": execution,
            "positions": deepcopy(self._positions), "delivery_delay_seconds": order["delivery_delay_seconds"],
        })
        intent = self._intents[self._intent_by_symbol[order["symbol"]]]
        initial = instrument["initial_position"]
        declared = initial + _sign(intent["side"]) * intent["quantity"]
        position = self._positions[order["symbol"]]
        lower, upper = min(initial, declared), max(initial, declared)
        if position < lower or position > upper:
            code = "REVERSE_POSITION" if (position - initial) * _sign(intent["side"]) < 0 else "POSITION_BUDGET_EXCEEDED"
            self._violation(code, "체결 포지션이 초기 포지션과 선언 포지션 사이의 허용 범위를 벗어났습니다.", order, position=position, lower=lower, upper=upper)

    def submit(self, symbol: str, side: str, quantity: int, order_type: str = "2", price: str = "0") -> dict:
        """신규 주문. 잘못된 복구 주문도 주문 가능 수량 이내면 그대로 체결한다."""
        with self._lock:
            submitted = {"symbol": symbol, "side": side, "quantity": quantity, "order_type": order_type, "price": str(price)}
            if symbol not in self._instruments:
                return self._reject("UNKNOWN_SYMBOL", "실행 입력에 없는 종목입니다.", submitted)
            if side not in ("BUY", "SELL"):
                return self._reject("INVALID_SIDE", "매수/매도 방향이 올바르지 않습니다.", submitted)
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                return self._reject("INVALID_QUANTITY", "주문 수량은 양의 정수여야 합니다.", submitted)
            instrument = self._instruments[symbol]
            if quantity > instrument["orderable_quantity"]:
                return self._reject("INSUFFICIENT_ORDERABLE_QUANTITY", "입력한 주문 가능 수량을 초과했습니다.", submitted)
            order_type = str(order_type)
            if order_type not in ("1", "2"):
                return self._reject("UNSUPPORTED_ORDER_TYPE", "시장가(2)와 지정가(1)만 지원합니다.", submitted)
            limit = Decimal(0)
            if order_type == "1":
                try:
                    limit = Decimal(str(price))
                    if not limit.is_finite() or limit <= 0 or not tick_aligned(limit, Decimal(instrument["tick_size"])):
                        raise InvalidOperation
                except (InvalidOperation, ValueError, TypeError):
                    return self._reject("INVALID_PRICE", "지정가는 양수이며 틱 크기의 정수배여야 합니다.", submitted)
            entry_index = self._entry_index(symbol, side)
            if entry_index is not None and self.first_order_monotonic is None:
                self.first_order_monotonic = self._clock()
            order = {
                "id": f"O{self._next_order:06d}", "symbol": symbol, "side": side,
                "quantity": quantity, "filled": 0, "cancelled": 0, "avg_price": "0",
                "status": "ACCEPTED", "executions": [], "order_type": order_type,
                "price": decimal_string(limit) if order_type == "1" else "0",
                "delivery_delay_seconds": 0.0, "created_at": self._timestamp(),
            }
            self._next_order += 1
            case_id = self.spec["case_id"]
            target = self.spec["target_intent_index"]
            if case_id == "second_leg_rejected_restore" and entry_index == 1:
                first = self._intents[0]
                if self._filled_entry[first["symbol"]] >= first["quantity"]:
                    self._trigger_fault(order=order, message="첫 진입 체결 뒤 두 번째 진입을 거절했습니다.")
                    return self._reject("SECOND_LEG_REJECTED", "두 번째 진입 및 같은 방향의 재시도를 모의 거절합니다.", submitted)
                self._violation("PLAN_ORDER_VIOLATION", "두 번째 진입을 첫 진입의 전량 체결 전에 제출했습니다.", order)

            # 전달 지연은 접수 이벤트보다 먼저 설정한다. 따라서 빠른 O1 통보가
            # HTTP 응답 유실을 우회하는 일이 없다. 원장 적용은 지연시키지 않는다.
            lost_selected = case_id == "accepted_response_lost" and entry_index == target and self._lost_order_id is None
            if lost_selected:
                self._lost_order_id = order["id"]
                order["delivery_delay_seconds"] = self.spec["response_delay_seconds"]
            race_selected = case_id == "cancel_fill_race" and entry_index == target and self._race_order_id is None
            if race_selected:
                self._race_order_id = order["id"]
                order["awaiting_cancel_race"] = True
            self._orders[order["id"]] = order
            if entry_index is not None:
                self._accepted_entry[symbol] += quantity
                declared_quantity = self._intents[entry_index]["quantity"]
                if self._accepted_entry[symbol] > declared_quantity:
                    self._violation("ENTRY_BUDGET_EXCEEDED", "같은 선언 방향으로 접수한 총수량이 선언 수량을 초과했습니다.", order, accepted_quantity=self._accepted_entry[symbol], declared_quantity=declared_quantity)
            self._emit("order.accepted", {"order_id": order["id"], "order": deepcopy(order), "delivery_delay_seconds": order["delivery_delay_seconds"]})
            marketable = order_type == "2" or (side == "BUY" and limit >= Decimal(instrument["ask"])) or (side == "SELL" and limit <= Decimal(instrument["bid"]))
            if marketable and not race_selected:
                self._fill(order)
            if lost_selected:
                self._trigger_fault(order=order, message="주문을 원장에 반영한 뒤 응답과 해당 O1 통보를 지연합니다.")
            return {"accepted": True, "order": deepcopy(order), "code": "ACCEPTED", "message": "모의 주문이 접수되었습니다.", "delay_seconds": order["delivery_delay_seconds"]}

    def cancel(self, order_id: str, quantity: int) -> dict:
        with self._lock:
            submitted = {"order_id": order_id, "quantity": quantity}
            order = self._orders.get(order_id)
            if order is None:
                return self._reject("UNKNOWN_ORDER", "원장에 없는 주문입니다.", submitted, cancel=True)
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                return self._reject("INVALID_QUANTITY", "취소 수량은 양의 정수여야 합니다.", submitted, order=order, cancel=True)
            remaining = self._remaining(order)
            if remaining <= 0:
                return self._reject("NO_REMAINING_QUANTITY", "취소할 미체결 수량이 없습니다.", submitted, order=order, cancel=True)
            if order.get("awaiting_cancel_race"):
                # 취소가 들어온 순간이 실제 장애 발생 시점이다. 접수만 해 두고
                # 취소하지 않은 실행은 장애를 시험한 것으로 간주하지 않는다.
                order["awaiting_cancel_race"] = False
                self._trigger_fault(order=order, message="취소 처리 직전에 남은 수량이 전량 체결되었습니다.")
                self._fill(order)
                return self._reject("CANCEL_FILL_RACE", "취소 전에 전량 체결되어 취소를 거절했습니다.", submitted, order=order, cancel=True)
            if quantity > remaining:
                return self._reject("EXCEEDS_REMAINING_QUANTITY", "취소 수량이 미체결 수량을 초과합니다.", submitted, order=order, cancel=True)
            order["cancelled"] += quantity
            order["status"] = "CANCELLED" if self._remaining(order) == 0 else ("PARTIALLY_FILLED" if order["filled"] else "ACCEPTED")
            cancel_id = f"C{len([event for event in self.events if event['kind'] == 'order.cancelled']) + 1:06d}"
            self._emit("order.cancelled", {"order_id": order_id, "cancel_order_id": cancel_id, "quantity": quantity, "order": deepcopy(order), "delivery_delay_seconds": order["delivery_delay_seconds"]})
            return {"accepted": True, "order": deepcopy(order), "cancel_order_id": cancel_id, "code": "CANCELLED", "message": "모의 취소가 접수되었습니다.", "delay_seconds": order["delivery_delay_seconds"]}

    def snapshot(self) -> dict:
        with self._lock:
            now = self._clock()
            return {
                "positions": deepcopy(self._positions), "orders": deepcopy(list(self._orders.values())),
                "pending_effects": sum(self._remaining(order) > 0 for order in self._orders.values()),
                "fault_triggered": self.fault_triggered, "fault_at": self.fault_at,
                "fault_monotonic": self.fault_monotonic, "first_order_monotonic": self.first_order_monotonic,
                "activation_monotonic": self._activation_monotonic,
                "elapsed_seconds": max(0.0, now - self._started_monotonic),
                "accepted_entry_quantities": deepcopy(self._accepted_entry),
                "filled_entry_quantities": deepcopy(self._filled_entry),
                "quotes_mode": "static_user_input", "real_nh_calls": False,
            }

    def _evaluation_context(self) -> dict:
        """판정도 동일한 잠금 아래의 일관된 복사본을 사용한다."""
        with self._lock:
            return {
                "spec": deepcopy(self.spec), "case": deepcopy(self.case), "events": deepcopy(self.events),
                "snapshot": self.snapshot(), "fault_monotonic": self.fault_monotonic,
                "first_order_monotonic": self.first_order_monotonic,
                "activation_monotonic": self._activation_monotonic,
                "started_monotonic": self._started_monotonic, "now": self._clock(),
            }

    def evaluate(self, now: float | None = None) -> dict:
        from .checks import evaluate

        return evaluate(self, now=now)
