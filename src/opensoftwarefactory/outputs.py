"""Searchable index over the outputs a run produced.

The factory's checks keep their facts in structured rows (exit
code, checked count, pass/fail), but the *text* of an output — the
test runner's summary line, the error a fixture printed — used to
live only in a capped tail on the check row, or nowhere at all.
Verification then had two bad options: re-run the command, or have
a human paste log excerpts into a prompt by hand.

v0.5.2 indexes the full output text in the run's own store
(``run_outputs``) as the run produces it, and this module is the
query side:

- :func:`search_outputs` finds lines matching a query across one
  run's indexed outputs and returns small slices (the matching
  line plus a little context), each carrying the output id, stage,
  source, and line number — a citation a reader can resolve with
  ``store.get_output``.
- :func:`evidence_for_critic` renders the slice of recorded check
  output the critic prompt carries: the lines where the run's
  checks reported their results, found by search, never the whole
  log. The critic still judges the diff; the evidence only stops
  it from having to guess what the checks actually printed.

The index is a retrieval aid, not a gate input: no verdict reads
it. What a gate decided stays in the check rows; the index only
makes the recorded text findable.
"""

from __future__ import annotations

from .store import Store

# Vocabulary of a check reporting its result. Deliberately the
# words test runners and compilers actually print, not a guess at
# every possible phrasing: the search is a retrieval aid, and a
# miss just means the critic sees the diff alone, as before.
_SUMMARY_TERMS = ("passed", "failed", "error")


def index_output(store: Store, run_id: int, stage: str, source: str,
                 text: str) -> int:
    """Record one output text in the run's index; returns its id."""
    return store.record_output(run_id, stage, source, text or "")


def search_outputs(store: Store, run_id: int, query: str, *,
                   limit: int = 10, context: int = 1) -> list[dict]:
    """Line slices of one run's indexed outputs matching ``query``.

    Matching is a case-insensitive substring test per line. Each
    slice is ``{output_id, stage, source, line_no, text}`` where
    ``line_no`` is the 1-based number of the matching line and
    ``text`` carries up to ``context`` lines on either side. At
    most ``limit`` slices are returned, in recording order.
    """
    needle = (query or "").strip().lower()
    if not needle:
        return []
    slices: list[dict] = []
    for row in store.run_outputs(run_id):
        lines = (row["text"] or "").splitlines()
        for i, line in enumerate(lines):
            if needle not in line.lower():
                continue
            lo = max(0, i - context)
            hi = min(len(lines), i + context + 1)
            slices.append({
                "output_id": row["id"], "stage": row["stage"],
                "source": row["source"], "line_no": i + 1,
                "text": "\n".join(lines[lo:hi]),
            })
            if len(slices) >= limit:
                return slices
    return slices


def evidence_for_critic(store: Store, run_id: int, *,
                        max_slices: int = 8) -> str:
    """A prompt section citing recorded check output, or "".

    Searches the run's indexed outputs for the lines where checks
    reported results and renders at most ``max_slices`` of them,
    each attributed to its source and output id. Empty when the
    run indexed nothing — the critic then works from the diff
    alone, exactly as it did before the index existed.
    """
    found: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for term in _SUMMARY_TERMS:
        for s in search_outputs(store, run_id, term,
                                limit=max_slices, context=0):
            key = (s["output_id"], s["line_no"])
            if key in seen:
                continue
            seen.add(key)
            found.append(s)
            if len(found) >= max_slices:
                break
        if len(found) >= max_slices:
            break
    if not found:
        return ""
    lines = [
        "## Recorded check output (from the run's output index)",
        "",
        "Lines the run's checks actually printed, found by searching "
        "the indexed output — cite them as output #N when a finding "
        "rests on them:",
        "",
    ]
    for s in found:
        text = s["text"].strip()
        if len(text) > 200:
            text = text[:200] + "…"
        lines.append(
            f"- [{s['source']} · output #{s['output_id']} · "
            f"line {s['line_no']}] {text}")
    return "\n".join(lines)
