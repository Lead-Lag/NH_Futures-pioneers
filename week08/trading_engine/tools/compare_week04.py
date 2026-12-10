"""같은 시험 서버(recovery_lab)·같은 장애 사례·같은 판정기로 4주차 실행기와 새 실행 엔진을 나란히 실행한다.

  · 4주차: week04/run_pair.py 를 수정하지 않고 임시 폴더에 복사해 실행(팀원 통합 시험과 같은 방식)
  · 새 엔진: tools/run_lab_case.py 와 같은 방식
  · 새 엔진은 두 가지 운영 조건으로 실행: 공용 계좌(기본 — 주문을 특정 못 하면 멈춤) ·
    엔진 전용 계좌(Rules.dedicated_account — 특정 못 한 다리를 잔고 차이로 해소)
  · 두 실행기 모두 주문 응답 대기 2.5초(새 엔진 규격 값), 체결 대기 8초(4주차 기본값)로 맞춘다.
  · 서버의 응답 지연은 6초 — 두 실행기의 응답 대기(2.5초)보다 길다.
  · late_visible · clock_skew · other_order 는 시험 서버에 없는 장애라 서버 앞의 지연 장치(tools/fault_proxy.py)로 만든다(서버 코드 수정 없음).

    # week08/trading_engine 에서
    python -m tools.compare_week04                    # 사례 7개 × (4주차 · 새 엔진 공용 · 새 엔진 전용) (약 13분)
    python -m tools.compare_week04 --case clock_skew
    python -m tools.compare_week04 --case native      # 12/10 팀원이 시험 서버에 직접 넣은 장애 5사례 (약 9분)
    python -m tools.compare_week04 --case lab         # 새 시험 서버 기본 4 + 장애 5, 중계기 없음 (약 16분)

결과: results/compare_<시각>/ summary.json · summary.md · 실행기별 서버 보고서
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.journal import KST  # noqa: E402
from tools.fault_proxy import start_proxy  # noqa: E402
from shared.contract import Rules  # noqa: E402
from tools.run_lab_case import CASES, LAB_CASES, NATIVE_CASES, VIA_PROXY, lab_input, run_case, spawn_lab  # noqa: E402

WEEK04 = ROOT.parents[1] / "week04"
DELAY_S = 6.0
PLACE_TIMEOUT_S = 2.5
LEG_TIMEOUT_S = 8.0


def run_week04(lab: str, case_id: str, out: Path) -> dict:
    http = requests.Session()
    http.trust_env = False
    work = out / f"week04_{case_id}"
    work.mkdir(parents=True)
    hashes = {}
    for p in WEEK04.glob("*.py"):
        shutil.copy2(p, work / p.name)
        hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    shutil.copy2(WEEK04 / "strategy_config.json", work / "strategy_config.json")
    run_id = http.post(lab + "/api/runs", json=lab_input(case_id, DELAY_S), timeout=10).json()["id"]
    http.post(f"{lab}/api/runs/{run_id}/arm", timeout=10).raise_for_status()
    cfg = http.get(f"{lab}/api/runs/{run_id}/client-config", timeout=10).json()
    assert cfg["paper"]["app_key"].startswith("LAB_")
    target, proxy = lab, None
    if case_id in VIA_PROXY:                    # 시험 서버 앞의 지연 장치로 접속
        target, proxy, _ = start_proxy(lab, DELAY_S, work / "proxy_events.jsonl", mode=case_id)
        cfg["paper"]["base_url"] = target
    (work / "test.config.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = dict(os.environ, NH_BASE_URL=target, NH_WS_BASE=target, NH_ENV="paper", NO_PROXY="127.0.0.1,localhost",
               PYTHONIOENCODING="utf-8")
    t0 = time.monotonic()
    cmd = [sys.executable, str(work / "run_pair.py"), "--mode", "paper", "--env", "paper",
           "--config", str(work / "test.config.json"), "--strategy", str(work / "strategy_config.json"),
           "--smoke-order", "--timeout", str(PLACE_TIMEOUT_S), "--leg-timeout", str(LEG_TIMEOUT_S),
           "--until", "00:00", "--run-minutes", "0.1", "--results", str(work / "results")]
    done = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)
    secs = round(time.monotonic() - t0, 1)
    (work / "stdout.txt").write_text(done.stdout + "\n--- stderr ---\n" + done.stderr, encoding="utf-8")
    (work / "test.config.json").unlink()                      # 가짜 키라도 결과에 남기지 않음
    if proxy is not None:
        proxy.should_exit = True
    for _ in range(900):
        if http.get(f"{lab}/api/runs/{run_id}", timeout=10).json().get("remaining_seconds") == 0:
            break
        time.sleep(0.2)
    final = http.post(f"{lab}/api/runs/{run_id}/finalize", timeout=10).json()
    report = http.get(f"{lab}/api/runs/{run_id}/report", timeout=10).json()
    (work / "lab_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    unchanged = all(hashlib.sha256((work / n).read_bytes()).hexdigest() == h for n, h in hashes.items())
    lines = [l for l in done.stdout.splitlines() if any(k in l for k in ("[pair]", "[smoke]", "UNKNOWN", "되돌", "position"))]
    return {"runner": "week04", "case": case_id, "verdict": final.get("verdict"),
            "checks": {c["id"]: c["status"] for c in final.get("checks") or []},
            "lab_positions": (final.get("ledger") or {}).get("positions"), "returncode": done.returncode,
            "seconds": secs, "source_unchanged": unchanged, "key_lines": lines[:12]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="all", choices=["all", "native", "lab", *CASES, *NATIVE_CASES],
                    help="all = 기존 7사례(중계기 포함) · native = 12/10 시험 서버에 들어간 장애 5사례 · lab = 기본 4 + 장애 5 (중계기 없음)")
    ap.add_argument("--out", default=str(ROOT / "results"))
    a = ap.parse_args()
    if not (WEEK04 / "run_pair.py").exists():
        raise SystemExit(f"4주차 실행기를 찾지 못했습니다: {WEEK04}")
    out = Path(a.out) / ("compare_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True)
    lab, server, _ = spawn_lab(out / "_lab_server")
    rows = []
    try:
        for case_id in ({"all": CASES, "native": NATIVE_CASES, "lab": LAB_CASES}.get(a.case) or [a.case]):
            print(f"[{case_id}] 4주차 실행기…", flush=True)
            w = run_week04(lab, case_id, out)
            print(f"[{case_id}] 4주차 → {w['verdict']}  {w['lab_positions']}", flush=True)
            print(f"[{case_id}] 새 엔진(공용 계좌)…", flush=True)
            n = run_case(lab, case_id, out / "engine", DELAY_S)
            print(f"[{case_id}] 새 엔진(공용 계좌) → {n['verdict']}  {n['lab_positions']}", flush=True)
            print(f"[{case_id}] 새 엔진(전용 계좌)…", flush=True)
            d = run_case(lab, case_id, out / "engine_dedicated", DELAY_S, rules=Rules(dedicated_account=True))
            print(f"[{case_id}] 새 엔진(전용 계좌) → {d['verdict']}  {d['lab_positions']}", flush=True)
            rows.append({"case": case_id, "week04": w, "engine": {"runner": "engine", **n},
                         "engine_dedicated": {"runner": "engine_dedicated", **d}})
    finally:
        server.should_exit = True
    shutil.rmtree(out / "_lab_server", ignore_errors=True)    # 서버 DB(가짜 키 포함)는 남기지 않음
    (out / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["| 사례 | 4주차 실행기 | 새 엔진(공용 계좌) | 새 엔진(전용 계좌) | 서버 최종 포지션 (4주차 / 공용 / 전용) |",
          "|---|:---:|:---:|:---:|---|"]
    for r in rows:
        md.append(f"| {r['case']} | {r['week04']['verdict']} | {r['engine']['verdict']} | {r['engine_dedicated']['verdict']} | "
                  f"{r['week04']['lab_positions']} / {r['engine']['lab_positions']} / {r['engine_dedicated']['lab_positions']} |")
    md += ["", "판정 항목별 결과(FAIL 만)", ""]
    for r in rows:
        for who in ("week04", "engine", "engine_dedicated"):
            bad = [k for k, v in (r[who].get("checks") or {}).items() if v != "PASS"]
            if bad:
                md.append(f"- {r['case']} · {who}: {', '.join(bad)}")
    (out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    print(f"결과: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
