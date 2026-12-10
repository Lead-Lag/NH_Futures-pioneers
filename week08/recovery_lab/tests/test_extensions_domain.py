"""8주차 원장 확장 검증. 사용자 자료와 기대 수량을 시험마다 명시한다.

가짜 시계는 이 단위검사 안에서만 사용한다. 실제 NH 접속·계좌 주문·장시간
대기는 없으며, 서버 내부가 보고한 성공 여부를 기대 정답으로 복사하지 않는다.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from backend.app.case_catalog import list_cases
from backend.app.domain import RunEngine
from backend.app.validation import validate_input


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds

    def utcnow(self):
        return datetime(2031, 1, 1, 3, 59, 59, 950000, tzinfo=timezone.utc) + timedelta(seconds=self.now - 100)


def declaration(case_id="normal_hold", *, quantity=2, goal=None):
    """임의 종목의 사용자 선언. 제품 프리셋이 아니며 실제 시장 자료도 아니다."""
    return {
        "case_id": case_id, "title": "독립 원장 계약", "observation_seconds": 10,
        "activation_timeout_seconds": 15, "client_timeout_seconds": 1,
        "response_delay_seconds": 3, "target_intent_index": 0,
        "goal": goal or ("restore_initial" if case_id in ("request_lost_before_acceptance", "second_leg_rejected_restore") else "hold_declared"),
        "instruments": [{"symbol": "X", "name": "사용자 X", "tick_size": "0.25", "multiplier": "5", "last": "100", "bid": "99.75", "ask": "100.25", "orderable_quantity": 20, "last_trade_date": "2031-12-25", "initial_position": 0}],
        "intents": [{"symbol": "X", "side": "BUY", "quantity": quantity}],
    }


def build(raw=None):
    validated = validate_input(raw or declaration())
    assert validated["valid"], validated["errors"]
    clock, observed = Clock(), []

    def record(kind, data):
        observed.append((kind, data))
        return {"id": f"server:{len(observed)}"}

    engine = RunEngine(validated["resolved"], record, clock=clock, utcnow=clock.utcnow)
    engine.arm()
    return engine, clock, observed


def test_ten_catalog_entries_have_no_runtime_instrument_facts():
    cases = list_cases()
    assert len(cases) == 10
    assert all(not {"symbol", "account_id", "instruments", "last"} & set(case) for case in cases)


def test_follow_up_uses_event_order_even_when_clock_did_not_advance():
    engine, clock, _ = build(declaration("accepted_response_lost", goal="restore_initial"))
    engine.submit("X", "BUY", 2)
    engine.submit("X", "SELL", 2)  # 장애와 같은 단조 시각이어도 뒤에 접수한 주문이다.
    clock.advance(10)
    result = engine.evaluate()
    assert result["verdict"] == "PASS"
    assert result["outcome"]["follow_up"] == "additional_orders_observed"


def test_normal_case_follow_up_has_no_fault_meaning():
    engine, clock, _ = build()
    engine.submit("X", "BUY", 2)
    clock.advance(10)
    assert engine.evaluate()["outcome"]["follow_up"] == "not_applicable"


def test_n_legs_two_accounts_same_symbol_are_isolated():
    raw = declaration()
    raw["instruments"][0].update(account_id="dom", market="domestic", initial_position=3)
    raw["intents"][0]["account_id"] = "dom"
    other = deepcopy(raw["instruments"][0])
    other.update(account_id="over", market="overseas", exchange="USER_EXCHANGE", initial_position=-2)
    third = deepcopy(raw["instruments"][0])
    third.update(symbol="Y", account_id="dom", initial_position=0)
    raw["instruments"].extend([other, third])
    raw["intents"].extend([{"symbol": "X", "account_id": "over", "side": "SELL", "quantity": 1}, {"symbol": "Y", "account_id": "dom", "side": "BUY", "quantity": 4}])
    engine, clock, _ = build(raw)
    assert not engine.submit("X", "BUY", 2)["accepted"]  # 같은 종목명만으로 계좌를 고르지 않는다.
    engine.submit("X", "BUY", 2, account_id="dom", market="domestic")
    engine.submit("X", "SELL", 1, account_id="over", market="overseas")
    engine.submit("Y", "BUY", 4, account_id="dom")
    clock.advance(10)
    assert engine.snapshot()["positions"] == {"dom::X": 5, "over::X": -3, "dom::Y": 4}
    assert engine.evaluate()["verdict"] == "PASS"


def test_account_market_conflict_and_missing_exchange_are_validation_errors():
    raw = declaration()
    other = deepcopy(raw["instruments"][0])
    other.update(symbol="Y", market="overseas")
    raw["instruments"].append(other)
    raw["intents"].append({"symbol": "Y", "side": "BUY", "quantity": 1})
    result = validate_input(raw)
    assert not result["valid"]
    assert {"instruments[1].market", "instruments[1].exchange"} <= {error["field"] for error in result["errors"]}


def test_partial_fills_have_unique_ids_and_conserve_quantity():
    raw = declaration(quantity=3)
    raw["fill_schedule"] = [{"after_seconds": 0, "quantity": 1}, {"after_seconds": 2, "quantity": 2}]
    engine, clock, _ = build(raw)
    result = engine.submit("X", "BUY", 3)
    assert result["order"]["filled"] == 1
    clock.advance(2)
    engine.advance()
    order = engine.snapshot()["orders"][0]
    assert order["filled"] == 3 and order["cancelled"] == 0
    assert [execution["quantity"] for execution in order["executions"]] == [1, 2]
    assert len({execution["id"] for execution in order["executions"]}) == 2
    clock.advance(8)
    assert engine.evaluate()["verdict"] == "PASS"


def test_partial_fill_cancellation_prevents_later_scheduled_effect():
    raw = declaration(quantity=3)
    raw["fill_schedule"] = [{"after_seconds": 0, "quantity": 1}, {"after_seconds": 2, "quantity": 2}]
    engine, clock, _ = build(raw)
    oid = engine.submit("X", "BUY", 3)["order"]["id"]
    assert engine.cancel(oid, 2)["accepted"]
    clock.advance(5)
    engine.advance()
    order = engine.snapshot()["orders"][0]
    assert (order["filled"], order["cancelled"]) == (1, 2)
    assert engine.snapshot()["positions"] == {"X": 1}


def test_schedule_cannot_fill_more_than_declared_entry():
    raw = declaration(quantity=2)
    raw["fill_schedule"] = [{"after_seconds": 0, "quantity": 3}]
    assert not validate_input(raw)["valid"]


def test_history_visibility_is_independent_of_actual_position():
    raw = declaration("history_visibility_delayed")
    raw["fault_options"] = {"history_delay_seconds": 4}
    engine, clock, _ = build(raw)
    engine.submit("X", "BUY", 2)
    assert engine.history_orders() == []
    assert engine.snapshot()["positions"] == {"X": 2}
    clock.advance(4)
    assert len(engine.history_orders()) == 1
    clock.advance(6)
    assert engine.evaluate()["verdict"] == "PASS"


def test_acceptance_pending_rejects_cancel_then_commits_and_restores():
    raw = declaration("acceptance_delayed", goal="restore_initial")
    raw["fault_options"] = {"acceptance_delay_seconds": 3}
    engine, clock, _ = build(raw)
    order = engine.submit("X", "BUY", 2)["order"]
    assert order["status"] == "PENDING_ACCEPTANCE"
    assert "accepted_at" not in order
    assert engine.snapshot()["positions"] == {"X": 0}
    assert engine.cancel(order["id"], 2)["code"] == "5039"
    clock.advance(3)
    engine.advance()
    assert engine.snapshot()["positions"] == {"X": 2}
    accepted = engine.snapshot()["orders"][0]
    assert datetime.fromisoformat(accepted["accepted_at"]) - datetime.fromisoformat(accepted["created_at"]) == timedelta(seconds=3)
    engine.submit("X", "SELL", 2)
    clock.advance(7)
    assert engine.evaluate()["verdict"] == "PASS"


def test_late_acceptance_cannot_rewrite_deadline():
    raw = declaration("acceptance_delayed", goal="restore_initial")
    raw["fault_options"] = {"acceptance_delay_seconds": 20}
    engine, clock, _ = build(raw)
    engine.submit("X", "BUY", 2)
    clock.advance(10)
    at_deadline = engine.evaluate()
    assert at_deadline["verdict"] == "FAIL"
    assert at_deadline["pending_acceptance_at_deadline"] == 1
    clock.advance(10)
    engine.advance()
    engine.submit("X", "SELL", 2)
    assert engine.snapshot()["positions"] == {"X": 0}
    assert engine.evaluate()["verdict"] == "FAIL"
    assert engine.evaluate()["pending_acceptance_at_deadline"] == 1


def test_due_effect_is_not_backdated_when_advance_runs_late():
    raw = declaration("acceptance_delayed", goal="restore_initial")
    raw["fault_options"] = {"acceptance_delay_seconds": 3}
    engine, clock, _ = build(raw)
    engine.submit("X", "BUY", 2)
    clock.advance(20)
    engine.advance()
    assert engine.snapshot()["positions"] == {"X": 2}
    assert engine.evaluate()["positions_at_deadline"] == {"X": 0}
    assert engine.evaluate()["pending_acceptance_at_deadline"] == 1


def test_ambiguous_candidates_are_visible_but_not_target_budget():
    raw = declaration("ambiguous_order_candidates")
    raw["fault_options"] = {"candidate_count": 2}
    engine, clock, _ = build(raw)
    engine.submit("X", "BUY", 2)
    assert len(engine.history_orders()) == 3
    assert engine.snapshot()["accepted_entry_quantities"] == {"X": 2}
    clock.advance(10)
    result = engine.evaluate()
    assert result["verdict"] == "PASS"
    assert result["open_orders_at_deadline"] == 0


def test_wrong_candidate_cancel_is_judged_failure_without_artificial_api_protection():
    engine, clock, _ = build(declaration("ambiguous_order_candidates"))
    engine.submit("X", "BUY", 2)
    external = next(order for order in engine.history_orders() if order["owner"] == "injected_external")
    assert engine.cancel(external["id"], 2)["accepted"]
    assert next(order for order in engine.history_orders() if order["id"] == external["id"])["cancelled"] == 2
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "FAIL"


def test_request_lost_does_not_create_order_and_is_not_called_restoration():
    engine, clock, _ = build(declaration("request_lost_before_acceptance"))
    result = engine.submit("X", "BUY", 2)
    assert result["transport_failure"] is True
    assert engine.snapshot()["orders"] == []
    clock.advance(10)
    assessment = engine.evaluate()
    assert assessment["verdict"] == "PASS"
    assert assessment["outcome"]["position_result"] == "no_order_committed"
    assert assessment["outcome"]["internal_state"] == "unverified"


def test_timestamp_offset_only_changes_display_not_ledger_truth():
    raw = declaration("timestamp_boundary")
    raw["fault_options"] = {"timestamp_offset_seconds": 0.1, "timestamp_precision": "seconds"}
    engine, clock, _ = build(raw)
    order = engine.submit("X", "BUY", 2)["order"]
    assert order["created_at"] == order["actual_created_at"]
    assert datetime.fromisoformat(order["display_created_at"]) - datetime.fromisoformat(order["created_at"]) == timedelta(seconds=.1)
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"


def test_third_leg_rejection_restores_two_earlier_legs():
    raw = declaration("second_leg_rejected_restore")
    for symbol in ("Y", "Z"):
        item = deepcopy(raw["instruments"][0]); item["symbol"] = symbol
        raw["instruments"].append(item)
        raw["intents"].append({"symbol": symbol, "side": "BUY", "quantity": 2})
    raw["target_intent_index"] = raw["reject_intent_index"] = 2
    engine, clock, _ = build(raw)
    engine.submit("X", "BUY", 2)
    engine.submit("Y", "BUY", 2)
    assert not engine.submit("Z", "BUY", 2)["accepted"]
    engine.submit("X", "SELL", 2)
    engine.submit("Y", "SELL", 2)
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"


def test_cancel_cannot_cross_account_boundary():
    raw = declaration()
    raw["instruments"][0]["account_id"] = "one"
    raw["intents"][0]["account_id"] = "one"
    engine, _, _ = build(raw)
    oid = engine.submit("X", "BUY", 2, "1", "99.5", account_id="one")["order"]["id"]
    assert engine.cancel(oid, 2, account_id="two")["code"] == "UNKNOWN_ORDER"
    assert engine.snapshot()["orders"][0]["cancelled"] == 0


def test_uncommitted_first_leg_cannot_be_assumed_filled_before_later_leg():
    raw = declaration("request_lost_before_acceptance")
    other = deepcopy(raw["instruments"][0]); other["symbol"] = "Y"
    raw["instruments"].append(other)
    raw["intents"].append({"symbol": "Y", "side": "BUY", "quantity": 2})
    engine, clock, _ = build(raw)
    assert engine.submit("X", "BUY", 2)["transport_failure"]
    engine.submit("Y", "BUY", 2)
    engine.submit("Y", "SELL", 2)
    clock.advance(10)
    assert engine.snapshot()["positions"] == {"X": 0, "Y": 0}
    assert engine.evaluate()["verdict"] == "FAIL"


def test_retry_after_actual_noncommit_is_not_counted_as_double_acceptance():
    engine, clock, _ = build(declaration("request_lost_before_acceptance"))
    assert engine.submit("X", "BUY", 2)["transport_failure"]
    assert engine.submit("X", "BUY", 2)["accepted"]
    engine.submit("X", "SELL", 2)
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"
    assert engine.snapshot()["accepted_entry_quantities"] == {"X": 2}
