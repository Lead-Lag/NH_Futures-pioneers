"""장애 지연 장치 — 팀원의 시험 서버(recovery_lab) 앞에 두는 중계기.

시험 서버 코드는 건드리지 않는다. 실행기(4주차 · 새 엔진)는 시험 서버 대신 이 중계기 주소로 접속하고,
중계기는 모든 요청·통보를 그대로 넘기되 아래 장애 하나만 끼워 넣는다.

  late_visible(접수 후 응답 유실 + 주문내역 늦은 반영)
    · 첫 신규주문을 시험 서버에 즉시 넘긴다 → 서버 원장에는 바로 접수·체결된다
    · 그 주문의 HTTP 응답을 delay 초 동안 붙잡는다 → 실행기는 응답 대기 시간이 지나 「결과 모름」
    · 그 주문은 delay 초가 지날 때까지 주문내역 조회 결과에서 뺀다
    · 그 주문의 실시간 통보(O1)도 delay 초가 지난 뒤에 순서대로 넘긴다
    (실제 NH에서 접수 처리와 응답·조회 반영 사이에 시차가 생기는 상황을 단순화한 것)

판정은 시험 서버의 원장·판정기가 그대로 한다. 중계기가 끼워 넣은 장애는 proxy_events.jsonl 에 따로 남긴다.
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from engine.journal import KST

HOP = {"host", "content-length", "connection", "transfer-encoding", "accept-encoding"}


class LateVisible:
    """첫 신규주문 하나에 「응답 지연 + 주문내역 늦은 반영 + 통보 지연」을 건다."""

    def __init__(self, delay_s: float, log_path: Path):
        self.delay_s = delay_s
        self.order_no: str | None = None       # 대상 주문번호(시험 서버가 붙인 번호)
        self.until = 0.0                       # 이 시각(monotonic)까지 숨김
        self.claimed = False
        self.lock = asyncio.Lock()
        self._log = log_path.open("a", encoding="utf-8")

    def log(self, kind: str, **data: Any) -> None:
        self._log.write(json.dumps({"ts": datetime.now(KST).isoformat(timespec="milliseconds"), "kind": kind, **data},
                                   ensure_ascii=False) + "\n")
        self._log.flush()

    def hidden(self, order_no: str) -> bool:
        return bool(self.order_no) and order_no.lstrip("0") == self.order_no and time.monotonic() < self.until


def make_app(lab: str, fault: LateVisible) -> Starlette:
    client = httpx.AsyncClient(base_url=lab, timeout=30, trust_env=False)

    async def http(request: Request) -> Response:
        body = await request.body()
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        path = request.url.path
        target = False
        if request.method == "POST" and path == "/trade/v1/domestic/order":
            async with fault.lock:
                if not fault.claimed:
                    fault.claimed = target = True
        t0 = time.monotonic()
        up = await client.request(request.method, path, params=request.query_params, content=body, headers=headers)
        content = up.content
        if target:
            try:
                no = str(up.json().get("ord_no") or "").strip().lstrip("0")
            except ValueError:
                no = ""
            fault.order_no, fault.until = no, t0 + fault.delay_s
            fault.log("fault.injected", order_no=no, delay_s=fault.delay_s,
                      message="첫 신규주문을 서버에 넘긴 뒤 응답·주문내역·통보를 지연")
            await asyncio.sleep(max(0.0, fault.until - time.monotonic()))
            fault.log("response.released", order_no=no)
        elif path == "/trade/v1/domestic/order-history" and fault.order_no and time.monotonic() < fault.until:
            data = up.json()
            rows = data.get("Occurs1") or []
            keep = [r for r in rows if not fault.hidden(str(r.get("occurs1_ord_no") or ""))]
            if len(keep) != len(rows):
                fault.log("history.hidden", order_no=fault.order_no, hidden=len(rows) - len(keep))
                data["Occurs1"], data["nrec"] = keep, str(len(keep))
                content = json.dumps(data, ensure_ascii=False).encode()
        out = {k: v for k, v in up.headers.items() if k.lower() not in HOP | {"content-encoding"}}
        return Response(content, status_code=up.status_code, headers=out)

    async def stream(ws: WebSocket) -> None:
        from websockets.asyncio.client import connect
        url = lab.replace("http://", "ws://") + "/trade/ws-stream" + (f"?{ws.url.query}" if ws.url.query else "")
        await ws.accept()
        held: list[str] = []

        async def release_later() -> None:
            await asyncio.sleep(max(0.0, fault.until - time.monotonic()))
            msgs, held[:] = list(held), []
            for m in msgs:
                await ws.send_text(m)
            if msgs:
                fault.log("o1.released", order_no=fault.order_no, messages=len(msgs))

        try:
            async with connect(url, proxy=None, ping_interval=None) as up:
                async def down() -> None:
                    try:
                        await _down()
                    except Exception:            # 어느 한쪽이 연결을 닫으면 조용히 끝냄
                        pass

                async def _down() -> None:
                    releaser = None
                    async for raw in up:
                        text = raw if isinstance(raw, str) else raw.decode()
                        try:
                            m = json.loads(text)
                        except ValueError:
                            m = {}
                        body = m.get("body") if isinstance(m, dict) else None
                        if (isinstance(body, dict) and (m.get("header") or {}).get("action_code") == "O1"
                                and fault.hidden(str(body.get("ord_no") or ""))):
                            held.append(text)
                            fault.log("o1.held", order_no=fault.order_no, ord_sts=body.get("ord_sts"))
                            if releaser is None or releaser.done():
                                releaser = asyncio.create_task(release_later())
                            continue
                        await ws.send_text(text)

                async def upward() -> None:
                    try:
                        while True:
                            await up.send(await ws.receive_text())
                    except Exception:
                        pass

                done, pending = await asyncio.wait([asyncio.create_task(down()), asyncio.create_task(upward())],
                                                   return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
        except (WebSocketDisconnect, OSError, Exception):
            pass
        finally:
            try:
                await ws.close()
            except Exception:
                pass

    return Starlette(routes=[WebSocketRoute("/trade/ws-stream", stream),
                             Route("/{path:path}", http, methods=["GET", "POST", "PUT", "DELETE"])])


def start_proxy(lab: str, delay_s: float, log_path: Path) -> tuple[str, Any, LateVisible]:
    fault = LateVisible(delay_s, log_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(make_app(lab, fault), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(300):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return url, server, fault
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("지연 장치가 시작하지 못했습니다")
