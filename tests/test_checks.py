import sys
from pathlib import Path

from opensoftwarefactory.checks import (CheckSpec, extract_checked_count,
                                        run_check)

PY = sys.executable


def test_count_extraction_pytest_summary():
    assert extract_checked_count("3 passed in 0.12s") == 3
    assert extract_checked_count("2 passed, 1 failed in 0.2s") == 3
    assert extract_checked_count("1 failed, 1 error in 0.2s") == 2
    assert extract_checked_count("checked 12 files, all good") == 12
    assert extract_checked_count("no numbers here") is None


def test_passing_check_reports_count(tmp_path):
    spec = CheckSpec.from_string(
        "t", f"{PY} -c \"print('4 passed')\"")
    result = run_check(spec, tmp_path)
    assert result.passed
    assert result.checked_count == 4
    assert result.exit_code == 0


def test_zero_checked_fails_even_with_exit_zero(tmp_path):
    # The vacuous pass: command succeeds but checked nothing.
    spec = CheckSpec.from_string(
        "t", f"{PY} -c \"print('0 passed')\"")
    result = run_check(spec, tmp_path)
    assert not result.passed
    assert "checked 0 items" in result.reason


def test_no_count_reported_fails(tmp_path):
    spec = CheckSpec.from_string("t", f"{PY} -c \"print('all good')\"")
    result = run_check(spec, tmp_path)
    assert not result.passed
    assert "did not report" in result.reason


def test_failing_command_keeps_its_own_exit_code(tmp_path):
    # Regression for the article's `lint | tail -1` bug: the check's
    # exit code must be the check's own, even when trailing output
    # looks successful. There is no shell here to mask it.
    code = ("import sys; print('3 passed'); print('looks fine'); sys.exit(3)")
    spec = CheckSpec.from_string("t", f"{PY} -c \"{code}\"")
    result = run_check(spec, tmp_path)
    assert result.exit_code == 3
    assert not result.passed


def test_missing_command_fails_cleanly(tmp_path):
    spec = CheckSpec("t", ["definitely-not-a-real-command-xyz"])
    result = run_check(spec, tmp_path)
    assert not result.passed
    assert result.exit_code is None


def test_canary_that_fails_lets_check_run(tmp_path):
    # Canary runs the same machinery on a broken input and must fail.
    spec = CheckSpec.from_string(
        "t", f"{PY} -c \"print('2 passed')\"")
    spec.canary_command = [PY, "-c", "import sys; sys.exit(1)"]
    result = run_check(spec, tmp_path)
    assert result.passed
    assert result.canary is not None and result.canary.passed


def test_canary_that_passes_invalidates_check(tmp_path):
    # If the "deliberately broken" case passes, the check is broken.
    spec = CheckSpec.from_string(
        "t", f"{PY} -c \"print('2 passed')\"")
    spec.canary_command = [PY, "-c", "print('canary ran fine')"]
    result = run_check(spec, tmp_path)
    assert not result.passed
    assert "canary" in result.reason
