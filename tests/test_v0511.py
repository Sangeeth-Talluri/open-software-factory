"""v0.5.11: agent context-file audit.

Context files are read every session, so they bloat and go stale.
The audit flags what costs context without buying behaviour —
oversized files, lint/format leakage, generic advice, duplicated
lines, long inline procedures — with advice on where each belongs
instead. Advisory only: it never edits, and the CLI exits 0.
"""

from opensoftwarefactory.cli import main
from opensoftwarefactory.promptaudit import (AGENT_FILE_LINE_BUDGET,
                                             audit_agent_file,
                                             audit_agent_files,
                                             audit_agent_text,
                                             find_agent_files)

LEAN = """\
# Project notes

- Never edit `src/generated/` by hand; run `make codegen`
  (slow, about ten minutes) and commit the result.
- The billing service owns the `invoices` table; other services
  read it through the billing API only.
- Deploys need a human: never run `make deploy` yourself.
"""


def _kinds(findings):
    return [f["kind"] for f in findings]


def test_lean_context_file_is_clean():
    # Boundaries, an expensive command, a generated-file warning,
    # and a safety rule are exactly what the file is for.
    assert audit_agent_text(LEAN, source="CLAUDE.md") == []


def test_oversized_file_flagged_with_token_cost_and_archive_advice():
    text = "\n".join(
        f"Boundary rule {i}: subsystem {i} owns table {i} outright."
        for i in range(AGENT_FILE_LINE_BUDGET + 1))
    findings = audit_agent_text(text, source="AGENTS.md")
    assert _kinds(findings) == ["oversized"]
    f = findings[0]
    assert f["source"] == "AGENTS.md" and f["line"] is None
    assert f"{AGENT_FILE_LINE_BUDGET + 1} lines" in f["match"]
    assert "tokens" in f["match"]
    assert "archive" in f["advice"]
    assert "tests/hooks/permissions" in f["advice"]


def test_file_at_the_budget_is_not_oversized():
    text = "\n".join(
        f"Boundary rule {i}: subsystem {i} owns table {i} outright."
        for i in range(AGENT_FILE_LINE_BUDGET))
    assert audit_agent_text(text) == []


def test_lint_and_format_leakage_flagged():
    text = "\n".join([
        "- Indent with 4 spaces, never tabs.",
        "- Keep line length under 88 characters per line.",
        "- Use single quotes and no semicolons.",
        "- Sort imports alphabetically; no trailing whitespace.",
        "- Format the code with the project formatter.",
    ])
    findings = audit_agent_text(text)
    assert _kinds(findings) == ["lint-leakage"] * 5
    assert [f["line"] for f in findings] == [1, 2, 3, 4, 5]
    assert all("linter/formatter config" in f["advice"]
                for f in findings)


def test_generic_advice_flagged():
    text = "\n".join([
        "- Write clean code and follow best practices.",
        "- Use meaningful variable names everywhere.",
        "- Keep functions small; handle errors properly.",
    ])
    findings = audit_agent_text(text)
    assert _kinds(findings) == ["generic-advice"] * 3
    assert all("archive" in f["advice"] for f in findings)


def test_duplicated_line_flagged_once_trivial_repeats_ignored():
    text = "\n".join([
        "# Notes",
        "- Never edit the generated client by hand, ever.",
        "- The queue worker owns retries for outbound mail.",
        "never edit the generated client by hand, ever.",
        "## Notes",
        "- ok",
        "- ok",
    ])
    findings = audit_agent_text(text)
    assert _kinds(findings) == ["duplicated-line"]
    assert findings[0]["line"] == 2
    assert "2, 4" in findings[0]["match"]


def test_long_inline_procedure_flagged_short_one_left_alone():
    steps = "\n".join(f"{i}. Do release step number {i} in order."
                      for i in range(1, 11))
    findings = audit_agent_text(f"# Release\n\n{steps}\n")
    assert _kinds(findings) == ["inline-procedure"]
    assert "10 numbered steps" in findings[0]["match"]
    assert "skill or doc" in findings[0]["advice"]

    short = "\n".join(f"{i}. Do release step number {i} in order."
                      for i in range(1, 4))
    assert audit_agent_text(f"# Release\n\n{short}\n") == []


def test_audit_agent_files_finds_known_names_only(tmp_path):
    (tmp_path / "CLAUDE.md").write_text(LEAN)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "CLAUDE.md").write_text(
        "- Write clean code.\n")
    (tmp_path / "GEMINI.md").write_text(LEAN)
    (tmp_path / "README.md").write_text("- Write clean code.\n")
    assert [p.name for p in find_agent_files(tmp_path)] == [
        "CLAUDE.md", "CLAUDE.md", "GEMINI.md"]
    findings = audit_agent_files(tmp_path)
    # One generic-advice line (.claude/CLAUDE.md; README is not a
    # context file) plus the LEAN lines duplicated across the two
    # files that share them.
    assert _kinds(findings).count("generic-advice") == 1
    cross = [f for f in findings if f["kind"] == "duplicated-line"]
    assert cross and all("repeated across" in f["match"] for f in cross)


def test_audit_agent_files_empty_directory_is_clean(tmp_path):
    assert find_agent_files(tmp_path) == []
    assert audit_agent_files(tmp_path) == []


def test_audit_agent_file_reads_from_disk(tmp_path):
    p = tmp_path / ".cursorrules"
    p.write_text("- Use double quotes everywhere in this codebase.\n")
    findings = audit_agent_file(p)
    assert _kinds(findings) == ["lint-leakage"]
    assert findings[0]["source"] == str(p)


def test_cli_audit_files_clean_prints_ok_and_exits_zero(tmp_path, capsys):
    (tmp_path / "AGENTS.md").write_text(LEAN)
    assert main(["audit-files", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "audit-files: ok" in out and "no findings" in out


def test_cli_audit_files_findings_are_advisory_exit_zero(tmp_path, capsys):
    (tmp_path / "CLAUDE.md").write_text(
        "- Write clean code.\n- Indent with tabs, not spaces.\n")
    assert main(["audit-files", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "[generic-advice]" in out and "[lint-leakage]" in out
    assert "advice:" in out
    assert "advisory only, nothing changed" in out
    assert "archive" in out


def test_cli_audit_files_no_context_files_and_single_file(tmp_path, capsys):
    assert main(["audit-files", str(tmp_path)]) == 0
    assert "no agent context files" in capsys.readouterr().out

    lone = tmp_path / "notes.md"
    lone.write_text("- Follow best practices in all new code here.\n")
    assert main(["audit-files", str(lone)]) == 0
    assert "[generic-advice]" in capsys.readouterr().out


def test_cli_audit_files_missing_path_is_usage_error(tmp_path, capsys):
    assert main(["audit-files", str(tmp_path / "nope")]) == 2
    assert "no such file or directory" in capsys.readouterr().err
