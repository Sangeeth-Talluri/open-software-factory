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
      design:                    # optional; defaults to build
        provider: anthropic
        model: claude-sonnet-4-5
        family: anthropic
      escalate:                  # optional; stronger model for retries
        provider: openai-compatible
        model: gpt-5.1
        family: openai

    harness:
      name: builtin              # builtin | claude-code | codex | aider |
                                 # gemini-cli | copilot-cli | openhands |
                                 # shell | scripted

    limits:
      max_attempts: 3
      same_failure_limit: 3      # same check failing K times in a row stops the run
      max_workers: 4             # parallel wave execution bound

    timeouts:                    # seconds; a hung stage is killed, not waited on
      check: 600
      harness: 1800
      model: 300

    design:
      required: false            # require a design.md stage before build

    escalation:
      after_failures: 2          # consecutive failed attempts before escalating

    post_keep:
      enabled: true
      delay_seconds: 0           # re-measure this long after a keep verdict

    prices:                      # USD per 1M tokens; overrides the built-in
      gpt-5.1-codex: { input_per_mtok: null, output_per_mtok: null }
                                 # defaults (prices.py); null = cost unknown

    intake:
      github_label: osf
      size_budget_lines: 1000

    ratchet:
      exceptions_dir: .osf/exceptions
      baseline_file: .osf/ratchet-baseline

    human_only: [deploy, change-config]
    allow_same_family: false

Relative paths resolve against the directory holding factory.yaml.

The file is *validated* on load (:func:`validate_config`): unknown
keys, bad types, missing stage models, unknown providers/harnesses,
and builder/critic (or escalate/critic) family collisions are all
reported at once, before any work starts. ``osf validate`` runs the
same check on demand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .errors import ConfigError

__all__ = ["ConfigError", "FactoryConfig", "load_config", "validate_config",
           "validate_config_file", "DEFAULT_CONFIG"]

TOP_LEVEL_KEYS = {
    "repo", "workspace_root", "state_db", "reports_dir", "rules_dir",
    "models", "harness", "limits", "timeouts", "design", "escalation",
    "post_keep", "parallel", "prices", "intake", "ratchet",
    "human_only", "allow_same_family", "tracking", "memory",
    "budgets", "pr", "notify", "eval",
}

PROVIDER_KINDS = {
    "openai-compatible", "openai", "ollama", "groq", "openrouter",
    "sambanova", "cerebras", "nvidia", "together",
    "mistral", "cohere", "anthropic", "gemini", "google",
    "azure", "azure-openai", "scripted",
}

HARNESS_KINDS = {
    "builtin", "claude-code", "codex", "aider", "shell", "scripted",
    "gemini-cli", "copilot-cli", "openhands",
}


def _effective_family(stage_cfg: dict) -> str:
    """Family a stage reports when config doesn't set one —
    mirrors models.provider_from_config exactly (single source:
    models.default_family), including model-origin inference for
    aggregator hosts, so validation and runtime cannot disagree
    about the cross-family rule."""
    fam = stage_cfg.get("family")
    if fam:
        return str(fam)
    from .models import default_family
    kind = str(stage_cfg.get("provider", "openai-compatible")).lower()
    return default_family(kind, str(stage_cfg.get("model", "")))


