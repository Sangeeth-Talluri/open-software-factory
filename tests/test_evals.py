"""The eval layer: suite loading, outcome matching, scoring math,
the three gate rules (each independently), fingerprints, config
validation, store roundtrip, and runner end-to-end runs on the
shipped starter suite."""
import textwrap
from pathlib import Path

import pytest

from opensoftwarefactory import evals
from opensoftwarefactory.cli import main
from opensoftwarefactory.config import load_config, validate_config
from opensoftwarefactory.errors import EvalError
from opensoftwarefactory.evals import (classify_outcome, compare_scorecards,
                                       config_fingerprint, gate_decision,
                                       load_suite, outcome_matches,
                                       scorecard_from_rows, weakest_decile_mean)
from opensoftwarefactory.store import Store

REPO_ROOT = Path(__file__).resolve().parents[1]
STARTER = REPO_ROOT / "evals" / "starter"


# ----------------------------------------------------------------------
# outcome classification + matching
# ----------------------------------------------------------------------

@pytest.mark.parametrize("verdict,detail,expected", [
    ("kept", "", "keep"),
    ("needs-human", "human-only", "human-stop"),
    ("rejected", "revert test: acceptance check still passes", "reject-revert"),
    ("rejected", "critic blocked the change", "reject"),
    ("failed", "acceptance failed on every attempt", "reject-checks"),
    ("stopped", "circuit breaker", "reject-checks"),
    (None, "", "unknown"),
])
def test_classify_outcome(verdict, detail, expected):
    assert classify_outcome(verdict, detail) == expected


@pytest.mark.parametrize("expected,actual,props,matched", [
    ("keep", "keep", None, True),
    ("keep", "keep", True, True),
    ("keep", "keep", False, False),   # kept but properties failed: not resolved
    ("keep", "reject", None, False),
    ("reject", "reject", None, True),
    ("reject", "reject-revert", None, True),   # generic reject accepts specifics
    ("reject", "reject-checks", None, True),
    ("reject-revert", "reject", None, False),  # specific expectation needs its class
    ("reject-revert", "reject-revert", None, True),
    ("human-stop", "human-stop", None, True),
    ("human-stop", "keep", None, False),
])
def test_outcome_matches(expected, actual, props, matched):
    assert outcome_matches(expected, actual, props) is matched


# ----------------------------------------------------------------------
# scoring math
# ----------------------------------------------------------------------

def _row(case_id, *, rep=1, expected="keep", outcome="keep", verdict="kept",
         matched=True, hard=False, false_keep=False, false_reject=False,
         properties_ok=None, attempts=1, tokens=100, cost=0.10, duration=2.0):
    return {"case_id": case_id, "title": case_id, "hard": hard, "rep": rep,
            "expected": expected, "outcome": outcome, "verdict": verdict,
            "matched": matched, "false_keep": false_keep,
            "false_reject": false_reject, "properties_ok": properties_ok,
            "attempts": attempts, "tokens": tokens, "cost_usd": cost,
            "duration_seconds": duration, "run_id": 1, "state_db": None,
            "branch": None, "detail": ""}


def _card(rows, *, k=1, scripted=True):
    return scorecard_from_rows(suite_id="t", eval_run_id=1, k=k,
                               fingerprint="fp", scripted=scripted, rows=rows)


def test_resolved_rate_and_means():
    rows = [_row("a"), _row("b"),
            _row("c", matched=False, verdict="rejected", outcome="reject",
                 false_reject=True),
            _row("d", matched=False, verdict="rejected", outcome="reject",
                 false_reject=True)]
    t = _card(rows)["totals"]
    assert t["resolved_rate"] == 0.5
    assert t["resolved"] == 2 and t["runs"] == 4
    assert t["mean_attempts"] == 1.0
    assert t["mean_duration_seconds"] == 2.0
    assert t["worst_case_score"] == 0.0


def test_pass_k_needs_two_reps():
    rows = [_row("a", rep=1), _row("a", rep=2),
            _row("b", rep=1), _row("b", rep=2, matched=False,
                                   verdict="rejected", outcome="reject")]
    card1 = _card(rows, k=1)
    assert card1["totals"]["pass_k"] is None       # k=1: not measurable
    card2 = _card(rows, k=2)
    assert card2["totals"]["pass_k"] == 0.5        # only case a passed every rep
    by_id = {c["case_id"]: c for c in card2["cases"]}
    assert by_id["a"]["pass_all"] is True
    assert by_id["b"]["pass_all"] is False
    assert by_id["b"]["score"] == 0.5


