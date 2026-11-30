import json

import pytest

from opensoftwarefactory.errors import IntakeError, IntakeUnavailable
from opensoftwarefactory.intake import intake_ci, intake_github, intake_size
from opensoftwarefactory.items import SpecError, parse_spec

ISSUES = [
    {
        "number": 7,
        "title": "Add retry to flaky upload",
        "body": "Uploads sometimes fail halfway; retry them.",
        "url": "https://github.com/example/repo/issues/7",
    },
    {
        "number": 9,
        "title": "Docs: explain the ratchet!",
        "body": "",
        "url": "https://github.com/example/repo/issues/9",
    },
]


def _runner_returning(result):
    def runner(argv, cwd, timeout):
        return result

    return runner


def _github_runner(argv, cwd, timeout):
    assert argv[0] == "gh"
    assert "--label" in argv and "osf" in argv
    return 0, json.dumps(ISSUES)


def test_github_creates_two_drafts(tmp_path):
    specs = tmp_path / "specs"
    drafts = intake_github(repo=tmp_path, specs_dir=specs, runner=_github_runner)
    assert len(drafts) == 2
    assert [d.id for d in drafts] == ["gh-7", "gh-9"]
    assert all(d.source == "github" for d in drafts)
    assert drafts[0].title == "Add retry to flaky upload"
    assert drafts[0].evidence == "https://github.com/example/repo/issues/7"
    assert drafts[0].spec_path.name.startswith("gh-7-")


def test_github_files_exist_and_quote_issue(tmp_path):
    specs = tmp_path / "specs"
    drafts = intake_github(repo=tmp_path, specs_dir=specs, runner=_github_runner)
    for d in drafts:
        assert d.spec_path.is_file()
    text = drafts[0].spec_path.read_text(encoding="utf-8")
    assert "id: gh-7" in text
    assert "Uploads sometimes fail halfway; retry them." in text
    assert "https://github.com/example/repo/issues/7" in text
    # Empty issue body falls back to the title in the What section.
    text9 = drafts[1].spec_path.read_text(encoding="utf-8")
    assert "id: gh-9" in text9
    assert "Docs: explain the ratchet!" in text9


def test_github_existing_file_skipped_on_second_call(tmp_path):
    specs = tmp_path / "specs"
    first = intake_github(repo=tmp_path, specs_dir=specs, runner=_github_runner)
    assert len(first) == 2
    before = first[0].spec_path.read_text(encoding="utf-8")
    second = intake_github(repo=tmp_path, specs_dir=specs, runner=_github_runner)
    assert second == []
    assert first[0].spec_path.read_text(encoding="utf-8") == before


def test_github_missing_gh_raises_unavailable(tmp_path):
    runner = _runner_returning((None, "command not found: gh"))
    with pytest.raises(IntakeUnavailable):
        intake_github(repo=tmp_path, specs_dir=tmp_path / "specs", runner=runner)


def test_github_nonzero_exit_raises_intake_error(tmp_path):
    runner = _runner_returning((1, "gh: authentication required"))
    with pytest.raises(IntakeError, match="authentication"):
        intake_github(repo=tmp_path, specs_dir=tmp_path / "specs", runner=runner)


def test_github_malformed_json_raises_intake_error(tmp_path):
    runner = _runner_returning((0, "this is not json"))
    with pytest.raises(IntakeError, match="malformed JSON"):
        intake_github(repo=tmp_path, specs_dir=tmp_path / "specs", runner=runner)


def test_ci_passing_returns_empty(tmp_path):
    runner = _runner_returning((0, "3 passed"))
    drafts = intake_ci(
        repo=tmp_path, specs_dir=tmp_path / "specs",
        command="python -m pytest -q", runner=runner,
    )
    assert drafts == []
    assert not (tmp_path / "specs" / "ci-failing-check.md").exists()


def test_ci_failing_creates_draft_with_evidence(tmp_path):
    runner = _runner_returning((1, "FAILED test_x - assert 1 == 2"))
    drafts = intake_ci(
        repo=tmp_path, specs_dir=tmp_path / "specs",
        command="python -m pytest -q", runner=runner,
    )
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.id == "ci-failing-check"
    assert draft.source == "ci"
    assert draft.spec_path.name == "ci-failing-check.md"
    text = draft.spec_path.read_text(encoding="utf-8")
    assert "python -m pytest -q" in text
    assert "FAILED test_x - assert 1 == 2" in text
    assert "FAILED test_x" in draft.evidence


def test_ci_second_call_creates_suffixed_file(tmp_path):
    runner = _runner_returning((1, "boom"))
    specs = tmp_path / "specs"
    first = intake_ci(repo=tmp_path, specs_dir=specs, command="make check", runner=runner)
    second = intake_ci(repo=tmp_path, specs_dir=specs, command="make check", runner=runner)
    assert first[0].spec_path.name == "ci-failing-check.md"
    assert second[0].spec_path.name == "ci-failing-check-2.md"
    assert second[0].spec_path.is_file()


def _write_lines(path, n):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"line {i}\n" for i in range(n)), encoding="utf-8")


def test_size_creates_draft_for_oversized_file(tmp_path):
    repo = tmp_path / "repo"
    _write_lines(repo / "big.py", 30)
    drafts = intake_size(repo=repo, specs_dir=tmp_path / "specs", budget_lines=10)
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.source == "size"
    assert draft.id == "size-big-py"
    assert draft.evidence == "big.py: 30 lines > budget 10"
    text = draft.spec_path.read_text(encoding="utf-8")
    assert '"big.py"' in text  # areas prefilled with the relative path
    assert "30 lines" in text
    assert "without behavior" in text


def test_size_ignores_small_files(tmp_path):
    repo = tmp_path / "repo"
    _write_lines(repo / "small.py", 5)
    _write_lines(repo / "notes.txt", 50)  # extension not tracked
    drafts = intake_size(repo=repo, specs_dir=tmp_path / "specs", budget_lines=10)
    assert drafts == []


def test_size_skips_vcs_and_venv_dirs(tmp_path):
    repo = tmp_path / "repo"
    _write_lines(repo / ".git" / "big.py", 50)
    _write_lines(repo / ".venv" / "big.py", 50)
    _write_lines(repo / "node_modules" / "big.js", 50)
    _write_lines(repo / "__pycache__" / "big.py", 50)
    _write_lines(repo / "real.py", 20)
    drafts = intake_size(repo=repo, specs_dir=tmp_path / "specs", budget_lines=10)
    assert [d.id for d in drafts] == ["size-real-py"]


def test_size_sorted_by_line_count_descending(tmp_path):
    repo = tmp_path / "repo"
    _write_lines(repo / "medium.py", 20)
    _write_lines(repo / "huge.py", 45)
    drafts = intake_size(repo=repo, specs_dir=tmp_path / "specs", budget_lines=10)
    assert [d.id for d in drafts] == ["size-huge-py", "size-medium-py"]


def test_github_draft_fails_spec_gate(tmp_path):
    # Drafts are intentionally incomplete: parse_spec must refuse
    # them until a human fills in the TODO fields/sections.
    specs = tmp_path / "specs"
    drafts = intake_github(repo=tmp_path, specs_dir=specs, runner=_github_runner)
    text = drafts[0].spec_path.read_text(encoding="utf-8")
    with pytest.raises(SpecError):
        parse_spec(text)
