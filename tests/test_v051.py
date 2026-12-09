"""v0.5.1: scan adoptions — prompt audit + plain budget caps,
factory-problem reporting, memory hygiene (provenance, in-place
correction), eval claim labelling, and the frontmatter size cap.
"""

import pytest

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_item
from opensoftwarefactory import evals
from opensoftwarefactory.board import board_state
from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.errors import SpecError
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.memory import digest
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.promptaudit import (audit_shipped_prompts,
                                             audit_text)
from opensoftwarefactory.rules import (MAX_FRONTMATTER_BYTES,
                                       frontmatter_size,
                                       oversized_frontmatter,
                                       rule_file_warnings)
from opensoftwarefactory.store import Store
from opensoftwarefactory.tracking import (KINDS, factory_problems, kind_for,
                                          report_factory_problem)

GOOD_WRITES = {"stringtools.py": GOOD_STRINGTOOLS,
               "tests/test_stringtools.py": REAL_TESTS}


def _store(tmp_path):
    return Store(tmp_path / "state.db")


def _record(s, *, run_id=1, verdict="kept", provenance=None):
    rec = {
        "run_id": run_id, "item_id": "item-x", "title": "Some title",
        "areas": ["src/"], "spec_gist": "some gist", "harness": "scripted",
        "model": "m-a", "family": "alpha", "verdict": verdict,
        "failure_signatures": [], "critic_blocking": [],
        "measure_before": None, "measure_after": None, "attempts": 1,
        "duration_seconds": 1.5, "input_tokens": 10, "output_tokens": 5,
    }
    if provenance is not None:
        rec["provenance"] = provenance
    return s.record_memory(rec)


# -- prompt audit ---------------------------------------------------

def test_audit_flags_each_anti_pattern():
    cases = [
        ("IMPORTANT: finish this now", "booster"),
        ("This is CRITICAL for the release", "booster"),
        ("You MUST respond in JSON", "booster"),
        ("Double-check your work before finishing", "verification-ritual"),
        ("Always delegate every task to a subagent", "mandatory-delegation"),
        ("You have 1200 tokens remaining", "token-countdown"),
        ("You are running out of tokens", "token-countdown"),
    ]
    for text, kind in cases:
        kinds = {f["kind"] for f in audit_text(text)}
        assert kind in kinds, (text, kinds)


def test_audit_leaves_plain_instructions_and_boundaries_alone():
    clean = [
        "Reply with exactly one JSON object, no prose around it.",
        "Never request an action on the human-only list; if the task "
        "seems to require one, reply with a fail action and say which.",
        "Run budget (a hard stop the factory enforces): at most 5000 "
        "tokens for this run.",
        "The critic must run on a different family from the builder.",
    ]
    for text in clean:
        assert audit_text(text) == [], text


def test_shipped_prompt_constants_audit_clean():
    assert audit_shipped_prompts() == []


def test_stage_prompts_audit_clean_and_budget_stated_plainly(repo, tmp_path):
    """A real run's design, build, and critic prompts carry no
    anti-patterns, and the build prompt states the run's budget
    caps plainly (a hard stop, not a countdown)."""
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None, human_only=["deploy"],
        design_required=True, budget_max_tokens=5000)
    build = ScriptedProvider(
        ["Design: add slugify(text) to stringtools.py; cover it in "
         "tests/test_stringtools.py."], family="alpha")
    critic = ScriptedProvider(['{"findings": []}'], family="beta")
    factory = Factory(config, build_provider=build, critic_provider=critic,
                      harness=ScriptedHarness(GOOD_WRITES))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"

    design_prompts = [m.content for call in build.calls for m in call
                      if "design stage" in m.content]
    assert design_prompts, "design stage never ran"
    critic_prompts = [m.content for call in critic.calls for m in call]
    assert critic_prompts, "critic never ran"
    for text in design_prompts + critic_prompts:
        assert audit_text(text) == [], text[:200]

    # The build prompt is what the harness received; rebuild it the
    # way the factory does, with the run budget armed.
    factory._run_budget = {"max_tokens": 5000, "max_cost_usd": None}
    prompt = factory._build_prompt(make_item())
    assert "Run budget (a hard stop the factory enforces)" in prompt
    assert "at most 5000 tokens" in prompt
    assert audit_text(prompt) == []
    factory._run_budget = {"max_tokens": None, "max_cost_usd": None}
    assert "Run budget" not in factory._build_prompt(make_item())
    factory.store.close()


# -- factory-problem reporting ---------------------------------------