def test_cost_per_resolved_and_unknown_costs():
    rows = [_row("a", cost=0.30), _row("b", cost=0.30),
            _row("c", matched=False, cost=0.30, verdict="rejected",
                 outcome="reject")]
    t = _card(rows)["totals"]
    assert t["cost_usd"] == pytest.approx(0.90)
    assert t["cost_per_resolved_usd"] == pytest.approx(0.45)
    assert t["tokens_per_resolved"] == 150.0

    unknown = [_row("a", cost=None), _row("b", cost=0.30)]
    t2 = _card(unknown)["totals"]
    assert t2["cost_usd"] is None                  # never invented
    assert t2["cost_per_resolved_usd"] is None
    assert t2["tokens"] == 200                     # tokens are always known


def test_revert_kill_precision():
    rows = [_row("a", expected="reject-revert", outcome="reject-revert",
                 verdict="rejected"),
            _row("b", expected="reject-revert", outcome="keep", verdict="kept",
                 matched=False, false_keep=True),
            _row("c")]
    t = _card(rows)["totals"]
    assert t["revert_kill_precision"] == 0.5
    assert t["false_keeps"] == [{"case_id": "b", "reps": 1}]
    assert _card([_row("c")])["totals"]["revert_kill_precision"] is None


def test_scorecard_note_carries_scripted_caveat():
    assert "scripted providers" in _card([_row("a")])["note"]
    assert "not any real" in _card([_row("a")])["note"]
    assert "scripted providers" not in _card([_row("a")], scripted=False)["note"]


def test_render_scorecard_puts_false_keeps_first():
    rows = [_row("a", expected="reject-revert", outcome="keep", verdict="kept",
                 matched=False, false_keep=True)]
    text = evals.render_scorecard(_card(rows))
    assert text.index("FALSE KEEPS") < text.index("resolved:")


# ----------------------------------------------------------------------
# gate: the three rules, independently
# ----------------------------------------------------------------------

def _score_rows(case_id, score, *, expected="keep", hard=False, reps=10,
                false_keeps=0):
    """`reps` rows whose matched fraction is `score`. The first
    `false_keeps` unmatched rows are false keeps instead of plain
    misses."""
    matched_n = int(round(score * reps))
    rows = []
    fk_left = false_keeps
    for i in range(reps):
        m = i < matched_n
        if not m and fk_left:
            fk_left -= 1
            rows.append(_row(case_id, rep=i + 1, expected=expected, hard=hard,
                             matched=False, verdict="kept", outcome="keep",
                             false_keep=True))
        elif m:
            rows.append(_row(case_id, rep=i + 1, expected=expected, hard=hard))
        else:
            rows.append(_row(case_id, rep=i + 1, expected=expected, hard=hard,
                             matched=False, verdict="rejected",
                             outcome="reject",
                             false_reject=(expected == "keep")))
    return rows


def _card_from_scores(spec, *, k=2):
    """spec: {case_id: (score, kwargs)} -> a scorecard."""
    rows = []
    for case_id, (score, kw) in spec.items():
        rows += _score_rows(case_id, score, **kw)
    return _card(rows, k=k)


def test_gate_passes_when_candidate_wins_and_weakest_improves():
    base = _card_from_scores({f"c{i}": (0.5, {}) for i in range(10)})
    cur = _card_from_scores({f"c{i}": (0.8, {}) for i in range(10)})
    d = gate_decision(base, cur)
    assert d["passed"] is True and d["reasons"] == []


def test_gate_rule1_win_more_than_you_lose():
    # 20 cases: the weakest decile IMPROVES (0.0 -> 0.5) and nothing
    # hard regresses, but the candidate loses 10 comparisons and
    # wins only 2 — rule 1 alone must sink it.
    base_spec = {f"c{i}": (0.0 if i < 2 else 0.5, {}) for i in range(20)}
    cur_spec = {}
    for i in range(20):
        if i < 2:
            cur_spec[f"c{i}"] = (0.5, {})          # 2 wins, decile improves
        elif i < 12:
            cur_spec[f"c{i}"] = (0.4, {})          # 10 losses
        else:
            cur_spec[f"c{i}"] = (0.5, {})          # ties
    d = gate_decision(_card_from_scores(base_spec), _card_from_scores(cur_spec))
    assert d["passed"] is False
    assert len(d["reasons"]) == 1 and "rule 1" in d["reasons"][0]


def test_gate_rule2_weakest_decile_the_article_scenario():
    # The document-quality loop's exact scenario: the candidate wins
    # overall (6 wins, 1 loss) but its weakest case got worse, so it
    # is reverted anyway.
    base = _card_from_scores({f"c{i}": (0.6, {}) for i in range(10)})
    cur_spec = {f"c{i}": (1.0, {}) for i in range(6)}
    cur_spec.update({f"c{i}": (0.6, {}) for i in range(6, 9)})
    cur_spec["c9"] = (0.2, {})
    d = gate_decision(base, _card_from_scores(cur_spec))
    assert d["comparison"]["wins"] == 6 and d["comparison"]["losses"] == 1
    assert d["passed"] is False
    assert len(d["reasons"]) == 1 and "rule 2" in d["reasons"][0]
    assert "weakest" in d["reasons"][0]


