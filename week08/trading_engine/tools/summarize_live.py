"""실제 모의서버 실행 기록(results/live_*) 모음 요약.

    # week08/trading_engine 에서
    python -m tools.summarize_live                  # results/live_summary.json · live_summary.md

주문 실행(round_trip)만 센다. 연결 확인(--check)·정리(--flatten)·시작 전 중단은 따로 표시한다.
진입이 COMPLETE 가 아니면 청산 없이 끝나므로(미체결 취소·되돌리기 확인용 실행) 「왕복」과 따로 센다.
되돌린 거래(UNWOUND)의 한쪽 노출은 events.jsonl 의 체결 통보 수신 시각으로 계산한다
(원래 다리 첫 체결 → 마지막 되돌리기 체결). 관제 화면(monitor.html)과 같은 규칙.
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0.0


def unwind_exposure_ms(run_dir: Path) -> int | None:
    """원래 다리가 처음 다 체결된 통보 → 마지막 되돌리기 다리가 다 체결된 통보 (ms)."""
    p = run_dir / "events.jsonl"
    if not p.exists():
        return None
    ev = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    leg_of: dict[tuple[str, str], str] = {}
    qty: dict[str, int] = {}
    for e in ev:
        pl = e.get("payload") or {}
        if e["kind"] == "request" and pl.get("action") == "place":
            qty[e["leg"]] = int(pl.get("qty") or 0)
        if e["kind"] == "response" and pl.get("action") == "place" and e.get("order_id"):
            leg_of[(e["account"], e["order_id"])] = e["leg"]
    done: dict[str, datetime] = {}
    for e in ev:
        pl = e.get("payload") or {}
        leg = leg_of.get((e.get("account"), e.get("order_id")))
        if e["kind"] == "fill" and leg and leg not in done and (pl.get("engine_cum") or 0) >= qty.get(leg, 1):
            done[leg] = datetime.fromisoformat(e["recv_ts"])
    orig = [t for k, t in done.items() if "-unwind" not in k]
    back = [t for k, t in done.items() if "-unwind" in k]
    return round((max(back) - min(orig)).total_seconds() * 1000) if orig and back else None


def order_latencies(run_dir: Path) -> dict[str, dict[str, list[float]]]:
    """events.jsonl 에서 다리마다: 주문 전송 → 응답 · 접수 통보(상태 1) · 전량 체결 통보 (ms, 계좌별).
    규칙 값(응답 대기 2.5초 · 첫 조회 1.5초 · 체결 대기 8초)을 실제 실행으로 다시 확인하는 근거."""
    p = run_dir / "events.jsonl"
    out: dict[str, dict[str, list[float]]] = {}
    if not p.exists():
        return out
    ev = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    sent: dict[str, tuple[datetime, str, int]] = {}
    leg_of: dict[tuple[str, str], str] = {}
    for e in ev:
        pl = e.get("payload") or {}
        if e["kind"] == "request" and pl.get("action") == "place":
            sent[e["leg"]] = (datetime.fromisoformat(e["recv_ts"]), e["account"], int(pl.get("qty") or 1))
        if e["kind"] == "response" and pl.get("action") == "place" and e.get("leg") in sent:
            t0, acct, _ = sent[e["leg"]]
            out.setdefault(acct, {}).setdefault("response", []).append(
                (datetime.fromisoformat(e["recv_ts"]) - t0).total_seconds() * 1000)
            if e.get("order_id"):
                leg_of[(acct, e["order_id"])] = e["leg"]
    done: set[tuple[str, str]] = set()
    for e in ev:
        pl = e.get("payload") or {}
        leg = leg_of.get((e.get("account"), e.get("order_id")))
        if e["kind"] != "fill" or not leg:
            continue
        t0, acct, qty = sent[leg]
        dt = (datetime.fromisoformat(e["recv_ts"]) - t0).total_seconds() * 1000
        if pl.get("state_code") == "1" and (leg, "ack") not in done:
            done.add((leg, "ack"))
            out[acct].setdefault("ack", []).append(dt)
        if (pl.get("engine_cum") or 0) >= qty and (leg, "fill") not in done:
            done.add((leg, "fill"))
            out[acct].setdefault("fill", []).append(dt)
    return out


def ms(v: int | None) -> str:
    return f"{v:,}ms" if v is not None else "–"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(ROOT / "results"))
    a = ap.parse_args()
    res = Path(a.results)
    runs, other = [], []
    lat: dict[str, list[float]] = {}
    errors = 0
    error_list: list[str] = []
    order_lat: dict[str, dict[str, list[float]]] = {}
    for d in sorted(res.glob("live_*")):
        s_path = d / "summary.json"
        if not s_path.exists():
            continue
        s = json.loads(s_path.read_text(encoding="utf-8"))
        if s.get("mode") != "round_trip" or s.get("aborted"):
            other.append({"run": d.name, "mode": s.get("mode"), "aborted": s.get("aborted", "")})
            continue
        trades = s.get("trades") or []
        runs.append({
            "run": d.name, "legs": s.get("legs"),
            "accounts": sorted({l["account"] for t in trades for l in t["legs"]}),
            "entry": trades[0]["state"] if trades else "", "exit": trades[1]["state"] if len(trades) > 1 else "",
            "entry_one_leg_ms": trades[0].get("one_leg_ms") if trades else None,
            "exit_one_leg_ms": trades[1].get("one_leg_ms") if len(trades) > 1 else None,
            "flat_after": s.get("flat_after"), "blocked": bool(s.get("engine_blocked")),
            "confirm": sorted({l["confirm"] for t in trades for l in t["legs"] if l.get("confirm")}),
            "api_errors": len(s.get("api_errors") or []),
            "unwind_exposure_ms": unwind_exposure_ms(d) if trades and trades[0]["state"] == "UNWOUND" else None,
            "note": "" if trades and trades[0]["state"] == "COMPLETE" else (trades[0].get("message", "") if trades else ""),
        })
        for acct, kinds in order_latencies(d).items():
            for k, v in kinds.items():
                order_lat.setdefault(acct, {}).setdefault(k, []).extend(v)
        errors += len(s.get("api_errors") or [])
        error_list += [f'{d.name} {x.get("account")}:{x.get("api")} {x.get("error_code")}' for x in s.get("api_errors") or []]
        calls = d / "api_calls.jsonl"
        if calls.exists():
            for line in calls.read_text(encoding="utf-8").splitlines():
                c = json.loads(line)
                if c.get("latency_ms") is not None and not c.get("error_code"):
                    lat.setdefault(f'{c["account"]}:{c["api"]}', []).append(float(c["latency_ms"]))

    ok = [r for r in runs if r["entry"] == "COMPLETE" and r["exit"] == "COMPLETE" and r["flat_after"]]
    trips = [r for r in runs if r["entry"] == "COMPLETE"]
    checks = [r for r in runs if r["entry"] != "COMPLETE"]
    # 한쪽 노출은 「모든 다리가 체결된 거래」(COMPLETE)만 센다. 되돌린 거래는 「되돌리기까지」로 따로 본다.
    def complete_ms(r):
        return [v for st_, v in ((r["entry"], r["entry_one_leg_ms"]), (r["exit"], r["exit_one_leg_ms"]))
                if st_ == "COMPLETE" and v is not None]
    one = [v for r in runs for v in complete_ms(r)]
    by_type: dict[str, list[float]] = {}
    for r in runs:
        key = "+".join(r["accounts"])
        by_type.setdefault(key, []).extend(complete_ms(r))
    out = {
        "runs_total": len(runs), "round_trips": len(trips), "all_complete_and_flat": len(ok),
        "cancel_unwind_checks": len(checks), "flat_after_all": sum(1 for r in runs if r["flat_after"]),
        "api_errors": errors, "api_error_list": error_list,
        "one_leg_ms": {"n": len(one), "mean": round(st.mean(one)) if one else None, "max": max(one) if one else None},
        "one_leg_ms_by_accounts": {k: {"n": len(v), "mean": round(st.mean(v)), "max": max(v)} for k, v in by_type.items() if v},
        "latency_ms": {k: {"n": len(v), "median": round(st.median(v), 1), "p95": round(pct(v, 0.95), 1), "max": round(max(v), 1)}
                       for k, v in sorted(lat.items())},
        "order_latency_ms": {a: {k: {"n": len(v), "median": round(st.median(v)), "max": round(max(v))}
                                 for k, v in kinds.items() if v} for a, kinds in sorted(order_lat.items())},
        "runs": runs, "not_counted": other,
    }
    (res / "live_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [f"실제 모의서버 실행 {len(runs)}회 · 끝 잔고 0 {out['flat_after_all']}/{len(runs)}회", "",
          f"- 왕복(진입→청산) {len(trips)}회 — 진입·청산 모두 COMPLETE·잔고 0 {len(ok)}회",
          f"- 미체결 취소·되돌리기 확인 {len(checks)}회 — 진입이 COMPLETE 가 아니라 청산 없이 끝남(의도한 시험)",
          f"- API 오류 {errors}건" + (f" ({'; '.join(error_list)})" if error_list else ""), "",
          "| 실행 | 계좌 | 진입 | 청산 | 한쪽 노출(진입/청산) | 끝 잔고 0 | 체결 확인 | 비고 |",
          "|---|---|:---:|:---:|---|:---:|---|---|"]
    for r in runs:
        expo = (f"되돌리기까지 {ms(r['unwind_exposure_ms'])}" if r["entry"] == "UNWOUND"
                else f"{ms(r['entry_one_leg_ms'])} / {ms(r['exit_one_leg_ms'])}" if r["entry"] == "COMPLETE" else "–")
        md.append(f"| {r['run']} | {'+'.join(r['accounts'])} | {r['entry']} | {r['exit'] or '–'} | {expo} | "
                  f"{'✓' if r['flat_after'] else '✗'} | {', '.join(r['confirm'])} | {r['note']} |")
    md += ["", "왕복의 한쪽 노출(두 다리가 모두 체결된 거래, 첫 체결 → 마지막 체결)", "",
           "| 계좌 조합 | 한쪽 노출 n | 평균 | 최대 |", "|---|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['mean']}ms | {v['max']}ms |" for k, v in out["one_leg_ms_by_accounts"].items()]
    names = {"response": "전송 → 주문 응답", "ack": "전송 → 접수 통보", "fill": "전송 → 전량 체결 통보"}
    rule = {"response": "응답 대기 2.5초", "ack": "첫 조회 1.5초", "fill": "체결 대기 8초"}
    md += ["", "주문 시간(규칙 값 재확인 — 4주차 국내 기록으로 정한 값이 오늘 국내·해외 실행에서도 맞는지)", "",
           "| 계좌 | 구간 | n | 중앙값 | 최대 | 규칙 |", "|---|---|---|---|---|---|"]
    for a, kinds in out["order_latency_ms"].items():
        for k in ("response", "ack", "fill"):
            if k in kinds:
                v = kinds[k]
                md.append(f"| {a} | {names[k]} | {v['n']} | {v['median']}ms | {v['max']}ms | {rule[k]} |")
    md += ["", "| API | 호출 수 | 중앙값 | p95 | 최대 |", "|---|---|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['median']}ms | {v['p95']}ms | {v['max']}ms |" for k, v in out["latency_ms"].items()]
    (res / "live_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
