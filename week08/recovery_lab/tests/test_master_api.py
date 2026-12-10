"""보관 목록 조회와 실제 시험 등록을 혼동하지 않는지 관리 API에서 확인한다."""
from fastapi.testclient import TestClient

from backend.app.main import create_app


def manual_input():
    return {"case_id": "normal_hold", "title": "마스터 밖 사용자 종목", "goal": "hold_declared",
        "observation_seconds": 1, "activation_timeout_seconds": 10, "client_timeout_seconds": .1,
        "response_delay_seconds": .3, "target_intent_index": 0,
        "instruments": [{"symbol": "NOT-IN-MASTER", "name": "명시 입력", "tick_size": "0.25", "multiplier": "5",
            "last": "100", "bid": "99.75", "ask": "100.25", "orderable_quantity": 3,
            "last_trade_date": "2031-12-31", "initial_position": 0}],
        "intents": [{"symbol": "NOT-IN-MASTER", "side": "BUY", "quantity": 1}]}


def test_master_search_does_not_create_run_or_restrict_manual_instruments(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        reply = client.get("/api/instruments", params={"q": "하이닉스", "market": "domestic", "limit": 5})
        assert reply.status_code == 200
        result = reply.json()
        assert result["total"] == 3015 and 0 < len(result["items"]) <= 5
        assert result["snapshot"]["as_of"] is None
        assert all(item["market"] == "domestic" for item in result["items"])
        assert client.get("/api/runs").json()["runs"] == []
        assert client.post("/api/runs/preview", json=manual_input()).json()["valid"] is True


def test_master_api_rejects_bad_filters_and_pagination(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"market": "made-up"}):
            assert client.get("/api/instruments", params=params).status_code == 422
        result = client.get("/api/instruments", params={"market": "overseas", "exchange": "FHKE", "limit": 2}).json()
        assert all(item["exchange"] == "FHKE" for item in result["items"])


def test_missing_catalog_does_not_disable_manual_preview(tmp_path, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("missing local packaged catalog")

    monkeypatch.setattr("backend.app.main.search_catalog", missing)
    with TestClient(create_app(tmp_path)) as client:
        reply = client.get("/api/instruments")
        assert reply.status_code == 503 and "직접 입력" in reply.json()["detail"]
        assert client.post("/api/runs/preview", json=manual_input()).json()["valid"] is True
