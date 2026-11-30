import subprocess
import sys
import time
from pathlib import Path

import pytest

from opensoftwarefactory.config import ConfigError, FactoryConfig
from opensoftwarefactory.errors import RatchetError
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import BuiltinLoopHarness, ScriptedHarness
from opensoftwarefactory.models import ModelError, ScriptedProvider
from opensoftwarefactory.store import Store

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_item

PY = sys.executable
ADVISORY = '{"findings": [{"severity": "advisory", "message": "minor"}]}'


def build_factory(repo, tmp_path, *, harness, critic=None, build=None,
                  design=None, escalate=None, **cfg_over):
    config = FactoryConfig(
        repo=repo,
        workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db",
        reports_dir=tmp_path / "reports",
        rules_dir=None,
        human_only=["deploy", "change-config"],
        **cfg_over,
    )
    return Factory(
        config,
        build_provider=build or ScriptedProvider([], family="alpha"),
        critic_provider=critic or ScriptedProvider([ADVISORY], family="beta"),
        design_provider=design,
        escalation_provider=escalate,
        harness=harness,
    )


def good_harness():
    return ScriptedHarness({"stringtools.py": GOOD_STRINGTOOLS,
                            "tests/test_stringtools.py": REAL_TESTS})


def events(factory, run_id):
    return factory.store.run_events(run_id)


# ------------------------------------------------------------------ design

def test_design_stage_writes_artifact_and_critic_sees_it(repo, tmp_path):
    seen = {}

    def critic_fn(messages):
        seen["prompt"] = messages[-1].content
        return '{"findings": []}'

    design_text = ("## Approach\n\nLowercase, then map non-alphanumerics to '-'.\n\n"
                   "## Files touched\n\nstringtools.py, tests/\n\n"
                   "## Risks\n\nUnicode input is out of scope.\n")
    factory = build_factory(
        repo, tmp_path, harness=good_harness(),
        critic=ScriptedProvider(critic_fn, family="beta"),
        design=ScriptedProvider([design_text], family="gamma"),
        design_required=True,
    )
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    kinds = [(e["stage"], e["kind"]) for e in events(factory, outcome.run_id)]
    assert ("design", "done") in kinds
    assert "## Approach" in seen["prompt"]  # critic reviewed the design too
    # design.md was committed on the kept branch with the change.
    out = subprocess.run(["git", "-C", str(repo), "show", "--stat", outcome.branch],
                         capture_output=True, text=True).stdout
    assert "design.md" in out
    # The design stage's tokens were recorded under stage "design".
    stages = {u["stage"] for u in factory.store.run_usage(outcome.run_id)}
    assert "design" in stages and "critic" in stages


def test_design_stage_optional_by_default(repo, tmp_path):
    factory = build_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert not [e for e in events(factory, outcome.run_id) if e["stage"] == "design"]


def test_design_failure_fails_run(repo, tmp_path):
    def boom(messages):
        raise ModelError("design model exploded")

    factory = build_factory(
        repo, tmp_path, harness=good_harness(),
        design=ScriptedProvider(boom, family="gamma"),
        design_required=True,
    )
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "failed"
    assert "design stage failed" in outcome.detail


# -------------------------------------------------------------- escalation

def test_escalation_swaps_model_and_run_recovers(repo, tmp_path):
    weak = ScriptedProvider(
        lambda messages: '{"action": "fail", "summary": "too hard"}',
        family="alpha", model="weak-1")
    strong_actions = [
        {"action": "write", "path": "stringtools.py", "content": GOOD_STRINGTOOLS},
        {"action": "write", "path": "tests/test_stringtools.py", "content": REAL_TESTS},
        {"action": "done", "summary": "fixed slugify"},
    ]
    import json as _json
    strong = ScriptedProvider([_json.dumps(a) for a in strong_actions],
                              family="gamma", model="strong-1")
    harness = BuiltinLoopHarness(weak)
    factory = build_factory(
        repo, tmp_path, harness=harness,
        escalate=strong, escalate_after_failures=2,
    )
    item = make_item(max_attempts=4, same_failure_limit=10)
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept"
    esc = [e for e in events(factory, outcome.run_id) if e["kind"] == "escalated"]
    assert esc and esc[0]["detail"]["to_model"] == "strong-1"
    assert esc[0]["detail"]["to_family"] == "gamma"
    assert harness.provider.model == "strong-1"


def test_escalation_skipped_for_non_model_harness(repo, tmp_path):
    failing = ScriptedHarness(lambda ws, attempt: _fail())
    factory = build_factory(
        repo, tmp_path, harness=failing,
        escalate=ScriptedProvider([], family="gamma"),
        escalate_after_failures=1,
    )
    outcome = factory.run_item(make_item(max_attempts=2, same_failure_limit=10))
    assert outcome.verdict == "failed"
    kinds = [e["kind"] for e in events(factory, outcome.run_id)]
    assert "escalation-skipped" in kinds


def _fail():
    from opensoftwarefactory.harnesses import HarnessResult
    return HarnessResult(success=False, summary="cannot do it")


def test_escalation_same_family_as_critic_refused(repo, tmp_path):
    with pytest.raises(ConfigError):
        build_factory(
            repo, tmp_path, harness=good_harness(),
            escalate=ScriptedProvider([], family="beta"),  # critic family
        )


# --------------------------------------------------------------- post-keep

