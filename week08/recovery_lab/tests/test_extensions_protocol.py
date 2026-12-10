"""확장 프로토콜의 경계 검사. 실제 NH 인증·주문은 전혀 호출하지 않는다.

임의 종목과 가짜 계좌는 각 시험 입력에만 둔다. 서버가 이를 미리 안다고
가정하지 않고, 공개 NH 응답에 시험 정답(owner 등)이 섞이지 않는지 확인한다.
"""
import json
import time
from copy import deepcopy
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.nh_protocol import _order_rows, _o1, _time_text
from backend.app.run_service import RunManager, redact


def declaration(case="normal_hold", *, accounts=False, quantity=2):
    item = {"symbol": "TEST-SAME", "name": "사용자가 제공한 시험 종목", "tick_size": ".25",
            "multiplier": "5", "last": "100", "bid": "99.75", "ask": "100.25",
            "orderable_quantity": 10, "last_trade_date": "2032-12-31", "initial_position": 0, "bars": []}
    instruments = [item]
    intents = [{"symbol": item["symbol"], "side": "BUY", "quantity": quantity}]
    if accounts:
        item.update(account_id="USER-D", market="domestic")
        other = {**deepcopy(item), "account_id": "USER-O", "market": "overseas", "exchange": "FUSER"}
        instruments.append(other)
        intents[0]["account_id"] = "USER-D"
        intents.append({"symbol": other["symbol"], "account_id": "USER-O", "side": "BUY", "quantity": quantity})
    return {"case_id": case, "title": "프로토콜 경계", "observation_seconds": 1,
            "activation_timeout_seconds": 20, "client_timeout_seconds": .01,
            "response_delay_seconds": .03, "target_intent_index": 0,
            "goal": "hold_declared" if case == "normal_hold" else "restore_initial",
            "instruments": instruments, "intents": intents}


def prepare(client, raw):
    response = client.post("/api/runs", json=raw)
    assert response.status_code == 200, response.text
    run_id = response.json()["id"]
    assert client.post(f"/api/runs/{run_id}/arm").status_code == 200
    return run_id, client.get(f"/api/runs/{run_id}/client-config").json()


def auth(client, config):
    response = client.post("/auth-service/v1/token", data={"grant_type": "client_credentials",
                           "appkey": config["app_key"], "appsecret": config["app_secret"]})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def domestic_order(client, headers, quantity=2):
    return client.post("/trade/v1/domestic/order", headers=headers, json={"sym": "TEST-SAME", "trd_div": "1",
                       "ord_tp_cd": "2", "ord_qty": str(quantity), "ord_pric": "0", "exec_cnd_cd": "1"})


def test_domestic_history_exposes_each_fill_once_with_native_time():
    order = {"id": "O1", "symbol": "S", "side": "BUY", "created_at": "2032-01-01T00:00:00.125+00:00",
             "quantity": 3, "filled": 3, "cancelled": 0, "avg_price": "100", "status": "FILLED",
             "owner": "target", "history_visible_at": 123, "executions": [
                 {"id": "E1", "quantity": 1, "price": "99"}, {"id": "E2", "quantity": 2, "price": "100.5"}]}
    rows = _order_rows(order)
    assert [r["occurs1_exec_qty"] for r in rows] == ["1", "2"]
    assert {r["occurs1_exch_exec_no"] for r in rows} == {"E1", "E2"}
    assert all(r["occurs1_exch_rcv_tm"] == "090000" for r in rows)
    assert "owner" not in json.dumps(rows) and "history_visible_at" not in json.dumps(rows)
    assert rows == _order_rows(order)  # 재조회가 새 체결번호를 만들어 내지 않는다.


def test_overseas_cumulative_history_and_cancel_notice_follow_observed_profile():
    order = {"id": "O7", "symbol": "S", "side": "SELL", "market": "overseas",
             "created_at": "2032-01-01T00:00:00+00:00", "quantity": 3, "filled": 2,
             "cancelled": 1, "avg_price": "100", "status": "CANCELLED", "order_type": "1",
             "executions": [{"id": "E1", "quantity": 1, "price": "100"}, {"id": "E2", "quantity": 1, "price": "100"}]}
    rows = _order_rows(order, "overseas")
    assert len(rows) == 1 and rows[0]["occurs1_exec_qty"] == "2"
    assert rows[0]["occurs1_ord_rcv_tm"] == "20320101090000"
    notice = _o1({"at": order["created_at"], "kind": "order.cancelled",
                  "data": {"order": order, "cancel_order_id": "C1"}}, "overseas")
    assert notice["body"]["ord_no"] == "C1"
    assert notice["body"]["org_ord_no"] == "O7" and notice["body"]["mod_tp"] == "3"
    unfilled = {**order, "filled": 0, "executions": []}
    assert _order_rows(unfilled, "overseas") == []


