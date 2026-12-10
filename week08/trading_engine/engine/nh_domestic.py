"""NH 국내선물 연결 — 연결 규격(shared/contract.py)의 Connection 구현.

같은 코드가 실제 NH 모의서버(env=nh_demo)와 로컬 시험 서버(env=local_test)에 붙는다. 바뀌는 것은 주소와 키뿐이다.
4주차 nh_client.py · ws_feed.py 에서 검증한 호출 방식을 그대로 옮겼고, 반환값만 규격에 맞췄다.

규격에서 지키는 것
  · 주문·취소는 재전송하지 않는다. 응답이 없으면 UNKNOWN 을 돌려주고 판단은 엔진이 한다.
    예외 하나: 토큰 거절(401 · EGW023 · EGW05x)은 게이트웨이가 처리 전에 거절한 것이라(4주차 11/10 관찰)
    토큰을 다시 받아 한 번만 다시 보낸다. 주문이 서버에 닿지 않았으므로 중복 주문이 생기지 않는다.
  · 조회(주문내역·잔고)는 연결 실패 때 다시 시도해도 안전하므로 짧게 재시도한다.
  · 주문내역은 체결번호로 묶어 주문 하나의 누적 수량을 만든다.
    - 실제 NH: 체결마다 줄이 따로 옴 → 서로 다른 체결번호의 수량을 더함
    - 시험 서버(현재): 주문당 누적 한 줄 → 체결번호가 하나라 그 값을 그대로 씀
  · 접수 시각은 앞 6자리(HHMMSS)만 읽는다(시험 서버는 뒤에 000 이 붙어 9자리로 옴).

키는 인자로만 받는다. 이 모듈은 키·토큰·계좌를 파일이나 기록에 쓰지 않는다.
"""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
import time
from datetime import datetime
from typing import Any, Callable, Iterable
from urllib.parse import quote, urlparse

import requests

from engine.journal import KST
from shared.contract import (CancelResult, CancelStatus, Fill, Order, OrderRow, OrderState, PlaceResult, PlaceStatus,
                             Raw)

TOKEN_PATH = "/auth-service/v1/token"
WS_KEY_PATH = "/permission/v1/web-socket-key"
STREAM_PATH = "/trade/ws-stream"
PATHS = {
    "order": "/trade/v1/domestic/order",
    "cancel": "/trade/v1/domestic/cancel",
    "order-history": "/trade/v1/domestic/order-history",
    "open-interest": "/trade/v1/domestic/open-interest",
}
# 호출 간 최소 간격(초) — 4주차 nh_client.MIN_INTERVAL. 주문 0.25 · 조회 0.12.
MIN_GAP = {"order": 0.25, "cancel": 0.25, "order-history": 0.12, "open-interest": 0.12}
OK_CODES = {"", "0", "EGW002", "EGW013"}
READ_RETRIES = (0.5, 1.0)          # 조회 재시도 대기(초). 해소 한도 12초 안에서 다음 차례가 오므로 짧게.
LATE_RESPONSE_WAIT_S = 12.0        # 응답 없음(UNKNOWN) 뒤에도 주문 요청을 끊지 않고 기다리는 시간 = 해소 한도와 같게
QUERY_TIMEOUT_S = 3.0              # 조회 응답 대기. 4주차 정상 REST 최대 2,096ms → 0.5초 단위 올림 + 여유.


DOMESTIC_FIELDS = {"side": "occurs1_trd_div", "rcv_tm": "occurs1_exch_rcv_tm", "reject": "occurs1_ord_rejt_rsn",
                   "exec_no": "occurs1_exch_exec_no", "avg": "occurs1_avg_exec_pric", "cumulative": False}


def _token_rejected(code: str) -> bool:
    return code == "401" or code == "EGW023" or code.startswith("EGW05")


def _num(v: Any) -> float:
    try:
        return float(str(v).strip() or 0)
    except ValueError:
        return 0.0


def _body_failure(body: Any) -> tuple[str, str] | None:
    """응답 본문의 업무 오류 (코드, 메시지). 정상이면 None."""
    if not isinstance(body, dict):
        return None
    for c_field, m_field in (("errorCode", "errorMessage"), ("msg_cd", "msg_cntn"), ("err_cd", "err_msg"),
                             ("code", "message")):
        code = str(body.get(c_field) or "").strip()
        # 해외 주문 성공은 err_cd "00000"(정상처리)로 옴 → 0 으로만 된 코드는 정상(3주차 nh_overseas 와 같은 규칙)
        if code in OK_CODES or set(code) == {"0"}:
            continue
        msg = str(body.get(m_field) or body.get("message") or body.get("msg") or "").strip()
        return code, msg
    return None


