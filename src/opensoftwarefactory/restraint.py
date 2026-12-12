"""Change-restraint report for a run's diff (v0.5.8).

Reuse first, smallest change that works: a change is restrained
not when it adds few lines, but when the risky logic it touches
ships with a test that would catch it breaking. This module
measures that from the unified diff the factory already builds
for the critic, deterministically — no model call, no new gate.

``analyze_diff`` is a pure function of the diff text. It reports
files changed, lines added/removed, whether test files were
touched, and which risky areas the change touched, by small
documented path/keyword heuristics. The verdict is a warning
("risky logic changed without a test change") or "ok". It is a
report for the human and context for the critic — never a
blocking gate, and never proof: a keyword match can be a comment,
a renamed file can hide a rewrite, and a touched test file may
not test the risky line. Honest label: heuristic.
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
        "heuristic": True,
    }
