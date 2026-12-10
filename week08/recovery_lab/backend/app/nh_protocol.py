"""사용자 입력·모의 원장만 사용하는 NH 형식의 로컬 HTTP/WS 연결부.

실제 NH로 전달하지 않는다. 국내 체결별 주문내역·HHMMSS와 해외 누적
주문내역·YYYYMMDDHHMMSS는 서로 다른 규격이다. 해외 요청/필드는 로컬
API개발 명세와 팀원 엔진의 12/4·12/8 실측 해석을 기준으로 제한 구현한다.
owner/history_visible_at 등 시험 정답의 내부 표지는 공개 NH 응답에 넣지 않는다.
"""
from __future__ import annotations

import asyncio
import time
import anyio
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
    "cookie", "set-cookie", "proxy-authorization", "x-api-key", "x-app-key",
    "x-app-secret", "apikey", "api_key",
}


def redact(value: Any) -> Any:
    """인증정보가 포함된 구조화된 필드는 영속 기록 전에 가린다."""
    if isinstance(value, dict):
        return {str(key): REDACTED if str(key).lower() in _PRIVATE_FIELDS else redact(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def _active(runtime: Any) -> bool:
    return bool(getattr(runtime, "active", False))


def _record(runtime: Any, kind: str, data: dict[str, Any]) -> Any:
    return runtime.record(kind, redact(data))


def _issue(runtime: Any, code: str, message: str, *, severity: str = "error", **extra: Any) -> None:
    _record(runtime, "issue.reported", {"code": code, "severity": severity, "message": message,
                                     "source": "nh_protocol", **extra})


def _error(code: str, message: str) -> dict[str, str]:
    return {"errorCode": code, "errorMessage": message}


def _account(runtime: Any, account_id: str) -> dict:
    contexts = getattr(runtime, "auth_contexts", {})
    return contexts.get(account_id, {"account_id": account_id, "market": "domestic"})


def _instrument(runtime: Any, symbol: str, account_id: str = "default", market: str = "domestic") -> dict | None:
    return next((item for item in runtime.spec["instruments"]
                 if item["symbol"] == symbol and item.get("account_id", "default") == account_id
                 and item.get("market", "domestic") == market), None)


def _time_text(value: Any, market: str, options: dict | None = None) -> str:
    """내부 정밀 시각은 보존하고 공개 문자열만 규격/시험 조건으로 변환한다.

    기본 국내는 6자리, 해외는 14자리 KST다. milliseconds는 초 경계 시험에서
    사용자가 선택한 정밀도 변형일 때만 붙이며 NH 기본 규격이라고 주장하지 않는다.
    """
    try:
        moment = datetime.fromisoformat(str(value)).astimezone(KST)
        options = options or {}
        text = moment.strftime("%Y%m%d%H%M%S" if market == "overseas" else "%H%M%S")
        return text + (f"{moment.microsecond // 1000:03d}" if options.get("timestamp_precision") == "milliseconds" else "")
    except (TypeError, ValueError, OverflowError):
        return ""


def _clock_options(runtime: Any, order: dict) -> dict:
    if runtime.spec["case_id"] != "timestamp_boundary":
        return {}
    target = runtime.spec["intents"][runtime.spec["target_intent_index"]]
    if (order.get("symbol"), order.get("side"), order.get("account_id", "default")) != (
            target["symbol"], target["side"], target.get("account_id", "default")):
        return {}
    return runtime.spec.get("fault_options", {})


def _order_rows(order: dict, market: str = "domestic", options: dict | None = None) -> list[dict[str, str]]:
    """내부 원장 전체를 전달하지 않고 허용한 NH 필드만 만든다.

    국내 exec_qty는 체결별 수량이므로 개별 executions를 펼친다. 해외는
    실측된 누적 한 줄 방식을 유지한다. 조회를 반복해도 체결번호는 변하지 않는다.
    """
    received = "" if order.get("status") == "PENDING_ACCEPTANCE" else _time_text(order.get("display_created_at", order.get("accepted_at", order.get("created_at"))), market, options)
    filled, cancelled = int(order.get("filled", 0)), int(order.get("cancelled", 0))
    side = "1" if order["side"] == "BUY" else "2"
    if market == "overseas":
        # 12/8 실측: 전혀 체결되지 않고 취소된 해외 주문은 내역에서 사라진다.
        # 취소 확인은 O1의 org_ord_no/mod_tp=3으로 가능하며 원장 사실은 보존한다.
        if cancelled and not filled:
            return []
        status = {"PENDING_ACCEPTANCE": "1", "ACCEPTED": "1", "PARTIALLY_FILLED": "4",
                  "FILLED": "6", "CANCELLED": "3", "REJECTED": "9"}.get(order.get("status"), "1")
        executions = order.get("executions") or []
        last_execution = executions[-1] if executions else {}
        return [{
            "occurs1_ord_no": str(order["id"]), "occurs1_sym": order["symbol"],
            "occurs1_trd_tp": side, "occurs1_ord_rcv_tm": received, "occurs1_rejt_rsn": "",
            "occurs1_ord_sts": status, "occurs1_ord_sts_nm": str(order.get("status", "")),
            "occurs1_ord_qty": str(order["quantity"]), "occurs1_exec_qty": str(filled),
            "occurs1_per_exec_qty": str(last_execution.get("quantity", 0)),
            "occurs1_cxl_qty": str(cancelled), "occurs1_exec_no": str(last_execution.get("id", "")),
            "occurs1_exec_pric": str(last_execution.get("price", "0")),
            "occurs1_ord_avg_pric": str(order.get("avg_price") or "0"),
            "occurs1_ord_rem_qty": str(max(0, order["quantity"] - filled - cancelled)),
            "occurs1_exec_tm": _time_text(last_execution.get("at", ""), market, options),
        }]
    names = {"PENDING_ACCEPTANCE": "미접수", "ACCEPTED": "접수", "PARTIALLY_FILLED": "부분체결",
             "FILLED": "체결", "CANCELLED": "취소", "REJECTED": "거부"}
    codes = {"PENDING_ACCEPTANCE": "1", "ACCEPTED": "1", "PARTIALLY_FILLED": "4", "FILLED": "6", "CANCELLED": "3", "REJECTED": "9"}
    common = {
        "occurs1_ord_no": str(order["id"]), "occurs1_sym": str(order["symbol"]),
        "occurs1_trd_div": side, "occurs1_exch_rcv_tm": received,
        "occurs1_ord_rejt_rsn": "", "occurs1_cxl_qty": str(cancelled),
        "occurs1_ord_sts_nm": names.get(order.get("status"), str(order.get("status", ""))),
        "occurs1_ord_sts": codes.get(order.get("status"), "1"), "occurs1_ord_qty": str(order["quantity"]),
        "occurs1_rem_ord_qty": str(max(0, order["quantity"] - filled - cancelled)),
    }
    executions = order.get("executions") or []
    if not executions:
        return [{**common, "occurs1_exch_exec_no": "", "occurs1_exec_qty": "0", "occurs1_per_exec_qty": "0",
                 "occurs1_exec_pric": "0", "occurs1_avg_exec_pric": "0"}]
    return [{**common, "occurs1_exch_exec_no": str(execution["id"]),
             "occurs1_exec_qty": str(execution["quantity"]), "occurs1_per_exec_qty": str(execution["quantity"]), "occurs1_exec_pric": str(execution["price"]),
             "occurs1_avg_exec_pric": str(execution["price"])} for execution in executions]


def _order_row(order: dict) -> dict[str, str]:
    """이전 내부 호출 호환용. 공개 국내 API는 모든 개별 체결 행을 반환한다."""
    return _order_rows(order)[0]


def _o1(event: dict[str, Any], market: str | None = None, options: dict | None = None) -> dict | None:
    data = event.get("data") or {}
    order = data.get("order")
    if not order:
        return None
    market = market or order.get("market", "domestic")
    execution = data.get("execution") or {}
    kind = event.get("kind")
    if kind in {"order.accepted", "order.injected"}:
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
    is_overseas_cancel = market == "overseas" and kind == "order.cancelled"
    body = {
        "ord_no": str(data.get("cancel_order_id") if is_overseas_cancel else order["id"]),
        "sym": str(order["symbol"]), "trd_div": "1" if order["side"] == "BUY" else "2",
        "ord_sts": status, "ord_qty": str(order["quantity"]), "exec_qty": str(filled),
        "per_exec_qty": str(execution.get("quantity", 0)), "exec_pric": str(execution.get("price", "0")),
        "exec_avg_pric": str(order.get("avg_price") or "0"), "exec_no": str(execution.get("id", "")),
        "rem_ord_qty": str(max(0, int(order["quantity"]) - filled - cancelled)),
        "cxl_qty": str(cancelled), "err_cd": str(data.get("code") or ("0" if market == "overseas" else "")),
        "exec_tm": _time_text(event.get("at"), market, options) if execution else "",
        "rcv_tm": _time_text(order.get("display_created_at", order.get("accepted_at", order.get("created_at"))), market, options),
        "pric_cnd": ("1" if str(order.get("order_type", "2")) == "2" else "2") if market == "overseas" else str(order.get("order_type", "2")),
    }
    if market == "overseas":
        body.update({"org_ord_no": str(order["id"]) if is_overseas_cancel else "",
                     "mod_tp": "3" if is_overseas_cancel else "1"})
    return {"header": {"action_acnt": "000", "action_code": "O1"}, "body": body}


def _bar_rows(instrument: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, str]]:
    """제공한 1분봉만 KST 범위로 선택한다. 외부 과거 조회·합성 봉 생성은 없다."""
    start_day = str(payload.get("inq_strt_dt") or "00000000").replace("-", "")
    end_day = str(payload.get("inq_ed_dt") or "99999999").replace("-", "")
    start_time = str(payload.get("strt_tm") or "000000").zfill(6)
    end_time = str(payload.get("ed_tm") or "235959").zfill(6)
    rows = []
    for bar in instrument.get("bars", []):
        moment = datetime.fromisoformat(str(bar["start"]).replace("Z", "+00:00"))
        moment = (moment.replace(tzinfo=KST) if moment.tzinfo is None else moment).astimezone(KST)
        day, clock = moment.strftime("%Y%m%d"), moment.strftime("%H%M%S")
        if start_day <= day <= end_day and start_time <= clock <= end_time:
            rows.append({"occurs1_ref_dt": day, "occurs1_exch_tm": clock,
                "occurs1_open_pric": str(bar["open"]), "occurs1_high_pric": str(bar["high"]),
                "occurs1_low_pric": str(bar["low"]), "occurs1_close_pric": str(bar["close"]),
                "occurs1_cum_trd_qty": str(bar["volume"])})
    return sorted(rows, key=lambda row: (row["occurs1_ref_dt"], row["occurs1_exch_tm"]), reverse=True)


def create_nh_router(manager: Any) -> APIRouter:
    router = APIRouter()

    def legacy_context(method: str, *args: Any) -> tuple[Any, str] | None:
        # 옛 단일계좌 시험 fixture도 같은 프로토콜을 사용하게 하는 내부 호환이다.
        resolver = getattr(manager, method + "_context", None)
        if resolver:
            return resolver(*args)
        runtime = getattr(manager, method)(*args)
        return (runtime, "default") if runtime else None

    def begin(runtime: Any, request: Request, payload: Any, account_id: str = "default") -> None:
        runtime.first_seen()
        runtime.touch()
        runtime.engine.advance()
        _record(runtime, "http.request", {"method": request.method, "path": request.url.path,
                "headers": dict(request.headers), "body": payload, "account_id": account_id})

    async def reply(runtime: Any, request: Request, body: dict[str, Any], status: int = 200,
                    delay: float = 0.0, *, committed: bool | None = None) -> JSONResponse:
        if delay > 0:
            _record(runtime, "http.response.delayed", {"path": request.url.path, "delay_seconds": delay,
                    "order_committed": committed, "client_receipt": "unknown"})
            await asyncio.sleep(delay)
        _record(runtime, "http.response.attempt", {"method": request.method, "path": request.url.path,
                "status_code": status, "body": body, "delay_seconds": delay, "client_receipt": "unknown"})
        return JSONResponse(body, status_code=status)

    def authenticated_context(request: Request) -> tuple[Any, str] | None:
        parts = request.headers.get("Authorization", "").split(None, 1)
        return legacy_context("resolve_token", parts[1]) if len(parts) == 2 and parts[0].lower() == "bearer" else None

    def authenticated(request: Request) -> Any | None:
        context = authenticated_context(request)
        return context[0] if context else None

    @router.post("/auth-service/v1/token")
    async def token(request: Request) -> JSONResponse:
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/x-www-form-urlencoded":
            return JSONResponse(_error("E_SIM_FORM_REQUIRED", "Token requires form appkey/appsecret/grant_type."), status_code=400)
        try:
            fields = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            return JSONResponse(_error("E_SIM_INVALID_REQUEST", "The token form must use UTF-8."), status_code=400)
        payload = {key: values[-1] for key, values in fields.items()}
        context = legacy_context("resolve_credentials", payload.get("appkey", ""), payload.get("appsecret", ""))
        if context is None:
            return JSONResponse(_error("EGW023", "No active local account matches these credentials."), status_code=401)
        runtime, account_id = context
        begin(runtime, request, payload, account_id)
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        if payload.get("grant_type") != "client_credentials":
            _issue(runtime, "E_SIM_UNSUPPORTED_GRANT", "Only client_credentials is supported.")
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_GRANT", "Only client_credentials is supported."), 400)
        body = manager.issue_token(runtime, account_id) if hasattr(runtime, "auth_contexts") else manager.issue_token(runtime)
        return await reply(runtime, request, body)

    @router.get("/permission/v1/web-socket-key")
    async def websocket_key(request: Request) -> JSONResponse:
        context = authenticated_context(request)
        if context is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        runtime, account_id = context
        begin(runtime, request, {}, account_id)
        body = {"access_key": manager.issue_ws_key(runtime, account_id) if hasattr(runtime, "auth_contexts") else manager.issue_ws_key(runtime)}
        return await reply(runtime, request, body)

    @router.post("/trade/v1/{market}/{api}")
    async def trade(market: str, api: str, request: Request) -> JSONResponse:
        context = authenticated_context(request)
        if context is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        runtime, account_id = context
        try:
            payload = await request.json()
        except (ValueError, UnicodeDecodeError):
            begin(runtime, request, {"invalid_json": True}, account_id)
            return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "A JSON object is required."), 400)
        begin(runtime, request, payload, account_id)
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        if not isinstance(payload, dict):
            return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "A JSON object is required."), 400)
        if market not in {"domestic", "overseas"} or _account(runtime, account_id)["market"] != market:
            _issue(runtime, "E_SIM_ACCOUNT_MARKET_MISMATCH", "The token belongs to another market.", account_id=account_id)
            return await reply(runtime, request, _error("E_SIM_ACCOUNT_MARKET_MISMATCH", "Use the matching account token."), 403)
        supported = {"price", "price-bid", "orderable-quantity", "order", "order-history", "open-interest", "chart-minute"}
        if market == "domestic":
            supported.add("cancel")
        if api not in supported:
            message = f"Unsupported local NH API: {market}/{api}. No upstream fallback exists."
            _issue(runtime, "E_SIM_UNSUPPORTED_API", message)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_API", message), 400)

        if api == "order-history":
            orders = runtime.engine.history_orders(account_id=account_id, market=market)
            rows = [row for order in orders for row in _order_rows(order, market, _clock_options(runtime, order))]
            side_filter = str(payload.get("trd_div_cd" if market == "overseas" else "trd_div") or "0")
            if side_filter in {"1", "2"}:
                rows = [row for row in rows if row.get("occurs1_trd_tp" if market == "overseas" else "occurs1_trd_div") == side_filter]
            # 로컬 페이지 키는 실제 NH 서버의 페이지 토큰이라고 주장하지 않는다.
            page = str(payload.get("nxt_key") or "")
            if page in {"", "0", "99999999"}:
                offset = 0
            elif page.startswith("LOCALH:") and page[7:].isdigit():
                offset = int(page[7:])
            else:
                return await reply(runtime, request, _error("E_SIM_INVALID_PAGE", "Use the returned local history page key."), 400)
            selected = rows[offset:offset + 100]
            return await reply(runtime, request, {"Occurs1": selected, "nrec": str(len(selected)),
                    "nxt_key": f"LOCALH:{offset + 100}" if offset + 100 < len(rows) else ""})

        if api == "open-interest":
            positions = runtime.engine.snapshot()["positions"]
            rows = []
            for item in runtime.spec["instruments"]:
                if item.get("account_id", "default") != account_id or item.get("market", "domestic") != market:
                    continue
                key = item.get("key", item["symbol"] if account_id == "default" else f"{account_id}::{item['symbol']}")
                quantity = positions.get(key, 0)
                if quantity:
                    rows.append({"occurs1_sym": item["symbol"], "occurs1_opint_qty": str(abs(quantity)),
                                 "occurs1_trd_tp" if market == "overseas" else "occurs1_trd_div": "1" if quantity > 0 else "2"})
            return await reply(runtime, request, {"Occurs1": rows, "nxt_key": "", "nrec": str(len(rows))})

        if api == "price" and market == "overseas":
            inputs = payload.get("Iccurs1")
            inputs = [inputs] if isinstance(inputs, dict) else inputs
            if not isinstance(inputs, list) or not inputs or any(not isinstance(row, dict) for row in inputs):
                return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "Iccurs1 must contain exchange/symbol objects."), 400)
            rows = []
            for row in inputs:
                symbol, exchange = str(row.get("iccurs1_sym") or ""), str(row.get("iccurs1_exch_cd") or "")
                item = _instrument(runtime, symbol, account_id, market)
                if item is None or exchange != item.get("exchange"):
                    return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_SYMBOL", "Use the declared exchange and symbol."), 400)
                rows.append({"occurs1_sym": symbol, "occurs1_real_sym": symbol, "occurs1_exch_cd": exchange,
                             "occurs1_sym_nm": item["name"], "occurs1_last_pric": str(item["last"]),
                             "occurs1_bid_pric": str(item["bid"]), "occurs1_ask_pric": str(item["ask"])})
            return await reply(runtime, request, {"Occurs1": rows, "nrec": str(len(rows)), "simulation_note": "User supplied fixed prices; unprovided depth and other market fields are not invented."})

        symbol = str(payload.get("sym") or "")
        instrument = _instrument(runtime, symbol, account_id, market)
        if instrument is None:
            message = "This symbol is not registered under the token account."
            _issue(runtime, "E_SIM_UNSUPPORTED_SYMBOL", message, symbol=symbol, account_id=account_id)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_SYMBOL", message), 400)
        if market == "overseas" and api == "chart-minute" and str(payload.get("exch_cd") or "") != instrument.get("exchange"):
            return await reply(runtime, request, _error("E_SIM_EXCHANGE_MISMATCH", "Use the declared exchange."), 400)
        if api == "price":
            expiry = instrument.get("last_trade_date")
            last_day = datetime.strptime(expiry, "%Y-%m-%d").date() if expiry else None
            body = {"sym_nm": instrument["name"], "last_pric": str(instrument["last"]),
                "ask_pric": str(instrument["ask"]), "bid_pric": str(instrument["bid"]),
                "lst_trd_dt": last_day.strftime("%Y%m%d") if last_day else "",
                "rem_dy": str((last_day - datetime.now(KST).date()).days) if last_day else "",
                "mltplr": str(instrument["multiplier"])}
            if last_day is None:
                body["simulation_note"] = "Last trade date was not supplied; expiry fields are empty, not inferred."
            return await reply(runtime, request, body)
        if api == "price-bid":
            message = "Depth quantities were not supplied. Use the supplied best bid/ask price."
            _issue(runtime, "E_SIM_UNSUPPORTED_DEPTH", message, symbol=symbol)
            return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_DEPTH", message), 400)
        if api == "orderable-quantity":
            quantity = str(instrument["orderable_quantity"])
            if market == "domestic":
                return await reply(runtime, request, {"ord_psb_qty": quantity, "msg_cd": ""})
            # 문서에 있는 수량 필드만 선언한 고정 한도로 반환한다. 증거금·통화·금액은
            # 입력받지 않았으므로 값이 있는 것처럼 계산하지 않는다.
            return await reply(runtime, request, {"new_buy_ord_psb_qty": quantity, "buy_ord_psb_qty": quantity,
                "new_sel_ord_psb_qty": quantity, "sel_ord_psb_qty": quantity,
                "simulation_note": "Fixed per-order cap, not available margin. Close capacity and amounts are not modeled."})
        if api == "chart-minute":
            if str(payload.get("dcnt", "1")) != "1":
                _issue(runtime, "E_SIM_UNSUPPORTED_INTERVAL", "Only supplied one-minute bars are supported.")
                return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_INTERVAL", "Only supplied one-minute bars are supported."), 400)
            try:
                limit = int(str(payload.get("req_qty", "300")))
                if limit < 1:
                    raise ValueError()
            except ValueError:
                return await reply(runtime, request, _error("E_SIM_INVALID_REQUEST", "req_qty must be positive integer."), 400)
            rows = _bar_rows(instrument, payload)
            page = str(payload.get("nxt_key") or "99999999")
            if page == "99999999":
                offset = 0
            elif page.startswith("LOCAL:") and page[6:].isdigit():
                offset = int(page[6:])
            else:
                _issue(runtime, "E_SIM_UNSUPPORTED_PAGE", "Use returned local chart page key.")
                return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_PAGE", "Use returned local chart page key."), 400)
            selected = rows[offset:offset + limit]
            body = {"Occurs1": selected, "nrec": str(len(selected)),
                    "nxt_key": f"LOCAL:{offset + limit}" if offset + limit < len(rows) else ""}
            if not instrument.get("bars"):
                body["simulation_note"] = "No historical bars were supplied. Empty history cannot warm a strategy."
                _issue(runtime, "I_SIM_NO_HISTORY", body["simulation_note"], severity="info", symbol=symbol)
            return await reply(runtime, request, body)

        is_cancel = api == "cancel" or (market == "overseas" and str(payload.get("qt_div_cd", "1")) == "3")
        if market == "overseas" and str(payload.get("qt_div_cd", "1")) not in {"1", "3"}:
            _issue(runtime, "E_SIM_UNSUPPORTED_ORDER_TYPE", "Only new/cancel overseas orders are supported.")
            return await reply(runtime, request, {"err_cd": "E_SIM_UNSUPPORTED_ORDER_TYPE", "err_msg": "Only new/cancel supported.", "ord_no": ""})
        if market == "domestic" and not is_cancel and str(payload.get("exec_cnd_cd", "1")) != "1":
            _issue(runtime, "E_SIM_UNSUPPORTED_EXECUTION", "Only FAS is supported.")
            return await reply(runtime, request, {"msg_cd": "E_SIM_UNSUPPORTED_EXECUTION", "msg_cntn": "Only FAS is supported.", "ord_no": ""})
        side = {"1": "BUY", "2": "SELL"}.get(str(payload.get("trd_div_cd" if market == "overseas" else "trd_div") or ""))
        try:
            quantity = int(str(payload.get("ord_qty", "")))
        except ValueError:
            quantity = 0
        def order_response(code: str, message: str, number: str = "") -> dict:
            return {"err_cd": code or "00000", "err_msg": message, "ord_no": number} if market == "overseas" else {"msg_cd": code, "msg_cntn": message, "ord_no": number}
        if side is None or quantity <= 0:
            return await reply(runtime, request, order_response("E_SIM_INVALID_ORDER", "Valid side and positive quantity required."))
        if is_cancel:
            order_id = str(payload.get("org_ord_no") or "").lstrip("0")
            existing = next((o for o in runtime.engine.snapshot()["orders"] if str(o["id"]).lstrip("0") == order_id
                             and o.get("account_id", "default") == account_id), None)
            if existing and (existing["symbol"] != symbol or existing["side"] != side):
                return await reply(runtime, request, order_response("E_SIM_ORDER_MISMATCH", "Cancel fields do not match original order."))
            result = runtime.engine.cancel(order_id, quantity, account_id=account_id)
        else:
            raw_type = str(payload.get("glb_ord_tp_cd" if market == "overseas" else "ord_tp_cd", "1" if market == "overseas" else "2"))
            order_type = {"1": "2", "2": "1"}.get(raw_type) if market == "overseas" else raw_type
            if order_type not in {"1", "2"}:
                _issue(runtime, "E_SIM_UNSUPPORTED_ORDER_TYPE", "Only limit and market are supported.")
                return await reply(runtime, request, order_response("E_SIM_UNSUPPORTED_ORDER_TYPE", "Only limit and market are supported."))
            result = runtime.engine.submit(symbol, side, quantity, order_type=order_type, price=str(payload.get("ord_pric", "0")),
                                           account_id=account_id, market=market)
        if result.get("transport_failure"):
            # 주입한 요청 유실은 시험 대상 장애다. 도구 오류 issue로 바꾸어 전체
            # 결과를 ERROR로 덮어쓰지 않는다. 주문은 원장에 생성되지 않았다.
            return await reply(runtime, request, _error("503", "Service temporarily unavailable. Order outcome is not confirmed."),
                               503, float(result.get("delay_seconds") or 0), committed=False)
        accepted = bool(result.get("accepted"))
        order = result.get("order") or {}
        number = str(result.get("cancel_order_id") or order.get("id") or "") if accepted else ""
        return await reply(runtime, request, order_response("" if accepted else str(result.get("code") or "E_SIM_ORDER_REJECTED"),
                           "" if accepted else str(result.get("message") or "Order rejected."), number),
                           delay=float(result.get("delay_seconds") or 0), committed=bool(order))

    @router.websocket("/trade/ws-stream")
    async def stream(websocket: WebSocket) -> None:
        context = legacy_context("resolve_ws_key", websocket.query_params.get("access_key", ""))
        if context is None:
            await websocket.close(code=1008, reason="Invalid or inactive local access key")
            return
        runtime, account_id = context
        market = _account(runtime, account_id)["market"]
        quote_code = "FA" if market == "overseas" else "KA"
        await websocket.accept()
        runtime.first_seen()
        runtime.touch()
        _record(runtime, "ws.connected", {"path": websocket.url.path, "access_key": REDACTED, "account_id": account_id})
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
                sessions[session_id] = {f"{account_id}:{code}" if hasattr(runtime, "auth_contexts") else code for code in subscriptions}
            else:
                sessions.pop(session_id, None)
            runtime.ws_connected = bool(sessions)
            runtime.ws_subscriptions = sorted(set().union(*sessions.values())) if sessions else []

        async def send(message: dict[str, Any]) -> None:
            async with send_lock:
                if not _active(runtime):
                    return
                _record(runtime, "ws.send", {"message": message, "account_id": account_id, "client_receipt": "unknown"})
                await websocket.send_json(message)

        async def deliver(event: dict[str, Any]) -> None:
            order = (event.get("data") or {}).get("order") or {}
            if order.get("account_id", "default") != account_id or order.get("market", "domestic") != market:
                return
            delay = float(order.get("delivery_delay_seconds") or 0)
            if delay > 0:
                _record(runtime, "ws.order.delayed", {"order_id": order.get("id"), "event_kind": event.get("kind"), "delay_seconds": delay, "account_id": account_id})
                await asyncio.sleep(delay)
            if "O1" in subscriptions and _active(runtime):
                message = _o1(event, market, _clock_options(runtime, order))
                if message:
                    await send(message)

        async def receive() -> None:
            while _active(runtime):
                message = await websocket.receive_json()
                runtime.touch()
                _record(runtime, "ws.received", {"message": message, "account_id": account_id})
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
                if action not in {"A", "D"} or action_code not in {quote_code, "O1"} or (action_code == quote_code and _instrument(runtime, symbol, account_id, market) is None):
                    message_text = f"Only {quote_code} for supplied account symbols and O1 are supported."
                    _issue(runtime, "E_SIM_UNSUPPORTED_SUBSCRIPTION", message_text)
                    await send({"code": "RT_FAIL", "msg": message_text})
                    continue
                key = "O1" if action_code == "O1" else symbol
                subscriptions.add(key) if action == "A" else subscriptions.discard(key)
                connection_view(connected=True)
                _record(runtime, "ws.subscribed", {"action": action, "action_code": action_code, "action_sym": symbol, "account_id": account_id})
                await send({"code": "RT_INIT", "data": {"action": action, "action_code": action_code, "action_sym": symbol}, "msg": ""})

        async def ticks() -> None:
            last_ping = time.monotonic()
            while _active(runtime):
                await asyncio.sleep(0.5)
                if time.monotonic() - last_ping >= 5:
                    await send({"code": "pingpong"})
                    last_ping = time.monotonic()
                for item in runtime.spec["instruments"]:
                    if item["symbol"] in subscriptions and item.get("account_id", "default") == account_id and item.get("market", "domestic") == market:
                        now = datetime.now(KST)
                        await send({
                            "header": {"action_code": quote_code, "action_sym": item["symbol"], "synthetic": True},
                            "body": {"sym": item["symbol"], "last_pric": str(item["last"]), "exec_qty": "0",
                                     # 해외 거래소 현지 시간대는 입력받지 않았으므로
                                     # 한국 시간 필드만 채우고 exch_tm은 만들어 내지 않는다.
                                     "exch_tm": "" if market == "overseas" else now.strftime("%H%M%S"),
                                     "ko_trd_dt": now.strftime("%Y%m%d"), "ko_exec_tm": now.strftime("%H%M%S"),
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
                if "O1" in subscriptions and event.get("kind") in {"order.accepted", "order.injected", "order.filled", "order.cancelled", "order.rejected"}:
                    task = asyncio.create_task(deliver(event))
                    deliveries.add(task)
                    task.add_done_callback(delivery_done)

        async def monitor() -> None:
            while _active(runtime):
                await asyncio.sleep(0.2)

        try:
            initial = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            _record(runtime, "ws.received", {"message": initial, "account_id": account_id})
            body = initial.get("body") or {} if isinstance(initial, dict) else {}
            initial_header = initial.get("header") or {} if isinstance(initial, dict) else {}
            session_context = legacy_context("resolve_token", str(body.get("session_token") or "")) if isinstance(body, dict) else None
            if not isinstance(initial_header, dict) or initial_header.get("action") != "0" or not isinstance(body, dict) or body.get("action_code") != "session_init" or session_context != (runtime, account_id) or not _active(runtime):
                await send({"code": "INIT", "msg": "INIT_FAIL"})
                _issue(runtime, "E_SIM_WS_AUTH", "The WebSocket session token must belong to the same active local run.")
                return
            await send({"code": "INIT", "msg": "INIT_SUCCESS"})
            connection_view(connected=True)
            _record(runtime, "ws.session.initialized", {"run_id": runtime.id, "account_id": account_id})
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
            _record(runtime, "ws.closed", {"run_id": runtime.id, "state": getattr(runtime, "state", ""), "account_id": account_id})
            pending = workers + list(deliveries)
            for task in pending:
                task.cancel()
            # Starlette/AnyIO는 연결 종료 시 상위 취소 범위를 반복 취소할 수 있다.
            # 그 범위 안에서 gather/close를 그대로 기다리면 TestClient 또는 서버
            # 종료가 멈출 수 있어, 정리는 보호된 범위에서 유한 시간만 기다린다.
            # 위에서 원장·구독을 먼저 해제했으므로 종료 지연이 주문을 되돌리지 않는다.
            with anyio.CancelScope(shield=True):
                if pending:
                    done, unfinished = await asyncio.wait(pending, timeout=1)
                    for task in done:
                        if not task.cancelled():
                            task.exception()  # 이미 끝난 작업의 예외를 회수한다.
                    for task in unfinished:
                        task.cancel()
                    if unfinished:
                        _record(runtime, "ws.cleanup.incomplete", {"tasks": len(unfinished), "account_id": account_id,
                                "meaning": "연결 종료 대기 제한. 원장·구독은 이미 정리됨."})
                with anyio.move_on_after(1):
                    try:
                        await websocket.close(code=1000 if _active(runtime) else 1008)
                    except (RuntimeError, asyncio.CancelledError):
                        pass

    @router.api_route("/trade/{unsupported_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def unsupported_trade(unsupported_path: str, request: Request) -> JSONResponse:
        context = authenticated_context(request)
        if context is None:
            return JSONResponse(_error("EGW023", "Invalid or inactive local token."), status_code=401)
        runtime, account_id = context
        payload: Any = {}
        if await request.body():
            try:
                payload = await request.json()
            except (ValueError, UnicodeDecodeError):
                payload = {"invalid_json": True}
        begin(runtime, request, payload, account_id)
        if not _active(runtime):
            return await reply(runtime, request, _error("E_SIM_RUN_CLOSED", "This local run is closed."), 409)
        message = f"Unsupported local NH request: {request.method} /trade/{unsupported_path}. No upstream fallback exists."
        _issue(runtime, "E_SIM_UNSUPPORTED_API", message)
        return await reply(runtime, request, _error("E_SIM_UNSUPPORTED_API", message), 400)

    return router
