"""브라우저 관리 API와 로컬 NH 호환 API를 한 프로세스에서 제공합니다."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .case_catalog import list_cases
from .reports import build_report, render_html
from .run_service import RunManager
from .store import Store
from .validation import validate_input
from .instrument_catalog import search_catalog

ROOT = Path(__file__).resolve().parents[2]


def reusable_input(source: dict) -> dict:
    """판정 결과·접속키를 재사용하지 않고 사용자 선언 필드만 새 입력으로 돌려준다.

    저장된 view.input을 사용하므로 재시작 뒤에도 읽을 수 있다. 파일 경로나
    test.config.json을 읽지 않으며, 알 수 없는 필드는 중첩 객체에서도 제외한다.
    불러오기는 시험 생성·활성화와 별개인 읽기 작업이다.
    """
    scalar = (str, int, float, bool, type(None))

    def fields(value: object, allowed: tuple[str, ...]) -> dict:
        if not isinstance(value, dict):
            return {}
        return {key: value[key] for key in allowed if key in value and isinstance(value[key], scalar)}

    result = fields(source, ("case_id", "title", "observation_seconds", "activation_timeout_seconds",
        "client_timeout_seconds", "response_delay_seconds", "target_intent_index", "reject_intent_index", "goal"))
    result["instruments"] = []
    for item in source.get("instruments", []) if isinstance(source.get("instruments"), list) else []:
        entry = fields(item, ("account_id", "market", "exchange", "symbol", "name", "tick_size", "multiplier",
            "last", "bid", "ask", "orderable_quantity", "initial_position", "last_trade_date"))
        if isinstance(item, dict) and isinstance(item.get("bars"), list):
            entry["bars"] = [fields(bar, ("start", "open", "high", "low", "close", "volume")) for bar in item["bars"]]
        result["instruments"].append(entry)
    result["intents"] = [fields(item, ("account_id", "symbol", "side", "quantity"))
        for item in source.get("intents", [])] if isinstance(source.get("intents"), list) else []
    if isinstance(source.get("fault_options"), dict):
        result["fault_options"] = fields(source["fault_options"], ("candidate_count", "candidate_offset_seconds",
            "history_delay_seconds", "acceptance_delay_seconds", "timestamp_offset_seconds", "timestamp_precision"))
    if isinstance(source.get("fill_schedule"), list):
        result["fill_schedule"] = [fields(step, ("after_seconds", "quantity")) for step in source["fill_schedule"]]
    return result


def create_app(results_dir: Path | str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(Path(results_dir or os.getenv("LEADLAG_RESULTS_DIR", ROOT / "results")))
        manager = RunManager(store)
        app.state.manager = manager
        task = asyncio.create_task(manager.ticker())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            manager.close()
            store.close()

    app = FastAPI(title="LeadLag 주문 장애 시험", version="0.3.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])

    def manager(request: Request) -> RunManager:
        return request.app.state.manager

    def runtime(request: Request, run_id: str):
        try:
            return manager(request).get(run_id)
        except KeyError:
            raise HTTPException(404, "활성 메모리에 없는 시험입니다. 이전 시험은 저장된 결과만 볼 수 있습니다.")

    @app.get("/api/health")
    async def health():
        return {"ok": True, "broker": "local_simulator", "real_nh_calls": False}

    @app.get("/api/cases")
    async def cases():
        # 이 표시는 구현 범위 안내다. 특정 전략·종목을 자동 선택하는 설정이 아니다.
        return {"cases": list_cases(), "capabilities": [
            "국내 시장가 FAS·지정가 / 해외 신규·취소",
            "국내 체결별·해외 누적 주문내역 / 계좌별 보유",
            "계좌별 가짜 인증·일회용 접속키",
            "KA·FA 고정 시세 / 계좌별 O1 주문통보",
            "사용자가 제공한 1분봉 / 로컬 이어받기",
            "최대 16종목·다리 / 초기 보유 / 부분체결 계획",
            "후보 모호성·조회 표시 지연·접수 지연·접수 전 유실·시각 경계",
            "판정·포지션 처리 결과·내부 미확인 분리",
            "동시 활성 시험 1개 / 실제 NH 호출 없음",
        ]}

    @app.get("/api/instruments")
    def instruments(q: str = "", market: str = "", exchange: str = "", limit: int = 20, offset: int = 0):
        """선택 보조용 보관 마스터 검색. 시험 등록·주문·실제 NH 조회를 하지 않는다."""
        try:
            return search_catalog(q, market, exchange, limit, offset)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except OSError:
            raise HTTPException(503, "보관 마스터를 읽지 못했습니다. 종목 정보는 직접 입력할 수 있습니다.")

    @app.post("/api/runs/preview")
    async def preview(body: dict):
        return validate_input(body)

    @app.post("/api/runs")
    async def prepare(request: Request, body: dict):
        base = str(request.base_url).rstrip("/")
        if urlparse(base).hostname not in {"127.0.0.1", "localhost", "testserver"}:
            raise HTTPException(400, "이번 버전은 로컬 주소에서만 실행합니다.")
        try:
            return manager(request).prepare(body, base).view()
        except ValueError as exc:
            raise HTTPException(422, detail=exc.args[0])

    @app.get("/api/runs")
    async def runs(request: Request):
        return {"runs": manager(request).store.list_runs()}

    @app.get("/api/runs/{run_id}")
    async def get_run(request: Request, run_id: str):
        mgr = manager(request)
        if run_id in mgr.runs:
            return mgr.runs[run_id].view()
        saved = mgr.store.get_run(run_id)
        if saved is None:
            raise HTTPException(404, "시험을 찾을 수 없습니다.")
        return saved

    @app.get("/api/runs/{run_id}/input")
    async def previous_input(request: Request, run_id: str):
        """이전 입력을 복사할 자료만 반환한다. 새 원장·인증정보는 만들지 않는다."""
        mgr = manager(request)
        view = mgr.runs[run_id].view() if run_id in mgr.runs else mgr.store.get_run(run_id)
        if view is None:
            raise HTTPException(404, "입력을 불러올 시험을 찾을 수 없습니다.")
        source = view.get("input")
        if not isinstance(source, dict):
            raise HTTPException(409, "이 시험에는 재사용할 원본 입력이 없습니다.")
        return {"input": reusable_input(source)}

    @app.post("/api/runs/{run_id}/arm")
    async def arm(request: Request, run_id: str):
        runtime(request, run_id)
        try:
            return manager(request).arm(run_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.get("/api/runs/{run_id}/client-config")
    async def client_config(request: Request, run_id: str):
        run = runtime(request, run_id)
        if run.state in {"FINISHED", "ERROR"}:
            raise HTTPException(409, "종료된 시험의 인증정보는 사용할 수 없습니다.")
        content = json.dumps(run.client_config(), ensure_ascii=False, indent=2)
        return Response(content, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="test.config.json"', "Cache-Control": "no-store"})

    @app.get("/api/runs/{run_id}/events")
    async def events(request: Request, run_id: str, after_seq: int = 0):
        mgr = manager(request)
        if mgr.store.get_run(run_id) is None:
            raise HTTPException(404, "시험을 찾을 수 없습니다.")
        rows = mgr.store.events(run_id, max(0, after_seq))
        return {"events": rows, "last_seq": rows[-1]["seq"] if rows else after_seq}

    @app.post("/api/runs/{run_id}/finish")
    async def finish(request: Request, run_id: str):
        runtime(request, run_id)
        try:
            return manager(request).finish(run_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post("/api/runs/{run_id}/finalize")
    async def finalize(request: Request, run_id: str):
        runtime(request, run_id)
        return manager(request).finalize(run_id)

    @app.get("/api/runs/{run_id}/report")
    async def report(request: Request, run_id: str, format: str = "json"):
        mgr = manager(request)
        view = mgr.runs[run_id].view() if run_id in mgr.runs else mgr.store.get_run(run_id)
        if not view:
            raise HTTPException(404, "시험을 찾을 수 없습니다.")
        content = build_report(view, mgr.store.all_events(run_id))
        if format == "html":
            return HTMLResponse(render_html(content), headers={"Content-Disposition": f'attachment; filename="{run_id}.html"'})
        if format != "json":
            raise HTTPException(400, "format은 json 또는 html입니다.")
        return JSONResponse(content, headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'})

    # 관리 API와 NH 호환 API는 같은 포트의 다른 경로입니다. 전용 사용자 콜백은 필요 없습니다.
    from .nh_protocol import create_nh_router

    class ManagerProxy:
        def __getattr__(self, name):
            return getattr(app.state.manager, name)

    app.include_router(create_nh_router(ManagerProxy()))
    dist = ROOT / "frontend" / "dist"
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")

        @app.get("/")
        async def frontend():
            return FileResponse(dist / "index.html")
    else:
        @app.get("/")
        async def build_help():
            return HTMLResponse('<meta charset="utf-8"><h1>LeadLag 백엔드 실행 중</h1><p>frontend에서 npm ci, npm run build 후 서버를 다시 시작하거나 npm run dev를 실행하세요.</p><a href="/docs">관리 API 문서</a>')
    return app
