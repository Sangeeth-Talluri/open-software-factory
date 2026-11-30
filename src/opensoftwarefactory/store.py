"""Factory state in one SQLite database.

"All of the factory's state lives in one database, so any machine can
pick up any run, and a crash loses a process, never a fact."

Tables: items, runs, events (every stage transition), check_results,
usage (per-call model accounting), meta (schema version).
Everything the factory decides is recorded here before it is reported
anywhere else.

Robustness (v0.2): the database runs in WAL mode with a busy timeout,
so several processes can share one file; every public method is
guarded by a lock, so one Store can be shared across threads; and a
``meta`` table stamps the schema version so future migrations have a
place to start from.
"""

from __future__ import annotations

import functools
import json
import sqlite3
import threading
import time
from pathlib import Path

from .errors import StoreError

SCHEMA_VERSION = 2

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
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ts REAL NOT NULL,
    stage TEXT NOT NULL,
    model TEXT NOT NULL,
    family TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def _guarded(fn):
    """Run a Store method under the store lock; surface sqlite
    failures as StoreError instead of leaking driver exceptions."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            try:
                return fn(self, *args, **kwargs)
            except sqlite3.Error as exc:
                raise StoreError(f"store operation {fn.__name__} failed: {exc}") from exc

    return wrapper


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        try:
            self.db = sqlite3.connect(str(self.path), timeout=30.0, check_same_thread=False)
        except sqlite3.Error as exc:
            raise StoreError(f"could not open store at {self.path}: {exc}") from exc
        self.db.row_factory = sqlite3.Row
        try:
            with self._lock:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA busy_timeout=5000")
                self.db.execute("PRAGMA synchronous=NORMAL")
                self.db.executescript(SCHEMA)
                self._stamp_schema_version()
                self.db.commit()
        except sqlite3.Error as exc:
            raise StoreError(f"could not initialise store at {self.path}: {exc}") from exc

    def _stamp_schema_version(self):
        """v0.2 adds only new tables, so migrating a v0.1 database is
        create-if-missing (done by SCHEMA) plus this stamp. Fresh and
        migrated databases both end at SCHEMA_VERSION."""
        row = self.db.execute(
            "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    @property
    def schema_version(self) -> int:
        with self._lock:
            row = self.db.execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return int(row["value"]) if row else 0

    def close(self):
        with self._lock:
            self.db.close()

    # -- items ------------------------------------------------------
    @_guarded
    def upsert_item(self, item_id: str, title: str, spec_path: str | None, areas: list[str]):
        self.db.execute(
            "INSERT INTO items(id, title, spec_path, areas, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET title=excluded.title, spec_path=excluded.spec_path, areas=excluded.areas",
            (item_id, title, spec_path, json.dumps(areas), time.time()),
        )
        self.db.commit()

    @_guarded
    def set_item_status(self, item_id: str, status: str):
        self.db.execute("UPDATE items SET status=? WHERE id=?", (status, item_id))
        self.db.commit()

    @_guarded
    def get_item(self, item_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    @_guarded
    def list_items(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM items ORDER BY created_at")]

    # -- runs -------------------------------------------------------
    @_guarded
    def start_run(self, item_id: str, harness: str, build_family: str, critic_family: str) -> int:
        cur = self.db.execute(
            "INSERT INTO runs(item_id, started_at, harness, build_family, critic_family) VALUES (?,?,?,?,?)",
            (item_id, time.time(), harness, build_family, critic_family),
        )
        self.db.commit()
        return int(cur.lastrowid)

    @_guarded
    def log_event(self, run_id: int, stage: str, kind: str, detail: dict | None = None):
        self.db.execute(
            "INSERT INTO events(run_id, ts, stage, kind, detail) VALUES (?,?,?,?,?)",
            (run_id, time.time(), stage, kind, json.dumps(detail or {})),
        )
        self.db.commit()

    @_guarded
    def record_check(self, run_id: int, name: str, exit_code, checked_count, passed: bool, reason: str = ""):
        self.db.execute(
            "INSERT INTO check_results(run_id, name, exit_code, checked_count, passed, reason) VALUES (?,?,?,?,?,?)",
            (run_id, name, exit_code, checked_count, 1 if passed else 0, reason),
        )
        self.db.commit()

    @_guarded
    def set_attempts(self, run_id: int, attempts: int):
        self.db.execute("UPDATE runs SET attempts=? WHERE id=?", (attempts, run_id))
        self.db.commit()

    @_guarded
    def finish_run(self, run_id: int, verdict: str, report_path: str | None = None):
        self.db.execute(
            "UPDATE runs SET finished_at=?, state='finished', verdict=?, report_path=? WHERE id=?",
            (time.time(), verdict, report_path, run_id),
        )
        self.db.commit()

    @_guarded
    def get_run(self, run_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    @_guarded
    def list_runs(self, item_id: str | None = None) -> list[dict]:
        if item_id:
            rows = self.db.execute("SELECT * FROM runs WHERE item_id=? ORDER BY id", (item_id,))
        else:
            rows = self.db.execute("SELECT * FROM runs ORDER BY id")
        return [dict(r) for r in rows]

    @_guarded
    def run_events(self, run_id: int) -> list[dict]:
        out = []
        for r in self.db.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,)):
            d = dict(r)
            d["detail"] = json.loads(d["detail"])
            out.append(d)
        return out

    @_guarded
    def run_checks(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM check_results WHERE run_id=? ORDER BY id", (run_id,))]

    # -- usage accounting --------------------------------------------
    @_guarded
    def record_usage(self, run_id: int, stage: str, model: str, family: str,
                     input_tokens: int, output_tokens: int, cost_usd: float | None = None):
        self.db.execute(
            "INSERT INTO usage(run_id, ts, stage, model, family, input_tokens, output_tokens, cost_usd) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, time.time(), stage, model, family, input_tokens, output_tokens, cost_usd),
        )
        self.db.commit()

    @_guarded
    def run_usage(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM usage WHERE run_id=? ORDER BY id", (run_id,))]

    def usage_totals(self, run_id: int) -> dict:
        """Aggregate usage for a run. A cost total is only a number
        when every recorded call has a known cost; otherwise it is
        None — unknown, never invented."""
        rows = self.run_usage(run_id)

        def blank():
            return {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0}

        def add(bucket, row):
            bucket["input_tokens"] += row["input_tokens"]
            bucket["output_tokens"] += row["output_tokens"]
            bucket["calls"] += 1
            if row["cost_usd"] is None:
                bucket["cost_usd"] = None
            elif bucket["cost_usd"] is not None:
                bucket["cost_usd"] += row["cost_usd"]

        total = blank()
        by_stage: dict[str, dict] = {}
        for row in rows:
            add(total, row)
            add(by_stage.setdefault(row["stage"], blank()), row)
        if not rows:
            total["cost_usd"] = None
        total["by_stage"] = by_stage
        return total

    # -- crash recovery ----------------------------------------------
    @_guarded
    def interrupted_runs(self) -> list[dict]:
        """Runs marked 'running' with no finish — their process died."""
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM runs WHERE state='running'")]

    @_guarded
    def mark_interrupted(self, run_id: int):
        self.db.execute(
            "UPDATE runs SET state='interrupted', finished_at=?, verdict='stopped' WHERE id=?",
            (time.time(), run_id),
        )
        self.db.commit()
