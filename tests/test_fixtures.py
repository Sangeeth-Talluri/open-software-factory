"""Behavior fixtures (v0.4): record / replay / tamper-evidence /
known-gaps. The behavior command is a tiny script whose behavior
we record, refactor, and break on purpose."""

import json
import sys
from pathlib import Path

import pytest

from opensoftwarefactory.errors import FixtureError
from opensoftwarefactory.fixtures import (
    add_gap, check_fixture, record_fixture, remove_gap, set_gaps_baseline)

PY = sys.executable

SHOUT_V1 = """\
import sys
data = sys.stdin.read().strip()
sys.stdout.write(data.upper() + "!")
"""

# Same behavior, different code (the refactor the fixture must bless).
SHOUT_V2 = """\
import sys
text = sys.stdin.read().strip()
out = "".join(chr(ord(c) - 32) if "a" <= c <= "z" else c for c in text)
sys.stdout.write(out + "!")
"""

# Different behavior (the regression the fixture must catch).
SHOUT_V3 = """\
import sys
data = sys.stdin.read().strip()
sys.stdout.write(data.lower() + "?")
"""

CASES = [("hello", "hello"), ("mixed-case", "Hello World"), ("empty", "")]


@pytest.fixture
def behavior(tmp_path):
    script = tmp_path / "shout.py"
    script.write_text(SHOUT_V1, encoding="utf-8")
    return tmp_path, script


def _record(tmp_path, script):
    return record_fixture(tmp_path / "behavior.json", [PY, str(script)],
                          CASES, cwd=tmp_path)


def test_record_and_replay_roundtrip(behavior):
    tmp_path, script = behavior
    fixture = _record(tmp_path, script)
    assert len(fixture["cases"]) == 3
    assert fixture["cases"][0]["output"] == "HELLO!"
    result = check_fixture(tmp_path / "behavior.json", cwd=tmp_path)
    assert result.passed
    assert result.checked_count == 3
    assert result.divergences == []


def test_equivalent_refactor_still_passes(behavior):
    tmp_path, script = behavior
    _record(tmp_path, script)
    script.write_text(SHOUT_V2, encoding="utf-8")
    result = check_fixture(tmp_path / "behavior.json", cwd=tmp_path)
    assert result.passed, result.reason


def test_behavior_change_is_a_divergence(behavior):
    tmp_path, script = behavior
    _record(tmp_path, script)
    script.write_text(SHOUT_V3, encoding="utf-8")
    result = check_fixture(tmp_path / "behavior.json", cwd=tmp_path)
    assert not result.passed
    assert set(result.divergences) == {"hello", "mixed-case", "empty"}


def test_exit_code_is_part_of_behavior(tmp_path):
    script = tmp_path / "gate.py"
    script.write_text(
        "import sys\ndata = sys.stdin.read().strip()\n"
        "sys.exit(3 if data == 'boom' else 0)\n", encoding="utf-8")
    record_fixture(tmp_path / "f.json", [PY, str(script)],
                   [("calm", "ok"), ("boom", "boom")], cwd=tmp_path)
    assert check_fixture(tmp_path / "f.json", cwd=tmp_path).passed
    script.write_text(
        "import sys\nsys.stdin.read()\nsys.exit(0)\n", encoding="utf-8")
    result = check_fixture(tmp_path / "f.json", cwd=tmp_path)
    assert not result.passed
    assert result.divergences == ["boom"]


def test_recording_zero_cases_is_refused(behavior):
    tmp_path, script = behavior
    with pytest.raises(FixtureError, match="zero cases"):
        record_fixture(tmp_path / "empty.json", [PY, str(script)], [], cwd=tmp_path)


def test_zero_case_fixture_fails_its_check(tmp_path):
    # A hand-assembled fixture with a *valid* hash but no cases:
    # replaying nothing must fail (the honesty rule).
    from opensoftwarefactory.fixtures import _hash
    fixture = {"version": 1, "command": [PY, "-c", "pass"], "cases": [],
               "known_gaps": [], "gaps_baseline": None}
    fixture["sha256"] = _hash(fixture)
    path = tmp_path / "zero.json"
    path.write_text(json.dumps(fixture), encoding="utf-8")
    result = check_fixture(path, cwd=tmp_path)
    assert not result.passed
    assert "zero cases" in result.reason


def test_hand_edit_is_detected(behavior):
    tmp_path, script = behavior
    path = tmp_path / "behavior.json"
    _record(tmp_path, script)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["cases"][0]["output"] = "FORGED!"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = check_fixture(path, cwd=tmp_path)
    assert not result.passed
    assert "edited by hand" in result.reason


def test_sanctioned_edits_refuse_a_tampered_file(behavior):
    tmp_path, script = behavior
    path = tmp_path / "behavior.json"
    _record(tmp_path, script)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["cases"][0]["output"] = "FORGED!"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(FixtureError, match="hash mismatch"):
        add_gap(path, "hello")


def test_gap_flow_and_shrink_only_baseline(behavior):
    tmp_path, script = behavior
    path = tmp_path / "behavior.json"
    _record(tmp_path, script)
    script.write_text(SHOUT_V3, encoding="utf-8")
    # Two cases diverge, one is an accepted known gap -> still fails.
    add_gap(path, "hello")
    result = check_fixture(path, cwd=tmp_path)
    assert not result.passed
    assert result.gaps_hit == ["hello"]
    # All divergences listed -> passes, reporting the gaps.
    add_gap(path, "mixed-case")
    add_gap(path, "empty")
    result = check_fixture(path, cwd=tmp_path)
    assert result.passed
    assert set(result.gaps_hit) == {"hello", "mixed-case", "empty"}
    # Baseline at 3; shrink the list, baseline may follow down.
    remove_gap(path, "empty")
    set_gaps_baseline(path)
    # Growing past the baseline fails the check...
    add_gap(path, "empty")
    result = check_fixture(path, cwd=tmp_path)
    assert not result.passed
    assert "may only shrink" in result.reason
    # ...and the baseline itself refuses to be raised.
    with pytest.raises(FixtureError, match="may only shrink"):
        set_gaps_baseline(path)


def test_gap_unknown_case_rejected(behavior):
    tmp_path, script = behavior
    path = tmp_path / "behavior.json"
    _record(tmp_path, script)
    with pytest.raises(FixtureError, match="no fixture case"):
        add_gap(path, "nope")


def test_duplicate_case_names_refused(behavior):
    tmp_path, script = behavior
    with pytest.raises(FixtureError, match="unique"):
        record_fixture(tmp_path / "dup.json", [PY, str(script)],
                       [("a", "x"), ("a", "y")], cwd=tmp_path)


def test_missing_fixture_file_is_an_error(tmp_path):
    with pytest.raises(FixtureError, match="not found"):
        check_fixture(tmp_path / "absent.json", cwd=tmp_path)
