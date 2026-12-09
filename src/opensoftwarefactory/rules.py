"""Learnings live in the repo: a directory of rule files.

Every run loads the project's ``rules/*.md`` into the builder's and
the critic's context. When a run learns something, it does not keep it
in a chat log — the run's report *proposes* a new rule, and a human
(or a later run) promotes it into the rules directory.
"""

from __future__ import annotations

from pathlib import Path

# Skill and agent loaders cap frontmatter (Claude Code refuses to
# load a skill, command, or agent whose frontmatter exceeds 64 KB).
# Rule files and spec files are this factory's loadable text, so
# the same cap is checked here: a file whose frontmatter crosses it
# would silently not load somewhere downstream.
MAX_FRONTMATTER_BYTES = 64 * 1024


def frontmatter_size(text: str) -> int:
    """Byte size (UTF-8) of a text's leading ``---`` frontmatter
    block, delimiters included; 0 when the text opens with no
    frontmatter. An unclosed block counts in full — it is all
    frontmatter as far as any loader is concerned."""
    if not text.startswith("---"):
        return 0
    end = text.find("\n---", 3)
    if end == -1:
        return len(text.encode("utf-8"))
    return len(text[: end + 4].encode("utf-8"))


def oversized_frontmatter(text: str, *,
                          limit: int = MAX_FRONTMATTER_BYTES) -> bool:
    """True when the text's frontmatter exceeds ``limit`` bytes."""
    return frontmatter_size(text) > limit


def rule_file_warnings(rules_dir: str | Path | None, *,
                       limit: int = MAX_FRONTMATTER_BYTES) -> list[str]:
    """One loud warning per rule file whose frontmatter exceeds
    the loader cap. Rule files still load (they are the operator's
    own text), but an oversized block would be refused by a capped
    loader, so the warning names the file, its size, and the fix."""
    if not rules_dir:
        return []
    d = Path(rules_dir)
    if not d.is_dir():
        return []
    warnings: list[str] = []
    for f in sorted(d.glob("*.md")):
        size = frontmatter_size(f.read_text(encoding="utf-8"))
        if size > limit:
            warnings.append(
                f"rule file {f.name} has {size} bytes of frontmatter, "
                f"over the {limit}-byte loader cap — capped loaders "
                "refuse files like this; move the detail into the body")
    return warnings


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
