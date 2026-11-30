"""factory.yaml — the factory's single configuration file.

.. code-block:: yaml

    repo: .                      # target git repo (or plain directory)
    workspace_root: .osf/workspaces
    state_db: .osf/state.db
    reports_dir: .osf/reports
    rules_dir: rules

    models:
      build:                     # the builder's model
        provider: openai-compatible
        model: gpt-5.1-codex
        family: openai
        api_key_env: OPENAI_API_KEY
      critic:                    # MUST be a different family
        provider: anthropic
        model: claude-sonnet-4-5
        family: anthropic

    harness:
      name: builtin              # builtin | claude-code | codex | aider | shell | scripted

    limits:
      max_attempts: 3
      same_failure_limit: 3      # same check failing K times in a row stops the run

    human_only: [deploy, change-config]
    allow_same_family: false

Relative paths resolve against the directory holding factory.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ConfigError(ValueError):
    pass


@dataclass
class FactoryConfig:
    repo: Path
    workspace_root: Path
    state_db: Path
    reports_dir: Path
    rules_dir: Path | None
    models_cfg: dict = field(default_factory=dict)
    harness_cfg: dict = field(default_factory=lambda: {"name": "builtin"})
    max_attempts: int = 3
    same_failure_limit: int = 3
    human_only: list[str] = field(default_factory=lambda: ["deploy", "change-config"])
    allow_same_family: bool = False
    source: Path | None = None

    def stage_model_cfg(self, stage: str) -> dict:
        cfg = (self.models_cfg or {}).get(stage)
        if not cfg:
            raise ConfigError(f"factory.yaml has no models.{stage} configured")
        return dict(cfg)


def load_config(path: str | Path) -> FactoryConfig:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ConfigError("factory.yaml must be a YAML mapping")
    base = p.parent

    def resolve(value, default):
        v = value if value is not None else default
        path_obj = Path(str(v))
        return path_obj if path_obj.is_absolute() else (base / path_obj)

    limits = raw.get("limits") or {}
    rules_dir_raw = raw.get("rules_dir", "rules")
    return FactoryConfig(
        repo=resolve(raw.get("repo"), "."),
        workspace_root=resolve(raw.get("workspace_root"), ".osf/workspaces"),
        state_db=resolve(raw.get("state_db"), ".osf/state.db"),
        reports_dir=resolve(raw.get("reports_dir"), ".osf/reports"),
        rules_dir=resolve(rules_dir_raw, "rules") if rules_dir_raw else None,
        models_cfg=raw.get("models") or {},
        harness_cfg=raw.get("harness") or {"name": "builtin"},
        max_attempts=int(limits.get("max_attempts", 3)),
        same_failure_limit=int(limits.get("same_failure_limit", 3)),
        human_only=[str(x) for x in (raw.get("human_only") or ["deploy", "change-config"])],
        allow_same_family=bool(raw.get("allow_same_family", False)),
        source=p,
    )


DEFAULT_CONFIG = """\
# OpenSoftwareFactory configuration
repo: .
workspace_root: .osf/workspaces
state_db: .osf/state.db
reports_dir: .osf/reports
rules_dir: rules

models:
  build:
    provider: openai-compatible   # openai-compatible | anthropic | scripted
    model: gpt-5.1-codex
    family: openai
    api_key_env: OPENAI_API_KEY
    # base_url: https://api.openai.com/v1   # or your Groq/Together/Ollama URL
  critic:
    provider: anthropic           # must be a DIFFERENT family from build
    model: claude-sonnet-4-5
    family: anthropic
    api_key_env: ANTHROPIC_API_KEY

harness:
  name: builtin                   # builtin | claude-code | codex | aider | shell | scripted
  # command: "my-agent --task {prompt}"   # for name: shell

limits:
  max_attempts: 3
  same_failure_limit: 3

human_only: [deploy, change-config]
allow_same_family: false
"""
