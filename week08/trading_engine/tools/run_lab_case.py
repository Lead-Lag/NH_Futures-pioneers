"""새 실행 엔진을 팀원(정찬필)의 로컬 시험 서버(week08/recovery_lab)에 붙여 장애 사례를 돌린다.

실제 NH 에는 접속하지 않는다. 시험마다 서버가 만든 가짜 키(LAB_...)만 쓴다.
판정은 엔진이 아니라 시험 서버의 원장·판정기가 한다(엔진은 서버 원장을 읽지 않음).

    # week08/trading_engine 폴더에서 실행
    # 시험 서버를 따로 켜 둔 경우 (week08/recovery_lab 에서 python -m backend.app --port 8800, 화면에서 결과 확인 가능)
    python -m tools.run_lab_case --case all            # 기본 4사례 + 장애 5사례
    python -m tools.run_lab_case --case native         # 장애 5사례만
    python -m tools.run_lab_case --bundle demo         # 데모 전략 묶음(해외 MKU 1 + 국내 미국달러 F 2)으로 9사례
    # 이 스크립트가 시험 서버를 직접 띄우는 경우
    python -m tools.run_lab_case --spawn --case all

결과: trading_engine/results/engine_lab_<시각>/<사례>/ 에 engine events.jsonl · engine_state.json · lab_report.json · summary.json
      그리고 results/engine_lab_<시각>/summary.json (사례별 판정 모음)
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]          # week08/trading_engine
LAB_ROOT = ROOT.parent / "recovery_lab"              # 팀원의 시험 서버 (week08/recovery_lab)
sys.path.insert(0, str(ROOT))

from engine.executor import Executor, Leg, TradeIntent  # noqa: E402
from engine.journal import KST, Journal  # noqa: E402
from engine.nh_domestic import NHDomesticConnection  # noqa: E402
from engine.nh_overseas import NHOverseasConnection  # noqa: E402
from shared.contract import ENV_LOCAL_TEST, Order, Rules, TradeState  # noqa: E402

BASE_CASES = ["normal_round_trip", "accepted_response_lost", "cancel_fill_race", "second_leg_rejected_restore"]
# 12/10 팀원이 시험 서버에 넣은 장애 사례. fault_options 는 응답 대기(2.5초)보다 큰 지연으로.
NATIVE_CASES = ["history_visibility_delayed", "timestamp_boundary", "ambiguous_order_candidates", "acceptance_delayed",
                "request_lost_before_acceptance"]
FAULT_OPTIONS = {"history_visibility_delayed": {"history_delay_seconds": 6},
                 "timestamp_boundary": {"timestamp_offset_seconds": -1, "timestamp_precision": "seconds"},
                 "ambiguous_order_candidates": {"candidate_count": 1},
                 "acceptance_delayed": {"acceptance_delay_seconds": 6},
                 "request_lost_before_acceptance": {}}
# 시험 서버 전체: 기본 4사례 + 장애 5사례
CASES = [*BASE_CASES, *NATIVE_CASES]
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

# 데모 전략 묶음(--bundle demo): 해외 SGX 미니 원달러 1 + 국내 미국달러 F 2, 같은 방향, 해외(얇은 다리) 먼저.
# 계좌 두 개(해외·국내)를 한 시험에 선언한다. 가격은 12/10 모의서버 호가 근처의 가상 고정값.
DEMO_INSTRUMENTS = [
    {"account_id": "OVS", "market": "overseas", "exchange": "SGX", "symbol": "MKUZ26", "name": "SGX 미니 원달러 2612",
     "tick_size": "0.0001", "multiplier": "2500", "last": "0.7580", "bid": "0.7579", "ask": "0.7580",
     "orderable_quantity": 10, "last_trade_date": "2026-12-14", "initial_position": 0},
    {"account_id": "DOM", "market": "domestic", "exchange": "", "symbol": "A756C000", "name": "미국달러 F 202612",
     "tick_size": "0.1", "multiplier": "10000", "last": "1319.0", "bid": "1318.9", "ask": "1319.0",
     "orderable_quantity": 10, "last_trade_date": "2026-12-14", "initial_position": 0},
]
DEMO_INTENTS = [{"account_id": "OVS", "symbol": "MKUZ26", "side": "SELL", "quantity": 1},
                {"account_id": "DOM", "symbol": "A756C000", "side": "SELL", "quantity": 2}]
BUNDLES = {"pair": (INSTRUMENTS, INTENTS), "demo": (DEMO_INSTRUMENTS, DEMO_INTENTS)}


def lab_input(case_id: str, response_delay_s: float | None = None, bundle: str = "pair",
              title: str = "새 실행 엔진") -> dict:
    instruments, intents = BUNDLES[bundle]
    return {
        "case_id": case_id, "title": f"{title} {case_id}" + (" · 데모 묶음(해외+국내)" if bundle == "demo" else ""),
        # 관찰 30초: 해소 한도 12초 + 체결 대기 8초 + 청산 여유. 장애 사례는 첫 장애부터 잰다.
        "observation_seconds": 30, "activation_timeout_seconds": 120,
        # 서버가 응답을 늦출 기준 = 엔진의 주문 응답 대기(규격 2.5초). 지연은 그보다 길게.
        "client_timeout_seconds": RULES.place_timeout_s,
        "response_delay_seconds": response_delay_s or RULES.place_timeout_s + 1.5,
        "target_intent_index": 1 if case_id in {"cancel_fill_race", "second_leg_rejected_restore"} else 0,
        "goal": "restore_initial", "instruments": instruments, "intents": intents,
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
             rules: Rules = RULES, bundle: str = "pair") -> dict:
    http = requests.Session()
    http.trust_env = False
    created = http.post(lab + "/api/runs", json=lab_input(case_id, response_delay_s, bundle), timeout=10)
    created.raise_for_status()
    run_id = created.json()["id"]
    http.post(f"{lab}/api/runs/{run_id}/arm", timeout=10).raise_for_status()
    full = http.get(f"{lab}/api/runs/{run_id}/client-config", timeout=10).json()
    instruments, intents = BUNDLES[bundle]
    # 시험 서버 계좌 → 엔진 계좌(domestic · overseas). 단일 계좌 입력은 accounts 에 default 하나만 온다.
    accounts = full.get("accounts") or {"default": dict(full["paper"], market="domestic")}
    calls: list[dict] = []
    conns: dict = {}
    lab_acct: dict[str, str] = {}
    for acct_id, auth in accounts.items():
        assert auth["app_key"].startswith("LAB_") and "127.0.0.1" in auth["base_url"], "시험 서버·가짜 키만 사용"
        cls = NHOverseasConnection if auth["market"] == "overseas" else NHDomesticConnection
        conns[auth["market"]] = cls(auth["base_url"], auth["app_key"], auth["app_secret"], env=ENV_LOCAL_TEST,
                                    call_log=calls.append)
        lab_acct[acct_id] = auth["market"]
    journal = Journal(out, case_id, ENV_LOCAL_TEST)
    ex = Executor(conns, journal, rules)
    ws_ok = all(c.wait_ws(10) for c in conns.values())
    ex.sync_from_balance()

    def market_of(it: dict) -> str:
        return lab_acct.get(it.get("account_id", "default"), "domestic")
    legs = [Leg(f"leg{i + 1}", Order(market_of(it), it["symbol"], it["side"], it["quantity"])) for i, it in enumerate(intents)]
    t0 = time.monotonic()
    entry = ex.execute(TradeIntent(f"{case_id}-entry", legs, "진입"))
    trades = [entry]
    if entry.state == TradeState.COMPLETE:      # 목표가 「초기 포지션 복원」이므로 정상 진입이면 청산
        back = [Leg(f"exit{i + 1}", Order(l.order.account, l.order.symbol, "BUY" if l.order.side == "SELL" else "SELL",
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
    for c in conns.values():
        c.close()
    journal.close()

    folder = out / case_id
    (folder / "lab_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "api_calls.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in calls),
                                           encoding="utf-8")
    summary = {
        "case": case_id, "bundle": bundle, "lab_run_id": run_id, "ws_o1_subscribed": ws_ok,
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
    ap.add_argument("--case", default="all", choices=["all", "native", "lab", *CASES])
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--dedicated", action="store_true", help="엔진 전용 계좌 규칙(Rules.dedicated_account)으로 실행")
    ap.add_argument("--bundle", default="pair", choices=list(BUNDLES),
                    help="pair = 4주차 국내 2다리(삼성·하이닉스) · demo = 데모 전략 묶음(해외 MKU 1 + 국내 미국달러 F 2)")
    a = ap.parse_args()
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    out = Path(a.out) / (f"engine_lab_{stamp}" + ("_demo" if a.bundle == "demo" else "")
                         + ("_dedicated" if a.dedicated else ""))
    out.mkdir(parents=True, exist_ok=True)
    lab = a.lab
    server = None
    if a.spawn:
        lab, server, th = spawn_lab(out / "_lab_server")
    results = []
    try:
        for case_id in ({"all": CASES, "native": NATIVE_CASES, "lab": CASES}.get(a.case) or [a.case]):
            print(f"[{case_id}] 실행 중…", flush=True)
            s = run_case(lab, case_id, out, rules=Rules(dedicated_account=a.dedicated), bundle=a.bundle)
            results.append(s)
            states = " → ".join(t["state"] for t in s["engine_trades"])
            print(f"[{case_id}] 판정 {s['verdict']} · 엔진 {states} · 주문 {s['order_calls']}건 · 취소 {s['cancel_calls']}건",
                  flush=True)
    finally:
        if server is not None:
            server.should_exit = True
            time.sleep(0.5)
            shutil.rmtree(out / "_lab_server", ignore_errors=True)   # 서버 DB(가짜 키 포함)는 남기지 않음
    (out / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"결과: {out}")
    return 0 if all(r["verdict"] == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
