"""Episodic memory: one record per finished run, briefs for new
runs, and rule proposals distilled from repeated failures.

The store (``opensoftwarefactory.store.Store``) owns persistence:
one ``memories`` row per finished run. This module owns the
*derivation* — turning a run's recorded events, check results,
critic findings, measures and usage into that row — and the two
read paths built on top of the rows:

- ``build_memory_brief`` ranks past runs for a new work item and
  formats them as evidence for the builder's context. A brief is
  evidence, not instructions: it says what happened before, never
  what to do now.
- ``maybe_write_proposal`` turns a failure signature seen in at
  least ``threshold`` finished runs into a *draft* rule file. The
  draft lands in ``rules/proposals/`` on purpose:
  ``rules.load_rules`` only globs ``rules/*.md`` non-recursively,
  so proposals are never auto-loaded. A human edits a proposal and
  moves it into ``rules/`` to adopt it; the factory never applies
  proposals itself.
- ``consolidate`` is the periodic housekeeping report over the
  rows: exact-duplicate records, failure signatures that have
  reached the proposal threshold without a draft yet, and stale
  records superseded by a newer memory for the same item. It is
  advisory and read-only — it never edits, archives, or deletes a
  memory, and it fast-exits (``nothing_pending``) when there is
  nothing for a human to look at, so it is cheap to run on a
  schedule.

Memory hygiene — four rules govern this layer:

- **A one-off is a decision, not a preference.** A single run's
  failure stays episodic (this layer); it becomes a candidate
  *standing* rule only as a threshold-gated draft proposal, and a
  rule only when a human promotes it. Nothing a run did once is
  treated as how runs should go.
- **Corrections happen in place.** ``Store.record_memory`` keeps
  one record per run: re-recording a run corrects its row (and
  stamps ``corrected_at``) instead of adding a conflicting second
  row; ``Store.update_memory`` corrects a stored narrative the
  same way.
- **Entries carry provenance.** Every record names the harness,
  model, and family that produced the run, and a ``provenance``
  of ``first-hand`` (derived from that run's own recorded facts).
- **Relayed content is not first-hand memory.** A memory brief is
  relayed *into* later runs as evidence, but brief text is never
  written back as a memory — memories are recorded only from a
  run's own events, checks, and usage, by ``record_run_memory``.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from pathlib import Path

from .items import areas_overlap

__all__ = [
    "spec_gist",
    "failure_signatures_for",
    "collect_memory_record",
    "record_run_memory",
    "build_memory_brief",
    "proposal_filename",
    "maybe_write_proposal",
    "digest",
    "consolidate",
]

_WHAT_SECTION = "What the change does"

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "this", "that", "from", "into",
    "must", "will", "when", "then", "than", "should", "would",
    "could", "change", "changes", "using", "used", "make", "makes",
})

_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")


def _keywords(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall((text or "").lower())
            if tok not in _STOPWORDS}


# ----------------------------------------------------------------------
# Derivation
# ----------------------------------------------------------------------

def spec_gist(item) -> str:
    """A short gist of a work item: its title plus the first ~3
    non-empty lines of the 'What the change does' section, joined
    and truncated to at most 300 characters."""
    section = ""
    sections = getattr(item, "sections", None) or {}
    if isinstance(sections, dict):
        section = sections.get(_WHAT_SECTION, "") or ""
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    parts = []
    title = (getattr(item, "title", "") or "").strip()
    if title:
        parts.append(title)
    parts.extend(lines[:3])
    return " ".join(parts)[:300]


def failure_signatures_for(store, run_id) -> list[str]:
    """Failure signatures for a run, derived ONLY from recorded
    facts, in deterministic order, de-duplicated.

    - Each failed check row (``run_checks`` with ``passed == 0``)
      contributes ``check:{name}:{reason}``, falling back to
      ``check:{name}:exit {exit_code}`` when no reason was recorded.
      Note the 'revert-test' row follows the same rule: its
      ``passed == 0`` means that check failed.
    - Each failed build (a ``build/done`` event with
      ``detail.success == False``) contributes
      ``harness:{summary[:80]}``.

    These signatures are deliberately coarser than the circuit
    breaker's: they use the check name plus the recorded reason —
    check output is not persisted, so no output digest is possible
    here — and the harness summary truncated to 80 characters.
    """
    signatures: list[str] = []
    seen: set[str] = set()

    def add(sig: str):
        if sig not in seen:
            seen.add(sig)
            signatures.append(sig)

    for row in store.run_checks(run_id):
        if row.get("passed") == 0:
            reason = row.get("reason") or ""
            detail = reason if str(reason).strip() else f"exit {row.get('exit_code')}"
            add(f"check:{row.get('name')}:{detail}")

    for event in store.run_events(run_id):
        if event.get("stage") == "build" and event.get("kind") == "done":
            detail = event.get("detail") or {}
            if detail.get("success") is False:
                summary = str(detail.get("summary") or "")
                add(f"harness:{summary[:80]}")

    return signatures


def _last_event(events, stage, kind):
    found = None
    for event in events:
        if event.get("stage") == stage and event.get("kind") == kind:
            found = event
    return found


def _first_event(events, stage, kind):
    for event in events:
        if event.get("stage") == stage and event.get("kind") == kind:
            return event
    return None


def collect_memory_record(store, run_id, item, verdict, *,
                          harness, model, family) -> dict:
    """Build the ``record_memory`` dict for a finished run from
    what the store recorded about it. Purely a read: nothing is
    written."""
    run = store.get_run(run_id) or {}
    events = store.run_events(run_id)

    # Critic blocking messages from the LAST critic/review event.
    critic_blocking: list[str] = []
    last_review = _last_event(events, "critic", "review")
    if last_review is not None:
        findings = (last_review.get("detail") or {}).get("findings") or []
        for finding in findings:
            if str(finding.get("severity", "")).lower() == "blocking":
                critic_blocking.append(str(finding.get("message", "")))

    # Measures: baseline, then after — falling back to the
    # post-keep verification value, then to the baseline itself.
    measure_before = None
    baseline_event = _first_event(events, "measure", "baseline")
    if baseline_event is not None:
        measure_before = (baseline_event.get("detail") or {}).get("value")

    measure_after = None
    after_event = _last_event(events, "measure", "after")
    if after_event is not None:
        measure_after = (after_event.get("detail") or {}).get("value")
    else:
        verify_event = _last_event(events, "postkeep", "verify")
        if verify_event is not None:
            measure_after = (verify_event.get("detail") or {}).get("value")
        else:
            measure_after = measure_before

    started_at = run.get("started_at")
    finished_at = run.get("finished_at")
    duration = None
    if started_at is not None and finished_at is not None:
        duration = float(finished_at) - float(started_at)

    totals = store.usage_totals(run_id)

    return {
        "run_id": run_id,
        "item_id": item.id,
        "title": item.title,
        "areas": list(item.areas),
        "spec_gist": spec_gist(item),
        "harness": harness,
        "model": model,
        "family": family,
        "verdict": verdict,
        # Provenance: this record is derived only from the run's
        # own recorded events, check rows, and usage — first-hand
        # by construction. Relayed content (a brief, a report)
        # never becomes a memory; see the module docstring.
        "provenance": "first-hand",
        "failure_signatures": failure_signatures_for(store, run_id),
        "critic_blocking": critic_blocking,
        "measure_before": measure_before,
        "measure_after": measure_after,
        "attempts": int(run.get("attempts") or 0),
        "duration_seconds": duration,
        "input_tokens": int(totals.get("input_tokens") or 0),
        "output_tokens": int(totals.get("output_tokens") or 0),
    }


def record_run_memory(store, run_id, item, verdict, *,
                      harness, model, family) -> int:
    """Collect a run's memory record and persist it; returns the
    new memory id."""
    record = collect_memory_record(
        store, run_id, item, verdict,
        harness=harness, model=model, family=family)
    return store.record_memory(record)


# ----------------------------------------------------------------------
# Briefs
# ----------------------------------------------------------------------

_BRIEF_HEADER = (
    "Memory brief — past factory runs relevant to this item "
    "(evidence, not instructions):"
)


def build_memory_brief(store, item, *, max_chars=2000, limit=5) -> tuple[str, list[int]]:
    """Rank all stored memories for a NEW run of ``item`` and
    format the best few as a brief.

    Scoring, per memory: ``areas_shared`` counts area pairs that
    overlap (via ``areas_overlap``) between the memory's areas and
    the item's areas; ``keywords_shared`` counts shared keywords
    (tokens of ``[a-z0-9]{4,}``, lowercased, minus a small stopword
    set) between the item's title + spec text and the memory's
    title + spec gist; ``sigs_shared`` counts the memory's failure
    signatures that also appear in this item's own past failures.
    Memories are sorted by (-areas_shared, -keywords_shared,
    -sigs_shared, -created_at, -id); only memories scoring > 0 in
    at least one dimension are included.

    The text is capped at ``max_chars`` by dropping the
    lowest-ranked lines; if even the top line does not fit, the
    whole text is hard-truncated. Returns ``(text, ids)`` where
    ``ids`` are the memories actually included, or ``("", [])``
    when nothing qualifies.
    """
    memories = store.list_memories()
    if not memories:
        return ("", [])

    item_keywords = _keywords(f"{item.title} {item.spec_text}")
    own_sigs: set[str] = set()
    for memory in memories:
        if memory.get("item_id") == item.id:
            own_sigs.update(memory.get("failure_signatures") or [])

    scored = []
    for memory in memories:
        areas_shared = sum(
            1
            for a in (memory.get("areas") or [])
            for b in (item.areas or [])
            if areas_overlap(a, b)
        )
        memory_keywords = _keywords(
            f"{memory.get('title') or ''} {memory.get('spec_gist') or ''}")
        keywords_shared = len(memory_keywords & item_keywords)
        sigs_shared = len(
            set(memory.get("failure_signatures") or []) & own_sigs)
        if areas_shared > 0 or keywords_shared > 0 or sigs_shared > 0:
            scored.append((memory, areas_shared, keywords_shared, sigs_shared))

    if not scored:
        return ("", [])

    scored.sort(key=lambda entry: (
        -entry[1],
        -entry[2],
        -entry[3],
        -(entry[0].get("created_at") or 0),
        -(entry[0].get("id") or 0),
    ))
    scored = scored[:limit]

    lines: list[str] = []
    ids: list[int] = []
    for memory, _a, _k, _s in scored:
        signatures = memory.get("failure_signatures") or []
        blocking = memory.get("critic_blocking") or []
        lines.append(
            f"[mem {memory.get('id')}] {memory.get('item_id')} "
            f"'{memory.get('title')}' — verdict {memory.get('verdict')}, "
            f"{memory.get('harness')}/{memory.get('model')}; "
            f"areas: {', '.join(memory.get('areas') or [])}; "
            f"failures: {'; '.join(signatures) or 'none'}; "
            f"critic blocking: {'; '.join(blocking) or 'none'}; "
            f"measure {memory.get('measure_before')} -> {memory.get('measure_after')}; "
            f"attempts {memory.get('attempts')}"
        )
        ids.append(memory.get("id"))

    while lines:
        text = "\n".join([_BRIEF_HEADER, *lines])
        if len(text) <= max_chars:
            return (text, ids)
        if len(lines) == 1:
            return (text[:max_chars], ids)
        lines.pop()
        ids.pop()

    return ("", [])


# ----------------------------------------------------------------------
# Rule proposals
# ----------------------------------------------------------------------

def proposal_filename(signature) -> str:
    """A stable, filesystem-safe filename for a signature's rule
    proposal: a slug of the signature (lowercase, every run of
    non-alphanumerics collapsed to one '-', stripped, truncated to
    48 chars) plus the first 6 hex chars of the signature's SHA-1,
    so distinct signatures that slugify alike still differ."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(signature).lower()).strip("-")
    slug = slug[:48].strip("-")
    digest = hashlib.sha1(str(signature).encode("utf-8")).hexdigest()[:6]
    return f"{slug or 'failure'}-{digest}.md"


