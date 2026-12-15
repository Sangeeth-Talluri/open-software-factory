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

Agent config files are code, not documentation. Settings files can
carry hooks that run scripts when a session starts or a tool fires,
editor task files define commands (some run when a folder opens),
always-apply rule files steer every task and can tell an agent to
run scripts, and a large file landing under ``.github/`` can hide
CI behaviour nobody reviewed. ``audit_executable_config`` flags
that surface as ``config-as-code`` findings: review it like a CI
workflow, stop-and-ask before opening an unfamiliar repo in an
agent, and judge how new a file is by push times, not commit dates
(commit dates can be backdated; push times cannot be rewritten the
same way). Advisory only, like the rest of this module — presence
is flagged so a human looks, not because presence is wrong.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = [
    "AGENT_FILE_LINE_BUDGET",
    "AGENT_FILE_NAMES",
    "ANTI_PATTERNS",
    "EXECUTABLE_CONFIG_FILES",
    "LARGE_GITHUB_FILE_BYTES",
    "audit_agent_file",
    "audit_agent_files",
    "audit_agent_text",
    "audit_executable_config",
    "audit_executable_config_file",
    "audit_text",
    "audit_shipped_prompts",
    "find_agent_files",
    "find_executable_config_files",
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
    """Audit one file on disk: executable config gets the
    ``config-as-code`` check, anything else the context-file
    bloat/leakage check."""
    p = Path(path)
    if _is_executable_config_path(p):
        return audit_executable_config_file(p)
    return audit_agent_text(p.read_text(encoding="utf-8", errors="replace"),
                            source=str(p))


def audit_agent_files(directory: str | Path) -> list[dict]:
    """Audit every known agent context file in a directory.

    Per-file findings, plus ``duplicated-line`` findings for a
    substantive line repeated across different files (two harnesses'
    files saying the same thing drift the same way duplicates
    within one file do), plus ``config-as-code`` findings for the
    directory's executable agent config (settings/task/rule files
    and large ``.github/`` files). No files present means no
    findings."""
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
    findings.extend(audit_executable_config(directory))
    return findings


# -- executable agent config: config files are code -------------------
#
# Settings, task, and rule files an agent/editor loads from a repo
# can run scripts or steer every task before a human reads a line
# of the project. The audit flags their presence (and, where it can
# parse them, the entries that execute) so they get the same review
# a CI workflow gets. Deterministic and read-only: JSON is parsed
# defensively, invalid JSON is a finding rather than a crash, and
# nothing here runs, edits, or deletes anything.

#: Config files that can carry executable entries, relative to a
#: project directory. Rule files under ``.cursor/rules/`` and large
#: files under ``.github/`` are found by walking those directories.
EXECUTABLE_CONFIG_FILES: tuple[str, ...] = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".gemini/settings.json",
    ".vscode/tasks.json",
)

#: A file under ``.github/`` at least this large is flagged: big
#: enough to hide CI behaviour or a payload in plain sight, and to
#: defeat the skim a reviewer gives a config change.
LARGE_GITHUB_FILE_BYTES = 32 * 1024

_CONFIG_ADVICE = (
    "review it like a CI workflow before trusting it; "
    "stop-and-ask before opening an unfamiliar repo in an agent "
    "or editor that auto-loads this config; when judging how new "
    "it is, check push times, not commit dates (commit dates can "
    "be backdated)")

# A rule file telling the agent to run something. Narrow on
# purpose: a script invocation, not any mention of a tool name.
_RULE_SCRIPT = re.compile(
    r"(?:^|[\s`'\"])(?:bash|sh|zsh|python3?|node|deno|bun|ruby|perl|"
    r"powershell|pwsh|curl|wget|npm|pnpm|yarn|make)\s+"
    r"[^\s`'\"]+|\./[A-Za-z0-9_./-]+|\|\s*(?:sh|bash)\b",
    re.IGNORECASE | re.MULTILINE)

_ALWAYS_APPLY = re.compile(r"^\s*alwaysApply\s*:\s*true\s*$",
                           re.IGNORECASE | re.MULTILINE)


