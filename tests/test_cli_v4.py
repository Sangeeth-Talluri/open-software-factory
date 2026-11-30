"""v0.4 CLI: doctor, draft, fixture commands, the init example
spec, dry-run flag, and validation of the new config sections /
spec fields."""

import json
import sys
from pathlib import Path

import pytest
import yaml

from conftest import spec_text
from opensoftwarefactory.cli import main
from opensoftwarefactory.config import validate_config
from opensoftwarefactory.errors import SpecError
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.store import Store

PY = sys.executable


def write_config(tmp_path, repo, *, models=None, harness=None, extra=None) -> Path:
    cfg = {
        "repo": str(repo),
        "workspace_root": str(tmp_path / "ws"),
        "state_db": str(tmp_path / "state.db"),
        "reports_dir": str(tmp_path / "reports"),
        "rules_dir": str(tmp_path / "rules"),
        "models": models or {
            "build": {"provider": "scripted", "family": "alpha", "responses": []},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": ['{"findings": []}']},
        },
        "harness": harness or {"name": "scripted", "writes": {}},
        "human_only": ["deploy", "change-config"],
    }
    if extra:
        cfg.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


# ----------------------------------------------------------------------
# doctor
# ----------------------------------------------------------------------

def test_doctor_clean_for_scripted_config(repo, tmp_path, capsys):
    cfg = write_config(tmp_path, repo)
    assert main(["-c", str(cfg), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "doctor: 0 problem(s) to fix" in out
    assert "models.build" in out and "scripted" in out


def test_doctor_names_the_missing_key_env(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("OSF_DEFINITELY_MISSING_KEY", raising=False)
    cfg = write_config(tmp_path, repo, models={
        "build": {"provider": "openai-compatible", "model": "gpt-x",
                  "family": "openai", "api_key_env": "OSF_DEFINITELY_MISSING_KEY"},
        "critic": {"provider": "scripted", "family": "beta",
                   "responses": ['{"findings": []}']},
    })
    assert main(["-c", str(cfg), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "OSF_DEFINITELY_MISSING_KEY" in out
    assert "[FAIL] models.build" in out


def test_doctor_missing_config_is_a_report_not_a_traceback(tmp_path, capsys):
    assert main(["-c", str(tmp_path / "nope.yaml"), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] config" in out


def test_doctor_local_ollama_needs_no_key(repo, tmp_path, capsys):
    cfg = write_config(tmp_path, repo, models={
        "build": {"provider": "ollama", "model": "llama3", "family": "local"},
        "critic": {"provider": "scripted", "family": "beta",
                   "responses": ['{"findings": []}']},
    })
    assert main(["-c", str(cfg), "doctor"]) == 0
    assert "local endpoint, no key needed" in capsys.readouterr().out


# ----------------------------------------------------------------------
# init example spec + draft
# ----------------------------------------------------------------------

def test_init_writes_example_spec_that_teaches_via_its_error(tmp_path, capsys):
    target = tmp_path / "proj"
    assert main(["init", "--dir", str(target)]) == 0
    example = target / "specs" / "EXAMPLE.md"
    assert example.is_file()
    cfg = target / "factory.yaml"
    rc = main(["-c", str(cfg), "add", str(example)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "areas" in err and "acceptance" in err


def test_draft_writes_a_gate_passing_spec(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    draft_text = spec_text(item_id="draft-001", title="Fix the thing")
    cfg = write_config(tmp_path, repo, models={
        "build": {"provider": "scripted", "family": "alpha",
                  "responses": [draft_text]},
        "critic": {"provider": "scripted", "family": "beta",
                   "responses": ['{"findings": []}']},
    })
    assert main(["-c", str(cfg), "draft", "fix the thing", "--id", "draft-001"]) == 0
    written = tmp_path / "specs" / "draft-001.md"
    assert written.is_file()
    assert "draft-001" in written.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "already passes the spec gate" in out


def test_draft_reports_a_spec_that_needs_editing(repo, tmp_path, capsys,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = write_config(tmp_path, repo, models={
        "build": {"provider": "scripted", "family": "alpha",
                  "responses": ["just some prose, no front matter"]},
        "critic": {"provider": "scripted", "family": "beta",
                   "responses": ['{"findings": []}']},
    })
    assert main(["-c", str(cfg), "draft", "vague idea", "--id", "draft-002"]) == 0
    out = capsys.readouterr().out
    assert "does not pass the spec gate yet" in out
    assert (tmp_path / "specs" / "draft-002.md").is_file()


# ----------------------------------------------------------------------
# fixture CLI
# ----------------------------------------------------------------------

SHOUT = "import sys\nsys.stdout.write(sys.stdin.read().strip().upper() + '!')\n"


def test_fixture_cli_roundtrip(tmp_path, capsys):
    (tmp_path / "shout.py").write_text(SHOUT, encoding="utf-8")
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps([{"name": "hello", "input": "hello"},
                                  {"name": "bye", "input": "bye"}]),
                      encoding="utf-8")
    fixture = tmp_path / "behavior.json"
    rc = main(["fixture", "record", str(fixture), "--command",
               f"{PY} shout.py", "--inputs", str(inputs), "--cwd", str(tmp_path)])
    assert rc == 0
    assert "recorded 2 case(s)" in capsys.readouterr().out
    rc = main(["fixture", "check", str(fixture), "--cwd", str(tmp_path)])
    assert rc == 0
    assert "PASS" in capsys.readouterr().out
    # Break the behavior: the same fixture must now fail.
    (tmp_path / "shout.py").write_text(
        "import sys\nsys.stdout.write(sys.stdin.read().strip().lower())\n",
        encoding="utf-8")
    rc = main(["fixture", "check", str(fixture), "--cwd", str(tmp_path)])
    assert rc == 1
    # Mark both cases as known gaps -> passes again, gaps reported.
    for case in ("hello", "bye"):
        assert main(["fixture", "gap", str(fixture), case]) == 0
    capsys.readouterr()
    rc = main(["fixture", "check", str(fixture), "--cwd", str(tmp_path)])
    assert rc == 0
    assert "known gap" in capsys.readouterr().out
    assert main(["fixture", "baseline", str(fixture)]) == 0


# ----------------------------------------------------------------------
# dry-run via the CLI
# ----------------------------------------------------------------------

def test_cli_dry_run_marks_the_run(repo, tmp_path, capsys):
    cfg = write_config(tmp_path, repo)
    spec = tmp_path / "spec.md"
    spec.write_text(spec_text(), encoding="utf-8")
    assert main(["-c", str(cfg), "add", str(spec)]) == 0
    capsys.readouterr()
    rc = main(["-c", str(cfg), "run", "--dry-run"])
    assert rc == 1  # scripted harness writes nothing -> not kept
    out = capsys.readouterr().out
    assert "dry run" in out
    store = Store(tmp_path / "state.db")
    runs = store.list_runs_recent(5)
    assert runs and runs[0]["dry_run"] == 1
    assert store.list_memories() == []


# ----------------------------------------------------------------------
# validation of the new fields
# ----------------------------------------------------------------------

def test_config_validation_v04_sections():
    base = {
        "models": {
            "build": {"provider": "scripted", "family": "a"},
            "critic": {"provider": "scripted", "family": "b"},
        }
    }
    assert validate_config({**base, "budgets": {"max_tokens_per_run": -5}})
    assert validate_config({**base, "budgets": {"max_cost_usd_per_run": "lots"}})
    assert validate_config({**base, "notify": {"events": ["explosions"]}})
    assert validate_config({**base, "notify": {"command": "not-a-list"}})
    assert validate_config({**base, "pr": {"enabled": "yes"}})
    assert validate_config({**base, "budgets": {"max_tokens_per_run": 1000},
                            "pr": {"enabled": True, "draft": False},
                            "notify": {"command": ["echo"],
                                       "events": ["run-finished"]}}) == []


def test_spec_parses_v04_fields():
    text = spec_text()
    head, sep, body = text.partition("\n---\n")
    text = (head + "\ndepends_on: [other-001]\ncanary: \"make canary\"\n"
            "budget_tokens: 5000\nbudget_cost_usd: 1.5\nfixture: fixtures/b.json"
            "\n---\n" + body)
    item = parse_spec(text)
    assert item.depends_on == ["other-001"]
    assert item.canary == "make canary"
    assert item.budget_tokens == 5000
    assert item.budget_cost_usd == 1.5
    assert item.fixture == "fixtures/b.json"


def test_spec_rejects_self_dependency_and_bad_budgets():
    text = spec_text()
    head, sep, body = text.partition("\n---\n")
    bad = head + "\ndepends_on: [slugify-001]\n---\n" + body
    with pytest.raises(SpecError, match="itself"):
        parse_spec(bad)
    bad2 = head + "\nbudget_tokens: 0\n---\n" + body
    with pytest.raises(SpecError, match="budget_tokens"):
        parse_spec(bad2)
