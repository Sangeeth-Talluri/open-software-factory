"""Static spec-bundle validation: the whole specs/ directory,
checked before anything runs.

``osf add`` judges one spec at a time, and the run-time scheduler
is the first place a duplicate id, an unresolved ``depends_on``,
or a dependency cycle surfaces — after work has started.
``validate_spec_bundle`` checks the bundle as a bundle, statically:

- every ``*.md`` spec file in the directory parses through the
  same spec gate ``osf add`` uses (``items.parse_spec``) — required
  sections, front-matter bounds, endpoint-redirect refusal,
  unknown front-matter key refusal, and acceptance-criteria proof
  naming (``test:``/``cmd:``/``flow:``/``manual:``) included;
- oversized front matter is flagged by size against the loader cap
  (``rules.py``) before parsing;
- duplicate item ids across files are refused, naming every file
  that declares the id;
- every ``depends_on`` id resolves inside the bundle or against
  ids the caller already knows (the state DB's registered items);
  an unresolved dependency is named, per file;
- a dependency cycle inside the bundle is named as a cycle, not
  left for the scheduler to trip over mid-run;
- a criterion that claims a regression/bugfix test names its
  failing-first evidence: a green test proves little if it also
  passes on the unfixed code, so the criterion (or the spec's
  proof section) must say how the test fails on the old code —
  red on base — before it passes with the change. The run-time
  revert test still decides what is kept; this only refuses a
  regression claim that never says what would go red.

Static means static: nothing is executed — acceptance commands,
criterion proofs, canaries, and measures are read as text, never
run — no model is called, and no file or database is written. The
one file skipped is ``EXAMPLE.md``, the template ``osf init``
scaffolds into specs/; it is intentionally not a runnable spec,
and the report names it as skipped rather than silently ignoring
it. Intake draft skeletons are *not* skipped: they are unfinished
specs, and the report says so until a human completes them.

The report is a plain dict (JSON-ready) with per-file problems;
``render_bundle_report`` is its human form. A clean bundle is a
statement about shape and cross-references only — it does not
prove any spec is a good idea or that its acceptance command
passes; the spec gate, honest checks, and critic still decide
that at run time.
"""

from __future__ import annotations

import re
from pathlib import Path

from .errors import SpecError
from .items import parse_spec
from .rules import MAX_FRONTMATTER_BYTES, frontmatter_size, oversized_frontmatter

__all__ = ["validate_spec_bundle", "render_bundle_report",
           "regression_proof_problems", "TEMPLATE_FILENAME"]

# A criterion claiming a regression/bugfix test. Deliberately
# narrow: the words authors actually use for "this test guards a
# fix", not every mention of a bug.
_REGRESSION_CLAIM = re.compile(
    r"\b(?:regression|bug[\s-]?fix)\b", re.IGNORECASE)

# Failing-first evidence: the test is shown red on the old code
# before it is green with the change. Any of these phrasings, in
# the criterion itself or anywhere in the spec body (typically
# "How we will know it works"), counts as naming that evidence.
_RED_ON_BASE = re.compile(
    r"(?:red[\s-]on[\s-]base|failing[\s-]first|fails?\s+first"
    r"|red\s+before|fails?\s+before\s+(?:the\s+)?fix"
    r"|failed\s+before\s+(?:the\s+)?fix"
    r"|fails?\s+on\s+(?:the\s+)?(?:old|base|unfixed|pre[\s-]?fix"
    r"|current|main|master)\b"
    r"|failed\s+on\s+(?:the\s+)?(?:old|base|unfixed|pre[\s-]?fix"
    r"|main|master)\b"
    r"|without\s+the\s+fix[^.]{0,40}\bfails?\b"
    r"|\bfails?\b[^.]{0,40}without\s+the\s+fix)",
    re.IGNORECASE)


