"""The factory pipeline.

    intake -> spec gate -> workspace -> build -> acceptance checks
           -> revert test -> critic (different model family)
           -> verdict (keep / revert) -> report

The factory (this host) owns policy. Harnesses propose changes;
the factory runs the checks itself, enforces attempt limits and the
same-failure circuit breaker, stops at human-only actions, and
records every stage transition and check result in the state DB.

Verdicts:
- ``kept``        — checks passed, revert test proved the tests bite,
                    the measure did not get worse, no blocking critic
                    findings. The change is committed on a branch
                    ``osf/<item>-<run>`` in the target repo.
- ``rejected``    — unproven (tests pass without the fix), measure
                    worsened, or the critic raised blocking findings.
- ``needs-human`` — the item (or the agent) needs a human-only action.
- ``failed``      — checks never passed within the attempt limits.
- ``stopped``     — the circuit breaker tripped (same check failing
                    K times in a row).
"""

from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .checks import CheckSpec, run_check
from .config import ConfigError, FactoryConfig
from .harnesses import Harness, HarnessTask, harness_from_config
from .items import WorkItem, items_conflict
from .models import Message, ModelProvider, provider_from_config
from .rules import load_rules
from .store import Store

DEFAULT_TEST_PATTERNS = ("test_*.py", "*_test.py", "test_*.js", "*_test.go", "*Test.java")

# Build/test noise that is never part of a change.
NOISE_PARTS = ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache")


def _is_noise(rel: str) -> bool:
    parts = Path(rel).parts
    return any(p in NOISE_PARTS for p in parts) or rel.endswith((".pyc", ".pyo"))


@dataclass
class Finding:
    severity: str  # "blocking" | "advisory"
    message: str


@dataclass
class RunOutcome:
    run_id: int
    item_id: str
    verdict: str
    attempts: int = 0
    report_path: str | None = None
    branch: str | None = None
    detail: str = ""


