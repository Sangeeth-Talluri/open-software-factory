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

The same thinking applies to a project's agent context files
(``CLAUDE.md``, ``AGENTS.md`` and friends): they are read on every
session, so they bloat quietly and go stale. ``audit_agent_files``
is the periodic doctor's visit for them. A lean context file stays
around 200 lines and holds only what a model cannot infer from the
code — expensive commands, generated files not to edit, boundaries,
safety rules, unusual conventions. It does not hold generic
clean-code advice, style rules a linter or formatter already
enforces, or long step-by-step procedures copied inline (those
belong in an on-demand skill or doc, pointed to in one line).
Rules that must always hold belong in tests, hooks, or permissions,
not prose; and before deleting anything an audit flags, archive it
first so the cut is reversible.
"""

from __future__ import annotations

import re
from pathlib import Path

__all__ = [
    "AGENT_FILE_LINE_BUDGET",
    "AGENT_FILE_NAMES",
    "ANTI_PATTERNS",
    "audit_agent_file",
    "audit_agent_files",
    "audit_agent_text",
    "audit_text",
    "audit_shipped_prompts",
    "find_agent_files",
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


# -- agent context files ---------------------------------------------
#
# Advisory only: findings name what costs context without buying
# behaviour, and each carries the advice for where that content
# belongs instead. Nothing here edits or deletes a file.

#: Context files an agent harness reads at session start, relative
#: to a project directory.
AGENT_FILE_NAMES: tuple[str, ...] = (
    "CLAUDE.md",
    "AGENTS.md",
    ".claude/CLAUDE.md",
    ".cursorrules",
    "GEMINI.md",
)

#: A lean context file stays around this many lines; past it, every
#: session pays for content most tasks never use.
AGENT_FILE_LINE_BUDGET = 200

#: A section with at least this many numbered/step lines is a
#: procedure copied inline, not context.
_PROCEDURE_STEP_MIN = 8

# Style rules a linter/formatter enforces mechanically. Stating them
# in prose pays context every session for a check a tool already
# runs — and prose cannot enforce them anyway.
_LINT_LEAKAGE: tuple[re.Pattern, ...] = (
    re.compile(r"\bindent(?:ation|ed|ing)?\b[^.\n]{0,40}"
               r"\b(?:spaces?|tabs?)\b|\b(?:spaces?|tabs?)\b[^.\n]{0,40}"
               r"\bindent", re.IGNORECASE),
    re.compile(r"\bline length\b|\b\d+\s*(?:characters?|chars?|columns?)"
               r"\s+per line\b|\bwrap (?:lines|code) at\b", re.IGNORECASE),
    re.compile(r"\b(?:single|double) quotes?\b", re.IGNORECASE),
    re.compile(r"\bsemicolons?\b", re.IGNORECASE),
    re.compile(r"\btrailing (?:whitespace|commas?)\b", re.IGNORECASE),
    re.compile(r"\bimport order\b|\bsort(?:ed|ing)? imports\b|"
               r"\balphabetical(?:ly)? (?:order|imports)\b", re.IGNORECASE),
    re.compile(r"\bformat(?:ted|ting)? (?:the )?code with\b|"
               r"\bcode formatting\b", re.IGNORECASE),
)

# Advice a model already follows without being told. It reads as
# guidance but changes no decision, so it is pure per-session cost.
_GENERIC_ADVICE: tuple[re.Pattern, ...] = (
    re.compile(r"\bwrite (?:clean|readable|maintainable|high[- ]quality)"
               r" code\b|\bclean code\b", re.IGNORECASE),
    re.compile(r"\bfollow (?:the )?best practices\b", re.IGNORECASE),
    re.compile(r"\bmeaningful (?:variable |function )?names\b|"
               r"\bdescriptive (?:variable )?names\b", re.IGNORECASE),
    re.compile(r"\bkeep (?:functions|methods) (?:small|short)\b|"
               r"\bsingle responsibility\b|\bSOLID principles\b",
               re.IGNORECASE),
    re.compile(r"\bdon'?t repeat yourself\b|\bDRY principle\b",
               re.IGNORECASE),
    re.compile(r"\bhandle errors? (?:properly|gracefully|correctly)\b",
               re.IGNORECASE),
    re.compile(r"\bbe careful\b|\bthink (?:carefully|step by step)\b",
               re.IGNORECASE),
    re.compile(r"\bwrite (?:good |comprehensive )?tests? for "
               r"(?:everything|all|your|new) (?:code|changes?|features?)\b",
               re.IGNORECASE),
)

_STEP_LINE = re.compile(r"^\s*(?:\d+[.)]\s|step\s+\d+\s*[:.)]\s)",
                        re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s+(.*\S)\s*$")


def _approx_tokens(text: str) -> int:
    """Rough token cost of a text (~4 characters per token). An
    estimate for sizing a file, never a billing figure."""
    return max(1, len(text) // 4) if text else 0


def _finding(source: str, kind: str, match: str, excerpt: str,
             why: str, advice: str, line: int | None = None) -> dict:
    return {"source": source, "kind": kind, "match": match,
            "excerpt": excerpt.strip()[:160], "why": why,
            "advice": advice, "line": line}


def _substantive(line: str) -> str:
    """The comparable core of a line for duplicate detection, or ""
    for lines too trivial to count (blank, heading, fence, short)."""
    core = line.strip().lstrip("-*+> ").strip()
    if len(core) < 20 or core.startswith(("#", "```", "---", "|")):
        return ""
    return re.sub(r"\s+", " ", core).lower()


def audit_agent_text(text: str, *, source: str = "") -> list[dict]:
    """Audit one agent context file's text for bloat and leakage.

    Findings use the ``audit_text`` shape plus ``advice`` (where the
    content belongs instead) and ``line`` (1-based, or None for a
    whole-file finding). Kinds: ``oversized``, ``lint-leakage``,
    ``generic-advice``, ``duplicated-line``, ``inline-procedure``.
    Matching is deliberately narrow: boundaries, expensive
    commands, generated-file warnings, and unusual conventions —
    the content a context file is for — are not flagged."""
    text = text or ""
    lines = text.splitlines()
    findings: list[dict] = []

    if len(lines) > AGENT_FILE_LINE_BUDGET:
        findings.append(_finding(
            source, "oversized",
            f"{len(lines)} lines (~{_approx_tokens(text)} tokens)",
            f"{len(lines)} lines, over the ~{AGENT_FILE_LINE_BUDGET}-line "
            "budget for a context file",
            "the whole file is read every session, so length past "
            "the budget is a per-session tax on every task",
            "keep what a model cannot infer (expensive commands, "
            "generated files, boundaries, safety rules, unusual "
            "conventions); move procedures to an on-demand skill or "
            "doc and must-hold rules to tests/hooks/permissions; "
            "archive the old file before deleting anything"))

    seen: dict[str, list[int]] = {}
    for i, raw in enumerate(lines, 1):
        for pattern in _LINT_LEAKAGE:
            m = pattern.search(raw)
            if m:
                findings.append(_finding(
                    source, "lint-leakage", m.group(0), raw,
                    "a style rule a linter or formatter enforces; "
                    "prose pays context for it and still cannot "
                    "enforce it",
                    "move it to the linter/formatter config, where "
                    "it is checked mechanically, and delete the line",
                    line=i))
                break
        for pattern in _GENERIC_ADVICE:
            m = pattern.search(raw)
            if m:
                findings.append(_finding(
                    source, "generic-advice", m.group(0), raw,
                    "generic advice a model follows without being "
                    "told; it changes no decision in this project",
                    "delete it, or replace it with the project-"
                    "specific fact it was gesturing at; archive "
                    "before deleting if unsure",
                    line=i))
                break
        core = _substantive(raw)
        if core:
            seen.setdefault(core, []).append(i)

    for core, where in seen.items():
        if len(where) > 1:
            findings.append(_finding(
                source, "duplicated-line",
                f"repeated on lines {', '.join(map(str, where))}",
                lines[where[0] - 1],
                "the same instruction stated more than once; "
                "duplicates drift apart as the file is edited",
                "keep one copy, in the section a reader looks in "
                "first, and delete the rest",
                line=where[0]))

    # Long inline procedures: a heading section (or the preamble
    # before the first heading) carrying many numbered steps.
    sections: list[tuple[str, int, list[int]]] = []
    title, start, steps = "(preamble)", 1, []
    for i, raw in enumerate(lines, 1):
        heading = _HEADING.match(raw)
        if heading:
            sections.append((title, start, steps))
            title, start, steps = heading.group(1), i, []
        elif _STEP_LINE.match(raw):
            steps.append(i)
    sections.append((title, start, steps))
    for title, start, steps in sections:
        if len(steps) >= _PROCEDURE_STEP_MIN:
            findings.append(_finding(
                source, "inline-procedure",
                f"{len(steps)} numbered steps under {title!r}",
                lines[start - 1] if lines else title,
                "a long procedure copied inline is paid for in "
                "every session, including the ones that never "
                "run it, and goes stale where it sits",
                "move it to an on-demand skill or doc and leave a "
                "one-line pointer here; archive before deleting "
                "the inline copy",
                line=start))
    return findings


def find_agent_files(directory: str | Path) -> list[Path]:
    """The known agent context files present in a directory."""
    root = Path(directory)
    return [root / name for name in AGENT_FILE_NAMES
            if (root / name).is_file()]


def audit_agent_file(path: str | Path) -> list[dict]:
    """Audit one agent context file on disk."""
    p = Path(path)
    return audit_agent_text(p.read_text(encoding="utf-8", errors="replace"),
                            source=str(p))


def audit_agent_files(directory: str | Path) -> list[dict]:
    """Audit every known agent context file in a directory.

    Per-file findings, plus ``duplicated-line`` findings for a
    substantive line repeated across different files (two harnesses'
    files saying the same thing drift the same way duplicates
    within one file do). No files present means no findings."""
    findings: list[dict] = []
    across: dict[str, dict[str, int]] = {}
    for path in find_agent_files(directory):
        text = path.read_text(encoding="utf-8", errors="replace")
        findings.extend(audit_agent_text(text, source=str(path)))
        for i, raw in enumerate(text.splitlines(), 1):
            core = _substantive(raw)
            if core:
                across.setdefault(core, {}).setdefault(str(path), i)
    for core, where in across.items():
        if len(where) > 1:
            first = next(iter(where))
            findings.append(_finding(
                first, "duplicated-line",
                "repeated across " + ", ".join(sorted(where)),
                core,
                "the same instruction in more than one context "
                "file; the copies drift apart as each is edited",
                "keep it in one file and point the others at it, "
                "or accept the duplication knowingly",
                line=where[first]))
    return findings
