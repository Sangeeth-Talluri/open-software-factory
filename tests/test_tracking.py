"""v0.3: agent tracking stream, heartbeats/staleness, scorecard,
memory brief injection, memory-on-verdict, and human decisions
recorded on the board being honored by run/resume."""

import json
import threading
import time
import urllib.request
from pathlib import Path

import yaml

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, WEAK_TESTS, make_item, spec_text
from opensoftwarefactory import cli as cli_mod
from opensoftwarefactory.cli import main
from opensoftwarefactory.config import FactoryConfig, validate_config
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import Harness, HarnessResult, ScriptedHarness
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.store import Store
from opensoftwarefactory.tracking import (kind_for, recent_runs_view,
                                          run_status, scorecard)

GOOD_WRITES = {"stringtools.py": GOOD_STRINGTOOLS,
               "tests/test_stringtools.py": REAL_TESTS}


class RecordingHarness(Harness):
    """Writes fixed files and remembers every prompt it was given."""

    name = "recording"

    def __init__(self, writes):
        self.writes = writes
        self.prompts: list[str] = []

    def run(self, task):
        self.prompts.append(task.prompt)
        for rel, content in self.writes.items():
            dest = task.workspace / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        return HarnessResult(success=True, summary="recorded writes",
                             changed_files=list(self.writes))


def write_config(tmp_path, repo, *, harness_writes=None) -> Path:
    cfg = {
        "repo": str(repo),
        "workspace_root": str(tmp_path / "ws"),
        "state_db": str(tmp_path / "state.db"),
        "reports_dir": str(tmp_path / "reports"),
        "rules_dir": str(tmp_path / "rules"),
        "models": {
            "build": {"provider": "scripted", "family": "alpha", "responses": []},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": ['{"findings": []}']},
        },
        "harness": {"name": "scripted", "writes": harness_writes or {}},
        "limits": {"max_attempts": 3, "same_failure_limit": 3},
        "human_only": ["deploy", "change-config"],
    }
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


def make_factory_here(repo, tmp_path, *, harness, critic=None, **cfg_kw):
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "ws",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None, human_only=["deploy", "change-config"], **cfg_kw)
    return Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=critic or ScriptedProvider(['{"findings": []}'], family="beta"),
        harness=harness)


# -- tracking kind mapping + stream ------------------------------------

def test_kind_for_mapping():
    assert kind_for("intake", "received") == "run_started"
    assert kind_for("build", "start") == "stage_entered"
    assert kind_for("build", "escalated") == "escalation"
    assert kind_for("intake", "human-only") == "human_stop"
    assert kind_for("checks", "acceptance") == "check_result"
    assert kind_for("verdict", "kept") == "verdict"
    assert kind_for("critic", "review") == "agent_action"
    assert kind_for("workspace", "copy") == "agent_action"


def test_track_stream_records_agent_identity(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    events = factory.store.track_events(outcome.run_id)
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "run_started"
    assert "check_result" in kinds
    assert kinds[-1] == "verdict"
    build = [e for e in events if e["stage"] == "build"]
    assert build and all(e["harness"] == "scripted" for e in build)
    assert build[0]["model"] == "scripted-1" and build[0]["family"] == "alpha"
    critic = [e for e in events if e["stage"] == "critic"]
    assert critic and critic[0]["harness"] == "critic"
    assert critic[0]["family"] == "beta"


def test_heartbeat_row_written_for_run(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES))
    outcome = factory.run_item(make_item())
    hb = factory.store.heartbeat(outcome.run_id)
    assert hb is not None and hb["stage"] == "verdict"


def test_parallel_wave_runs_both_have_track_streams(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES))
    items = [make_item(item_id="para-001", areas=("stringtools.py",)),
             make_item(item_id="para-002", areas=("basics.py",))]
    outcomes = factory.run_items(items)
    assert len(outcomes) == 2
    for outcome in outcomes:
        events = factory.store.track_events(outcome.run_id)
        assert events and events[0]["kind"] == "run_started"


# -- staleness -----------------------------------------------------------

