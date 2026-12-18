"""v0.5.15: reversibility classification for a run's change.

Move fast where recovery is easy, slow down where it is not. The
restraint report now also classifies the change as ``reversible``
(reverting the code undoes it), ``hard-to-reverse`` (deletion,
migration/schema, payment/money, or secrets/credentials, whose
effect survives a revert once shipped or run), or ``unknown``
(no usable diff evidence — never silently reversible). It stays
a heuristic report for the human and context for the critic,
never a blocking gate; the existing verdict semantics are
unchanged, and restraint events recorded before v0.5.15 still
render, with reversibility honestly shown as not recorded.
"""

from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.report import render_report
from opensoftwarefactory.restraint import analyze_diff
from opensoftwarefactory.store import Store


def _diff(path, removed, added):
    return (f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n+++ b/{path}\n"
            f"@@ -1 +1 @@\n-{removed}\n+{added}\n")


def test_plain_change_is_reversible():
    r = analyze_diff(_diff("src/greeting.py", "hello", "hello there"))
    assert r["reversibility"] == "reversible"
    assert r["irreversible_areas"] == []
    assert "reverting the code undoes" in r["reversibility_note"]
    assert r["verdict"] == "ok"  # verdict semantics unchanged


def test_deletion_is_hard_to_reverse():
    r = analyze_diff("""\
diff --git a/src/old_report.py b/src/old_report.py
--- a/src/old_report.py
+++ /dev/null
@@ -1,2 +0,0 @@
-line one
-line two
""")
    assert r["reversibility"] == "hard-to-reverse"
    assert r["irreversible_areas"] == ["deletion"]
    assert "not restored by reverting" in r["reversibility_note"]
    assert "backup" in r["reversibility_note"]
    assert "human should review" in r["reversibility_note"]


def test_deletion_code_is_hard_to_reverse():
    r = analyze_diff(_diff("src/cleanup.py", "pass",
                           "cursor.execute('delete from users')"))
    assert r["reversibility"] == "hard-to-reverse"
    assert r["irreversible_areas"] == ["deletion"]


def test_migration_is_hard_to_reverse():
    r = analyze_diff(_diff("db/migrations/002_age.py", "pass",
                           "alter table users add column age int"))
    assert r["reversibility"] == "hard-to-reverse"
    assert r["irreversible_areas"] == ["migration/schema"]
    assert "down-migration or a restore" in r["reversibility_note"]
    assert "rollback/restore plan" in r["reversibility_note"]


def test_payment_is_hard_to_reverse():
    r = analyze_diff(_diff("src/billing.py", "charge(card)",
                           "charge(card, amount)"))
    assert r["reversibility"] == "hard-to-reverse"
    assert r["irreversible_areas"] == ["payment/money"]
    assert "already issued are not undone" in r["reversibility_note"]


def test_secrets_are_hard_to_reverse():
    r = analyze_diff(_diff("src/config.py", "x = 1",
                           "api_key = load_from_env()"))
    assert r["reversibility"] == "hard-to-reverse"
    assert r["irreversible_areas"] == ["secrets/credentials"]
    assert "must be rotated" in r["reversibility_note"]


def test_auth_only_is_reversible_but_risky():
    r = analyze_diff(_diff("src/auth.py", "login(user)",
                           "login(user, mfa=True)"))
    assert r["risky_areas"] == {"auth": ["src/auth.py"]}
    assert r["reversibility"] == "reversible"
    assert r["irreversible_areas"] == []
    # Reversible is not careless: the note still asks for care.
    assert "Reversible but risky (auth)" in r["reversibility_note"]
    assert "warrants care" in r["reversibility_note"]


def test_concurrency_and_parsing_are_reversible_but_risky():
    r = analyze_diff(_diff("src/worker.py", "run(job)",
                           "with lock: data = pickle.loads(blob)"))
    assert set(r["risky_areas"]) == {"concurrency",
                                     "untrusted-input parsing"}
    assert r["reversibility"] == "reversible"
    assert r["irreversible_areas"] == []


def test_irreversible_area_wins_over_reversible_ones():
    r = analyze_diff(
        _diff("src/auth.py", "login(user)", "login(user, mfa=True)")
        + _diff("src/billing.py", "charge(card)",
                "charge(card, amount)"))
    assert r["reversibility"] == "hard-to-reverse"
    # Only the areas that drove it are listed.
    assert r["irreversible_areas"] == ["payment/money"]


def test_empty_diff_is_unknown_never_reversible():
    for text in ("", "(no textual change detected)",
                 "not a diff at all"):
        r = analyze_diff(text)
        assert r["reversibility"] == "unknown"
        assert r["irreversible_areas"] == []
        assert "must not be treated as reversible" \
            in r["reversibility_note"]
        assert r["verdict"] == "ok"  # verdict semantics unchanged


def test_header_only_diff_is_unknown():
    # A binary/mode-only change shows file headers but no changed
    # lines: no evidence about reversibility either way.
    r = analyze_diff("""\
diff --git a/assets/logo.png b/assets/logo.png
--- a/assets/logo.png
+++ b/assets/logo.png
""")
    assert r["file_count"] == 1
    assert r["reversibility"] == "unknown"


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


def test_report_renders_reversibility(tmp_path):
    event = analyze_diff(_diff("src/billing.py", "charge(card)",
                               "charge(card, amount)"))
    text = _render(tmp_path, event)
    assert "## Change restraint" in text
    assert "Reversibility: **hard-to-reverse**" in text
    assert "irreversible areas: payment/money" in text
    assert "already issued are not undone" in text


def test_report_renders_old_style_event_without_new_fields(tmp_path):
    # A restraint event recorded before v0.5.15: no reversibility
    # fields. It must still render, honestly labelled unknown —
    # never silently reversible.
    old = analyze_diff(_diff("src/billing.py", "charge(card)",
                             "charge(card, amount)"))
    for field in ("reversibility", "irreversible_areas",
                  "reversibility_note"):
        del old[field]
    text = _render(tmp_path, old)
    assert "## Change restraint" in text
    assert "Risky area **payment/money**: src/billing.py" in text
    assert "Reversibility: **unknown**" in text
    assert "not recorded for this run" in text
    assert "do not assume a revert would undo it" in text
