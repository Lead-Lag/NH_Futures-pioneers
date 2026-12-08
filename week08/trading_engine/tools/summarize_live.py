"""실제 모의서버 실행 기록(results/live_*) 모음 요약.

    # week08/trading_engine 에서
    python -m tools.summarize_live                  # results/live_summary.json · live_summary.md

왕복 실행(round_trip)만 센다. 연결 확인(--check)·정리(--flatten)·시작 전 중단은 따로 표시한다.
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(ROOT / "results"))
    a = ap.parse_args()
    res = Path(a.results)
    runs, other = [], []
    lat: dict[str, list[float]] = {}
    errors = 0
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
            "confirm": sorted({l["confirm"] for t in trades for l in t["legs"]}),
            "api_errors": len(s.get("api_errors") or []),
        })
        errors += len(s.get("api_errors") or [])
        calls = d / "api_calls.jsonl"
        if calls.exists():
            for line in calls.read_text(encoding="utf-8").splitlines():
                c = json.loads(line)
                if c.get("latency_ms") is not None and not c.get("error_code"):
                    lat.setdefault(f'{c["account"]}:{c["api"]}', []).append(float(c["latency_ms"]))

    ok = [r for r in runs if r["entry"] == "COMPLETE" and r["exit"] == "COMPLETE" and r["flat_after"]]
    one = [v for r in runs for v in (r["entry_one_leg_ms"], r["exit_one_leg_ms"]) if v is not None]
    by_type: dict[str, list[float]] = {}
    for r in runs:
        key = "+".join(r["accounts"])
        by_type.setdefault(key, []).extend(v for v in (r["entry_one_leg_ms"], r["exit_one_leg_ms"]) if v is not None)
    out = {
        "round_trips": len(runs), "all_complete_and_flat": len(ok), "api_errors": errors,
        "one_leg_ms": {"n": len(one), "mean": round(st.mean(one)) if one else None, "max": max(one) if one else None},
        "one_leg_ms_by_accounts": {k: {"n": len(v), "mean": round(st.mean(v)), "max": max(v)} for k, v in by_type.items() if v},
        "latency_ms": {k: {"n": len(v), "median": round(st.median(v), 1), "p95": round(pct(v, 0.95), 1), "max": round(max(v), 1)}
                       for k, v in sorted(lat.items())},
        "runs": runs, "not_counted": other,
    }
    (res / "live_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [f"실제 모의서버 왕복 {len(runs)}회 · 진입·청산 모두 완료하고 잔고 0으로 끝난 회차 {len(ok)}회 · API 오류 {errors}건", "",
          "| 실행 | 계좌 | 진입 | 청산 | 한쪽 노출(진입/청산) | 끝 잔고 0 | 체결 확인 |", "|---|---|:---:|:---:|---|:---:|---|"]
    for r in runs:
        md.append(f"| {r['run']} | {'+'.join(r['accounts'])} | {r['entry']} | {r['exit']} | "
                  f"{r['entry_one_leg_ms']}ms / {r['exit_one_leg_ms']}ms | {'✓' if r['flat_after'] else '✗'} | {', '.join(r['confirm'])} |")
    md += ["", "| 계좌 조합 | 한쪽 노출 n | 평균 | 최대 |", "|---|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['mean']}ms | {v['max']}ms |" for k, v in out["one_leg_ms_by_accounts"].items()]
    md += ["", "| API | 호출 수 | 중앙값 | p95 | 최대 |", "|---|---|---|---|---|"]
    md += [f"| {k} | {v['n']} | {v['median']}ms | {v['p95']}ms | {v['max']}ms |" for k, v in out["latency_ms"].items()]
    (res / "live_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