def test_report_factory_problem_round_trip(tmp_path):
    s = _store(tmp_path)
    s.upsert_item("item-x", "T", None, [])
    run_id = s.start_run("item-x", "scripted", "alpha", "beta")
    report_factory_problem(s, run_id, "missing_file",
                           "rules file gone: rules/style.md",
                           detail={"path": "rules/style.md"})
    report_factory_problem(s, run_id, "dead_credential",
                           "provider rejected its API key")
    problems = factory_problems(s, run_id)
    assert [p["category"] for p in problems] == [
        "missing_file", "dead_credential"]
    assert problems[0]["summary"] == "rules file gone: rules/style.md"
    assert problems[0]["path"] == "rules/style.md"
    kinds = [ev["kind"] for ev in s.track_events(run_id)]
    assert kinds.count("factory_problem") == 2
    s.close()


def test_report_factory_problem_rejects_unknown_category(tmp_path):
    s = _store(tmp_path)
    with pytest.raises(ValueError):
        report_factory_problem(s, 1, "vibes", "something felt off")
    s.close()


def test_kind_for_maps_factory_problem():
    assert kind_for("factory", "problem") == "factory_problem"
    assert "factory_problem" in KINDS


def test_board_card_counts_factory_problems(tmp_path):
    s = _store(tmp_path)
    s.upsert_item("kept-1", "Kept Item", "specs/kept.md", [])
    run_id = s.start_run("kept-1", "scripted", "alpha", "beta")
    report_factory_problem(s, run_id, "silent_tool_failure",
                           "hook produced no output and no error")
    s.finish_run(run_id, "kept")
    state = board_state(s)
    cards = [c for c in state["columns"]["Kept"]
             if c["item_id"] == "kept-1"]
    assert cards and cards[0]["factory_problems"] == 1
    s.close()


# -- memory hygiene ---------------------------------------------------

def test_record_memory_corrects_in_place_per_run(tmp_path):
    s = _store(tmp_path)
    first = _record(s, run_id=7, verdict="failed")
    assert s.get_memory(first)["corrected_at"] is None
    second = _record(s, run_id=7, verdict="kept")
    assert second == first                      # same row, corrected
    memories = s.list_memories()
    assert len(memories) == 1                   # never duplicated
    assert memories[0]["verdict"] == "kept"
    assert memories[0]["corrected_at"] is not None
    s.close()


def test_memory_provenance_defaults_and_round_trips(tmp_path):
    s = _store(tmp_path)
    a = _record(s, run_id=1)
    b = _record(s, run_id=2, provenance="relayed")
    assert s.get_memory(a)["provenance"] == "first-hand"
    assert s.get_memory(b)["provenance"] == "relayed"
    d = digest(s)
    assert d["by_provenance"] == {"first-hand": 1, "relayed": 1}
    assert d["corrected"] == 0
    s.close()


def test_update_memory_corrects_narrative_only(tmp_path):
    s = _store(tmp_path)
    mem_id = _record(s, run_id=3, verdict="failed")
    fixed = s.update_memory(mem_id, verdict="kept",
                            failure_signatures=["check:x:fixed"])
    assert fixed["verdict"] == "kept"
    assert fixed["failure_signatures"] == ["check:x:fixed"]
    assert fixed["corrected_at"] is not None
    assert len(s.list_memories()) == 1
    assert digest(s)["corrected"] == 1
    with pytest.raises(ValueError):
        s.update_memory(mem_id, input_tokens=999)   # measured fact
    assert s.update_memory(9999, verdict="kept") is None
    s.close()


def test_store_schema_is_v6_with_memory_columns(tmp_path):
    s = _store(tmp_path)
    assert s.schema_version == 6
    cols = {row[1] for row in s.db.execute("PRAGMA table_info(memories)")}
    assert {"provenance", "corrected_at"} <= cols
    s.close()


def test_v5_database_migrates_to_v6(tmp_path):
    """A database written by the previous schema (memories with
    no provenance / corrected_at columns) gains both columns on
    open, and its rows read back with the default provenance."""
    import sqlite3
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO meta VALUES ('schema_version', '5')")
    conn.execute(
        "CREATE TABLE memories(id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, "
        "item_id TEXT NOT NULL, title TEXT, areas TEXT, spec_gist TEXT, "
        "harness TEXT, model TEXT, family TEXT, verdict TEXT, "
        "failure_signatures TEXT, critic_blocking TEXT, measure_before TEXT, "
        "measure_after TEXT, attempts INTEGER NOT NULL DEFAULT 0, "
        "duration_seconds REAL, input_tokens INTEGER NOT NULL DEFAULT 0, "
        "output_tokens INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL)")
    conn.execute(
        "INSERT INTO memories(run_id, item_id, title, areas, spec_gist, "
        "failure_signatures, critic_blocking, created_at) "
        "VALUES (1, 'i1', 'Old', '[]', 'gist', '[]', '[]', 1.0)")
    conn.commit()
    conn.close()
    s = Store(db)
    assert s.schema_version == 6
    memory = s.list_memories()[0]
    assert memory["provenance"] == "first-hand"
    assert memory["corrected_at"] is None
    s.close()