def _hhmmss_today(raw: Any, now: datetime) -> datetime | None:
    """국내 HHMMSS(시험 서버는 HHMMSS000) · 해외 YYYYMMDDHHMMSS(12/4 실측) 둘 다 읽는다."""
    s = str(raw or "").strip()
    if len(s) == 14 and s.isdigit():
        try:
            return datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except ValueError:
            return None
    if len(s) < 6 or not s[:6].isdigit() or set(s) == {"0"}:
        return None
    try:
        t = datetime.strptime(s[:6], "%H%M%S").time()
    except ValueError:
        return None
    return datetime.combine(now.date(), t, KST)


class NHDomesticConnection:
    account = "domestic"
    PATHS = PATHS
    MIN_GAP = MIN_GAP
    FIELDS = DOMESTIC_FIELDS
    POSITION_SIDE = "occurs1_trd_div"     # 잔고의 매수/매도 구분 칸
    HISTORY_PAGES = 5

    def _history_payload(self, key: str) -> dict[str, Any]:
        return {"exec_div": "0", "trd_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0", "nxt_key": key}

    def __init__(self, base_url: str, app_key: str, app_secret: str, *, env: str,
                 call_log: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.env = env
        self.base = base_url.rstrip("/")
        self._key, self._secret = app_key, app_secret
        self.http = requests.Session()
        self._order_http = requests.Session()    # 주문 전용(늦은 응답을 기다리는 동안 조회와 섞이지 않게)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nh-order")
        if urlparse(self.base).hostname in ("127.0.0.1", "localhost"):
            self.http.trust_env = False          # 로컬 시험 서버는 프록시를 거치지 않음
            self._order_http.trust_env = False
        self.call_log = call_log
        self._token = ""
        self._token_at = 0.0
        self._last: dict[str, float] = {}
        self._http_lock = threading.Lock()
        self._ws_stop = threading.Event()
        self._ws_thread: threading.Thread | None = None
        self._order_cbs: list[Callable[[Fill], None]] = []
        # 실시간 호가(KB 국내 · FB 해외): 주문 통보(O1)와 같은 웹소켓 연결에 구독을 얹는다(연결을 더 열지 않음)
        self._book_subs: list[tuple[str, str]] = []
        self._books: dict[str, dict[str, Any]] = {}
        self._book_lock = threading.Lock()
        self._ws_obj: Any = None
        self.ws_live = threading.Event()

    # ───────────── 인증 ─────────────
    def _issue_token(self) -> None:
        t0 = time.perf_counter()
        r = self.http.post(self.base + TOKEN_PATH, timeout=QUERY_TIMEOUT_S,
                           data={"grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret})
        body = _json(r)
        self._log("token", r.status_code, t0, "" if r.ok else str(r.status_code))
        if not r.ok or not isinstance(body, dict) or not body.get("access_token"):
            raise RuntimeError(f"토큰 발급 거부 HTTP {r.status_code}: {str(body)[:160]}")
        self._token, self._token_at = str(body["access_token"]), time.monotonic()

    def _ensure_token(self) -> None:
        if not self._token:
            self._issue_token()

    # ───────────── 호출 한 번 ─────────────
    def _post(self, api: str, payload: dict[str, Any], timeout_s: float,
              http: requests.Session | None = None) -> tuple[requests.Response, Any]:
        """토큰 거절이면 재발급 후 한 번만 다시. 그 외 예외는 그대로 올린다(재전송 판단은 호출자)."""
        http = http or self.http
        with self._http_lock:
            gap = self.MIN_GAP[api] - (time.monotonic() - self._last.get(api, 0.0))
            if gap > 0:
                time.sleep(gap)
            self._last[api] = time.monotonic()
        self._ensure_token()
        for attempt in (1, 2):
            t0 = time.perf_counter()
            try:
                r = http.post(self.base + self.PATHS[api], json=payload, timeout=timeout_s,
                              headers={"Authorization": f"Bearer {self._token}"})
            except requests.RequestException as exc:
                self._log(api, None, t0, type(exc).__name__)
                raise
            body = _json(r)
            fail = _body_failure(body)
            code = fail[0] if fail else ("" if r.status_code < 400 else str(r.status_code))
            self._log(api, r.status_code, t0, code)
            if attempt == 1 and (r.status_code == 401 or _token_rejected(code)):
                if time.monotonic() - self._token_at > 1.0:
                    self._issue_token()
                else:
                    time.sleep(0.4)
                continue
            return r, body
        return r, body

    def _read(self, api: str, payload: dict[str, Any]) -> Any:
        """조회 — 연결 실패만 짧게 재시도. 업무 오류는 예외."""
        for wait in (*READ_RETRIES, None):
            try:
                r, body = self._post(api, payload, QUERY_TIMEOUT_S)
            except requests.RequestException:
                if wait is None:
                    raise
                time.sleep(wait)
                continue
            fail = _body_failure(body)
            if fail or r.status_code >= 400:
                raise RuntimeError(f"{api} 실패 HTTP {r.status_code} {fail or str(body)[:160]}")
            return body
        raise AssertionError("unreachable")

    # ───────────── 규격: 주문 ─────────────
    def _order_payload(self, order: Order) -> dict[str, Any]:
        return {"sym": order.symbol, "trd_div": "1" if order.side == "BUY" else "2",
                   "ord_tp_cd": "2" if order.type == "MKT" else "1", "ord_qty": str(order.qty),
                   "ord_pric": "0" if order.type == "MKT" else _price_str(order.price), "exec_cnd_cd": "1"}

    def place(self, order: Order, timeout_s: float) -> PlaceResult:
        """주문은 별도 세션·별도 스레드로 보내고 timeout_s 만 기다린다. 그 안에 응답이 없으면 UNKNOWN 으로 판단하되
        요청은 끊지 않고 LATE_RESPONSE_WAIT_S 까지 계속 기다린다 → 엔진이 PlaceResult.late() 로 늦은 응답을 확인."""
        payload = self._order_payload(order)
        sent = datetime.now(KST)
        fut = self._pool.submit(self._post, "order", payload, LATE_RESPONSE_WAIT_S, self._order_http)
        try:
            r, body = fut.result(timeout=timeout_s)
        except FutureTimeout:
            return PlaceResult(PlaceStatus.UNKNOWN, raw=Raw(exception=f"ReadTimeout: {timeout_s:g}초 안에 응답 없음 "
                                                                      "— 요청은 끊지 않고 늦은 응답을 기다림"),
                               sent_ts=sent, recv_ts=datetime.now(KST), late=lambda: self._late_place(fut, sent))
        except requests.RequestException as exc:
            return PlaceResult(PlaceStatus.UNKNOWN, raw=Raw(exception=f"{type(exc).__name__}: {str(exc)[:160]}"),
                               sent_ts=sent, recv_ts=datetime.now(KST))
        return self._place_result(r, body, sent)

    def _late_place(self, fut: Any, sent: datetime) -> PlaceResult | None:
        if not fut.done():
            return None
        try:
            r, body = fut.result()
        except Exception:                        # 늦게라도 연결이 실패하면 여전히 모름 → 근거 없음
            return None
        return self._place_result(r, body, sent)

    def _place_result(self, r: requests.Response, body: Any, sent: datetime) -> PlaceResult:
        recv = datetime.now(KST)
        fail = _body_failure(body)
        ord_no = str(body.get("ord_no") or "").strip() if isinstance(body, dict) else ""
        raw = Raw(r.status_code, fail[0] if fail else "", fail[1] if fail else "", body)
        if fail or r.status_code >= 400:
            if r.status_code >= 500:            # 서버 오류: 접수됐는지 모름 → 엔진이 주문내역으로 확인
                return PlaceResult(PlaceStatus.UNKNOWN, raw=raw, sent_ts=sent, recv_ts=recv)
            return PlaceResult(PlaceStatus.REJECTED, raw=raw, sent_ts=sent, recv_ts=recv)
        if not ord_no:                          # 성공 응답인데 주문번호가 없으면 판단 불가
            return PlaceResult(PlaceStatus.UNKNOWN, raw=raw, sent_ts=sent, recv_ts=recv)
        return PlaceResult(PlaceStatus.ACCEPTED, order_id=ord_no.lstrip("0") or ord_no, raw=raw,
                           sent_ts=sent, recv_ts=recv)

    def _cancel_payload(self, order: Order, order_id: str, qty: int) -> dict[str, Any]:
        return {"sym": order.symbol, "trd_div": "1" if order.side == "BUY" else "2", "ord_qty": str(qty),
                   "org_ord_no": order_id.zfill(10)}

    def cancel(self, order: Order, order_id: str, qty: int, timeout_s: float) -> CancelResult:
        payload = self._cancel_payload(order, order_id, qty)
        sent = datetime.now(KST)
        try:
            r, body = self._post("cancel", payload, timeout_s)
        except requests.RequestException as exc:
            return CancelResult(CancelStatus.UNKNOWN, raw=Raw(exception=f"{type(exc).__name__}: {str(exc)[:160]}"),
                                sent_ts=sent, recv_ts=datetime.now(KST))
        fail = _body_failure(body)
        raw = Raw(r.status_code, fail[0] if fail else "", fail[1] if fail else "", body)
        if fail or r.status_code >= 400:
            st = CancelStatus.UNKNOWN if r.status_code >= 500 else CancelStatus.REJECTED
            return CancelResult(st, raw=raw, sent_ts=sent, recv_ts=datetime.now(KST))
        return CancelResult(CancelStatus.CANCEL_ACCEPTED, raw=raw, sent_ts=sent, recv_ts=datetime.now(KST))

    # ───────────── 규격: 조회 ─────────────
    def orders(self, since: datetime | None = None) -> list[OrderRow]:
        rows: list[dict[str, Any]] = []
        key = ""
        for _ in range(self.HISTORY_PAGES):
            body = self._read("order-history", self._history_payload(key))
            rows.extend(body.get("Occurs1") or [])
            key = str(body.get("nxt_key") or "").strip()
            if not key:
                break
        out = group_order_rows(rows, self.account, datetime.now(KST), self.FIELDS)
        if since is not None:
            out = [x for x in out if x.exch_time is None or x.exch_time >= since]
        return out

    def balance(self) -> dict[str, int]:
        net: dict[str, int] = {}
        key = ""
        for _ in range(5):
            body = self._read("open-interest", {"nxt_key": key})
            for r in body.get("Occurs1") or []:
                sym = str(r.get("occurs1_sym") or "").strip()
                q = int(_num(r.get("occurs1_opint_qty")))
                if sym and q:
                    net[sym] = net.get(sym, 0) + (q if str(r.get(self.POSITION_SIDE)).strip() == "1" else -q)
            key = str(body.get("nxt_key") or "").strip()
            if not key:
                break
        return net

    # ───────────── 규격: 실시간 ─────────────
    def subscribe_quotes(self, symbols: Iterable[str], cb: Callable[[str, float, datetime], None]) -> None:
        raise NotImplementedError("실행 엔진 시험에는 시세 구독을 쓰지 않음 — 데모 전략 단계에서 추가")

    def subscribe_orders(self, cb: Callable[[Fill], None]) -> None:
        self._order_cbs.append(cb)
        if self._ws_thread is None:
            self._ws_thread = threading.Thread(target=self._ws_run, name="nh-domestic-o1", daemon=True)
            self._ws_thread.start()

    def watch_book(self, code: str, symbol: str) -> None:
        """실시간 호가 구독(KB · FB). 웹소켓이 이미 붙어 있으면 바로, 아니면 다음 연결 때(재연결 포함) 구독한다."""
        if (code, symbol) in self._book_subs:
            return
        self._book_subs.append((code, symbol))
        ws = self._ws_obj
        if ws is not None:
            try:
                ws.send(_msg("A", {"action_code": code, "action_sym": symbol}))
            except Exception:
                pass

    def book_snapshot(self, symbol: str) -> dict[str, Any] | None:
        """가장 최근 실시간 1호가 {bid, ask, recv_mono, updates}. 아직 못 받았으면 None."""
        with self._book_lock:
            b = self._books.get(symbol)
            return dict(b) if b else None

    def wait_ws(self, timeout_s: float = 10.0) -> bool:
        return self.ws_live.wait(timeout_s)

    def close(self) -> None:
        self._pool.shutdown(wait=False)
        self._ws_stop.set()
        if self._ws_thread:
            self._ws_thread.join(timeout=5)

    def _ws_key(self) -> str:
        self._ensure_token()
        r = self.http.get(self.base + WS_KEY_PATH, timeout=QUERY_TIMEOUT_S,
                          headers={"Authorization": f"Bearer {self._token}"})
        body = _json(r)
        k = str(body.get("access_key") or "").strip() if isinstance(body, dict) else ""
        if not r.ok or not k:
            raise RuntimeError(f"웹소켓 접속키 발급 실패 HTTP {r.status_code}")
        return k

    def _ws_run(self) -> None:
        from websockets.sync.client import connect
        backoff = (1.0, 2.0, 5.0)
        tries = 0
        while not self._ws_stop.is_set():
            try:
                url = (self.base.replace("https://", "wss://").replace("http://", "ws://")
                       + f"{STREAM_PATH}?access_key={quote(self._ws_key(), safe='')}")
                kw: dict[str, Any] = {"open_timeout": 10, "close_timeout": 2, "ping_interval": None}
                if urlparse(url).hostname in ("127.0.0.1", "localhost"):
                    kw["proxy"] = None
                with connect(url, **kw) as ws:
                    ws.send(_msg("0", {"action_code": "session_init", "session_token": self._token}))
                    while True:
                        m = json.loads(ws.recv(timeout=10))
                        if str(m.get("code", "")).lower() == "pingpong":
                            ws.send(json.dumps(m))
                            continue
                        if m.get("code") == "INIT" and m.get("msg") == "INIT_SUCCESS":
                            break
                        raise ConnectionError(f"세션 초기화 거절: {str(m)[:160]}")
                    ws.send(_msg("A", {"action_code": "O1"}))
                    for code, sym in list(self._book_subs):
                        ws.send(_msg("A", {"action_code": code, "action_sym": sym}))
                    self._ws_obj = ws
                    tries = 0
                    while not self._ws_stop.is_set():
                        try:
                            raw = ws.recv(timeout=1.0)
                        except TimeoutError:
                            continue
                        self._ws_handle(ws, raw)
            except Exception:
                if self._ws_stop.is_set():
                    break
            self._ws_obj = None
            self.ws_live.clear()
            self._ws_stop.wait(backoff[min(tries, len(backoff) - 1)])
            tries += 1

    def _ws_handle(self, ws: Any, raw: str) -> None:
        try:
            m = json.loads(raw)
        except ValueError:
            return
        code = m.get("code")
        if code is not None:
            if str(code).lower() == "pingpong":
                ws.send(raw)
            elif code == "RT_INIT" and (m.get("data") or {}).get("action_code") == "O1":
                self.ws_live.set()
            return
        ac = str((m.get("header") or {}).get("action_code"))
        if ac in ("KB", "FB"):
            self._on_book(m.get("header") or {}, m.get("body") or {})
            return
        if ac != "O1":
            return
        f = parse_o1(m.get("body") or {}, datetime.now(KST))
        if f:
            for cb in self._order_cbs:
                cb(f)

    def _on_book(self, header: dict[str, Any], body: dict[str, Any]) -> None:
        def num(x: Any) -> float | None:
            try:
                v = float(str(x).replace(",", ""))
                return v if v > 0 else None
            except (TypeError, ValueError):
                return None
        bid, ask = num(body.get("bid_pric_1")), num(body.get("ask_pric_1"))
        sym = str(header.get("action_sym") or body.get("sym") or "").strip()
        if not sym or bid is None or ask is None or ask < bid:
            return
        with self._book_lock:
            prev = self._books.get(sym) or {}
            self._books[sym] = {"bid": bid, "ask": ask, "recv_mono": time.monotonic(), "updates": prev.get("updates", 0) + 1}

    def _log(self, api: str, status: int | None, t0: float, code: str) -> None:
        if self.call_log:
            self.call_log({"ts": datetime.now(KST).isoformat(timespec="milliseconds"), "account": self.account,
                           "api": api, "http_status": status, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                           "error_code": code})


# ───────────── 변환 (시험하기 쉽게 함수로 분리) ─────────────
def parse_o1(b: dict[str, Any], now: datetime) -> Fill | None:
    """국내 O1: exec_qty=누적, per_exec_qty=이번 (공개 저장소 O1_K 모의 원본으로 확인)."""
    no = str(b.get("ord_no") or "").strip().lstrip("0")
    if not no:
        return None
    exec_no = str(b.get("exec_no") or "").strip()
    per = int(_num(b.get("per_exec_qty")))
    cum = int(_num(b.get("exec_qty")))
    return Fill(order_id=no, exec_no=exec_no if per > 0 else "", fill_qty=per if per > 0 else None,
                cum_qty=cum, price=_num(b.get("exec_pric")), event_ts=_hhmmss_today(b.get("exec_tm"), now),
                recv_ts=now, state_code=str(b.get("ord_sts") or ""), error_code=_err(b.get("err_cd")))


def _err(v: Any) -> str:
    """오류 코드. 해외 통보는 정상일 때 err_cd "0" 으로 옴(12/4 실측) → 0 으로만 된 코드는 오류 아님."""
    c = str(v or "").strip()
    return "" if not c or set(c) == {"0"} else c


def group_order_rows(rows: list[dict[str, Any]], account: str, now: datetime,
                     fields: dict[str, Any] = DOMESTIC_FIELDS) -> list[OrderRow]:
    """주문내역 줄들을 주문번호별 OrderRow 로.
    국내: 체결마다 줄이 따로 옴 → 서로 다른 체결번호의 수량을 더함(4주차 order_fills 와 같은 규칙).
    cumulative=True(해외): 주문당 누적 한 줄로 옴(12/4 실측) → 줄을 더하지 않고 가장 큰 값만 씀(과대 계산 방지)."""
    by_no: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        no = str(r.get("occurs1_ord_no") or "").strip().lstrip("0")
        if no:
            by_no.setdefault(no, []).append(r)
    out: list[OrderRow] = []
    for no, mine in by_no.items():
        execs: dict[str, dict[str, Any]] = {}
        for i, r in enumerate(mine):
            k = str(r.get(fields["exec_no"]) or "").strip().lstrip("0") or f"row{i}"
            execs[k] = r
        filled_rows = [r for r in execs.values() if _num(r.get("occurs1_exec_qty")) > 0]
        if len(filled_rows) > 1 and not fields["cumulative"]:
            filled = sum(_num(r.get("occurs1_exec_qty")) for r in filled_rows)
            avg = sum(_num(r.get("occurs1_exec_qty")) * _row_price(r, fields) for r in filled_rows) / filled
        else:
            best = max(mine, key=lambda r: _num(r.get("occurs1_exec_qty")))
            filled, avg = _num(best.get("occurs1_exec_qty")), _row_price(best, fields)
        first = mine[0]
        qty = int(max(_num(r.get("occurs1_ord_qty")) for r in mine))
        cancelled = int(max(_num(r.get("occurs1_cxl_qty")) for r in mine))
        reject = next((str(r.get(fields["reject"]) or "").strip() for r in mine
                       if str(r.get(fields["reject"]) or "").strip()), "")
        f = int(round(filled))
        if reject and f == 0:
            state = OrderState.REJECTED
        elif f >= qty > 0:
            state = OrderState.FILLED
        elif cancelled and f + cancelled >= qty:
            state = OrderState.CANCELED if f == 0 else OrderState.PARTIAL
        elif f > 0:
            state = OrderState.PARTIAL
        else:
            state = OrderState.ACCEPTED
        times = [t for t in (_hhmmss_today(r.get(fields["rcv_tm"]), now) for r in mine) if t]
        out.append(OrderRow(order_id=no, account=account, symbol=str(first.get("occurs1_sym") or "").strip(),
                            side="BUY" if str(first.get(fields["side"])).strip() == "1" else "SELL", qty=qty, filled=f,
                            cancelled=cancelled, avg_price=round(avg, 4), state=state,
                            exch_time=min(times) if times else None, reject_reason=reject))
    return out


def _row_price(r: dict[str, Any], fields: dict[str, Any] = DOMESTIC_FIELDS) -> float:
    return _num(r.get(fields["avg"])) or _num(r.get("occurs1_exec_pric"))


def _price_str(p: float | None) -> str:
    if p is None:
        raise ValueError("지정가 주문에는 가격이 필요합니다")
    return str(int(p)) if float(p).is_integer() else str(p)


def _msg(action: str, body: dict[str, Any]) -> str:
    return json.dumps({"header": {"api_ver": "1", "action": action}, "body": body}, ensure_ascii=False)


def _json(r: requests.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return r.text
