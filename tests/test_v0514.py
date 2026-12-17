"""v0.5.14: stop-permanence classification.

Every terminal verdict records a ``stop_kind``: ``none`` for kept,
``retryable`` when a corrected or later attempt may proceed
(circuit breaker, failed check, quota/model error), ``permanent``
when a human must act first (human-only gate, human proof,
explicit human stop, budget ceiling). Missing or unknown evidence
is permanent — never silently retryable — and an automatic
requeue path refuses a permanent stop.
"""

import sqlite3

import pytest

from opensoftwarefactory.board import board_state
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.report import render_report
from opensoftwarefactory.stops import (classify_stop,
                                       has_permanent_stop_evidence,
                                       may_auto_requeue)
from opensoftwarefactory.store import Store
from conftest import (GOOD_STRINGTOOLS, PY, REAL_TESTS, make_factory,
                      make_item, spec_text)


# ------------------------------------------------------------------
# Classification, verdict by verdict
# ------------------------------------------------------------------

@pytest.mark.parametrize("verdict,detail,expected", [
    # Kept: no stop at all.
    ("kept", "all gates passed", "none"),
    # Circuit breaker / check failure / attempt limit: a corrected
    # attempt may proceed.
    ("stopped", "circuit breaker: same failure 3 times in a row",
     "retryable"),
    ("stopped", "circuit breaker: check 'acceptance' failed 3 times "
                "in a row (exit 1)", "retryable"),
    ("stopped", "circuit breaker: proof for criterion 1 ('x') failed "
                "3 times in a row", "retryable"),
    ("stopped", "circuit breaker: fixture check failed 3 times in "
                "a row (diverged)", "retryable"),
    ("failed", "attempt limit reached (3) without passing checks",
     "retryable"),
    ("failed", "dependency 'a' was not kept (verdict: rejected) "
               "— item not run", "retryable"),
    ("failed", "design stage failed: empty design", "retryable"),
    # Quota / model error: a later retry may proceed, even though
    # the quota verdict is needs-human.
    ("needs-human", "model quota/rate limit hit — run held for a "
                    "human: 429 quota exceeded", "retryable"),
    ("failed", "model error: connection reset", "retryable"),
    # Rejected on evidence a corrected attempt can answer.
    ("rejected", "revert test: acceptance check still passes "
                 "without the change", "retryable"),
    ("rejected", "measure 'tests' got worse: 3 -> 2", "retryable"),
    ("rejected", "critic blocking finding(s): unsafe", "retryable"),
    # Human-only gate, human proof, budget ceiling: a human must
    # act first; retrying unchanged must not proceed.
    ("needs-human", "item declares human-only action(s): deploy",
     "permanent"),
    ("needs-human", "agent requested human-only action(s): deploy",
     "permanent"),
    ("needs-human", "criteria awaiting human proof (not "
                    "machine-verified): criterion 1: 'x'", "permanent"),
    ("stopped", "budget exceeded: 5000 tokens used > ceiling of "
                "4000 tokens for this run", "permanent"),
    ("rejected", "rejected-by-human", "permanent"),
])
def test_classify_stop_by_verdict_and_detail(verdict, detail, expected):
    assert classify_stop(verdict, detail) == expected


@pytest.mark.parametrize("verdict,detail", [
    (None, ""),                       # no verdict recorded
    ("", ""),
    ("mystery-verdict", "something happened"),
    ("needs-human", ""),              # no reason recorded
    ("needs-human", "held"),          # unexplained hold
    ("stopped", ""),                  # interrupted, cause unknown
    ("failed", "RuntimeError: boom"),  # unexplained crash
    ("rejected", "nope"),             # unexplained rejection
])
def test_unknown_evidence_is_permanent_never_retryable(verdict, detail):
    assert classify_stop(verdict, detail) == "permanent"
    assert not may_auto_requeue(classify_stop(verdict, detail))


def test_permanent_evidence_wins_over_retryable():
    # A run that both tripped the breaker and hit a human-only
    # gate still waits for the human.
    events = [
        {"stage": "build", "kind": "human-only-requested",
         "detail": {"actions": ["deploy"]}},
    ]
    assert classify_stop(
        "stopped", "circuit breaker: same failure 3 times in a row",
        events) == "permanent"
    assert has_permanent_stop_evidence(events=events)
    assert not has_permanent_stop_evidence(
        "circuit breaker: same failure 3 times in a row")


def test_may_auto_requeue_only_retryable():
    assert may_auto_requeue("retryable")
    assert not may_auto_requeue("permanent")
    assert not may_auto_requeue("none")
    assert not may_auto_requeue(None)


# ------------------------------------------------------------------
# Recorded on the run, surfaced in report / board / status
# ------------------------------------------------------------------

def good_harness():
    return ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    })