def regression_proof_problems(item) -> list[str]:
    """Problems for criteria claiming a regression/bugfix test
    with no failing-first (red-on-base) evidence named.

    A regression test that also passes on the unfixed code proves
    nothing about the fix, so the claim must say how the test
    fails on the old code. Evidence may live in the criterion's
    own text/proof or anywhere in the spec body. Criteria that
    make no regression/bugfix claim are untouched."""
    body_has_evidence = bool(_RED_ON_BASE.search(item.spec_text))
    problems = []
    for i, criterion in enumerate(item.criteria):
        claim = _REGRESSION_CLAIM.search(criterion.text)
        if claim is None:
            continue
        if body_has_evidence or _RED_ON_BASE.search(
                f"{criterion.text} {criterion.proof_body}"):
            continue
        problems.append(
            f"criteria[{i}] claims a {claim.group(0).lower()} "
            "test but names no failing-first (red-on-base) "
            "evidence — a green test that also passes on the "
            "unfixed code proves nothing about the fix; name how "
            "the test fails on the old code (e.g. 'fails on base "
            "before the fix') in the criterion or in 'How we "
            "will know it works'")
    return problems

# The spec template `osf init` scaffolds. It fails the spec gate on
# purpose (its TODO fields are commented out), so bundle validation
# skips it by name and says so in the report.
TEMPLATE_FILENAME = "EXAMPLE.md"


