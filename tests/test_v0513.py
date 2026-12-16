"""v0.5.13: every acceptance criterion names its proof, or the
spec is refused.

Optional front-matter ``criteria:`` — each criterion is
``{text, proof}`` where the proof is ``test:<command>`` /
``cmd:<command>`` (the factory runs it itself as a check after
the acceptance check passes) or ``flow:<description>`` /
``manual:<description>`` (proof a machine cannot run: the run
ends needs-human naming the criterion as awaiting human proof,
never as verified, never kept as proven). No criteria means
exactly the pre-criteria behaviour.
"""

import json
import subprocess
from pathlib import Path

import pytest

from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import SpecError, parse_spec
from conftest import (GOOD_STRINGTOOLS, PY, REAL_TESTS, make_factory,
                      make_item, spec_text)


def spec_with_criteria(raw_block: str, **kw) -> str:
    """spec_text() with a raw ``criteria:`` block in the front matter."""
    return spec_text(**kw).replace(
        "\n---\n", f"\ncriteria:\n{raw_block}\n---\n", 1)


def criteria_block(*entries) -> str:
    lines = []
    for text, proof in entries:
        lines.append(f"  - text: {json.dumps(text)}")
        lines.append(f"    proof: {json.dumps(proof)}")
    return "\n".join(lines)


def item_with_criteria(*entries, **kw):
    return parse_spec(spec_with_criteria(criteria_block(*entries), **kw))


def good_harness():
    return ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    })


PASSING_CMD = f"cmd:{PY} -m pytest tests/test_basics.py -q"
FAILING_CMD = (f'cmd:{PY} -c "import sys; print(\'checked 1\'); '
               f'sys.exit(1)"')


# ------------------------------------------------------------------
# Spec gate: parsing
# ------------------------------------------------------------------

def test_valid_criteria_all_proof_kinds_parse():
    item = item_with_criteria(
        ("slugify lowercases", f"test:{PY} -m pytest tests/ -q"),
        ("basics still pass", PASSING_CMD),
        ("signup completes end to end", "flow:register, verify, log in"),
        ("page reads clearly", "manual:open it on a phone and read"),
    )
    assert [c.proof_kind for c in item.criteria] == [
        "test", "cmd", "flow", "manual"]
    assert [c.is_mechanical for c in item.criteria] == [
        True, True, False, False]
    assert [c.is_human for c in item.criteria] == [
        False, False, True, True]
    assert item.criteria[2].proof == "flow:register, verify, log in"
    assert item.criteria[0].text == "slugify lowercases"


def test_proof_body_keeps_its_own_colons():
    item = item_with_criteria(
        ("prints a ratio", 'cmd:python -c "print(\'checked 1: ok\')"'))
    assert item.criteria[0].proof_body == \
        'python -c "print(\'checked 1: ok\')"'


def test_empty_criteria_list_is_no_criteria():
    item = parse_spec(spec_text().replace(
        "\n---\n", "\ncriteria: []\n---\n", 1))
    assert item.criteria == []


def test_no_criteria_regression_parse():
    item = make_item()
    assert item.criteria == []


@pytest.mark.parametrize("raw", [
    "  just-a-string",                       # criteria is not a list
    "  text: x\n  proof: \"cmd:y\"",         # a mapping, not a list
])
def test_criteria_not_a_list_refused(raw):
    # Indented under `criteria:` these parse as a scalar / mapping.
    with pytest.raises(SpecError, match="must be a list"):
        parse_spec(spec_with_criteria(raw))


def test_criteria_null_refused():
    text = spec_text().replace("\n---\n", "\ncriteria:\n---\n", 1)
    with pytest.raises(SpecError, match="must be a list"):
        parse_spec(text)


@pytest.mark.parametrize("raw", [
    "  - just some text",
    "  - 42",
    "  - [text, proof]",
])
def test_criterion_entry_not_a_mapping_refused(raw):
    with pytest.raises(SpecError, match=r"criteria\[0\] must be a mapping"):
        parse_spec(spec_with_criteria(raw))


@pytest.mark.parametrize("raw", [
    '  - proof: "cmd:make test"',            # no text at all
    '  - text: ""\n    proof: "cmd:make test"',
    '  - text: "   "\n    proof: "cmd:make test"',
    '  - text: 42\n    proof: "cmd:make test"',
])
def test_criterion_without_text_refused(raw):
    with pytest.raises(SpecError, match=r"criteria\[0\] has no 'text'"):
        parse_spec(spec_with_criteria(raw))


