"""Built-in model price defaults (v0.5.4).

Prices used to be config-only: omit a model from ``prices:`` and
its cost was unknown — honest, but it left the money claim PARTIAL
even for models whose prices are published and stable. This table
ships verified defaults so a run on a catalogued model prices
completely out of the box, while the honesty rules stay intact:

- A ``prices:`` entry in factory.yaml always wins over this table —
  including an entry with null rates, which is a deliberate
  "cost unknown" and is never overridden by a default.
- A model in neither place is unpriced: cost unknown, money claim
  PARTIAL, never estimated.
- Every entry records where its numbers came from and when, so a
  stale default is visible as stale. Dated prices (introductory
  rates with a known end) carry the date in their note.

Rates are USD per 1M tokens. ``cached_input_per_mtok`` is the
provider's cached-input rate, recorded for completeness; usage
recording does not yet split cached from uncached input tokens,
so run costs price all input at the standard input rate — the
conservative direction (never under-reporting cost).

Gemini notes (verified 2026-12-10 against the provider's pricing
page): thinking tokens are billed at the output rate, so output
tokens already include the thinking bill. ``gemini-4-argon`` is
deliberately absent: it is deprecated and routes to Carbon, so
cataloguing it would price a model nobody should select.

Free-tier entries (v0.5.6, verified 2026-12; see
docs/FREE-PROVIDERS.md) price at $0, labelled free-tier, so a
free-tier run's money claim is read-from-source complete at
$0.00 rather than PARTIAL. The $0 assumes the free tier: the
same model id on a paid endpoint needs a ``prices:`` override
(config always wins, including a deliberate null). Any model id
ending in ``:free`` — OpenRouter's free-variant suffix — also
prices at $0. Trial/evaluation-only providers (Cerebras credit,
NVIDIA developer program, Mistral Experiment, Cohere trial) are
deliberately not catalogued at $0: their terms are not a
standing free tier, so their runs stay honestly unpriced unless
the operator records a price.
"""

from __future__ import annotations

__all__ = ["BUILTIN_PRICES", "builtin_price"]

# model -> {input_per_mtok, output_per_mtok, cached_input_per_mtok, note}
BUILTIN_PRICES: dict[str, dict] = {
    "gemini-4-hydrogen": {
        "input_per_mtok": 1.50,
        "output_per_mtok": 7.50,
        "cached_input_per_mtok": 0.075,
        "note": "Gemini 4 Hydrogen standard rates, verified 2026-12-10; "
                "free tier available; thinking billed at output rate, "
                "thinking level defaults to high — set it explicitly",
    },
    "gemini-4-neon": {
        "input_per_mtok": 3.00,
        "output_per_mtok": 15.00,
        "cached_input_per_mtok": 0.15,
        "note": "Gemini 4 Neon standard rates, verified 2026-12-10; "
                "no free tier; thinking billed at output rate",
    },
    "gemini-4-carbon": {
        "input_per_mtok": 4.00,
        "output_per_mtok": 20.00,
        "cached_input_per_mtok": 0.20,
        "note": "Gemini 4 Carbon standard rates, verified 2026-12-10; "
                "no free tier; thinking billed at output rate",
    },
    "gemini-3.8-flash": {
        "input_per_mtok": 0.75,
        "output_per_mtok": 3.75,
        "cached_input_per_mtok": None,
        "note": "introductory rates through 2026-12-31; doubles to "
                "$1.50/$7.50 on 2027-01-01 — override in prices: "
                "after that date (verified 2026-12-10)",
    },
    "gemini-3.5-flash-lite": {
        "input_per_mtok": 0.30,
        "output_per_mtok": 2.50,
        "cached_input_per_mtok": 0.03,
        "note": "Gemini 3.5 Flash-Lite standard rates, "
                "verified 2026-12-10; thinking billed at output rate",
    },
    # -- free tier: $0, labelled, verified 2026-12 ------------------
    "openai/gpt-oss-120b": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (Groq free tier, verified 2026-12); "
                "$0 assumes the free tier — override in prices: "
                "on a paid endpoint",
    },
    "openai/gpt-oss-20b": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (Groq free tier, verified 2026-12); "
                "$0 assumes the free tier — override in prices: "
                "on a paid endpoint",
    },
    "qwen/qwen3.8-27b": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (Groq free tier, verified 2026-12); "
                "$0 assumes the free tier — override in prices: "
                "on a paid endpoint",
    },
    "nvidia/nemotron-3-ultra-550b-a55b:free": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (OpenRouter :free variant, "
                "verified 2026-12); free providers may log prompts",
    },
    "google/gemma-4-31b-it:free": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (OpenRouter :free variant, "
                "verified 2026-12); free providers may log prompts",
    },
    "openrouter/free": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (OpenRouter free router, "
                "verified 2026-12); free providers may log prompts",
    },
    "gpt-oss-120b": {
        "input_per_mtok": 0.0,
        "output_per_mtok": 0.0,
        "cached_input_per_mtok": 0.0,
        "note": "free-tier (SambaNova free tier, verified 2026-12; "
                "preview/eval terms); $0 assumes the free tier — "
                "override in prices: on a paid endpoint",
    },
}


def builtin_price(model: str) -> dict | None:
    """The built-in price entry for a model, or None when the model
    is not catalogued. Returns a copy — callers cannot mutate the
    table.

    A model id ending in ``:free`` (OpenRouter's free-variant
    suffix) prices at $0 free-tier even when not catalogued
    individually — the suffix itself is the published price. A
    ``prices:`` entry in config still wins over this, including a
    deliberate null (see FactoryConfig.price_entry)."""
    entry = BUILTIN_PRICES.get(model)
    if entry is not None:
        return dict(entry)
    if str(model).endswith(":free"):
        return {
            "input_per_mtok": 0.0,
            "output_per_mtok": 0.0,
            "cached_input_per_mtok": 0.0,
            "note": "free-tier (OpenRouter :free variant); "
                    "free providers may log prompts",
        }
    return None
