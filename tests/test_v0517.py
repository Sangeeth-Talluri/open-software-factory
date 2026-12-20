"""v0.5.17: a human hold, an integrity stop, and a stale
machine refusal are different states.

A human ship-hold stays enforced across commits until a
recorded human lift; a tamper/integrity stop stays locked
until a recorded human decision after a recorded
investigation; a machine refusal recorded against an old HEAD
is superseded by a clean follow-up at a new HEAD instead of
locking it — and only then. Missing evidence is ``unknown``
and blocks, never silently released. Classification is
mechanical, from recorded fields (holds.py), and the run
report labels hold records a caller recorded on the run's
events. Labelling and blocking only: no gate weakened, and
the failed evaluation behind a refusal is preserved as a
lead, never a check weakened to pass.
"""

from opensoftwarefactory.holds import (HOLD_STATES,
                                       blocking_holds, hold_state,
                                       hold_states)
from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.report import render_report
from opensoftwarefactory.store import Store


def test_human_hold_survives_head_change_and_clean_followup():
    record = {"kind": "human-hold", "detail": "do not ship yet",
              "placed_by": "owner", "recorded_head": "aaa111"}
    s = hold_state(record, current_head="bbb222",
                   followup_clean=True)
    assert s["state"] == "human-hold"
    assert s["blocking"] is True
    assert "new HEAD" in s["note"]


def test_human_hold_released_only_by_recorded_human_lift():
    base = {"kind": "human-hold", "recorded_head": "aaa111"}
    assert hold_state(base, current_head="aaa111")["blocking"]
    # A machine cannot lift a human hold.
    for lifter in ("machine", "auto", "system", "", None):
        s = hold_state({**base, "lifted_by": lifter},
                       current_head="bbb222",
                       followup_clean=True)
        assert s["state"] == "human-hold", lifter
        assert s["blocking"] is True, lifter
    s = hold_state({**base, "lifted_by": "owner"},
                   current_head="aaa111")
    assert s["state"] == "released"
    assert s["blocking"] is False
    assert "owner" in s["note"]


def test_integrity_stop_never_auto_superseded():
    record = {"kind": "integrity-stop",
              "detail": "recorded evidence was altered",
              "recorded_head": "aaa111"}
    s = hold_state(record, current_head="bbb222",
                   followup_clean=True)
    assert s["state"] == "integrity-stop"
    assert s["blocking"] is True
    assert "never auto-supersede" in s["note"]


def test_integrity_stop_needs_lift_and_investigation():
    base = {"kind": "integrity-stop", "recorded_head": "aaa111"}
    # Lift without a recorded investigation: still locked.
    s = hold_state({**base, "lifted_by": "owner"},
                   current_head="bbb222", followup_clean=True)
    assert s["state"] == "integrity-stop"
    assert s["blocking"] is True
    assert "no investigation is recorded" in s["note"]
    # Investigation without a human lift: still locked.
    s = hold_state({**base, "investigation": "checked; benign"},
                   current_head="bbb222", followup_clean=True)
    assert s["state"] == "integrity-stop"
    assert s["blocking"] is True
    # Both recorded: released.
    s = hold_state({**base, "lifted_by": "owner",
                    "investigation": "checked; benign"},
                   current_head="bbb222")
    assert s["state"] == "released"
    assert s["blocking"] is False


def test_stale_refusal_superseded_only_when_head_changed_and_clean():
    record = {"kind": "machine-refusal",
              "detail": "check failed locally",
              "recorded_head": "aaa111"}
    s = hold_state(record, current_head="bbb222",
                   followup_clean=True)
    assert s["state"] == "stale-refusal"
    assert s["blocking"] is False
    assert "aaa111" in s["note"] and "bbb222" in s["note"]
    # The original failure stays on the record as a lead.
    assert "lead" in s["note"]


def test_refusal_at_current_head_still_blocks_even_if_clean():
    record = {"kind": "machine-refusal",
              "recorded_head": "aaa111"}
    s = hold_state(record, current_head="aaa111",
                   followup_clean=True)
    assert s["state"] == "active-refusal"
    assert s["blocking"] is True
    assert "never a check weakened to pass" in s["note"]


def test_refusal_with_unclean_followup_still_blocks():
    record = {"kind": "machine-refusal",
              "recorded_head": "aaa111"}
    s = hold_state(record, current_head="bbb222",
                   followup_clean=False)
    assert s["state"] == "active-refusal"
    assert s["blocking"] is True