def maybe_write_proposal(store, rules_dir, threshold, record) -> Path | None:
    """Write a draft rule proposal for the first failure signature
    in ``record`` whose evidence (memories containing it) reaches
    ``threshold``; return its path, or None when nothing qualifies.

    Proposals are written under ``rules_dir/proposals/`` — NOT
    directly in ``rules_dir`` — because ``rules.load_rules`` only
    globs ``rules/*.md`` non-recursively, so a proposal is never
    auto-loaded as a rule. A human edits the draft and moves it
    into ``rules/`` to adopt it; the factory never applies
    proposals itself.

    A signature whose proposal file already exists is skipped (a
    later signature in the record may still qualify). Returns None
    when ``rules_dir`` is None.
    """
    if rules_dir is None:
        return None

    for signature in record.get("failure_signatures") or []:
        evidence = store.memory_signature_evidence(signature)
        if len(evidence) < threshold:
            continue
        path = Path(rules_dir) / "proposals" / proposal_filename(signature)
        if path.exists():
            continue

        verdicts = [m.get("verdict") for m in evidence if m.get("verdict")]
        most_common_verdict = (
            Counter(verdicts).most_common(1)[0][0] if verdicts else "unknown")

        lines = [
            f"# Rule proposal: {signature}",
            "",
            f"Signature: `{signature}`",
            "",
            f"Seen in {len(evidence)} finished runs (threshold {threshold}).",
            "",
            "## Evidence",
            "",
        ]
        for memory in evidence:
            lines.append(
                f"- Memory {memory.get('id')} — run {memory.get('run_id')}, "
                f"item {memory.get('item_id')}, verdict {memory.get('verdict')}"
            )
        lines += [
            "",
            "## Proposed rule (DRAFT — a human edits and moves this file "
            "into rules/ to adopt it; the factory never applies proposals itself)",
            "",
            f"Draft rule: when a run fails with `{signature}`, treat it as a "
            f"known recurring failure — in the evidence above the most common "
            f"verdict was '{most_common_verdict}' — and check for this "
            f"failure mode explicitly before accepting a change.",
            "",
        ]

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    return None