def test_kept_run_records_stop_kind_none(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert outcome.stop_kind == "none"
    assert factory.store.get_run(outcome.run_id)["stop_kind"] == "none"
    report = open(outcome.report_path, encoding="utf-8").read()
    assert "**Stop kind:** none" in report


def test_human_only_run_records_permanent(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item(human_only=("deploy",)))
    assert outcome.verdict == "needs-human"
    assert outcome.stop_kind == "permanent"
    assert factory.store.get_run(outcome.run_id)["stop_kind"] == "permanent"
    report = open(outcome.report_path, encoding="utf-8").read()
    assert "**Stop kind:** permanent" in report
    verdict_event = [e for e in factory.store.run_events(outcome.run_id)
                     if e["stage"] == "verdict"][-1]
    assert verdict_event["detail"]["stop_kind"] == "permanent"


def test_circuit_breaker_run_records_retryable(repo, tmp_path):
    # A harness that changes nothing: acceptance keeps failing the
    # same way until the same-failure breaker trips.
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({}))
    outcome = factory.run_item(make_item(max_attempts=5,
                                         same_failure_limit=2))
    assert outcome.verdict == "stopped"
    assert outcome.stop_kind == "retryable"
    assert factory.store.get_run(outcome.run_id)["stop_kind"] == "retryable"
    report = open(outcome.report_path, encoding="utf-8").read()
    assert "**Stop kind:** retryable" in report


def test_human_proof_run_records_permanent(repo, tmp_path):
    text = spec_text().replace(
        "\n---\n",
        '\ncriteria:\n  - text: "page reads clearly"\n'
        '    proof: "manual:open it on a phone and read"\n---\n', 1)
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(parse_spec(text))
    assert outcome.verdict == "needs-human"
    assert outcome.stop_kind == "permanent"


def test_store_finish_run_classifies_conservatively(tmp_path):
    store = Store(tmp_path / "state.db")
    store.upsert_item("a", "A", "specs/a.md", [])
    kept = store.start_run("a", "h", "alpha", "beta")
    store.finish_run(kept, "kept")
    assert store.get_run(kept)["stop_kind"] == "none"
    human = store.start_run("a", "h", "alpha", "beta")
    store.finish_run(human, "needs-human")
    assert store.get_run(human)["stop_kind"] == "permanent"
    dead = store.start_run("a", "h", "alpha", "beta")
    store.mark_interrupted(dead)
    assert store.get_run(dead)["stop_kind"] == "permanent"
    store.close()


def test_board_card_carries_stop_kind(tmp_path):
    store = Store(tmp_path / "state.db")
    store.upsert_item("a", "A", "specs/a.md", [])
    run_id = store.start_run("a", "h", "alpha", "beta")
    store.finish_run(run_id, "stopped", stop_kind="retryable")
    store.upsert_item("b", "B", "specs/b.md", [])
    legacy = store.start_run("b", "h", "alpha", "beta")
    # A pre-v0.5.14 row: verdict recorded, stop_kind NULL. The
    # board classifies it from the recorded events.
    store.log_event(legacy, "verdict", "needs-human",
                    {"detail": "model quota/rate limit hit: 429"})
    store.db.execute(
        "UPDATE runs SET state='finished', verdict='needs-human', "
        "stop_kind=NULL WHERE id=?", (legacy,))
    store.db.commit()
    cards = [c for column in board_state(store)["columns"].values()
             for c in column]
    by_item = {c["item_id"]: c for c in cards}
    assert by_item["a"]["stop_kind"] == "retryable"
    assert by_item["b"]["stop_kind"] == "retryable"
    store.close()


def test_report_classifies_legacy_run(tmp_path):
    store = Store(tmp_path / "state.db")
    item = make_item()
    store.upsert_item(item.id, item.title, item.source_path, item.areas)
    run_id = store.start_run(item.id, "h", "alpha", "beta")
    store.log_event(run_id, "intake", "human-only",
                    {"actions": ["deploy"]})
    text = render_report(store, run_id, item, "needs-human",
                         "item declares human-only action(s): deploy")
    assert "**Stop kind:** permanent" in text
    store.close()


def test_schema_migration_adds_stop_kind(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "item_id TEXT NOT NULL, started_at REAL NOT NULL, "
        "finished_at REAL, state TEXT NOT NULL DEFAULT 'running', "
        "verdict TEXT, harness TEXT, build_family TEXT, "
        "critic_family TEXT, attempts INTEGER NOT NULL DEFAULT 0, "
        "report_path TEXT, dry_run INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "INSERT INTO runs(item_id, started_at, state, verdict) "
        "VALUES ('a', 0, 'finished', 'kept')")
    conn.commit()
    conn.close()
    store = Store(db)
    assert store.schema_version == 8
    run = store.list_runs()[0]
    assert run["stop_kind"] is None  # legacy row, classified on read
    store.close()


# ------------------------------------------------------------------
# Automatic requeue refuses a permanent stop
# ------------------------------------------------------------------

def test_resume_refuses_permanent_stop(tmp_path, monkeypatch, capsys):
    from opensoftwarefactory import cli
    from opensoftwarefactory.config import FactoryConfig

    config = FactoryConfig(repo=tmp_path, workspace_root=tmp_path / "ws",
                           state_db=tmp_path / "state.db",
                           reports_dir=tmp_path / "reports",
                           rules_dir=None)
    store = Store(config.state_db)
    store.upsert_item("a", "A", "specs/a.md", [])
    run_id = store.start_run("a", "h", "alpha", "beta")
    # The run died after recording a human-only stop.
    store.log_event(run_id, "intake", "human-only",
                    {"actions": ["deploy"]})
    store.close()

    monkeypatch.setattr(cli, "load_config", lambda path: config)
    rerun = []
    monkeypatch.setattr(cli, "_run_items",
                        lambda args, ids: rerun.extend(ids) or 0)
    args = type("Args", (), {"config": "factory.yaml"})()
    assert cli.cmd_resume(args) == 0
    assert rerun == []  # never auto-requeued
    assert "permanent stop" in capsys.readouterr().out