def test_run_status_stale_after_heartbeat_threshold(tmp_path):
    s = Store(tmp_path / "s.db")
    s.upsert_item("i1", "T", "spec.md", ["src/"])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    s.beat_heartbeat(run_id, "build")
    now = time.time()
    assert run_status(s, s.get_run(run_id), stale_after=120, now=now)["status"] == "running"
    s.db.execute("UPDATE run_heartbeats SET ts=? WHERE run_id=?", (now - 1000, run_id))
    s.db.commit()
    view = run_status(s, s.get_run(run_id), stale_after=120, now=now)
    assert view["status"] == "stale" and view["stage"] == "build"
    assert view["last_event_age_seconds"] >= 1000
    s.finish_run(run_id, "kept")
    assert run_status(s, s.get_run(run_id), now=now)["status"] == "kept"
    s.close()


# -- scorecard -------------------------------------------------------------

def _scorecard_store(tmp_path):
    s = Store(tmp_path / "s.db")
    s.upsert_item("i1", "T", "spec.md", ["src/"])
    return s


def test_scorecard_counts_only_recorded_facts(tmp_path):
    s = _scorecard_store(tmp_path)
    r1 = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_track_event(r1, "run_started", "intake", harness="scripted",
                      model="m1", family="alpha")
    s.set_attempts(r1, 2)
    s.record_check(r1, "revert-test", 1, 3, True)
    s.record_usage(r1, "build", "m1", "alpha", 100, 50, 0.25)
    s.finish_run(r1, "kept")
    r2 = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_track_event(r2, "run_started", "intake", harness="scripted",
                      model="m1", family="alpha")
    s.set_attempts(r2, 1)
    s.record_check(r2, "revert-test", 0, 1, False)  # unproven -> a revert kill
    s.finish_run(r2, "rejected")
    cards = scorecard(s)
    assert len(cards) == 1
    c = cards[0]
    assert (c["runs"], c["keeps"], c["rejects"], c["revert_kills"]) == (2, 1, 1, 1)
    assert c["avg_attempts"] == 1.5
    assert c["input_tokens"] == 100 and c["output_tokens"] == 50
    # run 2 recorded no priced usage -> the agent's cost is unknown,
    # never partially summed into a confident-looking number.
    assert c["cost_usd"] is None
    s.close()


def test_scorecard_cost_sums_when_every_call_priced(tmp_path):
    s = _scorecard_store(tmp_path)
    r1 = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_track_event(r1, "run_started", "intake", harness="scripted",
                      model="m1", family="alpha")
    s.record_usage(r1, "build", "m1", "alpha", 10, 5, 0.25)
    s.record_usage(r1, "critic", "m2", "beta", 10, 5, 0.50)
    s.finish_run(r1, "kept")
    c = scorecard(s)[0]
    assert c["cost_usd"] == 0.75
    s.close()


def test_recent_runs_view_agent_filter(tmp_path):
    s = _scorecard_store(tmp_path)
    r1 = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_track_event(r1, "run_started", "intake", harness="scripted",
                      model="m1", family="alpha")
    s.finish_run(r1, "kept")
    r2 = s.start_run("i1", "claude-code", "alpha", "beta")
    s.finish_run(r2, "failed")
    assert len(recent_runs_view(s, agent="m1")) == 1
    assert len(recent_runs_view(s, agent="claude")) == 1
    assert recent_runs_view(s, agent="nope") == []
    all_rows = recent_runs_view(s)
    assert {r["run_id"] for r in all_rows} == {r1, r2}
    # a run from before tracking existed: model honestly unknown
    row2 = [r for r in all_rows if r["run_id"] == r2][0]
    assert row2["model"] is None
    s.close()


# -- memory integration ----------------------------------------------------