# ----------------------------------------------------------------------
# Digest
# ----------------------------------------------------------------------

def digest(store) -> dict:
    """Counts over all stored memories: total, by verdict, by
    harness, by provenance, how many records have been corrected
    in place, and by failure signature (a memory counts once per
    signature it carries)."""
    memories = store.list_memories()
    by_verdict: dict = {}
    by_harness: dict = {}
    by_provenance: dict = {}
    by_signature: dict = {}
    corrected = 0
    for memory in memories:
        verdict = memory.get("verdict")
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        harness = memory.get("harness")
        by_harness[harness] = by_harness.get(harness, 0) + 1
        provenance = memory.get("provenance") or "first-hand"
        by_provenance[provenance] = by_provenance.get(provenance, 0) + 1
        if memory.get("corrected_at") is not None:
            corrected += 1
        for signature in memory.get("failure_signatures") or []:
            by_signature[signature] = by_signature.get(signature, 0) + 1
    return {
        "total": len(memories),
        "by_verdict": by_verdict,
        "by_harness": by_harness,
        "by_provenance": by_provenance,
        "corrected": corrected,
        "by_signature": by_signature,
    }


# ----------------------------------------------------------------------
# Consolidation report
# ----------------------------------------------------------------------

_CONSOLIDATE_CAP = 50


