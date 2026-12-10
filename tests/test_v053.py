"""v0.5.3: human-attention cost in the run report.

Efficiency is accepted work per unit of scarce resource — tokens
and human attention both. The report already priced tokens; now
it also counts, from recorded events only, how many times a run
needed a human or used a recorded human decision. Zero is
reported too: "0 human touches" is information.
"""

from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.report import attention_summary, render_report
from opensoftwarefactory.store import Store
from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_factory, make_item


def _store_with_run(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    return s, run_id


def test_attention_summary_zero_touch_run(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "intake", "received", {"title": "Title"})
    s.log_event(run_id, "build", "done", {"attempt": 1})
    s.log_event(run_id, "verdict", "kept", {"detail": "ok"})
    summary = attention_summary(s, run_id)
    assert summary["total"] == 0
    assert summary["counts"] == {
        "human-only": 0,
        "human-only-requested": 0,
        "human-approved": 0,
        "human-approved-override": 0,
        "budget-exceeded": 0,
        "needs-human-verdict": 0,
    }
    s.close()


def test_attention_summary_counts_human_only_and_budget(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "intake", "human-only", {"actions": ["deploy"]})
    s.log_event(run_id, "budget", "exceeded", {"detail": "over ceiling"})
    summary = attention_summary(s, run_id)
    assert summary["counts"]["human-only"] == 1
    assert summary["counts"]["budget-exceeded"] == 1
    assert summary["total"] == 2
    s.close()


def test_attention_summary_counts_approvals(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "intake", "human-approved", {"actions": ["deploy"]})
    s.log_event(run_id, "build", "human-approved-override",
                {"actions": ["deploy"]})
    summary = attention_summary(s, run_id)
    assert summary["counts"]["human-approved"] == 1
    assert summary["counts"]["human-approved-override"] == 1
    assert summary["total"] == 2
    s.close()


def test_needs_human_verdict_not_counted_twice(tmp_path):
    """The stop and the verdict it caused are one time a human was
    needed, not two — but the verdict counts on its own when no
    stop event explains it."""
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "build", "human-only-requested",
                {"actions": ["deploy"]})
    s.log_event(run_id, "verdict", "needs-human", {"detail": "deploy"})
    summary = attention_summary(s, run_id)
    assert summary["counts"]["human-only-requested"] == 1
    assert summary["counts"]["needs-human-verdict"] == 1
    assert summary["total"] == 1

    s2, run2 = _store_with_run(tmp_path / "verdict-only")
    s2.log_event(run2, "verdict", "needs-human", {"detail": "?"})
    summary2 = attention_summary(s2, run2)
    assert summary2["counts"]["needs-human-verdict"] == 1
    assert summary2["total"] == 1
    s.close()
    s2.close()


def test_report_renders_human_attention_zero(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    }))
    item = make_item()
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept", outcome.detail
    text = render_report(factory.store, outcome.run_id, item,
                         outcome.verdict, outcome.detail)
    assert "## Human attention" in text
    assert "0 human touches" in text
    factory.store.close()


def test_report_renders_human_attention_breakdown(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.log_event(run_id, "intake", "human-only", {"actions": ["deploy"]})
    s.log_event(run_id, "budget", "exceeded", {"detail": "over ceiling"})
    s.log_event(run_id, "verdict", "needs-human", {"detail": "deploy"})
    item = make_item(item_id="i1", title="Title")
    text = render_report(s, run_id, item, "needs-human", "deploy")
    assert "## Human attention" in text
    assert "2 human touches" in text
    assert "human-only: 1" in text
    assert "budget-exceeded: 1" in text
    assert "not counted twice" in text
    s.close()
