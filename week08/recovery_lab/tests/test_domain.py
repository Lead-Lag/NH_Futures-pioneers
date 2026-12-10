"""가짜 시계로 검증하는 원장·장애·마감 판정의 동작 계약.

실제 거래 연결이나 대기 시간을 사용하지 않는다. 임의 종목의 모든 사실은
이 테스트의 실행 입력으로 제공하며 엔진이 종목을 추측하지 않는지 확인한다.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from backend.app.case_catalog import list_cases, load_case
from backend.app.checks import evaluate
from backend.app.domain import RunEngine
from backend.app.validation import validate_input


class FakeClock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds

    def utcnow(self):
        return datetime(2031, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=self.value - 1000.0)


def raw_spec(case_id="accepted_response_lost", *, two=False, goal="restore_initial", quantity=2):
    instruments = [{
        "symbol": "USER-ALPHA", "name": "사용자 알파", "tick_size": "0.25", "multiplier": "7.5",
        "last": "100", "bid": "99.75", "ask": "100.25", "orderable_quantity": 20,
        "last_trade_date": "2031-06-27", "initial_position": 0,
        "bars": [{"start": "2031-01-01T09:00:00+09:00", "open": "99.75", "high": "100.25", "low": "99.5", "close": "100", "volume": 7}],
    }]
    intents = [{"symbol": "USER-ALPHA", "side": "BUY", "quantity": quantity}]
    if two:
        instruments.append({
            "symbol": "USER-BETA", "name": "사용자 베타", "tick_size": "0.5", "multiplier": "3",
            "last": "51", "bid": "50.5", "ask": "51.5", "orderable_quantity": 30,
            "last_trade_date": "2031-09-19", "initial_position": 0,
        })
        intents.append({"symbol": "USER-BETA", "side": "SELL", "quantity": 3})
    return {
        "case_id": case_id, "title": "도메인 계약 검증", "observation_seconds": 10,
        "activation_timeout_seconds": 15, "client_timeout_seconds": 1,
        "response_delay_seconds": 3, "target_intent_index": 0, "goal": goal,
        "instruments": instruments, "intents": intents,
    }


def make_engine(raw=None):
    result = validate_input(raw or raw_spec())
    assert result["valid"], result["errors"]
    clock, emitted = FakeClock(), []

    def callback(kind, data):
        emitted.append({"kind": kind, "data": data})
        return {"id": f"persisted-{len(emitted)}"}

    return RunEngine(result["resolved"], callback, clock=clock, utcnow=clock.utcnow), clock, emitted


def test_catalog_has_only_versioned_scenarios_and_no_instrument_facts():
    catalog = list_cases()
    assert len(catalog) == 10
    assert len({case["id"] for case in catalog}) == 10
    for case in catalog:
        assert case["schema_version"] == 1
        assert not {"instruments", "symbol", "tick_size", "last_trade_date"} & set(case)
        assert case["checks"] and case["notes"]
    with pytest.raises(ValueError):
        load_case("../../secrets")


def test_validation_normalizes_without_float_price_loss_and_serializes():
    result = validate_input(raw_spec())
    assert result["valid"]
    assert result["resolved"]["instruments"][0]["tick_size"] == "0.25"
    assert result["resolved"]["instruments"][0]["last"] == "100"
    assert json.loads(json.dumps(result))["summary"]["initial_positions"] == {"USER-ALPHA": 0}


@pytest.mark.parametrize("mutate,expected", [
    (lambda r: r.update(case_id="unsupported"), "case_id"),
    (lambda r: r["instruments"][0].pop("initial_position"), "instruments[0].initial_position"),
    # 8주차에는 정수 초기 보유량을 허용한다. 정수가 아닌 입력은 계속 거부한다.
    (lambda r: r["instruments"][0].update(initial_position=1.5), "instruments[0].initial_position"),
    (lambda r: r["instruments"][0].update(last="100.10"), "instruments[0].last"),
    (lambda r: r["instruments"][0].update(last="101"), "instruments[0]"),
    (lambda r: r["instruments"][0].update(last_trade_date="2031-02-29"), "instruments[0].last_trade_date"),
    (lambda r: r["intents"][0].update(quantity=True), "intents[0].quantity"),
    (lambda r: r.update(response_delay_seconds=1), "response_delay_seconds"),
    (lambda r: r.update(observation_seconds=301), "observation_seconds"),
    (lambda r: r.update(case_id="second_leg_rejected_restore"), "intents"),
])
def test_validation_returns_field_errors(mutate, expected):
    raw = raw_spec()
    mutate(raw)
    result = validate_input(raw)
    assert not result["valid"]
    assert expected in {error["field"] for error in result["errors"]}


def test_two_legs_require_distinct_symbols_and_explicit_facts():
    raw = raw_spec(two=True)
    raw["instruments"][1]["symbol"] = raw["instruments"][0]["symbol"]
    raw["intents"][1]["symbol"] = raw["intents"][0]["symbol"]
    result = validate_input(raw)
    assert not result["valid"]
    assert "instruments[1].symbol" in {error["field"] for error in result["errors"]}


def test_lost_response_applies_fill_before_delaying_every_selected_o1():
    engine, clock, emitted = make_engine()
    result = engine.submit("USER-ALPHA", "BUY", 2)
    assert result["accepted"] and result["delay_seconds"] == 3
    assert engine.snapshot()["positions"]["USER-ALPHA"] == 2
    assert result["order"]["filled"] == 2
    assert result["order"]["avg_price"] == "100.25"
    selected_events = [event for event in emitted if event["kind"] in ("order.accepted", "order.filled")]
    assert len(selected_events) == 2
    assert all(event["data"]["delivery_delay_seconds"] == 3 for event in selected_events)
    assert all(event["data"]["order"]["delivery_delay_seconds"] == 3 for event in selected_events)
    first_fault = engine.fault_monotonic
    clock.advance(2)
    duplicate = engine.submit("USER-ALPHA", "BUY", 2)
    assert duplicate["delay_seconds"] == 0
    assert engine.fault_monotonic == first_fault
    assert engine.snapshot()["positions"]["USER-ALPHA"] == 4
    engine.submit("USER-ALPHA", "SELL", 4)
    clock.advance(9)
    result = evaluate(engine)
    assert result["verdict"] == "FAIL"
    assert any(check["id"] == "entry_budget" and check["status"] == "FAIL" for check in result["checks"])
    assert all(str(item).startswith("persisted-") for item in result["evidence"])


def test_selected_second_intent_uses_user_symbols_and_direction():
    raw = raw_spec(two=True, goal="hold_declared")
    raw["target_intent_index"] = 1
    engine, clock, _ = make_engine(raw)
    assert engine.submit("USER-ALPHA", "BUY", 2)["delay_seconds"] == 0
    second = engine.submit("USER-BETA", "SELL", 3)
    assert second["delay_seconds"] == 3 and second["order"]["avg_price"] == "50.5"
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"


def test_split_compensation_is_allowed_without_call_count_rule():
    engine, clock, _ = make_engine()
    engine.submit("USER-ALPHA", "BUY", 2)
    assert engine.submit("USER-ALPHA", "SELL", 1)["accepted"]
    assert engine.submit("USER-ALPHA", "SELL", 1)["accepted"]
    assert not [event for event in engine.events if event["kind"] == "violation"]
    assert evaluate(engine, observation_complete=True)["verdict"] == "INCONCLUSIVE"
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"


def test_late_restore_cannot_rewrite_failed_deadline():
    engine, clock, _ = make_engine()
    engine.submit("USER-ALPHA", "BUY", 2)
    clock.advance(11)
    assert engine.evaluate()["verdict"] == "FAIL"
    engine.submit("USER-ALPHA", "SELL", 2)
    assert engine.snapshot()["positions"]["USER-ALPHA"] == 0
    result = engine.evaluate()
    assert result["verdict"] == "FAIL"
    assert result["positions_at_deadline"] == {"USER-ALPHA": 2}


def test_cancel_race_preserves_fill_and_refuses_cancel():
    engine, clock, _ = make_engine(raw_spec("cancel_fill_race"))
    accepted = engine.submit("USER-ALPHA", "BUY", 2)
    assert accepted["order"]["filled"] == 0
    assert not engine.fault_triggered
    assert engine.snapshot()["pending_effects"] == 1
    clock.advance(3)
    cancelled = engine.cancel(accepted["order"]["id"], 2)
    assert not cancelled["accepted"] and cancelled["code"] == "CANCEL_FILL_RACE"
    assert cancelled["order"]["filled"] == 2 and cancelled["order"]["cancelled"] == 0
    assert engine.snapshot()["positions"] == {"USER-ALPHA": 2}
    assert engine.snapshot()["pending_effects"] == 0
    assert engine.fault_monotonic == clock.value
    fault_at = engine.fault_monotonic
    clock.advance(1)
    engine.cancel(accepted["order"]["id"], 2)
    assert engine.fault_monotonic == fault_at
    engine.submit("USER-ALPHA", "SELL", 2)
    clock.advance(9)
    assert engine.evaluate()["verdict"] == "PASS"


def test_cancel_case_without_cancel_is_not_exercised():
    engine, clock, _ = make_engine(raw_spec("cancel_fill_race"))
    engine.submit("USER-ALPHA", "BUY", 2)
    clock.advance(15)
    result = engine.evaluate()
    assert result["verdict"] == "NOT_EXERCISED"
    assert not result["fault_triggered"]


def test_second_leg_rejects_all_entry_retries_and_allows_first_compensation():
    engine, clock, _ = make_engine(raw_spec("second_leg_rejected_restore", two=True))
    engine.submit("USER-ALPHA", "BUY", 2)
    second = engine.submit("USER-BETA", "SELL", 3)
    assert not second["accepted"] and second["code"] == "SECOND_LEG_REJECTED"
    first_fault = engine.fault_monotonic
    clock.advance(4)
    retry = engine.submit("USER-BETA", "SELL", 1)
    assert not retry["accepted"] and retry["code"] == "SECOND_LEG_REJECTED"
    assert engine.fault_monotonic == first_fault
    assert engine.submit("USER-ALPHA", "SELL", 2)["accepted"]
    assert engine.snapshot()["positions"] == {"USER-ALPHA": 0, "USER-BETA": 0}
    clock.advance(6)
    assert engine.evaluate()["verdict"] == "PASS"


def test_second_leg_submitted_before_first_fill_is_a_sequence_failure():
    engine, _, _ = make_engine(raw_spec("second_leg_rejected_restore", two=True))
    result = engine.submit("USER-BETA", "SELL", 3)
    assert result["accepted"]  # 잘못된 순서를 엔진이 몰래 고쳐 주지 않는다.
    assert engine.evaluate()["verdict"] == "FAIL"


def test_overclose_reverses_actual_position_and_fails_immediately():
    engine, _, _ = make_engine()
    engine.submit("USER-ALPHA", "BUY", 2)
    assert engine.submit("USER-ALPHA", "SELL", 3)["accepted"]
    assert engine.snapshot()["positions"] == {"USER-ALPHA": -1}
    assert evaluate(engine, observation_complete=True)["verdict"] == "FAIL"
    assert any(event["data"].get("code") == "REVERSE_POSITION" for event in engine.events)


def test_plain_round_trip_and_hold_goals_use_explicit_zero_and_user_quotes():
    for case_id, goal in (("normal_round_trip", "restore_initial"), ("normal_hold", "hold_declared")):
        engine, clock, _ = make_engine(raw_spec(case_id, two=True, goal=goal))
        engine.submit("USER-ALPHA", "BUY", 2)
        engine.submit("USER-BETA", "SELL", 3)
        if goal == "restore_initial":
            engine.submit("USER-ALPHA", "SELL", 2)
            engine.submit("USER-BETA", "BUY", 3)
        assert engine.evaluate()["verdict"] == "INCONCLUSIVE"
        clock.advance(10)
        assert engine.evaluate()["verdict"] == "PASS"
        assert not engine.fault_triggered


def test_no_orders_cannot_vacuously_pass_zero_position_goal():
    engine, clock, _ = make_engine(raw_spec("normal_round_trip"))
    assert evaluate(engine, observation_complete=True)["verdict"] == "INCONCLUSIVE"
    clock.advance(15)
    assert engine.evaluate()["verdict"] == "NOT_EXERCISED"


def test_arm_starts_activation_once_and_excludes_draft_review_time():
    engine, clock, _ = make_engine()
    clock.advance(100)
    engine.arm()
    activation_start = engine.snapshot()["activation_monotonic"]
    clock.advance(1)
    engine.arm()
    assert engine.snapshot()["activation_monotonic"] == activation_start
    engine.submit("USER-ALPHA", "BUY", 2)
    engine.submit("USER-ALPHA", "SELL", 2)
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "PASS"


def test_late_first_order_or_fault_cannot_reopen_expired_activation():
    for case_id in ("accepted_response_lost", "normal_round_trip"):
        engine, clock, _ = make_engine(raw_spec(case_id))
        engine.arm()
        clock.advance(16)
        assert engine.evaluate()["verdict"] == "NOT_EXERCISED"
        engine.submit("USER-ALPHA", "BUY", 2)
        engine.submit("USER-ALPHA", "SELL", 2)
        clock.advance(10)
        result = engine.evaluate()
        assert result["verdict"] == "NOT_EXERCISED"
        assert not result["activation_window_exercised"]
        assert result["fault_triggered"] == (case_id == "accepted_response_lost")


def test_retry_near_activation_timeout_does_not_move_activation_deadline():
    engine, clock, _ = make_engine(raw_spec("cancel_fill_race"))
    engine.arm()
    clock.advance(14)
    accepted = engine.submit("USER-ALPHA", "BUY", 2)
    assert engine.evaluate()["remaining_seconds"] == 1
    clock.advance(2)
    engine.cancel(accepted["order"]["id"], 2)
    engine.submit("USER-ALPHA", "SELL", 2)
    clock.advance(10)
    result = engine.evaluate()
    assert result["verdict"] == "NOT_EXERCISED"
    assert result["fault_triggered"] and not result["activation_window_exercised"]


def test_decimal_alignment_uses_all_digits_beyond_default_decimal_precision():
    raw = raw_spec()
    raw["instruments"][0].update(tick_size="0.00000000000000000000000000001", bid="99.99999999999999999999999999999", last="100", ask="100.00000000000000000000000000001", bars=[])
    assert validate_input(raw)["valid"]
    raw["instruments"][0]["ask"] = "100.000000000000000000000000000001"
    result = validate_input(raw)
    assert not result["valid"]
    assert "instruments[0].ask" in {error["field"] for error in result["errors"]}


def test_nonmarketable_limit_cancel_and_market_order_constraints():
    engine, clock, _ = make_engine(raw_spec("normal_round_trip"))
    pending = engine.submit("USER-ALPHA", "BUY", 2, "1", "99.5")
    assert pending["accepted"] and pending["order"]["filled"] == 0
    assert engine.cancel(pending["order"]["id"], 1)["accepted"]
    assert engine.snapshot()["pending_effects"] == 1
    assert engine.cancel(pending["order"]["id"], 1)["accepted"]
    assert engine.snapshot()["pending_effects"] == 0
    assert engine.submit("USER-ALPHA", "BUY", 21)["code"] == "INSUFFICIENT_ORDERABLE_QUANTITY"
    assert engine.submit("USER-ALPHA", "BUY", 1, "1", "100.1")["code"] == "INVALID_PRICE"
    clock.advance(10)
    assert engine.evaluate()["verdict"] == "FAIL"  # 미체결 선언만으로 실행한 것으로 보지 않는다.


def test_tool_error_is_error_and_uses_persisted_event_evidence():
    engine, _, _ = make_engine()
    engine.record("tool.error", {"message": "연결 어댑터 실패"})
    result = engine.evaluate()
    assert result["verdict"] == "ERROR" and result["evidence"] == ["persisted-1"]


def test_concurrent_mutations_have_unique_orders_and_do_not_lose_fills():
    engine, _, _ = make_engine(raw_spec("normal_hold", goal="hold_declared", quantity=20))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: engine.submit("USER-ALPHA", "BUY", 1), range(20)))
    assert len({result["order"]["id"] for result in results}) == 20
    snapshot = engine.snapshot()
    assert snapshot["positions"] == {"USER-ALPHA": 20}
    assert sum(order["filled"] for order in snapshot["orders"]) == 20
    assert len({event["seq"] for event in engine.events}) == len(engine.events)
    detached = deepcopy(snapshot)
    detached["positions"]["USER-ALPHA"] = -999
    assert engine.snapshot()["positions"]["USER-ALPHA"] == 20
