"""v0.5.6: free-tier providers wired in with correct defaults.

Groq/OpenRouter/SambaNova (and Cerebras/NVIDIA) are provider kinds
with the right endpoint and key env built in; groq/mistral/together
no longer default to api.openai.com + OPENAI_API_KEY. Free-tier
models price at $0 from the built-in table (money claim complete),
config prices still win. An OpenAI-compatible 429 body ends the
run needs-human, never dangling running.
"""
import pytest

from opensoftwarefactory.config import FactoryConfig, validate_config
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import BuiltinLoopHarness
from opensoftwarefactory.models import (ModelError,
                                        OpenAICompatibleProvider,
                                        provider_from_config)
from opensoftwarefactory.prices import builtin_price
from opensoftwarefactory.report import cost_summary
from conftest import make_item


# -- provider defaults --------------------------------------------------

@pytest.mark.parametrize("kind,base_url,env", [
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    ("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    ("sambanova", "https://api.sambanova.ai/v1", "SAMBANOVA_API_KEY"),
    ("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    ("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    ("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    ("together", "https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    ("cohere", "https://api.cohere.com/compatibility/v1", "COHERE_API_KEY"),
    ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    ("openai-compatible", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    ("ollama", "http://localhost:11434/v1", "OPENAI_API_KEY"),
])
def test_provider_kind_defaults(kind, base_url, env):
    p = provider_from_config({"provider": kind, "model": "m"})
    assert isinstance(p, OpenAICompatibleProvider)
    assert p.base_url == base_url
    assert p.api_key_env == env


def test_config_overrides_still_win():
    p = provider_from_config({
        "provider": "groq", "model": "openai/gpt-oss-120b",
        "base_url": "https://proxy.example/v1",
        "api_key_env": "MY_KEY", "family": "custom"})
    assert p.base_url == "https://proxy.example/v1"
    assert p.api_key_env == "MY_KEY"
    assert p.family == "custom"


def test_family_inferred_from_model_origin_not_host():
    # The same model on two hosts is the same family: it must not
    # grade its own homework via a different aggregator.
    a = provider_from_config({"provider": "groq",
                              "model": "openai/gpt-oss-120b"})
    b = provider_from_config({"provider": "sambanova",
                              "model": "gpt-oss-120b"})
    assert a.family == b.family == "openai"
    c = provider_from_config(
        {"provider": "openrouter", "model": "google/gemma-4-31b-it:free"})
    assert c.family == "google"
    d = provider_from_config({"provider": "groq", "model": "qwen/qwen3.8-27b"})
    assert d.family == "qwen"


def test_validate_accepts_new_kinds_and_checks_family():
    raw = {"models": {
        "build": {"provider": "groq", "model": "openai/gpt-oss-120b"},
        "critic": {"provider": "openrouter",
                   "model": "google/gemma-4-31b-it:free"}}}
    assert validate_config(raw) == []
    # Same model family via two hosts is still same-family.
    raw["models"]["critic"] = {"provider": "sambanova",
                               "model": "gpt-oss-120b"}
    problems = validate_config(raw)
    assert any("same model family" in p for p in problems)


def test_missing_key_names_the_right_env(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    p = provider_from_config({"provider": "groq",
                              "model": "openai/gpt-oss-120b"})
    with pytest.raises(ModelError, match="GROQ_API_KEY"):
        p.complete([])


# -- free-tier prices -----------------------------------------------------

FREE_MODELS = [
    "openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-31b-it:free", "openrouter/free",
    "gpt-oss-120b",
]


def test_free_tier_models_price_at_zero():
    for model in FREE_MODELS:
        entry = builtin_price(model)
        assert entry is not None, model
        assert entry["input_per_mtok"] == 0.0
        assert entry["output_per_mtok"] == 0.0
        assert "free" in entry["note"].lower()


def test_any_openrouter_free_suffix_prices_at_zero():
    entry = builtin_price("some-vendor/some-model:free")
    assert entry["input_per_mtok"] == 0.0
    assert entry["output_per_mtok"] == 0.0


def _config(tmp_path, prices=None):
    return FactoryConfig(
        repo=tmp_path, workspace_root=tmp_path / "ws",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None, prices=prices or {})


def test_config_price_still_wins_over_free_default(tmp_path):
    cfg = _config(tmp_path, prices={
        "openai/gpt-oss-120b": {"input_per_mtok": 0.15,
                                "output_per_mtok": 0.60}})
    assert cfg.price_for("openai/gpt-oss-120b") == (0.15, 0.60)
    cfg = _config(tmp_path, prices={
        "openai/gpt-oss-120b": {"input_per_mtok": None,
                                "output_per_mtok": None}})
    assert cfg.price_for("openai/gpt-oss-120b") == (None, None)


# -- 429 from an OpenAI-compatible endpoint -------------------------------

def test_openai_compatible_429_ends_run_needs_human(repo, tmp_path,
                                                    monkeypatch):
    """Regression: a Groq-shaped 429 body through the real provider
    + builtin harness ends needs-human with detail, not running."""
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")

    def rate_limited(url, headers, payload, timeout):
        raise ModelError(
            f"HTTP 429 from {url}: "
            '{"error": {"message": "Rate limit reached for model '
            'openai/gpt-oss-120b", "type": "rate_limit_exceeded", '
            '"code": "rate_limit_exceeded"}}')

    build = provider_from_config({"provider": "groq",
                                  "model": "openai/gpt-oss-120b"})
    build._transport = rate_limited
    from opensoftwarefactory.models import ScriptedProvider
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None)
    factory = Factory(
        config, build_provider=build,
        critic_provider=ScriptedProvider(['{"findings": []}'],
                                         family="google",
                                         model="google/gemma-4-31b-it:free"),
        harness=BuiltinLoopHarness(build))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "needs-human"
    assert "429" in outcome.detail
    row = factory.store.get_run(outcome.run_id)
    assert row["state"] == "finished"
    assert row["verdict"] == "needs-human"
    factory.store.close()


def test_free_tier_run_prices_complete_at_zero(repo, tmp_path):
    """End to end: a run whose stages use free-tier model ids
    prices completely at $0.00 with no prices: config — the money
    claim is complete, not PARTIAL."""
    from opensoftwarefactory.harnesses import ScriptedHarness
    from opensoftwarefactory.models import ScriptedProvider
    from conftest import GOOD_STRINGTOOLS, REAL_TESTS
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None)
    factory = Factory(
        config,
        build_provider=ScriptedProvider([], family="openai",
                                        model="openai/gpt-oss-120b"),
        critic_provider=ScriptedProvider(
            ['{"findings": []}'], family="google",
            model="google/gemma-4-31b-it:free"),
        harness=ScriptedHarness({
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py": REAL_TESTS,
        }))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept", outcome.detail
    summary = cost_summary(factory.store, outcome.run_id)
    assert summary["priced"] is True
    assert summary["cost_usd"] == 0.0
    factory.store.close()
