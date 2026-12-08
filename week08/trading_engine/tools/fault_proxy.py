"""장애 지연 장치 — 팀원의 시험 서버(recovery_lab) 앞에 두는 중계기.

시험 서버 코드는 건드리지 않는다. 실행기(4주차 · 새 엔진)는 시험 서버 대신 이 중계기 주소로 접속하고,
중계기는 모든 요청·통보를 그대로 넘기되 아래 장애 중 하나만 끼워 넣는다(mode). 세 장애 모두 4주차 주문 찾기
(pair_broker._find_unknown: 1.5초 뒤 한 번, 「보낸 초 이후」 접수, 수량 무시, 여럿이면 가장 최근 것)의 약점을 겨눈다.

  late_visible(접수 후 응답 유실 + 주문내역 늦은 반영) — 「1.5초 한 번만 찾음」
    · 첫 신규주문을 시험 서버에 즉시 넘긴다 → 서버 원장에는 바로 접수·체결된다
    · 그 주문의 HTTP 응답을 delay 초 동안 붙잡는다 → 실행기는 응답 대기 시간이 지나 「결과 모름」
    · 그 주문은 delay 초가 지날 때까지 주문내역 조회 결과에서 뺀다
    · 그 주문의 실시간 통보(O1)도 delay 초가 지난 뒤에 순서대로 넘긴다
    (실제 NH에서 접수 처리와 응답·조회 반영 사이에 시차가 생기는 상황을 단순화한 것)

  clock_skew(접수 후 응답 유실 + 거래소 접수 시각이 PC 시계보다 1초 앞서 찍힘) — 「보낸 초 이후만 봄」
    · 첫 신규주문을 즉시 넘기고 응답을 delay 초 붙잡는다(실행기는 「결과 모름」)
    · 주문내역에는 바로 보이지만, 그 주문의 접수 시각(occurs1_exch_rcv_tm)을 1초 앞당겨 보여 준다
    (4주차 실측: PC와 거래소 시계 차이 0.45초 → 보낸 시각이 초 경계 근처면 거래소 접수 시각이 앞 초로 찍힐 수 있다)

  other_order(접수 후 응답 유실 + 같은 종목·방향·수량의 다른 주문) — 「여럿이면 가장 최근 것을 고름」
    · 첫 신규주문을 넘긴 직후, 같은 계좌·종목·방향·수량의 지정가 주문 하나를 더 넣는다
      (다른 단말에서 사람이 낸 수동 주문이라는 설정. 체결되지 않을 먼 가격이라 미체결로 남는다)
    · 첫 주문의 응답을 delay 초 붙잡는다 → 실행기가 주문내역에서 찾으면 「내 주문처럼 보이는 것」이 둘
    · 수동 주문은 cleanup_s 초 뒤 그 「사람」이 스스로 취소한다(아직 남아 있으면)
    · 시험 서버는 이 수동 주문도 진입 주문으로 세므로, 판정기는 두 실행기 모두에 「진입 수량 초과」를 낸다
      — 그래서 이 사례는 판정 결과와 함께 「각 실행기가 어느 주문을 자기 것으로 삼았나」를 비교한다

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


MODES = ("late_visible", "clock_skew", "other_order")


def _shift_hhmmss(v: Any, seconds: int) -> str:
    """'HHMMSS…' 앞 6자리를 seconds 만큼 옮긴다(뒤 자리는 그대로)."""
    t = str(v or "")
    if len(t) < 6 or not t[:6].isdigit():
        return t
    total = (int(t[:2]) * 3600 + int(t[2:4]) * 60 + int(t[4:6]) + seconds) % 86400
    return f"{total // 3600:02d}{total % 3600 // 60:02d}{total % 60:02d}" + t[6:]


class LateVisible:
    """첫 신규주문 하나에 장애를 건다(mode 는 위 설명). 이름은 처음 만든 장애에서 왔다."""

    def __init__(self, delay_s: float, log_path: Path, mode: str = "late_visible", cleanup_s: float = 20.0):
        if mode not in MODES:
            raise ValueError(f"모르는 장애: {mode}")
        self.mode, self.cleanup_s = mode, cleanup_s
        self.other_no: str | None = None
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

    def close(self) -> None:
        self._log.close()

    def hidden(self, order_no: str) -> bool:
        """주문내역·통보에서 숨길 대상인가(late_visible 만)."""
        return (self.mode == "late_visible" and bool(self.order_no) and order_no.lstrip("0") == self.order_no
                and time.monotonic() < self.until)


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
            what = {"late_visible": "응답·주문내역·통보를 지연",
                    "clock_skew": "응답을 지연, 주문내역의 접수 시각을 1초 앞당김",
                    "other_order": "응답을 지연, 같은 종목·방향·수량의 수동 주문을 하나 더 넣음"}[fault.mode]
            fault.log("fault.injected", mode=fault.mode, order_no=no, delay_s=fault.delay_s,
                      message=f"첫 신규주문을 서버에 넘긴 뒤 {what}")
            if fault.mode == "other_order":
                await place_other(json.loads(body or b"{}"), headers)
            await asyncio.sleep(max(0.0, fault.until - time.monotonic()))
            fault.log("response.released", order_no=no)
        elif path == "/trade/v1/domestic/order-history" and fault.mode == "clock_skew" and fault.order_no:
            data = up.json()
            n = 0
            for r in data.get("Occurs1") or []:
                if str(r.get("occurs1_ord_no") or "").strip().lstrip("0") == fault.order_no:
                    r["occurs1_exch_rcv_tm"] = _shift_hhmmss(r.get("occurs1_exch_rcv_tm"), -1)
                    n += 1
            if n:
                fault.log("history.time_shifted", order_no=fault.order_no, seconds=-1, rows=n)
                content = json.dumps(data, ensure_ascii=False).encode()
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

    async def place_other(original: dict, headers: dict) -> None:
        """다른 단말의 수동 주문: 같은 종목·방향·수량, 체결되지 않을 먼 지정가."""
        far = "999000000" if str(original.get("trd_div")) == "2" else "1000"     # 매도는 아주 높게, 매수는 아주 낮게
        manual = dict(original, ord_tp_cd="1", ord_pric=far)
        r = await client.post("/trade/v1/domestic/order", json=manual, headers=headers)
        try:
            fault.other_no = str(r.json().get("ord_no") or "").strip()
        except ValueError:
            fault.other_no = ""
        fault.log("other_order.placed", order_no=fault.other_no, symbol=original.get("sym"),
                  side=original.get("trd_div"), qty=original.get("ord_qty"), price=far)

        async def withdraw() -> None:
            await asyncio.sleep(fault.cleanup_s)
            c = await client.post("/trade/v1/domestic/cancel", headers=headers, json={
                "sym": original.get("sym"), "trd_div": original.get("trd_div"),
                "ord_qty": original.get("ord_qty"), "org_ord_no": fault.other_no})
            try:
                res = c.json()
            except ValueError:
                res = {}
            fault.log("other_order.withdrawn", order_no=fault.other_no, result=res.get("msg_cd") or "OK")
        asyncio.create_task(withdraw())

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


def start_proxy(lab: str, delay_s: float, log_path: Path, mode: str = "late_visible") -> tuple[str, Any, LateVisible]:
    fault = LateVisible(delay_s, log_path, mode)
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
