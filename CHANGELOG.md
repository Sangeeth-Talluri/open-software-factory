# Changelog

## 0.3.0 — 2026-11-30

Three layers on the same state database — 223 tests (was 173),
90% line coverage.

**Agent tracking**
- A formal tracking stream (`track_events`): every run emits
  ordered events — run_started, stage_entered/exited, agent_action,
  check_result, escalation, heartbeat, human_stop, verdict — each
  stamped with the acting agent's identity (harness, model,
  family). The pipeline's run log is the single emission point, so
  no stage can forget to report.
- Heartbeats: a live run beats every `tracking.heartbeat_seconds`
  (default 15); a still-open run whose heartbeat is older than
  `tracking.stale_after_seconds` (default 120) reads as *stale* —
  presumed dead, eligible for `osf resume`.
- `osf track`: recent runs (item, agent, stage, status, duration,
  cost-or-unknown), `osf track <run-id>` for the timeline,
  `--agent` filtering, `--export json`, and `--scorecard` — a
  per-agent scorecard (runs, keeps, rejects, revert-test kills,
  average attempts, tokens, cost) aggregated only from recorded
  facts; one unpriced run makes an agent's cost unknown rather
  than a partial sum.

**Agent board**
- `osf board`: a stdlib-only local web board over the state DB.
  Pipeline columns (Intake/Draft, Spec Ready, Designing, Building,
  Verifying, In Critic, Needs Human, Kept, Rejected), cards with
  agent badges / attempts / last-event age / cost-or-unknown,
  run-detail timelines, 2s polling of `/api/board`.
- Human decisions: Needs Human cards offer Approve / Reject. The
  POST to `/api/decide` is the board's only write — it records a
  decision row (`who=human-via-board`). `osf run` and `osf resume`
  consume decisions exactly once: approve runs the item with its
  human-only step approved (intake gate and mid-run agent requests
  both honor it, and log that they did); reject closes the item
  as `rejected-by-human` with no run. A GET on the decide endpoint
  is a 405 and changes nothing (tested).
- Security posture, plainly: binds 127.0.0.1 by default, no
  authentication. A local tool; do not expose it beyond localhost.

**Memory layer**
- Episodic records (`memories` table): every finished run — any
  verdict — leaves title, touch-areas, spec gist, agent, verdict,
  failure signatures, critic blocking findings, measure
  before/after, attempts, duration, tokens. Collected from the
  store's own records, never from the agent's summary.
- Memory briefs: a new run retrieves the most relevant records —
  shared touch-areas first, then shared title/spec keywords, then
  failure signatures the item itself has hit — into a brief capped
  at `memory.brief_max_chars` (default 2000), injected into both
  the build prompt and the critic prompt as evidence, not
  instructions. The run records exactly which memory ids it was
  shown. Ranking is lexical, not embeddings (documented as a
  limit; semantic retrieval is future work).
- Learning loop: a failure signature seen in
  `memory.proposal_threshold` (default 3) finished runs drafts a
  rule proposal at `rules/proposals/<signature>.md` with the
  memory/run ids as evidence. Proposals are never auto-applied
  and never loaded (`load_rules` globs only `rules/*.md`).
- `osf memory list|search|show|digest`.
- Memory failure signatures are `check:<name>:<recorded reason>`
  / `harness:<summary>` — coarser than the circuit breaker's,
  because check output is not persisted.

**Store (schema v3)**
- New tables: `track_events`, `run_heartbeats`, `decisions`,
  `memories`. Migration is additive (create-if-missing) plus the
  version stamp moving 2 → 3.
- Fix: the store lock is now an `RLock`. Composed queries
  (`search_memories`, `memory_signature_evidence`) read through
  another guarded method and deadlocked on the plain lock —
  caught by a pre-release smoke run, pinned by a regression test.

**Config**: new `tracking:` and `memory:` sections, validated like
everything else (`osf validate`).

Existing tests changed, and why:
- `test_cli.py::test_version` now asserts 0.3.0 (it pins the
  package version by design).
- `test_store_v2.py`: the two schema-version assertions now expect
  3 (the SCHEMA_VERSION bump above). No other existing test was
  modified; all 173 v0.2 tests pass unchanged besides these.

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
