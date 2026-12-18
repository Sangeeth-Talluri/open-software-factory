"""Change-restraint report for a run's diff (v0.5.8, v0.5.15).

Reuse first, smallest change that works: a change is restrained
not when it adds few lines, but when the risky logic it touches
ships with a test that would catch it breaking. This module
measures that from the unified diff the factory already builds
for the critic, deterministically — no model call, no new gate.

``analyze_diff`` is a pure function of the diff text. It reports
files changed, lines added/removed, whether test files were
touched, and which risky areas the change touched, by small
documented path/keyword heuristics. The verdict is a warning
("risky logic changed without a test change") or "ok". It also
classifies the change's reversibility (v0.5.15): move fast where
recovery is easy, slow down where it is not. ``reversible`` means
reverting the code undoes the change; ``hard-to-reverse`` means
some part's effect survives a revert once it has shipped or run
(a deletion, a migration, a charge, an exposed secret);
``unknown`` means the diff carried no usable evidence, and is
never silently reported as reversible. It is a report for the
human and context for the critic — never a blocking gate, and
never proof: a keyword match can be a comment, a renamed file
can hide a rewrite, and a touched test file may not test the
risky line. Honest label: heuristic.
"""

from __future__ import annotations

import re

# Risky areas and the path tokens / changed-line keywords that
# mark them. Deliberately small: each area is a place where a
# quiet break costs real money, data, or trust. Matching is on
# the lowercased file path and on added/removed line content.
# Test files and prose (.md/.txt/.rst) never mark an area — a
# test *about* auth, or a doc mentioning payments, is not risky
# logic changing.
RISKY_AREAS: dict[str, tuple[str, ...]] = {
    "auth": ("auth", "login", "logout", "session", "password",
             "permission", "oauth", "rbac"),
    "payment/money": ("payment", "billing", "charge", "invoice",
                      "refund", "checkout", "pricing"),
    "deletion": ("delete from", "drop table", "drop column",
                 "shutil.rmtree", "os.remove", "os.unlink",
                 "purge"),
    "migration/schema": ("migration", "migrate", "schema",
                         "alter table", "create table"),
    "concurrency": ("lock", "mutex", "semaphore", "threading",
                    "race condition", "atomic"),
    "untrusted-input parsing": ("pickle", "deserialize",
                                "unmarshal", "eval(", "exec(",
                                "subprocess", "shell=true"),
    "secrets/credentials": ("secret", "credential", "api_key",
                            "apikey", "private_key"),
}

# Risky areas whose effect a code revert does not undo once the
# change has shipped or run, and what exactly survives the revert.
# The other risky areas (auth, concurrency, untrusted-input
# parsing) are still risky, but reverting the code restores the
# prior behavior, so they classify as reversible-with-care.
IRREVERSIBLE_AREAS: dict[str, str] = {
    "deletion": "data or files deleted once this runs are not "
                "restored by reverting the code",
    "migration/schema": "a migration that has run is not undone "
                        "by reverting the code; it needs a "
                        "down-migration or a restore",
    "payment/money": "charges or refunds already issued are not "
                     "undone by reverting the code",
    "secrets/credentials": "a secret exposed by this change "
                           "stays exposed after a revert; it "
                           "must be rotated",
}

_TEST_PARTS = {"tests", "test", "spec", "__tests__"}
_PROSE_SUFFIXES = (".md", ".txt", ".rst")