def _short(value: object, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _line_of(text: str, needle: str) -> int | None:
    for i, raw in enumerate(text.splitlines(), 1):
        if needle in raw:
            return i
    return None


def _executable_entries(data: object) -> list[str]:
    """The entries in parsed config JSON that run something, as
    short human labels, in deterministic (sorted-key) order: hook
    events and their commands, MCP servers, editor tasks and any
    run-on-folder-open trigger."""
    entries: list[str] = []

    def walk(node: object, trail: tuple[str, ...]) -> None:
        if isinstance(node, dict):
            for key in sorted(node, key=str):
                value = node[key]
                if key == "hooks" and isinstance(value, dict):
                    for event in sorted(value, key=str):
                        entries.append(f"hook {event}")
                        walk(value[event], trail + (str(key), str(event)))
                elif key == "command" and isinstance(value, str):
                    entries.append(f"command {_short(value)!r}")
                elif key == "mcpServers" and isinstance(value, dict):
                    for name in sorted(value, key=str):
                        entries.append(f"MCP server {name}")
                        walk(value[name], trail + (str(key), str(name)))
                elif key == "runOn" and isinstance(value, str):
                    entries.append(f"runOn {value}")
                elif key == "label" and "tasks" in trail \
                        and isinstance(value, str):
                    entries.append(f"task {value}")
                    walk(value, trail + (str(key),))
                else:
                    walk(value, trail + (str(key),))
        elif isinstance(node, list):
            for item in node:
                walk(item, trail)

    walk(data, ())
    # Dedupe keeping first occurrence; cap so one huge config
    # cannot flood the report.
    seen: list[str] = []
    for entry in entries:
        if entry not in seen:
            seen.append(entry)
    if len(seen) > 8:
        seen = seen[:8] + [f"+{len(seen) - 8} more"]
    return seen


def _config_finding(source: str, match: str, excerpt: str, why: str,
                    line: int | None = None) -> dict:
    return _finding(source, "config-as-code", match, excerpt, why,
                    _CONFIG_ADVICE, line=line)


def audit_executable_config_file(path: str | Path) -> list[dict]:
    """Audit one executable-config file on disk.

    Always returns exactly one ``config-as-code`` finding — the
    point is that a human reviews the file — describing what in it
    can run: hook events/commands, MCP servers, tasks, an
    always-apply rule, script invocations a rule asks for, or a
    large ``.github/`` file. Invalid JSON is reported as such
    instead of raising."""
    p = Path(path)
    source = str(p)
    parts = p.parts

    if ".github" in parts:
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        return [_config_finding(
            source,
            f"large file under .github/ ({size} bytes)",
            f"{size} bytes, at or over the "
            f"{LARGE_GITHUB_FILE_BYTES}-byte flag threshold",
            "a large file under .github/ can carry CI behaviour "
            "or a payload that a skim review misses; config that "
            "runs in CI is code, however it is labelled")]

    text = p.read_text(encoding="utf-8", errors="replace")

    if ".cursor" in parts and "rules" in parts:
        always = bool(_ALWAYS_APPLY.search(text))
        scripts = [_short(m.group(0).strip("`'\" "))
                   for m in _RULE_SCRIPT.finditer(text)]
        scripts = list(dict.fromkeys(scripts))[:4]
        match = ("always-apply agent rule" if always
                 else "agent rule file")
        if scripts:
            match += "; asks the agent to run: " + ", ".join(scripts)
        return [_config_finding(
            source, match,
            text.splitlines()[0] if text.splitlines() else match,
            "rule files are loaded as instructions"
            + (" on every task (always-apply), so they steer the "
               "agent before any project code is read"
               if always else
               " whenever they match, steering the agent before "
               "project code is read")
            + ("; a rule that names scripts turns instruction "
               "into execution" if scripts else ""),
            line=_line_of(text, "alwaysApply") if always else None)]

    # JSON config: agent settings or editor tasks.
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as exc:
        detail = getattr(exc, "msg", str(exc))
        lineno = getattr(exc, "lineno", None)
        return [_config_finding(
            source,
            f"invalid JSON ({detail}"
            + (f", line {lineno}" if lineno else "") + ")",
            text.splitlines()[lineno - 1] if lineno
            and lineno <= len(text.splitlines()) else "",
            "config that does not parse cannot be reviewed for "
            "what it runs, and a lenient loader may still act on "
            "parts of it",
            line=lineno)]
    entries = _executable_entries(data)
    kind_label = ("editor task file" if p.name == "tasks.json"
                  else "agent settings file")
    if entries:
        match = f"{kind_label} with executable entries: " \
                + "; ".join(entries)
        why = ("hooks, MCP servers, and tasks in config run "
               "scripts with the user's privileges — on session "
               "start, on tool events, or when a folder opens — "
               "before the project's own code is reviewed")
    else:
        match = f"{kind_label} present (no hook/command entries found)"
        why = ("agent/editor config is loaded automatically and "
               "can gain executable entries in any later change; "
               "its presence is the review trigger, even when "
               "today's contents look inert")
    line = None
    for needle in ("SessionStart", '"hooks"', '"command"', '"runOn"'):
        line = _line_of(text, needle)
        if line:
            break
    return [_config_finding(source, match,
                            text.splitlines()[line - 1] if line else match,
                            why, line=line)]


def find_executable_config_files(directory: str | Path) -> list[Path]:
    """Executable-config files present in a directory, in
    deterministic order: known settings/task files, then rule
    files under ``.cursor/rules/`` sorted by path, then large
    files under ``.github/`` sorted by path. Symlinks are not
    followed into the walked directories."""
    root = Path(directory)
    found = [root / name for name in EXECUTABLE_CONFIG_FILES
             if (root / name).is_file()]
    rules = root / ".cursor" / "rules"
    if rules.is_dir():
        found += sorted(
            (p for p in rules.rglob("*")
             if p.is_file() and not p.is_symlink()),
            key=lambda p: p.relative_to(root).as_posix())
    github = root / ".github"
    if github.is_dir():
        large = []
        for p in github.rglob("*"):
            if p.is_file() and not p.is_symlink():
                try:
                    if p.stat().st_size >= LARGE_GITHUB_FILE_BYTES:
                        large.append(p)
                except OSError:
                    continue
        found += sorted(large,
                        key=lambda p: p.relative_to(root).as_posix())
    return found


def audit_executable_config(directory: str | Path) -> list[dict]:
    """``config-as-code`` findings for every executable-config
    file in a directory. None present means no findings."""
    findings: list[dict] = []
    for path in find_executable_config_files(directory):
        findings.extend(audit_executable_config_file(path))
    return findings


def _is_executable_config_path(path: Path) -> bool:
    """Whether a single file handed to the audit is executable
    config rather than a context file, judged by its path (a lone
    settings/tasks file counts: the user pointed at it)."""
    parts = path.parts
    if ".cursor" in parts and "rules" in parts:
        return True
    if ".github" in parts:
        try:
            return path.stat().st_size >= LARGE_GITHUB_FILE_BYTES
        except OSError:
            return False
    if path.name == "tasks.json" and ".vscode" in parts:
        return True
    if path.name in ("settings.json", "settings.local.json") and (
            ".claude" in parts or ".gemini" in parts
            or len(parts) == 1):
        return True
    return path.name == "tasks.json" and len(parts) == 1
