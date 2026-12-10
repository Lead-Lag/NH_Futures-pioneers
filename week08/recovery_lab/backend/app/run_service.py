"""시험 수명주기와 가짜 인증정보를 관리합니다.

이 파일은 사용자 프로세스를 시작하거나 종료하지 않습니다. OBSERVING은
그 프로세스가 살아 있다는 뜻이 아니라, 시험 서버가 통신을 받았다는 뜻입니다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .case_catalog import load_case
from .checks import evaluate
from .domain import RunEngine
from .reports import build_report, export_report
from .store import Store, json_text
from .validation import validate_input

KST = timezone(timedelta(hours=9))


def stamp() -> str:
    return datetime.now(KST).isoformat(timespec="milliseconds")


def redact(value: Any) -> Any:
    """사용자가 실수로 실제 인증정보를 보내더라도 사건·보고서에 저장하지 않습니다."""
    if isinstance(value, dict):
        hidden = {"authorization", "appkey", "appsecret", "app_key", "app_secret", "access_token",
                  "session_token", "access_key", "secret", "token", "cookie", "set-cookie",
                  "proxy-authorization", "x-api-key", "x-app-key", "x-app-secret", "apikey", "api_key"}
        return {key: "[REDACTED]" if str(key).lower() in hidden else redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def source_provenance() -> dict:
    """실행 소스·환경의 출처를 기록한다. 자격증명과 전체 명령행은 수집하지 않는다."""
    root = Path(__file__).resolve().parents[2]
    hashes = {}
    for folder in (root / "backend", root / "cases", root / "frontend" / "src"):
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix in {".py", ".yaml", ".ts", ".tsx", ".css"}:
                hashes[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    # 잠금 파일·빌드 설정도 소스 식별에 포함한다. node_modules·결과·설정키 파일은
    # 순회하지 않으므로 인증정보나 대량 의존성 자료를 보고서에 수집하지 않는다.
    for relative in ("requirements.txt", "requirements-dev.txt", "data/instrument_catalog.json", "tools/build_instrument_catalog.py", "frontend/package.json",
                     "frontend/package-lock.json", "frontend/index.html", "frontend/vite.config.ts",
                     "frontend/tsconfig.app.json", "frontend/tsconfig.node.json"):
        path = root / relative
        if path.is_file():
            hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    versions = {}
    for name in ("fastapi", "starlette", "uvicorn", "PyYAML", "websockets"):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "not_installed"
    git = {"commit": None, "dirty": None, "status": "unavailable", "reason": "No accessible Git worktree; source_sha256 identifies executed files."}
    repo = next((parent for parent in root.parents if (parent / ".git").exists()), None)
    if repo:
        try:
            commit = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=3)
            status = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), "status", "--porcelain", "--", root.relative_to(repo).as_posix()], capture_output=True, text=True, timeout=3)
            if commit.returncode == 0:
                git["commit"] = commit.stdout.strip()
                git["status"] = "reference_only"
                git["reason"] = "Commit identifies repository reference, not this modified source; see source_sha256."
            if status.returncode == 0:
                git["dirty"] = bool(status.stdout.strip())
            else:
                git["dirty_reason"] = "Git worktree status unavailable."
        except (OSError, subprocess.TimeoutExpired):
            pass
    # 전체 argv에는 사용자가 우연히 넣은 비밀값이 있을 수 있다. 서버의 공개적인
    # host/port 인자만 보존하고, 대상 매매 프로그램의 실행 명령으로 오인하지 않는다.
    allowed_arguments = []
    for index, argument in enumerate(sys.argv[1:], start=1):
        if argument in {"--host", "--port"} and index + 1 < len(sys.argv):
            value = sys.argv[index + 1]
            if (argument == "--host" and value in {"127.0.0.1", "localhost"}) or (argument == "--port" and value.isdigit()):
                allowed_arguments.extend([argument, value])
    return {"python": platform.python_version(), "platform": platform.platform(), "packages": versions,
            "source_sha256": hashes, "git": git, "target_command": None,
            "target_command_status": "not_observed", "command_line": "full_arguments_not_collected_to_avoid_credentials",
            "server_process": {"entrypoint": Path(sys.argv[0]).name, "allowed_arguments": allowed_arguments,
                               "meaning": "현재 서버/검사 프로세스의 제한된 인자. 대상 매매 프로그램 명령은 미관측."}}


class Runtime:
    def __init__(self, manager: "RunManager", run_id: str, user_input: dict, spec: dict, base_url: str):
        self.manager, self.id = manager, run_id
        self.user_input, self.spec, self.base_url = user_input, spec, base_url
        self.created_at = stamp()
        self.created_mono = time.monotonic()
        self.armed_mono: float | None = None
        self.state = "DRAFT"
        self.first_seen_at: str | None = None
        self.last_seen_at: str | None = None
        self.seq = 0
        self.lock = threading.RLock()
        self.queues: set[asyncio.Queue] = set()
        self.issues: list[dict] = []
        # 같은 시험 안에서도 계좌마다 가짜 인증정보를 분리한다. 요청 본문의
        # 계좌명은 신뢰하지 않고 토큰에 묶인 계좌 범위만 주문·조회하게 한다.
        account_markets = {item.get("account_id", "default"): item.get("market", "domestic") for item in spec["instruments"]}
        self.primary_account_id = next(iter(account_markets))
        self.auth_contexts = {account: {"account_id": account, "market": market,
            "app_key": "LAB_APP_" + secrets.token_hex(12), "app_secret": "LAB_SECRET_" + secrets.token_hex(18),
            "token": "LAB_TOKEN_" + secrets.token_hex(24)} for account, market in account_markets.items()}
        primary = self.auth_contexts[self.primary_account_id]
        self.app_key, self.app_secret, self.token = primary["app_key"], primary["app_secret"], primary["token"]
        self.execution_provenance = source_provenance()
        self.transport_evidence: dict[str, list[str]] = {name: [] for name in
            ("http_requests", "order_history_requests", "balance_requests", "ws_subscriptions", "ws_send_attempts")}
        self.ws_connected = False
        self.ws_subscriptions: list[str] = []
        self.final_assessment: dict | None = None
        self.finalized_seq: int | None = None
        canonical = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        self.resolved_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.engine = RunEngine(spec, self.record)
        self.record("run.prepared", {"resolved_hash": self.resolved_hash, "source": "user_input_and_case_definition"})

    @property
    def active(self) -> bool:
        return self.state in {"ARMED", "OBSERVING", "FINISHING"}

    def first_seen(self) -> None:
        self.touch()

    def touch(self) -> None:
        """받은 통신만 활동 근거로 삼습니다. 서버가 보낸 시세로는 갱신하지 않습니다."""
        with self.lock:
            self.last_seen_at = stamp()
            if self.first_seen_at is None:
                self.first_seen_at = self.last_seen_at
                if self.state == "ARMED":
                    self.state = "OBSERVING"
                self.record("target.first_request", {"meaning": "첫 통신 관측, 프로세스 상태는 미확인"})

    def record(self, kind: str, data: dict) -> dict:
        with self.lock:
            self.seq += 1
            # 합성 외부 주문도 장애 주입 출처다. 일반 모의 주문 처리와 구분한다.
            origin = "injected" if kind.startswith("fault.") or kind == "order.injected" else "simulated" if kind.startswith(("order.", "position.", "violation")) else "observed"
            if self.finalized_seq is not None:
                data = dict(data, after_observation=True)
            event = {"id": f"{self.id}:{self.seq}", "run_id": self.id, "seq": self.seq,
                     "at": stamp(), "elapsed_ms": round((time.monotonic() - self.created_mono) * 1000, 3),
                     "origin": origin, "kind": kind, "data": redact(data)}
            self.manager.store.append_event(event)
            # 통신 사실과 내부 판단에 사용했다는 주장은 다르다. 요청·구독·송신
            # 시도만 관측으로 제공하고, 대상 프로그램의 수신·이해는 미확인이다.
            evidence = []
            if kind == "http.request":
                evidence.append("http_requests")
                if str(data.get("path", "")).endswith("/order-history"):
                    evidence.append("order_history_requests")
                if str(data.get("path", "")).endswith("/open-interest"):
                    evidence.append("balance_requests")
            elif kind == "ws.subscribed":
                evidence.append("ws_subscriptions")
            elif kind == "ws.send":
                evidence.append("ws_send_attempts")
            for name in evidence:
                self.transport_evidence[name].append(event["id"])
            if kind == "issue.reported" and data.get("severity") == "error":
                self.issues.append({"event_id": event["id"], **redact(data)})
            # WebSocket 수신자는 원장 갱신을 지연시키지 않습니다. 큐 처리는 이벤트 루프에 넘깁니다.
            for queue in tuple(self.queues):
                self.manager.loop.call_soon_threadsafe(self._offer, queue, event)
            return event

    @staticmethod
    def _offer(queue: asyncio.Queue, event: dict) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # 영속 사건은 DB에 남습니다. 관찰 화면은 seq로 누락분을 복구할 수 있습니다.
            pass

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=4000)
        self.queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.queues.discard(queue)

    def assessment(self, *, final: bool = False) -> dict:
        if self.final_assessment is not None:
            return self.final_assessment
        start = getattr(self.engine, "fault_monotonic", None)
        if self.spec["case_id"] in {"normal_round_trip", "normal_hold"}:
            start = getattr(self.engine, "first_order_monotonic", None)
        complete = start is not None and time.monotonic() >= start + float(self.spec["observation_seconds"])
        result = evaluate(self.engine, observation_complete=complete)
        if final and not complete and result.get("verdict") == "PASS":
            result["verdict"] = "INCONCLUSIVE"
            result.setdefault("checks", []).append({"id": "observation_window", "title": "관측시간 충족", "verdict": "INCONCLUSIVE", "message": "선언한 관측시간이 끝나기 전에 결과를 확정했습니다.", "evidence_ids": []})
        material_issues = [issue for issue in self.issues if issue.get("severity", "error") == "error"]
        if material_issues:
            result = dict(result)
            unsupported = any("UNSUPPORTED" in str(issue.get("code", "")).upper() for issue in material_issues)
            result["verdict"] = "UNSUPPORTED" if unsupported else "ERROR"
            result["checks"] = list(result.get("checks", [])) + [{"id": "simulation_scope", "title": "시뮬레이션 범위", "verdict": result["verdict"], "message": "필요한 API·정보 또는 시뮬레이터 처리에 문제가 있어 전체 통과를 확정하지 않습니다.", "evidence_ids": [issue.get("event_id", "") for issue in material_issues]}]
        # 도메인 검사 표현과 화면·보고서 계약을 이 경계에서 통일합니다.
        result = dict(result)
        result["checks"] = [dict(check, verdict=check.get("verdict", check.get("status", "PENDING")),
                                 evidence_ids=list(map(str, check.get("evidence_ids", check.get("evidence", [])))))
                            for check in result.get("checks", [])]
        return result

    def observability(self) -> dict:
        titles = {"http_requests": "HTTP 요청 수신", "order_history_requests": "주문내역 조회 요청 수신",
                  "balance_requests": "잔고 조회 요청 수신", "ws_subscriptions": "WebSocket 구독 요청 수신",
                  "ws_send_attempts": "WebSocket 송신 시도"}
        unknown = {"client_receipt": "클라이언트 응답 수신 성공", "ws_processing": "통보를 내부 판단에 사용했는지",
                   "internal_reconciliation": "내부 상태와 잔고를 실제 비교했는지", "new_orders_blocked": "내부 신규 주문 차단 여부",
                   "process_state": "사용자 프로세스 실행·종료 상태"}
        return {"facts": [{"id": key, "title": title, "observed": bool(self.transport_evidence[key]),
                           "count": len(self.transport_evidence[key]), "evidence_ids": self.transport_evidence[key][-30:]}
                          for key, title in titles.items()],
                "unverified": [{"id": key, "title": title, "status": "unverified"} for key, title in unknown.items()],
                "scope": "시험 서버가 수신·송신 시도한 통신만 관측한다. 내부 상태와 수신·이해 성공은 미확인이다."}

    def view(self) -> dict:
        result = self.assessment()
        return {"id": self.id, "state": self.state, "created_at": self.created_at, "updated_at": stamp(),
                "first_seen_at": self.first_seen_at, "last_seen_at": self.last_seen_at,
                "fault": {"triggered": bool(getattr(self.engine, "fault_triggered", False)),
                          "at": str(getattr(self.engine, "fault_at", "") or "") or None, "kind": self.spec["case_id"]},
                "input": self.user_input, "spec": self.spec, "resolved_hash": self.resolved_hash,
                "ledger": self.engine.snapshot(), "checks": result.get("checks", []),
                "verdict": result.get("verdict", "PENDING"), "remaining_seconds": result.get("remaining_seconds"),
                "events_count": self.seq, "issues": self.issues, "report_ready": self.state in {"FINISHED", "ERROR"},
                "cutoff_seq": self.finalized_seq, "assessment": result, "observability": self.observability(), "execution_provenance": self.execution_provenance, "execution_manifest": self.execution_provenance,
                "connection": {"base_url": self.base_url, "ws_connected": self.ws_connected, "subscriptions": self.ws_subscriptions},
                "provenance": {"input": "user_declared", "case_rules": "tool_defined", "connection": "system_generated", "ledger": "simulator_authoritative"}}

    def persist(self) -> dict:
        view = self.view()
        self.manager.store.save_run(view, self.user_input)
        return view

    def client_config(self) -> dict:
        # paper는 기존 단일계좌 로더용 첫 계좌다. accounts의 각 항목에는 사용자가
        # 선언한 계좌별 가짜 키가 담긴다. 사용자 설정을 자동 변경하는 기능은 아니다.
        accounts = {account: {"market": auth["market"], "base_url": self.base_url,
                    "app_key": auth["app_key"], "app_secret": auth["app_secret"]}
                    for account, auth in self.auth_contexts.items()}
        return {"environment": "paper", "paper": {"base_url": self.base_url, "app_key": self.app_key, "app_secret": self.app_secret},
                "primary_account_id": self.primary_account_id, "accounts": accounts}


class RunManager:
    def __init__(self, store: Store):
        self.store = store
        self.loop = asyncio.get_running_loop()
        self.runs: dict[str, Runtime] = {}
        self.ws_keys: dict[str, tuple[str, str]] = {}
        # 재시작 시 기존 시험을 자동 재개하지 않습니다. 예전 가짜 키도 재활성화하지 않습니다.
        for view in self.store.list_runs():
            if view["state"] not in {"FINISHED", "ERROR"}:
                view["state"] = "ERROR"
                view["verdict"] = "ERROR"
                view["issues"] = list(view.get("issues", [])) + [{"code": "SERVER_RESTART", "message": "서버 재시작으로 관측이 중단됐습니다. 새 시험을 만드세요."}]
                view["report_ready"] = True
                self.store.save_run(view, view.get("input", {}))

    def prepare(self, user_input: dict, base_url: str) -> Runtime:
        validation = validate_input(user_input)
        if not validation["valid"]:
            raise ValueError(validation["errors"])
        spec = validation["resolved"]
        spec = json.loads(json_text(spec))
        # 원본 사례도 스냅샷에 남깁니다. 뒤에 YAML이 바뀌어도 당시 규칙을 확인할 수 있습니다.
        spec["case_definition"] = load_case(spec["case_id"])
        run_id = "lab_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
        # 화면에 없는 추가 필드를 API로 보내더라도 구조화된 인증정보는 보관하지 않습니다.
        runtime = Runtime(self, run_id, redact(user_input), spec, base_url)
        self.runs[run_id] = runtime
        runtime.persist()
        folder = self.store.directory / run_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "test.config.json").write_text(json.dumps(runtime.client_config(), ensure_ascii=False, indent=2), encoding="utf-8")
        return runtime

    def get(self, run_id: str) -> Runtime:
        if run_id not in self.runs:
            raise KeyError(run_id)
        return self.runs[run_id]

    def arm(self, run_id: str) -> dict:
        runtime = self.get(run_id)
        if runtime.state != "DRAFT":
            raise ValueError("준비 상태인 시험만 활성화할 수 있습니다.")
        if any(other.active for other in self.runs.values()):
            raise ValueError("이번 버전은 한 번에 하나의 시험만 활성화합니다. 기존 시험을 확정해 주세요.")
        runtime.state, runtime.armed_mono = "ARMED", time.monotonic()
        runtime.engine.arm()
        runtime.record("run.armed", {"meaning": "서버 접속 대기. 사용자 프로그램은 직접 실행해야 함"})
        return runtime.persist()

    def resolve_credentials_context(self, app_key: str, app_secret: str) -> tuple[Runtime, str] | None:
        for run in self.runs.values():
            if run.active:
                for account, auth in run.auth_contexts.items():
                    if secrets.compare_digest(auth["app_key"], app_key) and secrets.compare_digest(auth["app_secret"], app_secret):
                        return run, account
        return None

    def resolve_credentials(self, app_key: str, app_secret: str) -> Runtime | None:
        context = self.resolve_credentials_context(app_key, app_secret)
        return context[0] if context else None

    def resolve_token_context(self, token: str) -> tuple[Runtime, str] | None:
        for run in self.runs.values():
            if run.active:
                for account, auth in run.auth_contexts.items():
                    if secrets.compare_digest(auth["token"], token):
                        return run, account
        return None

    def resolve_token(self, token: str) -> Runtime | None:
        context = self.resolve_token_context(token)
        return context[0] if context else None

    def issue_token(self, runtime: Runtime, account_id: str | None = None) -> dict:
        account = account_id or runtime.primary_account_id
        return {"access_token": runtime.auth_contexts[account]["token"], "token_type": "Bearer", "expires_in": 86400,
                "expires_at": (datetime.now(KST) + timedelta(days=1)).isoformat(timespec="seconds")}

    def issue_ws_key(self, runtime: Runtime, account_id: str | None = None) -> str:
        key = "LAB_WS_" + secrets.token_hex(20)
        self.ws_keys[key] = (runtime.id, account_id or runtime.primary_account_id)
        return key

    def resolve_ws_key_context(self, key: str) -> tuple[Runtime, str] | None:
        target = self.ws_keys.pop(key, None)
        if target is None:
            return None
        run_id, account = target
        run = self.runs.get(run_id)
        return (run, account) if run and run.active else None

    def resolve_ws_key(self, key: str) -> Runtime | None:
        context = self.resolve_ws_key_context(key)
        return context[0] if context else None

    def finish(self, run_id: str) -> dict:
        runtime = self.get(run_id)
        if not runtime.active:
            raise ValueError("활성화된 시험만 종료 정리를 시작할 수 있습니다.")
        runtime.state = "FINISHING"
        runtime.record("run.finish_requested", {"meaning": "사용자가 자신의 프로그램을 중지해야 함. 서버는 정리 요청을 계속 관측"})
        return runtime.persist()

    def finalize(self, run_id: str) -> dict:
        runtime = self.get(run_id)
        if runtime.state == "FINISHED":
            return runtime.view()
        runtime.final_assessment = runtime.assessment(final=True)
        runtime.state = "FINISHED"
        runtime.record("run.finalized", {"meaning": "관측 마감. 가짜 인증정보 폐기. 포지션·주문은 자동 초기화하지 않음"})
        runtime.finalized_seq = runtime.seq
        view = runtime.persist()
        report = build_report(view, self.store.all_events(run_id))
        export_report(self.store.directory / run_id, report)
        return view

    async def ticker(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            for runtime in list(self.runs.values()):
                if not runtime.active:
                    continue
                # 예약 접수·부분체결은 서버 사건으로 기록된다. 통신이 잠시
                # 없어도 사라지지 않으며 관찰 마감 시각을 연장하지 않는다.
                runtime.engine.advance()
                if (runtime.armed_mono and not getattr(runtime.engine, "fault_triggered", False)
                        and runtime.spec["case_id"] not in {"normal_round_trip", "normal_hold"}
                        and time.monotonic() - runtime.armed_mono > float(runtime.spec["activation_timeout_seconds"])
                        and not any(i.get("code") == "ACTIVATION_TIMEOUT" for i in runtime.issues)):
                    # 시간 초과는 자동 통과가 아닙니다. 명시적인 미발동 기록만 남깁니다.
                    runtime.record("activation.timeout", {"message": "목표 장애를 아직 발생시키지 못했습니다. 주문 조건과 실행 경로를 확인하세요."})
                    runtime.issues.append({"code": "ACTIVATION_TIMEOUT", "severity": "info", "message": "목표 장애 미발동"})
                runtime.persist()

    def close(self) -> None:
        for runtime in self.runs.values():
            if runtime.active:
                runtime.state = "ERROR"
                event = runtime.engine.record("tool.error", {"code": "SERVER_STOPPED", "message": "서버 종료로 관측 중단. 사용자 프로그램이나 실제 계좌는 조작하지 않음"})
                # 관찰 창 뒤의 서버 종료도 '확정 완료'로 위장하지 않습니다. 사례별
                # 마감 판정과 별개로, 미확정 시험의 수명주기는 오류 종료입니다.
                result = runtime.assessment()
                result["verdict"] = "ERROR"
                result["checks"] = list(result.get("checks", [])) + [{"id": "server_stopped", "title": "서버 관측 중단", "verdict": "ERROR", "message": "결과 확정 전에 서버가 종료됐습니다.", "evidence_ids": [str(event.get("event_id", ""))]}]
                runtime.final_assessment = result
                runtime.persist()
