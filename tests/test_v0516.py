"""v0.5.16: review scrutiny scales with irreversibility.

The restraint report now derives how many review seats a change
calls for: 1 (light) for a small reversible change, 2 (standard)
for a reversible change that is risky or larger than small, 3
(upfront, before it is kept or runs) for a hard-to-reverse
change, and ``unproven`` — at least standard, never single-seat
— when reversibility is unknown. The factory seats its one
cross-family critic, records required versus actually seated in
the restraint report, the critic prompt, the critic event, and
the run report, and labels coverage ``degraded`` when fewer
seats were seated than required. Derivation and labelling only:
no extra model calls, no gate change, and restraint events
recorded before v0.5.16 still render, with scrutiny honestly
shown as unproven / not recorded.
"""

import sys

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, make_item
from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.report import render_report
from opensoftwarefactory.restraint import (analyze_diff,
                                          derive_review_scrutiny,
                                          review_coverage)
from opensoftwarefactory.store import Store

PY = sys.executable


def _diff(path, removed, added):
    return (f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n+++ b/{path}\n"
            f"@@ -1 +1 @@\n-{removed}\n+{added}\n")


def test_small_reversible_change_is_one_seat():
    r = analyze_diff(_diff("src/greeting.py", "hello", "hello there"))
    assert r["review_scrutiny_level"] == "light"
    assert r["review_seats_required"] == 1
    assert "1 review seat is enough" in r["review_scrutiny_note"]
    assert r["verdict"] == "ok"  # verdict semantics unchanged


def test_risky_reversible_change_is_standard_two_seats():
    r = analyze_diff(_diff("src/auth.py", "login(user)",
                           "login(user, mfa=True)"))
    assert r["reversibility"] == "reversible"
    assert r["review_scrutiny_level"] == "standard"
    assert r["review_seats_required"] == 2
    assert "risky areas (auth)" in r["review_scrutiny_note"]


def test_large_reversible_change_is_standard_two_seats():
    diff = "".join(
        _diff(f"src/mod{i}.py", "x = 1", "x = 2") for i in range(4))
    r = analyze_diff(diff)
    assert r["reversibility"] == "reversible"
    assert r["risky_areas"] == {}
    assert r["review_scrutiny_level"] == "standard"
    assert r["review_seats_required"] == 2
    assert "size (4 file(s)" in r["review_scrutiny_note"]


def test_small_bounds_are_exact():
    # At the bound: light. One line or one file over: standard.
    at = derive_review_scrutiny("reversible", {}, [], 3, 100)
    assert (at["level"], at["seats_required"]) == ("light", 1)
    over_lines = derive_review_scrutiny("reversible", {}, [], 3, 101)
    assert (over_lines["level"],
            over_lines["seats_required"]) == ("standard", 2)
    over_files = derive_review_scrutiny("reversible", {}, [], 4, 10)
    assert (over_files["level"],
            over_files["seats_required"]) == ("standard", 2)


def test_hard_to_reverse_is_three_seats_upfront():
    for path, added, area in (
            ("src/billing.py", "charge(card, amount)",
             "payment/money"),
            ("src/cleanup.py", "cursor.execute('delete from users')",
             "deletion"),
            ("db/migrations/002_age.py",
             "alter table users add column age int",
             "migration/schema"),
            ("src/config.py", "api_key = load_from_env()",
             "secrets/credentials")):
        r = analyze_diff(_diff(path, "pass", added))
        assert r["reversibility"] == "hard-to-reverse", path
        assert r["review_scrutiny_level"] == "upfront", path
        assert r["review_seats_required"] == 3, path
        assert r["review_scrutiny_timing"] == \
            "upfront, before it is kept or runs"
        assert area in r["review_scrutiny_note"]
        assert "3 review seats required, seated upfront" \
            in r["review_scrutiny_note"]


def test_unknown_reversibility_is_unproven_never_single_seat():
    for text in ("", "(no textual change detected)"):
        r = analyze_diff(text)
        assert r["reversibility"] == "unknown"
        assert r["review_scrutiny_level"] == "unproven"
        assert r["review_seats_required"] == 2
        assert "must not be treated as safe or single-seat" \
            in r["review_scrutiny_note"]


def test_unrecognized_reversibility_is_unproven():
    s = derive_review_scrutiny("probably-fine", {}, [], 1, 2)
    assert s["level"] == "unproven"
    assert s["seats_required"] == 2


def test_review_coverage_full_degraded_unproven():
    assert review_coverage(1, 1)["status"] == "full"
    assert review_coverage(2, 3)["status"] == "full"
    degraded = review_coverage(3, 1)
    assert degraded["status"] == "degraded"
    assert "only 1 of 3 required" in degraded["note"]
    assert "Seat 2 more reviewer(s)" in degraded["note"]
    assert "strongest dissenting finding" in degraded["note"]
    # Not recorded either way: coverage cannot be claimed.
    assert review_coverage(None, 1)["status"] == "unproven"
    assert review_coverage(3, None)["status"] == "unproven"
    assert review_coverage(0, 0)["status"] == "unproven"


