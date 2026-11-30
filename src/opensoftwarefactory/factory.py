"""The factory pipeline.

    intake -> spec gate -> workspace -> design (when required)
           -> build -> acceptance checks -> revert test
           -> critic (different model family)
           -> verdict (keep / revert) -> post-keep verification -> report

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
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from .checks import CheckSpec, run_check
from .config import ConfigError, FactoryConfig
from .errors import RatchetError
from .harnesses import Harness, HarnessTask, harness_from_config
from .items import WorkItem, items_conflict
from .models import Message, ModelError, ModelProvider, provider_from_config
from .ratchet import Ratchet
from .rules import load_rules
from .store import Store
from .tracking import AgentIdentity, TrackRecorder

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


class _UsageRecorder(ModelProvider):
    """Wraps a provider and records token usage (with priced cost
    when the model has a price in factory.yaml) into the state DB
    under the factory's active run. Cost is None — unknown — unless
    BOTH per-token prices are configured; it is never invented."""

    def __init__(self, inner: ModelProvider, factory: "Factory", stage: str):
        self.inner = inner
        self._factory = factory
        self._stage = stage
        self.name = inner.name
        self.family = inner.family
        self.model = inner.model

    def complete(self, messages, **kwargs):
        completion = self.inner.complete(messages, **kwargs)
        if completion.usage is not None:
            self._factory._record_usage(self._stage, completion)
        return completion

    def describe(self) -> str:
        return self.inner.describe()


class Factory:
    def __init__(self, config: FactoryConfig, *,
                 build_provider: ModelProvider | None = None,
                 critic_provider: ModelProvider | None = None,
                 design_provider: ModelProvider | None = None,
                 escalation_provider: ModelProvider | None = None,
                 harness: Harness | None = None,
                 store: Store | None = None):
        self.config = config
        self._usage_lock = threading.Lock()
        self._active_run_id: int | None = None

        build_base = build_provider or provider_from_config(config.stage_model_cfg("build"))
        critic_base = critic_provider or provider_from_config(config.stage_model_cfg("critic"))
        if not config.allow_same_family and build_base.family == critic_base.family:
            raise ConfigError(
                f"build and critic use the same model family "
                f"({build_base.family!r}). The critic must run on a "
                "different family from the builder — a model does not grade "
                "its own family's homework. (Set allow_same_family: true to "
                "override deliberately.)"
            )
        if design_provider is not None:
            design_base = design_provider
        elif config.models_cfg.get("design"):
            design_base = provider_from_config(config.design_model_cfg())
        else:
            design_base = build_base
        escalate_base = escalation_provider
        if escalate_base is None and config.escalate_model_cfg():
            escalate_base = provider_from_config(config.escalate_model_cfg())
        if (escalate_base is not None and not config.allow_same_family
                and escalate_base.family == critic_base.family):
            raise ConfigError(
                f"escalation model and critic use the same model family "
                f"({escalate_base.family!r}): after escalation the critic "
                "would grade its own family. Change models.escalate or "
                "models.critic (or set allow_same_family: true deliberately.)"
            )
        self._bases = {"build": build_base, "critic": critic_base,
                       "design": design_base, "escalate": escalate_base}
        self._wrap_providers()
        if harness is not None:
            self.harness = harness
        else:
            merged = {**config.harness_cfg,
                      "timeout_seconds": config.timeout_harness,
                      "model_timeout_seconds": config.timeout_model}
            self.harness = harness_from_config(merged, self.build_provider)
            self._apply_harness_timeouts(self.harness)
        self.store = store or Store(config.state_db)
        self.rules_text = load_rules(config.rules_dir)
        self.tracker = self._make_tracker()
        self._memory_brief = ""
        self._memory_ids: list[int] = []

    def _make_tracker(self) -> TrackRecorder:
        """Agent identities for the tracking stream: who acts in
        each stage. Build events carry the harness + build model;
        critic/design events carry their stage's model."""
        return TrackRecorder(self.store, {
            "build": AgentIdentity(self.harness.name, self.build_provider.model,
                                   self.build_provider.family),
            "critic": AgentIdentity("critic", self.critic_provider.model,
                                    self.critic_provider.family),
            "design": AgentIdentity("design", self.design_provider.model,
                                    self.design_provider.family),
        })

    def _wrap_providers(self):
        self.build_provider = _UsageRecorder(self._bases["build"], self, "build")
        self.critic_provider = _UsageRecorder(self._bases["critic"], self, "critic")
        self.design_provider = _UsageRecorder(self._bases["design"], self, "design")
        esc = self._bases.get("escalate")
        self.escalation_provider = _UsageRecorder(esc, self, "build") if esc else None

    def _apply_harness_timeouts(self, harness: Harness):
        from .harnesses import BuiltinLoopHarness, CliHarness
        if isinstance(harness, CliHarness):
            harness.timeout = self.config.timeout_harness
        if isinstance(harness, BuiltinLoopHarness):
            if hasattr(harness, "command_timeout"):
                harness.command_timeout = self.config.timeout_check
            if hasattr(harness, "model_timeout"):
                harness.model_timeout = self.config.timeout_model

    def _record_usage(self, stage: str, completion):
        run_id = self._active_run_id
        if run_id is None or completion.usage is None:
            return
        usage = completion.usage
        pin, pout = self.config.price_for(completion.model)
        cost = None
        if pin is not None and pout is not None:
            cost = (usage.input_tokens / 1_000_000 * pin
                    + usage.output_tokens / 1_000_000 * pout)
        with self._usage_lock:
            self.store.record_usage(run_id, stage, completion.model,
                                    completion.family, usage.input_tokens,
                                    usage.output_tokens, cost)

    def clone(self) -> "Factory":
        """A sibling factory for parallel execution: same config and
        base providers, its own store connection (WAL makes concurrent
        writers safe) and its own usage recorders. A builtin-loop
        harness is re-created per clone so a provider swap during
        escalation never leaks across items; other harnesses are
        stateless per run and shared."""
        new = object.__new__(Factory)
        new.config = self.config
        new._usage_lock = threading.Lock()
        new._active_run_id = None
        new._bases = self._bases
        new._wrap_providers()
        from .harnesses import BuiltinLoopHarness
        if isinstance(self.harness, BuiltinLoopHarness):
            clone_harness = BuiltinLoopHarness(new.build_provider,
                                               max_steps=self.harness.max_steps)
            for attr in ("command_timeout", "model_timeout"):
                if hasattr(self.harness, attr):
                    setattr(clone_harness, attr, getattr(self.harness, attr))
            new.harness = clone_harness
        else:
            new.harness = self.harness
        new.store = Store(self.config.state_db)
        new.rules_text = self.rules_text
        new.tracker = new._make_tracker()
        new._memory_brief = ""
        new._memory_ids = []
        return new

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

    def check_ratchet(self) -> None:
        """The ratchet gate: if a baseline is recorded, the current
        check-exception count must not exceed it."""
        if (self.config.ratchet_exceptions_dir is None
                or self.config.ratchet_baseline_file is None):
            return
        ok, count, baseline = Ratchet(self.config.ratchet_exceptions_dir,
                                      self.config.ratchet_baseline_file).check()
        if not ok:
            raise RatchetError(
                f"ratchet gate: {count} check exception(s) exceed the "
                f"recorded baseline of {baseline}. The baseline can only "
                "go down — fix or remove exceptions instead of raising it.")

    def run_items(self, items: list[WorkItem], *,
                  max_workers: int | None = None,
                  approved_ids: set[str] | None = None) -> list[RunOutcome]:
        """Run items wave by wave. Items inside a wave run
        CONCURRENTLY (bounded by max_workers); waves themselves are
        sequential, so conflicting items never overlap in time.

        ``approved_ids``: items whose human-only step a human has
        approved (a recorded decision — see store.decisions); those
        items run with the approval in force."""
        self.check_ratchet()
        approved = approved_ids or set()
        workers = max_workers or self.config.max_workers
        outcomes: list[RunOutcome] = []
        for wave in self.plan_waves(items):
            if len(wave) == 1 or workers <= 1:
                outcomes.extend(
                    self.run_item(it, human_approved=it.id in approved)
                    for it in wave)
                continue
            results: dict[int, RunOutcome] = {}
            with ThreadPoolExecutor(max_workers=min(workers, len(wave))) as ex:
                futs = {ex.submit(self._run_item_isolated, it, it.id in approved): i
                        for i, it in enumerate(wave)}
                for fut in as_completed(futs):
                    results[futs[fut]] = fut.result()
            outcomes.extend(results[i] for i in range(len(wave)))
        return outcomes

    def _run_item_isolated(self, item: WorkItem, human_approved: bool = False) -> RunOutcome:
        clone = self.clone()
        try:
            return clone.run_item(item, human_approved=human_approved)
        except Exception as exc:  # keep state complete; report, don't crash the wave
            detail = f"{type(exc).__name__}: {exc}"
            try:
                clone.store.upsert_item(item.id, item.title, item.source_path, item.areas)
                rid = clone.store.start_run(item.id, clone.harness.name,
                                            clone.build_provider.family,
                                            clone.critic_provider.family)
                clone.tracker.emit(rid, "intake", "received",
                                   {"title": item.title, "areas": item.areas})
                clone.store.set_item_status(item.id, "failed")
                clone.tracker.emit(rid, "verdict", "failed", {"detail": detail})
                clone.store.finish_run(rid, "failed", None)
                return RunOutcome(rid, item.id, "failed", 0, None, None, detail)
            except Exception:
                return RunOutcome(0, item.id, "failed", 0, None, None, detail)

    # ------------------------------------------------------------------
    # One item through the pipeline
    # ------------------------------------------------------------------
    def run_item(self, item: WorkItem, *, human_approved: bool = False) -> RunOutcome:
        cfg = self.config
        self.store.upsert_item(item.id, item.title, item.source_path, item.areas)
        run_id = self.store.start_run(item.id, self.harness.name,
                                      self.build_provider.family, self.critic_provider.family)
        log = _RunLog(self.store, run_id, self.tracker)
        log.event("intake", "received", {"title": item.title, "areas": item.areas})

        # Heartbeat: while this run works, beat regularly so `osf
        # track` and the board can tell a live run from a dead one.
        stop_beats = threading.Event()
        beat_thread = None
        if cfg.heartbeat_seconds and cfg.heartbeat_seconds > 0:
            def _beat():
                while not stop_beats.wait(cfg.heartbeat_seconds):
                    try:
                        self.tracker.heartbeat(run_id)
                    except Exception:
                        pass  # a lost beat is data (staleness), not a crash

            beat_thread = threading.Thread(
                target=_beat, daemon=True, name=f"osf-heartbeat-{run_id}")
            beat_thread.start()
        try:
            return self._run_item_body(item, run_id, log, human_approved)
        finally:
            stop_beats.set()
            if beat_thread is not None:
                beat_thread.join(timeout=2)

    def _run_item_body(self, item: WorkItem, run_id: int, log: "_RunLog",
                       human_approved: bool) -> RunOutcome:
        cfg = self.config
        # Human-only gate: an item that declares human-only actions
        # stops here — unless a human's recorded decision approved
        # this item (the board records it; `osf run`/`osf resume`
        # pass it in). The factory never performs them on its own.
        human_needed = [a for a in item.human_only if a in cfg.human_only] or item.human_only
        if item.human_only:
            if human_approved:
                log.event("intake", "human-approved",
                          {"actions": human_needed, "via": "recorded human decision"})
            else:
                log.event("intake", "human-only", {"actions": human_needed})
                return self._finish(run_id, item, "needs-human", 0, log,
                                    f"item declares human-only action(s): {', '.join(human_needed)}")

        workspace, branch, cleanup = self._make_workspace(item, run_id, log)

        # Memory brief: what past runs learned about this area of the
        # codebase, injected into the build + critic context. The run
        # records exactly which memory ids it was shown.
        self._memory_brief = ""
        self._memory_ids = []
        if cfg.memory_enabled:
            from .memory import build_memory_brief
            brief, ids = build_memory_brief(
                self.store, item, max_chars=cfg.memory_brief_max_chars)
            self._memory_brief, self._memory_ids = brief, ids
            if ids:
                log.event("memory", "injected",
                          {"memory_ids": ids, "chars": len(brief)})

        outcome: RunOutcome | None = None
        self._active_run_id = run_id
        try:
            outcome = self._pipeline(item, run_id, workspace, branch, log,
                                     human_approved=human_approved)
        finally:
            self._active_run_id = None
            if cleanup:
                cleanup(kept=(outcome is not None and outcome.verdict == "kept"))
        return outcome

    def _pipeline(self, item: WorkItem, run_id: int, workspace: Path,
                  branch: str | None, log: "_RunLog", *,
                  human_approved: bool = False) -> RunOutcome:
        cfg = self.config
        max_attempts = item.max_attempts or cfg.max_attempts
        same_failure_limit = item.same_failure_limit or cfg.same_failure_limit

        # Design stage (when required): the design model writes
        # design.md into the workspace before any build attempt. The
        # critic reviews this artifact along with the change.
        design_text = ""
        if cfg.design_required:
            try:
                design_text = self._design_stage(item, workspace, log)
            except ModelError as exc:
                return self._finish(run_id, item, "failed", 0, log,
                                    f"design stage failed: {exc}",
                                    workspace=workspace)

        # Baseline for the must-not-get-worse measure.
        baseline = None
        if item.measure:
            baseline = self._run_measure(item, workspace)
            log.event("measure", "baseline", {"name": item.measure.name, "value": baseline})

        feedback = ""
        last_signature = ""
        same_failures = 0
        consecutive_failures = 0
        escalated = False
        attempts = 0
        final: RunOutcome | None = None

        for attempt in range(1, max_attempts + 1):
            attempts = attempt
            self.store.set_attempts(run_id, attempt)
            log.event("build", "start", {"attempt": attempt, "harness": self.harness.name})
            task = HarnessTask(
                workspace=workspace,
                prompt=self._build_prompt(item, design_text),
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
                if human_approved:
                    # A human's recorded decision covers this item's
                    # human-only actions: note it and carry on.
                    log.event("build", "human-approved-override",
                              {"actions": result.human_actions_requested})
                else:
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
                consecutive_failures += 1
                escalated = self._maybe_escalate(log, consecutive_failures, escalated)
                continue

            # Acceptance checks — the factory runs them itself.
            check = run_check(CheckSpec.from_string("acceptance", item.acceptance,
                                                    timeout=cfg.timeout_check), workspace)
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
                consecutive_failures += 1
                escalated = self._maybe_escalate(log, consecutive_failures, escalated)
                continue
            consecutive_failures = 0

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
            findings = self._critic_review(item, workspace, log, design_text)
            blocking = [f for f in findings if f.severity == "blocking"]
            if blocking:
                final = self._finish(run_id, item, "rejected", attempts, log,
                                     "critic blocking finding(s): "
                                     + "; ".join(f.message for f in blocking),
                                     workspace=workspace)
                break

            # Keep: commit on a branch in the target repo (git mode).
            kept_branch = self._keep(item, run_id, workspace, branch, log)
            # Post-keep verification: re-measure the signal on the
            # kept change. A regression becomes a new work item.
            if cfg.post_keep_enabled and item.measure and baseline is not None:
                self._post_keep_verify(item, run_id, workspace, log, baseline)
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
    # Design / escalation / post-keep stages
    # ------------------------------------------------------------------
    def _design_stage(self, item: WorkItem, workspace: Path, log: "_RunLog") -> str:
        """The design provider writes design.md into the workspace:
        approach, files touched, risks. Returns the design text."""
        prompt = (
            "You are the design stage of a software factory. Before any "
            "code is written, produce a short design for this work item "
            "as markdown with exactly these sections:\n"
            "## Approach\n## Files touched\n## Risks\n\n"
            f"## Spec\n{item.spec_text}\n"
        )
        if self.rules_text:
            prompt += f"\n{self.rules_text}\n"
        completion = self.design_provider.complete(
            [Message("user", prompt)], timeout=self.config.timeout_model)
        text = completion.text.strip()
        if not text:
            raise ModelError("design stage returned an empty design")
        (workspace / "design.md").write_text(text + "\n", encoding="utf-8")
        log.event("design", "done", {"model": completion.model,
                                     "family": completion.family,
                                     "chars": len(text)})
        return text

    def _maybe_escalate(self, log: "_RunLog", consecutive_failures: int,
                        already: bool) -> bool:
        """After `escalation.after_failures` consecutive failed
        attempts, swap the builtin loop's model for the configured
        escalation model. Returns True once escalation has been
        handled (applied or deliberately skipped)."""
        threshold = self.config.escalate_after_failures
        if already or threshold is None or self.escalation_provider is None:
            return already
        if consecutive_failures < threshold:
            return already
        from .harnesses import BuiltinLoopHarness
        if isinstance(self.harness, BuiltinLoopHarness):
            old = self.harness.provider
            self.harness.provider = self.escalation_provider
            log.event("build", "escalated",
                      {"after_failures": consecutive_failures,
                       "from_model": getattr(old, "model", "?"),
                       "from_family": getattr(old, "family", "?"),
                       "to_model": self.escalation_provider.model,
                       "to_family": self.escalation_provider.family})
        else:
            log.event("build", "escalation-skipped",
                      {"after_failures": consecutive_failures,
                       "reason": f"harness {self.harness.name!r} does not take "
                                 "its model from the factory"})
        return True

    def _post_keep_verify(self, item: WorkItem, run_id: int, workspace: Path,
                          log: "_RunLog", baseline: float):
        """Re-run the item's measure on the kept change. Records
        improved / held / regressed; a regression files a follow-up
        draft work item — 'if the problem comes back, it becomes a
        new work item.'"""
        if self.config.post_keep_delay_seconds:
            time.sleep(self.config.post_keep_delay_seconds)
        value = self._run_measure(item, workspace)
        if value is None:
            outcome = "unknown"
        elif item.measure.is_worse(baseline, value):
            outcome = "regressed"
        elif value != baseline:
            outcome = "improved"
        else:
            outcome = "held"
        log.event("postkeep", "verify",
                  {"measure": item.measure.name, "baseline": baseline,
                   "value": value, "outcome": outcome})
        if outcome == "regressed":
            self._file_followup(item, run_id, log, baseline, value)

    def _file_followup(self, item: WorkItem, run_id: int, log: "_RunLog",
                       baseline: float, value: float | None):
        import yaml as _yaml
        fid = f"followup-{item.id}-{run_id}"
        title = f"Follow-up: {item.title} — measure regressed after keep"
        specs_dir = (self.config.source.parent / "specs") if self.config.source \
            else self.config.reports_dir
        specs_dir.mkdir(parents=True, exist_ok=True)
        path = specs_dir / f"{fid}.md"
        fm = _yaml.safe_dump({
            "id": fid,
            "title": title,
            "areas": item.areas,
            "acceptance": item.acceptance,
            "test_paths": item.test_paths,
        }, sort_keys=False)
        body = f"""# {title}

## What the change does

Run {run_id} of item {item.id} was kept, but post-keep verification
found the measure '{item.measure.name}' regressed:
baseline {baseline} -> {value} after the keep. Investigate why the
kept change made the signal worse and fix the regression.

## How we will know it works

The measure '{item.measure.name}' returns to at least its baseline
value ({baseline}) with the fix in place, and the item's acceptance
check still passes.

## What it must not break

The behavior delivered by item {item.id} (run {run_id}) must keep
working; its acceptance check is this item's acceptance check.

TODO (human): review this auto-filed draft before running it.
"""
        path.write_text(f"---\n{fm}---\n\n{body}", encoding="utf-8")
        # Registered as a draft with NO spec path: `osf run` skips
        # items without a spec path, so a draft never auto-runs. A
        # human points `osf add` at the file to promote it.
        self.store.upsert_item(fid, title, None, item.areas)
        self.store.set_item_status(fid, "draft-followup")
        log.event("postkeep", "followup-filed", {"id": fid, "path": str(path)})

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

    def _build_prompt(self, item: WorkItem, design_text: str = "") -> str:
        parts = [
            f"# Work item: {item.title} ({item.id})",
            "",
            item.spec_text,
            "",
            f"Declared touch areas: {', '.join(item.areas)}",
            f"Acceptance check (the factory runs this itself): {item.acceptance}",
        ]
        if design_text:
            parts += ["", "## Design (from the design stage; design.md in the workspace)",
                      "", design_text]
        if self._memory_brief:
            parts += ["", self._memory_brief]
        if self.rules_text:
            parts += ["", self.rules_text]
        return "\n".join(parts)

    def _run_measure(self, item: WorkItem, workspace: Path) -> float | None:
        from .checks import run_command
        import shlex
        code, out = run_command(shlex.split(item.measure.command), workspace,
                                timeout=self.config.timeout_check)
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
            check = run_check(CheckSpec.from_string("revert-test", item.acceptance,
                                                    timeout=self.config.timeout_check),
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

    def _critic_review(self, item: WorkItem, workspace: Path, log: "_RunLog",
                       design_text: str = "") -> list[Finding]:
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
        if design_text:
            prompt += (f"\n## Design (written before the build; check the "
                       f"change against it)\n{design_text}\n")
        if self._memory_brief:
            prompt += f"\n{self._memory_brief}\n"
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
        self._record_memory(run_id, item, verdict, log)
        return RunOutcome(run_id=run_id, item_id=item.id, verdict=verdict,
                          attempts=attempts, report_path=report_path,
                          branch=branch, detail=detail)

    def _record_memory(self, run_id: int, item: WorkItem, verdict: str,
                       log: "_RunLog"):
        """Episodic memory: every finished run leaves a record the
        next run can learn from, and a failure signature seen for the
        Nth time drafts a rule proposal. Memory-keeping must never
        change a verdict, so failures here are recorded, not raised."""
        if not self.config.memory_enabled:
            return
        try:
            from .memory import maybe_write_proposal, record_run_memory
            memory_id = record_run_memory(
                self.store, run_id, item, verdict,
                harness=self.harness.name,
                model=getattr(self.build_provider, "model", None),
                family=getattr(self.build_provider, "family", None))
            record = self.store.get_memory(memory_id)
            if record is not None:
                path = maybe_write_proposal(
                    self.store, self.config.rules_dir,
                    self.config.memory_proposal_threshold, record)
                if path is not None:
                    log.event("memory", "rule-proposed",
                              {"memory_id": memory_id, "path": str(path)})
        except Exception as exc:  # noqa: BLE001 - recorded, never raised
            log.event("memory", "record-failed",
                      {"error": f"{type(exc).__name__}: {exc}"})


class _RunLog:
    def __init__(self, store: Store, run_id: int, tracker: TrackRecorder | None = None):
        self.store = store
        self.run_id = run_id
        self.tracker = tracker

    def event(self, stage: str, kind: str, detail: dict | None = None):
        self.store.log_event(self.run_id, stage, kind, detail or {})
        if self.tracker is not None:
            self.tracker.emit(self.run_id, stage, kind, detail or {})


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
