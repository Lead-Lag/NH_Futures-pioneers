"""관제 화면 — 실행 엔진의 기록(events.jsonl · engine_state.json)을 읽어 거래 상태를 실시간으로 보여 준다.

엔진 코드를 불러오지 않고 기록 파일만 읽는다(판정과 관제는 엔진과 독립). 실행 중인 기록은 1초마다 다시 읽고,
새 실행 폴더가 생기면 자동으로 따라간다. 이 컴퓨터(127.0.0.1)에서만 열리고, results 폴더 밖은 읽지 않는다.

    # week08/trading_engine 에서 (터미널 하나 더 열어 두고)
    python -m tools.monitor                 # 브라우저에서 http://127.0.0.1:8765
    python -m tools.monitor --port 8800 --results results

화면: 엔진 상태(정상 / 신규 주문 차단) · 계좌별 잔고 대조 · 거래별 다리 진행 · 위험 알림 · 사건 시간표
"""
from __future__ import annotations

import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
PAGE = Path(__file__).with_name("monitor.html")


def find_runs(results: Path) -> list[dict]:
    """events.jsonl 이 있는 실행 폴더(실제 실행 live_* · 데모 전략 demo_* · 시험 서버 engine_lab_*/<사례>)를 최근 순으로."""
    runs = []
    for ev in results.rglob("events.jsonl"):
        d = ev.parent
        if "_lab_server" in d.parts:
            continue
        runs.append({"id": d.relative_to(results).as_posix(), "mtime": ev.stat().st_mtime,
                     "kind": "live" if d.name.startswith(("live_", "demo_")) else "lab"})
    return sorted(runs, key=lambda r: r["mtime"], reverse=True)[:60]


def read_run(results: Path, run_id: str, since: int) -> dict:
    d = (results / run_id).resolve()
    if results.resolve() not in d.parents:          # results 밖은 읽지 않음
        raise PermissionError(run_id)
    events = []
    with (d / "events.jsonl").open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                e = json.loads(line)
                if e.get("seq", 0) > since:
                    events.append(e)
    def load(name):
        p = d / name
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except ValueError:                           # 엔진이 쓰는 중이면 다음 차례에 다시 읽음
            return None
    return {"run": run_id, "events": events, "state": load("engine_state.json"), "summary": load("summary.json")}


def make_handler(results: Path):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/":
                    self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                elif u.path == "/api/runs":
                    self._send(200, json.dumps(find_runs(results)).encode(), "application/json")
                elif u.path == "/api/run":
                    data = read_run(results, q["id"][0], int(q.get("since", ["0"])[0]))
                    self._send(200, json.dumps(data, ensure_ascii=False).encode(), "application/json")
                else:
                    self._send(404, b"not found", "text/plain")
            except (PermissionError, KeyError, FileNotFoundError) as exc:
                self._send(400, str(exc).encode(), "text/plain")
    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--results", default=str(ROOT / "results"))
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    results = Path(a.results)
    results.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(results))
    url = f"http://127.0.0.1:{a.port}"
    print(f"관제 화면: {url}  (기록 폴더 {results.resolve()})  — 끝내려면 Ctrl+C")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