@pytest.mark.parametrize("raw", [
    "  - text: it works",                    # no proof at all
    '  - text: it works\n    proof: ""',
    '  - text: it works\n    proof: "   "',
    "  - text: it works\n    proof: 42",
])
def test_criterion_without_proof_refused(raw):
    with pytest.raises(SpecError, match=r"criteria\[0\] has no 'proof'"):
        parse_spec(spec_with_criteria(raw))


@pytest.mark.parametrize("proof", [
    "screenshot:the settings page",
    "run the tests and see",                 # no kind prefix at all
    ":make test",                            # empty kind
])
def test_criterion_unknown_proof_kind_refused(proof):
    raw = criteria_block(("it works", proof))
    with pytest.raises(SpecError,
                       match=r"criteria\[0\] has unknown proof kind"):
        parse_spec(spec_with_criteria(raw))


@pytest.mark.parametrize("proof", [
    "cmd:",
    "test:   ",
    "manual:",
    "flow:  ",
])
def test_criterion_empty_proof_body_refused(proof):
    raw = criteria_block(("it works", proof))
    with pytest.raises(SpecError,
                       match=r"criteria\[0\] has an empty proof body"):
        parse_spec(spec_with_criteria(raw))


def test_refusal_names_the_broken_criterion_index():
    raw = criteria_block(
        ("first is fine", "cmd:make test"),
        ("second has no proof kind", "hope:it works"),
    )
    with pytest.raises(SpecError, match=r"criteria\[1\]"):
        parse_spec(spec_with_criteria(raw))


# ------------------------------------------------------------------
# Factory: mechanical proofs
# ------------------------------------------------------------------

def test_cmd_and_test_proofs_run_and_run_keeps(repo, tmp_path):
    item = item_with_criteria(
        ("slugify tests pass",
         f"test:{PY} -m pytest tests/test_stringtools.py -q"),
        ("basics still pass", PASSING_CMD),
    )
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept", outcome.detail
    checks = {c["name"]: c for c in factory.store.run_checks(outcome.run_id)}
    assert checks["criterion-1"]["passed"] == 1
    assert checks["criterion-1"]["checked_count"] == 3
    assert checks["criterion-2"]["passed"] == 1
    assert checks["criterion-2"]["checked_count"] == 3
    events = [e for e in factory.store.run_events(outcome.run_id)
              if e["stage"] == "checks" and e["kind"] == "criterion"]
    assert [e["detail"]["index"] for e in events] == [0, 1]
    assert all(e["detail"]["passed"] for e in events)
    report = Path(outcome.report_path).read_text()
    assert "## Acceptance criteria" in report
    assert "slugify tests pass" in report
    assert "proof passed (checked 3)" in report


def test_failing_cmd_proof_fails_attempt_with_named_feedback(repo, tmp_path):
    tasks = []

    class CaptureHarness(ScriptedHarness):
        def run(self, task):
            tasks.append(task)
            return super().run(task)

    harness = CaptureHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    })
    item = item_with_criteria(
        ("the widget spins", FAILING_CMD),
        max_attempts=2, same_failure_limit=5)
    factory = make_factory(repo, tmp_path, harness=harness)
    outcome = factory.run_item(item)
    assert outcome.verdict == "failed"
    assert outcome.attempts == 2
    # The retry feedback names the criterion and its proof.
    assert "Criterion 1 proof failed" in tasks[1].feedback
    assert "the widget spins" in tasks[1].feedback
    assert FAILING_CMD in tasks[1].feedback
    checks = [c for c in factory.store.run_checks(outcome.run_id)
              if c["name"] == "criterion-1"]
    assert len(checks) == 2
    assert all(c["passed"] == 0 for c in checks)
    # Nothing was kept.
    out = subprocess.run(["git", "-C", str(repo), "branch", "--list", "osf/*"],
                         capture_output=True, text=True)
    assert "slugify" not in out.stdout


def test_failing_proof_trips_circuit_breaker(repo, tmp_path):
    item = item_with_criteria(
        ("the widget spins", FAILING_CMD),
        max_attempts=5, same_failure_limit=2)
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "stopped"
    assert outcome.attempts == 2
    assert "circuit breaker" in outcome.detail
    assert "the widget spins" in outcome.detail


