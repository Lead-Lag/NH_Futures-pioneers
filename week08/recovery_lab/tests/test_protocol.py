"""Transport compatibility checks using the real deterministic ledger."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from starlette.websockets import WebSocketDisconnect

from backend.app.domain import RunEngine
from backend.app.nh_protocol import create_nh_router


def make_spec(case_id="normal_hold", delay=0.0):
    return {
        "case_id": case_id, "title": "Transport fixture", "observation_seconds": 1,
        "activation_timeout_seconds": 10, "client_timeout_seconds": 0.05,
        "response_delay_seconds": delay, "target_intent_index": 0,
        "goal": "hold_declared" if case_id == "normal_hold" else "restore_initial",
        "instruments": [{
            "symbol": "USER_SYMBOL", "name": "User supplied", "tick_size": "0.25",
            "multiplier": "5", "last": "10.25", "bid": "10", "ask": "10.5",
            "orderable_quantity": 12, "last_trade_date": "2030-03-14",
            "initial_position": 0, "bars": [],
        }],
        "intents": [{"symbol": "USER_SYMBOL", "side": "BUY", "quantity": 2}],
    }


class Runtime:
    def __init__(self, spec):
        self.id, self.spec, self.state = "protocol-fixture", spec, "ARMED"
        self.events, self.queues = [], []
        self.engine = RunEngine(spec, self.record)
        self.seen = False

    @property
    def active(self):
        return self.state in {"ARMED", "OBSERVING", "FINISHING"}

    def first_seen(self):
        self.seen = True

    def touch(self):
        pass

    def record(self, kind, data):
        event = {"id": f"event-{len(self.events) + 1}", "seq": len(self.events) + 1,
                 "at": datetime.now(timezone.utc).isoformat(), "kind": kind,
                 "data": deepcopy(data)}
        self.events.append(event)
        for queue, loop in list(self.queues):
            loop.call_soon_threadsafe(queue.put_nowait, deepcopy(event))
        return event

    def subscribe(self):
        queue = asyncio.Queue()
        self.queues.append((queue, asyncio.get_running_loop()))
        return queue

    def unsubscribe(self, queue):
        self.queues = [(item, loop) for item, loop in self.queues if item is not queue]


class Manager:
    def __init__(self, runtime):
        self.runtime = runtime

    def resolve_credentials(self, key, secret):
        return self.runtime if self.runtime.active and (key, secret) == ("fixture-app-key", "fixture-app-secret") else None

    def resolve_token(self, token):
        return self.runtime if self.runtime.active and token == "fixture-token" else None

    def issue_token(self, runtime):
        return {"access_token": "fixture-token", "token_type": "Bearer", "expires_in": 3600}

    def issue_ws_key(self, runtime):
        return "fixture-ws-key"

    def resolve_ws_key(self, key):
        return self.runtime if self.runtime.active and key == "fixture-ws-key" else None


def setup_app(spec=None):
    runtime = Runtime(spec or make_spec())
    app = FastAPI()
    app.include_router(create_nh_router(Manager(runtime)))
    return app, runtime


AUTH = {"Authorization": "Bearer fixture-token"}
ORDER = {"sym": "USER_SYMBOL", "trd_div": "1", "ord_qty": "2",
         "ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1"}


def post(client, api, body):
    return client.post(f"/trade/v1/domestic/{api}", headers=AUTH, json=body)


def initialize_ws(ws):
    ws.send_json({"header": {"api_ver": "1", "action": "0"},
                  "body": {"action_code": "session_init", "session_token": "fixture-token"}})
    assert ws.receive_json() == {"code": "INIT", "msg": "INIT_SUCCESS"}


def subscribe(ws, action_code, symbol=""):
    ws.send_json({"header": {"api_ver": "1", "action": "A"},
                  "body": {"action_code": action_code, "action_sym": symbol}})
    response = ws.receive_json()
    assert response["code"] == "RT_INIT"


def next_action(ws, code):
    for _ in range(20):
        message = ws.receive_json()
        if message.get("header", {}).get("action_code") == code:
            return message
    raise AssertionError(f"No {code} message received")


def test_form_authentication_and_all_persisted_credentials_are_redacted():
    app, runtime = setup_app()
    with TestClient(app) as client:
        assert client.post("/auth-service/v1/token", json={"appkey": "fixture-app-key"}).status_code == 400
        response = client.post("/auth-service/v1/token", data={
            "appkey": "fixture-app-key", "appsecret": "fixture-app-secret", "grant_type": "client_credentials"})
        assert response.status_code == 200
        assert response.json()["access_token"] == "fixture-token"
        assert client.get("/permission/v1/web-socket-key", headers=AUTH).json()["access_key"] == "fixture-ws-key"
        assert client.get("/permission/v1/web-socket-key").status_code == 401
    saved = json.dumps(runtime.events)
    for secret in ("fixture-app-key", "fixture-app-secret", "fixture-token", "fixture-ws-key"):
        assert secret not in saved
    assert "[REDACTED]" in saved
    assert runtime.seen
    assert all(event["data"]["client_receipt"] == "unknown" for event in runtime.events if event["kind"] == "http.response.attempt")


def test_nh_price_fields_cumulative_history_and_signed_positions():
    app, runtime = setup_app()
    with TestClient(app) as client:
        price = post(client, "price", {"sym": "USER_SYMBOL"}).json()
        assert price["mltplr"] == "5"
        assert price["lst_trd_dt"] == "20300314"
        assert (price["last_pric"], price["bid_pric"], price["ask_pric"]) == ("10.25", "10", "10.5")
        assert post(client, "orderable-quantity", {"sym": "USER_SYMBOL"}).json()["ord_psb_qty"] == "12"
        order_id = post(client, "order", ORDER).json()["ord_no"]
        history = post(client, "order-history", {"nxt_key": ""}).json()
        assert (history["nxt_key"], history["nrec"]) == ("", "1")
        row = history["Occurs1"][0]
        assert (row["occurs1_ord_no"], row["occurs1_exec_qty"], row["occurs1_avg_exec_pric"]) == (order_id, "2", "10.5")
        assert post(client, "order-history", {}).json()["Occurs1"][0]["occurs1_exch_exec_no"] == row["occurs1_exch_exec_no"]
        assert post(client, "open-interest", {}).json()["Occurs1"] == [{
            "occurs1_sym": "USER_SYMBOL", "occurs1_opint_qty": "2", "occurs1_trd_div": "1"}]
        # NH's existing client pads a cancellation's original order number.
        cancelled = post(client, "cancel", {"sym": "USER_SYMBOL", "trd_div": "1",
                                              "ord_qty": "2", "org_ord_no": order_id.zfill(10)}).json()
        assert cancelled["msg_cd"]  # Already-filled cancellation is a business failure.
        assert runtime.engine.snapshot()["positions"] == {"USER_SYMBOL": 2}
        post(client, "order", {**ORDER, "trd_div": "2", "ord_qty": "3"})
        assert post(client, "open-interest", {}).json()["Occurs1"] == [{
            "occurs1_sym": "USER_SYMBOL", "occurs1_opint_qty": "1", "occurs1_trd_div": "2"}]


def test_historical_bars_are_only_the_supplied_rows_and_absence_is_informational():
    spec = make_spec()
    app, runtime = setup_app(spec)
    query = {"sym": "USER_SYMBOL", "inq_strt_dt": "20261204", "inq_ed_dt": "20261204",
             "strt_tm": "080000", "ed_tm": "115959", "dcnt": "1", "nxt_key": "99999999", "req_qty": "300"}
    with TestClient(app) as client:
        empty = post(client, "chart-minute", query).json()
        assert empty["Occurs1"] == [] and empty["nrec"] == "0"
        assert "No historical bars" in empty["simulation_note"]
        issue = next(event for event in runtime.events if event["kind"] == "issue.reported")
        assert issue["data"]["code"] == "I_SIM_NO_HISTORY" and issue["data"]["severity"] == "info"
        spec["instruments"][0]["bars"] = [
            {"start": "2026-12-04T09:00:00+09:00", "open": "10", "high": "10.5", "low": "10", "close": "10.25", "volume": 7},
            {"start": "2026-12-04T09:01:00+09:00", "open": "10.25", "high": "10.5", "low": "10", "close": "10.5", "volume": 9},
        ]
        first = post(client, "chart-minute", {**query, "req_qty": "1"}).json()
        assert first["Occurs1"][0]["occurs1_exch_tm"] == "090100"
        assert first["Occurs1"][0]["occurs1_cum_trd_qty"] == "9"
        second = post(client, "chart-minute", {**query, "req_qty": "1", "nxt_key": first["nxt_key"]}).json()
        assert second["Occurs1"][0]["occurs1_exch_tm"] == "090000" and second["nxt_key"] == ""
        assert post(client, "chart-minute", {**query, "strt_tm": "090100"}).json()["nrec"] == "1"


def test_standard_limit_order_and_padded_cancel_preserve_the_original_ledger_row():
    app, runtime = setup_app()
    with TestClient(app) as client:
        accepted = post(client, "order", {**ORDER, "ord_tp_cd": "1", "ord_pric": "10.25"}).json()
        original_id = accepted["ord_no"]
        assert accepted["msg_cd"] == "" and original_id
        assert runtime.engine.snapshot()["positions"] == {"USER_SYMBOL": 0}
        cancel = post(client, "cancel", {"sym": "USER_SYMBOL", "trd_div": "1",
                                         "ord_qty": "2", "org_ord_no": original_id.zfill(10)}).json()
        assert cancel["msg_cd"] == "" and cancel["ord_no"] != original_id
        history = post(client, "order-history", {}).json()["Occurs1"]
        assert len(history) == 1
        assert (history[0]["occurs1_ord_no"], history[0]["occurs1_exec_qty"], history[0]["occurs1_cxl_qty"]) == (original_id, "0", "2")
        assert post(client, "open-interest", {}).json()["Occurs1"] == []


def test_unsupported_requests_are_explicit_and_do_not_submit_orders():
    app, runtime = setup_app()
    with TestClient(app) as client:
        assert post(client, "modify", {}).json()["errorCode"] == "E_SIM_UNSUPPORTED_API"
        # 해외 경로는 8주차에 추가됐다. 국내 토큰으로 해외 계좌 범위를 쓰려는
        # 요청은 여전히 거절하며, API 미지원과 계좌·시장 불일치를 구별한다.
        assert client.post("/trade/v1/overseas/order", headers=AUTH, json={}).json()["errorCode"] == "E_SIM_ACCOUNT_MARKET_MISMATCH"
        assert client.get("/trade/v1/domestic/price", headers=AUTH).json()["errorCode"] == "E_SIM_UNSUPPORTED_API"
        assert post(client, "price", {"sym": "NOT_SUPPLIED"}).json()["errorCode"] == "E_SIM_UNSUPPORTED_SYMBOL"
        depth = post(client, "price-bid", {"sym": "USER_SYMBOL"})
        assert depth.status_code == 400 and depth.json()["errorCode"] == "E_SIM_UNSUPPORTED_DEPTH"
        assert "Occurs1" not in depth.json()
        for execution in ("2", "3"):
            assert post(client, "order", {**ORDER, "exec_cnd_cd": execution}).json()["msg_cd"] == "E_SIM_UNSUPPORTED_EXECUTION"
        assert post(client, "order", {**ORDER, "ord_tp_cd": "7"}).json()["msg_cd"] == "E_SIM_UNSUPPORTED_ORDER_TYPE"
        assert post(client, "chart-minute", {"sym": "USER_SYMBOL", "dcnt": "5"}).json()["errorCode"] == "E_SIM_UNSUPPORTED_INTERVAL"
    assert runtime.engine.snapshot()["orders"] == []


def test_delayed_ack_commits_before_wait_and_allows_concurrent_reconciliation():
    app, runtime = setup_app(make_spec("accepted_response_lost", 0.25))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            pending = asyncio.create_task(client.post("/trade/v1/domestic/order", headers=AUTH, json=ORDER))
            deadline = time.monotonic() + 1
            while not runtime.engine.fault_triggered and time.monotonic() < deadline:
                await asyncio.sleep(0.002)
            assert runtime.engine.snapshot()["positions"]["USER_SYMBOL"] == 2
            assert not pending.done()
            history = await client.post("/trade/v1/domestic/order-history", headers=AUTH, json={})
            assert history.json()["Occurs1"][0]["occurs1_exec_qty"] == "2"
            assert not pending.done()
            assert (await pending).json()["ord_no"]

    asyncio.run(exercise())
    assert any(event["kind"] == "http.response.delayed" for event in runtime.events)
    assert all(event["data"]["client_receipt"] == "unknown" for event in runtime.events if event["kind"] == "http.response.attempt")


def test_websocket_session_static_ka_and_domain_o1_match_nh_fields():
    app, runtime = setup_app()
    with TestClient(app) as client:
        with client.websocket_connect("/trade/ws-stream?access_key=fixture-ws-key") as ws:
            initialize_ws(ws)
            subscribe(ws, "KA", "USER_SYMBOL")
            subscribe(ws, "O1")
            assert runtime.ws_connected is True and runtime.ws_subscriptions == ["O1", "USER_SYMBOL"]
            order_id = post(client, "order", ORDER).json()["ord_no"]
            accepted, filled = next_action(ws, "O1"), next_action(ws, "O1")
            assert accepted["body"]["ord_no"] == order_id and accepted["body"]["ord_sts"] == "1"
            assert filled["body"]["ord_sts"] == "6"
            assert (filled["body"]["exec_qty"], filled["body"]["per_exec_qty"], filled["body"]["exec_pric"]) == ("2", "2", "10.5")
            assert filled["body"]["exec_no"] and filled["body"]["rem_ord_qty"] == "0"
            quote = next_action(ws, "KA")
            assert quote["body"]["last_pric"] == "10.25" and quote["body"]["exec_qty"] == "0"
            assert quote["body"]["synthetic"] is True
            assert len(quote["body"]["exch_tm"]) == 6
    assert runtime.queues == []
    assert runtime.ws_connected is False and runtime.ws_subscriptions == []
    saved = json.dumps(runtime.events)
    assert "fixture-token" not in saved and "fixture-ws-key" not in saved


def test_repeated_websocket_disconnects_release_queues_and_connection_state():
    # ASGI 연결 종료의 상위 취소와 서버 worker 취소가 겹쳐도 매회 종료돼야 한다.
    # 일회용 키 자체의 검사는 별도 실제 Runtime 검사에서 수행한다.
    app, runtime = setup_app()
    with TestClient(app) as client:
        for _ in range(10):
            with client.websocket_connect("/trade/ws-stream?access_key=fixture-ws-key") as ws:
                initialize_ws(ws)
                subscribe(ws, "O1")
            assert runtime.queues == []
            assert runtime.ws_connected is False and runtime.ws_subscriptions == []


def test_only_selected_orders_o1_is_delayed_other_orders_still_publish():
    app, runtime = setup_app(make_spec("accepted_response_lost", 0.3))
    with TestClient(app) as client:
        with client.websocket_connect("/trade/ws-stream?access_key=fixture-ws-key") as ws:
            initialize_ws(ws)
            subscribe(ws, "O1")
            with ThreadPoolExecutor(max_workers=1) as pool:
                lost_response = pool.submit(post, client, "order", ORDER)
                deadline = time.monotonic() + 1
                while not runtime.engine.fault_triggered and time.monotonic() < deadline:
                    time.sleep(0.002)
                assert runtime.engine.fault_triggered
                recovery_id = post(client, "order", {**ORDER, "trd_div": "2"}).json()["ord_no"]
                assert next_action(ws, "O1")["body"]["ord_no"] == recovery_id
                assert next_action(ws, "O1")["body"]["ord_no"] == recovery_id
                delayed_id = lost_response.result(timeout=2).json()["ord_no"]
                assert next_action(ws, "O1")["body"]["ord_no"] == delayed_id
                assert next_action(ws, "O1")["body"]["ord_no"] == delayed_id


def test_ws_token_must_match_and_closed_run_stops_delivery():
    app, runtime = setup_app()
    with TestClient(app) as client:
        with client.websocket_connect("/trade/ws-stream?access_key=fixture-ws-key") as ws:
            ws.send_json({"header": {"action": "0"}, "body": {"action_code": "session_init", "session_token": "wrong-token"}})
            assert ws.receive_json()["msg"] == "INIT_FAIL"
        with client.websocket_connect("/trade/ws-stream?access_key=fixture-ws-key") as ws:
            initialize_ws(ws)
            runtime.state = "FINISHED"
            try:
                ws.receive_json()
            except WebSocketDisconnect as closed:
                assert closed.code == 1008
            else:
                raise AssertionError("A closed run kept its WebSocket alive")
        assert post(client, "price", {"sym": "USER_SYMBOL"}).status_code == 401
