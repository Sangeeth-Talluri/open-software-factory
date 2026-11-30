"""v0.2 harnesses: gemini-cli, copilot-cli, openhands, timeout plumbing.

The fake CLIs are tiny shell scripts in a tmp bin dir placed on PATH.
They only use shell builtins (echo) plus an absolute-path sleep, so
they work with a PATH that contains nothing but the tmp bin dir.
"""

import os
from pathlib import Path

import pytest

from opensoftwarefactory.harnesses import (BuiltinLoopHarness,
                                             CopilotCliHarness,
                                             GeminiCliHarness, HarnessTask,
                                             HarnessUnavailable,
                                             OpenHandsHarness, harness_from_config)
from opensoftwarefactory.models import ScriptedProvider

NEW_HARNESSES = [
    (GeminiCliHarness, "gemini", "-p"),
    (CopilotCliHarness, "copilot", "--allow-all-tools"),
    (OpenHandsHarness, "openhands", "--headless"),
]


def make_fake_cli(bin_dir: Path, name: str, body: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / name
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return script


def task_for(ws: Path) -> HarnessTask:
    return HarnessTask(workspace=ws, prompt="do the thing", spec_text="spec")


@pytest.mark.parametrize("harness_cls,cli_name,flag", NEW_HARNESSES)
def test_new_cli_harness_runs_and_detects_changes(tmp_path, monkeypatch,
                                                  harness_cls, cli_name, flag):
    bin_dir = tmp_path / "bin"
    # Record argv in the CWD (the workspace) and write an output file.
    make_fake_cli(bin_dir, cli_name,
                  'echo "$@" > argv.txt\necho done > agent_output.txt')
    monkeypatch.setenv("PATH", str(bin_dir))
    ws = tmp_path / "ws"
    ws.mkdir()
    h = harness_cls()
    ok, _ = h.available()
    assert ok
    result = h.run(task_for(ws))
    assert result.success
    assert (ws / "agent_output.txt").read_text().strip() == "done"
    assert "agent_output.txt" in result.changed_files
    assert flag in (ws / "argv.txt").read_text()
    assert "do the thing" in (ws / "argv.txt").read_text()


@pytest.mark.parametrize("harness_cls,cli_name,flag", NEW_HARNESSES)
def test_new_cli_harness_unavailable_without_cli(tmp_path, monkeypatch,
                                                 harness_cls, cli_name, flag):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    h = harness_cls()
    ok, reason = h.available()
    assert not ok and cli_name in reason
    with pytest.raises(HarnessUnavailable):
        h.run(task_for(tmp_path))


@pytest.mark.parametrize("kind,cls", [("gemini-cli", GeminiCliHarness),
                                      ("copilot-cli", CopilotCliHarness),
                                      ("openhands", OpenHandsHarness)])
def test_harness_from_config_new_kinds(kind, cls):
    assert isinstance(harness_from_config({"name": kind}), cls)


def test_harness_from_config_timeout_seconds():
    h = harness_from_config({"name": "gemini-cli", "timeout_seconds": 42})
    assert isinstance(h, GeminiCliHarness)
    assert h.timeout == 42.0


def test_harness_from_config_builtin_timeouts():
    provider = ScriptedProvider(['{"action": "done", "summary": "ok"}'], family="f")
    h = harness_from_config({"name": "builtin", "command_timeout_seconds": 12,
                             "model_timeout_seconds": 34},
                            build_provider=provider)
    assert isinstance(h, BuiltinLoopHarness)
    assert h.command_timeout == 12.0
    assert h.model_timeout == 34.0


def test_cli_harness_timeout_is_respected(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    make_fake_cli(bin_dir, "gemini", "/usr/bin/sleep 5")
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + "/usr/bin:/bin")
    ws = tmp_path / "ws"
    ws.mkdir()
    h = GeminiCliHarness()
    h.timeout = 0.5
    result = h.run(task_for(ws))
    assert not result.success
    assert "timed out" in result.log or "timed out" in result.summary
