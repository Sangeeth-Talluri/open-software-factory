import subprocess
from pathlib import Path

import pytest

from opensoftwarefactory.config import ConfigError, FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import HarnessResult, ScriptedHarness
from opensoftwarefactory.models import ScriptedProvider
from conftest import (GOOD_STRINGTOOLS, REAL_TESTS, WEAK_TESTS, make_factory,
                      make_item)


def good_harness():
    return ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    })


def test_kept_run_end_to_end(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept", outcome.detail
    assert outcome.attempts == 1
    assert outcome.branch == "osf/slugify-001-1"
    # The branch exists in the target repo and contains the fix.
    out = subprocess.run(
        ["git", "-C", str(repo), "show", "osf/slugify-001-1:stringtools.py"],
        capture_output=True, text=True)
    assert out.returncode == 0
    assert "lower()" in out.stdout
    # The working tree of the main repo was NOT polluted.
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True)
    assert "stringtools.py" not in status.stdout
    # State DB has the full story: acceptance + revert-test checks.
    checks = factory.store.run_checks(outcome.run_id)
    names = [c["name"] for c in checks]
    assert "acceptance" in names and "revert-test" in names
    acc = next(c for c in checks if c["name"] == "acceptance")
    assert acc["checked_count"] == 3 and acc["passed"] == 1
    # Report file exists.
    assert outcome.report_path and Path(outcome.report_path).is_file()


def test_rejected_when_tests_pass_without_fix(repo, tmp_path):
    # The "fix" adds an unrelated helper and leaves the bug in place;
    # the new test asserts behaviour that was already true of the
    # buggy code. The revert test must kill it.
    cosmetic_fix = (
        "import re\n\n\n"
        "def slugify(text):\n"
        "    # BUG (unchanged): does not lowercase, does not strip punctuation.\n"
        "    return re.sub(r\"\\s+\", \"-\", text.strip())\n\n\n"
        "def slugify_v2_placeholder(text):\n"
        "    return slugify(text)\n"
    )
    harness = ScriptedHarness({
        "stringtools.py": cosmetic_fix,
        "tests/test_stringtools.py": WEAK_TESTS,
    })
    factory = make_factory(repo, tmp_path, harness=harness)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "rejected"
    assert "revert test" in outcome.detail
    # No branch was kept.
    out = subprocess.run(["git", "-C", str(repo), "branch", "--list", "osf/*"],
                         capture_output=True, text=True)
    assert "slugify" not in out.stdout


def test_circuit_breaker_stops_same_failure(repo, tmp_path):
    # Harness writes tests that always fail the same way.
    harness = ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": "def test_always_fails():\n    assert False\n",
    })
    factory = make_factory(repo, tmp_path, harness=harness)
    outcome = factory.run_item(make_item(max_attempts=10, same_failure_limit=3))
    assert outcome.verdict == "stopped"
    assert outcome.attempts == 3  # breaker trips on the 3rd identical failure


def test_attempt_limit_gives_failed(repo, tmp_path):
    # Each attempt fails DIFFERENTLY (no repeated signature), so the
    # attempt limit, not the breaker, ends the run.
    def script(ws, attempt):
        return {
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py":
                f"def test_f{attempt}():\n    assert {attempt} == 999\n",
        }

    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(script))
    outcome = factory.run_item(make_item(max_attempts=2, same_failure_limit=5))
    assert outcome.verdict == "failed"
    assert outcome.attempts == 2


def test_retry_then_pass_keeps(repo, tmp_path):
    def script(ws, attempt):
        tests = ("def test_bad():\n    assert False\n" if attempt == 1
                 else REAL_TESTS)
        return {"stringtools.py": GOOD_STRINGTOOLS,
                "tests/test_stringtools.py": tests}

    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(script))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert outcome.attempts == 2


def test_human_only_item_stops_at_intake(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    outcome = factory.run_item(make_item(human_only=("deploy",)))
    assert outcome.verdict == "needs-human"
    assert outcome.attempts == 0


def test_agent_requesting_human_action_stops(repo, tmp_path):
    class DeployHarness(ScriptedHarness):
        def run(self, task):
            return HarnessResult(False, "needs deploy",
                                 human_actions_requested=["deploy"])

    factory = make_factory(repo, tmp_path, harness=DeployHarness({}))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "needs-human"


def test_same_family_critic_refused(repo, tmp_path):
    config = FactoryConfig(repo=repo, workspace_root=tmp_path / "ws",
                           state_db=tmp_path / "s.db",
                           reports_dir=tmp_path / "r", rules_dir=None)
    with pytest.raises(ConfigError, match="same model family"):
        Factory(config,
                build_provider=ScriptedProvider([], family="same"),
                critic_provider=ScriptedProvider([], family="same"),
                harness=good_harness())


def test_critic_blocking_finding_rejects(repo, tmp_path):
    factory = make_factory(
        repo, tmp_path, harness=good_harness(),
        critic_findings='{"findings": [{"severity": "blocking", '
                        '"message": "slugify drops digits"}]}')
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "rejected"
    assert "critic" in outcome.detail


def test_critic_advisory_does_not_block(repo, tmp_path):
    factory = make_factory(
        repo, tmp_path, harness=good_harness(),
        critic_findings='{"findings": [{"severity": "advisory", '
                        '"message": "consider a docstring"}]}')
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"


def test_measure_getting_worse_rejects(repo, tmp_path):
    # The "fix" breaks one of the pre-existing basics tests, so the
    # must-not-get-worse measure (3 passing) drops.
    harness = ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
        "basics.py": "def add(a, b):\n    return a + b + 1\n",
    })
    factory = make_factory(repo, tmp_path, harness=harness)
    outcome = factory.run_item(make_item(
        areas=("stringtools.py", "tests/", "basics.py")))
    assert outcome.verdict == "rejected"
    assert "measure" in outcome.detail


def test_proposed_rule_lands_in_report(repo, tmp_path):
    harness = ScriptedHarness(
        {"stringtools.py": GOOD_STRINGTOOLS,
         "tests/test_stringtools.py": REAL_TESTS},
        proposed_rule="Always lowercase before stripping punctuation.")
    factory = make_factory(repo, tmp_path, harness=harness)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    report = Path(outcome.report_path).read_text()
    assert "Always lowercase before stripping" in report


def test_plan_waves_separates_overlaps(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=good_harness())
    a = make_item(item_id="a", areas=("src/",))
    b = make_item(item_id="b", areas=("src/app.py",))
    c = make_item(item_id="c", areas=("docs/",))
    waves = factory.plan_waves([a, b, c])
    wave_of = {item.id: i for i, wave in enumerate(waves) for item in wave}
    assert wave_of["a"] != wave_of["b"]       # overlapping: never together
    assert wave_of["a"] == wave_of["c"] or wave_of["b"] == wave_of["c"]