def test_same_symbol_two_accounts_and_market_tokens_are_isolated(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run_id, config = prepare(client, declaration(accounts=True))
        hd = auth(client, config["accounts"]["USER-D"])
        ho = auth(client, config["accounts"]["USER-O"])
        assert domestic_order(client, hd).json()["ord_no"]
        assert client.post("/trade/v1/overseas/order-history", headers=ho, json={}).json()["Occurs1"] == []
        response = client.post("/trade/v1/overseas/order", headers=ho, json={"qt_div_cd": "1", "sym": "TEST-SAME",
                    "trd_div_cd": "1", "glb_ord_tp_cd": "1", "ord_qty": "2", "ord_pric": "0", "org_ord_no": "0"})
        assert response.json()["err_cd"] == "00000"
        for market, headers, field in (("domestic", hd, "occurs1_trd_div"), ("overseas", ho, "occurs1_trd_tp")):
            rows = client.post(f"/trade/v1/{market}/open-interest", headers=headers, json={}).json()["Occurs1"]
            assert len(rows) == 1 and rows[0]["occurs1_opint_qty"] == "2" and rows[0][field] == "1"
        bad = client.post("/trade/v1/overseas/order-history", headers=hd, json={})
        assert bad.status_code == 403
        view = client.get(f"/api/runs/{run_id}").json()
        assert view["ledger"]["positions"] == {"USER-D::TEST-SAME": 2, "USER-O::TEST-SAME": 2}


def test_history_visibility_delay_does_not_hide_authoritative_balance(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        raw = declaration("history_visibility_delayed")
        raw["fault_options"] = {"history_delay_seconds": 30}
        run_id, config = prepare(client, raw)
        headers = auth(client, config["paper"])
        assert domestic_order(client, headers).json()["ord_no"]
        history = client.post("/trade/v1/domestic/order-history", headers=headers, json={}).json()
        balance = client.post("/trade/v1/domestic/open-interest", headers=headers, json={}).json()
        assert history["Occurs1"] == [] and balance["Occurs1"][0]["occurs1_opint_qty"] == "2"
        runtime = client.app.state.manager.get(run_id)
        assert runtime.engine.snapshot()["orders"][0]["filled"] == 2


def test_expected_transport_fault_creates_no_order_and_is_not_tool_error(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run_id, config = prepare(client, declaration("request_lost_before_acceptance"))
        headers = auth(client, config["paper"])
        response = domestic_order(client, headers)
        assert response.status_code == 503
        view = client.get(f"/api/runs/{run_id}").json()
        assert view["fault"]["triggered"] and view["ledger"]["orders"] == []
        assert view["verdict"] != "ERROR"


def test_all_account_credentials_and_unexpected_secret_fields_are_redacted(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run_id, config = prepare(client, declaration(accounts=True))
        tokens = []
        for item in config["accounts"].values():
            headers = auth(client, item)
            tokens.append(headers["Authorization"].split(" ", 1)[1])
        events = json.dumps(client.get(f"/api/runs/{run_id}/events").json())
        for item in config["accounts"].values():
            assert item["app_key"] not in events and item["app_secret"] not in events
        assert all(token not in events for token in tokens)
        view = client.get(f"/api/runs/{run_id}").json()
        assert "execution_manifest" in view and view["execution_manifest"]["target_command"] is None
        assert all(item["status"] == "unverified" for item in view["observability"]["unverified"])
    assert redact({"cookie": "SENSITIVE", "nested": {"api_key": "SENSITIVE"}}) == {"cookie": "[REDACTED]", "nested": {"api_key": "[REDACTED]"}}


def test_timestamp_display_changes_only_at_explicit_precision_variant():
    instant = "2032-01-01T00:00:00.999+00:00"
    assert _time_text(instant, "domestic") == "090000"
    assert _time_text(instant, "domestic", {"timestamp_precision": "milliseconds"}) == "090000999"


def test_account_context_resolvers_and_one_time_ws_keys_without_transport():
    # 이벤트 루프·소켓 없이 순수 인증 연결 규칙을 검사한다. HTTP/WS 통합 시험을
    # 대신했다고 보고하지 않고 각 계좌로의 연결 및 키 소비만 확인한다.
    run = SimpleNamespace(id="R", active=True, primary_account_id="D", auth_contexts={
        "D": {"app_key": "KD", "app_secret": "SD", "token": "TD"},
        "O": {"app_key": "KO", "app_secret": "SO", "token": "TO"},
    })
    manager = RunManager.__new__(RunManager)
    manager.runs, manager.ws_keys = {"R": run}, {}
    assert manager.resolve_credentials_context("KD", "SD") == (run, "D")
    assert manager.resolve_credentials_context("KO", "SO") == (run, "O")
    assert manager.resolve_credentials_context("KD", "SO") is None
    assert manager.resolve_token_context("TO") == (run, "O")
    key = manager.issue_ws_key(run, "O")
    assert manager.resolve_ws_key_context(key) == (run, "O")
    assert manager.resolve_ws_key_context(key) is None
    run.active = False
    assert manager.resolve_token_context("TD") is None


def test_nested_secret_field_redaction_is_shared_with_runtime():
    payload = {"cookie": "DO-NOT-STORE", "nested": {"api_key": "DO-NOT-STORE", "token": "DO-NOT-STORE"}}
    saved = json.dumps(redact(payload))
    assert "DO-NOT-STORE" not in saved and saved.count("[REDACTED]") == 3
