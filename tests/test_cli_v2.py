import os
import stat
import sys

import yaml

from opensoftwarefactory.cli import main

PY = sys.executable


def write_cfg(tmp_path, repo, **extra):
    cfg = {
        "repo": str(repo),
        "workspace_root": str(tmp_path / "ws"),
        "state_db": str(tmp_path / "state.db"),
        "reports_dir": str(tmp_path / "reports"),
        "rules_dir": str(tmp_path / "rules"),
        "models": {
            "build": {"provider": "scripted", "family": "alpha", "responses": []},
            "critic": {"provider": "scripted", "family": "beta", "responses": []},
        },
        "harness": {"name": "scripted", "writes": {}},
    }
    cfg.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


def make_executable(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


# ---------------------------------------------------------------- intake

def test_intake_size_cli(tmp_path, repo, capsys):
    (repo / "big.py").write_text("\n".join(f"x{i} = {i}" for i in range(50)))
    cfg = write_cfg(tmp_path, repo)
    assert main(["-c", str(cfg), "intake", "size", "--budget", "10"]) == 0
    out = capsys.readouterr().out
    assert "size-" in out
    drafts = list((tmp_path / "specs").glob("size-*.md"))
    assert drafts
    assert any("big.py" in d.read_text() for d in drafts)


def test_intake_ci_cli_pass_and_fail(tmp_path, repo, capsys):
    cfg = write_cfg(tmp_path, repo)
    ok_cmd = f'{PY} -c "pass"'
    assert main(["-c", str(cfg), "intake", "ci", "--command", ok_cmd]) == 0
    assert "no work item" in capsys.readouterr().out
    bad_cmd = f'{PY} -c "import sys; print(\'boom\'); sys.exit(1)"'
    assert main(["-c", str(cfg), "intake", "ci", "--command", bad_cmd]) == 0
    out = capsys.readouterr().out
    assert "ci-failing-check" in out
    draft = (tmp_path / "specs" / "ci-failing-check.md").read_text()
    assert "boom" in draft


def test_intake_github_cli_with_fake_gh(tmp_path, repo, capsys, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    make_executable(gh, "#!/bin/sh\n"
                        "cat <<'EOF'\n"
                        '[{"number": 7, "title": "Fix the thing", '
                        '"body": "It is broken.", "url": "https://example.invalid/i/7"}]\n'
                        "EOF\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    cfg = write_cfg(tmp_path, repo)
    assert main(["-c", str(cfg), "intake", "github"]) == 0
    out = capsys.readouterr().out
    assert "gh-7" in out
    assert (tmp_path / "specs").exists()
    assert list((tmp_path / "specs").glob("gh-7-*.md"))


def test_intake_github_cli_without_gh_exit_3(tmp_path, repo, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    cfg = write_cfg(tmp_path, repo)
    assert main(["-c", str(cfg), "intake", "github"]) == 3


# ---------------------------------------------------------------- ratchet

def test_ratchet_cli_flow(tmp_path, repo, capsys):
    exc_dir = tmp_path / "exceptions"
    cfg = write_cfg(tmp_path, repo, ratchet={
        "exceptions_dir": str(exc_dir),
        "baseline_file": str(tmp_path / "baseline"),
    })
    # No baseline yet: reports, exit 0.
    assert main(["-c", str(cfg), "ratchet"]) == 0
    assert "no baseline" in capsys.readouterr().out
    assert main(["-c", str(cfg), "ratchet", "--set-baseline", "2"]) == 0
    capsys.readouterr()
    # Raising is refused (RatchetError -> exit 1).
    assert main(["-c", str(cfg), "ratchet", "--set-baseline", "5"]) == 1
    # Add 3 exceptions -> over baseline -> status exit 1.
    exc_dir.mkdir(exist_ok=True)
    for name in ("a.md", "b.md", "c.md"):
        (exc_dir / name).write_text("known exception")
    assert main(["-c", str(cfg), "ratchet"]) == 1
    assert "OVER BASELINE" in capsys.readouterr().out
    # Lowering to current is also refused while current > baseline? No:
    # --lower only ever moves the baseline DOWN to current when current
    # is lower. Here current (3) > baseline (2), so it must not move.
    assert main(["-c", str(cfg), "ratchet", "--lower"]) == 0
    assert (tmp_path / "baseline").read_text().strip() == "2"


def test_ratchet_cli_not_configured(tmp_path, repo):
    cfg = write_cfg(tmp_path, repo)
    assert main(["-c", str(cfg), "ratchet"]) == 2


# ---------------------------------------------------------------- models / harnesses

def test_models_shows_design_and_escalate(tmp_path, repo, capsys):
    cfg = write_cfg(tmp_path, repo, models={
        "build": {"provider": "scripted", "family": "alpha", "responses": []},
        "critic": {"provider": "scripted", "family": "beta", "responses": []},
        "design": {"provider": "scripted", "family": "gamma", "responses": []},
        "escalate": {"provider": "scripted", "family": "delta", "responses": []},
    })
    assert main(["-c", str(cfg), "models"]) == 0
    out = capsys.readouterr().out
    assert "design" in out and "gamma" in out
    assert "escalate" in out and "delta" in out


def test_harnesses_lists_new_clis(capsys):
    assert main(["harnesses"]) == 0
    out = capsys.readouterr().out
    for name in ("gemini-cli", "copilot-cli", "openhands"):
        assert name in out
