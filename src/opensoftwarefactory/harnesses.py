"""Harnesses: the pluggable agent that does the work.

The factory (host) owns policy; a harness only proposes changes inside
one item's isolated workspace. Any agent that can take a prompt and
edit files can be a harness:

- :class:`BuiltinLoopHarness` — a bounded agent loop in this package,
  driving any :class:`~opensoftwarefactory.models.ModelProvider`
  through a small JSON action protocol (read / write / run / done).
- :class:`ClaudeCodeHarness`, :class:`CodexHarness`,
  :class:`AiderHarness` — shell out to the respective CLI.
- :class:`ShellHarness` — any other CLI agent, via a command template.
- :class:`ScriptedHarness` — deterministic file writes, for tests and
  the offline demo.

A harness whose CLI is not installed reports ``available() == False``
with a reason, and ``run()`` raises :class:`HarnessUnavailable`. It
never pretends to have run.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .checks import run_command
from .models import Message, ModelProvider


class HarnessError(RuntimeError):
    pass


class HarnessUnavailable(HarnessError):
    """The harness cannot run in this environment (e.g. CLI missing)."""


@dataclass
class HarnessTask:
    workspace: Path
    prompt: str
    spec_text: str
    rules_text: str = ""
    feedback: str = ""  # from failed checks / critic, on retries
    attempt: int = 1
    human_only: list[str] = field(default_factory=list)


@dataclass
class HarnessResult:
    success: bool
    summary: str = ""
    changed_files: list[str] = field(default_factory=list)
    log: str = ""
    # Actions the agent wanted to take that are on the human-only list.
    human_actions_requested: list[str] = field(default_factory=list)
    # A rule this run proposes adding to rules/ (goes in the report).
    proposed_rule: str | None = None


class Harness:
    name = "base"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def run(self, task: HarnessTask) -> HarnessResult:
        raise NotImplementedError


def _changed_files(workspace: Path, before: dict[str, float]) -> list[str]:
    """Files created/modified since the `before` mtime snapshot."""
    changed = []
    for p in sorted(workspace.rglob("*")):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            rel = str(p.relative_to(workspace))
            if rel not in before or before[rel] != p.stat().st_mtime:
                changed.append(rel)
    return changed


def _snapshot(workspace: Path) -> dict[str, float]:
    snap = {}
    for p in workspace.rglob("*"):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            snap[str(p.relative_to(workspace))] = p.stat().st_mtime
    return snap


# ----------------------------------------------------------------------
# Scripted harness (tests + demo)
# ----------------------------------------------------------------------

class ScriptedHarness(Harness):
    """Writes predetermined files. ``script`` is either a mapping of
    relative path -> content, or a callable (workspace, attempt) ->
    mapping / HarnessResult."""

    name = "scripted"

    def __init__(self, script, *, proposed_rule: str | None = None):
        self.script = script
        self._proposed_rule = proposed_rule

    def run(self, task: HarnessTask) -> HarnessResult:
        before = _snapshot(task.workspace)
        if callable(self.script):
            out = self.script(task.workspace, task.attempt)
            if isinstance(out, HarnessResult):
                return out
            writes = out or {}
        else:
            writes = self.script
        for rel, content in writes.items():
            dest = task.workspace / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        return HarnessResult(
            success=True,
            summary=f"scripted harness wrote {len(writes)} file(s) on attempt {task.attempt}",
            changed_files=_changed_files(task.workspace, before),
            proposed_rule=self._proposed_rule,
        )


# ----------------------------------------------------------------------
# Built-in loop harness (any model provider)
# ----------------------------------------------------------------------

ACTION_PROTOCOL = """\
You are the build agent inside a software factory. You work ONLY inside
the current workspace directory. Reply with exactly ONE JSON object per
turn, no prose around it:

  {"action": "read",  "path": "relative/path"}
  {"action": "write", "path": "relative/path", "content": "full file content"}
  {"action": "run",   "command": ["argv", "list", "no shell"]}
  {"action": "done",  "summary": "what you changed"}
  {"action": "fail",  "summary": "why you cannot do this"}

