"""데모 전략 — 국내 미국달러 선물 ↔ SGX 미니 원달러 선물 스프레드 (실제 NH 모의서버 전용).

같은 원/달러 환율이 두 시장에서 따로 거래된다. 두 가격을 같은 단위(원/달러)로 맞춘 차이가 평소보다 벌어지면
비싼 쪽을 팔고 싼 쪽을 사서(헤지된 묶음) 차이가 돌아오면 청산한다. 목적은 수익 검증이 아니라
「전략 신호 → 실행 엔진 → 두 계좌 주문」이 실제 서버에서 안전하게 도는지 보이는 것이다.

  상품(12/8 모의서버 조회, results/demo_products_20261208_145711.json)
    · 국내 미국달러 F 202612  A756C000 : 원/달러, 1계약 = 1만 달러, 호가 0.10원 = 1,000원
    · SGX 미니 원달러 202612  MKUZ26   : 달러/1,000원, 1계약 = 2,500만 원(약 1.9만 달러), 호가 0.0001 = 2.5달러
  단위 맞추기   S = 1000 / MKU 가격 (원/달러)        스프레드 = 국내 가격 − S (원)
  헤지 비율     국내 2계약(2만 달러) : MKU 1계약(약 1.9만 달러). MKU 는 원화 가격이라 달러가 오르면 내린다
                → 「달러 매수」 묶음 = 국내 매수 2 + MKU 매수 1 (방향이 같아야 헤지)
  가격         매수·매도 1호가의 중간값(호가가 없거나 뒤집혀 있으면 마지막 체결가). 호가 차이가 max_book_ticks 보다 넓으면 진입 안 함
  신호         최근 window 개 스프레드의 평균·표준편차로 z 점수
                z ≥ +entry_z → 국내가 비쌈 → 묶음 매도(국내 매도 2 + MKU 매도 1)
                z ≤ −entry_z → 국내가 쌈   → 묶음 매수(국내 매수 2 + MKU 매수 1)
                (최소 min_hold 초 보유 뒤) |z| ≤ exit_z, 또는 보유 max_hold 초, 또는 실행 끝 → 청산
  다리 순서     거래가 얇은 MKU 먼저(4주차 「얇은 다리 먼저」와 같은 이유: 첫 다리가 실패하면 아무것도 안 남음)
  엔진         엔진 전용 계좌 규칙(Rules.dedicated_account). 시작 잔고가 0이 아니면 실행 거부

    # week08/trading_engine 에서, 국내·해외 모의 키 4개를 이 터미널에만
    python -m tools.demo_leadlag --collect-only --minutes 60       # 1) 시세만 기록 → 해소 한도·스프레드 통계
    python -m tools.demo_leadlag --minutes 30 --resolve-limit 12    # 2) 신호대로 주문
    python -m tools.demo_leadlag --minutes 30 --force-first         #    (시연용) 준비가 끝나면 첫 진입을 바로 한 번
    python -m tools.demo_leadlag --minutes 30 --limit --limit-wait 20   # 3) 지정가: MKU 를 내 쪽 1호가에 지정가로

  지정가 모드(--limit)  진입·청산 모두 첫 다리 MKU 를 내 쪽 1호가(매수=매수 1호가, 매도=매도 1호가)에 지정가로 내고
                limit_wait 초 기다린다. 안 체결되면 엔진이 취소하고 최종 수량을 확인(해외는 취소 통보) → 아무것도 안 남음
                (ABORTED). 체결되면 국내 2계약을 바로 시장가로 헤지. 한쪽 노출은 MKU 「체결」 시점부터 잰다.
                청산이 안 체결되면 묶음(헤지 상태)을 그대로 들고 다음 신호를 기다리고, 보유 max_hold 초가 지나거나
                실행이 끝나면 시장가로 청산. 취소가 거절되고 최종 상태를 모르면 엔진이 멈춘다(BROKEN · 사람 확인).

결과: results/demo_<시각>/ quotes.csv · signals.jsonl · events.jsonl · engine_state.json · api_calls.jsonl · summary.json · summary.md
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics as st
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.executor import Executor, Leg, TradeIntent  # noqa: E402
from engine.journal import KST, Journal, scrub  # noqa: E402
from shared.contract import ENV_NH_DEMO, Order, Rules, TradeState, exposure_time_limit  # noqa: E402
from tools.check_demo_products import DEMO_URL, DomQuote, OvsQuote  # noqa: E402

DOM_SYM, MKU_SYM, MKU_EXCH = "A756C000", "MKUZ26", "FSGX"
DOM_QTY, MKU_QTY = 2, 1
DOM_TICK, MKU_TICK = 0.10, 0.0001
DOM_MULT = 10_000          # 국내: 가격(원/달러) 1원 변화 = 1만 원
MKU_MULT = 25_000          # MKU: 가격(달러/1,000원) 1 변화 = 2.5만 달러 (호가 0.0001 = 2.5달러)
LOSS_BUDGET_KRW = 100_000  # 해소 한도 계산 기준 = 페어와 같은 10만 원(비교 가능하게)


# ───────────────────────── 신호 (순수 함수 — 시험 가능) ─────────────────────────
def to_krw_per_usd(mku: float) -> float:
    return 1000.0 / mku


@dataclass
class SpreadSignal:
    window: int = 120
    entry_z: float = 2.0
    exit_z: float = 0.5
    max_hold_s: float = 300.0
    min_hold_s: float = 30.0       # 진입 직후 바로 청산하며 왕복 비용만 쓰는 것을 막음

    def __post_init__(self):
        self.xs: deque[float] = deque(maxlen=self.window)

    def update(self, spread: float) -> float | None:
        """스프레드를 넣고, 넣기 전까지의 창으로 z 점수(창이 덜 찼거나 변동이 없으면 None)."""
        z = None
        if len(self.xs) == self.window:
            sd = st.pstdev(self.xs)
            if sd > 1e-9:
                z = (spread - st.fmean(self.xs)) / sd
        self.xs.append(spread)
        return z

    def decide(self, position: str, z: float | None, held_s: float) -> str:
        """position: '' | 'LONG' | 'SHORT' (묶음 기준). 반환: '' | 'BUY' | 'SELL' | 'EXIT'."""
        if position:
            if held_s >= self.max_hold_s:
                return "EXIT"
            if held_s >= self.min_hold_s and z is not None and abs(z) <= self.exit_z:
                return "EXIT"
            return ""
        if z is None:
            return ""
        if z >= self.entry_z:
            return "SELL"
        if z <= -self.entry_z:
            return "BUY"
        return ""


def bundle_legs(side: str, tag: str, mku_limit: float | None = None, wait_s: float | None = None,
                dom_limit: float | None = None, dom_wait_s: float | None = None) -> list[Leg]:
    """묶음: MKU 먼저(얇은 다리), 그다음 국내. 두 다리 방향이 같아야 헤지(MKU 는 원화 가격).
    mku_limit 가 있으면 MKU 를 그 가격의 지정가로 내고 wait_s 초 기다린다(안 체결되면 취소 → 아무것도 안 남음).
    dom_limit 가 있으면 국내(헤지 다리)도 지정가로 dom_wait_s 초 기다리고, 안 체결된 수량은 바로 시장가로 보충
    (헤지가 우선: 노출 시간 = MKU 체결 ~ 국내 체결이 해소 한도 안에 들어야 함)."""
    mku = (Order("overseas", MKU_SYM, side, MKU_QTY, "LMT", mku_limit) if mku_limit
           else Order("overseas", MKU_SYM, side, MKU_QTY))
    dom = (Order("domestic", DOM_SYM, side, DOM_QTY, "LMT", dom_limit) if dom_limit
           else Order("domestic", DOM_SYM, side, DOM_QTY))
    return [Leg(f"{tag}_mku", mku, wait_s if mku_limit else None),
            Leg(f"{tag}_dom", dom, dom_wait_s if dom_limit else None, fallback_market=bool(dom_limit))]


def passive_price(side: str, bid: float | None, ask: float | None, improve_ticks: int = 0,
                  tick: float = MKU_TICK) -> float | None:
    """내 쪽 1호가 지정가. 매수 = 매수 1호가(+개선 틱), 매도 = 매도 1호가(−개선 틱). 상대 호가를 넘지 않게(그러면 시장가와 같음)."""
    if bid is None or ask is None or ask < bid:
        return None
    if side == "BUY":
        p = bid + improve_ticks * tick
        p = min(p, ask - tick) if ask - bid > tick / 2 else bid
    else:
        p = ask - improve_ticks * tick
        p = max(p, bid + tick) if ask - bid > tick / 2 else ask
    return round(p, 4)


def saved_vs_market_krw(side: str, price: float, bid: float, ask: float, usdkrw: float) -> float:
    """시장가(상대 1호가)로 냈을 때보다 아낀 금액(원). 매수면 매도 1호가 − 내 가격."""
    gap = (ask - price) if side == "BUY" else (price - bid)
    return round(gap * MKU_MULT * MKU_QTY * usdkrw)


def bundle_pnl_krw(side: str, entry: dict[str, float], exit_: dict[str, float], usdkrw: float) -> float | None:
    """묶음 한 번 왕복 손익(원, 수수료 제외). entry/exit_: {'dom': 평균가, 'mku': 평균가}."""
    if not all(entry.get(k) and exit_.get(k) for k in ("dom", "mku")):
        return None
    sign = 1 if side == "BUY" else -1
    dom = (exit_["dom"] - entry["dom"]) * DOM_MULT * DOM_QTY * sign
    mku = (exit_["mku"] - entry["mku"]) * MKU_MULT * MKU_QTY * sign * usdkrw
    return round(dom + mku)


# ───────────────────────── 해소 한도 재계산 ─────────────────────────
def moves_by_horizon(rows: list[dict], key: str, value_per_unit, horizons=range(1, 121)) -> dict[float, list[float]]:
    """rows: 시각순 시세 기록. 각 시점에서 h초 뒤(처음으로 h초 이상 지난 기록) 가격 변화의 원화 금액 절댓값."""
    ts = [r["t"] for r in rows]
    out: dict[float, list[float]] = {}
    for h in horizons:
        xs, j = [], 0
        for i, r in enumerate(rows):
            j = max(j, i)
            while j < len(rows) and ts[j] - ts[i] < h:
                j += 1
            if j >= len(rows):
                break
            if ts[j] - ts[i] > h + 2:             # 조회가 끊긴 구간은 건너뜀
                continue
            xs.append(abs(rows[j][key] - r[key]) * value_per_unit(r))
        out[float(h)] = xs
    return out


def resolve_limit(rows: list[dict], budget: float = LOSS_BUDGET_KRW, prob: float = 0.01) -> dict[str, Any]:
    """한 다리만 들고 있을 때(첫 다리 MKU 만 · 되돌리는 동안 국내만) 손실이 budget 이상일 확률 prob 미만인 최대 보유 시간."""
    mku = moves_by_horizon(rows, "mku", lambda r: MKU_MULT * MKU_QTY * r["dom"])
    dom = moves_by_horizon(rows, "dom", lambda r: DOM_MULT * DOM_QTY)
    lim_mku, lim_dom = exposure_time_limit(mku, budget, prob), exposure_time_limit(dom, budget, prob)

    def share(m, h):
        xs = m.get(float(h)) or []
        return round(100 * sum(1 for x in xs if x >= budget) / len(xs), 2) if xs else None
    both = [x for x in (lim_mku, lim_dom) if not math.isnan(x)]
    return {"budget_krw": budget, "prob": prob, "samples": len(rows),
            "limit_mku_only_s": None if math.isnan(lim_mku) else lim_mku,
            "limit_dom_only_s": None if math.isnan(lim_dom) else lim_dom,
            "limit_s": min(both) if both else None,
            "max_horizon_s": 120, "share_at_12s_pct": {"mku": share(mku, 12), "dom": share(dom, 12)},
            "note": "120초 안에서 한도에 닿지 않으면 120초(측정 범위 끝)로 표시 — 실제 한도는 그보다 길 수 있음"}


# ───────────────────────── 실행 ─────────────────────────
def _row(body: Any) -> dict:
    if isinstance(body, dict) and isinstance(body.get("Occurs1"), list) and body["Occurs1"]:
        return body["Occurs1"][0] if isinstance(body["Occurs1"][0], dict) else {}
    return body if isinstance(body, dict) else {}


def _field(row: dict, suffix: str) -> float | None:
    for k, v in row.items():
        if k == suffix or k.endswith("_" + suffix):
            try:
                x = float(str(v).strip())
                return x if x > 0 else None
            except ValueError:
                return None
    return None


def last_price(body: Any) -> float | None:
    return _field(_row(body), "last_pric")


def book(body: Any) -> dict[str, float | None]:
    """현재가 응답 → 마지막 체결가 · 매수/매도 1호가 · 신호에 쓸 가격(호가가 정상이면 중간값, 아니면 마지막 체결가).
    칸 이름은 2주차(국내 bid_pric/ask_pric)·3주차(해외 occurs1_bid_pric/ask_pric) 실행에서 쓴 것."""
    row = _row(body)
    last, bid, ask = _field(row, "last_pric"), _field(row, "bid_pric"), _field(row, "ask_pric")
    ok = bid is not None and ask is not None and ask >= bid
    return {"last": last, "bid": bid if ok else None, "ask": ask if ok else None,
            "px": (bid + ask) / 2 if ok else last, "basis": "mid" if ok else "last"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30.0, help="실행 길이(분). 끝나면 남은 묶음을 청산")
    ap.add_argument("--collect-only", action="store_true", help="주문 없이 시세만 기록(해소 한도·스프레드 통계용)")
    ap.add_argument("--poll", type=float, default=1.0, help="시세 조회 간격(초)")
    ap.add_argument("--window", type=int, default=120, help="z 점수 창(시세 개수). 1초 간격이면 2분")
    ap.add_argument("--entry-z", type=float, default=2.0)
    ap.add_argument("--exit-z", type=float, default=0.5)
    ap.add_argument("--max-hold", type=float, default=300.0, help="묶음 최대 보유(초)")
    ap.add_argument("--min-hold", type=float, default=30.0, help="묶음 최소 보유(초) — 그 전에는 z 로 청산하지 않음")
    ap.add_argument("--max-trades", type=int, default=3, help="진입 최대 횟수")
    ap.add_argument("--resolve-limit", type=float, default=12.0, help="엔진 해소 한도(초). --collect-only 결과로 정함")
    ap.add_argument("--force-first", action="store_true", help="(시연용) 창이 차면 신호와 관계없이 첫 진입 1회")
    ap.add_argument("--max-book-ticks", type=float, default=5.0,
                    help="매수·매도 호가 차이가 이 틱 수보다 넓으면 진입하지 않음(얇은 호가에서 비용이 큼)")
    ap.add_argument("--quotes", choices=["ws", "rest"], default="ws",
                    help="신호에 쓸 시세: ws = 웹소켓 실시간 호가(KB·FB, 기본) · rest = 현재가 1초 조회(12/9·12/10 오전 방식)")
    ap.add_argument("--limit", action="store_true", help="MKU 다리를 내 쪽 1호가 지정가로(진입·청산)")
    ap.add_argument("--limit-wait", type=float, default=20.0, help="지정가 체결 대기(초). 지나면 취소")
    ap.add_argument("--limit-improve", type=int, default=0, help="내 쪽 1호가보다 몇 틱 안쪽에 낼지(0 = 1호가에 줄 서기)")
    ap.add_argument("--dom-limit-wait", type=float, default=0.0,
                    help="국내(헤지) 다리도 내 쪽 1호가 지정가로 이 초만큼 기다림. 안 체결분은 시장가 보충. 0 = 시장가")
    ap.add_argument("--max-attempts", type=int, default=15, help="지정가 진입 시도 최대 횟수(안 체결된 시도 포함)")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "results"))
    a = ap.parse_args()

    keys = {"domestic": (os.getenv("NH_APP_KEY", ""), os.getenv("NH_APP_SECRET", "")),
            "overseas": (os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", ""))}
    if not all(all(v) for v in keys.values()):
        raise SystemExit("국내·해외 키 4개를 이 터미널에서 설정하세요 (NH_APP_KEY/SECRET, NH_OVS_APP_KEY/SECRET).")
    calls: list[dict] = []
    conns = {"domestic": DomQuote(DEMO_URL, *keys["domestic"], env=ENV_NH_DEMO, call_log=calls.append),
             "overseas": OvsQuote(DEMO_URL, *keys["overseas"], env=ENV_NH_DEMO, call_log=calls.append)}
    run_id = "demo_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    out = Path(a.out)
    journal = Journal(out, run_id, ENV_NH_DEMO)
    folder = out / run_id
    rules = Rules(resolve_limit_s=a.resolve_limit, dedicated_account=True)
    if a.quotes == "ws" and not a.collect_only:          # 주문 통보와 같은 웹소켓에 실시간 호가 구독을 얹음
        conns["domestic"].watch_book("KB", DOM_SYM)
        conns["overseas"].watch_book("FB", MKU_SYM)
    ex = Executor(conns, journal, rules) if not a.collect_only else None
    sig = SpreadSignal(a.window, a.entry_z, a.exit_z, a.max_hold, a.min_hold)
    summary: dict[str, Any] = {"run_id": run_id, "env": ENV_NH_DEMO, "mode": "collect" if a.collect_only else "demo",
                               "params": vars(a) | {"out": None}, "symbols": {"domestic": DOM_SYM, "overseas": MKU_SYM},
                               "account_mode": "dedicated", "trades": [], "signals": {"BUY": 0, "SELL": 0, "EXIT": 0},
                               "order_mode": "limit" if a.limit else "market", "limit_attempts": []}
    rows: list[dict] = []
    qf = (folder / "quotes.csv").open("w", newline="", encoding="utf-8")
    qw = csv.writer(qf)
    qw.writerow(["ts", "dom", "mku", "mku_krw_per_usd", "spread", "z", "position", "basis",
                 "dom_bid", "dom_ask", "mku_bid", "mku_ask", "dom_last", "mku_last", "src"])
    raw_sample: dict[str, Any] = {}
    stale = {"mku_px_changes": 0, "dom_px_changes": 0}
    quote_src: dict[str, int] = {}
    summary["quote_source"] = quote_src
    prev_px: dict[str, float] = {}
    wide_skips = 0
    sf = (folder / "signals.jsonl").open("w", encoding="utf-8")

    def sig_log(**kw):
        sf.write(json.dumps({"ts": datetime.now(KST).isoformat(timespec="milliseconds"), **kw}, ensure_ascii=False) + "\n")
        sf.flush()

    try:
        if ex:
            ws = {k: c.wait_ws(15) for k, c in conns.items()}
            bal = {"domestic": conns["domestic"].balance().get(DOM_SYM, 0),
                   "overseas": conns["overseas"].balance().get(MKU_SYM, 0)}
            summary.update(ws_o1=ws, balance_before=bal)
            print(f"[연결] 실시간 통보 {ws} · 시작 잔고 국내 {DOM_SYM} {bal['domestic']} · 해외 {MKU_SYM} {bal['overseas']}")
            if any(bal.values()):
                summary["aborted"] = f"시작 잔고가 0이 아님 {bal} — 엔진 전용 계좌 조건 위반"
                print(f"[중단] {summary['aborted']}")
                return 1
            ex.sync_from_balance()
            print(f"[계획] {a.minutes:g}분 · 창 {a.window}개 · 진입 |z|≥{a.entry_z} · 청산 |z|≤{a.exit_z} 또는 {a.max_hold:g}초 · "
                  f"최대 {a.max_trades}회 · 묶음 = MKU {MKU_QTY} → 국내 {DOM_QTY} · 해소 한도 {a.resolve_limit:g}초"
                  + (f" · MKU 지정가(1호가{'+' + str(a.limit_improve) + '틱' if a.limit_improve else ''}, {a.limit_wait:g}초 대기)" if a.limit else "")
                  + (f" · 국내도 지정가({a.dom_limit_wait:g}초, 안 체결분 시장가 보충)" if a.limit and a.dom_limit_wait > 0 else "")
                  + f" · 신호 시세 {'웹소켓 호가(KB·FB)' if a.quotes == 'ws' else 'REST 현재가'}"
                  + (" · 첫 진입 강제(시연)" if a.force_first else ""))
            if not a.yes and input("모의계좌에 주문을 보냅니다. 진행하려면 yes 입력: ").strip() != "yes":
                summary["aborted"] = "사용자 취소"
                return 1
        else:
            print(f"[시세 기록] {a.minutes:g}분 · {a.poll:g}초 간격 · 주문 없음")

        end = time.monotonic() + a.minutes * 60
        position, pos_since, entry_px, trades_done, fails = "", 0.0, {}, 0, 0
        forced = False
        attempts = 0
        bo: dict[str, Any] = {}
        bd: dict[str, Any] = {}
        dom = None

        def run_bundle(side: str, purpose: str, reason: str, limit: bool = False) -> Any:
            nonlocal attempts
            n = trades_done + 1 if purpose == "진입" else trades_done      # 진입 전에는 아직 세지 않았음
            attempts += 1
            tag = f"t{n}_{'in' if purpose == '진입' else 'out'}_a{attempts}"
            lp = passive_price(side, bo.get("bid"), bo.get("ask"), a.limit_improve) if limit else None
            dp = (passive_price(side, bd.get("bid"), bd.get("ask"), 0, DOM_TICK)
                  if limit and a.dom_limit_wait > 0 else None)
            if limit and lp is None:
                print(f"[{purpose}] MKU 호가가 없어 지정가를 낼 수 없음 → 이번 차례 건너뜀")
                return None, {}
            res = ex.execute(TradeIntent(f"{run_id}-{tag}", bundle_legs(side, tag, lp, a.limit_wait, dp, a.dom_limit_wait), purpose))
            px = {"mku": next((r.avg_price for r in res.legs if r.name.endswith("_mku")), 0.0),
                  "dom": next((r.avg_price for r in res.legs if r.name.endswith("_dom")), 0.0)}
            extra = ""
            if lp is not None:
                m = res.legs[0]
                wait_ms = round((m.done_ts - m.sent_ts).total_seconds() * 1000) if m.done_ts and m.sent_ts else None
                rec = {"purpose": purpose, "side": side, "price": lp, "bid": bo.get("bid"), "ask": bo.get("ask"),
                       "mku_state": m.state.value, "mku_confirm": m.confirm, "wait_ms": wait_ms,
                       "trade_state": res.state.value, "one_leg_ms": res.one_leg_ms, "message": m.message,
                       "saved_vs_market_krw": (saved_vs_market_krw(side, lp, bo["bid"], bo["ask"], dom)
                                               if m.filled else None)}
                if dp is not None:
                    dl = next((r for r in res.legs if r.name == f"{tag}_dom"), None)
                    rec.update(dom_price=dp, dom_bid=bd.get("bid"), dom_ask=bd.get("ask"),
                               dom_state=dl.state.value if dl else "–", dom_filled_limit=dl.filled if dl else 0,
                               dom_fallback_market=any(r.name == f"{tag}_dom-mkt" for r in res.legs))
                summary["limit_attempts"].append(rec)
                extra = f" · MKU 지정가 {lp} → {m.state.value} ({wait_ms}ms)"
            sig_log(kind="trade", purpose=purpose, side=side, reason=reason, state=res.state.value,
                    one_leg_ms=res.one_leg_ms, prices=px, message=res.message, limit_price=lp)
            print(f"[{purpose}] {side} {res.state.value} · 한쪽 노출 {res.one_leg_ms if res.one_leg_ms is not None else '–'}ms "
                  f"· {reason}{extra} · {res.message}")
            return res, px

        while time.monotonic() < end:
            t0 = time.monotonic()
            try:
                wd = conns["domestic"].book_snapshot(DOM_SYM) if a.quotes == "ws" and ex else None
                wo = conns["overseas"].book_snapshot(MKU_SYM) if a.quotes == "ws" and ex else None
                if wd and wo:                           # 웹소켓 실시간 1호가(바뀔 때마다 서버가 밀어줌)
                    bd = {"last": None, "bid": wd["bid"], "ask": wd["ask"], "px": (wd["bid"] + wd["ask"]) / 2, "basis": "mid"}
                    bo = {"last": None, "bid": wo["bid"], "ask": wo["ask"], "px": (wo["bid"] + wo["ask"]) / 2, "basis": "mid"}
                    src = "ws"
                else:                                   # 아직 호가를 못 받았거나 rest 모드 → 현재가 조회
                    rd = conns["domestic"]._read("price", {"sym": DOM_SYM})
                    ro = conns["overseas"]._read("price", {"Iccurs1": [{"iccurs1_exch_cd": MKU_EXCH, "iccurs1_sym": MKU_SYM}]})
                    if not raw_sample:                  # 칸 이름 확인용 원본 1건(계좌 정보 없음, 그래도 지우고 저장)
                        raw_sample = {"domestic_price": rd, "overseas_price": ro}
                    bd, bo = book(rd), book(ro)
                    src = "rest"
                quote_src[src] = quote_src.get(src, 0) + 1
                dom, mku = bd["px"], bo["px"]
            except Exception as exc:
                dom = mku = None
                sig_log(kind="quote_error", error=str(exc)[:200])
            if not dom or not mku:
                fails += 1
                if fails >= 30:
                    print("[중단] 시세 조회가 30번 연속 실패 — 신규 진입 멈춤")
                    sig_log(kind="stop", reason="quote_failures")
                    break
                time.sleep(a.poll)
                continue
            fails = 0
            s = to_krw_per_usd(mku)
            spread = dom - s
            z = sig.update(spread)
            now = datetime.now(KST)
            for k, v in (("dom", dom), ("mku", mku)):
                if k in prev_px and v != prev_px[k]:
                    stale[f"{k}_px_changes"] += 1
                prev_px[k] = v
            rows.append({"t": time.monotonic(), "dom": dom, "mku": mku})
            basis = "mid" if bd["basis"] == bo["basis"] == "mid" else f"dom:{bd['basis']},mku:{bo['basis']}"
            qw.writerow([now.isoformat(timespec="milliseconds"), dom, mku, round(s, 4), round(spread, 4),
                         "" if z is None else round(z, 3), position, basis,
                         bd["bid"], bd["ask"], bo["bid"], bo["ask"], bd["last"], bo["last"], src])
            wide = [k for k, b, tick in (("국내", bd, DOM_TICK), ("MKU", bo, MKU_TICK))
                    if b["bid"] is None or (b["ask"] - b["bid"]) > a.max_book_ticks * tick + 1e-12]
            qf.flush()

            if ex and not ex.blocked:
                held = time.monotonic() - pos_since if position else 0.0
                act = sig.decide(position, z, held)
                reason = f"z={z:.2f}" if z is not None else "z 없음"
                if (a.force_first and not forced and not position and trades_done == 0 and z is not None and not act):
                    act, reason, forced = ("SELL" if z > 0 else "BUY"), f"시연용 첫 진입(z={z:.2f})", True
                if act == "EXIT":
                    reason = "보유 시간 초과" if held >= a.max_hold else reason
                if act in ("BUY", "SELL") and wide:
                    wide_skips += 1
                    sig_log(kind="skip", action=act, reason=f"호가가 넓거나 없음: {', '.join(wide)}", z=z)
                    if forced and trades_done == 0:
                        forced = False                     # 시연용 첫 진입은 호가가 정상일 때 다시 시도
                    act = ""
                if (act in ("BUY", "SELL") and trades_done < a.max_trades
                        and not (a.limit and attempts >= a.max_attempts)):
                    summary["signals"][act] += 1
                    side = act
                    res, px = run_bundle(side, "진입", reason, limit=a.limit)
                    if res is None or (a.limit and res.state == TradeState.ABORTED and not any(r.filled for r in res.legs)):
                        time.sleep(max(0.0, a.poll - (time.monotonic() - t0)))
                        continue                        # 지정가가 안 체결되고 취소됨 → 노출 없음, 거래로 세지 않음
                    trades_done += 1
                    if res.state == TradeState.COMPLETE:
                        position, pos_since, entry_px = ("LONG" if side == "BUY" else "SHORT"), time.monotonic(), px
                    summary["trades"].append({"side": side, "entry": res.state.value, "entry_reason": reason,
                                              "entry_one_leg_ms": res.one_leg_ms, "entry_px": px,
                                              "entry_mode": "limit" if a.limit else "market"})
                elif act == "EXIT":
                    summary["signals"]["EXIT"] += 1
                    side = "BUY" if position == "LONG" else "SELL"
                    back = "SELL" if side == "BUY" else "BUY"
                    use_limit = a.limit and held < a.max_hold
                    res, px = run_bundle(back, "청산", reason, limit=use_limit)
                    if res is None or (use_limit and res.state == TradeState.ABORTED
                                       and not any(r.filled for r in res.legs)):
                        time.sleep(max(0.0, a.poll - (time.monotonic() - t0)))
                        continue                        # 청산 지정가가 안 체결됨 → 헤지된 묶음을 그대로 들고 다음 차례
                    t = summary["trades"][-1]
                    t["exit_mode"] = "limit" if use_limit else "market"
                    t.update(exit=res.state.value, exit_reason=reason, exit_one_leg_ms=res.one_leg_ms, exit_px=px,
                             held_s=round(held, 1), pnl_krw=bundle_pnl_krw(side, entry_px, px, dom))
                    if res.state == TradeState.COMPLETE:
                        position = ""
            elif ex and ex.blocked:
                print(f"[중단] 엔진이 신규 주문을 막았습니다: {ex.blocked}")
                sig_log(kind="stop", reason="engine_blocked", detail=ex.blocked)
                break
            time.sleep(max(0.0, a.poll - (time.monotonic() - t0)))

        if ex and position and not ex.blocked:
            side = "BUY" if position == "LONG" else "SELL"
            res, px = run_bundle("SELL" if side == "BUY" else "BUY", "청산", "실행 끝")
            t = summary["trades"][-1]
            t.update(exit=res.state.value, exit_reason="실행 끝", exit_one_leg_ms=res.one_leg_ms, exit_px=px,
                     pnl_krw=bundle_pnl_krw(side, entry_px, px, rows[-1]["dom"] if rows else 0))
        return 0
    finally:
        qf.close()
        sf.close()
        if ex:
            time.sleep(2)
            try:
                summary["balance_after"] = {"domestic": conns["domestic"].balance().get(DOM_SYM, 0),
                                            "overseas": conns["overseas"].balance().get(MKU_SYM, 0)}
            except Exception as exc:
                summary["balance_after_error"] = str(exc)[:200]
            summary["engine_blocked"] = ex.blocked
        for c in conns.values():
            c.close()
        journal.close()
        spreads = [r["dom"] - to_krw_per_usd(r["mku"]) for r in rows]
        summary["quotes"] = len(rows)
        summary["price_changes"] = stale
        summary["entries_skipped_wide_book"] = wide_skips
        if raw_sample:
            (folder / "raw_quote_sample.json").write_text(json.dumps(scrub(raw_sample), ensure_ascii=False, indent=1),
                                                          encoding="utf-8")
        if len(spreads) > 1:
            summary["spread_krw"] = {"mean": round(st.fmean(spreads), 3), "sd": round(st.pstdev(spreads), 3),
                                     "min": round(min(spreads), 3), "max": round(max(spreads), 3)}
        if len(rows) > 40:
            summary["resolve_limit"] = resolve_limit(rows)
        (folder / "api_calls.jsonl").write_text("".join(json.dumps(scrub(c), ensure_ascii=False) + "\n" for c in calls),
                                               encoding="utf-8")
        summary["api_calls"] = {k: sum(1 for c in calls if c["api"] == k) for k in sorted({c["api"] for c in calls})}
        summary["api_errors"] = [c for c in calls if c.get("error_code")]
        (folder / "summary.json").write_text(json.dumps(scrub(summary), ensure_ascii=False, indent=2, default=str),
                                             encoding="utf-8")
        (folder / "summary.md").write_text(render_md(summary), encoding="utf-8")
        print(render_md(summary))
        print(f"결과: {folder}")


def render_md(s: dict) -> str:
    md = [f"# {s['run_id']} · {'시세 기록' if s['mode'] == 'collect' else '데모 전략 실행'}", "",
          f"- 시세 {s.get('quotes', 0)}개 · 스프레드(원) {s.get('spread_krw', '–')}",
          f"- 가격이 바뀐 횟수 {s.get('price_changes', '–')} (MKU 가 거의 안 바뀌면 신호가 낡은 가격에서 나올 수 있음) · "
          f"호가가 넓어 건너뛴 진입 {s.get('entries_skipped_wide_book', 0)}회"]
    if s["mode"] == "demo":
        md.append(f"- 신호 {s['signals']} · 끝 잔고 {s.get('balance_after', '–')} · 엔진 차단 {s.get('engine_blocked') or '없음'}")
        if s["trades"]:
            md += ["", "| # | 방향 | 진입 | 진입 이유 | 청산 | 청산 이유 | 한쪽 노출(진입/청산) | 보유 | 손익(원, 수수료 제외) |",
                   "|---|---|---|---|---|---|---|---|---|"]
            for i, t in enumerate(s["trades"], 1):
                md.append(f"| {i} | {t['side']} | {t['entry']} | {t['entry_reason']} | {t.get('exit', '–')} | "
                          f"{t.get('exit_reason', '–')} | {t.get('entry_one_leg_ms', '–')}ms / {t.get('exit_one_leg_ms', '–')}ms | "
                          f"{t.get('held_s', '–')}초 | {t.get('pnl_krw', '–')} |")
    qs = s.get("quote_source") or {}
    if qs:
        md.insert(3, f"- 신호에 쓴 시세: 웹소켓 호가 {qs.get('ws', 0)}번 · REST 현재가 {qs.get('rest', 0)}번(웹소켓 호가를 받기 전)")
    la = s.get("limit_attempts") or []
    if la:
        filled = [x for x in la if x["mku_state"] in ("FILLED", "PARTIAL")]
        cancelled = [x for x in la if x["mku_state"] == "CANCELED"]
        waits = [x["wait_ms"] for x in filled if x["wait_ms"] is not None]
        saved = [x["saved_vs_market_krw"] for x in filled if x["saved_vs_market_krw"] is not None]
        md += ["", f"## 지정가(MKU) 시도 {len(la)}회 — 체결 {len(filled)} · 취소 확인 {len(cancelled)} · "
               f"그 외 {len(la) - len(filled) - len(cancelled)}",
               f"- 체결까지 걸린 시간(ms): " + (f"평균 {round(sum(waits) / len(waits))} · 최대 {max(waits)}" if waits else "–")
               + f" · 시장가였다면 낸 MKU 호가 차이를 아낀 금액 합계 {sum(saved):,}원",
               "", "| # | 목적 | 방향 | 지정가 | 매수/매도 1호가 | MKU 결과 | 확인 | 대기(ms) | 거래 상태 | 한쪽 노출 |",
               "|---|---|---|---|---|---|---|---|---|---|"]
        for i, x in enumerate(la, 1):
            md.append(f"| {i} | {x['purpose']} | {x['side']} | {x['price']} | {x['bid']} / {x['ask']} | {x['mku_state']} | "
                      f"{x['mku_confirm'] or '–'} | {x['wait_ms']} | {x['trade_state']} | {x['one_leg_ms'] if x['one_leg_ms'] is not None else '–'}ms |")
        dl = [x for x in la if "dom_state" in x]
        if dl:
            md += ["", f"국내(헤지) 지정가 {len(dl)}회 — 지정가로 전량 체결 {sum(1 for x in dl if x['dom_state'] == 'FILLED')} · "
                   f"시장가 보충 {sum(1 for x in dl if x['dom_fallback_market'])}"]
    r = s.get("resolve_limit")
    if r:
        md += ["", f"해소 한도 재계산(손실 {r['budget_krw']:,}원 이상 확률 {r['prob'] * 100:g}% 미만, 시세 {r['samples']}개): "
               f"MKU만 {r['limit_mku_only_s']}초 · 국내만 {r['limit_dom_only_s']}초 → **{r['limit_s']}초** "
               f"(12초 시점 손실 확률 MKU {r['share_at_12s_pct']['mku']}% · 국내 {r['share_at_12s_pct']['dom']}%) — {r['note']}"]
    return "\n".join(md) + "\n"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:          # Ctrl+C: 요약은 main 의 finally 에서 이미 저장됨
        print("Ctrl+C 로 멈춤 — 요약은 저장됨")
        raise SystemExit(130)
