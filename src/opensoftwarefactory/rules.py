"""Learnings live in the repo: a directory of rule files.

Every run loads the project's ``rules/*.md`` into the builder's and
the critic's context. When a run learns something, it does not keep it
in a chat log — the run's report *proposes* a new rule, and a human
(or a later run) promotes it into the rules directory.
"""

from __future__ import annotations

from pathlib import Path


def load_rules(rules_dir: str | Path | None) -> str:
    """Concatenate all rule files into one context block."""
    if not rules_dir:
        return ""
    d = Path(rules_dir)
    if not d.is_dir():
        return ""
    chunks: list[str] = []
    for f in sorted(d.glob("*.md")):
        text = f.read_text(encoding="utf-8").strip()
        if text:
            chunks.append(f"### Rule file: {f.name}\n\n{text}")
    if not chunks:
        return ""
    return "## Project rules (from the repo's rules/ directory)\n\n" + "\n\n".join(chunks)


def list_rule_files(rules_dir: str | Path | None) -> list[str]:
    if not rules_dir:
        return []
    d = Path(rules_dir)
    if not d.is_dir():
        return []
    return [f.name for f in sorted(d.glob("*.md"))]