def _git(repo: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["git", "-C", str(repo), *args],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc.returncode, proc.stdout


def is_git_repo(path: Path) -> bool:
    code, _ = _git(path, "rev-parse", "--git-dir")
    return code == 0


class Factory:
    def __init__(self, config: FactoryConfig, *,
                 build_provider: ModelProvider | None = None,
                 critic_provider: ModelProvider | None = None,
                 harness: Harness | None = None,
                 store: Store | None = None):
        self.config = config
        self.build_provider = build_provider or provider_from_config(config.stage_model_cfg("build"))
        self.critic_provider = critic_provider or provider_from_config(config.stage_model_cfg("critic"))
        if not config.allow_same_family and self.build_provider.family == self.critic_provider.family:
            raise ConfigError(
                f"build and critic use the same model family "
                f"({self.build_provider.family!r}). The critic must run on a "
                "different family from the builder — a model does not grade "
                "its own family's homework. (Set allow_same_family: true to "
                "override deliberately.)"
            )
        self.harness = harness or harness_from_config(config.harness_cfg, self.build_provider)
        self.store = store or Store(config.state_db)
        self.rules_text = load_rules(config.rules_dir)

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------
    def plan_waves(self, items: list[WorkItem]) -> list[list[WorkItem]]:
        """Group items into conflict-free waves. Two items whose
        declared areas overlap never land in the same wave."""
        waves: list[list[WorkItem]] = []
        for item in items:
            for wave in waves:
                if not any(items_conflict(item, other) for other in wave):
                    wave.append(item)
                    break
            else:
                waves.append([item])
        return waves

    # ------------------------------------------------------------------
    # One item through the pipeline
    # ------------------------------------------------------------------
    def run_item(self, item: WorkItem) -> RunOutcome:
        cfg = self.config
        self.store.upsert_item(item.id, item.title, item.source_path, item.areas)
        run_id = self.store.start_run(item.id, self.harness.name,
                                      self.build_provider.family, self.critic_provider.family)
        log = _RunLog(self.store, run_id)
        log.event("intake", "received", {"title": item.title, "areas": item.areas})

        # Human-only gate: an item that declares human-only actions
        # stops here. The factory never performs them.
        human_needed = [a for a in item.human_only if a in cfg.human_only] or item.human_only
        if item.human_only:
            log.event("intake", "human-only", {"actions": human_needed})
            return self._finish(run_id, item, "needs-human", 0, log,
                                f"item declares human-only action(s): {', '.join(human_needed)}")

        workspace, branch, cleanup = self._make_workspace(item, run_id, log)
        outcome: RunOutcome | None = None
        try:
            outcome = self._pipeline(item, run_id, workspace, branch, log)
        finally:
            if cleanup:
                cleanup(kept=(outcome is not None and outcome.verdict == "kept"))
        return outcome

    def _pipeline(self, item: WorkItem, run_id: int, workspace: Path,
                  branch: str | None, log: "_RunLog") -> RunOutcome:
        cfg = self.config
        max_attempts = item.max_attempts or cfg.max_attempts
        same_failure_limit = item.same_failure_limit or cfg.same_failure_limit

        # Baseline for the must-not-get-worse measure.
        baseline = None
        if item.measure:
            baseline = self._run_measure(item, workspace)
            log.event("measure", "baseline", {"name": item.measure.name, "value": baseline})

        feedback = ""
        last_signature = ""
        same_failures = 0
        attempts = 0
        final: RunOutcome | None = None

        for attempt in range(1, max_attempts + 1):
            attempts = attempt
            self.store.set_attempts(run_id, attempt)
            log.event("build", "start", {"attempt": attempt, "harness": self.harness.name})
            task = HarnessTask(
                workspace=workspace,
                prompt=self._build_prompt(item),
                spec_text=item.spec_text,
                rules_text=self.rules_text,
                feedback=feedback,
                attempt=attempt,
                human_only=list(cfg.human_only),
            )
            result = self.harness.run(task)
            log.event("build", "done", {"attempt": attempt, "success": result.success,
                                        "changed_files": result.changed_files,
                                        "summary": result.summary})
            if result.proposed_rule:
                log.event("rules", "proposed", {"rule": result.proposed_rule})
            if result.human_actions_requested:
                log.event("build", "human-only-requested",
                          {"actions": result.human_actions_requested})
                final = self._finish(run_id, item, "needs-human", attempts, log,
                                     "agent requested human-only action(s): "
                                     + ", ".join(result.human_actions_requested),
                                     workspace=workspace)
                break
            if not result.success:
                feedback = f"The harness reported failure: {result.summary}"
                sig = f"harness:{result.summary[:80]}"
                same_failures, _ = self._bump(sig, last_signature, same_failures)
                last_signature = sig
                if same_failures >= same_failure_limit:
                    final = self._finish(run_id, item, "stopped", attempts, log,
                                         f"circuit breaker: same failure {same_failures} times in a row",
                                         workspace=workspace)
                    break
                continue

            # Acceptance checks — the factory runs them itself.
            check = run_check(CheckSpec.from_string("acceptance", item.acceptance), workspace)
            self.store.record_check(run_id, check.name, check.exit_code,
                                    check.checked_count, check.passed, check.reason)
            log.event("checks", "acceptance",
                      {"passed": check.passed, "exit_code": check.exit_code,
                       "checked_count": check.checked_count, "reason": check.reason})
            if not check.passed:
                feedback = (f"Acceptance check failed: {check.reason}\n"
                            f"Output tail:\n{check.output[-1500:]}")
                same_failures, _ = self._bump(check.signature, last_signature, same_failures)
                last_signature = check.signature
                if same_failures >= same_failure_limit:
                    final = self._finish(run_id, item, "stopped", attempts, log,
                                         f"circuit breaker: check '{check.name}' failed "
                                         f"{same_failures} times in a row ({check.reason})",
                                         workspace=workspace)
                    break
                continue

            # Revert test: put the fix back out, keep the tests. If the
            # acceptance check still passes, the tests prove nothing.
            proven = self._revert_test(item, run_id, workspace, log)
            if not proven:
                final = self._finish(run_id, item, "rejected", attempts, log,
                                     "revert test: acceptance check still passes without "
                                     "the change — the tests are not evidence",
                                     workspace=workspace)
                break

            # Must-not-get-worse measure.
            if item.measure and baseline is not None:
                current = self._run_measure(item, workspace)
                log.event("measure", "after", {"name": item.measure.name, "value": current,
                                               "baseline": baseline})
                if current is None or item.measure.is_worse(baseline, current):
                    final = self._finish(run_id, item, "rejected", attempts, log,
                                         f"measure '{item.measure.name}' got worse: "
                                         f"{baseline} -> {current}",
                                         workspace=workspace)
                    break

            # Critic — a different model family from the builder.
            findings = self._critic_review(item, workspace, log)
            blocking = [f for f in findings if f.severity == "blocking"]
            if blocking:
                final = self._finish(run_id, item, "rejected", attempts, log,
                                     "critic blocking finding(s): "
                                     + "; ".join(f.message for f in blocking),
                                     workspace=workspace)
                break

            # Keep: commit on a branch in the target repo (git mode).
            kept_branch = self._keep(item, run_id, workspace, branch, log)
            final = self._finish(run_id, item, "kept", attempts, log,
                                 "all gates passed", workspace=workspace, branch=kept_branch)
            break
        else:
            final = self._finish(run_id, item, "failed", attempts, log,
                                 f"attempt limit reached ({max_attempts}) without passing checks",
                                 workspace=workspace)

        return final

    @staticmethod
    def _bump(signature: str, last: str, count: int) -> tuple[int, bool]:
        if signature and signature == last:
            return count + 1, True
        return 1, False

    # ------------------------------------------------------------------
    # Stages
    # ------------------------------------------------------------------
    def _make_workspace(self, item: WorkItem, run_id: int, log: "_RunLog"):
        """One item = one isolated workspace: a git worktree when the
        target is a git repo, else a plain copy."""
        cfg = self.config
        root = cfg.workspace_root
        root.mkdir(parents=True, exist_ok=True)
        ws = root / f"{item.id}-run{run_id}"
        if ws.exists():
            shutil.rmtree(ws)
        branch = f"osf/{item.id}-{run_id}"
        if is_git_repo(cfg.repo):
            code, out = _git(cfg.repo, "worktree", "add", "-b", branch, str(ws), "HEAD")
            if code == 0:
                log.event("workspace", "worktree", {"path": str(ws), "branch": branch})

                def cleanup(kept: bool, ws=ws, branch=branch):
                    _git(cfg.repo, "worktree", "remove", "--force", str(ws))
                    if not kept:
                        # A non-kept run leaves no branch behind: the
                        # branch was only ever a scratch ref at HEAD.
                        _git(cfg.repo, "branch", "-D", branch)

                return ws, branch, cleanup
            log.event("workspace", "worktree-failed", {"output": out[-500:]})
        shutil.copytree(cfg.repo, ws, ignore=shutil.ignore_patterns(".git", ".osf"))
        log.event("workspace", "copy", {"path": str(ws)})
        return ws, None, None  # copy mode keeps its workspace on 'kept'

    def _build_prompt(self, item: WorkItem) -> str:
        parts = [
            f"# Work item: {item.title} ({item.id})",
            "",
            item.spec_text,
            "",
            f"Declared touch areas: {', '.join(item.areas)}",
            f"Acceptance check (the factory runs this itself): {item.acceptance}",
        ]
        if self.rules_text:
            parts += ["", self.rules_text]
        return "\n".join(parts)

    def _run_measure(self, item: WorkItem, workspace: Path) -> float | None:
        from .checks import run_command
        import shlex
        code, out = run_command(shlex.split(item.measure.command), workspace,
                                timeout=600.0)
        if code != 0:
            return None
        return item.measure.extract(out)

    def _is_test_file(self, item: WorkItem, rel: str) -> bool:
        for pat in item.test_paths:
            p = pat.rstrip("/")
            if rel == p or rel.startswith(p + "/"):
                return True
        name = Path(rel).name
        return any(fnmatch.fnmatch(name, pat) for pat in DEFAULT_TEST_PATTERNS)

    def _workspace_changes(self, workspace: Path) -> list[str]:
        """Changed/added files in the workspace. Git mode: `git status`.
        Copy mode: content-compare against the source repo."""
        code, out = _git(workspace, "status", "--porcelain")
        if code == 0:
            files = []
            for line in out.splitlines():
                if line.strip():
                    rel = line[3:].strip().split(" -> ")[-1]
                    if not _is_noise(rel):
                        files.append(rel)
            return files
        changed = []
        repo = self.config.repo
        for p in sorted(workspace.rglob("*")):
            if p.is_file() and ".osf" not in p.parts:
                rel = str(p.relative_to(workspace))
                if _is_noise(rel):
                    continue
                orig = repo / rel
                if not orig.is_file() or orig.read_bytes() != p.read_bytes():
                    changed.append(rel)
        return changed

    def _revert_test(self, item: WorkItem, run_id: int, workspace: Path,
                     log: "_RunLog") -> bool:
        """Revert the non-test changes, re-run acceptance.

        Returns True when the change is *proven*: the acceptance check
        fails without the fix. The fix is restored afterwards either
        way (the caller discards the workspace on a rejected verdict).
        """
        changed = self._workspace_changes(workspace)
        fix_files = [f for f in changed if not self._is_test_file(item, f)]
        in_git = is_git_repo(workspace)
        saved: dict[str, bytes | None] = {}
        for rel in fix_files:
            p = workspace / rel
            saved[rel] = p.read_bytes() if p.is_file() else None
            # Restore the original: git checkout for tracked files in
            # git mode; the source repo's copy in copy mode; a file
            # that did not exist before is deleted.
            restored = False
            if in_git:
                code, _ = _git(workspace, "checkout", "HEAD", "--", rel)
                restored = code == 0
            if not restored:
                orig = self.config.repo / rel
                if orig.is_file():
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(orig.read_bytes())
                elif p.is_file():
                    p.unlink()
        try:
            check = run_check(CheckSpec.from_string("revert-test", item.acceptance),
                              workspace)
        finally:
            for rel, content in saved.items():
                p = workspace / rel
                if content is None:
                    if p.is_file():
                        p.unlink()
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(content)
        self.store.record_check(run_id, "revert-test", check.exit_code,
                                check.checked_count, not check.passed,
                                "acceptance must FAIL without the fix")
        log.event("checks", "revert-test",
                  {"acceptance_exit_code": check.exit_code,
                   "checked_count": check.checked_count,
                   "fix_files_reverted": fix_files,
                   "proven": not check.passed})
        return not check.passed

    def _critic_review(self, item: WorkItem, workspace: Path, log: "_RunLog") -> list[Finding]:
        diff = self._diff_for_critic(workspace)
        prompt = (
            "You are the critic in a software factory. You run on a different "
            "model family from the builder on purpose. Review the change "
            "against the spec. Reply with exactly one JSON object:\n"
            '{"findings": [{"severity": "blocking"|"advisory", "message": "..."}]}\n'
            "Blocking = correctness, security, data loss, or a mechanism with "
            "no test that would catch it breaking. Everything else is advisory.\n\n"
            f"## Spec\n{item.spec_text}\n\n## Change (diff / new files)\n{diff}\n"
        )
        if self.rules_text:
            prompt += f"\n{self.rules_text}\n"
        completion = self.critic_provider.complete([Message("user", prompt)])
        findings = _parse_findings(completion.text)
        log.event("critic", "review",
                  {"family": self.critic_provider.family,
                   "findings": [{"severity": f.severity, "message": f.message} for f in findings]})
        return findings

    def _diff_for_critic(self, workspace: Path) -> str:
        code, out = _git(workspace, "diff", "HEAD")
        chunks = []
        if code == 0 and out.strip():
            chunks.append(out)
        for rel in self._workspace_changes(workspace):
            p = workspace / rel
            if p.is_file() and p.suffix in (".py", ".md", ".txt", ".js", ".ts", ".go", ".rs"):
                try:
                    chunks.append(f"--- {rel} (current content) ---\n"
                                  + p.read_text(encoding="utf-8")[:6000])
                except (UnicodeDecodeError, OSError):
                    pass
        return "\n".join(chunks)[:30000] or "(no textual change detected)"

    def _keep(self, item: WorkItem, run_id: int, workspace: Path,
              branch: str | None, log: "_RunLog") -> str | None:
        if branch:
            # Stage exactly the change files (never build noise like
            # __pycache__, which `git add -A` would happily commit).
            files = self._workspace_changes(workspace)
            if files:
                _git(workspace, "add", "-A", "--", *files)
            code, out = _git(workspace, "commit", "-m",
                             f"osf: {item.id} — {item.title} (run {run_id})")
            log.event("verdict", "committed", {"branch": branch, "ok": code == 0,
                                               "output": out[-300:]})
            return branch
        log.event("verdict", "kept-in-workspace", {"path": str(workspace)})
        return None

    # ------------------------------------------------------------------
    # Finishing / reporting
    # ------------------------------------------------------------------
    def _finish(self, run_id: int, item: WorkItem, verdict: str, attempts: int,
                log: "_RunLog", detail: str, *, workspace: Path | None = None,
                branch: str | None = None) -> RunOutcome:
        log.event("verdict", verdict, {"detail": detail, "branch": branch})
        self.store.set_item_status(item.id, verdict)
        from .report import write_report
        report_path = write_report(self.config, self.store, run_id, item, verdict, detail)
        self.store.finish_run(run_id, verdict, report_path)
        return RunOutcome(run_id=run_id, item_id=item.id, verdict=verdict,
                          attempts=attempts, report_path=report_path,
                          branch=branch, detail=detail)


class _RunLog:
    def __init__(self, store: Store, run_id: int):
        self.store = store
        self.run_id = run_id

    def event(self, stage: str, kind: str, detail: dict | None = None):
        self.store.log_event(self.run_id, stage, kind, detail or {})


def _parse_findings(text: str) -> list[Finding]:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return [Finding("advisory", f"critic reply was not JSON; raw: {text[:200]}")]
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return [Finding("advisory", f"critic reply was not valid JSON; raw: {text[:200]}")]
    findings = []
    for f in obj.get("findings", []):
        sev = str(f.get("severity", "advisory")).lower()
        findings.append(Finding("blocking" if sev == "blocking" else "advisory",
                                str(f.get("message", ""))))
    return findings
