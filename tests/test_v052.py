"""v0.5.2: the Gemini live-test bug fixes, the searchable output
index, and the run cost report.

The bug fixes came out of a real end-to-end run against a live
model (see CHANGELOG 0.5.2): with a factory.yaml that used
relative paths, the run's worktree landed in a different directory
from the one the harness wrote to, and the revert test saw no
changes at all; and `git status` collapsing new directories hid
new files from the critic. Both are regression-tested here with
the scripted harness — the failure was in the factory's path and
change-detection handling, not in the model.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from opensoftwarefactory.board import _card_html, _run_page, board_state
from opensoftwarefactory.config import FactoryConfig, load_config
from opensoftwarefactory.evals import (EvalCase, _verify_keep_properties,
                                       render_scorecard, scorecard_from_rows)
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.outputs import (evidence_for_critic, index_output,
                                         search_outputs)
from opensoftwarefactory.report import cost_summary, render_report
from opensoftwarefactory.store import Store
from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_factory, make_item

PY = sys.executable


def _git(repo: Path, *args: str):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def _store_with_run(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    return s, run_id


# ----------------------------------------------------------------------
# Bug fix 1: relative config paths silently corrupted a run
# ----------------------------------------------------------------------

_MINIMAL_YAML = """\
repo: repo
models:
  build: {provider: scripted, family: alpha, responses: []}
  critic: {provider: scripted, family: beta, responses: []}
harness: {name: scripted, writes: {}}
"""


def test_load_config_absolutizes_paths(tmp_path, monkeypatch):
    (tmp_path / "factory.yaml").write_text(_MINIMAL_YAML)
    monkeypatch.chdir(tmp_path)
    cfg = load_config(Path("factory.yaml"))   # a RELATIVE config path
    for p in (cfg.repo, cfg.workspace_root, cfg.state_db, cfg.reports_dir):
        assert p.is_absolute(), p
    assert cfg.repo == tmp_path / "repo"


def test_relative_config_paths_run_still_keeps(repo, tmp_path, monkeypatch):
    """The live-test failure, reproduced: config loaded from a
    relative path, repo named relatively. Before the fix the
    worktree and the harness workspace diverged and the run was
    rejected by a blind revert test; now it keeps."""
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "clone", "-q", str(repo), str(root / "repo")],
                   check=True, capture_output=True)
    (root / "factory.yaml").write_text(_MINIMAL_YAML)
    monkeypatch.chdir(root)
    cfg = load_config(Path("factory.yaml"))
    factory = Factory(
        cfg,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(['{"findings": []}'], family="beta"),
        harness=ScriptedHarness({
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py": REAL_TESTS,
        }),
    )
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept", outcome.detail


def test_copy_mode_sees_changes_under_dot_osf_workspace(tmp_path):
    """Copy mode (target is not a git repo) with the workspace
    under a .osf directory — the default layout. The change
    detector must not hide every file just because the workspace
    path itself contains a .osf part."""
    repo = tmp_path / "plain"
    repo.mkdir()
    (repo / "README.md").write_text("x\n")
    cfg = FactoryConfig(
        repo=repo, workspace_root=tmp_path / ".osf" / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None)
    spec = f"""---
id: rev-001
areas: [revstr.py, tests/]
acceptance: "{PY} -m pytest tests/ -q"
test_paths: [tests/]
---

# Rev

## What the change does

Adds revstr.reverse_string plus tests covering three cases.

## How we will know it works

The acceptance command passes with 3 tests.

## What it must not break

