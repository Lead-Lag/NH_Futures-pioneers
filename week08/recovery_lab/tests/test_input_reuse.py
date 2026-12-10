"""입력 불러오기가 과거 원장·인증을 재사용하지 않는지 실제 관리 API로 검사한다."""
from copy import deepcopy
from datetime import date, timedelta
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app


def trial_input():
    return {"case_id": "normal_round_trip", "title": "다시 사용할 입력", "goal": "restore_initial",
        "observation_seconds": 1, "activation_timeout_seconds": 10, "client_timeout_seconds": .2,
        "response_delay_seconds": .7, "target_intent_index": 0,
        "instruments": [{"account_id": "my_test", "market": "domestic", "exchange": "",
            "symbol": "USER_TEST", "name": "직접 제공한 종목", "tick_size": "0.5", "multiplier": "3",
            "last": "20", "bid": "19.5", "ask": "20.5", "orderable_quantity": 5, "initial_position": 0,
            "bars": [{"start": "2026-12-10T09:00:00+09:00", "open": 20, "high": 20.5,
                "low": 19.5, "close": 20, "volume": 2}]}],
        "intents": [{"account_id": "my_test", "symbol": "USER_TEST", "side": "BUY", "quantity": 1}]}


def authenticate(client, run_id):
    assert client.post(f"/api/runs/{run_id}/arm").status_code == 200
    config = client.get(f"/api/runs/{run_id}/client-config").json()
    token = client.post("/auth-service/v1/token", data={"grant_type": "client_credentials",
        "appkey": config["paper"]["app_key"], "appsecret": config["paper"]["app_secret"]}).json()["access_token"]
    return {"Authorization": "Bearer " + token}


def test_previous_input_is_read_only_and_excludes_unknown_nested_settings(tmp_path):
    raw = trial_input()
    raw["connection"] = {"app_key": "DO_NOT_REUSE"}
    raw["instruments"][0]["app_secret"] = "DO_NOT_REUSE"
    raw["instruments"][0]["bars"][0]["access_token"] = "DO_NOT_REUSE"
    raw["intents"][0]["order_id"] = "DO_NOT_REUSE"
    raw["fault_options"] = {"timestamp_precision": "seconds", "unexpected": "DO_NOT_REUSE"}
    raw["fill_schedule"] = [{"after_seconds": 0, "quantity": 1, "server_order": "DO_NOT_REUSE"}]
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/runs", json=raw)
        assert response.status_code == 200, response.text
        run = response.json()
        runtime = client.app.state.manager.get(run["id"])
        before_auth = deepcopy(runtime.auth_contexts)
        before_events = client.get(f"/api/runs/{run['id']}/events").json()
        loaded = client.get(f"/api/runs/{run['id']}/input")
        assert loaded.status_code == 200
        value = loaded.json()["input"]
        assert "DO_NOT_REUSE" not in json.dumps(value)
        assert value["instruments"][0]["bars"][0]["volume"] == 2
        assert value["fill_schedule"] == [{"after_seconds": 0, "quantity": 1}]
        assert value["intents"] == trial_input()["intents"]
        assert runtime.state == "DRAFT" and runtime.auth_contexts == before_auth
        assert len(client.get("/api/runs").json()["runs"]) == 1
        assert client.get(f"/api/runs/{run['id']}/events").json() == before_events
        # 수정할 수 있도록 복사된 입력이지, 이전 원장이나 저장 입력에 대한 참조가 아니다.
        value["instruments"][0]["last"] = "999"
        assert client.get(f"/api/runs/{run['id']}/input").json()["input"]["instruments"][0]["last"] == "20"


def test_previous_input_survives_restart_without_reactivating_old_trial(tmp_path):
    raw = trial_input()
    with TestClient(create_app(tmp_path)) as client:
        run = client.post("/api/runs", json=raw).json()
        old_id = run["id"]
    with TestClient(create_app(tmp_path)) as client:
        loaded = client.get(f"/api/runs/{old_id}/input")
        assert loaded.status_code == 200 and loaded.json()["input"] == raw
        assert client.get(f"/api/runs/{old_id}").json()["state"] == "ERROR"
        assert old_id not in client.app.state.manager.runs
        assert client.get("/api/runs/not-present/input").status_code == 404


@pytest.mark.parametrize("expiry", [None, ""])
def test_absent_optional_expiry_is_not_invented(tmp_path, expiry):
    raw = trial_input()
    raw["instruments"][0]["last_trade_date"] = expiry
    with TestClient(create_app(tmp_path)) as client:
        preview = client.post("/api/runs/preview", json=raw).json()
        assert preview["valid"] is True
        assert preview["resolved"]["instruments"][0]["last_trade_date"] is None
        run = client.post("/api/runs", json=raw).json()
        headers = authenticate(client, run["id"])
        price = client.post("/trade/v1/domestic/price", headers=headers, json={"sym": "USER_TEST"}).json()
        assert price["lst_trd_dt"] == price["rem_dy"] == ""
        assert "not supplied" in price["simulation_note"]
        assert client.get(f"/api/runs/{run['id']}").json()["issues"] == []


def test_omitted_expiry_does_not_block_normal_order_recovery(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        raw = trial_input()
        assert client.post("/api/runs/preview", json=raw).json()["valid"] is True
        run = client.post("/api/runs", json=raw).json()
        headers = authenticate(client, run["id"])
        for side in ("1", "2"):
            reply = client.post("/trade/v1/domestic/order", headers=headers, json={"sym": "USER_TEST",
                "trd_div": side, "ord_qty": "1", "ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1"})
            assert reply.status_code == 200 and reply.json()["ord_no"]
        time.sleep(1.05)
        result = client.post(f"/api/runs/{run['id']}/finalize").json()
        assert result["verdict"] == "PASS", result
        assert result["ledger"]["positions"] == {"my_test::USER_TEST": 0}


def test_supplied_expiry_remains_exact_and_invalid_dates_are_rejected(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        for expiry in ("2026-02-30", "20261210", [], True):
            raw = trial_input()
            raw["instruments"][0]["last_trade_date"] = expiry
            result = client.post("/api/runs/preview", json=raw).json()
            assert result["valid"] is False
            assert any(error["field"].endswith(".last_trade_date") for error in result["errors"])
        expiry = date.today() + timedelta(days=17)
        raw = trial_input()
        raw["instruments"][0]["last_trade_date"] = expiry.isoformat()
        run = client.post("/api/runs", json=raw).json()
        headers = authenticate(client, run["id"])
        result = client.post("/trade/v1/domestic/price", headers=headers, json={"sym": "USER_TEST"}).json()
        assert result["lst_trd_dt"] == expiry.strftime("%Y%m%d")
        assert int(result["rem_dy"]) in (16, 17, 18)  # 테스트 호스트와 KST 날짜 경계 허용
        assert "simulation_note" not in result
