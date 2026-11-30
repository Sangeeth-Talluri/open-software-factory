# Changelog

## 0.2.0 — 2026-11-30

Wider, deeper, more robust — 173 tests (was 64), 90% line coverage.

**Wider**
- Providers: native Google Gemini and Azure OpenAI adapters join
  OpenAI-compatible, Anthropic, Ollama, and scripted. Mistral and
  Cohere kinds route through the OpenAI-compatible adapter. Every
  provider reports token usage when the API returns it.
- Harnesses: Gemini CLI, GitHub Copilot CLI, and OpenHands adapters
  join builtin, Claude Code, Codex, Aider, shell, and scripted —
  same detect-absence contract (missing CLI = clear error, never a
  fake run).
- Intake: deterministic signal → draft work items. `osf intake
  github` (labelled issues), `osf intake ci` (a failing check),
  `osf intake size` (files over a line budget). No model judgment;
  drafts are spec skeletons the spec gate refuses until a human
  completes them; intake never runs a build.

**Deeper**
- Parallel wave execution: conflict-free waves now run concurrently
  (bounded by `limits.max_workers`), one worktree and one store
  connection per item; conflicting items never overlap in time —
  proven by timing tests, not just wall clock.
- Design stage: optional `design.required` stage writes `design.md`
  (approach / files touched / risks) before building; the critic
  reviews it; it ships with kept changes.
- Cost accounting: per-run, per-stage token usage in the state DB,
  priced from the `prices:` table; unpriced models report cost as
  unknown — never invented. Reports show the usage table.
- Model escalation: after `escalation.after_failures` consecutive
  failed attempts, the builtin loop swaps to `models.escalate`;
  the swap is recorded, and the builder≠critic family rule is
  enforced against the escalation model too.
- Post-keep verification: the measure re-runs after a keep
  (configurable delay); a regression files a follow-up draft work
  item that can never auto-run.
- Ratchet gate: check exceptions one file per entry; the baseline
  can only go down; `osf run` refuses to start over baseline.

**Robust**
- Timeouts everywhere: per-check, per-harness, and per-model-call,
  all configurable; hung work is killed and recorded as a failure
  with the reason.
- Config validation: `osf validate` (and every load) schema-checks
  factory.yaml — unknown keys, bad types, missing stage models,
  unknown providers/harnesses, family collisions — exit 2 before
  any work starts.
- Error taxonomy: one `OSFError` hierarchy (`errors.py`) with typed
  Spec/Config/Provider/Harness/Check/Store/Intake/Ratchet errors,
  consistent CLI rendering, and documented exit codes. Existing
  import paths (`models.ModelError`, `config.ConfigError`, …) are
  preserved as aliases.
- Store hardening: SQLite WAL mode, busy-timeout, a lock-guarded
  connection, and a schema-version marker (v2, adds the usage
  table); concurrent-process writes and crash-resume are tested.

One existing test changed: `test_cli.py::test_version` now asserts
0.2.0 (it pins the package version by design).

## 0.1.0 — 2026-11-30

First release.

- Pipeline: intake → spec gate → isolated workspace (git worktree or
  copy) → build → acceptance checks → revert test → must-not-worsen
  measure → cross-family critic → keep/reject verdict → report.
- Specs: markdown with YAML front matter; three required sections
  (what it does / how we'll know / what it must not break); declared
  touch-areas, acceptance command, attempt limits, human-only flags.
- Models: OpenAI-compatible, Anthropic, and scripted providers behind
  one interface, configured per stage, tagged by family; the factory
  refuses same-family builder/critic pairs by default.
- Harnesses: built-in JSON-action loop over any provider, Claude
  Code, Codex, Aider, generic shell template, and scripted — behind
  one adapter interface, with honest availability detection.
- Checks: argv-only execution (no shell pipelines), required
  checked-counts (0 = fail), canary self-tests.
- Loops: attempt limits, same-failure circuit breaker with
  output-digest signatures, human-only action list enforced at
  intake, in the builtin loop, and on agent requests.
- State: one SQLite database (items, runs, stage events, check
  results); `osf status` / `osf report` / `osf resume`.
- Rules: `rules/*.md` loaded into every run; runs propose new rules
  in their reports.
- Scheduler: conflict-free waves from declared touch-areas.
- 64 tests; offline end-to-end demo (kept run + revert-test
  rejection); landscape survey of 18 OSS projects in
  docs/LANDSCAPE.md.
