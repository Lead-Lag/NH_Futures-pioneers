"""SQLite를 유일한 저장 기준으로 사용합니다.

JSONL/HTML은 이 DB에서 내보내는 산출물입니다. 사용자 프로그램의 로그를
읽어서 원장을 복원하지 않으며, 원장 사건은 시험 서버가 직접 기록합니다.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any


def json_text(value: Any) -> str:
    """Decimal 등도 값 손실 없이 문자열로 저장할 수 있게 합니다."""
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)


class Store:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.directory / "lab.sqlite", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                snapshot TEXT NOT NULL,
                input TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                run_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                event TEXT NOT NULL,
                PRIMARY KEY(run_id, seq)
            );
        """)
        self.db.commit()

    def save_run(self, snapshot: dict, user_input: dict) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)",
                (snapshot["id"], json_text(snapshot), json_text(user_input), snapshot.get("updated_at", "")),
            )

    def append_event(self, event: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO events VALUES (?, ?, ?)",
                            (event["run_id"], event["seq"], json_text(event)))

    def events(self, run_id: str, after_seq: int = 0, limit: int = 1000) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT event FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                (run_id, after_seq, limit),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def all_events(self, run_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT event FROM events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get_run(self, run_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT snapshot FROM runs WHERE id=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_runs(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT snapshot FROM runs ORDER BY updated_at DESC").fetchall()
        return [json.loads(row[0]) for row in rows]

    def close(self) -> None:
        with self.lock:
            self.db.close()