def test_memory_written_on_kept_run(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    memories = factory.store.list_memories()
    assert len(memories) == 1
    m = memories[0]
    assert m["verdict"] == "kept" and m["run_id"] == outcome.run_id
    assert m["failure_signatures"] == []
    assert m["measure_before"] == 3.0 and m["measure_after"] == 3.0
    assert m["harness"] == "scripted" and m["family"] == "alpha"


COSMETIC_STRINGTOOLS = '''\
import re


def slugify(text):
    # BUG (unchanged): does not lowercase, does not strip punctuation.
    return re.sub(r"\\s+", "-", text.strip())


def slugify_v2_placeholder(text):
    return slugify(text)
'''


def test_memory_written_on_rejected_run_with_signatures(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path, harness=ScriptedHarness(
        {"stringtools.py": COSMETIC_STRINGTOOLS,
         "tests/test_stringtools.py": WEAK_TESTS}))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "rejected"  # revert test kills it
    m = factory.store.list_memories()[0]
    assert m["verdict"] == "rejected"
    assert any(sig.startswith("check:revert-test:") for sig in m["failure_signatures"])


def test_memory_records_critic_blocking_findings(repo, tmp_path):
    critic = ScriptedProvider(
        ['{"findings": [{"severity": "blocking", "message": "drops punctuation handling"}]}'],
        family="beta")
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES),
                                critic=critic)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "rejected"
    m = factory.store.list_memories()[0]
    assert m["critic_blocking"] == ["drops punctuation handling"]


def test_memory_brief_injected_into_build_and_critic(repo, tmp_path):
    critic = ScriptedProvider(['{"findings": []}'], family="beta")
    harness_a = RecordingHarness(GOOD_WRITES)
    fa = make_factory_here(repo, tmp_path, harness=harness_a, critic=critic)
    out_a = fa.run_item(make_item())
    assert out_a.verdict == "kept"

    harness_c = RecordingHarness(GOOD_WRITES)
    fc = make_factory_here(repo, tmp_path, harness=harness_c, critic=critic)
    item_c = make_item(item_id="slugify-002", title="Fix slugify for URLs")
    out_c = fc.run_item(item_c)
    assert out_c.verdict == "kept"
    assert "Memory brief" in harness_c.prompts[0]
    assert "[mem 1]" in harness_c.prompts[0]
    injected = [e for e in fc.store.run_events(out_c.run_id)
                if e["stage"] == "memory" and e["kind"] == "injected"]
    assert injected and injected[0]["detail"]["memory_ids"] == [1]
    assert any("Memory brief" in msg.content
               for call in critic.calls for msg in call)


def test_memory_disabled_records_nothing(repo, tmp_path):
    factory = make_factory_here(repo, tmp_path,
                                harness=ScriptedHarness(GOOD_WRITES),
                                memory_enabled=False)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert factory.store.list_memories() == []


# -- store regression: composed guarded queries ------------------------------

def test_store_search_and_evidence_queries(tmp_path):
    s = Store(tmp_path / "s.db")
    s.record_memory({"run_id": 1, "item_id": "slugify-001", "title": "Fix slugify",
                     "failure_signatures": ["check:acceptance:exit code 1"]})
    assert s.search_memories("slugify")
    assert s.memory_signature_evidence("check:acceptance:exit code 1")
    s.close()


# -- config validation for the new sections -----------------------------------

def _valid_raw():
    return {"models": {
        "build": {"provider": "scripted", "family": "alpha"},
        "critic": {"provider": "scripted", "family": "beta"}}}


def test_config_validation_tracking_and_memory_sections():
    raw = _valid_raw()
    raw["tracking"] = {"stale_after_seconds": -5}
    problems = validate_config(raw)
    assert any("tracking.stale_after_seconds" in p for p in problems)
    raw = _valid_raw()
    raw["memory"] = {"proposal_threshold": 0}
    assert any("memory.proposal_threshold" in p for p in validate_config(raw))
    raw = _valid_raw()
    raw["memory"] = {"enabled": "yes"}
    assert any("memory.enabled" in p for p in validate_config(raw))


def test_config_validation_accepts_valid_tracking_and_memory():
    raw = _valid_raw()
    raw["tracking"] = {"stale_after_seconds": 60, "heartbeat_seconds": 5}
    raw["memory"] = {"enabled": True, "brief_max_chars": 500, "proposal_threshold": 2}
    assert validate_config(raw) == []


# -- CLI: track + memory -------------------------------------------------------

def _cli_kept_run(repo, tmp_path):
    cfg = write_config(tmp_path, repo, harness_writes=GOOD_WRITES)
    spec = tmp_path / "slugify.md"
    spec.write_text(spec_text(), encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(spec)]) == 0
    assert main(["-c", str(cfg), "run"]) == 0
    return cfg


