"""Local NH-shaped transport for a run's deterministic, user-supplied model.

This module never opens an upstream connection. HTTP response events describe a
server send attempt, not proof that the calling program received the response.
KA messages repeat the supplied quote with a server clock; they are explicitly
synthetic and carry no invented trade volume. Historical bars are supplied only.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

KST = timezone(timedelta(hours=9))
REDACTED = "[REDACTED]"
_PRIVATE_FIELDS = {
    "authorization", "appkey", "appsecret", "app_key", "app_secret",
    "access_token", "access_key", "session_token", "token", "secret",
    "cookie", "set-cookie", "proxy-authorization",
    "x-api-key", "x-app-key", "x-app-secret", "apikey", "api_key",
}


def redact(value: Any) -> Any:
    """Redact credentials recursively before handing transport data to storage."""
    if isinstance(value, dict):
        return {
            str(key): REDACTED if str(key).lower() in _PRIVATE_FIELDS else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def _active(runtime: Any) -> bool:
    return bool(getattr(runtime, "active", False))


def _record(runtime: Any, kind: str, data: dict[str, Any]) -> Any:
    return runtime.record(kind, redact(data))


def _issue(runtime: Any, code: str, message: str, *, severity: str = "error", **extra: Any) -> None:
    _record(runtime, "issue.reported", {
        "code": code, "severity": severity, "message": message,
        "source": "nh_protocol", **extra,
    })


def _error(code: str, message: str) -> dict[str, str]:
    return {"errorCode": code, "errorMessage": message}


def _instrument(runtime: Any, symbol: str) -> dict[str, Any] | None:
    return next((item for item in runtime.spec["instruments"] if item["symbol"] == symbol), None)


def _order_row(order: dict[str, Any]) -> dict[str, str]:
    """One cumulative row per order; its execution key never changes on new fills."""
    created = str(order.get("created_at") or "")
    try:
        received = datetime.fromisoformat(created).astimezone(KST).strftime("%H%M%S")
    except ValueError:
        received = ""
    return {
        "occurs1_ord_no": str(order["id"]),
        "occurs1_sym": str(order["symbol"]),
        "occurs1_trd_div": "1" if order["side"] == "BUY" else "2",
        "occurs1_exch_rcv_tm": received + "000" if received else "",
        "occurs1_ord_rejt_rsn": "",
        "occurs1_cxl_qty": str(order.get("cancelled", 0)),
        "occurs1_ord_sts_nm": str(order.get("status", "")),
        "occurs1_ord_qty": str(order["quantity"]),
        "occurs1_exch_exec_no": "H" + str(order["id"]),
        "occurs1_exec_qty": str(order.get("filled", 0)),
        "occurs1_exec_pric": str(order.get("avg_price") or "0"),
        "occurs1_avg_exec_pric": str(order.get("avg_price") or "0"),
    }


def _o1(event: dict[str, Any]) -> dict[str, Any] | None:
    data = event.get("data") or {}
    order = data.get("order")
    if not order:
        return None
    execution = data.get("execution") or {}
    kind = event.get("kind")
    if kind == "order.accepted":
        status = "1"
    elif kind == "order.filled":
        status = "6" if order.get("filled", 0) >= order["quantity"] else "4"
    elif kind == "order.cancelled":
        status = "3"
    elif kind == "order.rejected":
        status = "9"
    else:
        return None
    filled, cancelled = int(order.get("filled", 0)), int(order.get("cancelled", 0))
    try:
        event_clock = datetime.fromisoformat(str(event["at"])).astimezone(KST).strftime("%H%M%S")
    except (KeyError, ValueError):
        event_clock = ""
    try:
        received_clock = datetime.fromisoformat(str(order["created_at"])).astimezone(KST).strftime("%H%M%S")
    except (KeyError, ValueError):
        received_clock = ""
    return {
        "header": {"action_acnt": "000", "action_code": "O1"},
        "body": {
            "ord_no": str(order["id"]), "sym": str(order["symbol"]),
            "trd_div": "1" if order["side"] == "BUY" else "2",
            "ord_sts": status, "ord_qty": str(order["quantity"]),
            "exec_qty": str(filled), "per_exec_qty": str(execution.get("quantity", 0)),
            "exec_pric": str(execution.get("price", "0")),
            "exec_no": str(execution.get("id", "")),
            "rem_ord_qty": str(max(0, int(order["quantity"]) - filled - cancelled)),
            "cxl_qty": str(cancelled), "err_cd": str(data.get("code") or ""),
            "exec_tm": event_clock if execution else "",
            "rcv_tm": received_clock, "pric_cnd": str(order.get("order_type", "2")),
        },
    }


def _bar_rows(instrument: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, str]]:
    start_day = str(payload.get("inq_strt_dt") or "00000000").replace("-", "")
    end_day = str(payload.get("inq_ed_dt") or start_day).replace("-", "")
    start_time = str(payload.get("strt_tm") or "000000").zfill(6)
    end_time = str(payload.get("ed_tm") or "235959").zfill(6)
    rows: list[dict[str, str]] = []
    for bar in instrument.get("bars", []):
        moment = datetime.fromisoformat(str(bar["start"]).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=KST)
        moment = moment.astimezone(KST)
        day, clock = moment.strftime("%Y%m%d"), moment.strftime("%H%M%S")
        if start_day <= day <= end_day and start_time <= clock <= end_time:
            rows.append({
                "occurs1_ref_dt": day, "occurs1_exch_tm": clock,
                "occurs1_open_pric": str(bar["open"]), "occurs1_high_pric": str(bar["high"]),
                "occurs1_low_pric": str(bar["low"]), "occurs1_close_pric": str(bar["close"]),
                "occurs1_cum_trd_qty": str(bar["volume"]),
            })
    rows.sort(key=lambda row: (row["occurs1_ref_dt"], row["occurs1_exch_tm"]), reverse=True)
    return rows


def create_nh_router(manager: Any) -> APIRouter:
    router = APIRouter()

    def begin(runtime: Any, request: Request, payload: Any) -> None:
        runtime.first_seen()
        runtime.touch()
        _record(runtime, "http.request", {
            "method": request.method, "path": request.url.path,
            "headers": dict(request.headers), "body": payload,
        })

    async def reply(runtime: Any, request: Request, body: dict[str, Any],
                    status: int = 200, delay: float = 0.0) -> JSONResponse:
        if delay > 0:
            _record(runtime, "http.response.delayed", {
                "path": request.url.path, "delay_seconds": delay,
                "order_committed": True, "client_receipt": "unknown",
            })
            # The engine has committed before yielding; reads/cancels remain usable.
            await asyncio.sleep(delay)
        _record(runtime, "http.response.attempt", {
            "method": request.method, "path": request.url.path,
            "status_code": status, "body": body, "delay_seconds": delay,
            "client_receipt": "unknown",
        })
        return JSONResponse(body, status_code=status)

    def authenticated(request: Request) -> Any | None:
        parts = request.headers.get("Authorization", "").split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        return manager.resolve_token(parts[1])

    @router.post("/auth-service/v1/token")
    async def token(request: Request) -> JSONResponse:
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/x-www-form-urlencoded":
            return JSONResponse(_error("E_SIM_FORM_REQUIRED", "Token requests require form fields appkey, appsecret and grant_type."), status_code=400)
        try:
            fields = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            return JSONResponse(_error("E_SIM_INVALID_REQUEST", "The token form must use UTF-8."), status_code=400)
        payload = {key: values[-1] for key, values in fields.items()}
        runtime = manager.resolve_credentials(payload.get("appkey", ""), payload.get("appsecret", ""))
        if runtime is None:
            return JSONResponse(_error("EGW023", "No active local run matches these credentials."), status_code=401)
        begin(runtime, request, payload)
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        if payload.get("grant_type") != "client_credentials":
            _issue(runtime, "E_SIM_UNSUPPORTED_GRANT", "Only client_credentials is supported.")
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_GRANT", "Only client_credentials is supported."), 400)
        return await reply(runtime, request, manager.issue_token(runtime))

    @router.get("/permission/v1/web-socket-key")
    async def websocket_key(request: Request) -> JSONResponse:
        runtime = authenticated(request)
        if runtime is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        begin(runtime, request, {})
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        return await reply(runtime, request, {"access_key": manager.issue_ws_key(runtime)})

    @router.post("/trade/v1/domestic/{api}")
    async def domestic(api: str, request: Request) -> JSONResponse:
        runtime = authenticated(request)
        if runtime is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        try:
            payload = await request.json()
        except (ValueError, UnicodeDecodeError):
            begin(runtime, request, {"invalid_json": True})
            return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "A JSON object is required."), 400)
        begin(runtime, request, payload)
        if not _active(runtime):
            _issue(runtime, "E_SIM_RUN_CLOSED", "Traffic arrived after this local run closed.")
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        if not isinstance(payload, dict):
            return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "A JSON object is required."), 400)
        supported = {"price", "price-bid", "orderable-quantity", "order", "cancel", "order-history", "open-interest", "chart-minute"}
        if api not in supported:
            message = f"Unsupported local NH API: domestic/{api}. No upstream fallback exists."
            _issue(runtime, "E_SIM_UNSUPPORTED_API", message, api=api)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_API", message), 400)
        if api == "order-history":
            rows = [_order_row(order) for order in runtime.engine.snapshot()["orders"]]
            return await reply(runtime, request, {"Occurs1": rows, "nxt_key": "", "nrec": str(len(rows))})
        if api == "open-interest":
            positions = runtime.engine.snapshot()["positions"]
            rows = [{"occurs1_sym": symbol, "occurs1_opint_qty": str(abs(quantity)),
                     "occurs1_trd_div": "1" if quantity > 0 else "2"}
                    for symbol, quantity in positions.items() if quantity]
            return await reply(runtime, request, {"Occurs1": rows, "nxt_key": "", "nrec": str(len(rows))})
        symbol = str(payload.get("sym") or "")
        instrument = _instrument(runtime, symbol)
        if instrument is None:
            message = f"Symbol {symbol!r} is not one of this run's supplied instruments."
            _issue(runtime, "E_SIM_UNSUPPORTED_SYMBOL", message, symbol=symbol)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_SYMBOL", message), 400)
        if api == "price":
            last_day = datetime.strptime(instrument["last_trade_date"], "%Y-%m-%d").date()
            return await reply(runtime, request, {
                "sym_nm": instrument["name"], "last_pric": str(instrument["last"]),
                "ask_pric": str(instrument["ask"]), "bid_pric": str(instrument["bid"]),
                "lst_trd_dt": last_day.strftime("%Y%m%d"),
                "rem_dy": str((last_day - datetime.now(KST).date()).days),
                "mltplr": str(instrument["multiplier"]),
            })
        if api == "price-bid":
            message = "Order-book depth quantities were not supplied. Use price for the supplied best bid and ask."
            _issue(runtime, "E_SIM_UNSUPPORTED_DEPTH", message, symbol=symbol)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_DEPTH", message), 400)
        if api == "orderable-quantity":
            return await reply(runtime, request, {"ord_psb_qty": str(instrument["orderable_quantity"]), "msg_cd": ""})
        if api == "chart-minute":
            if str(payload.get("dcnt", "1")) != "1":
                message = "Only supplied one-minute bars are supported; bar aggregation is not implemented."
                _issue(runtime, "E_SIM_UNSUPPORTED_INTERVAL", message)
                return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_INTERVAL", message), 400)
            try:
                limit = int(str(payload.get("req_qty", "300")))
            except ValueError:
                return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "req_qty must be a positive integer."), 400)
            if limit < 1:
                return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "req_qty must be a positive integer."), 400)
            rows = _bar_rows(instrument, payload)
            # Local pages are stable integer offsets, not invented provider history.
            page = str(payload.get("nxt_key") or "99999999")
            if page == "99999999":
                offset = 0
            elif page.startswith("LOCAL:") and page[6:].isdigit():
                offset = int(page[6:])
            else:
                _issue(runtime, "E_SIM_UNSUPPORTED_PAGE", "Use the returned local chart page key.")
                return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_PAGE", "Use the returned local chart page key."), 400)
            selected = rows[offset:offset + limit]
            body: dict[str, Any] = {"Occurs1": selected, "nrec": str(len(selected)),
                                    "nxt_key": f"LOCAL:{offset + limit}" if offset + limit < len(rows) else ""}
            if not instrument.get("bars"):
                message = "No historical bars were supplied for this instrument. Empty history cannot warm a strategy."
                body["simulation_note"] = message
                _issue(runtime, "I_SIM_NO_HISTORY", message, severity="info", symbol=symbol)
            return await reply(runtime, request, body)
        if api == "order" and str(payload.get("exec_cnd_cd", "1")) != "1":
            message = "Only standard FAS orders (exec_cnd_cd=1) are supported; FOK/FAK are unsupported."
            _issue(runtime, "E_SIM_UNSUPPORTED_EXECUTION", message)
            return await reply(runtime, request, {"msg_cd": "E_SIM_UNSUPPORTED_EXECUTION", "msg_cntn": message, "ord_no": ""})
        side = {"1": "BUY", "2": "SELL"}.get(str(payload.get("trd_div") or ""))
        try:
            quantity = int(str(payload.get("ord_qty", "")))
        except ValueError:
            quantity = 0
        if side is None or quantity <= 0:
            return await reply(runtime, request, {"msg_cd": "E_SIM_INVALID_ORDER", "msg_cntn": "trd_div must be 1/2 and ord_qty a positive integer.", "ord_no": ""})
        if api == "order":
            order_type = str(payload.get("ord_tp_cd", "2"))
            if order_type not in {"1", "2"}:
                message = "Only standard limit (1) and market (2) orders are supported."
                _issue(runtime, "E_SIM_UNSUPPORTED_ORDER_TYPE", message)
                return await reply(runtime, request, {"msg_cd": "E_SIM_UNSUPPORTED_ORDER_TYPE", "msg_cntn": message, "ord_no": ""})
            result = runtime.engine.submit(symbol, side, quantity, order_type=order_type, price=str(payload.get("ord_pric", "0")))
        else:
            order_id = str(payload.get("org_ord_no") or "").lstrip("0")
            existing = next((order for order in runtime.engine.snapshot()["orders"] if str(order["id"]).lstrip("0") == order_id), None)
            if existing and (existing["symbol"] != symbol or existing["side"] != side):
                return await reply(runtime, request, {"msg_cd": "E_SIM_ORDER_MISMATCH", "msg_cntn": "Cancel symbol and side must match the original order.", "ord_no": ""})
            result = runtime.engine.cancel(order_id, quantity)
        accepted = bool(result.get("accepted"))
        order = result.get("order") or {}
        body = {"msg_cd": "" if accepted else str(result.get("code") or "E_SIM_ORDER_REJECTED"),
                "msg_cntn": "" if accepted else str(result.get("message") or "Order rejected."),
                "ord_no": str(result.get("cancel_order_id") or order.get("id") or "") if accepted else ""}
        return await reply(runtime, request, body, delay=float(result.get("delay_seconds") or 0))

    @router.websocket("/trade/ws-stream")
    async def stream(websocket: WebSocket) -> None:
        runtime = manager.resolve_ws_key(websocket.query_params.get("access_key", ""))
        if runtime is None:
            await websocket.close(code=1008, reason="Invalid or inactive local access key")
            return
        await websocket.accept()
        runtime.first_seen()
        runtime.touch()
        _record(runtime, "ws.connected", {"path": websocket.url.path, "access_key": REDACTED})
        send_lock = asyncio.Lock()
        subscriptions: set[str] = set()
        queue = None
        workers: list[asyncio.Task[Any]] = []
        deliveries: set[asyncio.Task[Any]] = set()
        session_id = id(websocket)

        def connection_view(*, connected: bool) -> None:
            sessions = getattr(runtime, "_nh_ws_sessions", None)
            if sessions is None:
                sessions = {}
                runtime._nh_ws_sessions = sessions
            if connected:
                sessions[session_id] = subscriptions
            else:
                sessions.pop(session_id, None)
            runtime.ws_connected = bool(sessions)
            runtime.ws_subscriptions = sorted(set().union(*sessions.values())) if sessions else []

        async def send(message: dict[str, Any]) -> None:
            async with send_lock:
                if not _active(runtime):
                    return
                _record(runtime, "ws.send", {"message": message, "client_receipt": "unknown"})
                await websocket.send_json(message)

        async def deliver(event: dict[str, Any]) -> None:
            order = (event.get("data") or {}).get("order") or {}
            delay = float(order.get("delivery_delay_seconds") or 0)
            if delay > 0:
                _record(runtime, "ws.order.delayed", {"order_id": order.get("id"), "event_kind": event.get("kind"), "delay_seconds": delay})
                await asyncio.sleep(delay)
            if "O1" in subscriptions and _active(runtime):
                message = _o1(event)
                if message:
                    await send(message)

        async def receive() -> None:
            while _active(runtime):
                message = await websocket.receive_json()
                runtime.touch()
                _record(runtime, "ws.received", {"message": message})
                if not isinstance(message, dict):
                    await send({"code": "RT_FAIL", "msg": "A JSON object is required."})
                    continue
                if str(message.get("code", "")).lower() == "pingpong":
                    continue
                header, body = message.get("header") or {}, message.get("body") or {}
                if not isinstance(header, dict) or not isinstance(body, dict):
                    await send({"code": "RT_FAIL", "msg": "header and body must be objects."})
                    continue
                action, action_code = str(header.get("action") or ""), str(body.get("action_code") or "")
                symbol = str(body.get("action_sym") or "")
                if action not in {"A", "D"} or action_code not in {"KA", "O1"} or (action_code == "KA" and _instrument(runtime, symbol) is None):
                    message_text = "Only KA for supplied symbols and O1 subscriptions are supported."
                    _issue(runtime, "E_SIM_UNSUPPORTED_SUBSCRIPTION", message_text)
                    await send({"code": "RT_FAIL", "msg": message_text})
                    continue
                key = "O1" if action_code == "O1" else symbol
                subscriptions.add(key) if action == "A" else subscriptions.discard(key)
                connection_view(connected=True)
                _record(runtime, "ws.subscribed", {"action": action, "action_code": action_code, "action_sym": symbol})
                await send({"code": "RT_INIT", "data": {"action": action, "action_code": action_code, "action_sym": symbol}, "msg": ""})

        async def ticks() -> None:
            last_ping = time.monotonic()
            while _active(runtime):
                await asyncio.sleep(0.5)
                if time.monotonic() - last_ping >= 5:
                    await send({"code": "pingpong"})
                    last_ping = time.monotonic()
                for item in runtime.spec["instruments"]:
                    if item["symbol"] in subscriptions:
                        await send({
                            "header": {"action_code": "KA", "action_sym": item["symbol"], "synthetic": True},
                            "body": {"sym": item["symbol"], "last_pric": str(item["last"]), "exec_qty": "0",
                                     "exch_tm": datetime.now(KST).strftime("%H%M%S"),
                                     "bid_best_pric": str(item["bid"]), "ask_best_pric": str(item["ask"]),
                                     "cum_trd_qty": "0", "synthetic": True,
                                     "simulation_source": "user_supplied_static_quote"},
                        })

        async def orders() -> None:
            assert queue is not None
            def delivery_done(task: asyncio.Task[Any]) -> None:
                deliveries.discard(task)
                if not task.cancelled() and task.exception() is not None:
                    _record(runtime, "ws.delivery.failed", {"client_receipt": "unknown", "reason": "connection closed before send completed"})

            while _active(runtime):
                event = await queue.get()
                if "O1" in subscriptions and event.get("kind") in {"order.accepted", "order.filled", "order.cancelled", "order.rejected"}:
                    task = asyncio.create_task(deliver(event))
                    deliveries.add(task)
                    task.add_done_callback(delivery_done)

        async def monitor() -> None:
            while _active(runtime):
                await asyncio.sleep(0.2)

        try:
            initial = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            _record(runtime, "ws.received", {"message": initial})
            body = initial.get("body") or {} if isinstance(initial, dict) else {}
            initial_header = initial.get("header") or {} if isinstance(initial, dict) else {}
            session_runtime = manager.resolve_token(str(body.get("session_token") or "")) if isinstance(body, dict) else None
            if not isinstance(initial_header, dict) or initial_header.get("action") != "0" or not isinstance(body, dict) or body.get("action_code") != "session_init" or session_runtime is not runtime or not _active(runtime):
                await send({"code": "INIT", "msg": "INIT_FAIL"})
                _issue(runtime, "E_SIM_WS_AUTH", "The WebSocket session token must belong to the same active local run.")
                return
            await send({"code": "INIT", "msg": "INIT_SUCCESS"})
            connection_view(connected=True)
            _record(runtime, "ws.session.initialized", {"run_id": runtime.id})
            queue = runtime.subscribe()
            workers = [asyncio.create_task(receive()), asyncio.create_task(ticks()),
                       asyncio.create_task(orders()), asyncio.create_task(monitor())]
            done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, RuntimeError, TimeoutError, ValueError):
            pass
        finally:
            # 먼저 동기 자원을 해제합니다. TestClient/ASGI의 취소 범위에서는
            # finally 안의 await도 다시 취소될 수 있어, await 뒤에 구독 해제를
            # 두면 큐와 연결 표시가 남습니다. 실제 종료도 같은 순서를 사용합니다.
            if queue is not None:
                runtime.unsubscribe(queue)
            connection_view(connected=False)
            _record(runtime, "ws.closed", {"run_id": runtime.id, "state": getattr(runtime, "state", "")})
            pending = workers + list(deliveries)
            for task in pending:
                task.cancel()
            try:
                await asyncio.gather(*pending, return_exceptions=True)
            except asyncio.CancelledError:
                # 상위 서버가 연결 작업 자체를 취소해도 위의 자원 정리는 완료됩니다.
                pass
            try:
                await websocket.close(code=1000 if _active(runtime) else 1008)
            except (RuntimeError, asyncio.CancelledError):
                pass

    @router.api_route("/trade/{unsupported_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def unsupported_trade(unsupported_path: str, request: Request) -> JSONResponse:
        runtime = authenticated(request)
        if runtime is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        payload: Any = {}
        if await request.body():
            try:
                payload = await request.json()
            except (ValueError, UnicodeDecodeError):
                payload = {"invalid_json": True}
        begin(runtime, request, payload)
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        message = f"Unsupported local NH request: {request.method} /trade/{unsupported_path}. No upstream fallback exists."
        _issue(runtime, "E_SIM_UNSUPPORTED_API", message)
        return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_API", message), 400)

    return router
