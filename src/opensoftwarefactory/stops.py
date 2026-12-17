"""Stop-permanence classification for terminal run verdicts.

A verdict says how a run ended; it does not say whether running
again could help. Every terminal stop therefore also carries a
``stop_kind``:

- ``none``      — kept: there was no stop.
- ``retryable`` — a corrected spec/code, or a later retry once a
                  transient condition clears, may proceed: the
                  same-failure circuit breaker, a failed check,
                  attempt-limit exhaustion, a dependency that was
                  not kept yet, a quota / model error.
- ``permanent`` — retrying unchanged must not proceed; a human
                  must act first: an explicit human stop, a
                  human-only action gate, criteria awaiting human
                  proof, a budget ceiling a human set.

Classification is mechanical, from the verdict plus its recorded
detail and events — never from model judgment. Missing or unknown
evidence classifies conservatively as ``permanent``: an
unexplained stop is never silently retryable. The label weakens
no gate; it only records, reports, and (where an automatic
requeue path exists) refuses to requeue a permanent stop without
a recorded human decision.
"""

from __future__ import annotations

STOP_KINDS = ("none", "retryable", "permanent")

STOP_KIND_LABELS = {
    "none": "none — kept, no stop",
    "retryable": ("retryable — a corrected attempt, or a later retry "
                  "once the condition clears, may proceed"),
    "permanent": ("permanent — retrying unchanged must not proceed; "
                  "a human must act first"),
}

# Recorded evidence that a human must act before any retry. Checked
# first, so a permanent signal always wins over a retryable one
# recorded in the same run.
_PERMANENT_MARKERS = (
    "human-only",
    "human_only",
    "human stop",
    "human_stop",
    "rejected-by-human",
    "awaiting human proof",
    "criterion-awaiting-human",
    "budget exceeded",
    "budget-exceeded",
)

# Recorded evidence that a corrected / later attempt may proceed.
_RETRYABLE_MARKERS = (
    "circuit breaker",
    "quota",
    "rate limit",
    "rate-limit",
    "429",
    "model error",
    "attempt limit reached",
    "was not kept",
    "dependency-not-kept",
    "check failed",
    "proof failed",
    "fixture check failed",
    "revert test",
    "got worse",
    "critic blocking",
    "design stage failed",
    "harness reported failure",
    "same failure",
)


def _evidence_text(detail: str, events) -> str:
    parts = [detail or ""]
    for event in events or ():
        if not isinstance(event, dict):
            continue
        parts.append(str(event.get("stage") or ""))
        parts.append(str(event.get("kind") or ""))
        for key in ("detail", "payload"):
            value = event.get(key)
            if isinstance(value, dict):
                parts.extend(str(v) for v in value.values())
            elif value:
                parts.append(str(value))
    return "\n".join(parts).lower()


def has_permanent_stop_evidence(detail: str = "", events=None) -> bool:
    """True when the recorded evidence names a stop a human must
    clear (human-only gate, human proof, explicit human stop,
    budget ceiling) — as opposed to no evidence at all."""
    text = _evidence_text(detail, events)
    return any(marker in text for marker in _PERMANENT_MARKERS)


def classify_stop(verdict: str | None, detail: str = "",
                  events=None) -> str:
    """The stop kind for a terminal verdict, from its recorded
    detail and events. Unknown verdicts and unexplained stops are
    ``permanent`` — never silently retryable."""
    if verdict == "kept":
        return "none"
    text = _evidence_text(detail, events)
    if any(marker in text for marker in _PERMANENT_MARKERS):
        return "permanent"
    if verdict in ("stopped", "failed", "rejected", "needs-human") \
            and any(marker in text for marker in _RETRYABLE_MARKERS):
        return "retryable"
    # needs-human with no quota/model evidence, an interrupted or
    # otherwise unexplained stop, an unknown verdict: a human
    # looks first.
    return "permanent"


def may_auto_requeue(stop_kind: str | None) -> bool:
    """Whether an automatic path may requeue this stop without a
    recorded human decision. Only a retryable stop may; a
    permanent or unknown stop may not, and a kept run has nothing
    to requeue."""
    return stop_kind == "retryable"
