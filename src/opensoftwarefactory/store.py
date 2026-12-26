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

v0.3 adds three layers on the same philosophy:

- ``track_events`` + ``run_heartbeats`` — the agent-tracking stream:
  one ordered event per thing a run did, stamped with the acting
  agent's identity (harness, model, family), plus a heartbeat row
  per live run so a silent run can be told from a working one.
- ``decisions`` — human decisions recorded against a run (today:
  from the local board). A decision is data in this DB; ``osf run``
  and ``osf resume`` consume it, the board only records it.
- ``memories`` — one episodic record per finished run, the raw
  material for the memory layer's briefs and rule proposals.

v0.5 adds the eval layer's records on the same philosophy:

- ``eval_runs`` — one row per `osf eval run`: the suite, the
  repetition count, the configuration fingerprint the scores were
  produced under, and the scorecard summary (JSON).
- ``eval_case_results`` — one row per case repetition: the verdict
  the factory actually produced, the outcome class it was classified
  as, whether it matched the golden expectation, and the per-rep
  state DB + run id so traces can be exported later.

v0.5.2 adds two more:

- ``run_outputs`` — the searchable output index: the full text of
  the outputs a run produced (check output, fixture output, eval
  verification output), one row per output, so the verify stage
  can search recorded output instead of re-running commands or
  embedding whole logs in a prompt. The recorded check rows keep
  the facts; the index only makes the text findable.
- ``runs.stop_kind`` — stop permanence (none / retryable /
  permanent) recorded with every terminal verdict.
- ``eval_case_results.tokens_by_stage`` — per-stage token totals
  for the rep, so the eval scorecard can show where the tokens
  went, not just how many there were.