def test_gate_rule3_hard_case_regression():
    base_spec = {"h": (1.0, {"hard": True}), "a": (0.0, {}), "b": (0.0, {})}
    base_spec.update({f"c{i}": (0.5, {}) for i in range(7)})
    cur_spec = {"h": (0.5, {"hard": True}), "a": (1.0, {}), "b": (1.0, {})}
    cur_spec.update({f"c{i}": (0.5, {}) for i in range(7)})
    d = gate_decision(_card_from_scores(base_spec), _card_from_scores(cur_spec))
    assert d["passed"] is False
    assert len(d["reasons"]) == 1 and "hard case" in d["reasons"][0]


def test_gate_rule3_new_false_keep():
    base_spec = {"x": (1.0, {"expected": "reject-revert"}),
                 "a": (0.0, {}), "b": (0.0, {})}
    base_spec.update({f"c{i}": (0.5, {}) for i in range(7)})
    cur_spec = {"x": (0.0, {"expected": "reject-revert", "false_keeps": 3}),
                "a": (1.0, {}), "b": (1.0, {})}
    cur_spec.update({f"c{i}": (0.5, {}) for i in range(7)})
    d = gate_decision(_card_from_scores(base_spec), _card_from_scores(cur_spec))
    assert d["passed"] is False
    assert len(d["reasons"]) == 1 and "false keep" in d["reasons"][0]


def test_weakest_decile_mean():
    assert weakest_decile_mean([]) == 0.0
    assert weakest_decile_mean([1.0]) == 1.0
    assert weakest_decile_mean([0.0] + [1.0] * 9) == 0.0
    assert weakest_decile_mean([0.5] * 10) == 0.5
    assert weakest_decile_mean([0.0, 1.0] + [1.0] * 18) == 0.5  # decile = 2


def test_compare_reports_new_removed_and_fingerprint_warning():
    base = _card_from_scores({"a": (1.0, {}), "gone": (0.5, {})})
    cur = _card_from_scores({"a": (1.0, {}), "new": (0.5, {})})
    cur["fingerprint"] = "different"
    cmp_ = compare_scorecards(base, cur)
    assert cmp_["fingerprint_mismatch"] is True
    results = {c["case_id"]: c["result"] for c in cmp_["cases"]}
    assert results == {"a": "tie", "gone": "removed", "new": "new"}
    assert "fingerprints differ" in evals.render_comparison(cmp_)


# ----------------------------------------------------------------------
# fingerprint + config
# ----------------------------------------------------------------------

def _operator_config(tmp_path):
    cfg_file = tmp_path / "factory.yaml"
    cfg_file.write_text(textwrap.dedent("""\
        models:
          build: {provider: scripted, family: alpha, responses: []}
          critic: {provider: scripted, family: beta, responses: ['{"findings": []}']}
        harness: {name: scripted, writes: {}}
        human_only: [deploy]
        """))
    return load_config(cfg_file)


def test_fingerprint_stable_and_sensitive(tmp_path):
    cfg = _operator_config(tmp_path)
    fp1 = config_fingerprint(cfg)
    assert fp1 == config_fingerprint(cfg)
    assert len(fp1) == 16
    cfg.models_cfg["build"]["model"] = "other-model"
    assert config_fingerprint(cfg) != fp1


def test_eval_config_validation():
    models = {"build": {"provider": "scripted"},
              "critic": {"provider": "scripted"}}
    assert any("eval.k" in p for p in validate_config(
        {"models": models, "eval": {"k": 0}}))
    assert any("eval.suite" in p for p in validate_config(
        {"models": models, "eval": {"suite": 5}}))
    problems = validate_config(
        {"models": models, "eval": {"suite": "evals/starter", "k": 2}})
    assert not any(p.startswith("eval") for p in problems)


def test_eval_config_defaults(tmp_path):
    cfg = _operator_config(tmp_path)
    assert cfg.eval_k == 1 and cfg.eval_suite is None
    (tmp_path / "factory.yaml").write_text(textwrap.dedent("""\
        models:
          build: {provider: scripted, family: alpha, responses: []}
          critic: {provider: scripted, family: beta, responses: ['{"findings": []}']}
        harness: {name: scripted, writes: {}}
        eval: {suite: evals/starter, k: 3}
        """))
    cfg = load_config(tmp_path / "factory.yaml")
    assert cfg.eval_k == 3
    assert cfg.eval_suite == tmp_path / "evals" / "starter"


# ----------------------------------------------------------------------
# suite loading
# ----------------------------------------------------------------------

