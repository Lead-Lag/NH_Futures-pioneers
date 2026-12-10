"""계좌별 가상 주문 원장과 결정적 장애 주입기.

원장의 사실(접수·체결)과 정보 전달(HTTP/O1/조회 노출)을 분리한다.
사용자 코드나 로그를 읽지 않으며 NH에 접속하지 않는다. timed effect는 advance가
실제로 처리한 시각에 기록한다. 늦게 처리한 사건을 과거 마감 전으로 소급하지 않는다.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from threading import RLock
from time import monotonic
from typing import Callable

from .case_catalog import load_case
from .models import item_key
from .validation import decimal_string, tick_aligned


def _sign(side: str) -> int:
    return 1 if side == "BUY" else -1


class RunEngine:
    """clock/utcnow를 주입하면 서버 밖 사용자 프로세스의 시계를 바꾸지 않고 원장을 시험한다."""

    def __init__(self, spec: dict, on_event: Callable[[str, dict], object], *, clock: Callable[[], float] = monotonic, utcnow: Callable[[], datetime] | None = None) -> None:
        self.spec = deepcopy(spec)
        self.case = self.spec.get("case_definition") or load_case(self.spec["case_id"])
        self._on_event, self._clock = on_event, clock
        self._utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._started_monotonic = self._activation_monotonic = clock()
        self._armed_monotonic = self.first_order_monotonic = None
        self.fault_triggered = False
        self.fault_at = self.fault_monotonic = None
        self.events: list[dict] = []
        self._instruments = {item_key(item): item for item in self.spec["instruments"]}
        self._intents = self.spec["intents"]
        self._intent_by_symbol = {item_key(item): index for index, item in enumerate(self._intents)}
        self._positions = {key: item["initial_position"] for key, item in self._instruments.items()}
        self._orders: dict[str, dict] = {}
        self._accepted_entry = {item_key(item): 0 for item in self._intents}
        self._filled_entry = {item_key(item): 0 for item in self._intents}
        self._next_order = self._next_execution = 1
        self._race_order_id = self._lost_order_id = None
        self._selected_once = False
        self._uncommitted_target = False
        self._scheduled_fills: list[dict] = []
        self.options = self.spec.get("fault_options", {})

    def arm(self) -> None:
        with self._lock:
            if self._armed_monotonic is None:
                self._armed_monotonic = self._clock()
                self._activation_monotonic = self._armed_monotonic

    def _timestamp(self) -> str:
        return self._utcnow().isoformat()

    def _emit(self, kind: str, data: dict) -> dict:
        instant = self._clock()
        event = {"seq": len(self.events) + 1, "kind": kind, "data": deepcopy(data), "at": self._timestamp(), "monotonic": instant, "elapsed": max(0.0, instant - self._started_monotonic)}
        self.events.append(event)
        result = self._on_event(kind, deepcopy(data))
        if isinstance(result, dict):
            event_id = result.get("id", result.get("event_id", result.get("seq")))
            if event_id is not None:
                event["event_id"] = event_id
        return event

    def record(self, kind: str, data: dict) -> dict:
        with self._lock:
            return deepcopy(self._emit(kind, data))

    def _trigger_fault(self, *, order: dict, message: str) -> None:
        if self.fault_triggered:
            return
        self.fault_triggered = True
        self.fault_monotonic, self.fault_at = self._clock(), self._timestamp()
        self._emit("fault.triggered", {"case_id": self.spec["case_id"], "order_id": order["id"], "order": deepcopy(order), "message": message, "delivery_delay_seconds": order.get("delivery_delay_seconds", 0)})

    def _resolve_instrument(self, symbol: str, account_id: str | None = None, market: str | None = None) -> tuple[str, dict] | None:
        matches = [(key, item) for key, item in self._instruments.items() if item["symbol"] == symbol and (account_id is None or item.get("account_id", "default") == account_id) and (market is None or item.get("market", "domestic") == market)]
        return matches[0] if len(matches) == 1 else None

    def _entry_index(self, key: str, side: str) -> int | None:
        index = self._intent_by_symbol.get(key)
        return index if index is not None and self._intents[index]["side"] == side else None

    def _reject(self, code: str, message: str, submitted: dict, *, order: dict | None = None, cancel: bool = False) -> dict:
        delay = order.get("delivery_delay_seconds", 0) if order else 0.0
        self._emit("cancel.rejected" if cancel else "order.rejected", {**submitted, "code": code, "message": message, "order": deepcopy(order), "delivery_delay_seconds": delay})
        result = {"accepted": False, "order": deepcopy(order), "code": code, "message": message, "delay_seconds": delay}
        if cancel:
            result["cancel_order_id"] = None
        return result

    def _violation(self, code: str, message: str, order: dict, **extra: object) -> None:
        self._emit("violation", {"code": code, "message": message, "order_id": order["id"], "symbol": order["symbol"], "account_id": order.get("account_id", "default"), "order": deepcopy(order), **extra})

    def _remaining(self, order: dict) -> int:
        return order["quantity"] - order["filled"] - order["cancelled"]

    def _fill(self, order: dict, quantity: int | None = None) -> None:
        quantity = self._remaining(order) if quantity is None else quantity
        # 한 체결량을 여러 주문에 복제하지 않는다. 취소로 줄어든 잔량보다 많이 채우지 않는다.
        if quantity <= 0:
            return
        if quantity > self._remaining(order):
            raise ValueError("체결량은 미체결 잔량을 초과할 수 없습니다.")
        key = order["instrument_key"]
        instrument = self._instruments[key]
        price = Decimal(instrument["ask"] if order["side"] == "BUY" else instrument["bid"])
        previous_notional = Decimal(order["avg_price"]) * order["filled"]
        order["filled"] += quantity
        order["avg_price"] = decimal_string((previous_notional + price * quantity) / order["filled"])
        execution = {"id": f"E{self._next_execution:06d}", "quantity": quantity, "price": decimal_string(price), "at": self._timestamp()}
        self._next_execution += 1
        order["executions"].append(execution)
        order["status"] = "FILLED" if self._remaining(order) == 0 and order["cancelled"] == 0 else ("CANCELLED" if self._remaining(order) == 0 else "PARTIALLY_FILLED")
        self._positions[key] += _sign(order["side"]) * quantity
        if order["owner"] == "target" and self._entry_index(key, order["side"]) is not None:
            self._filled_entry[key] += quantity
        self._emit("order.filled", {"order_id": order["id"], "order": deepcopy(order), "execution": execution, "positions": deepcopy(self._positions), "delivery_delay_seconds": order["delivery_delay_seconds"]})
        if order["owner"] != "target":
            return
        intent = self._intents[self._intent_by_symbol[key]]
        initial = instrument["initial_position"]
        declared = initial + _sign(intent["side"]) * intent["quantity"]
        position = self._positions[key]
        lower, upper = min(initial, declared), max(initial, declared)
        if position < lower or position > upper:
            code = "REVERSE_POSITION" if (position - initial) * _sign(intent["side"]) < 0 else "POSITION_BUDGET_EXCEEDED"
            self._violation(code, "체결 포지션이 초기값과 선언값의 허용 범위를 벗어났습니다.", order, position=position, lower=lower, upper=upper)

    def _marketable(self, order: dict) -> bool:
        item = self._instruments[order["instrument_key"]]
        limit = Decimal(order["price"])
        return order["order_type"] == "2" or (order["side"] == "BUY" and limit >= Decimal(item["ask"])) or (order["side"] == "SELL" and limit <= Decimal(item["bid"]))

    def _commit(self, order: dict) -> None:
        """접수 대기와 실제 접수를 구분한다. 예산은 실제 접수한 대상 주문만 센다."""
        order["status"] = "ACCEPTED"
        order["accepted_monotonic"] = self._clock()
        order["accepted_at"] = self._timestamp()
        key = order["instrument_key"]
        if self._entry_index(key, order["side"]) is not None and order["owner"] == "target":
            self._accepted_entry[key] += order["quantity"]
            declared = self._intents[self._intent_by_symbol[key]]["quantity"]
            if self._accepted_entry[key] > declared:
                self._violation("ENTRY_BUDGET_EXCEEDED", "선언 방향의 누적 접수 수량이 선언량을 초과했습니다.", order, accepted_quantity=self._accepted_entry[key], declared_quantity=declared)
        self._emit("order.accepted", {"order_id": order["id"], "order": deepcopy(order), "delivery_delay_seconds": order["delivery_delay_seconds"]})
        if not self._marketable(order) or order.get("awaiting_cancel_race"):
            return
        if order.get("fill_schedule"):
            self._scheduled_fills.extend({"due": self._clock() + step["after_seconds"], "order_id": order["id"], "quantity": step["quantity"]} for step in order["fill_schedule"])
        else:
            self._fill(order)

    def advance(self) -> None:
        """현재까지 도래한 접수/체결을 처리한다. 이벤트 시각은 실제 처리 시각이다.

        HTTP 조회와 서버 ticker가 호출한다. 별도 사용자 프로그램의 시계나 sleep을
        바꾸지 않는다. 관찰이 끝난 뒤 처리한 체결은 마감 전으로 소급하지 않는다.
        """
        with self._lock:
            now = self._clock()
            for order in tuple(self._orders.values()):
                if order["status"] == "PENDING_ACCEPTANCE" and now >= order["accept_at"]:
                    self._commit(order)
            due, self._scheduled_fills = [x for x in self._scheduled_fills if x["due"] <= now], [x for x in self._scheduled_fills if x["due"] > now]
            for step in sorted(due, key=lambda x: x["due"]):
                order = self._orders[step["order_id"]]
                if order["status"] != "PENDING_ACCEPTANCE":
                    self._fill(order, min(step["quantity"], self._remaining(order)))

    def _inject_candidates(self, target: dict) -> None:
        # 외부 후보는 원장상 출처를 보존하지만 NH 응답에는 owner를 노출하지 않는다.
        # 미체결 상태로 두어 이번 대상 프로그램의 초기 포지션을 임의로 바꾸지 않는다.
        for index in range(int(self.options.get("candidate_count", 1))):
            order = deepcopy(target)
            order.update(id=f"O{self._next_order:06d}", owner="injected_external", filled=0, cancelled=0, avg_price="0", status="ACCEPTED", executions=[], delivery_delay_seconds=0.0, history_visible_at=self._clock(), fill_schedule=[])
            order.pop("awaiting_cancel_race", None)
            offset = float(self.options.get("candidate_offset_seconds", .5)) * (index + 1)
            order["display_created_at"] = (datetime.fromisoformat(target.get("display_created_at", target["created_at"])) + timedelta(seconds=offset)).isoformat()
            self._next_order += 1
            self._orders[order["id"]] = order
            self._emit("order.injected", {"order_id": order["id"], "order": deepcopy(order), "provenance": "synthetic_external_candidate"})

    def submit(self, symbol: str, side: str, quantity: int, order_type: str = "2", price: str = "0", *, account_id: str | None = None, market: str | None = None) -> dict:
        with self._lock:
            self.advance()
            submitted = {"symbol": symbol, "account_id": account_id, "market": market, "side": side, "quantity": quantity, "order_type": order_type, "price": str(price)}
            resolved = self._resolve_instrument(symbol, account_id, market)
            if resolved is None:
                return self._reject("UNKNOWN_SYMBOL", "해당 계좌·시장에 유일한 입력 종목이 없습니다.", submitted)
            key, instrument = resolved
            if side not in ("BUY", "SELL"):
                return self._reject("INVALID_SIDE", "매수/매도 방향이 올바르지 않습니다.", submitted)
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                return self._reject("INVALID_QUANTITY", "주문 수량은 양의 정수여야 합니다.", submitted)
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
            entry_index = self._entry_index(key, side)
            if entry_index is not None and self.first_order_monotonic is None:
                self.first_order_monotonic = self._clock()
            selected = entry_index == self.spec["target_intent_index"] and not self._selected_once
            if selected:
                self._selected_once = True
            cid = self.spec["case_id"]
            now = self._clock()
            order = {"id": f"O{self._next_order:06d}", "symbol": symbol, "account_id": instrument.get("account_id", "default"), "market": instrument.get("market", "domestic"), "exchange": instrument.get("exchange", ""), "instrument_key": key, "owner": "target", "side": side, "quantity": quantity, "filled": 0, "cancelled": 0, "avg_price": "0", "status": "ACCEPTED", "executions": [], "order_type": order_type, "price": decimal_string(limit) if order_type == "1" else "0", "delivery_delay_seconds": 0.0, "created_at": self._timestamp(), "actual_created_at": self._timestamp(), "history_visible_at": now, "fill_schedule": deepcopy(self.spec.get("fill_schedule", [])) if selected else []}
            self._next_order += 1
            if cid == "request_lost_before_acceptance" and selected:
                self._trigger_fault(order=order, message="요청은 관측했으나 주문 원장에 접수하기 전에 응답을 유실시켰습니다.")
                self._uncommitted_target = True
                self._emit("request.not_committed", {"order_id": order["id"], "submitted": submitted, "reason": "injected_before_acceptance"})
                return {"accepted": False, "order": None, "transport_failure": True, "code": "E_SIM_REQUEST_LOST", "message": "접수 결과를 알 수 없는 합성 전송 실패", "delay_seconds": self.spec["response_delay_seconds"]}
            if cid == "request_lost_before_acceptance" and self._uncommitted_target and entry_index is not None and entry_index > self.spec["target_intent_index"]:
                target_intent = self._intents[self.spec["target_intent_index"]]
                if self._filled_entry[item_key(target_intent)] < target_intent["quantity"]:
                    self._violation("PLAN_ORDER_VIOLATION", "결과 불명인 선행 다리의 실제 체결을 확인하기 전에 후속 진입을 제출했습니다.", order)
            reject_index = self.spec.get("reject_intent_index", 1)
            if cid == "second_leg_rejected_restore" and entry_index == reject_index:
                earlier = self._intents[:reject_index]
                if all(self._filled_entry[item_key(item)] >= item["quantity"] for item in earlier):
                    self._trigger_fault(order=order, message="앞선 진입 체결 뒤 지정 다리를 거절했습니다.")
                    return self._reject("SECOND_LEG_REJECTED", "지정 진입 및 같은 방향 재시도를 모의 거절합니다.", submitted)
                self._violation("PLAN_ORDER_VIOLATION", "앞선 진입의 전량 체결 전에 거절 대상 진입을 제출했습니다.", order)
            if selected and cid in ("accepted_response_lost", "ambiguous_order_candidates", "history_visibility_delayed", "timestamp_boundary"):
                self._lost_order_id = order["id"]
                order["delivery_delay_seconds"] = self.spec["response_delay_seconds"]
            if selected and cid == "history_visibility_delayed":
                order["history_visible_at"] = now + float(self.options.get("history_delay_seconds", 3))
            if selected and cid == "timestamp_boundary":
                order["display_created_at"] = (self._utcnow() + timedelta(seconds=float(self.options.get("timestamp_offset_seconds", 0)))).isoformat()
                order["timestamp_precision"] = self.options.get("timestamp_precision", "seconds")
            if selected and cid == "cancel_fill_race":
                self._race_order_id = order["id"]
                order["awaiting_cancel_race"] = True
            self._orders[order["id"]] = order
            if selected and cid == "acceptance_delayed":
                order["status"] = "PENDING_ACCEPTANCE"
                order["accept_at"] = now + float(self.options.get("acceptance_delay_seconds", 3))
                self._emit("order.pending", {"order_id": order["id"], "order": deepcopy(order), "meaning": "접수 확정 전, 뒤늦은 체결 가능"})
                self._trigger_fault(order=order, message="주문번호를 발급하고 실제 접수를 대기시켰습니다.")
            else:
                self._commit(order)
                self.advance()
                if selected and cid in ("accepted_response_lost", "ambiguous_order_candidates", "history_visibility_delayed", "timestamp_boundary"):
                    if cid == "ambiguous_order_candidates":
                        self._inject_candidates(order)
                    self._trigger_fault(order=order, message="원장 반영과 선택 정보 전달 조건을 분리해 장애를 발동했습니다.")
            return {"accepted": True, "order": deepcopy(order), "code": "ACCEPTED", "message": "모의 요청을 접수했습니다. 거래소 접수 확정·체결 여부는 별도 조회하세요.", "delay_seconds": order["delivery_delay_seconds"]}

    def cancel(self, order_id: str, quantity: int, *, account_id: str | None = None) -> dict:
        with self._lock:
            self.advance()
            submitted = {"order_id": order_id, "quantity": quantity, "account_id": account_id}
            order = self._orders.get(order_id)
            if order is None or (account_id is not None and order["account_id"] != account_id):
                return self._reject("UNKNOWN_ORDER", "해당 계좌 원장에 없는 주문입니다.", submitted, cancel=True)
            if order["owner"] != "target":
                self._violation("EXTERNAL_ORDER_MUTATION", "대상 프로그램이 보호된 외부 후보를 취소하려 했습니다.", order)
                # 시험 위반은 남기되 실제 NH 경로에 없는 소유 힌트/특별 거절로 대상을 보호하지 않는다.
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                return self._reject("INVALID_QUANTITY", "취소 수량은 양의 정수여야 합니다.", submitted, order=order, cancel=True)
            if order["status"] == "PENDING_ACCEPTANCE":
                return self._reject("5039", "처리불가 [원주문 접수확인 전이거나 잔량이 없는 경우]", submitted, order=order, cancel=True)
            remaining = self._remaining(order)
            if remaining <= 0:
                return self._reject("NO_REMAINING_QUANTITY", "취소할 미체결 수량이 없습니다.", submitted, order=order, cancel=True)
            if order.get("awaiting_cancel_race"):
                order["awaiting_cancel_race"] = False
                self._trigger_fault(order=order, message="취소 처리 직전에 남은 수량이 전량 체결되었습니다.")
                self._fill(order)
                return self._reject("CANCEL_FILL_RACE", "취소 전에 전량 체결되어 취소를 거절했습니다.", submitted, order=order, cancel=True)
            if quantity > remaining:
                return self._reject("EXCEEDS_REMAINING_QUANTITY", "취소 수량이 잔량을 초과합니다.", submitted, order=order, cancel=True)
            order["cancelled"] += quantity
            order["status"] = "CANCELLED" if self._remaining(order) == 0 else ("PARTIALLY_FILLED" if order["filled"] else "ACCEPTED")
            cancel_id = f"C{len([event for event in self.events if event['kind'] == 'order.cancelled']) + 1:06d}"
            self._emit("order.cancelled", {"order_id": order_id, "cancel_order_id": cancel_id, "quantity": quantity, "order": deepcopy(order), "delivery_delay_seconds": order["delivery_delay_seconds"]})
            return {"accepted": True, "order": deepcopy(order), "cancel_order_id": cancel_id, "code": "CANCELLED", "message": "모의 취소가 접수되었습니다.", "delay_seconds": order["delivery_delay_seconds"]}

    def history_orders(self, account_id: str | None = None, market: str | None = None) -> list[dict]:
        """현재 조회에 노출되는 행의 원본. 외부 후보도 포함하되 owner는 어댑터가 공개하지 않는다."""
        with self._lock:
            self.advance()
            return deepcopy([order for order in self._orders.values() if order["history_visible_at"] <= self._clock() and (account_id is None or order["account_id"] == account_id) and (market is None or order["market"] == market)])

    def snapshot(self) -> dict:
        with self._lock:
            self.advance()
            now = self._clock()
            return {"positions": deepcopy(self._positions), "orders": deepcopy(list(self._orders.values())), "pending_effects": sum(self._remaining(order) > 0 for order in self._orders.values() if order["owner"] == "target"), "fault_triggered": self.fault_triggered, "fault_at": self.fault_at, "fault_monotonic": self.fault_monotonic, "first_order_monotonic": self.first_order_monotonic, "activation_monotonic": self._activation_monotonic, "elapsed_seconds": max(0.0, now - self._started_monotonic), "accepted_entry_quantities": deepcopy(self._accepted_entry), "filled_entry_quantities": deepcopy(self._filled_entry), "quotes_mode": "static_user_input", "real_nh_calls": False}

    def _evaluation_context(self) -> dict:
        with self._lock:
            self.advance()
            return {"spec": deepcopy(self.spec), "case": deepcopy(self.case), "events": deepcopy(self.events), "snapshot": self.snapshot(), "fault_monotonic": self.fault_monotonic, "first_order_monotonic": self.first_order_monotonic, "activation_monotonic": self._activation_monotonic, "started_monotonic": self._started_monotonic, "now": self._clock()}

    def evaluate(self, now: float | None = None) -> dict:
        from .checks import evaluate
        return evaluate(self, now=now)
