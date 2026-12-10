"""웹소켓 실시간 시세 기록 + 시차 측정 — 주문 없음.

3주차 운영진 안내(「REST 는 처음에만, 이후는 웹소켓 실시간」)대로 시세를 서버가 밀어주는 값으로 받는다.
REST 1초 조회로 잰 시차(measure_leadlag)를 1,000분의 1초 수신 시각으로 다시 잰다.

  국내 미국달러 F  KA(시세체결) + KB(시세호가) 구독 — 국내 모의 키   NH_APP_KEY / NH_APP_SECRET
  SGX 미니 원달러  FA(시세체결) + FB(시세호가) 구독 — 해외 모의 키   NH_OVS_APP_KEY / NH_OVS_APP_SECRET
  체결(KA·FA)은 체결이 있을 때만 오고, 호가(KB·FB)는 호가가 바뀔 때마다 온다(1호가 bid_pric_1·ask_pric_1).
  시차는 호가(KB·FB)로 계산한다 — 체결이 드문 MKU 도 호가가 바뀐 순간을 놓치지 않음. 호가가 없으면 체결로.
  --trades-only 로 체결만 받을 수 있음(12/10 09:00 첫 기록과 같은 방식).

    # week08/trading_engine 에서. 키 4개를 이 터미널에. 데모(demo_leadlag)와 「동시에」 켜지 말 것 —
    # 같은 키로 웹소켓을 하나 더 열면 엔진의 주문 통보(O1) 연결과 부딪칠 수 있음(확인 안 됨)
    python -m tools.ws_quotes --minutes 40                 # 기록 → 끝나면 바로 분석
    python -m tools.ws_quotes --analyze results/ws_quotes_20261210_090000   # 기록된 폴더 다시 분석

결과: results/ws_quotes_<시각>/ ticks.jsonl(받은 시각·본문 일부) · events.jsonl(연결·구독·끊김) · summary.json · summary.md
  · 전달 지연: 받은 시각 − 거래소 체결 시각(초 단위로만 와서 ±0.5초 오차, PC 시계 오차도 섞임)
  · 따라온 비율: 한쪽 중간값이 0.1초 동안 1원 움직였을 때, 다른 쪽이 h초 안에 같은 방향으로 따라온 비율
키·토큰·접속키는 기록하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics as st
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.journal import KST  # noqa: E402
from engine.nh_domestic import STREAM_PATH, _msg  # noqa: E402
from shared.contract import ENV_NH_DEMO  # noqa: E402
from tools.check_demo_products import DEMO_URL, DomQuote, OvsQuote  # noqa: E402
from tools.demo_leadlag import DOM_SYM, MKU_SYM  # noqa: E402

KEEP = ("last_pric", "bid_best_pric", "ask_best_pric", "bid_qty", "ask_qty", "exec_qty", "exch_tm", "ko_exec_tm",
        "seq_no", "cum_trd_qty", "bid_pric_1", "ask_pric_1", "bid_qty_1", "ask_qty_1")
BOOK = {"KB", "FB"}
HORIZONS = [0, 1, 2, 3, 5, 10, 15, 20, 30, 60, 120]
STEP = 1.0


class Recorder:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.Lock()
        self.ticks = (folder / "ticks.jsonl").open("a", encoding="utf-8")
        self.events = (folder / "events.jsonl").open("a", encoding="utf-8")
        self.count: dict[str, int] = {}
        self.stop = threading.Event()

    def event(self, acct: str, msg: str, **kw: Any) -> None:
        line = {"ts": datetime.now(KST).isoformat(timespec="milliseconds"), "acct": acct, "msg": msg, **kw}
        with self.lock:
            self.events.write(json.dumps(line, ensure_ascii=False) + "\n")
            self.events.flush()
        print(f"{line['ts'][11:23]} [{acct}] {msg}", flush=True)

    def tick(self, acct: str, code: str, sym: str, body: dict[str, Any]) -> None:
        now = datetime.now(KST)
        line = {"recv": now.isoformat(timespec="milliseconds"), "t": round(now.timestamp(), 3), "acct": acct,
                "code": code, "sym": sym, **{k: body.get(k) for k in KEEP if k in body}}
        with self.lock:
            self.ticks.write(json.dumps(line, ensure_ascii=False) + "\n")
            self.count[sym] = self.count.get(sym, 0) + 1

    def close(self) -> None:
        with self.lock:
            self.ticks.close()
            self.events.close()


def run_stream(rec: Recorder, acct: str, conn: Any, codes: list[str], sym: str) -> None:
    """한 계정의 웹소켓: 접속키 → 세션 초기화 → 시세 구독 → pingpong 되돌림. 끊기면 다시 붙음."""
    from websockets.sync.client import connect
    backoff, tries = (1.0, 2.0, 5.0, 10.0), 0
    while not rec.stop.is_set():
        try:
            key = conn._ws_key()
            url = (conn.base.replace("https://", "wss://").replace("http://", "ws://")
                   + f"{STREAM_PATH}?access_key={quote(key, safe='')}")
            kw: dict[str, Any] = {"open_timeout": 10, "close_timeout": 2, "ping_interval": None}
            if urlparse(url).hostname in ("127.0.0.1", "localhost"):
                kw["proxy"] = None
            with connect(url, **kw) as ws:
                ws.send(_msg("0", {"action_code": "session_init", "session_token": conn._token}))
                while True:
                    m = json.loads(ws.recv(timeout=10))
                    if str(m.get("code", "")).lower() == "pingpong":
                        ws.send(json.dumps(m))
                        continue
                    if m.get("code") == "INIT" and m.get("msg") == "INIT_SUCCESS":
                        break
                    raise ConnectionError(f"세션 초기화 거절: {str(m)[:160]}")
                for code in codes:
                    ws.send(_msg("A", {"action_code": code, "action_sym": sym}))
                rec.event(acct, f"연결 · {'+'.join(codes)} {sym} 구독 요청")
                tries = 0
                last = time.monotonic()
                while not rec.stop.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        if time.monotonic() - last > 120:
                            raise TimeoutError("120초 동안 아무것도 안 옴")
                        continue
                    last = time.monotonic()
                    try:
                        m = json.loads(raw)
                    except ValueError:
                        continue
                    c = m.get("code")
                    if c is not None:
                        if str(c).lower() == "pingpong":
                            ws.send(raw)
                        elif c == "RT_INIT":
                            rec.event(acct, f"구독 확인 {(m.get('data') or {}).get('action_code')} "
                                            f"{(m.get('data') or {}).get('action_sym', '')}")
                        else:
                            rec.event(acct, f"서버 응답 {c}: {str(m.get('msg') or m.get('message') or '')[:160]}")
                        continue
                    h, b = m.get("header") or {}, m.get("body") or {}
                    if str(h.get("action_code")) in codes and isinstance(b, dict):
                        rec.tick(acct, str(h.get("action_code")), str(h.get("action_sym") or b.get("sym") or sym), b)
        except Exception as exc:  # noqa: BLE001 — 끊김은 기록하고 다시 붙는다
            if rec.stop.is_set():
                break
            rec.event(acct, f"끊김: {type(exc).__name__} {str(exc)[:160]}")
        if rec.stop.is_set():
            break
        rec.stop.wait(backoff[min(tries, len(backoff) - 1)])
        tries += 1


# ───────────── 분석 ─────────────
def _num(x: Any) -> float:
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _exch_dt(recv: datetime, hhmmss: str) -> datetime | None:
    s = str(hhmmss or "").strip().zfill(6)
    try:
        t = datetime.strptime(s[:6], "%H%M%S").time()
    except ValueError:
        return None
    d = datetime.combine(recv.date(), t, KST)
    if d - recv > timedelta(hours=12):          # 자정 넘김
        d -= timedelta(days=1)
    return d


def analyze(folder: Path) -> dict[str, Any]:
    rows = [json.loads(x) for x in (folder / "ticks.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    events = [json.loads(x) for x in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    out: dict[str, Any] = {"folder": folder.name, "ticks": {}, "feed_delay_s": {}, "disconnects":
                           sum(1 for e in events if str(e.get("msg", "")).startswith("끊김"))}
    trades: dict[str, list[tuple[float, float]]] = {"dom": [], "mku": []}
    books: dict[str, list[tuple[float, float]]] = {"dom": [], "mku": []}
    for r in rows:
        code = r.get("code")
        k = "dom" if code in ("KA", "KB") else "mku"
        out["ticks"][code] = out["ticks"].get(code, 0) + 1
        recv = datetime.fromisoformat(r["recv"])
        if code not in BOOK:      # 전달 지연은 체결로(체결 시각이 실제 사건 시각)
            ex = _exch_dt(recv, r.get("ko_exec_tm") or r.get("exch_tm"))
            if ex is not None:
                out["feed_delay_s"].setdefault(k, []).append((recv - ex).total_seconds())
        if code in BOOK:
            b, a = _num(r.get("bid_pric_1")), _num(r.get("ask_pric_1"))
        else:
            b, a = _num(r.get("bid_best_pric")), _num(r.get("ask_best_pric"))
        if a >= b > 0:
            mid = (a + b) / 2
            (books if code in BOOK else trades)[k].append((r["t"], mid if k == "dom" else 1000 / mid))
    series = {k: (books[k] or trades[k]) for k in ("dom", "mku")}
    out["price_source"] = {k: ("호가(KB·FB)" if books[k] else "체결(KA·FA)") for k in ("dom", "mku")}
    for k, v in list(out["feed_delay_s"].items()):
        v.sort()
        out["feed_delay_s"][k] = {"n": len(v), "median": round(st.median(v), 2),
                                  "p90": round(v[int(0.9 * (len(v) - 1))], 2), "max": round(v[-1], 2)}
    if not (series["dom"] and series["mku"]):
        out["lead_lag"] = "두 상품 시세가 모두 있어야 계산 가능"
        return out
    t0 = max(series["dom"][0][0], series["mku"][0][0])
    t1 = min(series["dom"][-1][0], series["mku"][-1][0])
    n = int((t1 - t0) / STEP)
    if n < 300:
        out["lead_lag"] = f"겹치는 시간이 너무 짧음({n * STEP:.0f}초)"
        return out
    grid: list[tuple[float, float]] = []
    idx = {"dom": 0, "mku": 0}
    for i in range(n + 1):
        t = t0 + i * STEP
        vals = []
        for k in ("dom", "mku"):
            s = series[k]
            while idx[k] + 1 < len(s) and s[idx[k] + 1][0] <= t:
                idx[k] += 1
            vals.append(s[idx[k]][1])
        grid.append((vals[0], vals[1]))

    def follow(lead: int, h: float) -> float:
        lag, hs = 1 - lead, int(round(h / STEP))
        num = den = 0.0
        for i in range(1, len(grid) - hs):
            x = grid[i][lead] - grid[i - 1][lead]
            if x:
                num += x * (grid[i + hs][lag] - grid[i - 1][lag])
                den += x * x
        return round(num / den, 2) if den else float("nan")

    # 가격이 바뀐 횟수(1시간당) — 시차 계산에 쓴 가격 기준
    out["mid_changes_per_hour"] = {k: round(sum(1 for i in range(1, len(series[k])) if abs(series[k][i][1] - series[k][i - 1][1]) > 1e-9)
                                            / max((series[k][-1][0] - series[k][0][0]) / 3600, 1e-9)) for k in ("dom", "mku")}
    # 0.1초 격자 변화의 시차별 상관: 양수 시차 = 국내가 먼저. 가장 큰 상관의 시차가 「국내가 몇 초 먼저」
    fine: list[tuple[float, float]] = []
    idx2 = {"dom": 0, "mku": 0}
    for i in range(int((t1 - t0) / 0.1) + 1):
        t = t0 + i * 0.1
        vals = []
        for k in ("dom", "mku"):
            sk = series[k]
            while idx2[k] + 1 < len(sk) and sk[idx2[k] + 1][0] <= t:
                idx2[k] += 1
            vals.append(sk[idx2[k]][1])
        fine.append((vals[0], vals[1]))
    dd = [fine[i][0] - fine[i - 1][0] for i in range(1, len(fine))]
    mm = [fine[i][1] - fine[i - 1][1] for i in range(1, len(fine))]

    def xc(lag: int) -> float:
        x, y = (dd[:len(dd) - lag], mm[lag:]) if lag >= 0 else (dd[-lag:], mm[:len(mm) + lag])
        mx, my = sum(x) / len(x), sum(y) / len(y)
        sx = math.sqrt(sum((a - mx) ** 2 for a in x))
        sy = math.sqrt(sum((b - my) ** 2 for b in y))
        return round(sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy), 3) if sx and sy else 0.0
    xcorr = {f"{lag / 10:.1f}": xc(lag) for lag in range(-10, 21)}
    out["xcorr_0p1s"] = xcorr
    out["peak_lag_s"] = float(max(xcorr, key=xcorr.get))
    ll = {"overlap_s": round(n * STEP), "mku_follows_dom": {str(h): follow(0, h) for h in HORIZONS},
          "dom_follows_mku": {str(h): follow(1, h) for h in HORIZONS}}
    for key in ("mku_follows_dom", "dom_follows_mku"):
        ll["half_" + key] = next((h for h in HORIZONS if ll[key][str(h)] >= 0.5), None)
    out["lead_lag"] = ll
    return out


def render(s: dict[str, Any]) -> str:
    md = [f"# {s['folder']} · 웹소켓 실시간 시세 (주문 없음)", "",
          "- 받은 시세 수: " + " · ".join(f"{c} {s['ticks'].get(c, 0):,}건" for c in ("KA", "KB", "FA", "FB"))
          + f" · 연결 끊김 {s['disconnects']}회",
          f"- 시차 계산에 쓴 가격: 국내 {s.get('price_source', {}).get('dom', '–')} · MKU {s.get('price_source', {}).get('mku', '–')}"]
    for k, name in (("dom", "국내"), ("mku", "MKU")):
        d = s["feed_delay_s"].get(k)
        if d:
            md.append(f"- {name} 전달 지연(받은 시각 − 체결 시각, 초 단위 체결 시각이라 ±0.5초): "
                      f"중앙값 {d['median']}초 · 90% {d['p90']}초 · 최대 {d['max']}초 ({d['n']:,}건)")
    ll = s.get("lead_lag")
    if isinstance(ll, dict):
        md += ["", f"따라온 비율(겹친 시간 {ll['overlap_s']}초, 1초 격자) — 1.0 = 다 따라옴", "",
               "| 방향 | " + " | ".join(f"{h}초" for h in HORIZONS) + " | 절반 따라온 시간 |",
               "|---|" + "---|" * len(HORIZONS) + "---|"]
        for key, name in (("mku_follows_dom", "국내 → MKU"), ("dom_follows_mku", "MKU → 국내")):
            half = ll["half_" + key]
            md.append(f"| {name} | " + " | ".join(f"{ll[key][str(h)]:.2f}" for h in HORIZONS)
                      + f" | {str(half) + '초' if half is not None else '120초 안에 안 됨'} |")
        xc = s.get("xcorr_0p1s") or {}
        if xc:
            pk = s["peak_lag_s"]
            md += ["", f"0.1초 변화의 시차별 상관(양수 = 국내가 먼저) — 가장 큰 시차 **{pk:+.1f}초** (상관 {xc[f'{pk:.1f}']:.3f})", "",
                   "| 시차(초) | " + " | ".join(k for k in xc if -0.5 <= float(k) <= 1.0) + " |",
                   "|---|" + "---|" * sum(1 for k in xc if -0.5 <= float(k) <= 1.0),
                   "| 상관 | " + " | ".join(f"{v:.3f}" for k, v in xc.items() if -0.5 <= float(k) <= 1.0) + " |"]
        ch = s.get("mid_changes_per_hour")
        if ch:
            md += ["", f"- 가격(중간값)이 바뀐 횟수: 국내 1시간에 {ch['dom']:,}번 · MKU {ch['mku']:,}번"]
    else:
        md += ["", f"- 시차: {ll}"]
    md += ["", "주의: 전달 지연은 체결(KA·FA) 기준, 체결 시각이 초 단위라 ±0.5초 · PC 시계 오차가 섞임. "
           "호가(KB·FB)가 없으면 시차를 체결 가격으로 계산 — 체결이 드문 MKU 는 실제보다 늦어 보임."]
    return "\n".join(md) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=40.0)
    ap.add_argument("--dom", default=DOM_SYM)
    ap.add_argument("--mku", default=MKU_SYM)
    ap.add_argument("--analyze", help="기록된 폴더만 다시 분석")
    ap.add_argument("--trades-only", action="store_true", help="체결(KA·FA)만 구독")
    ap.add_argument("--out", default=str(ROOT / "results"))
    a = ap.parse_args()

    if a.analyze:
        folder = Path(a.analyze)
    else:
        folder = Path(a.out) / ("ws_quotes_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S"))
        folder.mkdir(parents=True, exist_ok=True)
        rec = Recorder(folder)
        streams = []
        dk, ds = os.getenv("NH_APP_KEY", ""), os.getenv("NH_APP_SECRET", "")
        ok, os_ = os.getenv("NH_OVS_APP_KEY", ""), os.getenv("NH_OVS_APP_SECRET", "")
        if dk and ds:
            streams.append(("domestic", DomQuote(DEMO_URL, dk, ds, env=ENV_NH_DEMO),
                            ["KA"] if a.trades_only else ["KA", "KB"], a.dom))
        else:
            print("국내 키가 없어 국내 시세는 건너뜀 (NH_APP_KEY / NH_APP_SECRET)")
        if ok and os_:
            streams.append(("overseas", OvsQuote(DEMO_URL, ok, os_, env=ENV_NH_DEMO),
                            ["FA"] if a.trades_only else ["FA", "FB"], a.mku))
        else:
            print("해외 키가 없어 MKU 시세는 건너뜀 (NH_OVS_APP_KEY / NH_OVS_APP_SECRET)")
        if not streams:
            raise SystemExit("키가 하나도 없습니다.")
        threads = [threading.Thread(target=run_stream, args=(rec, *s), daemon=True) for s in streams]
        for t in threads:
            t.start()
        end = time.monotonic() + a.minutes * 60
        print(f"[기록] {a.minutes:g}분 · {', '.join(f"{'+'.join(c)} {s}" for _, _, c, s in streams)} · Ctrl+C 로 일찍 끝내도 저장됨")
        try:
            while time.monotonic() < end:
                time.sleep(30)
                print(f"{datetime.now(KST):%H:%M:%S} 받은 시세 {rec.count}", flush=True)
        except KeyboardInterrupt:
            print("Ctrl+C — 기록을 마칩니다")
        finally:
            rec.stop.set()
            for t in threads:
                t.join(timeout=5)
            for _, conn, _, _ in streams:
                conn.close()
            rec.close()
    s = analyze(folder)
    (folder / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    md = render(s)
    (folder / "summary.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"결과: {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
