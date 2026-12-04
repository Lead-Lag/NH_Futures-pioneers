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

ROOT = Path(__file__).resolve().parents[2]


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

    app = FastAPI(title="LeadLag 주문 장애 시험", version="0.1.0", lifespan=lifespan)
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
        return {"cases": list_cases(), "capabilities": ["국내 시장가 FAS·지정가", "주문·취소·주문내역·보유내역", "가짜 인증·접속키", "KA 고정 시세·O1 주문통보", "사용자가 제공한 분봉 조회", "동시 활성 시험 1개", "실제 NH 호출 없음"]}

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