def _is_pos_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def _is_pos_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def _is_nonneg_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _endpoint_problem(where: str, value) -> str | None:
    """An operator endpoint (models.*.base_url, notify.webhook_url)
    must be a plain http(s) URL with a host and no embedded
    credentials: userinfo (``https://expected-host@other-host/``)
    disguises the host that actually receives the operator's API
    key, and a non-http scheme is never a model endpoint. The
    operator may still point a stage at any real host — this only
    refuses URLs whose destination is hidden or not a host at all."""
    if not isinstance(value, str) or not value.strip():
        return f"{where} must be an http(s) URL string"
    parsed = urlparse(value.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return (f"{where} {value!r} is not an http(s) URL with a host "
                "— refusing an endpoint whose destination is unclear")
    if parsed.username or parsed.password:
        return (f"{where} must not embed credentials (userinfo hides "
                "the real host); keys come from the environment, "
                "never from the URL")
    return None


def validate_config(raw) -> list[str]:
    """Schema-check a parsed factory.yaml. Returns a list of problems
    (empty = valid). Every problem names the offending key precisely."""
    problems: list[str] = []
    if not isinstance(raw, dict):
        return ["factory.yaml must be a YAML mapping"]

    unknown = sorted(set(raw) - TOP_LEVEL_KEYS)
    if unknown:
        problems.append(f"unknown top-level key(s): {', '.join(unknown)}")

    for section in ("models", "harness", "limits", "timeouts", "design",
                    "escalation", "post_keep", "parallel", "prices",
                    "intake", "ratchet", "tracking", "memory",
                    "budgets", "pr", "notify", "eval"):
        if section in raw and not isinstance(raw[section], dict):
            problems.append(f"'{section}' must be a mapping")

    # -- models ------------------------------------------------------
    models = raw.get("models")
    if not isinstance(models, dict) or not models:
        problems.append("'models' is missing or empty: configure at least models.build and models.critic")
        models = {}
    for stage in ("build", "critic"):
        if stage not in models:
            problems.append(f"models.{stage} is missing (stage model not configured)")
    for stage, scfg in models.items():
        if not isinstance(scfg, dict):
            problems.append(f"models.{stage} must be a mapping")
            continue
        kind = str(scfg.get("provider", "openai-compatible")).lower()
        if kind not in PROVIDER_KINDS:
            problems.append(f"models.{stage}: unknown provider {kind!r} "
                            f"(known: {', '.join(sorted(PROVIDER_KINDS))})")
        if kind in ("azure", "azure-openai") and not scfg.get("base_url"):
            problems.append(f"models.{stage}: the azure provider requires 'base_url' "
                            "(your Azure OpenAI resource endpoint)")
        if scfg.get("family") is not None and not isinstance(scfg.get("family"), str):
            problems.append(f"models.{stage}.family must be a string")
        if scfg.get("base_url") is not None:
            problem = _endpoint_problem(f"models.{stage}.base_url",
                                        scfg["base_url"])
            if problem:
                problems.append(problem)
        key_env = scfg.get("api_key_env")
        if key_env is not None and not (
                isinstance(key_env, str) and _ENV_NAME.match(key_env)):
            problems.append(
                f"models.{stage}.api_key_env {key_env!r} is not an "
                "environment-variable name (keys are read from the "
                "operator's environment by name, never carried in "
                "project files)")

    allow_same = raw.get("allow_same_family", False)
    if not isinstance(allow_same, bool):
        problems.append("'allow_same_family' must be true or false")
        allow_same = False
    if isinstance(models.get("build"), dict) and isinstance(models.get("critic"), dict):
        bf, cf = _effective_family(models["build"]), _effective_family(models["critic"])
        if bf == cf and not allow_same:
            problems.append(
                f"models.build and models.critic use the same model family ({bf!r}): "
                "the critic must run on a different family from the builder "
                "(or set allow_same_family: true to override deliberately)")
        if isinstance(models.get("escalate"), dict):
            ef = _effective_family(models["escalate"])
            if ef == cf and not allow_same:
                problems.append(
                    f"models.escalate and models.critic use the same model family ({ef!r}): "
                    "after escalation the critic would grade its own family")

    # -- harness -----------------------------------------------------
    harness = raw.get("harness") or {}
    if isinstance(harness, dict):
        name = str(harness.get("name", "builtin")).lower()
        if name not in HARNESS_KINDS:
            problems.append(f"harness.name {name!r} is unknown "
                            f"(known: {', '.join(sorted(HARNESS_KINDS))})")
        if name == "shell" and not str(harness.get("command") or "").strip():
            problems.append("harness.command is required when harness.name is 'shell'")

    # -- limits / timeouts -------------------------------------------
    limits = raw.get("limits") or {}
    if isinstance(limits, dict):
        for key in ("max_attempts", "same_failure_limit", "max_workers"):
            if key in limits and not _is_pos_int(limits[key]):
                problems.append(f"limits.{key} must be a positive integer")
    timeouts = raw.get("timeouts") or {}
    if isinstance(timeouts, dict):
        for key in ("check", "harness", "model"):
            if key in timeouts and not _is_pos_number(timeouts[key]):
                problems.append(f"timeouts.{key} must be a positive number of seconds")

    # -- v0.2 sections -------------------------------------------------
    design = raw.get("design") or {}
    if isinstance(design, dict) and "required" in design and not isinstance(design["required"], bool):
        problems.append("design.required must be true or false")
    esc = raw.get("escalation") or {}
    if isinstance(esc, dict) and "after_failures" in esc and not _is_pos_int(esc["after_failures"]):
        problems.append("escalation.after_failures must be a positive integer")
    post_keep = raw.get("post_keep") or {}
    if isinstance(post_keep, dict):
        if "enabled" in post_keep and not isinstance(post_keep["enabled"], bool):
            problems.append("post_keep.enabled must be true or false")
        if "delay_seconds" in post_keep and not _is_nonneg_number(post_keep["delay_seconds"]):
            problems.append("post_keep.delay_seconds must be a number >= 0")
    prices = raw.get("prices") or {}
    if isinstance(prices, dict):
        for model_name, entry in prices.items():
            if not isinstance(entry, dict):
                problems.append(f"prices.{model_name} must be a mapping with "
                                "input_per_mtok / output_per_mtok")
                continue
            for key in ("input_per_mtok", "output_per_mtok",
                        "cached_input_per_mtok"):
                v = entry.get(key)
                if v is not None and not _is_nonneg_number(v):
                    problems.append(f"prices.{model_name}.{key} must be a number or null "
                                    "(null = cost unknown)")
    intake = raw.get("intake") or {}
    if isinstance(intake, dict):
        if "size_budget_lines" in intake and not _is_pos_int(intake["size_budget_lines"]):
            problems.append("intake.size_budget_lines must be a positive integer")
        if "github_label" in intake and not isinstance(intake["github_label"], str):
            problems.append("intake.github_label must be a string")
    human_only = raw.get("human_only")
    if human_only is not None and (
            not isinstance(human_only, list)
            or not all(isinstance(x, str) for x in human_only)):
        problems.append("'human_only' must be a list of strings")

    # -- v0.3 sections -------------------------------------------------
    tracking = raw.get("tracking") or {}
    if isinstance(tracking, dict):
        for key in ("stale_after_seconds", "heartbeat_seconds"):
            if key in tracking and not _is_pos_number(tracking[key]):
                problems.append(f"tracking.{key} must be a positive number of seconds")
    memory = raw.get("memory") or {}
    if isinstance(memory, dict):
        if "enabled" in memory and not isinstance(memory["enabled"], bool):
            problems.append("memory.enabled must be true or false")
        for key in ("brief_max_chars", "proposal_threshold"):
            if key in memory and not _is_pos_int(memory[key]):
                problems.append(f"memory.{key} must be a positive integer")

    # -- v0.4 sections -------------------------------------------------
    budgets = raw.get("budgets") or {}
    if isinstance(budgets, dict):
        if "max_tokens_per_run" in budgets and not _is_pos_int(budgets["max_tokens_per_run"]):
            problems.append("budgets.max_tokens_per_run must be a positive integer")
        if "max_cost_usd_per_run" in budgets and not _is_pos_number(budgets["max_cost_usd_per_run"]):
            problems.append("budgets.max_cost_usd_per_run must be a positive number")
    pr = raw.get("pr") or {}
    if isinstance(pr, dict):
        for key in ("enabled", "draft"):
            if key in pr and not isinstance(pr[key], bool):
                problems.append(f"pr.{key} must be true or false")
        if "base" in pr and not isinstance(pr["base"], str):
            problems.append("pr.base must be a branch name string")
    notify = raw.get("notify") or {}
    if isinstance(notify, dict):
        if "command" in notify and not (
                isinstance(notify["command"], list)
                and notify["command"]
                and all(isinstance(x, str) for x in notify["command"])):
            problems.append("notify.command must be a non-empty list of strings")
        if "webhook_url" in notify:
            problem = _endpoint_problem("notify.webhook_url",
                                        notify["webhook_url"])
            if problem:
                problems.append(problem)
        if "events" in notify:
            events = notify["events"]
            known = {"run-finished", "needs-human"}
            if (not isinstance(events, list)
                    or not all(isinstance(e, str) for e in events)
                    or not set(events) <= known):
                problems.append(
                    "notify.events must be a list drawn from: run-finished, needs-human")

    # -- v0.5 sections -------------------------------------------------
    evalsec = raw.get("eval") or {}
    if isinstance(evalsec, dict):
        if "suite" in evalsec and not isinstance(evalsec["suite"], str):
            problems.append("eval.suite must be a path string (a golden-suite directory)")
        if "k" in evalsec and not _is_pos_int(evalsec["k"]):
            problems.append("eval.k must be a positive integer (repetitions per case)")
    return problems


def validate_config_file(path: str | Path) -> list[str]:
    """Problems for a factory.yaml on disk ([] = valid). File-level
    problems (missing file, bad YAML) are returned, not raised."""
    p = Path(path)
    if not p.is_file():
        return [f"config file not found: {p}"]
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return [f"factory.yaml is not valid YAML: {exc}"]
    return validate_config(raw)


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
    # v0.2
    timeout_check: float = 600.0
    timeout_harness: float = 1800.0
    timeout_model: float = 300.0
    design_required: bool = False
    escalate_after_failures: int | None = None
    post_keep_enabled: bool = True
    post_keep_delay_seconds: float = 0.0
    max_workers: int = 4
    prices: dict = field(default_factory=dict)
    intake_cfg: dict = field(default_factory=dict)
    ratchet_exceptions_dir: Path | None = None
    ratchet_baseline_file: Path | None = None
    # v0.3
    stale_after_seconds: float = 120.0
    heartbeat_seconds: float = 15.0
    memory_enabled: bool = True
    memory_brief_max_chars: int = 2000
    memory_proposal_threshold: int = 3
    # v0.4
    budget_max_tokens: int | None = None
    budget_max_cost_usd: float | None = None
    pr_enabled: bool = False
    pr_draft: bool = True
    pr_base: str = "main"
    notify_cfg: dict = field(default_factory=dict)
    # v0.5
    eval_suite: Path | None = None
    eval_k: int = 1

    def stage_model_cfg(self, stage: str) -> dict:
        cfg = (self.models_cfg or {}).get(stage)
        if not cfg:
            raise ConfigError(f"factory.yaml has no models.{stage} configured")
        return dict(cfg)

    def design_model_cfg(self) -> dict:
        """models.design if configured, else the build stage's model."""
        cfg = (self.models_cfg or {}).get("design")
        return dict(cfg) if cfg else self.stage_model_cfg("build")

    def escalate_model_cfg(self) -> dict | None:
        cfg = (self.models_cfg or {}).get("escalate")
        return dict(cfg) if cfg else None

    def price_entry(self, model: str) -> dict | None:
        """The effective price entry for a model: the ``prices:``
        entry when factory.yaml has one (config always wins,
        including deliberate nulls), else the built-in default from
        prices.py, else None — unpriced, cost unknown."""
        entry = (self.prices or {}).get(model)
        if isinstance(entry, dict):
            return entry
        from .prices import builtin_price
        return builtin_price(model)

    def price_for(self, model: str) -> tuple[float | None, float | None]:
        """(input, output) USD per 1M tokens for a model; (None, None)
        when unpriced — cost unknown, never invented. Falls back to
        the built-in defaults (prices.py) when factory.yaml has no
        entry for the model."""
        entry = self.price_entry(model)
        if not isinstance(entry, dict):
            return None, None
        return entry.get("input_per_mtok"), entry.get("output_per_mtok")


def load_config(path: str | Path) -> FactoryConfig:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"factory.yaml is not valid YAML: {exc}") from exc
    problems = validate_config(raw)
    if problems:
        raise ConfigError("factory.yaml is invalid:\n" + "\n".join(f"  - {p_}" for p_ in problems))
    # Absolutize the config's directory: every relative path in the
    # file resolves against it, and the resolved paths themselves
    # must be absolute. A relative workspace path silently corrupts
    # a run — `git -C <repo> worktree add <relative path>` resolves
    # the path against the repo directory, so the worktree lands in
    # a different directory from the one the harness writes to, and
    # the change detector then sees no changes at all (the eval
    # runner absolutizes its staging paths for the same reason).
    base = p.resolve().parent

    def resolve(value, default):
        v = value if value is not None else default
        path_obj = Path(str(v))
        return path_obj if path_obj.is_absolute() else (base / path_obj)

    limits = raw.get("limits") or {}
    timeouts = raw.get("timeouts") or {}
    design = raw.get("design") or {}
    esc = raw.get("escalation") or {}
    post_keep = raw.get("post_keep") or {}
    ratchet = raw.get("ratchet") or {}
    tracking = raw.get("tracking") or {}
    memory = raw.get("memory") or {}
    budgets = raw.get("budgets") or {}
    pr = raw.get("pr") or {}
    notify = raw.get("notify") or {}
    evalsec = raw.get("eval") or {}
    rules_dir_raw = raw.get("rules_dir", "rules")
    escalate_after = esc.get("after_failures")
    if escalate_after is None and (raw.get("models") or {}).get("escalate"):
        escalate_after = 2  # an escalate model with no threshold: default 2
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
        timeout_check=float(timeouts.get("check", 600.0)),
        timeout_harness=float(timeouts.get("harness", 1800.0)),
        timeout_model=float(timeouts.get("model", 300.0)),
        design_required=bool(design.get("required", False)),
        escalate_after_failures=int(escalate_after) if escalate_after is not None else None,
        post_keep_enabled=bool(post_keep.get("enabled", True)),
        post_keep_delay_seconds=float(post_keep.get("delay_seconds", 0.0)),
        max_workers=int(limits.get("max_workers", 4)),
        prices=raw.get("prices") or {},
        intake_cfg=raw.get("intake") or {},
        ratchet_exceptions_dir=resolve(ratchet["exceptions_dir"], ".osf/exceptions")
        if ratchet.get("exceptions_dir") else None,
        ratchet_baseline_file=resolve(ratchet["baseline_file"], ".osf/ratchet-baseline")
        if ratchet.get("baseline_file") else None,
        stale_after_seconds=float(tracking.get("stale_after_seconds", 120.0)),
        heartbeat_seconds=float(tracking.get("heartbeat_seconds", 15.0)),
        memory_enabled=bool(memory.get("enabled", True)),
        memory_brief_max_chars=int(memory.get("brief_max_chars", 2000)),
        memory_proposal_threshold=int(memory.get("proposal_threshold", 3)),
        budget_max_tokens=int(budgets["max_tokens_per_run"])
        if budgets.get("max_tokens_per_run") is not None else None,
        budget_max_cost_usd=float(budgets["max_cost_usd_per_run"])
        if budgets.get("max_cost_usd_per_run") is not None else None,
        pr_enabled=bool(pr.get("enabled", False)),
        pr_draft=bool(pr.get("draft", True)),
        pr_base=str(pr.get("base", "main")),
        notify_cfg=dict(notify),
        eval_suite=resolve(evalsec["suite"], "evals/starter")
        if evalsec.get("suite") else None,
        eval_k=int(evalsec.get("k", 1)),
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
    provider: openai-compatible   # openai-compatible | openai | ollama |
                                  # groq | openrouter | sambanova | cerebras |
                                  # nvidia | together | mistral | cohere |
                                  # anthropic | gemini | azure | scripted
                                  # (free-tier options: docs/FREE-PROVIDERS.md)
    model: gpt-5.1-codex
    family: openai
    api_key_env: OPENAI_API_KEY
    # base_url: https://api.openai.com/v1   # named kinds default to their
    # own endpoint + key env; set base_url/api_key_env only to override
  critic:
    provider: anthropic           # must be a DIFFERENT family from build
    model: claude-sonnet-4-5
    family: anthropic
    api_key_env: ANTHROPIC_API_KEY
  # design:                       # optional stage model (defaults to build)
  #   provider: anthropic
  #   model: claude-sonnet-4-5
  #   family: anthropic
  # escalate:                     # optional stronger model for retries
  #   provider: openai-compatible
  #   model: gpt-5.1
  #   family: openai
  #   api_key_env: OPENAI_API_KEY

