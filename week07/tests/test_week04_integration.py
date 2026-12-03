"""기존 4주차 CLI를 수정하지 않고 로컬 서버에 연결하는 선택적 통합 검사.

원본의 *.py와 전략 설정만 임시 폴더로 복사하므로 기존 키·토큰·결과를
읽거나 덮어쓰지 않습니다. 입력값은 이 테스트가 제공하는 가상 시험값이고,
제품 코드에는 종목코드가 없습니다. 실제 NH 호출은 하지 않습니다.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest
import requests
import uvicorn

from backend.app.main import create_app


@pytest.fixture(scope="module")
def local_lab(tmp_path_factory):
    """실제 로컬 TCP·WebSocket을 사용합니다. ASGI 가짜 요청만의 검사가 아닙니다."""
    directory = tmp_path_factory.mktemp("week04_lab")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(directory), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            if requests.get(base + "/api/health", timeout=0.3).ok:
                break
        except requests.RequestException:
            time.sleep(0.05)
    else:
        raise RuntimeError("로컬 시험 서버가 시작하지 못했습니다.")
    yield base
    server.should_exit = True
    thread.join(timeout=15)
    assert not thread.is_alive(), "시험 서버 종료 시간 초과"


@pytest.mark.parametrize("case_id", ["normal_round_trip", "accepted_response_lost", "cancel_fill_race", "second_leg_rejected_restore"])
def test_unmodified_week04_smoke(local_lab, tmp_path, case_id):
    source = Path(os.getenv("LEADLAG_WEEK04_DIR", Path(__file__).resolve().parents[2] / "week04"))
    if not (source / "run_pair.py").exists():
        pytest.skip("같은 저장소의 week04가 없으면 LEADLAG_WEEK04_DIR을 지정하세요.")
    work = tmp_path / "target"
    work.mkdir()
    hashes = {}
    for path in source.glob("*.py"):
        shutil.copy2(path, work / path.name)
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    shutil.copy2(source / "strategy_config.json", work / "strategy_config.json")
    # 값은 전략 코드에 주입하지 않습니다. 그대로 실행할 기존 smoke의 공개된
    # 주문 의도를 서버에 선언하는 사용자 입력입니다(일반전략의 10:1과 다름).
    raw = {
        "case_id": case_id, "title": "기존 week04 CLI " + case_id,
        "observation_seconds": 8, "activation_timeout_seconds": 120,
        "client_timeout_seconds": 0.35, "response_delay_seconds": 1.2,
        "target_intent_index": 1 if case_id in {"cancel_fill_race", "second_leg_rejected_restore"} else 0,
        "goal": "restore_initial",
        "instruments": [
            {"symbol": "A506C000", "name": "SK하이닉스 F 202612", "tick_size": 1000, "multiplier": 10,
             "last": 200000, "bid": 199000, "ask": 200000, "orderable_quantity": 10,
             "last_trade_date": "2026-12-10", "initial_position": 0},
            {"symbol": "A116C000", "name": "삼성전자 F 202612", "tick_size": 100, "multiplier": 10,
             "last": 100000, "bid": 99900, "ask": 100000, "orderable_quantity": 10,
             "last_trade_date": "2026-12-10", "initial_position": 0},
        ],
        "intents": [{"symbol": "A506C000", "side": "SELL", "quantity": 1},
                    {"symbol": "A116C000", "side": "BUY", "quantity": 1}],
    }
    created = requests.post(local_lab + "/api/runs", json=raw, timeout=5)
    assert created.ok, created.text
    run_id = created.json()["id"]
    assert requests.post(f"{local_lab}/api/runs/{run_id}/arm", timeout=5).ok
    config = requests.get(f"{local_lab}/api/runs/{run_id}/client-config", timeout=5).json()
    (work / "test.config.json").write_text(json.dumps(config), encoding="utf-8")
    env = dict(os.environ, NH_BASE_URL=local_lab, NH_WS_BASE=local_lab, NH_ENV="paper", NO_PROXY="127.0.0.1,localhost", PYTHONIOENCODING="utf-8")
    command = [sys.executable, str(work / "run_pair.py"), "--mode", "paper", "--env", "paper",
               "--config", str(work / "test.config.json"), "--strategy", str(work / "strategy_config.json"),
               "--smoke-order", "--timeout", "0.35", "--leg-timeout", "0.5", "--until", "00:00",
               "--run-minutes", "0.05", "--results", str(work / "results")]
    completed = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=50)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        view = requests.get(f"{local_lab}/api/runs/{run_id}", timeout=5).json()
        if view.get("remaining_seconds") == 0:
            break
        time.sleep(0.1)
    view = requests.post(f"{local_lab}/api/runs/{run_id}/finalize", timeout=5).json()
    assert view["verdict"] == "PASS", json.dumps(view, ensure_ascii=False) + completed.stdout + completed.stderr
    assert all(value == 0 for value in view["ledger"]["positions"].values())
    assert view["connection"]["base_url"] == local_lab
    events = requests.get(f"{local_lab}/api/runs/{run_id}/events", timeout=5).json()["events"]
    assert any(event["kind"] == "ws.subscribed" for event in events), "REST만의 점검을 WebSocket 통합검사로 표시하지 않음"
    if case_id != "normal_round_trip":
        assert view["fault"]["triggered"]
    for name, digest in hashes.items():
        assert hashlib.sha256((work / name).read_bytes()).hexdigest() == digest
    # 검증 산출물은 명시적으로 지정할 때만 내보냅니다. 사용자 키·토큰은 제외합니다.
    output = os.getenv("LEADLAG_VERIFICATION_DIR")
    if output:
        folder = Path(output)
        folder.mkdir(parents=True, exist_ok=True)
        safe_report = requests.get(f"{local_lab}/api/runs/{run_id}/report", timeout=5).json()
        (folder / f"week04_{case_id}.json").write_text(json.dumps({"test": "unmodified_week04_smoke", "source_sha256": hashes, "returncode": completed.returncode, "report": safe_report}, ensure_ascii=False, indent=2), encoding="utf-8")
