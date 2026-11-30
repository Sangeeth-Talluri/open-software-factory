"""Wider intake: turn outside signals into DRAFT work items.

The factory in the Copilot Cowork article does not only build what
someone hand-writes a spec for — it also *notices* work: open issues,
a failing check, a file that has grown past its size budget. This
module implements that noticing, deterministically:

- **No model judgment.** Every source here is a plain rule — a label
  query, an exit code, a line count. Nothing is triaged, ranked, or
  reworded by an LLM.
- **Intake creates drafts, never work.** Each source writes a draft
  spec *skeleton* into the specs directory for a human to complete.
  Intake never registers an item as runnable and never runs a build.
- **Drafts cannot run unedited.** Draft specs are intentionally
  incomplete — ``areas``/``acceptance`` are marked ``TODO`` and the
  "how we will know" / "must not break" sections are bare ``TODO``
  stubs — so the spec gate in :func:`opensoftwarefactory.items.parse_spec`
  refuses them until a human fills them in. That refusal is the
  point: an intake draft is a suggestion, not an instruction.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .checks import run_command
from .errors import IntakeError, IntakeUnavailable

# A command runner with the same shape as checks.run_command:
# (argv, cwd, timeout) -> (exit_code | None, combined_output).
# Injectable so tests can feed canned results without a real `gh`,
# a real CI command, or any network.
Runner = Callable[[list[str], Path, float], "tuple[int | None, str]"]

_SKIP_DIRS = {".git", ".osf", ".venv", "__pycache__", "node_modules"}


@dataclass
class DraftItem:
    """A draft spec skeleton written by an intake source."""

    id: str
    title: str
    source: str  # "github" | "ci" | "size"
    spec_path: Path
    evidence: str


def _slugify(text: str, *, fallback: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or fallback


def _yaml_scalar(value: str) -> str:
    """Quote a string so it is safe as a YAML scalar (JSON quoting is
    valid YAML double-quoted style for the values used here)."""
    return json.dumps(value)


def _write_draft(
    specs_dir: Path,
    filename: str,
    item_id: str,
    title: str,
    areas: list[str],
    what: str,
    evidence: str,
) -> Path | None:
    """Write one draft spec skeleton. Returns the path, or None when
    a file with that name already exists (drafts are never
    overwritten — a human may already be editing the earlier one).

    The skeleton is deliberately incomplete: unless the caller
    prefilled a field with real content, ``acceptance`` stays
    ``TODO`` and the last two required sections are bare ``TODO``
    stubs, so :func:`opensoftwarefactory.items.parse_spec` refuses
    the draft until a human completes it.
    """
    specs_dir.mkdir(parents=True, exist_ok=True)
    path = specs_dir / filename
    if path.exists():
        return None
    areas_yaml = ", ".join(
        a if a == "TODO" else _yaml_scalar(a) for a in areas
    )
    text = f"""\
---
id: {item_id}
title: {_yaml_scalar(title)}
areas: [{areas_yaml}]
acceptance: "TODO"
---

# {title}

## What the change does

{what}

## How we will know it works

TODO

## What it must not break

