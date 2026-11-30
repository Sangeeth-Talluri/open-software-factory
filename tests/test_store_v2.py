"""v0.2 store robustness: WAL mode, schema versioning, usage
accounting, and concurrent access (threads and processes)."""

import sqlite3
import subprocess
import sys
import threading

from opensoftwarefactory.store import SCHEMA_VERSION, Store


def _store_with_run(tmp_path, name="state.db"):
    s = Store(tmp_path / name)
    s.upsert_item("i1", "Title", "spec.md", ["src/"])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    return s, run_id


# -- WAL + schema version ------------------------------------------------

def test_journal_mode_is_wal(tmp_path):
    s = Store(tmp_path / "state.db")
    mode = s.db.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"
    s.close()


def test_schema_version_stamped_in_meta(tmp_path):
    s = Store(tmp_path / "state.db")
    assert SCHEMA_VERSION == 3
    assert s.schema_version == 3
    row = s.db.execute(
        "SELECT value FROM meta WHERE key='schema_version'").fetchone()
    assert row is not None and int(row[0]) == 3
    s.close()


def test_reopen_keeps_version_and_data(tmp_path):
    db = tmp_path / "state.db"
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "build", "done", {"attempt": 1})
    s.close()

    s2 = Store(db)
    assert s2.schema_version == 3
    assert s2.get_item("i1")["title"] == "Title"
    assert [e["stage"] for e in s2.run_events(run_id)] == ["build"]
    s2.close()


# -- usage accounting ------------------------------------------------------

def test_run_usage_returns_rows_in_order(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "m-a", "alpha", 100, 50, 0.01)
    s.record_usage(run_id, "critic", "m-b", "beta", 200, 80)
    s.record_usage(run_id, "build", "m-a", "alpha", 10, 5, 0.001)
    rows = s.run_usage(run_id)
    assert [(r["stage"], r["input_tokens"]) for r in rows] == [
        ("build", 100), ("critic", 200), ("build", 10)]
    assert rows[0]["model"] == "m-a" and rows[1]["family"] == "beta"
    assert rows[1]["cost_usd"] is None
    s.close()


def test_usage_totals_sums_tokens_and_by_stage(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "m-a", "alpha", 100, 50, 0.01)
    s.record_usage(run_id, "critic", "m-b", "beta", 200, 80, 0.02)
    s.record_usage(run_id, "build", "m-a", "alpha", 10, 5, 0.001)
    totals = s.usage_totals(run_id)
    assert totals["input_tokens"] == 310
    assert totals["output_tokens"] == 135
    assert totals["calls"] == 3
    assert totals["cost_usd"] == 0.01 + 0.02 + 0.001
    build = totals["by_stage"]["build"]
    assert build["input_tokens"] == 110 and build["output_tokens"] == 55
    assert build["calls"] == 2 and build["cost_usd"] == 0.01 + 0.001
    critic = totals["by_stage"]["critic"]
    assert critic["calls"] == 1 and critic["cost_usd"] == 0.02
    s.close()


def test_usage_totals_cost_none_when_any_cost_unknown(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "m-a", "alpha", 100, 50, 0.01)
    s.record_usage(run_id, "build", "m-a", "alpha", 10, 5)  # cost unknown
    totals = s.usage_totals(run_id)
    assert totals["cost_usd"] is None
    assert totals["by_stage"]["build"]["cost_usd"] is None
    assert totals["input_tokens"] == 110 and totals["calls"] == 2
    s.close()


def test_usage_totals_empty_run_has_unknown_cost(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    totals = s.usage_totals(run_id)
    assert totals["input_tokens"] == 0 and totals["output_tokens"] == 0
    assert totals["calls"] == 0 and totals["cost_usd"] is None
    assert totals["by_stage"] == {}
    s.close()


# -- concurrency -----------------------------------------------------------

def test_concurrent_threads_share_one_store(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    errors = []

    def worker():
        try:
            for i in range(25):
                s.log_event(run_id, "build", "tick", {"i": i})
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(s.run_events(run_id)) == 200
    s.close()


_WRITER = (
    "import sys\n"
    "from opensoftwarefactory.store import Store\n"
    "s = Store(sys.argv[1])\n"
    "for i in range(25):\n"
    "    s.log_event(int(sys.argv[2]), 'build', 'tick', {'i': i})\n"
    "s.close()\n"
)


def test_concurrent_processes_share_one_db(tmp_path):
    db = tmp_path / "state.db"
    s, run_id = _store_with_run(tmp_path)
    s.close()

    procs = [subprocess.Popen([sys.executable, "-c", _WRITER, str(db), str(run_id)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for _ in range(2)]
    results = [p.communicate() for p in procs]
    assert [p.returncode for p in procs] == [0, 0], [err for _, err in results]

    s2 = Store(db)
    assert len(s2.run_events(run_id)) == 50
    s2.close()
    conn = sqlite3.connect(str(db))
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


_CRASHER = (
    "import os, sys\n"
    "from opensoftwarefactory.store import Store\n"
    "s = Store(sys.argv[1])\n"
    "s.start_run('i1', 'scripted', 'a', 'b')\n"
    "os._exit(1)\n"
)


def test_crash_then_clean_resume(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    s.upsert_item("i1", "Title", None, [])
    s.close()

    proc = subprocess.run([sys.executable, "-c", _CRASHER, str(db)],
                          capture_output=True, text=True)
    assert proc.returncode == 1

    s2 = Store(db)
    crashed = s2.interrupted_runs()
    assert len(crashed) == 1 and crashed[0]["item_id"] == "i1"
    s2.mark_interrupted(crashed[0]["id"])
    assert s2.interrupted_runs() == []
    assert s2.get_run(crashed[0]["id"])["state"] == "interrupted"
    new_run = s2.start_run("i1", "scripted", "a", "b")
    assert new_run != crashed[0]["id"]
    assert [r["id"] for r in s2.interrupted_runs()] == [new_run]
    s2.close()