# -- eval claim labelling ----------------------------------------------

def _row(case_id, *, verdict="kept", properties_ok=True, cost=0.10):
    return {"case_id": case_id, "title": case_id, "hard": False, "rep": 1,
            "expected": "keep", "outcome": "keep", "verdict": verdict,
            "matched": True, "false_keep": False, "false_reject": False,
            "properties_ok": properties_ok, "attempts": 1, "tokens": 100,
            "cost_usd": cost, "duration_seconds": 2.0, "run_id": 1,
            "state_db": None, "branch": None, "detail": ""}


def _claims_by_name(card):
    return {c["claim"]: c for c in card["claims"]}


def test_claims_all_complete_when_evidence_is_whole():
    card = evals.scorecard_from_rows(
        suite_id="t", eval_run_id=1, k=1, fingerprint="fp",
        scripted=True, rows=[_row("a"), _row("b")])
    claims = _claims_by_name(card)
    assert claims["verdicts and outcomes"]["basis"] == "read-from-source"
    assert claims["verdicts and outcomes"]["status"] == "complete"
    assert claims["kept-change properties"]["status"] == "complete"
    assert claims["money cost"]["status"] == "complete"
    text = evals.render_scorecard(card)
    assert "claims (basis · status):" in text
    assert "PARTIAL" not in text


def test_claims_partial_when_cost_unknown_or_properties_unverified():
    rows = [_row("a", properties_ok=None, cost=None),
            _row("b", verdict="rejected", properties_ok=None, cost=0.5)]
    card = evals.scorecard_from_rows(
        suite_id="t", eval_run_id=1, k=1, fingerprint="fp",
        scripted=True, rows=rows)
    claims = _claims_by_name(card)
    assert claims["money cost"]["status"] == "partial"
    assert claims["money cost"]["basis"] == "inferred"
    assert claims["kept-change properties"]["status"] == "partial"
    text = evals.render_scorecard(card)
    assert "money cost [inferred · PARTIAL]" in text
    # A partial claim is never rendered as a settled result.
    assert "money cost [inferred · complete]" not in text


def test_claims_partial_when_a_rep_recorded_no_verdict():
    card = evals.scorecard_from_rows(
        suite_id="t", eval_run_id=1, k=1, fingerprint="fp",
        scripted=True, rows=[_row("a", verdict=None)])
    claims = _claims_by_name(card)
    assert claims["verdicts and outcomes"]["status"] == "partial"


# -- frontmatter size cap -----------------------------------------------

def test_frontmatter_size_measures_only_the_block():
    assert frontmatter_size("no frontmatter here") == 0
    small = "---\nid: x\n---\nbody"
    assert 0 < frontmatter_size(small) < 100
    assert not oversized_frontmatter(small)
    big = "---\nnote: " + ("x" * (MAX_FRONTMATTER_BYTES + 10)) + "\n---\nbody"
    assert oversized_frontmatter(big)


def test_parse_spec_refuses_oversized_frontmatter():
    from conftest import spec_text
    lines = spec_text().splitlines()
    close = lines.index("---", 1)          # the closing delimiter
    lines.insert(close, "note: " + "y" * (MAX_FRONTMATTER_BYTES + 100))
    with pytest.raises(SpecError, match="front matter is .* bytes, over the"):
        parse_spec("\n".join(lines))


def test_rule_file_warnings_name_oversized_files(tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "fine.md").write_text("# A rule\n\nBe kind to tests.\n")
    (rules / "fat.md").write_text(
        "---\nnote: " + "z" * (MAX_FRONTMATTER_BYTES + 50) + "\n---\n\nBody.\n")
    warnings = rule_file_warnings(rules)
    assert len(warnings) == 1
    assert "fat.md" in warnings[0] and "loader cap" in warnings[0]
    assert rule_file_warnings(None) == []
    assert rule_file_warnings(tmp_path / "missing") == []


def test_factory_records_rule_warnings_at_intake(repo, tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "fat.md").write_text(
        "---\nnote: " + "z" * (MAX_FRONTMATTER_BYTES + 50) + "\n---\n\nBody.\n")
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=rules, human_only=["deploy"])
    factory = Factory(config,
                      build_provider=ScriptedProvider([], family="alpha"),
                      critic_provider=ScriptedProvider(
                          ['{"findings": []}'], family="beta"),
                      harness=ScriptedHarness(GOOD_WRITES))
    assert len(factory.rule_warnings) == 1
    outcome = factory.run_item(make_item())
    events = factory.store.run_events(outcome.run_id)
    warnings = [e for e in events
                if e["stage"] == "intake" and e["kind"] == "rule-warning"]
    assert len(warnings) == 1
    assert "fat.md" in warnings[0]["detail"]["warning"]
    factory.store.close()
