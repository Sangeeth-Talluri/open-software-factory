import sys
from pathlib import Path

import pytest

from opensoftwarefactory.harnesses import (BuiltinLoopHarness, CliHarness,
                                             HarnessTask, HarnessUnavailable,
                                             ScriptedHarness, ShellHarness)
from opensoftwarefactory.models import ScriptedProvider


def task_for(ws: Path, **kw) -> HarnessTask:
    return HarnessTask(workspace=ws, prompt="do the thing",
                       spec_text="spec", **kw)


def test_scripted_harness_writes_files(tmp_path):
    h = ScriptedHarness({"a/b.py": "x = 1\n"})
    result = h.run(task_for(tmp_path))
    assert result.success
    assert (tmp_path / "a" / "b.py").read_text() == "x = 1\n"
    assert result.changed_files == ["a/b.py"]


def test_scripted_harness_callable_gets_attempt(tmp_path):
    seen = []

    def script(ws, attempt):
        seen.append(attempt)
        return {"f.txt": f"attempt {attempt}"}

    h = ScriptedHarness(script)
    h.run(task_for(tmp_path, attempt=2))
    assert seen == [2]
    assert (tmp_path / "f.txt").read_text() == "attempt 2"


def test_builtin_loop_writes_and_finishes(tmp_path):
    provider = ScriptedProvider([
        '{"action": "write", "path": "hello.py", "content": "X = 1\\n"}',
        '{"action": "done", "summary": "wrote hello.py"}',
    ], family="alpha")
    h = BuiltinLoopHarness(provider, max_steps=5)
    result = h.run(task_for(tmp_path))
    assert result.success
    assert (tmp_path / "hello.py").read_text() == "X = 1\n"
    assert result.changed_files == ["hello.py"]


def test_builtin_loop_refuses_human_only_command(tmp_path):
    provider = ScriptedProvider([
        '{"action": "run", "command": ["deploy", "production"]}',
        '{"action": "fail", "summary": "needs a deploy, which is human-only"}',
    ], family="alpha")
    h = BuiltinLoopHarness(provider, max_steps=5)
    result = h.run(task_for(tmp_path, human_only=["deploy"]))
    assert not result.success
    assert result.human_actions_requested == ["deploy"]


def test_builtin_loop_step_limit(tmp_path):
    provider = ScriptedProvider(['{"action": "read", "path": "nope.txt"}'],
                                family="alpha")
    h = BuiltinLoopHarness(provider, max_steps=3)
    result = h.run(task_for(tmp_path))
    assert not result.success
    assert "step limit" in result.summary


def test_builtin_loop_cannot_escape_workspace(tmp_path):
    provider = ScriptedProvider([
        '{"action": "write", "path": "../evil.txt", "content": "x"}',
        '{"action": "done", "summary": "ok"}',
    ], family="alpha")
    h = BuiltinLoopHarness(provider, max_steps=5)
    result = h.run(task_for(tmp_path))
    assert result.success
    assert not (tmp_path.parent / "evil.txt").exists()


class MissingCliHarness(CliHarness):
    name = "missing"
    cli_name = "definitely-not-installed-xyz-123"
    install_hint = "Install the xyz tool first."

    def _argv(self, task):
        return [self.cli_name]


def test_missing_cli_harness_fails_honestly(tmp_path):
    h = MissingCliHarness()
    ok, reason = h.available()
    assert not ok and "not found" in reason
    with pytest.raises(HarnessUnavailable, match="not found"):
        h.run(task_for(tmp_path))


def test_shell_harness_runs_template(tmp_path):
    script = tmp_path / "fake_agent.py"
    script.write_text(
        "from pathlib import Path\n"
        "Path('agent_was_here.txt').write_text('yes')\n")
    agent = tmp_path / "fake-agent"
    agent.write_text(f"#!{sys.executable}\n" + script.read_text())
    agent.chmod(0o755)
    h = ShellHarness(f"{agent} --task {{prompt}}", cli_name=str(agent))
    ws = tmp_path / "ws"
    ws.mkdir()
    result = h.run(task_for(ws))
    assert result.success
    assert (ws / "agent_was_here.txt").exists()