Rules: never request an action on the human-only list; if the task
seems to require one, reply {"action": "fail", ...} and say which.
Keep changes inside the areas the spec declares.
"""


class BuiltinLoopHarness(Harness):
    """A bounded tool loop over any ModelProvider.

    The model proposes actions as JSON; the host (this harness)
    executes them inside the workspace and enforces the human-only
    list. Agents propose, the host decides — the Cowork boundary.
    """

    name = "builtin"

    def __init__(self, provider: ModelProvider, *, max_steps: int = 25):
        self.provider = provider
        self.max_steps = max_steps

    def run(self, task: HarnessTask) -> HarnessResult:
        before = _snapshot(task.workspace)
        messages = [
            Message("system", ACTION_PROTOCOL + ("\n" + task.rules_text if task.rules_text else "")),
            Message("user", task.prompt + (f"\n\nFeedback from the previous attempt:\n{task.feedback}" if task.feedback else "")),
        ]
        log_lines: list[str] = []
        human_hits: list[str] = []
        for step in range(1, self.max_steps + 1):
            completion = self.provider.complete(messages)
            text = completion.text.strip()
            messages.append(Message("assistant", text))
            action = _parse_action(text)
            if action is None:
                messages.append(Message("user", "That was not a single JSON action object. Reply with one JSON action."))
                log_lines.append(f"step {step}: unparseable reply, re-prompted")
                continue
            kind = action.get("action")
            log_lines.append(f"step {step}: {kind} {action.get('path', '')}")
            if kind == "done":
                return HarnessResult(True, str(action.get("summary", "done")),
                                     _changed_files(task.workspace, before),
                                     "\n".join(log_lines), human_hits)
            if kind == "fail":
                return HarnessResult(False, str(action.get("summary", "agent gave up")),
                                     _changed_files(task.workspace, before),
                                     "\n".join(log_lines), human_hits)
            result_msg = self._execute(task, action, human_hits)
            messages.append(Message("user", result_msg))
        return HarnessResult(False, f"step limit reached ({self.max_steps})",
                             _changed_files(task.workspace, before),
                             "\n".join(log_lines), human_hits)

    def _execute(self, task: HarnessTask, action: dict, human_hits: list[str]) -> str:
        kind = action.get("action")
        ws = task.workspace
        if kind == "read":
            p = ws / str(action.get("path", ""))
            if not _inside(ws, p) or not p.is_file():
                return "error: no such file in workspace"
            return p.read_text(encoding="utf-8")[:20000]
        if kind == "write":
            p = ws / str(action.get("path", ""))
            if not _inside(ws, p):
                return "error: path escapes the workspace"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(action.get("content", "")), encoding="utf-8")
            return f"wrote {action.get('path')} ({p.stat().st_size} bytes)"
        if kind == "run":
            argv = action.get("command") or []
            if not isinstance(argv, list) or not argv:
                return "error: command must be a non-empty argv list"
            joined = " ".join(str(a) for a in argv).lower()
            for forbidden in task.human_only:
                if forbidden.lower() in joined:
                    human_hits.append(forbidden)
                    return (f"refused: '{forbidden}' is on the human-only list. "
                            "The factory stops for a person instead of doing this.")
            code, out = run_command([str(a) for a in argv], ws, timeout=300.0)
            return f"exit={code}\n{out[-4000:]}"
        return f"error: unknown action {kind!r}"


def _inside(ws: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(ws.resolve())
        return True
    except ValueError:
        return False


def _parse_action(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) and "action" in obj else None


# ----------------------------------------------------------------------
# External CLI harnesses
# ----------------------------------------------------------------------

class CliHarness(Harness):
    """Base for harnesses that shell out to an agent CLI."""

    cli_name = ""
    install_hint = ""

    def _argv(self, task: HarnessTask) -> list[str]:
        raise NotImplementedError

    def available(self) -> tuple[bool, str]:
        if shutil.which(self.cli_name):
            return True, ""
        return False, f"'{self.cli_name}' CLI not found on PATH. {self.install_hint}"

    def run(self, task: HarnessTask) -> HarnessResult:
        ok, reason = self.available()
        if not ok:
            raise HarnessUnavailable(reason)
        before = _snapshot(task.workspace)
        code, out = run_command(self._argv(task), task.workspace, timeout=1800.0)
        changed = _changed_files(task.workspace, before)
        return HarnessResult(
            success=(code == 0),
            summary=f"{self.cli_name} exited {code}; {len(changed)} file(s) changed",
            changed_files=changed,
            log=out[-8000:],
        )


class ClaudeCodeHarness(CliHarness):
    name = "claude-code"
    cli_name = "claude"
    install_hint = "Install Claude Code: https://claude.com/product/claude-code"

    def _argv(self, task):
        return ["claude", "-p", task.prompt, "--output-format", "text"]


class CodexHarness(CliHarness):
    name = "codex"
    cli_name = "codex"
    install_hint = "Install the Codex CLI: https://github.com/openai/codex"

    def _argv(self, task):
        return ["codex", "exec", task.prompt]


class AiderHarness(CliHarness):
    name = "aider"
    cli_name = "aider"
    install_hint = "Install Aider: https://aider.chat/docs/install.html"

    def _argv(self, task):
        return ["aider", "--message", task.prompt, "--yes-always", "--no-auto-commits"]


class ShellHarness(CliHarness):
    """Any CLI agent, via a command template.

    The template may use ``{prompt}`` and ``{workspace}`` placeholders
    and is split with shlex after substitution. Example:
    ``my-agent --task {prompt} --dir {workspace}``
    """

    name = "shell"

    def __init__(self, template: str, *, cli_name: str | None = None):
        self.template = template
        self.cli_name = cli_name or template.strip().split()[0]
        self.install_hint = f"Shell harness command '{self.cli_name}' must be installed and on PATH."

    def _argv(self, task):
        import shlex
        rendered = self.template.replace("{prompt}", task.prompt).replace(
            "{workspace}", str(task.workspace))
        return shlex.split(rendered)


HARNESS_KINDS = ("builtin", "claude-code", "codex", "aider", "shell", "scripted")


def harness_from_config(cfg: dict, build_provider: ModelProvider | None = None) -> Harness:
    kind = str(cfg.get("name", "builtin")).lower()
    if kind == "builtin":
        if build_provider is None:
            raise HarnessError("builtin harness needs a build model provider")
        return BuiltinLoopHarness(build_provider, max_steps=int(cfg.get("max_steps", 25)))
    if kind == "claude-code":
        return ClaudeCodeHarness()
    if kind == "codex":
        return CodexHarness()
    if kind == "aider":
        return AiderHarness()
    if kind == "shell":
        template = cfg.get("command")
        if not template:
            raise HarnessError("shell harness needs a 'command' template in factory.yaml")
        return ShellHarness(str(template))
    if kind == "scripted":
        return ScriptedHarness(cfg.get("writes", {}))
    raise HarnessError(f"unknown harness: {kind!r} (known: {', '.join(HARNESS_KINDS)})")
