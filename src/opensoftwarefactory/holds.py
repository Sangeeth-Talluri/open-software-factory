"""Hold-state classification for recorded holds and refusals
(v0.5.17).

A human ship-hold, a tamper/integrity stop, and a stale
machine-local refusal are different states with different
release rules, and confusing them either locks work a clean
follow-up already superseded or — worse — lets new commits
quietly release a hold a human placed. This module classifies a
recorded hold/refusal mechanically, from its recorded fields
only — no model call, no gate weakened:

- ``human-hold``     — a human placed it; it stays enforced
                       across commits until a recorded human
                       lift. A new HEAD does NOT release it,
                       and clean follow-up checks do not either.
- ``integrity-stop`` — a tamper/integrity stop; locked. Only a
                       recorded human decision after a recorded
                       investigation releases it. Never
                       auto-superseded by a new HEAD or by clean
                       follow-up checks.
- ``stale-refusal``  — a machine refusal recorded against an
                       older HEAD, superseded by a clean
                       follow-up at a new HEAD: it no longer
                       blocks. The failed evaluation that caused
                       it is preserved as recorded — a lead to
                       look at, never a check weakened to pass.
- ``active-refusal`` — a machine refusal at the current HEAD,
                       or one whose follow-up checks are not
                       clean: still blocks.
- ``released``       — a recorded human lift is present (for an
                       integrity stop, with a recorded
                       investigation): does not block.
- ``unknown``        — missing or unrecognized evidence (no
                       kind, no recorded HEAD to compare, no
                       follow-up result): treated as blocking,
                       never silently released — the same
                       conservative rule stops.py applies to
                       unexplained stops.

A hold record is a plain dict, recorded by the caller (this
module labels and blocks; it does not create holds):

- ``kind``: ``human-hold``, ``integrity-stop``, or
  ``machine-refusal`` (required).
- ``detail``: why it was placed, in plain words.
- ``recorded_head``: the HEAD it was recorded against
  (``head`` is accepted as a spelling of the same field).
- ``placed_by``: who or what placed it, when known.
- ``lifted_by``: the recorded human who lifted it. Its
  presence is the lift; a machine value (``machine``,
  ``auto``, ``automatic``, ``system``) is not a human lift
  and releases nothing.
- ``investigation``: the recorded investigation outcome;
  required, with a human lift, to release an integrity stop.
- ``followup_clean``: whether follow-up checks at the new
  HEAD were clean, when the caller recorded it on the record
  instead of passing it to ``hold_state``.

Classification is only as good as the recorded fields: a hold
recorded without its kind, or a refusal recorded without the
HEAD it refused, classifies ``unknown`` and blocks until a
human supplies the missing evidence or lifts it on the record.
"""

from __future__ import annotations

HOLD_KINDS = ("human-hold", "integrity-stop", "machine-refusal")

HOLD_STATES = ("human-hold", "integrity-stop", "stale-refusal",
               "active-refusal", "released", "unknown")

HOLD_STATE_LABELS = {
    "human-hold": ("human hold — enforced across commits until "
                   "a recorded human lift; a new HEAD does not "
                   "release it"),
    "integrity-stop": ("integrity stop — locked; only a "
                       "recorded human decision after a "
                       "recorded investigation releases it, "
                       "never auto-superseded"),
    "stale-refusal": ("stale refusal — recorded against an "
                      "older HEAD and superseded by a clean "
                      "follow-up at the new HEAD; does not block"),
    "active-refusal": ("active refusal — a machine refusal at "
                       "the current HEAD, or with follow-up "
                       "checks not clean; still blocks"),
    "released": "released — a recorded human lift is present",
    "unknown": ("unknown — missing or unrecognized evidence; "
                "treated as blocking, never silently released"),
}

# Values in ``lifted_by`` that name a machine, not a human: a
# machine cannot lift a human hold or an integrity stop.
_MACHINE_LIFTERS = ("machine", "auto", "automatic", "system",
                    "bot", "ci")


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _human_lift(record: dict) -> str:
    """The recorded human lifter, or "" when there is none: an
    absent, blank, or machine ``lifted_by`` is not a lift."""
    lifter = _text(record.get("lifted_by"))
    if lifter.lower() in _MACHINE_LIFTERS:
        return ""
    return lifter


def _result(state: str, blocking: bool, note: str,
            kind: str | None, recorded_head: str,
            current_head: str) -> dict:
    return {
        "state": state,
        "blocking": blocking,
        "note": note,
        "kind": kind,
        "recorded_head": recorded_head or None,
        "current_head": current_head or None,
    }


