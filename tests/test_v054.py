"""v0.5.4: built-in Gemini price defaults complete the money claim.

Prices were config-only, so a Gemini eval's money claim was
PARTIAL even though the rates are published. Now catalogued
models price from built-in defaults (prices.py), factory.yaml
still wins — including a deliberate null — and a truly unpriced
model still reports PARTIAL/unpriced, never estimated.
"""

from pathlib import Path

from opensoftwarefactory.config import FactoryConfig, validate_config
from opensoftwarefactory.evals import scorecard_claims
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.prices import BUILTIN_PRICES, builtin_price
from opensoftwarefactory.report import cost_summary, render_report
from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_item


def _config(tmp_path, prices=None):
    return FactoryConfig(
        repo=tmp_path, workspace_root=tmp_path / "ws",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None, prices=prices or {})


# -- the table itself -------------------------------------------------

def test_builtin_table_carries_verified_gemini_rates():
    assert BUILTIN_PRICES["gemini-4-hydrogen"]["input_per_mtok"] == 1.50
    assert BUILTIN_PRICES["gemini-4-hydrogen"]["output_per_mtok"] == 7.50
    assert BUILTIN_PRICES["gemini-4-hydrogen"]["cached_input_per_mtok"] == 0.075
    assert BUILTIN_PRICES["gemini-4-neon"]["input_per_mtok"] == 3.00
    assert BUILTIN_PRICES["gemini-4-neon"]["output_per_mtok"] == 15.00
    assert BUILTIN_PRICES["gemini-4-neon"]["cached_input_per_mtok"] == 0.15
    assert BUILTIN_PRICES["gemini-4-carbon"]["input_per_mtok"] == 4.00
    assert BUILTIN_PRICES["gemini-4-carbon"]["output_per_mtok"] == 20.00
    assert BUILTIN_PRICES["gemini-4-carbon"]["cached_input_per_mtok"] == 0.20
    assert BUILTIN_PRICES["gemini-3.5-flash-lite"]["input_per_mtok"] == 0.30
    assert BUILTIN_PRICES["gemini-3.5-flash-lite"]["output_per_mtok"] == 2.50
    assert BUILTIN_PRICES["gemini-3.5-flash-lite"]["cached_input_per_mtok"] == 0.03


def test_flash_intro_price_carries_its_end_date():
    entry = BUILTIN_PRICES["gemini-3.8-flash"]
    assert entry["input_per_mtok"] == 0.75
    assert entry["output_per_mtok"] == 3.75
    assert "2026-12-31" in entry["note"]
    assert "2027-01-01" in entry["note"]


def test_deprecated_argon_is_never_catalogued():
    assert "gemini-4-argon" not in BUILTIN_PRICES
    assert builtin_price("gemini-4-argon") is None


def test_builtin_price_returns_a_copy():
    entry = builtin_price("gemini-4-hydrogen")
    entry["input_per_mtok"] = 999.0
    assert BUILTIN_PRICES["gemini-4-hydrogen"]["input_per_mtok"] == 1.50


# -- resolution order ---------------------------------------------------

def test_price_for_falls_back_to_builtin_defaults(tmp_path):
    cfg = _config(tmp_path)
    assert cfg.price_for("gemini-4-hydrogen") == (1.50, 7.50)
    assert cfg.price_for("gemini-3.5-flash-lite") == (0.30, 2.50)


def test_config_price_overrides_builtin(tmp_path):
    cfg = _config(tmp_path, prices={
        "gemini-4-hydrogen": {"input_per_mtok": 0.0, "output_per_mtok": 0.0}})
    assert cfg.price_for("gemini-4-hydrogen") == (0.0, 0.0)


def test_explicit_null_in_config_stays_unknown(tmp_path):
    """A deliberate null is the operator saying "cost unknown" —
    the built-in default must not override it."""
    cfg = _config(tmp_path, prices={
        "gemini-4-hydrogen": {"input_per_mtok": None,
                              "output_per_mtok": None}})
    assert cfg.price_for("gemini-4-hydrogen") == (None, None)


def test_uncatalogued_model_is_unpriced(tmp_path):
    cfg = _config(tmp_path)
    assert cfg.price_for("some-unlisted-model") == (None, None)
    assert cfg.price_entry("some-unlisted-model") is None


def test_cached_rate_validates_like_other_rates():
    base = {"models": {
        "build": {"provider": "gemini", "model": "gemini-4-hydrogen"},
        "critic": {"provider": "anthropic", "model": "claude-x"}}}
    ok = dict(base, prices={"gemini-4-hydrogen": {
        "input_per_mtok": 1.5, "output_per_mtok": 7.5,
        "cached_input_per_mtok": 0.075}})
    assert validate_config(ok) == []
    bad = dict(base, prices={"gemini-4-hydrogen": {
        "cached_input_per_mtok": "cheap"}})
    problems = validate_config(bad)
    assert any("cached_input_per_mtok" in p for p in problems)


# -- the money claim ----------------------------------------------------

def _money_claim(rows):
    totals = {"tokens": 1000, "tokens_by_stage": {"build": 1000}}
    claims = scorecard_claims(rows, totals)
    return next(c for c in claims if c["claim"] == "money cost")


def test_money_claim_completes_when_every_rep_is_priced():
    rows = [{"verdict": "kept", "properties_ok": True, "cost_usd": 0.0123}]
    claim = _money_claim(rows)
    assert claim["basis"] == "read-from-source"
    assert claim["status"] == "complete"


def test_money_claim_stays_partial_for_unpriced_reps():
    rows = [{"verdict": "kept", "properties_ok": True, "cost_usd": None}]
    claim = _money_claim(rows)
    assert claim["basis"] == "inferred"
    assert claim["status"] == "partial"
    assert "never estimated" in claim["note"]


# -- end to end: a Gemini-model run prices with no prices: config -------

def _run_with_models(repo, tmp_path, build_model, critic_model):
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None)
    factory = Factory(
        config,
        build_provider=ScriptedProvider([], family="google",
                                        model=build_model),
        critic_provider=ScriptedProvider(['{"findings": []}'],
                                         family="beta", model=critic_model),
        harness=ScriptedHarness({
            "stringtools.py": GOOD_STRINGTOOLS,
            "tests/test_stringtools.py": REAL_TESTS,
        }))
    item = make_item()
    outcome = factory.run_item(item)
    assert outcome.verdict == "kept", outcome.detail
    return factory, item, outcome


def test_gemini_run_prices_from_builtin_defaults(repo, tmp_path):
    factory, item, outcome = _run_with_models(
        repo, tmp_path, "gemini-4-hydrogen", "gemini-3.5-flash-lite")
    summary = cost_summary(factory.store, outcome.run_id)
    assert summary["priced"] is True
    assert summary["cost_usd"] is not None and summary["cost_usd"] > 0
    text = render_report(factory.store, outcome.run_id, item,
                         outcome.verdict, outcome.detail)
    assert "from recorded prices" in text
    factory.store.close()


def test_unpriced_model_run_still_reports_unknown(repo, tmp_path):
    # The critic is the stage guaranteed to record usage in a
    # scripted-harness run, so it carries the unpriced model.
    factory, item, outcome = _run_with_models(
        repo, tmp_path, "gemini-4-hydrogen", "mystery-model-1")
    summary = cost_summary(factory.store, outcome.run_id)
    assert summary["priced"] is False
    assert summary["cost_usd"] is None
    text = render_report(factory.store, outcome.run_id, item,
                         outcome.verdict, outcome.detail)
    assert "unpriced — money cost unknown" in text
    factory.store.close()