def _dependency_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Cycles in the in-bundle dependency graph, each as a path
    ``[a, b, ..., a]``. Iterative DFS; each cycle reported once,
    in deterministic (sorted-start) order."""
    cycles: list[list[str]] = []
    seen_cycles: set[frozenset] = set()
    state: dict[str, int] = {}  # 0 unvisited, 1 on stack, 2 done
    for start in sorted(graph):
        if state.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node, child_idx = stack[-1]
            if child_idx == 0:
                if state.get(node, 0) != 0:
                    stack.pop()
                    continue
                state[node] = 1
                path.append(node)
            deps = [d for d in graph.get(node, []) if d in graph]
            if child_idx < len(deps):
                stack[-1] = (node, child_idx + 1)
                dep = deps[child_idx]
                if state.get(dep, 0) == 1:
                    cycle = path[path.index(dep):] + [dep]
                    key = frozenset(cycle)
                    if key not in seen_cycles:
                        seen_cycles.add(key)
                        cycles.append(cycle)
                elif state.get(dep, 0) == 0:
                    stack.append((dep, 0))
            else:
                state[node] = 2
                path.pop()
                stack.pop()
    return cycles


def validate_spec_bundle(specs_dir: str | Path,
                         known_ids=()) -> dict:
    """Statically validate every spec in ``specs_dir``.

    ``known_ids`` are item ids that already exist outside the
    bundle (e.g. registered in the state DB); a ``depends_on``
    naming one of them resolves. Returns the report dict; never
    raises for a bad bundle — problems are data in the report.
    Nothing is executed and nothing is written."""
    root = Path(specs_dir)
    known = {str(i) for i in known_ids}
    report: dict = {
        "specs_dir": str(root),
        "files": [],
        "skipped": [],
        "problems": [],
        "counts": {"files": 0, "items": 0, "problems": 0},
        "verdict": "clean",
    }
    if not root.is_dir():
        report["problems"].append(
            f"specs directory not found: {root} — nothing to "
            "validate (scaffold one with `osf init`, or pass "
            "`--specs <dir>`)")
        report["counts"]["problems"] = 1
        report["verdict"] = "problems"
        return report

    entries: dict[str, dict] = {}   # filename -> report row
    items: dict[str, object] = {}   # filename -> parsed WorkItem
    for path in sorted(root.glob("*.md")):
        if not path.is_file():
            continue
        if path.name == TEMPLATE_FILENAME:
            report["skipped"].append({
                "file": path.name,
                "reason": "spec template scaffolded by `osf init` — "
                          "not a runnable spec; copy it to a new "
                          "name and fill in the TODOs to use it",
            })
            continue
        row = {"file": path.name, "id": None, "problems": []}
        entries[path.name] = row
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            row["problems"].append(f"cannot read spec file: {exc}")
            continue
        if oversized_frontmatter(text):
            size = frontmatter_size(text)
            row["problems"].append(
                f"front matter is {size} bytes, over the "
                f"{MAX_FRONTMATTER_BYTES}-byte loader cap — loaders "
                "with a frontmatter cap refuse files like this; "
                "move the detail into the spec body")
            continue
        try:
            item = parse_spec(text, source_path=str(path))
        except SpecError as exc:
            row["problems"].append(str(exc))
            continue
        row["id"] = item.id
        items[path.name] = item

    # Duplicate ids: refused, every declaring file named.
    by_id: dict[str, list[str]] = {}
    for name, item in items.items():
        by_id.setdefault(item.id, []).append(name)
    for item_id, names in sorted(by_id.items()):
        if len(names) > 1:
            for name in names:
                others = ", ".join(n for n in sorted(names) if n != name)
                entries[name]["problems"].append(
                    f"duplicate item id '{item_id}' — also declared "
                    f"in {others}; item ids must be unique across "
                    "the bundle")

    # Dependency resolution: inside the bundle, or already known
    # outside it (registered in the state DB). Anything else is
    # named per file, so the author sees exactly what is missing.
    bundle_ids = set(by_id)
    for name, item in items.items():
        for dep in dict.fromkeys(item.depends_on):
            if dep not in bundle_ids and dep not in known:
                entries[name]["problems"].append(
                    f"depends_on '{dep}' does not resolve — no spec "
                    "in the bundle declares that id and it is not "
                    "registered in the state DB")

    # Regression/bugfix criteria must name failing-first
    # (red-on-base) evidence; see regression_proof_problems.
    for name, item in items.items():
        entries[name]["problems"].extend(
            regression_proof_problems(item))

    # Dependency cycles among in-bundle ids (self-dependency is
    # already refused by the spec gate itself).
    graph = {item.id: list(dict.fromkeys(item.depends_on))
             for item in items.values()}
    for cycle in _dependency_cycles(graph):
        label = " -> ".join(cycle)
        for item_id in dict.fromkeys(cycle):
            for name in by_id.get(item_id, []):
                entries[name]["problems"].append(
                    f"dependency cycle: {label} — no item in the "
                    "cycle can run first")

    report["files"] = [entries[name] for name in sorted(entries)]
    problem_count = len(report["problems"]) + sum(
        len(row["problems"]) for row in report["files"])
    report["counts"] = {
        "files": len(report["files"]),
        "items": len(bundle_ids),
        "problems": problem_count,
    }
    report["verdict"] = "problems" if problem_count else "clean"
    return report


def render_bundle_report(report: dict) -> str:
    """Human rendering of a spec-bundle validation report."""
    counts = report["counts"]
    lines = [f"spec bundle: {report['specs_dir']} "
             f"({counts['files']} spec file(s), "
             f"{counts['items']} item(s), static check — nothing run)"]
    for problem in report["problems"]:
        lines.append(f"  problem: {problem}")
    for row in report["files"]:
        label = row["file"] + (f" ({row['id']})" if row["id"] else "")
        if row["problems"]:
            lines.append(f"  {label}:")
            for problem in row["problems"]:
                lines.append(f"    problem: {problem}")
        else:
            lines.append(f"  {label}: ok")
    for skipped in report["skipped"]:
        lines.append(f"  {skipped['file']}: skipped — {skipped['reason']}")
    if counts["files"] == 0 and not report["problems"]:
        lines.append("  no spec files found")
    if report["verdict"] == "clean":
        lines.append("verdict: clean — every spec parses, ids are "
                     "unique, dependencies resolve; nothing was run")
    else:
        lines.append(f"verdict: problems — {counts['problems']} "
                     "problem(s) above; fix them before `osf add` / "
                     "`osf run` (nothing was run)")
    return "\n".join(lines)