def test_all_mechanical_proofs_run_even_after_a_failure(repo, tmp_path):
    item = item_with_criteria(
        ("first proof fails", FAILING_CMD),
        ("second proof passes", PASSING_CMD),
        max_attempts=1)
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "failed"
    checks = {c["name"]: c for c in factory.store.run_checks(outcome.run_id)}
    assert checks["criterion-1"]["passed"] == 0
    assert checks["criterion-2"]["passed"] == 1


def test_proof_without_checked_count_fails_honestly(repo, tmp_path):
    # Same honest-check rule as acceptance: a proof command that
    # reports nothing checked proves nothing, even exiting 0.
    item = item_with_criteria(
        ("silent command", f'cmd:{PY} -c "pass"'), max_attempts=1)
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "failed"
    checks = {c["name"]: c for c in factory.store.run_checks(outcome.run_id)}
    assert checks["criterion-1"]["passed"] == 0
    assert "how many items it checked" in checks["criterion-1"]["reason"]


# ------------------------------------------------------------------
# Factory: human proofs
# ------------------------------------------------------------------

def test_manual_and_flow_criteria_end_needs_human(repo, tmp_path):
    item = item_with_criteria(
        ("basics still pass", PASSING_CMD),
        ("page reads clearly", "manual:open it on a phone and read"),
        ("signup completes", "flow:register, verify, log in"),
    )
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "needs-human"
    assert outcome.attempts == 1
    assert "awaiting human proof" in outcome.detail
    assert "not machine-verified" in outcome.detail
    assert "page reads clearly" in outcome.detail
    assert "signup completes" in outcome.detail
    assert outcome.branch is None
    # The mechanical proof ran and passed; the change was not kept
    # as proven, and no later gate claimed it either.
    checks = {c["name"]: c for c in factory.store.run_checks(outcome.run_id)}
    assert checks["criterion-1"]["passed"] == 1
    assert "revert-test" not in checks
    out = subprocess.run(["git", "-C", str(repo), "branch", "--list", "osf/*"],
                         capture_output=True, text=True)
    assert "slugify" not in out.stdout
    events = [e for e in factory.store.run_events(outcome.run_id)
              if e["kind"] == "criterion-awaiting-human"]
    assert [e["detail"]["index"] for e in events] == [1, 2]
    assert all(e["detail"]["verified"] is False for e in events)
    report = Path(outcome.report_path).read_text()
    assert "awaiting human proof (not machine-verified)" in report


def test_mechanical_failure_beats_awaiting_human(repo, tmp_path):
    # A failing mechanical proof is a failed attempt first; the
    # human-proof stop only comes after mechanical proofs pass.
    item = item_with_criteria(
        ("the widget spins", FAILING_CMD),
        ("page reads clearly", "manual:open it on a phone and read"),
        max_attempts=1)
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(item)
    assert outcome.verdict == "failed"


# ------------------------------------------------------------------
# Builder prompt + no-criteria regression
# ------------------------------------------------------------------

def test_builder_prompt_surfaces_criteria_and_proofs(repo, tmp_path):
    item = item_with_criteria(
        ("basics still pass", PASSING_CMD),
        ("page reads clearly", "manual:open it on a phone and read"),
    )
    factory = make_factory(repo, tmp_path, harness=good_harness())
    prompt = factory._build_prompt(item)
    assert "Acceptance criteria" in prompt
    assert f"1. basics still pass [proof: {PASSING_CMD}]" in prompt
    assert "2. page reads clearly [proof: manual:open it" in prompt
    assert "never claim those criteria verified" in prompt


def test_no_criteria_run_is_unchanged(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    item = make_item()
    assert "Acceptance criteria" not in factory._build_prompt(item)
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept", outcome.detail
    names = [c["name"] for c in factory.store.run_checks(outcome.run_id)]
    assert names == ["acceptance", "revert-test"]
    kinds = [e["kind"] for e in factory.store.run_events(outcome.run_id)]
    assert "criterion" not in kinds
    assert "criterion-awaiting-human" not in kinds
    report = Path(outcome.report_path).read_text()
    assert "## Acceptance criteria" not in report
