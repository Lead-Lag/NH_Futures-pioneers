"""실행 기록 — results/<run_id>/events.jsonl 과 engine_state.json.

한 실행 = 한 폴더 (4주차 규칙). 연결 대상(env)은 실행을 시작할 때 고정한다.
엔진이 쓰는 기록은 origin=observed 만 있다. 장애 주입 기록(injected)은 시험 서버가 쓴다.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from shared.contract import Event

KST = timezone(timedelta(hours=9))


def kst_iso(ts: datetime | None = None) -> str:
    return (ts or datetime.now(KST)).astimezone(KST).isoformat(timespec="milliseconds")


# 기록에 남기지 않을 칸(계좌번호·사용자 ID·접속 IP). 12/4 해외 실측에서 칸 이름이 국내와 달라 걸러지지 않은 일이 있어
# 이름 일부로 넓게 맞춘다.
_PRIVATE = ("ac_no", "acnt", "acct", "account_no", "user_id", "work_empl", "ip_addr")


def scrub(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: ("<removed>" if any(p in str(k).lower() for p in _PRIVATE) else scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


class Journal:
    def __init__(self, root: Path, run_id: str, env: str, clock_now=None):
        self.dir = root / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_id, self.env = run_id, env
        self._now = clock_now or (lambda: datetime.now(KST))
        self._seq = 0
        self._lock = threading.Lock()
        self._f = open(self.dir / "events.jsonl", "a", encoding="utf-8")
        self.records: list[Event] = []          # 시험에서 바로 읽을 수 있게 메모리에도 보관

    def write(self, kind: str, *, account: str = "", trade_id: str = "", leg: str = "", order_id: str = "",
              client_id: str = "", event_ts: datetime | None = None, **payload: Any) -> Event:
        with self._lock:
            self._seq += 1
            ev = Event(run_id=self.run_id, env=self.env, seq=self._seq, source="engine", kind=kind,
                       recv_ts=kst_iso(self._now()), event_ts=kst_iso(event_ts) if event_ts else "",
                       account=account, trade_id=trade_id, leg=leg, order_id=order_id, client_id=client_id,
                       payload=scrub(payload))
            self.records.append(ev)
            self._f.write(ev.to_json() + "\n")
            self._f.flush()
            return ev

    def close(self) -> None:
        self._f.close()

    def write_state(self, state: dict[str, Any]) -> None:
        """엔진이 지금 아는 상태. 판정기는 엔진 코드를 쓰지 않고 이 파일을 읽는다."""
        tmp = self.dir / "engine_state.json.tmp"
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        # Windows: OneDrive 동기화·관제 화면이 파일을 잠깐 열고 있으면 바꿔치기가 거부된다(WinError 5).
        # 상태 파일은 관제용 사본이고 원본 기록은 events.jsonl 이므로, 짧게 다시 해 보고 안 되면 이번 갱신만 건너뛴다
        # (다음 갱신 때 최신 상태로 다시 씀). 주문 처리는 멈추지 않는다.
        for wait in (0.05, 0.1, 0.2, 0.4, None):
            try:
                tmp.replace(self.dir / "engine_state.json")
                return
            except PermissionError:
                if wait is None:
                    self.write("risk", action="state_file_locked", message="engine_state.json 잠김 — 이번 갱신 건너뜀")
                    return
                time.sleep(wait)