harness:
  name: builtin                   # builtin | claude-code | codex | aider |
                                  # gemini-cli | copilot-cli | openhands | shell | scripted
  # command: "my-agent --task {prompt}"   # for name: shell

limits:
  max_attempts: 3
  same_failure_limit: 3
  max_workers: 4

timeouts:                         # seconds; hung stages are killed, not waited on
  check: 600
  harness: 1800
  model: 300

# design:
#   required: true                # require a design.md stage before build

# escalation:
#   after_failures: 2             # escalate after this many failed attempts

# post_keep:
#   enabled: true
#   delay_seconds: 0              # re-measure this long after a keep

# prices:                         # USD per 1M tokens; overrides built-in defaults
#   gpt-5.1-codex: { input_per_mtok: 1.25, output_per_mtok: 10.0 }
#                                 # Gemini models and free-tier models price
#                                 # from built-in defaults (prices.py; free
#                                 # tier = $0) unless overridden here; a null
#                                 # rate is a deliberate "cost unknown"

# intake:
#   github_label: osf
#   size_budget_lines: 1000

# ratchet:
#   exceptions_dir: .osf/exceptions
#   baseline_file: .osf/ratchet-baseline

# tracking:                       # agent tracking (osf track, osf board)
#   stale_after_seconds: 120      # heartbeat older than this = run presumed dead
#   heartbeat_seconds: 15         # how often a live run beats its heartbeat

# memory:                         # episodic memory briefs + rule proposals
#   enabled: true
#   brief_max_chars: 2000         # cap on the memory brief injected into a run
#   proposal_threshold: 3         # same failure signature in N runs -> rule proposal

# budgets:                        # per-run ceilings; exceeding one stops the run
#   max_tokens_per_run: 200000    # input+output tokens across all stages
#   max_cost_usd_per_run: 5.00    # enforced only when every model is priced

# pr:                             # open a pull request after a keep verdict
#   enabled: false                # needs `gh`; the factory NEVER merges
#   draft: true
#   base: main

# notify:                         # fired on run-finished / needs-human
#   command: [python, notify.py]  # receives the event JSON on stdin
#   # webhook_url: https://example.invalid/hook
#   events: [run-finished, needs-human]

# eval:                           # golden-suite evaluation of the factory itself
#   suite: evals/starter          # default suite for `osf eval run`
#   k: 1                          # repetitions per case (pass^k needs k >= 2)

human_only: [deploy, change-config]
allow_same_family: false
"""
