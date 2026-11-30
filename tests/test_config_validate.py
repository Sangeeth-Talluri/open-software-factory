import yaml

from opensoftwarefactory.cli import main
from opensoftwarefactory.config import ConfigError, load_config, validate_config


def base_raw():
    return {
        "repo": ".",
        "models": {
            "build": {"provider": "scripted", "family": "alpha", "responses": []},
            "critic": {"provider": "scripted", "family": "beta", "responses": []},
        },
        "harness": {"name": "scripted", "writes": {}},
    }


def test_valid_config_has_no_problems():
    assert validate_config(base_raw()) == []


def test_unknown_top_level_key():
    raw = base_raw()
    raw["bogus"] = 1
    problems = validate_config(raw)
    assert any("unknown top-level" in p and "bogus" in p for p in problems)


def test_missing_critic_is_a_problem():
    raw = base_raw()
    del raw["models"]["critic"]
    assert any("models.critic is missing" in p for p in validate_config(raw))


def test_missing_models_section():
    raw = base_raw()
    del raw["models"]
    assert any("models" in p for p in validate_config(raw))


def test_unknown_provider_kind():
    raw = base_raw()
    raw["models"]["build"] = {"provider": "skynet", "family": "alpha"}
    assert any("unknown provider" in p for p in validate_config(raw))


def test_azure_requires_base_url():
    raw = base_raw()
    raw["models"]["build"] = {"provider": "azure", "model": "dep", "family": "openai"}
    assert any("azure" in p and "base_url" in p for p in validate_config(raw))
    raw["models"]["build"]["base_url"] = "https://res.openai.azure.com"
    assert validate_config(raw) == []


def test_same_family_rejected_and_override():
    raw = base_raw()
    raw["models"]["critic"] = {"provider": "scripted", "family": "alpha", "responses": []}
    assert any("same model family" in p for p in validate_config(raw))
    raw["allow_same_family"] = True
    assert validate_config(raw) == []


def test_default_families_collide():
    # anthropic build + anthropic critic with no explicit families:
    # effective families are both "anthropic".
    raw = base_raw()
    raw["models"]["build"] = {"provider": "anthropic", "model": "m"}
    raw["models"]["critic"] = {"provider": "anthropic", "model": "m"}
    assert any("same model family" in p for p in validate_config(raw))


def test_escalate_family_must_differ_from_critic():
    raw = base_raw()
    raw["models"]["escalate"] = {"provider": "scripted", "family": "beta", "responses": []}
    assert any("models.escalate" in p for p in validate_config(raw))


def test_bad_limits():
    raw = base_raw()
    raw["limits"] = {"max_attempts": 0}
    assert any("limits.max_attempts" in p for p in validate_config(raw))
    raw["limits"] = {"max_attempts": "three"}
    assert any("limits.max_attempts" in p for p in validate_config(raw))
    raw["limits"] = {"max_workers": -1}
    assert any("limits.max_workers" in p for p in validate_config(raw))


def test_bad_timeouts():
    raw = base_raw()
    raw["timeouts"] = {"check": -5}
    assert any("timeouts.check" in p for p in validate_config(raw))


def test_unknown_harness_and_shell_needs_command():
    raw = base_raw()
    raw["harness"] = {"name": "telepathy"}
    assert any("harness.name" in p for p in validate_config(raw))
    raw["harness"] = {"name": "shell"}
    assert any("harness.command" in p for p in validate_config(raw))
    raw["harness"] = {"name": "shell", "command": "agent {prompt}"}
    assert validate_config(raw) == []


def test_human_only_must_be_list_of_strings():
    raw = base_raw()
    raw["human_only"] = "deploy"
    assert any("human_only" in p for p in validate_config(raw))


def test_bad_prices_entry():
    raw = base_raw()
    raw["prices"] = {"some-model": {"input_per_mtok": "cheap"}}
    assert any("prices.some-model.input_per_mtok" in p for p in validate_config(raw))
    raw["prices"] = {"some-model": {"input_per_mtok": None, "output_per_mtok": 2.5}}
    assert validate_config(raw) == []


def test_load_config_reports_all_problems(tmp_path):
    raw = base_raw()
    raw["bogus"] = True
    raw["limits"] = {"max_attempts": 0}
    p = tmp_path / "factory.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    try:
        load_config(p)
        raise AssertionError("expected ConfigError")
    except ConfigError as exc:
        msg = str(exc)
    assert "bogus" in msg and "max_attempts" in msg


def test_validate_cli(tmp_path, capsys):
    good = tmp_path / "factory.yaml"
    good.write_text(yaml.safe_dump(base_raw()), encoding="utf-8")
    assert main(["-c", str(good), "validate"]) == 0
    assert "valid" in capsys.readouterr().out
    bad_raw = base_raw()
    bad_raw["nope"] = 1
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(bad_raw), encoding="utf-8")
    assert main(["-c", str(bad), "validate"]) == 2
    assert main(["-c", str(tmp_path / "missing.yaml"), "validate"]) == 2


def test_run_auto_validates_before_work(tmp_path, repo):
    raw = base_raw()
    raw["repo"] = str(repo)
    raw["state_db"] = str(tmp_path / "state.db")
    raw["bogus_key"] = 1
    cfg = tmp_path / "factory.yaml"
    cfg.write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert main(["-c", str(cfg), "run"]) == 2
    assert not (tmp_path / "state.db").exists()
