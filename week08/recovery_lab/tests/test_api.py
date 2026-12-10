"""설정 선택부터 보고서까지 관리 API를 통과하는 통합 검사.

실제 키·NH 서버를 사용하지 않습니다. 임의의 종목 사실도 테스트 입력에
모두 적어서 누락값이 예전 주차의 값으로 채워지지 않는지 확인합니다.
"""
import json
import time

from fastapi.testclient import TestClient

from backend.app.main import create_app


def user_input(case="normal_round_trip"):
    return {
        "case_id": case, "title": "사용자 입력 API 검사",
        "observation_seconds": 1, "activation_timeout_seconds": 0.15,
        "client_timeout_seconds": 0.1, "response_delay_seconds": 0.4,
        "target_intent_index": 0, "goal": "restore_initial",
        "instruments": [{"symbol": "CLIENT_DEFINED", "name": "사용자 <script>정보</script>",
                         "tick_size": "0.5", "multiplier": "3", "last": "20", "bid": "19.5", "ask": "20.5",
                         "orderable_quantity": 10, "last_trade_date": "2030-12-12", "initial_position": 0}],
        "intents": [{"symbol": "CLIENT_DEFINED", "side": "BUY", "quantity": 2}],
    }


def prepare(client, raw=None):
    response = client.post("/api/runs", json=raw or user_input())
    assert response.status_code == 200, response.text
    run = response.json()
    assert client.post(f"/api/runs/{run['id']}/arm").status_code == 200
    config = client.get(f"/api/runs/{run['id']}/client-config").json()
    token = client.post("/auth-service/v1/token", data={
        "grant_type": "client_credentials", "appkey": config["paper"]["app_key"], "appsecret": config["paper"]["app_secret"],
    }).json()["access_token"]
    return run, config, {"Authorization": "Bearer " + token}


def test_no_hidden_input_defaults_and_case_catalog(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/health").json()["real_nh_calls"] is False
        assert len(client.get("/api/cases").json()["cases"]) == 10
        result = client.post("/api/runs/preview", json={"case_id": "normal_hold"}).json()
        assert result["valid"] is False
        assert any(error["field"] == "instruments" for error in result["errors"])
        assert client.post("/api/runs", json={}).status_code == 422


def test_injected_external_order_is_labeled_injected_not_target_observation(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        raw = user_input("ambiguous_order_candidates")
        run, _, headers = prepare(client, raw)
        client.post("/trade/v1/domestic/order", headers=headers, json={
            "sym": "CLIENT_DEFINED", "trd_div": "1", "ord_qty": "2", "ord_tp_cd": "2", "ord_pric": "0"})
        events = client.get(f"/api/runs/{run['id']}/events").json()["events"]
        injected = [event for event in events if event["kind"] == "order.injected"]
        assert len(injected) == 1 and injected[0]["origin"] == "injected"


def test_round_trip_reports_have_evidence_and_redact_credentials(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run, config, headers = prepare(client)
        for side in ("1", "2"):
            response = client.post("/trade/v1/domestic/order", headers=headers, json={
                "sym": "CLIENT_DEFINED", "trd_div": side, "ord_qty": "2", "ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1",
            })
            assert response.json()["ord_no"]
        time.sleep(1.05)
        view = client.post(f"/api/runs/{run['id']}/finalize").json()
        assert view["verdict"] == "PASS", view
        assert view["ledger"]["positions"] == {"CLIENT_DEFINED": 0}
        report = client.get(f"/api/runs/{run['id']}/report").json()
        serialized = json.dumps(report)
        assert config["paper"]["app_key"] not in serialized
        assert config["paper"]["app_secret"] not in serialized
        assert headers["Authorization"] not in serialized
        ids = {event["id"] for event in report["events"]}
        assert all(evidence in ids for check in view["checks"] for evidence in check["evidence_ids"])
        html = client.get(f"/api/runs/{run['id']}/report?format=html").text
        assert "<script>정보</script>" not in html
        assert "&lt;script&gt;" in html
        assert (tmp_path / run["id"] / "report.html").exists()
        assert client.post("/trade/v1/domestic/order", headers=headers, json={}).status_code == 401


def test_unexercised_is_not_pass_and_old_keys_do_not_bind_new_run(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run, old_config, headers = prepare(client, user_input("accepted_response_lost"))
        time.sleep(0.2)
        view = client.post(f"/api/runs/{run['id']}/finalize").json()
        assert view["verdict"] == "NOT_EXERCISED"
        newer, new_config, new_headers = prepare(client)
        assert old_config["paper"]["app_key"] != new_config["paper"]["app_key"]
        assert client.post("/trade/v1/domestic/open-interest", headers=headers, json={}).status_code == 401
        assert client.post("/trade/v1/domestic/open-interest", headers=new_headers, json={}).status_code == 200
        assert newer["id"] != run["id"]


def test_unsupported_metadata_is_explicit_not_an_invented_quote(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run, _, headers = prepare(client)
        response = client.post("/trade/v1/domestic/price", headers=headers, json={"sym": "NOT_SUPPLIED"})
        assert response.status_code == 400
        view = client.get(f"/api/runs/{run['id']}").json()
        assert view["verdict"] == "UNSUPPORTED"
        assert "NOT_SUPPLIED" not in view["ledger"]["positions"]


def test_restart_does_not_resume_an_unfinished_simulation(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run, config, _ = prepare(client)
    with TestClient(create_app(tmp_path)) as client:
        saved = client.get(f"/api/runs/{run['id']}").json()
        assert saved["state"] == "ERROR"
        assert saved["verdict"] == "ERROR"
        response = client.post("/auth-service/v1/token", data={"grant_type": "client_credentials", "appkey": config["paper"]["app_key"], "appsecret": config["paper"]["app_secret"]})
        assert response.status_code == 401


def test_finished_cutoff_is_preserved_for_late_transport_records(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        run, _, _ = prepare(client)
        original = client.post(f"/api/runs/{run['id']}/finalize").json()
        runtime = client.app.state.manager.get(run["id"])
        runtime.record("http.response.attempt", {"client_receipt": "unknown", "late": True})
        report = client.get(f"/api/runs/{run['id']}/report").json()
        assert report["observation_cutoff_seq"] == original["cutoff_seq"]
        assert len(report["post_cutoff_events"]) == 1
        assert report["run"]["verdict"] == original["verdict"]


def test_extra_credentials_in_input_are_redacted_in_artifacts(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        raw = user_input()
        raw["unexpected_settings"] = {"app_key": "DO_NOT_STORE_THIS_KEY", "app_secret": "DO_NOT_STORE_THIS_SECRET"}
        run, _, _ = prepare(client, raw)
        report = client.get(f"/api/runs/{run['id']}/report").text
        assert "DO_NOT_STORE_THIS" not in report
        assert "REDACTED" in report


def test_server_stop_after_window_does_not_store_pass_as_error_state(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        raw = user_input("normal_hold")
        raw["goal"] = "hold_declared"
        run, _, headers = prepare(client, raw)
        client.post("/trade/v1/domestic/order", headers=headers, json={"sym": "CLIENT_DEFINED", "trd_div": "1", "ord_qty": "2", "ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1"})
        time.sleep(1.05)
        assert client.get(f"/api/runs/{run['id']}").json()["verdict"] == "PASS"
    with TestClient(create_app(tmp_path)) as client:
        saved = client.get(f"/api/runs/{run['id']}").json()
        assert saved["state"] == "ERROR"
        assert saved["verdict"] == "ERROR"