TODO
"""
    path.write_text(text, encoding="utf-8")
    return path


def intake_github(
    *,
    repo: Path,
    specs_dir: Path,
    label: str = "osf",
    runner: Runner = run_command,
    limit: int = 20,
) -> list[DraftItem]:
    """Draft one spec per open GitHub issue carrying ``label``.

    Uses the ``gh`` CLI (read-only ``issue list``). A missing ``gh``
    raises :class:`IntakeUnavailable`; a failed call or malformed
    JSON raises :class:`IntakeError`. Issues whose draft file already
    exists are skipped, not overwritten.
    """
    argv = [
        "gh", "issue", "list",
        "--label", label,
        "--limit", str(limit),
        "--json", "number,title,body,url",
    ]
    code, output = runner(argv, repo, 120.0)
    if code is None:
        raise IntakeUnavailable(
            "gh CLI not found on PATH — install GitHub CLI "
            "(https://cli.github.com) to use GitHub intake"
        )
    if code != 0:
        raise IntakeError(
            f"gh issue list failed with exit code {code}: {output[-500:].strip()}"
        )
    try:
        issues = json.loads(output)
    except json.JSONDecodeError as exc:
        raise IntakeError(f"gh issue list returned malformed JSON: {exc}") from exc
    if not isinstance(issues, list):
        raise IntakeError("gh issue list returned JSON that is not a list")

    drafts: list[DraftItem] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        number = issue.get("number")
        title = str(issue.get("title") or "").strip() or f"Issue {number}"
        body = str(issue.get("body") or "").strip()
        url = str(issue.get("url") or "")
        item_id = f"gh-{number}"
        slug = _slugify(title, fallback=f"issue-{number}")
        what = body or title
        if url:
            what = f"{what}\n\nSource: {url}"
        path = _write_draft(
            specs_dir,
            f"gh-{number}-{slug}.md",
            item_id,
            title,
            ["TODO"],
            what,
            url,
        )
        if path is None:
            continue  # draft already exists — leave the human's copy alone
        drafts.append(
            DraftItem(id=item_id, title=title, source="github",
                      spec_path=path, evidence=url)
        )
    return drafts


def intake_ci(
    *,
    repo: Path,
    specs_dir: Path,
    command: str,
    runner: Runner = run_command,
) -> list[DraftItem]:
    """Draft one spec when a CI/check command fails.

    The command is split with :func:`shlex.split` and run in ``repo``
    with no shell. Exit code 0 means the check passes: no failure, no
    item, an empty list. Any other outcome (non-zero exit, or the
    command not running at all) produces exactly one draft quoting
    the command and the tail of its output as evidence. Repeated
    failures get suffixed files (``ci-failing-check-2.md``, ...) so
    earlier drafts are never overwritten.
    """
    argv = shlex.split(command)
    if not argv:
        raise IntakeError("CI intake command is empty")
    code, output = runner(argv, repo, 600.0)
    if code == 0:
        return []

    tail = output[-1500:]
    filename = "ci-failing-check.md"
    n = 2
    while (specs_dir / filename).exists():
        filename = f"ci-failing-check-{n}.md"
        n += 1
    title = "Fix failing CI check"
    what = (
        f"The check command `{command}` failed"
        + (f" with exit code {code}." if code is not None
           else " (the command could not be run).")
        + f"\n\nOutput (tail):\n\n```\n{tail}\n```"
    )
    path = _write_draft(
        specs_dir, filename, "ci-failing-check", title, ["TODO"], what, tail
    )
    if path is None:  # pragma: no cover - filename was just checked free
        return []
    return [
        DraftItem(id="ci-failing-check", title=title, source="ci",
                  spec_path=path, evidence=tail)
    ]


def intake_size(
    *,
    repo: Path,
    specs_dir: Path,
    budget_lines: int = 1000,
    extensions: tuple = (".py", ".js", ".ts", ".go", ".rs", ".java", ".rb", ".md"),
) -> list[DraftItem]:
    """Draft one spec per file that has grown past ``budget_lines``.

    Walks ``repo`` skipping VCS/virtualenv/cache directories. The
    draft's ``areas`` is the one field intake can complete honestly —
    the oversized file itself — so it is prefilled with the file's
    relative path; everything else stays ``TODO`` for a human.
    Drafts are sorted by line count, biggest first.
    """
    exts = {e.lower() for e in extensions}
    oversized: list[tuple[int, str, Path]] = []
    for dirpath, dirnames, filenames in _walk(repo):
        for name in filenames:
            fpath = dirpath / name
            if fpath.suffix.lower() not in exts:
                continue
            try:
                with fpath.open("r", encoding="utf-8", errors="ignore") as fh:
                    count = sum(1 for _ in fh)
            except OSError:
                continue
            if count > budget_lines:
                rel = fpath.relative_to(repo).as_posix()
                oversized.append((count, rel, fpath))
    oversized.sort(key=lambda t: (-t[0], t[1]))

    drafts: list[DraftItem] = []
    for count, rel, _fpath in oversized:
        slug = _slugify(rel, fallback="file")
        item_id = f"size-{slug}"
        title = f"Split oversized file {rel}"
        evidence = f"{rel}: {count} lines > budget {budget_lines}"
        what = (
            f"The file `{rel}` has {count} lines, over the budget of "
            f"{budget_lines} lines.\n\n"
            "Refactor to split responsibilities without behavior "
            "change: move coherent groups of definitions into new "
            "modules/files and keep the existing public surface "
            "working exactly as before."
        )
        path = _write_draft(
            specs_dir, f"size-{slug}.md", item_id, title, [rel], what, evidence
        )
        if path is None:
            continue
        drafts.append(
            DraftItem(id=item_id, title=title, source="size",
                      spec_path=path, evidence=evidence)
        )
    return drafts


def _walk(repo: Path):
    """os.walk wrapper that prunes skipped directories in place."""
    import os

    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        yield Path(dirpath), dirnames, filenames