"""

from __future__ import annotations

import functools
import json
import sqlite3
import threading
import time
from pathlib import Path

from .errors import StoreError
from .stops import classify_stop

SCHEMA_VERSION = 8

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
    report_path TEXT,
    stop_kind TEXT                           -- none | retryable | permanent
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
CREATE TABLE IF NOT EXISTS run_outputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ts REAL NOT NULL,
    stage TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS track_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ts REAL NOT NULL,
    kind TEXT NOT NULL,   -- run_started | stage_entered | stage_exited |
                          -- agent_action | check_result | escalation |
                          -- heartbeat | human_stop | verdict
    stage TEXT NOT NULL DEFAULT '',
    harness TEXT,
    model TEXT,
    family TEXT,
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS run_heartbeats (
    run_id INTEGER PRIMARY KEY REFERENCES runs(id),
    ts REAL NOT NULL,
    stage TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    item_id TEXT NOT NULL,
    decision TEXT NOT NULL,   -- approve | reject
    who TEXT NOT NULL,
    ts REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    consumed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    suite_id TEXT NOT NULL,
    suite_dir TEXT NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL,
    k INTEGER NOT NULL DEFAULT 1,
    fingerprint TEXT NOT NULL,
    is_baseline INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS eval_case_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    eval_run_id INTEGER NOT NULL REFERENCES eval_runs(id),
    case_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    hard INTEGER NOT NULL DEFAULT 0,
    rep INTEGER NOT NULL,
    expected TEXT NOT NULL,
    outcome TEXT,
    verdict TEXT,
    matched INTEGER NOT NULL DEFAULT 0,
    false_keep INTEGER NOT NULL DEFAULT 0,
    false_reject INTEGER NOT NULL DEFAULT 0,
    properties_ok INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    tokens_by_stage TEXT NOT NULL DEFAULT '{}',
    cost_usd REAL,
    duration_seconds REAL,
    run_id INTEGER,
    state_db TEXT,
    branch TEXT,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    areas TEXT NOT NULL DEFAULT '[]',
    spec_gist TEXT NOT NULL DEFAULT '',
    harness TEXT,
    model TEXT,
    family TEXT,
    verdict TEXT,
    failure_signatures TEXT NOT NULL DEFAULT '[]',
    critic_blocking TEXT NOT NULL DEFAULT '[]',
    measure_before REAL,
    measure_after REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    provenance TEXT NOT NULL DEFAULT 'first-hand',
    corrected_at REAL,
    created_at REAL NOT NULL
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
        # RLock, not Lock: some guarded methods compose others
        # (search/evidence queries read through list_memories), and a
        # plain lock would deadlock on the nested acquire.
        self._lock = threading.RLock()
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
        """Migrations so far only add tables and columns, so migrating
        an older database is create-if-missing (done by SCHEMA) plus
        moving this stamp up. Fresh and migrated databases both end
        at SCHEMA_VERSION; a stamp from the future is left alone.
        v4 adds the runs.dry_run column when missing; v5 adds the
        eval tables (pure CREATE IF NOT EXISTS, above); v6 adds the
        memories provenance / corrected_at columns when missing;
        v7 adds the run_outputs table (pure CREATE IF NOT EXISTS,
        above) and the eval_case_results.tokens_by_stage column
        when missing; v8 adds the runs.stop_kind column when
        missing (older finished runs keep NULL and are classified
        from their recorded verdict/detail/events on read)."""
        columns = {
            row["name"]
            for row in self.db.execute("PRAGMA table_info(runs)").fetchall()
        }
        if columns and "dry_run" not in columns:
            self.db.execute(
                "ALTER TABLE runs ADD COLUMN dry_run INTEGER NOT NULL DEFAULT 0"
            )
        if columns and "stop_kind" not in columns:
            self.db.execute(
                "ALTER TABLE runs ADD COLUMN stop_kind TEXT"
            )
        eval_columns = {
            row["name"]
            for row in self.db.execute(
                "PRAGMA table_info(eval_case_results)").fetchall()
        }
        if eval_columns and "tokens_by_stage" not in eval_columns:
            self.db.execute(
                "ALTER TABLE eval_case_results ADD COLUMN tokens_by_stage "
                "TEXT NOT NULL DEFAULT '{}'"
            )
        mem_columns = {
            row["name"]
            for row in self.db.execute("PRAGMA table_info(memories)").fetchall()
        }
        if mem_columns and "provenance" not in mem_columns:
            self.db.execute(
                "ALTER TABLE memories ADD COLUMN provenance "
                "TEXT NOT NULL DEFAULT 'first-hand'"
            )
        if mem_columns and "corrected_at" not in mem_columns:
            self.db.execute(
                "ALTER TABLE memories ADD COLUMN corrected_at REAL"
            )
        row = self.db.execute(
            "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
        elif int(row["value"]) < SCHEMA_VERSION:
            self.db.execute(
                "UPDATE meta SET value=? WHERE key='schema_version'",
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
    def start_run(self, item_id: str, harness: str, build_family: str, critic_family: str, dry_run: int = 0) -> int:
        cur = self.db.execute(
            "INSERT INTO runs(item_id, started_at, harness, build_family, critic_family, dry_run) VALUES (?,?,?,?,?,?)",
            (item_id, time.time(), harness, build_family, critic_family, int(dry_run)),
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
    def finish_run(self, run_id: int, verdict: str, report_path: str | None = None,
                   stop_kind: str | None = None):
        # No explicit kind: classify from the verdict alone, which
        # is conservative — an unexplained stop is permanent,
        # never silently retryable (see stops.py).
        if stop_kind is None:
            stop_kind = classify_stop(verdict)
        self.db.execute(
            "UPDATE runs SET finished_at=?, state='finished', verdict=?, "
            "report_path=?, stop_kind=? WHERE id=?",
            (time.time(), verdict, report_path, stop_kind, run_id),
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

    # -- output index (v0.5.2) ----------------------------------------
    @_guarded
    def record_output(self, run_id: int, stage: str, source: str, text: str) -> int:
        """Index one output text produced by a run. The id is the
        citation handle: a verdict note or a critic prompt can point
        at the recorded text by output id instead of re-quoting it."""
        cur = self.db.execute(
            "INSERT INTO run_outputs(run_id, ts, stage, source, text) "
            "VALUES (?,?,?,?,?)",
            (run_id, time.time(), stage, source, text),
        )
        self.db.commit()
        return int(cur.lastrowid)

    @_guarded
    def run_outputs(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM run_outputs WHERE run_id=? ORDER BY id", (run_id,))]

    @_guarded
    def get_output(self, output_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM run_outputs WHERE id=?", (output_id,)).fetchone()
        return dict(row) if row else None

    # -- crash recovery ----------------------------------------------
    @_guarded
    def interrupted_runs(self) -> list[dict]:
        """Runs marked 'running' with no finish — their process died."""
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM runs WHERE state='running'")]

    @_guarded
    def mark_interrupted(self, run_id: int):
        self.db.execute(
            "UPDATE runs SET state='interrupted', finished_at=?, "
            "verdict='stopped', stop_kind='permanent' WHERE id=?",
            (time.time(), run_id),
        )
        self.db.commit()

    @_guarded
    def list_runs_recent(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))]

    # -- tracking stream (v0.3) ---------------------------------------
    @_guarded
    def log_track_event(self, run_id: int, kind: str, stage: str = "",
                        harness: str | None = None, model: str | None = None,
                        family: str | None = None, payload: dict | None = None):
        self.db.execute(
            "INSERT INTO track_events(run_id, ts, kind, stage, harness, model, family, payload) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, time.time(), kind, stage, harness, model, family,
             json.dumps(payload or {})),
        )
        self.db.commit()

    @_guarded
    def track_events(self, run_id: int) -> list[dict]:
        out = []
        for r in self.db.execute(
                "SELECT * FROM track_events WHERE run_id=? ORDER BY id", (run_id,)):
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    @_guarded
    def last_track_event(self, run_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM track_events WHERE run_id=? ORDER BY id DESC LIMIT 1",
            (run_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        return d

    @_guarded
    def beat_heartbeat(self, run_id: int, stage: str = ""):
        self.db.execute(
            "INSERT INTO run_heartbeats(run_id, ts, stage) VALUES (?,?,?) "
            "ON CONFLICT(run_id) DO UPDATE SET ts=excluded.ts, stage=excluded.stage",
            (run_id, time.time(), stage),
        )
        self.db.commit()

    @_guarded
    def heartbeat(self, run_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM run_heartbeats WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    # -- human decisions (v0.3) ----------------------------------------
    @_guarded
    def record_decision(self, run_id: int, item_id: str, decision: str,
                        who: str, note: str = "") -> int:
        if decision not in ("approve", "reject"):
            raise StoreError(f"decision must be 'approve' or 'reject', got {decision!r}")
        cur = self.db.execute(
            "INSERT INTO decisions(run_id, item_id, decision, who, ts, note) VALUES (?,?,?,?,?,?)",
            (run_id, item_id, decision, who, time.time(), note),
        )
        self.db.commit()
        return int(cur.lastrowid)

    @_guarded
    def decisions_for_run(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM decisions WHERE run_id=? ORDER BY id", (run_id,))]

    @_guarded
    def latest_decision(self, run_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM decisions WHERE run_id=? ORDER BY id DESC LIMIT 1",
            (run_id,)).fetchone()
        return dict(row) if row else None

    @_guarded
    def unconsumed_decisions(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM decisions WHERE consumed=0 ORDER BY id")]

    @_guarded
    def consume_decision(self, decision_id: int):
        self.db.execute("UPDATE decisions SET consumed=1 WHERE id=?", (decision_id,))
        self.db.commit()

    # -- episodic memories (v0.3) ---------------------------------------
    @_guarded
    def record_memory(self, record: dict) -> int:
        """Persist one run's episodic memory — one record per run.

        Recording a run that already has a record CORRECTS that
        record in place (and stamps ``corrected_at``) instead of
        adding a second, conflicting row: a wrong memory is fixed,
        never duplicated. ``provenance`` defaults to 'first-hand' —
        the record was derived from the run's own recorded facts;
        content relayed from elsewhere must say so ('relayed').
        """
        values = (
            record["item_id"], record.get("title", ""),
            json.dumps(record.get("areas", [])),
            record.get("spec_gist", ""), record.get("harness"),
            record.get("model"), record.get("family"), record.get("verdict"),
            json.dumps(record.get("failure_signatures", [])),
            json.dumps(record.get("critic_blocking", [])),
            record.get("measure_before"), record.get("measure_after"),
            int(record.get("attempts", 0)), record.get("duration_seconds"),
            int(record.get("input_tokens", 0)),
            int(record.get("output_tokens", 0)),
            str(record.get("provenance") or "first-hand"),
        )
        existing = self.db.execute(
            "SELECT id FROM memories WHERE run_id=?",
            (record["run_id"],)).fetchone()
        if existing is not None:
            self.db.execute(
                "UPDATE memories SET item_id=?, title=?, areas=?, "
                "spec_gist=?, harness=?, model=?, family=?, verdict=?, "
                "failure_signatures=?, critic_blocking=?, measure_before=?, "
                "measure_after=?, attempts=?, duration_seconds=?, "
                "input_tokens=?, output_tokens=?, provenance=?, "
                "corrected_at=? WHERE id=?",
                (*values, time.time(), int(existing["id"])),
            )
            self.db.commit()
            return int(existing["id"])
        cur = self.db.execute(
            "INSERT INTO memories(run_id, item_id, title, areas, spec_gist, harness, "
            "model, family, verdict, failure_signatures, critic_blocking, "
            "measure_before, measure_after, attempts, duration_seconds, "
            "input_tokens, output_tokens, provenance, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["run_id"], *values, time.time()),
        )
        self.db.commit()
        return int(cur.lastrowid)

    _MEMORY_CORRECTABLE = ("title", "spec_gist", "verdict",
                           "failure_signatures", "critic_blocking",
                           "provenance")

    @_guarded
    def update_memory(self, memory_id: int, **fields) -> dict | None:
        """Correct a stored memory in place and stamp
        ``corrected_at``. Only the narrative fields are correctable
        (title, spec_gist, verdict, failure_signatures,
        critic_blocking, provenance) — the measured facts of the
        run (tokens, measures, attempts) are the run's record and
        are not rewritten here. Returns the corrected row, or None
        when no such memory exists."""
        unknown = set(fields) - set(self._MEMORY_CORRECTABLE)
        if unknown:
            raise ValueError(
                f"memory fields not correctable: {', '.join(sorted(unknown))}")
        row = self.db.execute(
            "SELECT id FROM memories WHERE id=?", (memory_id,)).fetchone()
        if row is None:
            return None
        sets, params = [], []
        for key, value in fields.items():
            if key in ("failure_signatures", "critic_blocking"):
                value = json.dumps(value)
            sets.append(f"{key}=?")
            params.append(value)
        sets.append("corrected_at=?")
        params.append(time.time())
        params.append(memory_id)
        self.db.execute(
            f"UPDATE memories SET {', '.join(sets)} WHERE id=?", params)
        self.db.commit()
        return self.get_memory(memory_id)

    @staticmethod
    def _memory_row(row) -> dict:
        d = dict(row)
        d["areas"] = json.loads(d["areas"])
        d["failure_signatures"] = json.loads(d["failure_signatures"])
        d["critic_blocking"] = json.loads(d["critic_blocking"])
        return d

    @_guarded
    def list_memories(self, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM memories ORDER BY id DESC"
        rows = (self.db.execute(sql + " LIMIT ?", (limit,)) if limit is not None
                else self.db.execute(sql))
        return [self._memory_row(r) for r in rows]

    @_guarded
    def get_memory(self, memory_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return self._memory_row(row) if row else None

    @_guarded
    def search_memories(self, text: str) -> list[dict]:
        needle = text.lower()
        return [m for m in self.list_memories()
                if needle in m["title"].lower()
                or needle in m["spec_gist"].lower()
                or needle in m["item_id"].lower()
                or any(needle in s.lower() for s in m["failure_signatures"])]

    @_guarded
    def memory_signature_evidence(self, signature: str) -> list[dict]:
        """All memory records that saw this failure signature —
        the evidence base for a rule proposal."""
        return [m for m in self.list_memories()
                if signature in m["failure_signatures"]]

    # -- eval runs (v0.5) ----------------------------------------------
    @_guarded
    def start_eval_run(self, suite_id: str, suite_dir: str, k: int,
                       fingerprint: str) -> int:
        cur = self.db.execute(
            "INSERT INTO eval_runs(suite_id, suite_dir, started_at, k, fingerprint) "
            "VALUES (?,?,?,?,?)",
            (suite_id, suite_dir, time.time(), int(k), fingerprint),
        )
        self.db.commit()
        return int(cur.lastrowid)

    @_guarded
    def record_eval_case_result(self, eval_run_id: int, row: dict) -> int:
        cur = self.db.execute(
            "INSERT INTO eval_case_results(eval_run_id, case_id, title, hard, rep, "
            "expected, outcome, verdict, matched, false_keep, false_reject, "
            "properties_ok, attempts, tokens, tokens_by_stage, cost_usd, "
            "duration_seconds, run_id, state_db, branch, detail) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eval_run_id, row["case_id"], row.get("title", ""),
             1 if row.get("hard") else 0, int(row["rep"]), row["expected"],
             row.get("outcome"), row.get("verdict"),
             1 if row.get("matched") else 0,
             1 if row.get("false_keep") else 0,
             1 if row.get("false_reject") else 0,
             (None if row.get("properties_ok") is None
              else 1 if row["properties_ok"] else 0),
             int(row.get("attempts", 0)), int(row.get("tokens", 0)),
             json.dumps(row.get("tokens_by_stage") or {}),
             row.get("cost_usd"), row.get("duration_seconds"),
             row.get("run_id"), row.get("state_db"), row.get("branch"),
             row.get("detail", "")),
        )
        self.db.commit()
        return int(cur.lastrowid)

    @_guarded
    def finish_eval_run(self, eval_run_id: int, summary: dict):
        self.db.execute(
            "UPDATE eval_runs SET finished_at=?, summary=? WHERE id=?",
            (time.time(), json.dumps(summary), eval_run_id),
        )
        self.db.commit()

    @staticmethod
    def _eval_run_row(row) -> dict:
        d = dict(row)
        d["summary"] = json.loads(d["summary"] or "{}")
        d["is_baseline"] = bool(d["is_baseline"])
        return d

    @_guarded
    def get_eval_run(self, eval_run_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM eval_runs WHERE id=?", (eval_run_id,)).fetchone()
        return self._eval_run_row(row) if row else None

    @_guarded
    def list_eval_runs(self, suite_id: str | None = None) -> list[dict]:
        if suite_id:
            rows = self.db.execute(
                "SELECT * FROM eval_runs WHERE suite_id=? ORDER BY id", (suite_id,))
        else:
            rows = self.db.execute("SELECT * FROM eval_runs ORDER BY id")
        return [self._eval_run_row(r) for r in rows]

    @_guarded
    def latest_eval_run(self, suite_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM eval_runs WHERE suite_id=? ORDER BY id DESC LIMIT 1",
            (suite_id,)).fetchone()
        return self._eval_run_row(row) if row else None

    @_guarded
    def baseline_eval_run(self, suite_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM eval_runs WHERE suite_id=? AND is_baseline=1 "
            "ORDER BY id DESC LIMIT 1", (suite_id,)).fetchone()
        return self._eval_run_row(row) if row else None

    @_guarded
    def set_eval_baseline(self, eval_run_id: int) -> dict:
        """Mark one eval run as its suite's baseline. A suite has at
        most one baseline: marking a new one unmarks the old."""
        row = self.db.execute(
            "SELECT * FROM eval_runs WHERE id=?", (eval_run_id,)).fetchone()
        if row is None:
            raise StoreError(f"no such eval run: {eval_run_id}")
        self.db.execute(
            "UPDATE eval_runs SET is_baseline=0 WHERE suite_id=?",
            (row["suite_id"],))
        self.db.execute(
            "UPDATE eval_runs SET is_baseline=1 WHERE id=?", (eval_run_id,))
        self.db.commit()
        return self.get_eval_run(eval_run_id)

    @_guarded
    def eval_case_results(self, eval_run_id: int) -> list[dict]:
        out = []
        for r in self.db.execute(
                "SELECT * FROM eval_case_results WHERE eval_run_id=? ORDER BY id",
                (eval_run_id,)):
            d = dict(r)
            for key in ("hard", "matched", "false_keep", "false_reject"):
                d[key] = bool(d[key])
            if d["properties_ok"] is not None:
                d["properties_ok"] = bool(d["properties_ok"])
            d["tokens_by_stage"] = json.loads(d.get("tokens_by_stage") or "{}")
            out.append(d)
        return out


def read_item_ids_readonly(path: str | Path) -> set[str]:
    """Item ids registered in an existing state DB, read without
    writing anything: no directory or database created, no schema
    stamped, no WAL side files. Static checks (``osf validate
    --specs``) use this to resolve ``depends_on`` against items
    already registered, and must leave the tree exactly as found —
    opening a Store would create/migrate the database, which a
    read-only validation must never do. A missing file reads as
    no registered items; an existing file that is not a readable
    factory database raises StoreError rather than pretending the
    registry is empty."""
    p = Path(path)
    if not p.is_file():
        return set()
    from urllib.request import pathname2url
    try:
        db = sqlite3.connect(
            "file:" + pathname2url(str(p.resolve())) + "?mode=ro",
            uri=True)
        try:
            rows = db.execute("SELECT id FROM items").fetchall()
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise StoreError(
            f"could not read registered items from {p}: {exc}") from exc
    return {str(row[0]) for row in rows}
