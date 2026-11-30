import pytest

from opensoftwarefactory.errors import RatchetError
from opensoftwarefactory.ratchet import Ratchet


def _ratchet(tmp_path) -> Ratchet:
    return Ratchet(tmp_path / "exceptions", tmp_path / "baseline.txt")


def test_count_missing_dir_is_zero(tmp_path):
    assert _ratchet(tmp_path).current_count() == 0


def test_count_files_excludes_dotfiles_and_dirs(tmp_path):
    r = _ratchet(tmp_path)
    r.exceptions_dir.mkdir(parents=True)
    (r.exceptions_dir / "one").write_text("x")
    (r.exceptions_dir / "two").write_text("x")
    (r.exceptions_dir / ".hidden").write_text("x")
    (r.exceptions_dir / "subdir").mkdir()
    assert r.current_count() == 2


def test_baseline_none_check_passes_with_none(tmp_path):
    r = _ratchet(tmp_path)
    assert r.baseline() is None
    passes, count, base = r.check()
    assert passes is True
    assert count == 0
    assert base is None


def test_set_baseline_first_set_ok(tmp_path):
    r = _ratchet(tmp_path)
    assert r.set_baseline(5) == 5
    assert r.baseline() == 5


def test_set_baseline_lowering_ok(tmp_path):
    r = _ratchet(tmp_path)
    r.set_baseline(5)
    assert r.set_baseline(3) == 3
    assert r.baseline() == 3
    assert r.set_baseline(3) == 3  # staying the same is allowed too


def test_set_baseline_raising_raises_ratchet_error(tmp_path):
    r = _ratchet(tmp_path)
    r.set_baseline(3)
    with pytest.raises(RatchetError, match="can only go down"):
        r.set_baseline(4)
    assert r.baseline() == 3


def test_check_fails_when_count_exceeds_baseline(tmp_path):
    r = _ratchet(tmp_path)
    r.set_baseline(1)
    r.add_exception("legacy-lint", "exempt for now")
    assert r.check() == (True, 1, 1)
    r.add_exception("old-module", "exempt for now")
    passes, count, base = r.check()
    assert passes is False
    assert count == 2
    assert base == 1


def test_lower_to_current_without_baseline(tmp_path):
    r = _ratchet(tmp_path)
    r.add_exception("a", "x")
    r.add_exception("b", "x")
    assert r.lower_to_current() == 2
    assert r.baseline() == 2


def test_lower_to_current_with_baseline_only_lowers(tmp_path):
    r = _ratchet(tmp_path)
    r.set_baseline(10)
    r.add_exception("a", "x")
    assert r.lower_to_current() == 1
    # Count above the baseline: lower_to_current must not raise it.
    r.set_baseline(1)
    r.add_exception("b", "x")
    r.add_exception("c", "x")
    assert r.lower_to_current() == 1
    assert r.baseline() == 1


def test_add_exception_creates_one_file_and_bumps_count(tmp_path):
    r = _ratchet(tmp_path)
    assert r.current_count() == 0
    path = r.add_exception("Legacy Lint Rule", "grandfathered, see ticket 12")
    assert path.is_file()
    assert path.parent == r.exceptions_dir
    assert path.name == "legacy-lint-rule"
    assert path.read_text(encoding="utf-8") == "grandfathered, see ticket 12"
    assert r.current_count() == 1