def is_test_path(path: str) -> bool:
    """A path that looks like a test file, by directory or name."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if any(p in _TEST_PARTS for p in parts[:-1]):
        return True
    name = parts[-1].lower() if parts else ""
    return (name.startswith("test_") or "_test." in name
            or ".test." in name or name.endswith("_spec.rb")
            or "_spec." in name)


def _strip_prefix(path: str) -> str:
    path = path.strip().strip('"')
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def classify_reversibility(risky_areas: dict,
                           has_evidence: bool) -> tuple[str, list[str], str]:
    """Reversibility of a change, from its risky areas.

    Returns ``(reversibility, irreversible_areas, note)`` where
    reversibility is ``reversible``, ``hard-to-reverse``, or
    ``unknown``. ``has_evidence`` is False when the diff carried
    nothing usable (empty or unparseable): with no evidence the
    honest answer is ``unknown``, never silently ``reversible`` —
    unless an irreversible area was still detected, which is
    evidence enough to slow down. The note says in plain English
    what a revert would not undo and what extra care is warranted.
    """
    irreversible = sorted(a for a in risky_areas
                          if a in IRREVERSIBLE_AREAS)
    if irreversible:
        consequences = "; ".join(IRREVERSIBLE_AREAS[a]
                                 for a in irreversible)
        care = ["a human should review this part before it is kept"]
        if {"deletion", "migration/schema"} & set(irreversible):
            care.append("have a backup and a rollback/restore plan "
                        "before it runs")
        if "secrets/credentials" in irreversible:
            care.append("plan to rotate any credential it touches")
        note = (f"Hard to reverse: {consequences}. Extra care: "
                + "; ".join(care) + ".")
        return "hard-to-reverse", irreversible, note
    if not has_evidence:
        return ("unknown", [],
                "Reversibility unknown: the diff carried no usable "
                "evidence (empty or unparseable), so this must not "
                "be treated as reversible. Check what actually "
                "changed before keeping it.")
    if risky_areas:
        areas = ", ".join(sorted(risky_areas))
        return ("reversible", [],
                f"Reversible but risky ({areas}): reverting the "
                "code restores the prior behavior, so recovery is "
                "a revert — but a break here still costs trust or "
                "correctness until it is noticed, so it warrants "
                "care: a test that would catch it breaking and a "
                "close review before it is kept.")
    return ("reversible", [],
            "Reversible: no risky areas detected, so reverting "
            "the code undoes this change. Normal checks are "
            "enough; move fast.")


def analyze_diff(diff_text: str) -> dict:
    """Structured restraint report for one unified diff.

    Counts only hunk lines (``+``/``-`` after an ``@@`` header),
    so file headers and any non-diff text around the diff — the
    critic bundle appends current file contents after the diff —
    never inflate the numbers. A deleted file (``+++ /dev/null``)
    marks the deletion area. Returns a JSON-serializable dict.
    """
    files: list[str] = []
    deleted: list[str] = []
    added = removed = 0
    # Per-file changed-line text, for keyword matching.
    changed_lines: dict[str, list[str]] = {}
    current: str | None = None
    old_path: str | None = None
    in_hunk = False

    def note(path: str | None) -> str | None:
        if path and path != "/dev/null" and path not in files:
            files.append(path)
        return path

    for line in (diff_text or "").splitlines():
        if re.match(r"--- .* \(current content\) ---$", line):
            # The critic bundle's appended file contents start
            # here; nothing after this header is diff.
            break
        if line.startswith("diff --git "):
            in_hunk = False
            current = old_path = None
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            if m:
                old_path = m.group(1)
                current = note(m.group(2))
            continue
        if line.startswith("--- ") and not in_hunk:
            old_path = _strip_prefix(line[4:])
            continue
        if line.startswith("+++ ") and not in_hunk:
            new_path = _strip_prefix(line[4:])
            if new_path == "/dev/null":
                # Deleted file: it counts under its old path, and
                # deletion is itself a risky area.
                current = note(old_path)
                if current and current not in deleted:
                    deleted.append(current)
            else:
                current = note(new_path)
            continue
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk or current is None:
            continue
        if line.startswith("+"):
            added += 1
            changed_lines.setdefault(current, []).append(line[1:])
        elif line.startswith("-"):
            removed += 1
            changed_lines.setdefault(current, []).append(line[1:])

    test_files = [f for f in files if is_test_path(f)]
    risky: dict[str, list[str]] = {}
    for path in files:
        if is_test_path(path) or path.lower().endswith(_PROSE_SUFFIXES):
            continue
        haystack = (path.lower() + "\n"
                    + "\n".join(changed_lines.get(path, [])).lower())
        for area, keywords in RISKY_AREAS.items():
            if any(k in haystack for k in keywords):
                risky.setdefault(area, []).append(path)
    if deleted:
        for path in deleted:
            if not is_test_path(path):
                risky.setdefault("deletion", [])
                if path not in risky["deletion"]:
                    risky["deletion"].append(path)

    warning = bool(risky) and not test_files
    # Evidence means the diff actually showed a change: at least
    # one file with changed lines, or a deleted file. File headers
    # alone (a binary or mode-only change, or text that never
    # parsed as a diff) prove nothing about reversibility.
    has_evidence = bool(added or removed or deleted)
    reversibility, irreversible_areas, note = classify_reversibility(
        risky, has_evidence)
    return {
        "files_changed": files,
        "file_count": len(files),
        "files_deleted": deleted,
        "lines_added": added,
        "lines_removed": removed,
        "test_files": test_files,
        "tests_touched": bool(test_files),
        "risky_areas": {a: risky[a] for a in sorted(risky)},
        "verdict": "warning" if warning else "ok",
        "message": ("risky logic changed without a test change"
                    if warning else "ok"),
        "reversibility": reversibility,
        "irreversible_areas": irreversible_areas,
        "reversibility_note": note,
        "heuristic": True,
    }
