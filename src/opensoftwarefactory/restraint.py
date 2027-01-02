"""Change-restraint report for a run's diff (v0.5.8, v0.5.15,
v0.5.16, v0.5.31).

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
never silently reported as reversible. Review scrutiny scales
with that classification (v0.5.16): one review seat for a small
reversible change, two (standard) for a risky or larger
reversible change, three seated upfront for a hard-to-reverse
change, and ``unproven`` — at least standard, never single-seat
— when reversibility is unknown. The derivation is mechanical
and calls no model: the factory seats its one critic, records
required versus actually seated, and labels coverage
``degraded`` when fewer seats were seated than required, rather
than claiming the full scrutiny happened. When the spec's
declared areas are passed in (v0.5.31), the report also names
the files changed or deleted outside that declared scope, so an
out-of-scope narrowing or deletion leaves a visible decision
record that needs a stated reason — still a warning, never a
gate. It is a report for
the human and context for the critic — never a blocking gate,
and never proof: a keyword match can be a comment, a renamed
file can hide a rewrite, and a touched test file may not test
the risky line. Honest label: heuristic.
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

# A reversible change earns single-seat (light) scrutiny only
# when it is also small: at most this many files and changed
# lines, and no risky areas. Anything larger, or risky at all,
# is standard scrutiny. The bounds are deliberately plain so a
# reader can check the derivation by eye.
SMALL_MAX_FILES = 3
SMALL_MAX_LINES = 100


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


def derive_review_scrutiny(reversibility: str, risky_areas,
                           irreversible_areas, file_count: int,
                           lines_changed: int) -> dict:
    """Review seats a change calls for, from its reversibility.

    Deterministic, no model call. Returns ``level``,
    ``seats_required``, ``timing``, and a plain-English ``note``:

    - ``light`` / 1 seat — small (within ``SMALL_MAX_FILES`` /
      ``SMALL_MAX_LINES``), reversible, no risky areas.
    - ``standard`` / 2 seats — reversible but risky, or larger
      than the small bound.
    - ``upfront`` / 3 seats — hard-to-reverse: the extra
      reviewers are seated upfront, before the change is kept
      or runs, because a later revert cannot undo it.
    - ``unproven`` / 2 seats — reversibility unknown (or any
      unrecognized value): never treated as safe, never
      single-seat; at least standard scrutiny until evidence
      shows the change is reversible.

    This derives what scrutiny is *required*; it does not seat
    anyone. ``review_coverage`` compares required with actually
    seated and labels any shortfall degraded.
    """
    risky = sorted(risky_areas) if risky_areas else []
    if reversibility == "hard-to-reverse":
        areas = (", ".join(sorted(irreversible_areas))
                 if irreversible_areas else "not named")
        return {
            "level": "upfront",
            "seats_required": 3,
            "timing": "upfront, before it is kept or runs",
            "note": (f"Review scrutiny: upfront — 3 review seats "
                     f"required, seated upfront before this is "
                     f"kept or runs, because it is "
                     f"hard-to-reverse ({areas}) and a later "
                     f"revert cannot undo it. One critic pass is "
                     f"not the full scrutiny this change calls "
                     f"for."),
        }
    if reversibility != "reversible":
        return {
            "level": "unproven",
            "seats_required": 2,
            "timing": "before it is kept",
            "note": ("Review scrutiny: unproven — reversibility "
                     "is unknown, so this must not be treated as "
                     "safe or single-seat. At least standard "
                     "scrutiny (2 review seats) is required "
                     "before it is kept, until evidence shows "
                     "what actually changed and that a revert "
                     "would undo it."),
        }
    if risky or file_count > SMALL_MAX_FILES \
            or lines_changed > SMALL_MAX_LINES:
        reasons = []
        if risky:
            reasons.append(f"risky areas ({', '.join(risky)})")
        if file_count > SMALL_MAX_FILES \
                or lines_changed > SMALL_MAX_LINES:
            reasons.append(
                f"size ({file_count} file(s), {lines_changed} "
                f"changed line(s); small is at most "
                f"{SMALL_MAX_FILES} files / {SMALL_MAX_LINES} "
                f"lines)")
        return {
            "level": "standard",
            "seats_required": 2,
            "timing": "before it is kept",
            "note": (f"Review scrutiny: standard — 2 review "
                     f"seats required before this is kept: "
                     f"reversible, but {' and '.join(reasons)}."),
        }
    return {
        "level": "light",
        "seats_required": 1,
        "timing": "before it is kept",
        "note": (f"Review scrutiny: light — 1 review seat is "
                 f"enough: small ({file_count} file(s), "
                 f"{lines_changed} changed line(s)), reversible, "
                 f"and no risky areas detected."),
    }


def review_coverage(seats_required, seats_actual) -> dict:
    """Required review seats versus seats actually seated.

    ``full`` when at least the required seats were seated,
    ``degraded`` when fewer were — the shortfall is labelled,
    never rounded up to complete — and ``unproven`` when either
    number was not recorded, so coverage cannot be claimed.
    """
    if not isinstance(seats_required, int) \
            or isinstance(seats_required, bool) \
            or seats_required < 1 \
            or not isinstance(seats_actual, int) \
            or isinstance(seats_actual, bool) \
            or seats_actual < 0:
        return {
            "status": "unproven",
            "note": ("Review coverage: unproven — the seats "
                     "required and/or actually seated were not "
                     "recorded, so full scrutiny must not be "
                     "assumed."),
        }
    if seats_actual >= seats_required:
        return {
            "status": "full",
            "note": (f"Review coverage: full — {seats_actual} of "
                     f"{seats_required} required review seat(s) "
                     f"seated."),
        }
    missing = seats_required - seats_actual
    return {
        "status": "degraded",
        "note": (f"Review coverage: degraded — only "
                 f"{seats_actual} of {seats_required} required "
                 f"review seat(s) seated. Seat {missing} more "
                 f"reviewer(s) before this is kept or merged; "
                 f"until then the strongest dissenting finding "
                 f"must be preserved as its own finding, not "
                 f"smoothed away."),
    }



def _segments(path: str, *, drop_trailing_glob: bool = False) -> list[str]:
    parts = [seg for seg in str(path).strip().replace("\\", "/").split("/")
             if seg and seg != "."]
    if drop_trailing_glob and parts and "*" in parts[-1]:
        parts = parts[:-1]
    return parts


def path_in_areas(path: str, areas) -> bool:
    """Is ``path`` inside one of the declared ``areas``?

    Containment, not overlap: an exact file match counts, a
    directory area (``tests/``) contains everything under it, and
    a trailing-glob area (``src/*.py``) is treated as its
    directory (``src/``). Segment-wise, so a sibling file is not
    contained — area ``src/a.py`` does not contain ``src/b.py``,
    and area ``src`` does not contain ``srcx/a.py``. An empty
    area contains nothing; it is not a wildcard.
    """
    parts = _segments(path)
    if not parts:
        return False
    for area in areas or []:
        area_parts = _segments(area, drop_trailing_glob=True)
        if area_parts and parts[:len(area_parts)] == area_parts:
            return True
    return False


def analyze_diff(diff_text: str,
                 declared_areas=None) -> dict:
    """Structured restraint report for one unified diff.

    Counts only hunk lines (``+``/``-`` after an ``@@`` header),
    so file headers and any non-diff text around the diff — the
    critic bundle appends current file contents after the diff —
    never inflate the numbers. A deleted file (``+++ /dev/null``)
    marks the deletion area. When ``declared_areas`` is given
    (the spec's declared touch-areas), the report also carries
    ``declared_areas``, ``out_of_scope_files``,
    ``out_of_scope_deleted``, and ``scope_note``: the changed and
    deleted files outside the declared scope, named so a
    narrowing or deletion there needs a stated reason. When it
    is not given, those fields are absent, so reports recorded
    before v0.5.31 render unchanged. Returns a JSON-serializable
    dict.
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
    scrutiny = derive_review_scrutiny(
        reversibility, risky, irreversible_areas, len(files),
        added + removed)
    report = {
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
        "review_scrutiny_level": scrutiny["level"],
        "review_seats_required": scrutiny["seats_required"],
        "review_scrutiny_timing": scrutiny["timing"],
        "review_scrutiny_note": scrutiny["note"],
        "heuristic": True,
    }
    if declared_areas is not None:
        areas = [str(a) for a in declared_areas]
        out_files = [f for f in files
                     if not path_in_areas(f, areas)]
        out_deleted = [f for f in deleted
                       if not path_in_areas(f, areas)]
        declared = ", ".join(areas) or "none declared"
        if out_files:
            note_parts = [
                f"changed outside declared scope: "
                f"{', '.join(out_files)}"]
            if out_deleted:
                note_parts.append(
                    f"deleted outside declared scope: "
                    f"{', '.join(out_deleted)}")
            scope_note = (
                f"Scope: {'; '.join(note_parts)} "
                f"(declared scope: {declared}). A narrowing or "
                f"deletion there needs a stated, human-visible "
                f"reason before merge. This is a warning and a "
                f"decision record, not a gate.")
        else:
            scope_note = (
                f"Scope: every changed file is inside the "
                f"declared scope ({declared}).")
        report["declared_areas"] = areas
        report["out_of_scope_files"] = out_files
        report["out_of_scope_deleted"] = out_deleted
        report["scope_note"] = scope_note
    return report
