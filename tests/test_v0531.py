"""v0.5.31: scope-locked narrowing record.

Specs declare their touch-areas at the spec gate, but nothing
compared the finished diff against that declared scope, so a
change — or a deletion — outside it left no visible decision
record. The restraint report now takes the declared areas and
names the files changed and deleted outside them, in the
recorded event, the critic prompt, and the run report, labelled
as needing a stated, human-visible reason before merge. It stays
a warning/record, never a blocking gate, and reports recorded
before v0.5.31 (no declared areas) render unchanged.
"""

import sys

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_item
from opensoftwarefactory import __version__
from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.report import render_report
from opensoftwarefactory.restraint import analyze_diff, path_in_areas
from opensoftwarefactory.store import Store

PY = sys.executable


def _diff(path, removed="x = 1", added="x = 2"):
    return (f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n+++ b/{path}\n"
            f"@@ -1 +1 @@\n-{removed}\n+{added}\n")


def _deleted(path):
    return (f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n+++ /dev/null\n"
            f"@@ -1 +0,0 @@\n-line one\n")


def test_version():
    assert __version__ == "0.5.31"


def test_in_scope_diff_has_no_out_of_scope_files():
    r = analyze_diff(_diff("src/a.py") + _diff("tests/test_a.py"),
                     declared_areas=["src/a.py", "tests/"])
    assert r["declared_areas"] == ["src/a.py", "tests/"]
    assert r["out_of_scope_files"] == []
    assert r["out_of_scope_deleted"] == []
    assert "every changed file is inside" in r["scope_note"]
    assert r["verdict"] == "ok"  # verdict semantics unchanged


def test_deleted_file_outside_areas_is_named():
    r = analyze_diff(_diff("src/a.py") + _deleted("src/legacy.py"),
                     declared_areas=["src/a.py"])
    assert r["out_of_scope_files"] == ["src/legacy.py"]
    assert r["out_of_scope_deleted"] == ["src/legacy.py"]
    assert "deleted outside declared scope: src/legacy.py" \
        in r["scope_note"]
    assert "human-visible reason before merge" in r["scope_note"]
    assert "not a gate" in r["scope_note"]


def test_directory_and_glob_areas_contain():
    assert path_in_areas("tests/test_x.py", ["tests/"])
    assert path_in_areas("tests/unit/test_x.py", ["tests"])
    assert path_in_areas("src/a.py", ["src/*.py"])
    # A trailing glob is its directory: anything under it counts.
    assert path_in_areas("src/sub/notes.txt", ["src/*.py"])
    r = analyze_diff(_diff("src/deep/mod.py"),
                     declared_areas=["src/*.py"])
    assert r["out_of_scope_files"] == []


def test_sibling_file_is_not_contained():
    # Containment, not overlap: declaring one file does not
    # declare its neighbours, and a prefix is segment-wise.
    assert not path_in_areas("src/b.py", ["src/a.py"])
    assert not path_in_areas("srcx/a.py", ["src"])
    assert not path_in_areas("src/a.py.bak", ["src/a.py"])
    assert not path_in_areas("src/a.py", [""])
    r = analyze_diff(_diff("src/b.py"), declared_areas=["src/a.py"])
    assert r["out_of_scope_files"] == ["src/b.py"]


def test_no_areas_call_is_unchanged():
    # Old callers / old recorded reports: no scope fields at all,
    # so nothing new renders for them.
    r = analyze_diff(_diff("src/a.py"))
    for field in ("declared_areas", "out_of_scope_files",
                  "out_of_scope_deleted", "scope_note"):
        assert field not in r


def _render(tmp_path, restraint_event):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_event(run_id, "restraint", "report", restraint_event)
    item = WorkItem(id="i1", title="Title", spec_text="spec",
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "kept", "ok")
    s.close()
    return text


def test_report_names_out_of_scope_files(tmp_path):
    event = analyze_diff(
        _diff("src/a.py") + _deleted("src/legacy.py"),
        declared_areas=["src/a.py"])
    text = _render(tmp_path, event)
    assert "Declared scope: src/a.py" in text
    assert "Changed outside declared scope: src/legacy.py" in text
    assert "Deleted outside declared scope: src/legacy.py" in text
    assert "human-visible reason before merge" in text


def test_report_old_event_renders_without_scope(tmp_path):
    text = _render(tmp_path, analyze_diff(_diff("src/a.py")))
    assert "## Change restraint" in text
    assert "declared scope" not in text


def test_factory_records_scope_and_tells_critic(repo, tmp_path):
    seen = {}

    def critic_fn(messages):
        seen["prompt"] = messages[-1].content
        return '{"findings": []}'

    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db",
        reports_dir=tmp_path / "reports", rules_dir=None,
        human_only=["deploy", "change-config"])
    factory = Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(critic_fn, family="beta"),
        harness=ScriptedHarness({
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py": REAL_TESTS,
            # Outside the spec's declared areas.
            "extra.py": "def extra():\n    return 1\n",
        }))
    outcome = factory.run_item(make_item(measure=False))
    # Warning/record only: out-of-scope alone does not block.
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    restraint = [e["detail"] for e in events
                 if e["stage"] == "restraint"][-1]
    assert restraint["declared_areas"] == ["stringtools.py",
                                            "tests/"]
    assert restraint["out_of_scope_files"] == ["extra.py"]
    assert "Declared scope: stringtools.py, tests/" \
        in seen["prompt"]
    assert "Changed outside declared scope: extra.py" \
        in seen["prompt"]
    assert "needs a stated reason" in seen["prompt"]
