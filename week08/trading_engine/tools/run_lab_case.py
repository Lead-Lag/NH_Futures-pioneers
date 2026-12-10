"""새 실행 엔진을 팀원의 로컬 시험 서버(week07 backend)에 붙여 장애 사례를 돌린다.

실제 NH 에는 접속하지 않는다. 시험마다 서버가 만든 가짜 키(LAB_...)만 쓴다.
판정은 엔진이 아니라 시험 서버의 원장·판정기가 한다(엔진은 서버 원장을 읽지 않음).

    # week07/trading_engine 폴더에서 실행
    # 시험 서버를 따로 켜 둔 경우 (week07/recovery_lab 에서 python -m backend.app --port 8800)
    python -m tools.run_lab_case --lab http://127.0.0.1:8800 --case all
    # 이 스크립트가 week07/recovery_lab 의 시험 서버를 직접 띄우는 경우
    python -m tools.run_lab_case --spawn --case all

결과: trading_engine/results/engine_lab_<시각>/<사례>/ 에 engine events.jsonl · engine_state.json · lab_report.json · summary.json
      그리고 results/engine_lab_<시각>/summary.json (사례별 판정 모음)
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]          # week07/trading_engine
LAB_ROOT = ROOT.parent / "recovery_lab"              # 팀원의 시험 서버 (week07/recovery_lab)
sys.path.insert(0, str(ROOT))

from engine.executor import Executor, Leg, TradeIntent  # noqa: E402
from engine.journal import KST, Journal  # noqa: E402
from engine.nh_domestic import NHDomesticConnection  # noqa: E402
from shared.contract import ENV_LOCAL_TEST, Order, Rules, TradeState  # noqa: E402

CASES = ["normal_round_trip", "accepted_response_lost", "late_visible", "clock_skew", "other_order",
         "cancel_fill_race", "second_leg_rejected_restore"]
# 12/10 팀원이 시험 서버에 직접 넣은 장애 사례(중계기 없이 서버가 만듦). fault_options 는 중계기 시험과 같은 크기로.
NATIVE_CASES = ["history_visibility_delayed", "timestamp_boundary", "ambiguous_order_candidates", "acceptance_delayed",
                "request_lost_before_acceptance"]
FAULT_OPTIONS = {"history_visibility_delayed": {"history_delay_seconds": 6},
                 "timestamp_boundary": {"timestamp_offset_seconds": -1, "timestamp_precision": "seconds"},
                 "ambiguous_order_candidates": {"candidate_count": 1},
                 "acceptance_delayed": {"acceptance_delay_seconds": 6},
                 "request_lost_before_acceptance": {}}
# 새 시험 서버 전체: 기본 4사례 + 서버에 들어간 장애 5사례 (중계기 없음)
LAB_CASES = ["normal_round_trip", "accepted_response_lost", "cancel_fill_race", "second_leg_rejected_restore", *NATIVE_CASES]
# 시험 서버에 없는 장애는 서버 앞의 지연 장치(tools/fault_proxy.py)로 만든다. 서버에는 정상 사례로 실행.
VIA_PROXY = {"late_visible": "normal_round_trip", "clock_skew": "normal_round_trip",
             "other_order": "normal_round_trip"}
PROXY_DELAY_S = 6.0
RULES = Rules()

# 시험 입력 — 팀원 README 5절 예제값과 같다(가상 고정 가격, 실제 시세 아님).
# 다리 순서 = 실행 전략: 거래가 얇은 하이닉스 먼저(4주차와 같음).
INSTRUMENTS = [
    {"symbol": "A506C000", "name": "SK하이닉스 F 202612", "tick_size": 1000, "multiplier": 10, "last": 200000,
     "bid": 199000, "ask": 200000, "orderable_quantity": 10, "last_trade_date": "2026-12-10", "initial_position": 0},
    {"symbol": "A116C000", "name": "삼성전자 F 202612", "tick_size": 100, "multiplier": 10, "last": 100000,
     "bid": 99900, "ask": 100000, "orderable_quantity": 10, "last_trade_date": "2026-12-10", "initial_position": 0},
]
INTENTS = [{"symbol": "A506C000", "side": "SELL", "quantity": 1},
           {"symbol": "A116C000", "side": "BUY", "quantity": 1}]


def lab_input(case_id: str, response_delay_s: float | None = None) -> dict:
    lab_case = VIA_PROXY.get(case_id, case_id)
    return {
        "case_id": lab_case, "title": f"{case_id} (지연 장치)" if case_id in VIA_PROXY else f"새 실행 엔진 {case_id}",
        # 관찰 30초: 해소 한도 12초 + 체결 대기 8초 + 청산 여유. 장애 사례는 첫 장애부터 잰다.
        "observation_seconds": 30, "activation_timeout_seconds": 120,
        # 서버가 응답을 늦출 기준 = 엔진의 주문 응답 대기(규격 2.5초). 지연은 그보다 길게.
        "client_timeout_seconds": RULES.place_timeout_s,
        "response_delay_seconds": response_delay_s or RULES.place_timeout_s + 1.5,
        "target_intent_index": 1 if case_id in {"cancel_fill_race", "second_leg_rejected_restore"} else 0,
        "goal": "restore_initial", "instruments": INSTRUMENTS, "intents": INTENTS,
        **({"fault_options": FAULT_OPTIONS[case_id]} if case_id in FAULT_OPTIONS else {}),
    }


def spawn_lab(workdir: Path) -> tuple[str, object, threading.Thread]:
    import uvicorn
    sys.path.insert(0, str(LAB_ROOT))
    from backend.app.main import create_app
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(workdir), host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(300):
        try:
            if requests.get(base + "/api/health", timeout=0.3).ok:
                return base, server, th
        except requests.RequestException:
            time.sleep(0.05)
    raise RuntimeError("시험 서버가 시작하지 못했습니다")


def run_case(lab: str, case_id: str, out: Path, response_delay_s: float | None = None,
             rules: Rules = RULES) -> dict:
    http = requests.Session()
    http.trust_env = False
    created = http.post(lab + "/api/runs", json=lab_input(case_id, response_delay_s), timeout=10)
    created.raise_for_status()
    run_id = created.json()["id"]
    http.post(f"{lab}/api/runs/{run_id}/arm", timeout=10).raise_for_status()
    cfg = http.get(f"{lab}/api/runs/{run_id}/client-config", timeout=10).json()["paper"]
    assert cfg["app_key"].startswith("LAB_") and "127.0.0.1" in cfg["base_url"], "시험 서버·가짜 키만 사용"
    proxy = None
    if case_id in VIA_PROXY:                     # 시험 서버 앞에 지연 장치를 두고 그 주소로 접속
        from tools.fault_proxy import start_proxy
        (out / case_id).mkdir(parents=True, exist_ok=True)
        purl, proxy, _ = start_proxy(cfg["base_url"], response_delay_s or PROXY_DELAY_S, out / case_id / "proxy_events.jsonl",
                                    mode=case_id)
        cfg = dict(cfg, base_url=purl)

    calls: list[dict] = []
    conn = NHDomesticConnection(cfg["base_url"], cfg["app_key"], cfg["app_secret"], env=ENV_LOCAL_TEST,
                                call_log=calls.append)
    journal = Journal(out, case_id, ENV_LOCAL_TEST)
    ex = Executor({"domestic": conn}, journal, rules)
    ws_ok = conn.wait_ws(10)
    ex.sync_from_balance()

    legs = [Leg(f"leg{i + 1}", Order("domestic", it["symbol"], it["side"], it["quantity"])) for i, it in enumerate(INTENTS)]
    t0 = time.monotonic()
    entry = ex.execute(TradeIntent(f"{case_id}-entry", legs, "진입"))
    trades = [entry]
    if entry.state == TradeState.COMPLETE:      # 목표가 「초기 포지션 복원」이므로 정상 진입이면 청산
        back = [Leg(f"exit{i + 1}", Order("domestic", l.order.symbol, "BUY" if l.order.side == "SELL" else "SELL",
                                          l.order.qty)) for i, l in enumerate(legs)]
        trades.append(ex.execute(TradeIntent(f"{case_id}-exit", back, "청산")))
    engine_s = round(time.monotonic() - t0, 2)

    # 관찰 마감까지 기다린 뒤 확정 (마감 전 확정은 판정 불가가 됨)
    view: dict = {}
    for _ in range(900):
        view = http.get(f"{lab}/api/runs/{run_id}", timeout=10).json()
        if view.get("remaining_seconds") == 0:
            break
        time.sleep(0.2)
    final = http.post(f"{lab}/api/runs/{run_id}/finalize", timeout=10).json()
    report = http.get(f"{lab}/api/runs/{run_id}/report", timeout=10).json()
    conn.close()
    journal.close()
    if proxy is not None:
        proxy.should_exit = True

    folder = out / case_id
    (folder / "lab_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "api_calls.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in calls),
                                           encoding="utf-8")
    summary = {
        "case": case_id, "lab_run_id": run_id, "ws_o1_subscribed": ws_ok,
        "verdict": final.get("verdict"),
        "checks": {c["id"]: c["status"] for c in (final.get("checks") or [])},
        "fault_triggered": (final.get("fault") or {}).get("triggered"),
        "lab_positions": (final.get("ledger") or {}).get("positions"),
        "engine_trades": [{"trade": t.trade_id, "state": t.state.value, "message": t.message,
                           "legs": [{"leg": r.name, "state": r.state.value, "filled": r.filled, "confirm": r.confirm,
                                     "message": r.message} for r in t.legs + t.unwinds]} for t in trades],
        "engine_blocked": ex.blocked, "engine_seconds": engine_s,
        "order_calls": sum(1 for c in calls if c["api"] == "order"),
        "cancel_calls": sum(1 for c in calls if c["api"] == "cancel"),
    }
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lab", default="http://127.0.0.1:8800")
    ap.add_argument("--spawn", action="store_true", help="시험 서버를 이 프로세스 안에서 띄움")
    ap.add_argument("--case", default="all", choices=["all", "native", "lab", *CASES, *NATIVE_CASES])
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--dedicated", action="store_true", help="엔진 전용 계좌 규칙(Rules.dedicated_account)으로 실행")
    a = ap.parse_args()
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    out = Path(a.out) / f"engine_lab_{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    lab = a.lab
    server = None
    if a.spawn:
        lab, server, th = spawn_lab(out / "_lab_server")
    results = []
    try:
        for case_id in ({"all": CASES, "native": NATIVE_CASES, "lab": LAB_CASES}.get(a.case) or [a.case]):
            print(f"[{case_id}] 실행 중…", flush=True)
            s = run_case(lab, case_id, out, rules=Rules(dedicated_account=a.dedicated))
            results.append(s)
            states = " → ".join(t["state"] for t in s["engine_trades"])
            print(f"[{case_id}] 판정 {s['verdict']} · 엔진 {states} · 주문 {s['order_calls']}건 · 취소 {s['cancel_calls']}건",
                  flush=True)
    finally:
        if server is not None:
            server.should_exit = True
    (out / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"결과: {out}")
    return 0 if all(r["verdict"] == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
