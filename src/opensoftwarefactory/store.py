"""Factory state in one SQLite database.

"All of the factory's state lives in one database, so any machine can
pick up any run, and a crash loses a process, never a fact."

Tables: items, runs, events (every stage transition), check_results.
Everything the factory decides is recorded here before it is reported
anywhere else.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    spec_path TEXT,
    areas TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL REFERENCES items(id),
    started_at REAL NOT NULL,
    finished_at REAL,
    state TEXT NOT NULL DEFAULT 'running',   -- running | finished | interrupted
    verdict TEXT,                            -- kept | rejected | needs-human | failed | stopped
    harness TEXT,
    build_family TEXT,
    critic_family TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    report_path TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ts REAL NOT NULL,
    stage TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    name TEXT NOT NULL,
    exit_code INTEGER,
    checked_count INTEGER,
    passed INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self):
        self.db.close()

    # -- items ------------------------------------------------------
    def upsert_item(self, item_id: str, title: str, spec_path: str | None, areas: list[str]):
        self.db.execute(
            "INSERT INTO items(id, title, spec_path, areas, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET title=excluded.title, spec_path=excluded.spec_path, areas=excluded.areas",
            (item_id, title, spec_path, json.dumps(areas), time.time()),
        )
        self.db.commit()

    def set_item_status(self, item_id: str, status: str):
        self.db.execute("UPDATE items SET status=? WHERE id=?", (status, item_id))
        self.db.commit()

    def get_item(self, item_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def list_items(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM items ORDER BY created_at")]

    # -- runs -------------------------------------------------------
    def start_run(self, item_id: str, harness: str, build_family: str, critic_family: str) -> int:
        cur = self.db.execute(
            "INSERT INTO runs(item_id, started_at, harness, build_family, critic_family) VALUES (?,?,?,?,?)",
            (item_id, time.time(), harness, build_family, critic_family),
        )
        self.db.commit()
        return int(cur.lastrowid)

    def log_event(self, run_id: int, stage: str, kind: str, detail: dict | None = None):
        self.db.execute(
            "INSERT INTO events(run_id, ts, stage, kind, detail) VALUES (?,?,?,?,?)",
            (run_id, time.time(), stage, kind, json.dumps(detail or {})),
        )
        self.db.commit()

    def record_check(self, run_id: int, name: str, exit_code, checked_count, passed: bool, reason: str = ""):
        self.db.execute(
            "INSERT INTO check_results(run_id, name, exit_code, checked_count, passed, reason) VALUES (?,?,?,?,?,?)",
            (run_id, name, exit_code, checked_count, 1 if passed else 0, reason),
        )
        self.db.commit()

    def set_attempts(self, run_id: int, attempts: int):
        self.db.execute("UPDATE runs SET attempts=? WHERE id=?", (attempts, run_id))
        self.db.commit()

    def finish_run(self, run_id: int, verdict: str, report_path: str | None = None):
        self.db.execute(
            "UPDATE runs SET finished_at=?, state='finished', verdict=?, report_path=? WHERE id=?",
            (time.time(), verdict, report_path, run_id),
        )
        self.db.commit()

    def get_run(self, run_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, item_id: str | None = None) -> list[dict]:
        if item_id:
            rows = self.db.execute("SELECT * FROM runs WHERE item_id=? ORDER BY id", (item_id,))
        else:
            rows = self.db.execute("SELECT * FROM runs ORDER BY id")
        return [dict(r) for r in rows]

    def run_events(self, run_id: int) -> list[dict]:
        out = []
        for r in self.db.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,)):
            d = dict(r)
            d["detail"] = json.loads(d["detail"])
            out.append(d)
        return out

    def run_checks(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM check_results WHERE run_id=? ORDER BY id", (run_id,))]

    # -- crash recovery ----------------------------------------------
    def interrupted_runs(self) -> list[dict]:
        """Runs marked 'running' with no finish — their process died."""
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM runs WHERE state='running'")]

    def mark_interrupted(self, run_id: int):
        self.db.execute(
            "UPDATE runs SET state='interrupted', finished_at=?, verdict='stopped' WHERE id=?",
            (time.time(), run_id),
        )
        self.db.commit()