def _counter_spec(tmp_path, values):
    """A spec whose measure prints values[i] on its i-th invocation
    (state kept outside the workspace), so the signal can change
    between the measure stage and post-keep verification."""
    state = tmp_path / "counter.txt"
    state.write_text("0")
    script = (
        "import pathlib;"
        f"p=pathlib.Path({str(state)!r});"
        "i=int(p.read_text());"
        "p.write_text(str(i+1));"
        f"vals={values!r};"
        "print(vals[min(i, len(vals)-1)], 'passed')"
    )
    from opensoftwarefactory.items import parse_spec
    text = f"""---
id: counter-001
title: Counter item
areas: [stringtools.py, tests/]
acceptance: "{PY} -m pytest tests/test_stringtools.py -q"
test_paths: [tests/]
max_attempts: 3
same_failure_limit: 3
measure:
  name: counter signal
  command: "{PY} -c \\"{script}\\""
  count_regex: "(\\\\d+) passed"
  direction: not-lower
---

# Counter item

## What the change does

Fix slugify so the counter measure can be observed around the keep.

## How we will know it works

The acceptance tests pass and the revert test proves they bite.

## What it must not break

The counter signal must not be lower after the change than before.
"""
    return parse_spec(text)


def test_post_keep_held_no_followup(repo, tmp_path):
    factory = build_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(_counter_spec(tmp_path, [3, 3, 3]))
    assert outcome.verdict == "kept"
    pk = [e for e in events(factory, outcome.run_id) if e["stage"] == "postkeep"]
    assert pk and pk[0]["detail"]["outcome"] == "held"
    assert not [e for e in pk if e["kind"] == "followup-filed"]


def test_post_keep_regression_files_followup(repo, tmp_path):
    config_source = tmp_path / "factory.yaml"
    config_source.write_text("repo: .\n")  # only used for its parent dir
    factory = build_factory(repo, tmp_path, harness=good_harness())
    factory.config.source = config_source
    outcome = factory.run_item(_counter_spec(tmp_path, [3, 3, 1]))
    assert outcome.verdict == "kept"
    pk = [e for e in events(factory, outcome.run_id) if e["stage"] == "postkeep"]
    verify = [e for e in pk if e["kind"] == "verify"][0]
    assert verify["detail"]["outcome"] == "regressed"
    filed = [e for e in pk if e["kind"] == "followup-filed"]
    assert filed
    fid = filed[0]["detail"]["id"]
    row = factory.store.get_item(fid)
    assert row["status"] == "draft-followup"
    assert row["spec_path"] is None  # drafts never auto-run
    assert Path(filed[0]["detail"]["path"]).is_file()


# ------------------------------------------------------------ usage & cost

def test_usage_recorded_and_costed_when_priced(repo, tmp_path):
    factory = build_factory(
        repo, tmp_path, harness=good_harness(),
        prices={"scripted-1": {"input_per_mtok": 100.0, "output_per_mtok": 200.0}},
    )
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    totals = factory.store.usage_totals(outcome.run_id)
    assert totals["calls"] >= 1
    assert totals["input_tokens"] > 0 and totals["output_tokens"] > 0
    assert totals["cost_usd"] is not None and totals["cost_usd"] > 0
    report = Path(outcome.report_path).read_text()
    assert "Usage & cost" in report


def test_usage_cost_unknown_when_unpriced(repo, tmp_path):
    factory = build_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item())
    totals = factory.store.usage_totals(outcome.run_id)
    assert totals["calls"] >= 1
    assert totals["cost_usd"] is None
    report = Path(outcome.report_path).read_text()
    assert "unknown" in report


# ---------------------------------------------------------------- timeouts

def test_check_timeout_recorded_as_failure(repo, tmp_path):
    item = make_item(
        acceptance=f"{PY} -c 'import time; time.sleep(5)'",
        max_attempts=1, measure=False)
    factory = build_factory(repo, tmp_path, harness=good_harness(),
                            timeout_check=0.5)
    start = time.monotonic()
    outcome = factory.run_item(item)
    elapsed = time.monotonic() - start
    assert outcome.verdict == "failed"
    assert elapsed < 4.0  # killed, not waited out
    checks = factory.store.run_checks(outcome.run_id)
    assert checks and "timed out" in checks[0]["reason"]


def test_run_command_timeout_kills_process(tmp_path):
    from opensoftwarefactory.checks import run_command
    start = time.monotonic()
    code, out = run_command([PY, "-c", "import time; time.sleep(5)"],
                            tmp_path, timeout=0.5)
    assert code is None and "timed out" in out
    assert time.monotonic() - start < 4.0


# ----------------------------------------------------------------- ratchet

def test_ratchet_gate_blocks_run(repo, tmp_path):
    exc_dir = tmp_path / "exceptions"
    exc_dir.mkdir()
    (exc_dir / "one.md").write_text("x")
    (exc_dir / "two.md").write_text("x")
    baseline = tmp_path / "baseline"
    baseline.write_text("1")
    factory = build_factory(
        repo, tmp_path, harness=good_harness(),
        ratchet_exceptions_dir=exc_dir, ratchet_baseline_file=baseline)
    with pytest.raises(RatchetError):
        factory.run_items([make_item()])


def test_ratchet_gate_passes_within_baseline(repo, tmp_path):
    exc_dir = tmp_path / "exceptions"
    exc_dir.mkdir()
    (exc_dir / "one.md").write_text("x")
    baseline = tmp_path / "baseline"
    baseline.write_text("2")
    factory = build_factory(
        repo, tmp_path, harness=good_harness(),
        ratchet_exceptions_dir=exc_dir, ratchet_baseline_file=baseline)
    outcomes = factory.run_items([make_item()])
    assert outcomes[0].verdict == "kept"