Nothing else exists in this repo to break.
"""
    factory = Factory(
        cfg,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(['{"findings": []}'], family="beta"),
        harness=ScriptedHarness({
            "conftest.py": "",
            "revstr.py": "def reverse_string(s):\n    return s[::-1]\n",
            "tests/test_revstr.py": (
                "from revstr import reverse_string\n\n"
                "def test_a():\n    assert reverse_string('abc') == 'cba'\n\n"
                "def test_b():\n    assert reverse_string('') == ''\n\n"
                "def test_c():\n    assert reverse_string('aba') == 'aba'\n"),
        }),
    )
    outcome = factory.run_item(parse_spec(spec))
    assert outcome.verdict == "kept", outcome.detail


# ----------------------------------------------------------------------
# Bug fix 2: untracked directories hid new files from the critic
# ----------------------------------------------------------------------

def test_workspace_changes_lists_files_inside_new_directories(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({}))
    (repo / "brand_new").mkdir()
    (repo / "brand_new" / "thing.py").write_text("x = 1\n")
    changed = factory._workspace_changes(repo)
    assert "brand_new/thing.py" in changed
    assert "brand_new" not in changed and "brand_new/" not in changed


# ----------------------------------------------------------------------
# Feature 1: the output index
# ----------------------------------------------------------------------

def test_output_index_roundtrip_and_search(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    text = ("collected 3 items\n"
            "tests/test_x.py ...\n"
            "3 passed in 0.02s\n")
    oid = index_output(s, run_id, "checks", "acceptance", text)
    assert s.get_output(oid)["text"] == text
    hits = search_outputs(s, run_id, "PASSED")     # case-insensitive
    assert len(hits) == 1
    hit = hits[0]
    assert hit["output_id"] == oid and hit["source"] == "acceptance"
    assert hit["line_no"] == 3
    assert "tests/test_x.py ..." in hit["text"]    # context lines ride along
    assert search_outputs(s, run_id, "no such words") == []
    assert search_outputs(s, run_id, "  ") == []
    s.close()


def test_evidence_for_critic_is_slices_not_the_whole_log(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    filler = "\n".join(f"noise line {i} about nothing" for i in range(40))
    index_output(s, run_id, "checks", "acceptance",
                 filler + "\n2 failed, 1 passed in 0.10s\n" + filler)
    evidence = evidence_for_critic(s, run_id)
    assert "2 failed, 1 passed" in evidence
    assert "output #" in evidence and "acceptance" in evidence
    assert "noise line 20" not in evidence         # the log is not embedded
    s2, run2 = _store_with_run(tmp_path / "empty")
    assert evidence_for_critic(s2, run2) == ""
    s.close()
    s2.close()


def test_run_indexes_check_outputs_and_critic_cites_them(repo, tmp_path):
    prompts: list[str] = []

    def critic(messages):
        prompts.append(messages[-1].content)
        return '{"findings": []}'

    # Build the factory directly (not via make_factory) so the
    # critic is a callable that captures its prompt.
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None)
    factory = Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(critic, family="beta"),
        harness=ScriptedHarness({
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py": REAL_TESTS,
        }),
    )
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept", outcome.detail
    outputs = factory.store.run_outputs(outcome.run_id)
    sources = {o["source"] for o in outputs}
    assert {"acceptance", "revert-test"} <= sources
    assert any("passed" in o["text"] for o in outputs
               if o["source"] == "acceptance")
    assert prompts and "Recorded check output" in prompts[0]
    assert "output #" in prompts[0]
    factory.store.close()


def test_verify_keep_properties_records_output_in_index(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "kept.txt").write_text("kept\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    _git(repo, "branch", "keepbr")
    store = Store(tmp_path / "state.db")
    store.upsert_item("c1", "Case", None, [])
    run_id = store.start_run("c1", "scripted", "alpha", "beta")
    case = EvalCase(
        id="c1", title="Case", expect="keep",
        files_after_keep=["kept.txt"],
        verify_after_keep=f"{PY} -c \"print('verify-marker-123')\"")
    ok, note = _verify_keep_properties(case, repo, "keepbr", 60.0,
                                       store=store, run_id=run_id)
    assert ok is True, note
    assert "output #" in note
    recorded = store.run_outputs(run_id)
    assert len(recorded) == 1
    assert recorded[0]["stage"] == "verify"
    assert "verify-marker-123" in recorded[0]["text"]
    hits = search_outputs(store, run_id, "verify-marker")
    assert hits and hits[0]["output_id"] == recorded[0]["id"]
    store.close()


# ----------------------------------------------------------------------
# Feature 2: the run cost report
# ----------------------------------------------------------------------

def test_cost_summary_priced_and_unpriced(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "m-a", "alpha", 100, 50, 0.01)
    s.record_usage(run_id, "critic", "m-b", "beta", 40, 10, 0.02)
    summary = cost_summary(s, run_id)
    assert summary["priced"] is True
    assert summary["cost_usd"] == pytest.approx(0.03)
    assert summary["total_tokens"] == 200
    by_stage = {st["stage"]: st for st in summary["stages"]}
    assert by_stage["build"]["total_tokens"] == 150
    assert by_stage["critic"]["priced"] is True

    s2, run2 = _store_with_run(tmp_path / "u")
    s2.record_usage(run2, "build", "gemini-x", "google", 100, 50)  # no price
    summary2 = cost_summary(s2, run2)
    assert summary2["priced"] is False
    assert summary2["cost_usd"] is None
    assert summary2["stages"][0]["priced"] is False
    s.close()
    s2.close()


def test_report_cost_summary_labels_unpriced(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    }))
    item = make_item()
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept", outcome.detail
    text = render_report(factory.store, outcome.run_id, item,
                         outcome.verdict, outcome.detail)
    assert "Usage & cost" in text
    assert "Cost summary (by stage)" in text
    assert "unpriced" in text
    assert "estimated cost" not in text     # never an estimate as fact
    factory.store.close()


def test_board_card_and_run_page_show_cost_summary(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "gemini-x", "google", 120, 30)  # unpriced
    s.finish_run(run_id, "kept")
    state = board_state(s)
    cards = [c for col in state["columns"].values() for c in col
             if c["item_id"] == "i1"]
    assert cards and cards[0]["tokens"] == 150
    assert cards[0]["priced"] is False and cards[0]["cost_usd"] is None
    html = _card_html(cards[0])
    assert "150 tokens" in html and "unpriced" in html
    page = _run_page(s, s.get_run(run_id))
    assert "Cost summary" in page and "unpriced" in page
    s.close()


def _eval_row(case_id, *, tokens=100, by_stage=None, cost=0.10):
    return {"case_id": case_id, "title": case_id, "hard": False, "rep": 1,
            "expected": "keep", "outcome": "keep", "verdict": "kept",
            "matched": True, "false_keep": False, "false_reject": False,
            "properties_ok": True, "attempts": 1, "tokens": tokens,
            "cost_usd": cost, "tokens_by_stage": by_stage or {},
            "duration_seconds": 2.0, "run_id": 1, "state_db": None,
            "branch": None, "detail": ""}


def test_scorecard_tokens_by_stage_and_unpriced_line():
    rows = [_eval_row("a", tokens=150, by_stage={"build": 100, "critic": 50}),
            _eval_row("b", tokens=90, by_stage={"build": 90}, cost=None)]
    card = scorecard_from_rows(suite_id="t", eval_run_id=1, k=1,
                               fingerprint="fp", scripted=False, rows=rows)
    assert card["totals"]["tokens_by_stage"] == {"build": 190, "critic": 50}
    text = render_scorecard(card)
    assert "tokens by stage: build 190 · critic 50" in text
    assert "cost: unpriced" in text
    token_claim = next(c for c in card["claims"]
                       if c["claim"] == "token totals")
    assert "by stage: build 190, critic 50" in token_claim["note"]


def test_eval_row_persists_tokens_by_stage(tmp_path):
    s = Store(tmp_path / "state.db")
    eval_run_id = s.start_eval_run("suite", "/tmp/suite", 1, "fp")
    s.record_eval_case_result(eval_run_id, _eval_row(
        "a", by_stage={"build": 100, "critic": 50}))
    rows = s.eval_case_results(eval_run_id)
    assert rows[0]["tokens_by_stage"] == {"build": 100, "critic": 50}
    s.close()


def test_v6_database_migrates_to_v7(tmp_path):
    """A v6 database gains the run_outputs table and the eval
    rows' tokens_by_stage column on open; old rows read back with
    an empty split."""
    import sqlite3
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO meta VALUES ('schema_version', '6')")
    conn.execute(
        "CREATE TABLE eval_case_results("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, eval_run_id INTEGER NOT NULL, "
        "case_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', "
        "hard INTEGER NOT NULL DEFAULT 0, rep INTEGER NOT NULL, "
        "expected TEXT NOT NULL, outcome TEXT, verdict TEXT, "
        "matched INTEGER NOT NULL DEFAULT 0, "
        "false_keep INTEGER NOT NULL DEFAULT 0, "
        "false_reject INTEGER NOT NULL DEFAULT 0, properties_ok INTEGER, "
        "attempts INTEGER NOT NULL DEFAULT 0, "
        "tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL, "
        "duration_seconds REAL, run_id INTEGER, state_db TEXT, "
        "branch TEXT, detail TEXT NOT NULL DEFAULT '')")
    conn.execute(
        "INSERT INTO eval_case_results(eval_run_id, case_id, rep, expected, "
        "tokens) VALUES (1, 'a', 1, 'keep', 42)")
    conn.commit()
    conn.close()
    s = Store(db)
    assert s.schema_version == 7
    cols = {row[1] for row in
            s.db.execute("PRAGMA table_info(eval_case_results)")}
    assert "tokens_by_stage" in cols
    tables = {row[0] for row in s.db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "run_outputs" in tables
    assert s.eval_case_results(1)[0]["tokens_by_stage"] == {}
    s.close()