def test_cli_track_table_timeline_scorecard_and_json(repo, tmp_path, capsys):
    cfg = _cli_kept_run(repo, tmp_path)
    capsys.readouterr()
    assert main(["-c", str(cfg), "track"]) == 0
    out = capsys.readouterr().out
    assert "slugify-001" in out and "kept" in out
    assert main(["-c", str(cfg), "track", "1"]) == 0
    out = capsys.readouterr().out
    assert "run_started" in out and "verdict" in out
    assert main(["-c", str(cfg), "track", "--scorecard"]) == 0
    out = capsys.readouterr().out
    assert "scorecard" in out and "rev-kills" in out
    assert main(["-c", str(cfg), "track", "--export", "json"]) == 0
    dump = json.loads(capsys.readouterr().out)
    assert dump["runs"] and dump["runs"][0]["item_id"] == "slugify-001"
    assert main(["-c", str(cfg), "track", "99"]) == 1


def test_cli_memory_commands(repo, tmp_path, capsys):
    cfg = _cli_kept_run(repo, tmp_path)
    capsys.readouterr()
    assert main(["-c", str(cfg), "memory", "list"]) == 0
    assert "slugify-001" in capsys.readouterr().out
    assert main(["-c", str(cfg), "memory", "digest"]) == 0
    assert "memories: 1" in capsys.readouterr().out
    assert main(["-c", str(cfg), "memory", "show", "1"]) == 0
    out = capsys.readouterr().out
    assert "verdict: kept" in out
    assert main(["-c", str(cfg), "memory", "search", "slugify"]) == 0
    assert "mem 1" in capsys.readouterr().out
    assert main(["-c", str(cfg), "memory", "show", "99"]) == 1


# -- decisions: board POST -> resume honors -------------------------------------

def _board_post_decision(db_path, run_id, decision):
    from opensoftwarefactory.board import make_board_server
    server = make_board_server(db_path, port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/decide",
            data=json.dumps({"run_id": run_id, "decision": decision}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    finally:
        server.shutdown()
        server.server_close()


def _cli_needs_human(repo, tmp_path):
    cfg = write_config(tmp_path, repo, harness_writes=GOOD_WRITES)
    spec = tmp_path / "slugify.md"
    spec.write_text(spec_text(human_only=("deploy",)), encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(spec)]) == 0
    assert main(["-c", str(cfg), "run"]) == 1  # needs-human is a non-kept verdict
    return cfg


def test_board_approve_then_resume_runs_item(repo, tmp_path, capsys):
    cfg = _cli_needs_human(repo, tmp_path)
    capsys.readouterr()
    status, row = _board_post_decision(tmp_path / "state.db", 1, "approve")
    assert status == 200 and row["decision"] == "approve"
    assert main(["-c", str(cfg), "resume"]) == 0
    out = capsys.readouterr().out
    assert "APPROVE" in out and "kept" in out
    store = Store(tmp_path / "state.db")
    assert store.get_item("slugify-001")["status"] == "kept"
    assert store.unconsumed_decisions() == []
    store.close()


def test_board_reject_then_resume_closes_item(repo, tmp_path, capsys):
    cfg = _cli_needs_human(repo, tmp_path)
    capsys.readouterr()
    status, row = _board_post_decision(tmp_path / "state.db", 1, "reject")
    assert status == 200 and row["decision"] == "reject"
    assert main(["-c", str(cfg), "resume"]) == 0
    out = capsys.readouterr().out
    assert "REJECT" in out
    store = Store(tmp_path / "state.db")
    assert store.get_item("slugify-001")["status"] == "rejected-by-human"
    assert len(store.list_runs()) == 1  # closed without a new run
    store.close()


def test_apply_decisions_ignores_items_not_in_batch(tmp_path):
    s = Store(tmp_path / "s.db")
    s.upsert_item("x", "X", "x.md", ["src/"])
    run_id = s.start_run("x", "scripted", "alpha", "beta")
    s.record_decision(run_id, "x", "approve", "human-via-board")
    item_y = make_item(item_id="y")
    remaining, approved = cli_mod._apply_decisions(s, [item_y])
    assert remaining == [item_y] and approved == set()
    assert len(s.unconsumed_decisions()) == 1  # x's decision untouched
    s.close()