def test_missing_evidence_is_unknown_and_blocking():
    cases = [
        # No kind: the release rule is unknown.
        ({"detail": "something stopped"}, "bbb222", True),
        # Unrecognized kind.
        ({"kind": "probably-fine"}, "bbb222", True),
        # A lift on an unknown kind releases nothing.
        ({"kind": "mystery", "lifted_by": "owner"}, "bbb222", True),
        # Refusal with no recorded HEAD to compare.
        ({"kind": "machine-refusal"}, "bbb222", True),
        # Refusal with no current HEAD supplied.
        ({"kind": "machine-refusal", "recorded_head": "aaa111"},
         None, True),
        # HEAD changed but follow-up result not recorded.
        ({"kind": "machine-refusal", "recorded_head": "aaa111"},
         "bbb222", None),
        # Follow-up recorded as something other than a boolean.
        ({"kind": "machine-refusal", "recorded_head": "aaa111"},
         "bbb222", "yes"),
        # Not a record at all.
        ("human-hold", "bbb222", True),
        (None, "bbb222", True),
    ]
    for record, head, clean in cases:
        s = hold_state(record, current_head=head,
                       followup_clean=clean)
        assert s["state"] == "unknown", record
        assert s["blocking"] is True, record


def test_record_fields_can_carry_the_comparison():
    # ``head`` spelling, and current_head / followup_clean
    # recorded on the record itself.
    record = {"kind": "machine-refusal", "head": "aaa111",
              "current_head": "bbb222", "followup_clean": True}
    assert hold_state(record)["state"] == "stale-refusal"
    # An explicit argument wins over the recorded field.
    s = hold_state(record, followup_clean=False)
    assert s["state"] == "active-refusal"


def test_machine_refusal_released_by_recorded_human_lift():
    record = {"kind": "machine-refusal",
              "recorded_head": "aaa111", "lifted_by": "owner"}
    s = hold_state(record, current_head="aaa111")
    assert s["state"] == "released"
    assert s["blocking"] is False


def test_blocking_holds_filters_released_and_stale_only():
    records = [
        {"kind": "human-hold", "recorded_head": "aaa111"},
        {"kind": "integrity-stop", "recorded_head": "aaa111"},
        {"kind": "machine-refusal", "recorded_head": "aaa111"},
        {"kind": "human-hold", "lifted_by": "owner"},
        {"detail": "unexplained"},
    ]
    states = hold_states(records, current_head="bbb222",
                         followup_clean=True)
    assert [s["state"] for s in states] == [
        "human-hold", "integrity-stop", "stale-refusal",
        "released", "unknown"]
    assert all(s["state"] in HOLD_STATES for s in states)
    blocking = blocking_holds(records, current_head="bbb222",
                              followup_clean=True)
    assert [s["state"] for s in blocking] == [
        "human-hold", "integrity-stop", "unknown"]
    assert blocking_holds(None) == []
    assert hold_states(None) == []
    # A single record dict is one hold, not an iterable of keys.
    assert len(hold_states({"kind": "human-hold"})) == 1


def _render(tmp_path, events):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    for stage, kind, detail in events:
        s.log_event(run_id, stage, kind, detail)
    item = WorkItem(id="i1", title="Title", spec_text="spec",
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "kept", "ok")
    s.close()
    return text


def test_report_labels_recorded_holds(tmp_path):
    text = _render(tmp_path, [
        ("holds", "recorded", {
            "current_head": "bbb222", "followup_clean": True,
            "holds": [
                {"kind": "human-hold", "detail": "do not ship",
                 "recorded_head": "aaa111"},
                {"kind": "machine-refusal",
                 "detail": "local check failed",
                 "recorded_head": "aaa111"},
            ]}),
        ("holds", "recorded",
         {"kind": "integrity-stop", "detail": "evidence altered",
          "recorded_head": "aaa111"}),
    ])
    assert "## Holds" in text
    assert "**2 of 3 recorded hold(s) still block**" in text
    assert "**human-hold** (blocking) — do not ship" in text
    assert "**stale-refusal** (not blocking)" in text
    assert "**integrity-stop** (blocking)" in text


def test_report_without_hold_records_is_unchanged(tmp_path):
    text = _render(tmp_path, [("build", "done", {"ok": True})])
    assert "## Holds" not in text
