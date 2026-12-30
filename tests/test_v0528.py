"""v0.5.28: an experiment returns on a review date.

A suite may declare an ``experiment:`` block in suite.yaml — what
varies, the measure it will be judged by, and a review_date. When
that date arrives the record must carry a keep/extend/stop
decision; validation flags a due or overdue review with no
resolving decision, the CLI flags it before a run spends anything,
and every scorecard names it at the top. An experiment never
continues silently past the date set for judging it. Suites with
no experiment block are unchanged.
"""

import datetime

import pytest

from opensoftwarefactory import __version__
from opensoftwarefactory.errors import EvalError
from opensoftwarefactory.evals import (
    experiment_review_problems,
    experiment_review_status,
    load_suite,
    render_scorecard,
    scorecard_from_rows,
)

TODAY = datetime.date(2026, 12, 30)

EXP = {"varies": "critic model A vs B",
       "measure": "resolved rate and false keeps",
       "review_date": "2027-01-15"}


def _suite_dir(tmp_path, suite_yaml):
    root = tmp_path / "suite"
    case = root / "cases" / "only"
    (case / "repo").mkdir(parents=True)
    (case / "case.yaml").write_text("expect: keep\n", encoding="utf-8")
    (case / "spec.md").write_text("# spec\n", encoding="utf-8")
    (root / "suite.yaml").write_text(suite_yaml, encoding="utf-8")
    return root


def _row(matched=True):
    return {
        "case_id": "a", "title": "a", "hard": False, "expected": "keep",
        "outcome": "keep" if matched else "failed",
        "verdict": "kept" if matched else "failed",
        "matched": matched, "false_keep": False, "false_reject": False,
        "properties_ok": True, "attempts": 1, "tokens": 100,
        "cost_usd": 0.01, "tokens_by_stage": {"build": 100},
        "duration_seconds": 1.0,
    }


def _card(experiment):
    return scorecard_from_rows(
        suite_id="s", eval_run_id=1, k=1, fingerprint="fp",
        scripted=True, rows=[_row()], experiment=experiment)


def test_version_is_0528():
    assert __version__ == "0.5.28"


def test_suite_loads_experiment_with_unquoted_yaml_date(tmp_path):
    suite = load_suite(_suite_dir(tmp_path, """\
id: exp-suite
experiment:
  varies: critic model A vs B
  measure: resolved rate and false keeps
  review_date: 2027-01-15
"""))
    # YAML parses the unquoted date into a date object; the record
    # normalizes it to an ISO string so it stays JSON-safe.
    assert suite.experiment == EXP


def test_suite_without_experiment_is_unchanged(tmp_path):
    suite = load_suite(_suite_dir(tmp_path, "id: plain\n"))
    assert suite.experiment is None
    assert experiment_review_problems(suite.experiment, today=TODAY) == []
    assert experiment_review_status(None, today=TODAY) == {"status": "none"}


@pytest.mark.parametrize("block,needle", [
    ("  measure: m\n  review_date: 2027-01-15\n", "'varies' is required"),
    ("  varies: v\n  review_date: 2027-01-15\n", "'measure' is required"),
    ("  varies: v\n  measure: m\n", "'review_date' is required"),
    ("  varies: v\n  measure: m\n  review_date: next Friday\n",
     "'review_date' is required"),
    ("  varies: v\n  measure: m\n  review_date: 2027-01-15\n"
     "  decision: maybe\n", "'decision' must be one of"),
    ("  varies: v\n  measure: m\n  review_date: 2027-01-15\n"
     "  review-date: 2027-02-01\n", "unknown key 'review-date'"),
])
def test_malformed_experiment_block_is_a_suite_error(tmp_path, block, needle):
    with pytest.raises(EvalError) as exc:
        load_suite(_suite_dir(tmp_path, "id: s\nexperiment:\n" + block))
    assert needle in str(exc.value)


def test_status_scheduled_due_overdue():
    assert experiment_review_status(EXP, today=TODAY)["status"] == "scheduled"
    assert experiment_review_status(
        EXP, today=datetime.date(2027, 1, 15))["status"] == "due"
    st = experiment_review_status(EXP, today=datetime.date(2027, 1, 20))
    assert st["status"] == "overdue" and st["days_until_review"] == -5


def test_validation_flags_due_and_overdue_without_decision():
    assert experiment_review_problems(EXP, today=TODAY) == []
    due = experiment_review_problems(EXP, today=datetime.date(2027, 1, 15))
    assert len(due) == 1 and "due today" in due[0]
    assert "keep/extend/stop" in due[0]
    over = experiment_review_problems(EXP, today=datetime.date(2027, 2, 1))
    assert len(over) == 1 and "overdue" in over[0]
    assert "does not continue silently" in over[0]


def test_keep_and_stop_decisions_close_the_review():
    for decision in ("keep", "stop"):
        exp = {**EXP, "decision": decision}
        late = datetime.date(2027, 3, 1)
        assert experiment_review_status(exp, today=late)["status"] == "decided"
        assert experiment_review_problems(exp, today=late) == []


def test_extend_only_counts_with_a_moved_date():
    moved = {**EXP, "decision": "extend", "review_date": "2027-02-15"}
    assert experiment_review_problems(
        moved, today=datetime.date(2027, 1, 20)) == []
    unmoved = {**EXP, "decision": "extend"}
    problems = experiment_review_problems(
        unmoved, today=datetime.date(2027, 1, 20))
    assert len(problems) == 1 and "never moved" in problems[0]


def test_scorecard_carries_record_and_render_names_overdue_review():
    card = _card(EXP)
    assert card["experiment"] == EXP
    assert card["experiment_review"]["review_date"] == "2027-01-15"
    text = render_scorecard(card, today=datetime.date(2027, 1, 20))
    assert "!! EXPERIMENT REVIEW OVERDUE" in text
    assert "critic model A vs B" in text
    assert "5 day(s) ago" in text
    # The flag sits with the false-keep block, before the averages.
    assert text.index("EXPERIMENT REVIEW") < text.index("resolved:")


def test_render_due_scheduled_and_decided():
    due = render_scorecard(_card(EXP), today=datetime.date(2027, 1, 15))
    assert "!! EXPERIMENT REVIEW DUE TODAY" in due
    scheduled = render_scorecard(_card(EXP), today=TODAY)
    assert "experiment review: scheduled" in scheduled
    assert "in 16 day(s)" in scheduled
    decided = render_scorecard(
        _card({**EXP, "decision": "stop",
               "decision_note": "no gain over baseline"}),
        today=datetime.date(2027, 3, 1))
    assert "decision recorded — STOP" in decided
    assert "no gain over baseline" in decided


def test_render_without_experiment_has_no_review_lines():
    text = render_scorecard(_card(None), today=TODAY)
    assert "experiment review" not in text.lower()
    # Scorecards recorded before the record existed render as before.
    old = _card(EXP)
    del old["experiment"], old["experiment_review"]
    assert "experiment review" not in render_scorecard(
        old, today=TODAY).lower()
