"""Prompt audit: keep the factory's own prompts lean.

The prompts this package ships — the builtin loop's action
protocol, the stage prompts, the spec-draft prompt — are read by a
model on every run, so wording that costs more than it buys is a
per-run tax. This module names the four wording anti-patterns the
factory audits its own prompts against, and provides the checker:

- **boosters** — all-caps emphasis words (IMPORTANT / MUST /
  CRITICAL) used to push effort. Effort is a configuration knob,
  not a shouting knob; plain instructions carry the same meaning.
- **verification rituals** — prose telling the model to
  "double-check its work". The factory's verification is
  mechanical (acceptance checks, the revert test, the fixture
  gate — see docs/GUARDRAILS.md); a ritual sentence in a prompt is
  not a gate and buys nothing.
- **mandatory delegation** — wording that forces every task
  through a sub-agent or a specialist. Delegation is a choice made
  per task; a blanket rule pays the handoff cost on tasks that did
  not need it.
- **token countdowns** — budgets presented as a shrinking counter
  ("you have N tokens left"). A run's real caps are stated plainly,
  once, as hard stops the factory enforces (see
  ``Factory._build_prompt``); a countdown makes a model rush or
  quit early instead of planning.

``audit_text`` is the reusable checker; ``audit_shipped_prompts``
runs it over the prompt constants this package ships, and the test
suite keeps those clean.
"""

from __future__ import annotations

import re

__all__ = [
    "ANTI_PATTERNS",
    "audit_text",
    "audit_shipped_prompts",
]

# (kind, regex, why-it-costs)
ANTI_PATTERNS: tuple[tuple[str, re.Pattern, str], ...] = (
    ("booster",
     re.compile(r"\b(IMPORTANT|CRITICAL|MUST)\b"),
     "all-caps emphasis used as an effort booster; state the "
     "instruction plainly and set effort in configuration"),
    ("verification-ritual",
     re.compile(r"double[-\s]check|check your (?:own )?work|"
                r"verify your (?:own )?work|re-?verify everything",
                re.IGNORECASE),
     "prose verification ritual; the factory's checks are "
     "mechanical gates, not prompt wording"),
    ("mandatory-delegation",
     re.compile(r"always delegate|must delegate|delegate (?:every|all) |"
                r"(?:always|must) use (?:a |an )?sub-?agent",
                re.IGNORECASE),
     "blanket delegation rule; delegation is chosen per task, "
     "not forced on every task"),
    ("token-countdown",
     re.compile(r"tokens? (?:remaining|left)|token budget[^.\n]{0,40}"
                r"(?:remaining|left|countdown)|running out of tokens",
                re.IGNORECASE),
     "budget shown as a countdown; state the real cap plainly, "
     "once, as a hard stop"),
)


def audit_text(text: str, *, source: str = "") -> list[dict]:
    """Find anti-pattern wording in one prompt text.

    Returns one finding per match: ``{source, kind, match, excerpt,
    why}``. An empty list means the text is clean. Matching is
    deliberately narrow — format requirements ("reply with exactly
    one JSON object") and boundary rules ("never request an action
    on the human-only list") are not anti-patterns and are not
    flagged."""
    findings: list[dict] = []
    for kind, pattern, why in ANTI_PATTERNS:
        for m in pattern.finditer(text or ""):
            start = max(0, m.start() - 40)
            end = min(len(text), m.end() + 40)
            findings.append({
                "source": source,
                "kind": kind,
                "match": m.group(0),
                "excerpt": text[start:end].replace("\n", " "),
                "why": why,
            })
    return findings


def shipped_prompt_texts() -> dict[str, str]:
    """The prompt constants this package ships, by name.

    The stage prompts built inline in ``factory.py`` (design,
    critic) are covered by the test suite, which builds them
    through a real factory run and audits what the providers
    received."""
    from .cli import _DRAFT_PROMPT
    from .harnesses import ACTION_PROTOCOL

    return {
        "harnesses.ACTION_PROTOCOL": ACTION_PROTOCOL,
        "cli._DRAFT_PROMPT": _DRAFT_PROMPT,
    }


def audit_shipped_prompts() -> list[dict]:
    """Audit every shipped prompt constant; findings across all
    of them, each tagged with its source."""
    findings: list[dict] = []
    for name, text in shipped_prompt_texts().items():
        findings.extend(audit_text(text, source=name))
    return findings