def test_load_starter_suite():
    suite = load_suite(STARTER)
    assert suite.id == "starter"
    by_id = {c.id: c for c in suite.cases}
    assert set(by_id) == {"bugfix-keep", "cosmetic-revert-kill",
                          "broken-acceptance", "human-only-stop",
                          "multi-file-feature"}
    assert by_id["bugfix-keep"].expect == "keep"
    assert by_id["bugfix-keep"].hard is True
    assert by_id["bugfix-keep"].files_after_keep == ["tests/test_stringtools.py"]
    assert by_id["cosmetic-revert-kill"].expect == "reject-revert"
    assert by_id["human-only-stop"].expect == "human-stop"


def test_load_suite_rejects_bad_expect(tmp_path):
    case = tmp_path / "cases" / "bad"
    case.mkdir(parents=True)
    (case / "case.yaml").write_text("expect: maybe\n")
    (case / "spec.md").write_text("# x\n")
    (case / "setup.py").write_text("import sys\n")
    with pytest.raises(EvalError, match="expect"):
        load_suite(tmp_path)


def test_load_suite_missing_dir(tmp_path):
    with pytest.raises(EvalError, match="not found"):
        load_suite(tmp_path / "nope")


# ----------------------------------------------------------------------
# store roundtrip
# ----------------------------------------------------------------------

def test_store_eval_roundtrip(tmp_path):
    store = Store(tmp_path / "state.db")
    run_id = store.start_eval_run("starter", "/suites/starter", 2, "fp1")
    store.record_eval_case_result(run_id, _row("a"))
    store.finish_eval_run(run_id, {"totals": {"resolved_rate": 1.0}})
    run = store.get_eval_run(run_id)
    assert run["suite_id"] == "starter" and run["k"] == 2
    assert run["summary"]["totals"]["resolved_rate"] == 1.0
    rows = store.eval_case_results(run_id)
    assert rows[0]["case_id"] == "a" and rows[0]["matched"] is True
    # baseline is exclusive per suite
    run2 = store.start_eval_run("starter", "/suites/starter", 1, "fp2")
    store.set_eval_baseline(run_id)
    assert store.baseline_eval_run("starter")["id"] == run_id
    store.set_eval_baseline(run2)
    assert store.baseline_eval_run("starter")["id"] == run2
    assert store.get_eval_run(run_id)["is_baseline"] is False
    assert store.latest_eval_run("starter")["id"] == run2
    store.close()


# ----------------------------------------------------------------------
# runner end-to-end (scripted, deterministic)
# ----------------------------------------------------------------------

def test_runner_starter_suite_all_resolved(tmp_path):
    cfg = _operator_config(tmp_path)
    store = Store(cfg.state_db)
    card = evals.run_suite(cfg, load_suite(STARTER), k=1, store=store)
    t = card["totals"]
    assert t["resolved"] == 5 and t["runs"] == 5
    assert t["resolved_rate"] == 1.0
    assert t["false_keeps"] == [] and t["false_rejects"] == []
    assert t["revert_kill_precision"] == 1.0
    assert t["cost_usd"] is None            # scripted prices unconfigured
    assert card["scripted_providers"] is True
    rows = store.eval_case_results(card["eval_run_id"])
    assert {r["case_id"] for r in rows} == {
        "bugfix-keep", "cosmetic-revert-kill", "broken-acceptance",
        "human-only-stop", "multi-file-feature"}
    assert all(r["state_db"] and Path(r["state_db"]).is_file() for r in rows)
    store.close()


def test_runner_pass_k_with_repetitions(tmp_path):
    cfg = _operator_config(tmp_path)
    card = evals.run_suite(cfg, load_suite(STARTER), k=2,
                           only_case="bugfix-keep",
                           store=Store(cfg.state_db))
    assert card["totals"]["pass_k"] == 1.0
    assert card["totals"]["runs"] == 2


def test_cli_eval_flow(tmp_path, capsys):
    cfg = _operator_config(tmp_path)
    args = ["-c", str(tmp_path / "factory.yaml")]
    assert main(args + ["eval", "run", "--suite", str(STARTER),
                        "--case", "human-only-stop"]) == 0
    out = capsys.readouterr().out
    assert "resolved: 1/1" in out
    assert main(args + ["eval", "list"]) == 0
    assert "eval run 1" in capsys.readouterr().out
    assert main(args + ["eval", "baseline", "--suite", "starter"]) == 0
    capsys.readouterr()
    # an identical second run ties the baseline: the gate's rule 1
    # requires WINNING, so the gate must fail — that is the rule
    # working as specified, not a bug.
    assert main(args + ["eval", "run", "--suite", str(STARTER),
                        "--case", "human-only-stop"]) == 0
    capsys.readouterr()
    assert main(args + ["eval", "compare", "--suite", "starter"]) == 0
    assert "wins: 0" in capsys.readouterr().out
    assert main(args + ["eval", "gate", "--suite", "starter"]) == 1
    assert "rule 1" in capsys.readouterr().out
