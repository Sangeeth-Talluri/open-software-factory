import sys
from pathlib import Path

import yaml

from opensoftwarefactory import __version__
from opensoftwarefactory.cli import main
from conftest import GOOD_STRINGTOOLS, REAL_TESTS, spec_text


def write_config(tmp_path, repo, *, harness_writes=None) -> Path:
    cfg = {
        "repo": str(repo),
        "workspace_root": str(tmp_path / "ws"),
        "state_db": str(tmp_path / "state.db"),
        "reports_dir": str(tmp_path / "reports"),
        "rules_dir": str(tmp_path / "rules"),
        "models": {
            "build": {"provider": "scripted", "family": "alpha", "responses": []},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": ['{"findings": []}']},
        },
        "harness": {"name": "scripted", "writes": harness_writes or {}},
        "limits": {"max_attempts": 3, "same_failure_limit": 3},
        "human_only": ["deploy", "change-config"],
    }
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    # The CLI reports the package version (a hardcoded literal here
    # went stale at the v0.5.5 bump and failed the suite).
    assert __version__ in capsys.readouterr().out


def test_init_scaffolds(tmp_path):
    target = tmp_path / "proj"
    target.mkdir()
    assert main(["init", "--dir", str(target)]) == 0
    assert (target / "factory.yaml").is_file()
    assert (target / "rules" / "README.md").is_file()
    assert (target / "specs").is_dir()


def test_add_and_status(repo, tmp_path, capsys):
    cfg = write_config(tmp_path, repo)
    spec = tmp_path / "slugify.md"
    spec.write_text(spec_text(), encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(spec)]) == 0
    assert main(["-c", str(cfg), "status"]) == 0
    out = capsys.readouterr().out
    assert "slugify-001" in out and "pending" in out


def test_add_bad_spec_exit_2(tmp_path, repo):
    cfg = write_config(tmp_path, repo)
    bad = tmp_path / "bad.md"
    bad.write_text("# Nope\n\nno sections here\n", encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(bad)]) == 2


def test_missing_config_exit_2(tmp_path):
    assert main(["-c", str(tmp_path / "nope.yaml"), "status"]) == 2


def test_run_no_items_exit_1(repo, tmp_path):
    cfg = write_config(tmp_path, repo)
    assert main(["-c", str(cfg), "run"]) == 1


def test_models_and_harnesses(repo, tmp_path, capsys):
    cfg = write_config(tmp_path, repo)
    assert main(["-c", str(cfg), "models"]) == 0
    assert main(["harnesses"]) == 0
    out = capsys.readouterr().out
    assert "alpha" in out and "beta" in out
    assert "builtin" in out and "claude-code" in out


def test_cli_end_to_end_kept(repo, tmp_path, capsys):
    writes = {"stringtools.py": GOOD_STRINGTOOLS,
              "tests/test_stringtools.py": REAL_TESTS}
    cfg = write_config(tmp_path, repo, harness_writes=writes)
    spec = tmp_path / "slugify.md"
    spec.write_text(spec_text(), encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(spec)]) == 0
    assert main(["-c", str(cfg), "run"]) == 0
    out = capsys.readouterr().out
    assert "kept" in out
    assert main(["-c", str(cfg), "report", "1"]) == 0
    report = capsys.readouterr().out
    assert "Verdict" in report and "revert-test" in report
    assert main(["-c", str(cfg), "resume"]) == 0