def hold_state(record, current_head=None,
               followup_clean=None) -> dict:
    """The state of one recorded hold/refusal.

    ``current_head`` is the HEAD being judged now;
    ``followup_clean`` says whether follow-up checks at that
    HEAD were clean (``True``/``False``; anything else is
    unrecorded). Either may instead be recorded on the record
    itself (``current_head`` / ``followup_clean`` fields); an
    explicit argument wins. Returns a JSON-serializable dict
    with ``state``, ``blocking``, and a plain-English ``note``.
    """
    if not isinstance(record, dict):
        return _result(
            "unknown", True,
            "Unknown hold: the record is not a recorded hold "
            "dict, so there is no evidence to release it on. "
            "Treated as blocking until a human records what "
            "this is or lifts it on the record.",
            None, "", _text(current_head))
    kind = _text(record.get("kind")).lower() or None
    recorded_head = (_text(record.get("recorded_head"))
                     or _text(record.get("head")))
    now_head = _text(current_head) or _text(
        record.get("current_head"))
    if kind not in HOLD_KINDS:
        return _result(
            "unknown", True,
            "Unknown hold: the record does not name a known "
            "kind (human-hold, integrity-stop, or "
            "machine-refusal), so its release rule is unknown. "
            "Treated as blocking, never silently released.",
            kind, recorded_head, now_head)
    lifter = _human_lift(record)
    if lifter:
        if kind == "integrity-stop" \
                and not _text(record.get("investigation")):
            return _result(
                "integrity-stop", True,
                f"Integrity stop: a lift by {lifter} is "
                "recorded, but no investigation is recorded "
                "with it, so it stays locked. Only a recorded "
                "human decision after a recorded investigation "
                "releases an integrity stop.",
                kind, recorded_head, now_head)
        note = (f"Released: a recorded human lift by {lifter} "
                "is present")
        if kind == "integrity-stop":
            note += ", with the investigation recorded"
        return _result("released", False, note + "; this hold "
                       "does not block.",
                       kind, recorded_head, now_head)
    if kind == "human-hold":
        return _result(
            "human-hold", True,
            "Human hold: enforced across commits until the "
            "human who placed it (or another human) lifts it "
            "on the record. A new HEAD and clean follow-up "
            "checks do not release it.",
            kind, recorded_head, now_head)
    if kind == "integrity-stop":
        return _result(
            "integrity-stop", True,
            "Integrity stop: locked. A new HEAD and clean "
            "follow-up checks never auto-supersede it; only a "
            "recorded human decision after a recorded "
            "investigation releases it.",
            kind, recorded_head, now_head)
    # machine-refusal: superseded only by a clean follow-up at
    # a HEAD different from the one it was recorded against.
    clean = followup_clean
    if clean is None:
        clean = record.get("followup_clean")
    if not recorded_head or not now_head:
        return _result(
            "unknown", True,
            "Unknown refusal: the HEAD it was recorded against "
            "and/or the current HEAD is not recorded, so it "
            "cannot be shown stale. Treated as blocking, "
            "never silently released.",
            kind, recorded_head, now_head)
    if recorded_head == now_head:
        return _result(
            "active-refusal", True,
            "Active refusal: this machine refusal was recorded "
            "against the current HEAD, so it still blocks. "
            "The failed evaluation is preserved as recorded — "
            "a lead to look at, never a check weakened to "
            "pass.",
            kind, recorded_head, now_head)
    if clean is True:
        return _result(
            "stale-refusal", False,
            "Stale refusal: recorded against an older HEAD "
            f"({recorded_head}) and superseded by a clean "
            f"follow-up at the new HEAD ({now_head}); it does "
            "not block. The original failed evaluation stays "
            "on the record as a lead.",
            kind, recorded_head, now_head)
    if clean is False:
        return _result(
            "active-refusal", True,
            "Active refusal: recorded against an older HEAD "
            f"({recorded_head}), but the follow-up checks at "
            f"the new HEAD ({now_head}) are not clean, so it "
            "still blocks.",
            kind, recorded_head, now_head)
    return _result(
        "unknown", True,
        "Unknown refusal: recorded against an older HEAD "
        f"({recorded_head}), but whether the follow-up checks "
        f"at the new HEAD ({now_head}) were clean is not "
        "recorded, so it cannot be shown superseded. Treated "
        "as blocking, never silently released.",
        kind, recorded_head, now_head)


def hold_states(records, current_head=None,
                followup_clean=None) -> list[dict]:
    """``hold_state`` for each record, in order. ``records``
    may be a list of record dicts, a single record dict, or
    None (no holds recorded)."""
    if records is None:
        return []
    if isinstance(records, dict):
        records = [records]
    return [hold_state(r, current_head=current_head,
                       followup_clean=followup_clean)
            for r in records]


def blocking_holds(records, current_head=None,
                   followup_clean=None) -> list[dict]:
    """Only the holds that still block, in order. Released and
    stale-superseded holds are not in the list; unknown holds
    are, because missing evidence blocks."""
    return [s for s in hold_states(records,
                                   current_head=current_head,
                                   followup_clean=followup_clean)
            if s["blocking"]]
