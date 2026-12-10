"""실제 로컬 TCP·WebSocket으로 다계좌 격리와 해외 취소 통보를 확인한다.

이 파일의 종목·계좌는 오직 시험 입력이다. 원본 엔진이나 NH 서버를 사용하지
않으며, WebSocket 수신에는 제한 시간을 두어 통보가 빠지면 검사 실패로 끝낸다.
"""
import json
import socket
import threading
import time

import pytest
import requests
import uvicorn
from websockets.sync.client import connect

from backend.app.main import create_app


@pytest.fixture
def lab_transport(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(tmp_path), host="127.0.0.1", port=port, log_level="error"))
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            if requests.get(base + "/api/health", timeout=.2).ok:
                break
        except requests.RequestException:
            time.sleep(.05)
    else:
        raise AssertionError("로컬 서버 시작 실패")
    yield base
    server.should_exit = True
    worker.join(timeout=10)
    assert not worker.is_alive(), "검사 서버가 종료되지 않음"


def declaration():
    instruments, intents = [], []
    for account, market, symbol in (("DESK-D", "domestic", "USER-SAME"),
                                     ("DESK-O", "overseas", "USER-SAME"),
                                     ("DESK-D", "domestic", "USER-THIRD")):
        instruments.append({"account_id": account, "market": market, "exchange": "FUSER" if market == "overseas" else "",
            "symbol": symbol, "name": "명시 입력한 가상 종목", "tick_size": ".25", "multiplier": "5",
            "last": "100", "bid": "99.75", "ask": "100.25", "orderable_quantity": 10,
            "last_trade_date": "2032-12-31", "initial_position": 0})
        intents.append({"account_id": account, "symbol": symbol, "side": "BUY", "quantity": 1})
    return {"case_id": "normal_hold", "title": "실제 로컬 연결 세 다리 두 계좌", "goal": "hold_declared",
            "observation_seconds": 1, "activation_timeout_seconds": 20,
            "client_timeout_seconds": .1, "response_delay_seconds": .3,
            "target_intent_index": 0, "instruments": instruments, "intents": intents}


def prepare(base, raw):
    response = requests.post(base + "/api/runs", json=raw, timeout=5)
    assert response.ok, response.text
    run_id = response.json()["id"]
    assert requests.post(f"{base}/api/runs/{run_id}/arm", timeout=5).ok
    config = requests.get(f"{base}/api/runs/{run_id}/client-config", timeout=5).json()
    tokens = {}
    for account, auth in config["accounts"].items():
        reply = requests.post(base + "/auth-service/v1/token", data={"appkey": auth["app_key"],
            "appsecret": auth["app_secret"], "grant_type": "client_credentials"}, timeout=5)
        assert reply.ok
        tokens[account] = reply.json()["access_token"]
    return run_id, tokens


def websocket(base, token):
    headers = {"Authorization": "Bearer " + token}
    access = requests.get(base + "/permission/v1/web-socket-key", headers=headers, timeout=5).json()["access_key"]
    return connect(base.replace("http://", "ws://") + "/trade/ws-stream?access_key=" + access,
                   open_timeout=3, close_timeout=3, proxy=None)


def initialize(ws, token):
    ws.send(json.dumps({"header": {"action": "0"}, "body": {"action_code": "session_init", "session_token": token}}))
    assert json.loads(ws.recv(timeout=3))["code"] == "INIT"
    ws.send(json.dumps({"header": {"action": "A"}, "body": {"action_code": "O1", "action_sym": ""}}))
    assert json.loads(ws.recv(timeout=3))["code"] == "RT_INIT"


def notice(ws):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        message = json.loads(ws.recv(timeout=max(.01, deadline - time.monotonic())))
        if message.get("header", {}).get("action_code") == "O1":
            return message["body"]
    raise AssertionError("O1 통보 누락")


def test_three_legs_two_accounts_use_real_ws_without_cross_account_notices(lab_transport):
    base = lab_transport
    run_id, tokens = prepare(base, declaration())
    with websocket(base, tokens["DESK-D"]) as wd, websocket(base, tokens["DESK-O"]) as wo:
        initialize(wd, tokens["DESK-D"])
        initialize(wo, tokens["DESK-O"])
        for symbol in ("USER-SAME", "USER-THIRD"):
            response = requests.post(base + "/trade/v1/domestic/order", headers={"Authorization": "Bearer " + tokens["DESK-D"]},
                json={"sym": symbol, "trd_div": "1", "ord_qty": "1", "ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1"}, timeout=5)
            assert response.json()["ord_no"]
            assert notice(wd)["sym"] == symbol
            filled = notice(wd)
            assert filled["ord_sts"] == "6" and len(filled["rcv_tm"]) == 6
        # 다른 계좌의 두 주문은 해외 계좌 통보로 전달되면 안 된다.
        with pytest.raises(TimeoutError):
            wo.recv(timeout=.15)
        reply = requests.post(base + "/trade/v1/overseas/order", headers={"Authorization": "Bearer " + tokens["DESK-O"]},
            json={"qt_div_cd": "1", "sym": "USER-SAME", "trd_div_cd": "1", "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0"}, timeout=5)
        assert reply.json()["err_cd"] == "00000"
        assert notice(wo)["sym"] == "USER-SAME"
        assert len(notice(wo)["rcv_tm"]) == 14
        with pytest.raises(TimeoutError):
            wd.recv(timeout=.15)
        time.sleep(1.05)
        view = requests.post(f"{base}/api/runs/{run_id}/finalize", timeout=5).json()
        assert view["verdict"] == "PASS", view
        assert view["ledger"]["positions"] == {"DESK-D::USER-SAME": 1, "DESK-O::USER-SAME": 1, "DESK-D::USER-THIRD": 1}
        assert view["observability"]["unverified"]


def test_overseas_unfilled_cancel_uses_new_number_and_original_link(lab_transport):
    base = lab_transport
    raw = declaration()
    raw["instruments"], raw["intents"] = [raw["instruments"][1]], [raw["intents"][1]]
    run_id, tokens = prepare(base, raw)
    token = tokens["DESK-O"]
    headers = {"Authorization": "Bearer " + token}
    with websocket(base, token) as ws:
        initialize(ws, token)
        payload = {"qt_div_cd": "1", "sym": "USER-SAME", "trd_div_cd": "1", "glb_ord_tp_cd": "2",
                   "ord_qty": "1", "ord_pric": "99.5", "org_ord_no": "0"}
        original = requests.post(base + "/trade/v1/overseas/order", headers=headers, json=payload, timeout=5).json()["ord_no"]
        assert notice(ws)["ord_no"] == original
        cancelled = requests.post(base + "/trade/v1/overseas/order", headers=headers,
            json={**payload, "qt_div_cd": "3", "org_ord_no": original}, timeout=5).json()["ord_no"]
        confirmation = notice(ws)
        assert confirmation["ord_no"] == cancelled and cancelled != original
        assert confirmation["org_ord_no"] == original and confirmation["mod_tp"] == "3"
        assert confirmation["cxl_qty"] == "1" and confirmation["rem_ord_qty"] == "0"
        history = requests.post(base + "/trade/v1/overseas/order-history", headers=headers, json={}, timeout=5).json()
        assert history["Occurs1"] == []
        view = requests.post(f"{base}/api/runs/{run_id}/finalize", timeout=5).json()
        assert view["verdict"] != "PASS", "체결 없는 취소를 정상 보유 전략 성공으로 바꾸면 안 됨"