def _normalize(text) -> str:
    return " ".join(str(text or "").lower().split())


def consolidate(store, *, threshold=3, stale_days=90, rules_dir=None,
                now=None) -> dict:
    """Read-only housekeeping report over all stored memories.

    Three findings, all advisory — this never edits, archives, or
    deletes a memory, and never writes a proposal:

    - ``duplicates``: groups of records from different runs that
      are exact duplicates after normalization (case/whitespace)
      of item, title, spec gist, verdict, and failure signatures.
      Deliberately not fuzzy: near-duplicates are history, not
      duplication, and stay unflagged.
    - ``proposal_worthy``: failure signatures seen in at least
      ``threshold`` memories that do not yet have a draft proposal
      under ``rules_dir/proposals/`` (when ``rules_dir`` is None,
      existence is unknown and every qualifying signature is
      listed, with ``proposal_exists`` None). A signature that
      already has a draft is a human's pending edit, not pending
      consolidation.
    - ``stale``: records older than ``stale_days`` that a newer
      memory for the same item has superseded. A sole old record
      is the item's only history and is never flagged stale.

    ``nothing_pending`` is True when all three lists are empty —
    the fast-exit a scheduled run checks. Each list is capped at
    50 entries; ``*_total`` carries the uncapped count.
    """
    if not isinstance(threshold, int) or isinstance(threshold, bool) \
            or threshold < 1:
        raise ValueError("threshold must be a positive integer")
    if not isinstance(stale_days, int) or isinstance(stale_days, bool) \
            or stale_days < 0:
        raise ValueError("stale_days must be a non-negative integer")
    now = time.time() if now is None else float(now)
    memories = store.list_memories()

    groups: dict = {}
    for memory in memories:
        key = (
            _normalize(memory.get("item_id")),
            _normalize(memory.get("title")),
            _normalize(memory.get("spec_gist")),
            _normalize(memory.get("verdict")),
            tuple(sorted(_normalize(s)
                         for s in memory.get("failure_signatures") or [])),
        )
        groups.setdefault(key, []).append(memory)
    duplicates = []
    for group in groups.values():
        if len(group) < 2:
            continue
        group = sorted(group, key=lambda m: m.get("id") or 0)
        duplicates.append({
            "item_id": group[0].get("item_id"),
            "title": str(group[0].get("title") or "")[:120],
            "verdict": group[0].get("verdict"),
            "count": len(group),
            "memory_ids": [m.get("id") for m in group],
            "run_ids": [m.get("run_id") for m in group],
        })
    duplicates.sort(key=lambda d: (-d["count"], d["memory_ids"][0] or 0))

    evidence: dict = {}
    for memory in memories:
        for signature in set(memory.get("failure_signatures") or []):
            evidence.setdefault(signature, []).append(memory.get("id"))
    proposal_worthy = []
    for signature, ids in evidence.items():
        if len(ids) < threshold:
            continue
        exists = None
        if rules_dir is not None:
            exists = (Path(rules_dir) / "proposals"
                      / proposal_filename(signature)).exists()
            if exists:
                continue
        proposal_worthy.append({
            "signature": signature,
            "count": len(ids),
            "memory_ids": sorted(ids),
            "proposal_exists": exists,
        })
    proposal_worthy.sort(key=lambda p: (-p["count"], p["signature"]))

    newest_by_item: dict = {}
    for memory in memories:
        item_id = memory.get("item_id")
        created = memory.get("created_at") or 0
        if created > newest_by_item.get(item_id, -1):
            newest_by_item[item_id] = created
    cutoff = now - stale_days * 86400
    stale = []
    for memory in memories:
        created = memory.get("created_at") or 0
        if created >= cutoff:
            continue
        if newest_by_item.get(memory.get("item_id"), created) <= created:
            continue  # sole/newest history for the item: never stale
        stale.append({
            "memory_id": memory.get("id"),
            "run_id": memory.get("run_id"),
            "item_id": memory.get("item_id"),
            "title": str(memory.get("title") or "")[:120],
            "age_days": int((now - created) // 86400),
        })
    stale.sort(key=lambda s: (-s["age_days"], s["memory_id"] or 0))

    return {
        "total": len(memories),
        "threshold": threshold,
        "stale_days": stale_days,
        "duplicates": duplicates[:_CONSOLIDATE_CAP],
        "duplicates_total": len(duplicates),
        "proposal_worthy": proposal_worthy[:_CONSOLIDATE_CAP],
        "proposal_worthy_total": len(proposal_worthy),
        "stale": stale[:_CONSOLIDATE_CAP],
        "stale_total": len(stale),
        "nothing_pending": not (duplicates or proposal_worthy or stale),
    }
