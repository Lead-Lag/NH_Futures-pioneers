"""N개 다리 · 두 계좌 실행 엔진.

4주차 pair_broker.py(두 다리 · 국내)를 일반화했다. 바뀐 점과 근거:
  · 다리 수 제한 없음, 다리마다 계좌(domestic/overseas)를 따로 지정
  · 연결부가 연결 규격(shared/contract.py)을 따르므로 실제 NH와 로컬 시험 서버를 바꿔 끼울 수 있음
  · 응답 없는 주문(UNKNOWN) 찾기를 고침 — 4주차 _find_unknown 의 약점 세 가지:
      ① 수량을 보지 않음 → 계좌·종목·방향·수량으로 매칭
      ② 후보가 여럿이면 가장 최근 것을 골랐음(추측) → 여럿이면 찾지 않고 안전한 중단
      ③ 「전송한 초 이후」만 봐서 초 단위 경계에서 놓칠 수 있었음 → 전송 2초 전부터 봄
    그리고 1.5초 한 번만 보던 것을 해소 한도(전송 후 12초)까지 1초마다 다시 봄
  · 체결 통보는 체결번호로 중복 제거하고, 포지션은 다리가 끝날 때 최종 체결 수량으로만 반영(이중 계산 방지)

엔진은 정상적인 API 응답·통보·조회로만 상태를 판단한다. 시험 서버의 원장이나 주입한 장애의 정답은 보지 않는다.

실행 전략(다리 순서)은 호출하는 쪽이 정한다. 기본 권장: 거래가 얇은 다리를 먼저 (4주차 「하이닉스 먼저」 —
첫 다리가 실패하면 아무것도 체결되지 않은 채 끝나고, 되돌릴 다리가 작다).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from engine.journal import KST, Journal
from shared.contract import (CancelStatus, Connection, Fill, Order, OrderRow, OrderState, PlaceStatus, Rules,
                             TradeState)


# ───────────────────────────── 시계 ─────────────────────────────
class Clock(Protocol):
    def now(self) -> datetime: ...
    def sleep(self, seconds: float) -> None: ...


class RealClock:
    def now(self) -> datetime:
        return datetime.now(KST)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


# ───────────────────────────── 거래 · 결과 ─────────────────────────────
@dataclass
class Leg:
    name: str
    order: Order
    # 이 다리의 체결 대기(초). None 이면 Rules.fill_timeout_s. 지정가 다리는 일부러 길게 기다렸다가
    # 안 체결되면 남은 수량을 취소하고 최종 수량을 확정한다(시장가와 같은 _cancel_rest 경로).
    fill_timeout_s: float | None = None
    # 지정가 다리가 대기 안에 다 체결되지 않으면(취소 확인 뒤 남은 수량) 그 수량을 바로 시장가로 보낸다.
    # 헤지 다리용: 되돌리기(첫 다리를 시장가로 반대 매매)보다 남은 다리를 시장가로 채우는 편이 노출·비용이 작다.
    fallback_market: bool = False


@dataclass
class TradeIntent:
    trade_id: str
    legs: list[Leg]                 # 이 순서대로 보낸다 (실행 전략)
    purpose: str = ""


@dataclass
class LegResult:
    name: str
    order: Order
    order_id: str = ""
    state: OrderState = OrderState.SENT
    filled: int = 0
    avg_price: float = 0.0
    sent_ts: datetime | None = None
    done_ts: datetime | None = None
    confirm: str = ""               # ws | rest
    message: str = ""


@dataclass
class TradeResult:
    trade_id: str
    state: TradeState
    legs: list[LegResult]
    unwinds: list[LegResult] = field(default_factory=list)
    message: str = ""
    one_leg_ms: int | None = None   # 첫 체결 다리 ~ 마지막 체결 다리 사이 (한쪽만 들고 있던 시간)


def _reverse(side: str) -> str:
    return "SELL" if side == "BUY" else "BUY"


def _signed(side: str, qty: int) -> int:
    return qty if side == "BUY" else -qty


# ───────────────────────────── 엔진 ─────────────────────────────
def _okey(account: str, order_id: str) -> str:
    """국내·해외 계좌는 주문번호를 따로 매긴다(같은 번호가 두 계좌에 있을 수 있음) → 계좌:주문번호로 구분."""
    return f"{account}:{order_id}"


class Executor:
    def __init__(self, connections: dict[str, Connection], journal: Journal, rules: Rules = Rules(),
                 clock: Clock | None = None, poll_step_s: float = 0.05):
        envs = {c.env for c in connections.values()}
        if len(envs) != 1:
            raise ValueError(f"한 실행 안에서 연결 대상이 섞였습니다: {envs} — 실행마다 하나로 고정")
        self.conns = connections
        self.j = journal
        self.rules = rules
        self.clock = clock or RealClock()
        self.poll_step_s = poll_step_s
        self.blocked: str = ""                                  # 비어 있지 않으면 신규 주문 차단 (이유)
        self.positions: dict[tuple[str, str], int] = {}         # (계좌, 종목) → 엔진이 아는 순포지션
        self.orders: dict[str, dict[str, Any]] = {}             # 주문번호 → 주문별 상태
        self.trades: dict[str, str] = {}                        # 거래 ID → TradeState
        self._known: dict[str, set[str]] = {a: set() for a in connections}
        self._fills: dict[str, dict[str, int]] = {}             # 계좌:주문번호 → {체결번호: 이번 체결량}
        self._cum: dict[str, int] = {}                          # 주문번호 → 통보 기준 누적 체결량
        self._rejects: dict[str, str] = {}                      # 주문번호 → 통보로 온 거부 코드
        self._lock = threading.Lock()
        self._seq = 0
        for acct, conn in connections.items():
            conn.subscribe_orders(lambda f, a=acct: self._on_fill(a, f))

    def sync_from_balance(self) -> None:
        """실행 시작 때 잔고로 엔진의 포지션을 맞춘다 (잔고 대조의 출발점)."""
        for acct, conn in self.conns.items():
            for sym, qty in conn.balance().items():
                if qty:
                    self.positions[(acct, sym)] = qty
        self.j.write("state", action="sync_from_balance",
                     positions=[{"account": a, "symbol": s, "qty": q} for (a, s), q in self.positions.items()])
        self._publish()

    # ── 바깥에 공개하는 상태 (판정기는 엔진 코드가 아니라 이 내용을 파일로 읽음) ──
    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ts": self.clock.now().isoformat(timespec="milliseconds"),
                "positions": [{"account": a, "symbol": s, "qty": q} for (a, s), q in sorted(self.positions.items()) if q],
                "orders": {k: {**v, "state": v["state"].value} for k, v in self.orders.items()},
                "trades": dict(self.trades),
                "blocked": bool(self.blocked),
                "blocked_reason": self.blocked,
            }

    def _publish(self) -> None:
        self.j.write_state(self.state())

    def _block(self, reason: str, trade_id: str = "") -> None:
        if not self.blocked:
            self.blocked = reason
            self.j.write("risk", trade_id=trade_id, action="block_new_orders", reason=reason)

    # ── 실시간 체결 통보 ──
    def _on_fill(self, account: str, f: Fill) -> None:
        with self._lock:
            ok = _okey(account, f.order_id)      # 계좌별로 주문번호가 따로 매겨지므로 계좌까지 붙여 구분
            seen = self._fills.setdefault(ok, {})
            dup = bool(f.exec_no) and f.exec_no in seen
            if not dup and f.exec_no and f.fill_qty is not None:
                seen[f.exec_no] = f.fill_qty
            cum = max(self._cum.get(ok, 0), f.cum_qty or 0, sum(seen.values()))
            self._cum[ok] = cum
            if f.error_code:
                self._rejects[ok] = f.error_code
        self.j.write("fill", account=account, order_id=f.order_id, event_ts=f.event_ts, exec_no=f.exec_no,
                     fill_qty=f.fill_qty, cum_qty=f.cum_qty, price=f.price, state_code=f.state_code,
                     error_code=f.error_code, duplicate=dup, engine_cum=cum)

    # ── 거래 하나 ──
    def execute(self, intent: TradeIntent) -> TradeResult:
        tid = intent.trade_id
        if self.blocked:
            self.j.write("risk", trade_id=tid, action="refuse", reason=self.blocked)
            return TradeResult(tid, TradeState.ABORTED, [], message=f"신규 주문 차단 중: {self.blocked}")
        self.trades[tid] = TradeState.PENDING.value
        self.j.write("state", trade_id=tid, trade_state="PENDING", purpose=intent.purpose,
                     legs=[{"leg": l.name, "account": l.order.account, "symbol": l.order.symbol,
                            "side": l.order.side, "qty": l.order.qty} for l in intent.legs])
        self._publish()

        results: list[LegResult] = []
        for leg in intent.legs:
            r = self._run_leg(tid, leg.name, leg.order, leg.fill_timeout_s)
            results.append(r)
            if (r.state in (OrderState.CANCELED, OrderState.PARTIAL) and leg.fallback_market
                    and leg.order.type == "LMT" and r.filled < leg.order.qty):
                # 지정가 대기 끝 → 취소로 최종 수량 확정됨 → 남은 수량만 시장가 (재전송이 아니라 확정된 잔량)
                self.j.write("risk", trade_id=tid, leg=leg.name, action="limit_fallback_market",
                             remaining=leg.order.qty - r.filled)
                fb = self._run_leg(tid, f"{leg.name}-mkt", replace(leg.order, qty=leg.order.qty - r.filled,
                                                                    type="MKT", price=None))
                results.append(fb)
                if fb.state != OrderState.FILLED:
                    break
                continue
            if r.state != OrderState.FILLED:
                break

        unwinds: list[LegResult] = []
        if self._all_done(intent, results):
            state, msg = TradeState.COMPLETE, "모든 다리 체결"
        elif any(r.state == OrderState.UNKNOWN for r in results) and not (
                self.rules.dedicated_account and self._recover_by_balance(tid, results)):
            # 결과를 모르는 다리가 있으면 되돌리기도 위험하다(그 다리가 실제로 체결됐다면 되돌린 쪽이 새 노출이 됨).
            state, msg = TradeState.BROKEN, "결과를 확인할 수 없는 다리 — 추측하지 않고 안전한 중단"
            self._block(msg, tid)
        elif self._all_done(intent, results):
            state, msg = TradeState.COMPLETE, "모든 다리 체결 (응답 없던 다리는 잔고로 확인)"
        elif not any(r.filled for r in results):
            state, msg = TradeState.ABORTED, f"체결 없이 끝남 ({results[-1].name}: {results[-1].state.value})"
        else:
            unwinds, ok = self._unwind(tid, [r for r in results if r.filled])
            if ok:
                state, msg = TradeState.UNWOUND, "체결된 다리를 되돌려 노출 0 (자동 복구)"
            else:
                state, msg = TradeState.BROKEN, "되돌리기 실패 — 안전한 중단"
                self._block(msg, tid)

        if state != TradeState.BROKEN and any(r.confirm == "balance" for r in results):
            msg += " · 응답 없던 다리는 잔고로 확인(엔진 전용 계좌)"
            if self.blocked:
                msg += " · 미확정 미체결 주문이 있어 신규 주문 차단"
        if state != TradeState.BROKEN and not self._reconcile(tid, results + unwinds):
            state, msg = TradeState.BROKEN, "잔고 대조 불일치 — 안전한 중단"
            self._block(msg, tid)

        filled_ts = [r.done_ts for r in results if r.done_ts and r.filled]
        one_leg = (round((max(filled_ts) - min(filled_ts)).total_seconds() * 1000)
                   if len(filled_ts) >= 2 else None)
        self.trades[tid] = state.value
        self.j.write("state", trade_id=tid, trade_state=state.value, message=msg, one_leg_ms=one_leg,
                     legs=[{"leg": r.name, "order_id": r.order_id, "state": r.state.value, "filled": r.filled,
                            "confirm": r.confirm} for r in results + unwinds])
        self._publish()
        return TradeResult(tid, state, results, unwinds, msg, one_leg)

    @staticmethod
    def _all_done(intent: TradeIntent, results: list[LegResult]) -> bool:
        """거래의 모든 다리가 수량만큼 체결됐나. 지정가 다리의 시장가 보충(<이름>-mkt)은 그 다리 수량에 합친다."""
        if any(r.state == OrderState.UNKNOWN for r in results):
            return False
        for leg in intent.legs:
            got = sum(r.filled for r in results if r.name == leg.name or r.name == f"{leg.name}-mkt")
            if got < leg.order.qty:
                return False
        return True

    # ── 다리 하나: 전송 → (UNKNOWN 해소) → 체결 대기 → (남은 수량 취소 → 최종 확정) ──
    def _run_leg(self, tid: str, name: str, order: Order, fill_timeout_s: float | None = None) -> LegResult:
        self._seq += 1
        order = replace(order, client_id=f"{tid}:{name}:{self._seq}")
        conn = self.conns[order.account]
        r = LegResult(name, order)
        r.sent_ts = self.clock.now()
        self.j.write("request", account=order.account, trade_id=tid, leg=name, client_id=order.client_id,
                     action="place", symbol=order.symbol, side=order.side, qty=order.qty, type=order.type,
                     price=order.price)
        pr = conn.place(order, self.rules.place_timeout_s)
        self.j.write("response", account=order.account, trade_id=tid, leg=name, client_id=order.client_id,
                     order_id=pr.order_id, action="place", status=pr.status.value,
                     raw={"http": pr.raw.http_status, "code": pr.raw.code, "message": pr.raw.message,
                          "exception": pr.raw.exception})
        if pr.status == PlaceStatus.REJECTED:
            r.state, r.message, r.done_ts = OrderState.REJECTED, f"{pr.raw.code} {pr.raw.message}".strip(), self.clock.now()
            return r
        if pr.status == PlaceStatus.UNKNOWN:
            found, late = self._resolve_unknown(tid, name, order, r.sent_ts, pr.late)
            if late is not None and late.status == PlaceStatus.REJECTED:
                r.state, r.done_ts = OrderState.REJECTED, self.clock.now()
                r.message = f"늦게 온 응답: 거부 {late.raw.code} {late.raw.message}".strip()
                return r
            if not found:
                r.state, r.done_ts = OrderState.UNKNOWN, self.clock.now()
                r.message = "응답 없음 · 해소 한도 안에 주문내역에서 하나로 찾지 못함 — 재전송 안 함"
                return r
            pr.order_id = found
        r.order_id = pr.order_id
        with self._lock:
            self._known[order.account].add(r.order_id)
            self.orders[_okey(order.account, r.order_id)] = {"trade_id": tid, "leg": name, "account": order.account, "symbol": order.symbol,
                                       "side": order.side, "qty": order.qty, "filled": 0, "state": OrderState.ACCEPTED}
        self._await_fill(tid, r, conn, fill_timeout_s)
        with self._lock:
            self.orders[_okey(order.account, r.order_id)].update(filled=r.filled, state=r.state)
            if r.filled:
                key = (order.account, order.symbol)
                self.positions[key] = self.positions.get(key, 0) + _signed(order.side, r.filled)
        self._publish()
        return r

    def _recover_by_balance(self, tid: str, results: list[LegResult]) -> bool:
        """엔진 전용 계좌에서만: 주문번호를 모르는 UNKNOWN 다리를 잔고 차이로 해소한다.
        성공하면 그 다리의 체결 수량을 정하고 True(이후 평소대로 완료·되돌리기·중단 판단). 근거가 맞지 않으면 False."""
        unknown = [r for r in results if r.state == OrderState.UNKNOWN]
        keys = [(r.order.account, r.order.symbol) for r in unknown]
        if any(r.order_id for r in unknown) or len(set(keys)) != len(keys):
            # 주문번호를 아는 UNKNOWN(취소 뒤 최종 상태 모름)은 주문이 아직 살아 있을 수 있어 잔고만으로 끝낼 수 없다
            return False
        live: list[str] = []
        plan: list[tuple[LegResult, int]] = []
        for r in unknown:
            acct, sym = r.order.account, r.order.symbol
            try:
                bal = self.conns[acct].balance().get(sym, 0)
                rows = self.conns[acct].orders(since=r.sent_ts - timedelta(seconds=self.rules.match_before_s))
            except Exception as exc:
                self.j.write("risk", trade_id=tid, leg=r.name, action="balance_recover_error", error=str(exc)[:200])
                return False
            with self._lock:
                expected = self.positions.get((acct, sym), 0)
            diff = bal - expected
            want = _signed(r.order.side, r.order.qty)
            hi = r.sent_ts + timedelta(seconds=self.rules.resolve_limit_s)
            lo = r.sent_ts - timedelta(seconds=self.rules.match_before_s)
            seen = [x for x in rows if self._matches(x, r.order, lo, hi)]
            live += [x.order_id for x in seen if x.filled + x.cancelled < x.qty]
            ok = diff == 0 or (diff * want > 0 and abs(diff) <= abs(want))
            # 주문내역에 후보가 하나도 안 보이면 「서버에 닿기 전 유실」과 「접수됐지만 아직 안 보임」을 구분할 수 없다.
            # 그때 잔고로 끝낼 수 있는 건 다리 전량이 이미 체결된 경우뿐(더 체결될 수량이 없음). 0 · 일부 체결이면 멈춘다
            # — 안 보이는 주문이 나중에 체결되면 모르는 포지션이 생기므로.
            if ok and not seen and abs(diff) != abs(want):
                ok = False
            self.j.write("risk", account=acct, trade_id=tid, leg=r.name, action="balance_recover", symbol=sym,
                         engine=expected, balance=bal, diff=diff, consistent=ok, candidates_seen=len(seen),
                         live_candidates=live)
            if not ok:
                return False
            plan.append((r, abs(diff)))
        for r, q in plan:
            r.filled, r.confirm, r.done_ts = q, "balance", self.clock.now()
            r.state = (OrderState.FILLED if q >= r.order.qty else OrderState.PARTIAL if q else OrderState.CANCELED)
            r.message = f"응답 없음 · 주문 특정 불가 → 잔고 차이로 체결 {q} 확인(엔진 전용 계좌)"
            if q:
                with self._lock:
                    key = (r.order.account, r.order.symbol)
                    self.positions[key] = self.positions.get(key, 0) + _signed(r.order.side, q)
        if live:
            self._block(f"정체를 확정하지 못한 미체결 주문 {', '.join(live)} — 노출은 잔고 기준으로 정리, 사람 확인 전 신규 주문 차단", tid)
        self._publish()
        return True

    def _resolve_unknown(self, tid: str, name: str, order: Order, sent: datetime,
                         late: Any = None) -> tuple[str, Any]:
        """응답 없는 주문을 찾는다. 재전송하지 않는다. 반환: (주문번호 또는 "", 늦게 온 응답 또는 None).
        근거 두 가지를 해소 한도(전송 후 12초)까지 1초마다 본다.
          · 늦게 온 주문 응답(late): 서버가 붙인 주문번호를 직접 알려 주므로 가장 확실 → 오면 바로 채택
          · 주문내역: 계좌·종목·방향·수량·시간 창이 맞는 후보가 하나일 때만 채택
        후보가 여럿이면 추측하지 않는다. 늦은 응답을 기다릴 수 있으면 한도까지 기다리고, 없으면 바로 포기."""
        rules, conn = self.rules, self.conns[order.account]
        lo = sent - timedelta(seconds=rules.match_before_s)
        hi = sent + timedelta(seconds=rules.resolve_limit_s)
        t_next = sent + timedelta(seconds=rules.first_query_s)
        tries = 0
        ambiguous_logged = False
        while True:
            self._sleep_until(t_next)
            tries += 1
            got = late() if late else None
            if got is not None:
                self.j.write("risk", account=order.account, trade_id=tid, leg=name, client_id=order.client_id,
                             action="late_response", attempt=tries, status=got.status.value, order_id=got.order_id)
                if got.status == PlaceStatus.ACCEPTED and got.order_id:
                    return got.order_id, got
                if got.status == PlaceStatus.REJECTED:
                    return "", got
                late = None                          # 늦은 응답도 판단 불가(UNKNOWN) → 주문내역만 봄
            try:
                rows = conn.orders(since=lo)
            except Exception as exc:                   # 조회 실패도 기록하고 다음 차례에 다시
                self.j.write("risk", account=order.account, trade_id=tid, leg=name, action="unknown_query_error",
                             error=str(exc)[:200], attempt=tries)
                rows = None
            if rows is not None:
                cands = [x for x in rows if self._matches(x, order, lo, hi)]
                self.j.write("risk", account=order.account, trade_id=tid, leg=name, client_id=order.client_id,
                             action="unknown_query", attempt=tries, candidates=[c.order_id for c in cands])
                if len(cands) == 1:
                    return cands[0].order_id, None
                if len(cands) > 1:
                    if not ambiguous_logged:
                        self.j.write("risk", account=order.account, trade_id=tid, leg=name, action="unknown_ambiguous",
                                     candidates=[c.order_id for c in cands], waiting_late_response=late is not None)
                        ambiguous_logged = True
                    if late is None:
                        return "", None
            if self.clock.now() >= hi:
                return "", None
            t_next = min(t_next + timedelta(seconds=rules.query_interval_s), hi)

    def _matches(self, row: OrderRow, order: Order, lo: datetime, hi: datetime) -> bool:
        if row.order_id in self._known[order.account]:
            return False
        if (row.account, row.symbol, row.side, row.qty) != (order.account, order.symbol, order.side, order.qty):
            return False
        if row.exch_time is None:          # 시각을 모르면 시간으로 제외하지 않는다(여럿이면 어차피 중단)
            return True
        return lo <= row.exch_time <= hi

    def _await_fill(self, tid: str, r: LegResult, conn: Connection, timeout_s: float | None = None) -> None:
        rules = self.rules
        start = self.clock.now()
        deadline = start + timedelta(seconds=rules.fill_timeout_s if timeout_s is None else timeout_s)
        next_rest = start + timedelta(seconds=rules.first_query_s)
        row: OrderRow | None = None
        while self.clock.now() < deadline:
            with self._lock:
                ok = _okey(r.order.account, r.order_id)
                cum, rej = self._cum.get(ok, 0), self._rejects.get(ok, "")
            if rej:
                r.state, r.confirm, r.message, r.done_ts = OrderState.REJECTED, "ws", f"통보 거부 {rej}", self.clock.now()
                r.filled = cum
                return
            if cum >= r.order.qty:
                r.state, r.filled, r.confirm, r.done_ts = OrderState.FILLED, cum, "ws", self.clock.now()
                row = self._find_row(conn, r.order_id)          # 평균가는 주문내역에서 (없어도 진행)
                if row:
                    r.avg_price = row.avg_price
                return
            if self.clock.now() >= next_rest:
                next_rest = self.clock.now() + timedelta(seconds=rules.query_interval_s)
                row = self._find_row(conn, r.order_id)
                if row and row.state == OrderState.REJECTED:
                    r.state, r.confirm, r.message, r.done_ts = OrderState.REJECTED, "rest", row.reject_reason, self.clock.now()
                    r.filled = row.filled
                    return
                if row and row.filled >= r.order.qty:
                    r.state, r.filled, r.avg_price, r.confirm, r.done_ts = (OrderState.FILLED, row.filled, row.avg_price,
                                                                            "rest", self.clock.now())
                    return
            self.clock.sleep(self.poll_step_s)
        self._cancel_rest(tid, r, conn, row)

    def _cancel_rest(self, tid: str, r: LegResult, conn: Connection, row: OrderRow | None) -> None:
        """체결 대기 시간이 지나면 남은 수량을 취소하고, 취소 뒤 주문내역으로 최종 수량을 확정한다
        (취소 직전 체결 대비 — 취소 요청 응답만으로는 끝난 것이 아님)."""
        with self._lock:
            known = max(self._cum.get(_okey(r.order.account, r.order_id), 0), row.filled if row else 0)
        remain = r.order.qty - known
        r.state = OrderState.CANCEL_PENDING
        with self._lock:
            self.orders[_okey(r.order.account, r.order_id)]["state"] = OrderState.CANCEL_PENDING
        self.j.write("request", account=r.order.account, trade_id=tid, leg=r.name, order_id=r.order_id,
                     action="cancel", qty=remain)
        cr = conn.cancel(r.order, r.order_id, remain, self.rules.place_timeout_s)
        self.j.write("response", account=r.order.account, trade_id=tid, leg=r.name, order_id=r.order_id,
                     action="cancel", status=cr.status.value, raw={"code": cr.raw.code, "message": cr.raw.message})
        sent = self.clock.now()
        hi = sent + timedelta(seconds=self.rules.resolve_limit_s)
        t_next = sent + timedelta(seconds=self.rules.first_query_s)
        final: OrderRow | None = None
        while True:
            self._sleep_until(t_next)
            final = self._find_row(conn, r.order_id) or final
            if final and final.filled + final.cancelled >= r.order.qty:
                break
            if self.clock.now() >= hi:
                break
            t_next = min(t_next + timedelta(seconds=self.rules.query_interval_s), hi)
        r.confirm, r.done_ts = "rest", self.clock.now()
        if final and final.filled + final.cancelled >= r.order.qty:
            r.filled, r.avg_price = final.filled, final.avg_price
            r.state = (OrderState.FILLED if final.filled >= r.order.qty
                       else OrderState.PARTIAL if final.filled else OrderState.CANCELED)
            r.message = f"대기 초과 → 취소 요청({cr.status.value}) → 최종 체결 {final.filled} · 취소 {final.cancelled}"
        else:
            r.filled = final.filled if final else known
            r.state = OrderState.UNKNOWN
            r.message = f"취소 요청({cr.status.value}) 뒤 최종 상태를 확인하지 못함 — 남은 수량 재전송 금지"

    def _find_row(self, conn: Connection, order_id: str) -> OrderRow | None:
        try:
            for x in conn.orders():
                if x.order_id == order_id:
                    return x
        except Exception as exc:
            self.j.write("risk", account=conn.account, order_id=order_id, action="orders_query_error", error=str(exc)[:200])
        return None

    # ── 되돌리기 ──
    def _unwind(self, tid: str, filled: list[LegResult]) -> tuple[list[LegResult], bool]:
        """체결된 다리를 나중에 체결된 것부터 반대로 되돌린다. 남은 수량만 최대 unwind_retries 번 다시."""
        out: list[LegResult] = []
        for r in reversed(filled):
            remain = r.filled
            for k in range(1, self.rules.unwind_retries + 2):
                if remain <= 0:
                    break
                back = Order(r.order.account, r.order.symbol, _reverse(r.order.side), remain, "MKT")
                u = self._run_leg(tid, f"{r.name}-unwind{k}", back)
                out.append(u)
                if u.state == OrderState.UNKNOWN:
                    return out, False                       # 결과 모름 → 더 보내지 않음
                remain -= u.filled
            if remain > 0:
                return out, False
        return out, True

    # ── 잔고 대조 ──
    def _reconcile(self, tid: str, legs: list[LegResult]) -> bool:
        keys = {(r.order.account, r.order.symbol) for r in legs}
        ok = True
        for acct in {a for a, _ in keys}:
            try:
                bal = self.conns[acct].balance()
            except Exception as exc:
                self.j.write("risk", account=acct, trade_id=tid, action="balance_error", error=str(exc)[:200])
                return False
            for a, sym in keys:
                if a != acct:
                    continue
                mine, theirs = self.positions.get((a, sym), 0), bal.get(sym, 0)
                self.j.write("state", account=a, trade_id=tid, action="reconcile", symbol=sym,
                             engine=mine, balance=theirs, match=(mine == theirs))
                ok &= mine == theirs
        return ok

    def _sleep_until(self, t: datetime) -> None:
        self.clock.sleep((t - self.clock.now()).total_seconds())
