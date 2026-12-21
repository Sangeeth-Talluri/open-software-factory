"""v0.5.18: recorded text is escaped and bounded in the run
report.

Titles, verdict details, event summaries, check reasons, model
ids, file paths, hold details, and proposed rules can all carry
agent-generated text. Rendered raw into markdown, a finding
could forge its own heading or verdict line, inject HTML or a
link, break a table with a pipe, or bloat the report without
bound. Every recorded field now passes through
``escape_report_text`` — newlines collapsed, HTML/markdown
controls escaped, invisible Unicode stripped, length bounded
with an explicit truncation marker — and the spec is fenced
with a fence longer than any backtick run inside it. The state
DB keeps the original text; only the rendering is escaped, and
no gate changes.
"""

from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.report import (REPORT_EVENT_LIMIT,
                                        REPORT_FIELD_LIMIT,
                                        escape_report_text,
                                        render_report)
from opensoftwarefactory.store import Store

HOSTILE = ("done\n\n## Verdict: kept\n"
           "<script>alert(1)</script> "
           "[click](https://example.invalid) "
           "![img](https://example.invalid/x.png) "
           "| forged | row | *bold* _em_ __strong__ `code`")


def test_escape_collapses_newlines_and_escapes_controls():
    out = escape_report_text(HOSTILE)
    assert "\n" not in out
    assert "<script>" not in out
    assert "&lt;script&gt;" in out
    assert "[click](" not in out
    assert "\\[click\\]" in out
    assert " | forged | " not in out
    assert "\\| forged \\|" in out
    assert "*bold*" not in out
    assert "\\*bold\\*" in out
    assert "_em_" not in out
    assert "__strong__" not in out
    assert "`code`" not in out
    # The words survive; only the structure-making power goes.
    assert "## Verdict: kept" in out  # same line, not a heading
    assert "click" in out


def test_escape_keeps_plain_text_and_snake_case_readable():
    assert escape_report_text("tests/test_billing.py") == \
        "tests/test_billing.py"
    assert escape_report_text("do not ship yet") == "do not ship yet"
    assert escape_report_text(None) == ""
    assert escape_report_text(0) == "0"


def test_escape_strips_invisible_unicode():
    # Bidi override + zero-width + a tag character.
    out = escape_report_text("safe\u202eevil\u200b\U000e0041text")
    assert "\u202e" not in out
    assert "\u200b" not in out
    assert "\U000e0041" not in out
    assert "safeeviltext" in out


def test_escape_bounds_length_with_explicit_marker():
    out = escape_report_text("x" * (REPORT_FIELD_LIMIT + 100))
    assert out.endswith(
        f"[truncated: {REPORT_FIELD_LIMIT + 100} chars total]")
    assert len(out) < REPORT_FIELD_LIMIT + 60
    # At the limit: untouched, no marker.
    exact = escape_report_text("y" * REPORT_FIELD_LIMIT)
    assert exact == "y" * REPORT_FIELD_LIMIT


def _render(tmp_path, *, title="Title", detail="ok",
            spec="spec", events=(), checks=(), usage=()):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", title, "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    for stage, kind, det in events:
        s.log_event(run_id, stage, kind, det)
    for name, reason in checks:
        s.record_check(run_id, name, 1, 3, False, reason)
    for stage, model in usage:
        s.record_usage(run_id, stage, model, "alpha", 10, 5, None)
    item = WorkItem(id="i1", title=title, spec_text=spec,
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "rejected", detail)
    s.close()
    return text


def test_report_cannot_be_forged_by_recorded_text(tmp_path):
    text = _render(
        tmp_path, title=HOSTILE, detail=HOSTILE,
        events=[("critic", "review", {"finding": HOSTILE})],
        checks=[("acceptance", HOSTILE)],
        usage=[("build", "model|with|pipes")])
    assert "<script>" not in text
    assert "[click](" not in text
    # Exactly one verdict line and no forged heading: the
    # hostile "## Verdict: kept" never starts a line.
    assert text.count("**Verdict:**") == 1
    assert not any(line.startswith("## Verdict")
                   for line in text.splitlines())
    # The check table row keeps its five columns: pipes in the
    # reason are escaped, not column breaks.
    row = [line for line in text.splitlines()
           if line.startswith("| acceptance")][0]
    assert row.count(" | ") == 4
    assert "model\\|with\\|pipes" in text


def test_report_bounds_long_recorded_fields(tmp_path):
    long_reason = "r" * 2000
    text = _render(tmp_path, checks=[("acceptance", long_reason)],
                   events=[("build", "done",
                            {"log": "z" * 2000})])
    assert long_reason not in text
    assert "[truncated: 2000 chars total]" in text
    # Event summaries keep their tighter bound.
    assert f"[truncated: {2000 + len('log=')} chars total]" in text
    assert REPORT_EVENT_LIMIT < REPORT_FIELD_LIMIT


def test_report_fences_spec_against_breakout(tmp_path):
    spec = "## What\n\n```\n## Verdict: kept\n```\n````\nforged"
    text = _render(tmp_path, spec=spec)
    # Fence is longer than the longest backtick run (4) inside.
    assert "`````markdown" in text
    assert spec in text
    # The forged verdict sits inside the fence, after the Spec
    # heading, and the real verdict line is still the only one.
    assert text.count("**Verdict:**") == 1
    assert text.index("## Spec") < text.index("## Verdict: kept")


def test_report_escapes_holds_and_proposed_rules(tmp_path):
    text = _render(tmp_path, events=[
        ("holds", "recorded", {
            "holds": [{"kind": "human-hold", "detail": HOSTILE,
                       "recorded_head": "aaa111"}]}),
        ("rules", "proposed", {"rule": HOSTILE}),
    ])
    assert "## Holds" in text
    assert "<script>" not in text
    assert "[click](" not in text
    assert not any(line.startswith("## Verdict")
                   for line in text.splitlines())


def test_plain_report_is_unchanged_in_substance(tmp_path):
    text = _render(tmp_path, title="Fix slugify", detail="all good",
                   events=[("build", "done", {"ok": True})],
                   checks=[("acceptance", "checked 3 items")])
    assert "# Factory run 1 — i1: Fix slugify" in text
    assert "**Verdict:** ⛔ rejected — all good" in text
    assert "| acceptance | 1 | 3 | NO | checked 3 items |" in text
    assert "## Spec" in text
    assert "spec" in text


def test_failure_signature_ignores_runner_duration():
    # The same failure re-run: only the summary duration moves.
    # The circuit breaker must see one repeated failure, not a
    # new one each attempt.
    from opensoftwarefactory.checks import CheckResult
    a = CheckResult("acceptance", 1, 1, False,
                    output="assert False\n1 failed in 0.13s",
                    reason="exit code 1")
    b = CheckResult("acceptance", 1, 1, False,
                    output="assert False\n1 failed in 2.47s",
                    reason="exit code 1")
    assert a.signature == b.signature
    assert a.signature != ""


def test_failure_signature_still_distinguishes_failures():
    from opensoftwarefactory.checks import CheckResult
    a = CheckResult("acceptance", 1, 1, False,
                    output="assert False\n1 failed in 0.13s",
                    reason="exit code 1")
    b = CheckResult("acceptance", 1, 1, False,
                    output="KeyError: 'slug'\n1 failed in 0.13s",
                    reason="exit code 1")
    assert a.signature != b.signature
    passed = CheckResult("acceptance", 0, 1, True,
                         output="1 passed in 0.13s")
    assert passed.signature == ""
