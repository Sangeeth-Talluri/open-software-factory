"""v0.5.8: change-restraint / risky-logic test report.

Reuse first, smallest change: restraint is measured by whether
risky logic ships with a test, not by lines added. The report is
deterministic over the diff, a warning for the human and context
for the critic — never a blocking gate, heuristic not proof.
"""

from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.report import render_report
from opensoftwarefactory.restraint import analyze_diff
from opensoftwarefactory.store import Store

RISKY = """\
diff --git a/src/billing.py b/src/billing.py
--- a/src/billing.py
+++ b/src/billing.py
@@ -1,2 +1,3 @@
 keep
-charge(card)
+charge(card, amount)
+refund(card)
"""

WITH_TEST = RISKY + """\
diff --git a/tests/test_billing.py b/tests/test_billing.py
--- a/tests/test_billing.py
+++ b/tests/test_billing.py
@@ -1 +1,2 @@
 keep
+def test_refund(): ...
"""


def test_risky_logic_without_test_change_warns():
    r = analyze_diff(RISKY)
    assert r["verdict"] == "warning"
    assert r["message"] == "risky logic changed without a test change"
    assert r["risky_areas"] == {"payment/money": ["src/billing.py"]}
    assert r["tests_touched"] is False and r["test_files"] == []
    assert r["file_count"] == 1
    assert r["lines_added"] == 2 and r["lines_removed"] == 1
    assert r["heuristic"] is True


def test_risky_logic_with_test_change_is_ok():
    r = analyze_diff(WITH_TEST)
    assert r["verdict"] == "ok" and r["message"] == "ok"
    assert r["tests_touched"] is True
    assert r["test_files"] == ["tests/test_billing.py"]
    # The risky area is still reported; only the warning clears.
    assert r["risky_areas"] == {"payment/money": ["src/billing.py"]}


def test_non_risky_change_is_ok_without_tests():
    r = analyze_diff("""\
diff --git a/src/greeting.py b/src/greeting.py
--- a/src/greeting.py
+++ b/src/greeting.py
@@ -1 +1 @@
-hello
+hello there
""")
    assert r["verdict"] == "ok" and r["risky_areas"] == {}
    assert r["lines_added"] == 1 and r["lines_removed"] == 1


def test_empty_diff_is_ok_and_zero():
    for text in ("", "(no textual change detected)"):
        r = analyze_diff(text)
        assert r["verdict"] == "ok"
        assert r["file_count"] == 0 and r["files_changed"] == []
        assert r["lines_added"] == 0 and r["lines_removed"] == 0
        assert r["risky_areas"] == {} and r["tests_touched"] is False


def test_deletion_heavy_diff_counts_and_marks_deletion():
    removed = "\n".join(f"-line {i}" for i in range(50))
    r = analyze_diff(f"""\
diff --git a/src/old_report.py b/src/old_report.py
--- a/src/old_report.py
+++ /dev/null
@@ -1,50 +0,0 @@
{removed}
diff --git a/src/keep.py b/src/keep.py
--- a/src/keep.py
+++ b/src/keep.py
@@ -1 +1 @@
-a
+b
""")
    assert r["files_deleted"] == ["src/old_report.py"]
    assert r["file_count"] == 2
    assert r["lines_removed"] == 51 and r["lines_added"] == 1
    assert r["risky_areas"]["deletion"] == ["src/old_report.py"]
    assert r["verdict"] == "warning"  # deletion, no test change


def test_prose_and_test_files_do_not_mark_risky_areas():
    r = analyze_diff("""\
diff --git a/docs/payments.md b/docs/payments.md
--- a/docs/payments.md
+++ b/docs/payments.md
@@ -1 +1 @@
-old
+how billing, auth, and secrets work
diff --git a/tests/test_auth.py b/tests/test_auth.py
--- a/tests/test_auth.py
+++ b/tests/test_auth.py
@@ -1 +1,2 @@
 keep
+def test_login_password(): ...
""")
    assert r["risky_areas"] == {} and r["verdict"] == "ok"
    assert r["test_files"] == ["tests/test_auth.py"]


def test_non_hunk_text_never_inflates_counts():
    # The critic bundle appends current file contents after the
    # diff; those lines are not hunk lines and must not count.
    r = analyze_diff(RISKY + "--- src/billing.py (current content) ---\n"
                     "+not a diff line\ncharge(card)\n")
    assert r["lines_added"] == 2 and r["lines_removed"] == 1
    assert r["file_count"] == 1


def test_report_renders_change_restraint_section(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_event(run_id, "restraint", "report", analyze_diff(RISKY))
    item = WorkItem(id="i1", title="Title", spec_text="spec",
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "kept", "ok")
    assert "## Change restraint" in text
    assert "risky logic changed without a test change" in text
    assert "heuristic" in text and "not a gate" in text
    assert "Files changed: 1 (+2 / -1 lines)" in text
    assert "Test files touched: none" in text
    assert "Risky area **payment/money**: src/billing.py" in text
    s.close()