def _render(tmp_path, restraint_event):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_event(run_id, "restraint", "report", restraint_event)
    item = WorkItem(id="i1", title="Title", spec_text="spec",
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "kept", "ok")
    s.close()
    return text


def test_report_renders_scrutiny_and_degraded_coverage(tmp_path):
    event = analyze_diff(_diff("src/billing.py", "charge(card)",
                               "charge(card, amount)"))
    # As the factory records it: one critic actually seated.
    event["review_seats_actual"] = 1
    coverage = review_coverage(event["review_seats_required"], 1)
    event["review_coverage"] = coverage["status"]
    event["review_coverage_note"] = coverage["note"]
    text = _render(tmp_path, event)
    assert "Review scrutiny: **upfront**" in text
    assert "3 review seat(s) required" in text
    assert "1 seated" in text
    assert "Review coverage: **degraded**" in text
    assert "only 1 of 3 required review seat(s) seated" in text


def test_report_without_seated_count_is_unproven_coverage(tmp_path):
    # A bare restraint report knows what is required, not what
    # was seated: coverage is unproven, never assumed full.
    event = analyze_diff(_diff("src/billing.py", "charge(card)",
                               "charge(card, amount)"))
    text = _render(tmp_path, event)
    assert "Review scrutiny: **upfront**" in text
    assert "Review coverage: **unproven**" in text
    assert "full scrutiny must not be assumed" in text


def test_report_renders_old_style_event_without_scrutiny(tmp_path):
    old = analyze_diff(_diff("src/billing.py", "charge(card)",
                             "charge(card, amount)"))
    for field in ("review_scrutiny_level", "review_seats_required",
                  "review_scrutiny_timing", "review_scrutiny_note"):
        del old[field]
    text = _render(tmp_path, old)
    assert "Review scrutiny: **unproven**" in text
    assert "not recorded for this run" in text
    assert "do not assume one review seat was enough" in text


def _factory(repo, tmp_path, harness, seen):
    def critic_fn(messages):
        seen["prompt"] = messages[-1].content
        return '{"findings": []}'

    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db",
        reports_dir=tmp_path / "reports", rules_dir=None,
        human_only=["deploy", "change-config"])
    return Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(critic_fn, family="beta"),
        harness=harness)


def test_factory_records_degraded_coverage_for_billing(repo, tmp_path):
    seen = {}
    harness = ScriptedHarness({
        "billing.py": "def charge(card, amount):\n"
                      "    return amount\n",
        "tests/test_billing.py":
            "from billing import charge\n\n\n"
            "def test_charge():\n"
            "    assert charge('card', 5) == 5\n",
    })
    factory = _factory(repo, tmp_path, harness, seen)
    item = make_item(
        item_id="billing-001", title="Charge amounts",
        areas=("billing.py", "tests/"),
        acceptance=f"{PY} -m pytest tests/test_billing.py -q",
        measure=False)
    outcome = factory.run_item(item)
    # Labelling only, no new gate: degraded coverage does not
    # by itself stop the keep — it directs the human who merges.
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    restraint = [e["detail"] for e in events
                 if e["stage"] == "restraint"][-1]
    assert restraint["review_scrutiny_level"] == "upfront"
    assert restraint["review_seats_required"] == 3
    assert restraint["review_seats_actual"] == 1
    assert restraint["review_coverage"] == "degraded"
    critic = [e["detail"] for e in events
              if e["stage"] == "critic"][-1]
    assert critic["review_seats_required"] == 3
    assert critic["review_seats_actual"] == 1
    assert critic["review_coverage"] == "degraded"
    # The critic is told the seats required, that coverage is
    # degraded, and to preserve its strongest dissent.
    assert "3 review seats required, seated upfront" in seen["prompt"]
    assert "Review coverage: degraded" in seen["prompt"]
    assert "strongest dissenting concern" in seen["prompt"]


def test_factory_records_full_coverage_for_small_change(repo, tmp_path):
    seen = {}
    harness = ScriptedHarness({
        "stringtools.py": GOOD_STRINGTOOLS,
        "tests/test_stringtools.py": REAL_TESTS,
    })
    factory = _factory(repo, tmp_path, harness, seen)
    outcome = factory.run_item(make_item(measure=False))
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    restraint = [e["detail"] for e in events
                 if e["stage"] == "restraint"][-1]
    assert restraint["review_scrutiny_level"] == "light"
    assert restraint["review_seats_required"] == 1
    assert restraint["review_seats_actual"] == 1
    assert restraint["review_coverage"] == "full"
    assert "Review coverage: full" in seen["prompt"]
    assert "only seated reviewer" not in seen["prompt"]
