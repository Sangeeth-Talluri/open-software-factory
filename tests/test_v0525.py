"""v0.5.25: joint-carrier review in the pre-open repo audit.

Skill files, memory/instruction files, and tool-server configs
can each pass their individual checks yet combine unsafely: an
instruction file can steer an agent to a skill, and the skill to
a tool server. When two or more carrier kinds are co-present,
``osf audit-repo`` now emits one medium joint-review finding
listing the co-present carriers by path and count only — never
contents or secret values. One carrier kind alone earns no such
finding, and medium severity leaves the high-finding exit
behaviour unchanged.
"""

import json

from opensoftwarefactory import __version__
from opensoftwarefactory.cli import main
from opensoftwarefactory.repoaudit import audit_repo, render_report

SECRET = "sk-live-9f8e7d6c5b4a3210fedcba"


def _write(root, rel, content):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _joint(report):
    return [f for f in report["findings"]
            if f["check"] == "joint-carrier-review"]


def test_version_is_0525():
    assert __version__ == "0.5.31"


def test_skill_plus_instruction_earns_joint_review(tmp_path):
    _write(tmp_path, "AGENTS.md", "Use the helper skill.\n")
    _write(tmp_path, "skills/helper/SKILL.md",
           "# Helper\n\nSummarise the changelog.\n")
    report = audit_repo(tmp_path)
    joint = _joint(report)
    assert len(joint) == 1
    assert joint[0]["severity"] == "medium"
    assert "AGENTS.md" in joint[0]["reason"]
    assert "skills/helper/SKILL.md" in joint[0]["reason"]
    assert "review the combination" in joint[0]["reason"]
    assert report["counts"]["high"] == 0
    assert report["verdict"] == "review"


def test_all_three_carrier_kinds_listed_with_counts(tmp_path):
    _write(tmp_path, "CLAUDE.md", "Standing direction.\n")
    _write(tmp_path, "docs/AGENTS.md", "More direction.\n")
    _write(tmp_path, "skills/a/SKILL.md", "# A\n")
    _write(tmp_path, ".mcp.json", json.dumps({"mcpServers": {
        "local": {"command": "python3", "args": ["server.py"]}}}))
    joint = _joint(audit_repo(tmp_path))
    assert len(joint) == 1
    reason = joint[0]["reason"]
    assert "1 skill file(s): skills/a/SKILL.md" in reason
    assert "2 memory/instruction file(s)" in reason
    assert "CLAUDE.md" in reason and "docs/AGENTS.md" in reason
    assert "1 tool-server config(s): .mcp.json" in reason


def test_single_carrier_kind_alone_no_joint_finding(tmp_path):
    _write(tmp_path, "skills/a/SKILL.md", "# A\n")
    _write(tmp_path, "skills/b/SKILL.md", "# B\n")
    assert _joint(audit_repo(tmp_path)) == []
    other = tmp_path / "other"
    _write(other, "CLAUDE.md", "Direction.\n")
    _write(other, "GEMINI.md", "Direction.\n")
    assert audit_repo(other)["findings"] == []


def test_joint_finding_never_shows_contents_or_secrets(tmp_path):
    _write(tmp_path, "MEMORY.md", f"remember {SECRET}\n")
    _write(tmp_path, ".mcp.json", json.dumps({"mcpServers": {
        "remote": {"url": "https://example.com/mcp",
                   "headers": {"Authorization": f"Bearer {SECRET}"}}}}))
    report = audit_repo(tmp_path)
    assert len(_joint(report)) == 1
    assert SECRET not in json.dumps(report)
    assert SECRET not in render_report(report)


def test_joint_review_alone_does_not_change_exit_code(tmp_path, capsys):
    _write(tmp_path, "AGENTS.md", "Direction.\n")
    _write(tmp_path, ".cursor/mcp.json", json.dumps({"mcpServers": {
        "local": {"command": "python3", "args": ["server.py"]}}}))
    # Medium only: review verdict, exit 0 — quarantine stays
    # reserved for high findings.
    assert main(["audit-repo", str(tmp_path)]) == 0
    assert "REVIEW" in capsys.readouterr().out
    assert main(["audit-repo", str(tmp_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [f["check"] for f in report["findings"]] == [
        "joint-carrier-review"]


def test_many_carriers_capped_in_listing(tmp_path):
    for i in range(5):
        _write(tmp_path, f"skills/s{i}/SKILL.md", "# S\n")
    _write(tmp_path, "AGENTS.md", "Direction.\n")
    joint = _joint(audit_repo(tmp_path))
    assert len(joint) == 1
    assert "5 skill file(s)" in joint[0]["reason"]
    assert "(+2 more)" in joint[0]["reason"]


def test_carriers_in_skipped_dirs_not_counted(tmp_path):
    _write(tmp_path, "node_modules/pkg/SKILL.md", "# Vendored\n")
    _write(tmp_path, "AGENTS.md", "Direction.\n")
    assert _joint(audit_repo(tmp_path)) == []
