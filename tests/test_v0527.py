"""v0.5.27: every eval rate publishes its denominator.

A bare percentage hides whether it stands on 1 rep or 100.
The scorecard totals now carry numerator, denominator, counting
method, and caveat for each rate (resolved, pass^k, worst case,
revert-kill precision), the human render shows the counts beside
each rate and each per-case score, a missing denominator renders
as n/a rather than a number, and scorecards recorded before the
counts existed still render with counts derived from their own
case rows. Money stays unpriced when unpriced — counts change
nothing about cost.
"""

from opensoftwarefactory import __version__
from opensoftwarefactory.evals import render_scorecard, scorecard_from_rows


def _row(case_id, matched, expected="keep", cost=0.01):
    return {
        "case_id": case_id, "title": case_id, "hard": False,
        "expected": expected,
        "outcome": expected if matched else "failed",
        "verdict": "kept" if matched else "failed",
        "matched": matched,
        "false_keep": False, "false_reject": False,
        "properties_ok": True if matched else None,
        "attempts": 1, "tokens": 100, "cost_usd": cost,
        "tokens_by_stage": {"build": 100},
        "duration_seconds": 1.0,
    }


def _card(rows, k=2):
    return scorecard_from_rows(
        suite_id="s", eval_run_id=1, k=k, fingerprint="fp",
        scripted=True, rows=rows)


def test_version_is_0527():
    assert __version__ == "0.5.28"


def test_totals_carry_counts_method_and_caveat():
    card = _card([
        _row("a", True), _row("a", True),
        _row("b", True), _row("b", False),
        _row("c", True, expected="reject-revert"),
        _row("c", False, expected="reject-revert"),
    ])
    t = card["totals"]
    assert (t["resolved"], t["runs"]) == (4, 6)
    assert (t["pass_k_cases"], t["pass_k_total_cases"]) == (1, 3)
    assert t["worst_case_ids"] == ["b", "c"]
    assert (t["worst_case_resolved"], t["worst_case_reps"]) == (1, 2)
    assert (t["revert_kill_resolved"], t["revert_kill_total"]) == (1, 2)
    counting = t["rate_counting"]
    assert "matched reps / all recorded reps" in counting["resolved_rate"]
    assert "reject-revert" in counting["revert_kill_precision"]
    assert "large steps" in counting["caveat"]


def test_render_shows_counts_beside_every_rate():
    card = _card([
        _row("a", True), _row("a", True),
        _row("b", True), _row("b", False),
        _row("c", True, expected="reject-revert"),
        _row("c", True, expected="reject-revert"),
    ])
    text = render_scorecard(card)
    assert "resolved: 5/6 reps (83%)" in text
    assert "pass^2: 67% (2/3 cases resolved on every rep)" in text
    assert "worst case score: 50% (b: 1/2 reps)" in text
    assert "revert-kill precision: 100% (2/2 reject-revert reps matched)" in text
    assert "numerator/denominator shown" in text
    assert "50% (1/2)" in text  # per-case score carries its counts


def test_no_reject_revert_reps_is_na_not_a_number():
    card = _card([_row("a", True), _row("a", True)])
    assert card["totals"]["revert_kill_total"] == 0
    assert card["totals"]["revert_kill_precision"] is None
    text = render_scorecard(card)
    assert "revert-kill precision: n/a (0 reject-revert reps" in text


def test_pass_k_counts_are_none_at_k1_but_denominator_known():
    card = _card([_row("a", True)], k=1)
    t = card["totals"]
    assert t["pass_k"] is None and t["pass_k_cases"] is None
    assert t["pass_k_total_cases"] == 1
    assert "pass^k: n/a at k=1" in render_scorecard(card)


def test_empty_scorecard_names_missing_denominators():
    card = _card([], k=2)
    text = render_scorecard(card)
    assert "worst case score: 0% (no cases recorded" in text
    assert "revert-kill precision: n/a" in text


def test_old_scorecard_without_counts_still_renders_counts():
    card = _card([
        _row("a", True), _row("a", True),
        _row("b", False), _row("b", False),
    ])
    for key in ("pass_k_cases", "pass_k_total_cases", "worst_case_ids",
                "worst_case_resolved", "worst_case_reps",
                "revert_kill_resolved", "revert_kill_total",
                "rate_counting"):
        card["totals"].pop(key)
    text = render_scorecard(card)
    assert "pass^2: 50% (1/2 cases resolved on every rep)" in text
    assert "worst case score: 0% (b: 0/2 reps)" in text


def test_counts_do_not_price_unpriced_money():
    card = _card([_row("a", True, cost=None), _row("a", True, cost=None)])
    assert card["totals"]["cost_usd"] is None
    assert "unpriced" in render_scorecard(card)
