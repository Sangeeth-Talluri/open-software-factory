# Design

## Architecture

```
            factory.yaml  (schema-validated on load)
                 │
   ┌─────────────┴──────────────┐
   │           Factory          │  host: owns policy, checks, verdicts
   │  intake → workspace →      │
   │  design → build → checks → │
   │  revert test → measure →   │
   │  critic → verdict →        │
   │  post-keep verification    │
   └──┬───────┬───────┬─────┬───┘
      │       │       │     │
  Harness  Models   Checks  Store (SQLite, WAL)
  (agent)  (per     (argv,  items · runs · events ·
            stage)  counted) checks · usage ·
                             track_events · heartbeats ·
                             decisions · memories
      │
  rules/*.md loaded into every run's context

  intake.py raises draft items from signals (GitHub issues, a
  failing check, over-budget files) — deterministic rules only.
  ratchet.py gates runs on the check-exception baseline.

  v0.3 layers, all reading/writing the same store:
  tracking.py — the per-run event stream + scorecard views.
  board.py    — local web board; its only write is a decision row.
  memory.py   — episodic records, brief retrieval, rule proposals.
```

Modules (`src/opensoftwarefactory/`):

| Module | Responsibility |
|---|---|
| `items.py` | WorkItem + spec parsing/validation; touch-area overlap |
| `models.py` | ModelProvider interface; OpenAI-compatible, Anthropic, Gemini, Azure OpenAI, Scripted adapters; family tags; token usage |
| `harnesses.py` | Harness interface; builtin loop, Claude Code, Codex, Aider, Gemini CLI, Copilot CLI, OpenHands, shell, scripted adapters |
| `checks.py` | Check runner: argv-only execution, checked-counts, canaries, timeouts |
| `factory.py` | The pipeline (design, escalation, post-keep), parallel wave execution, revert test, verdicts |
| `store.py` | SQLite state (WAL): items, runs, events, check results, usage, track events, heartbeats, decisions, memories; schema versioning (v3) |
| `tracking.py` | The tracking stream: (stage, kind) → tracking kinds, agent identities, heartbeat staleness, recent-run views, per-agent scorecard |
| `board.py` | Local web board (stdlib http.server): pipeline columns, run timelines, decision POST — the board's only write |
| `memory.py` | Episodic memory: record collection from run facts, lexical brief retrieval, failure-signature rule proposals |
| `intake.py` | Deterministic signal → draft work item rules (github / ci / size) |
| `ratchet.py` | Check-exception ratchet: one file per exception, baseline only goes down |
| `errors.py` | The error taxonomy: one OSFError hierarchy, stable kinds + exit codes |
| `rules.py` | Load `rules/*.md` into run context |
| `report.py` | Per-run markdown report (stages, checks, usage & cost), rendered from the DB |
| `config.py` | `factory.yaml` loading + schema validation |
| `cli.py` | `osf` commands |

## The boundary: agents propose, the host decides

Borrowed directly from Copilot Cowork's architecture: the model runs
without authority; a trusted host owns policy and execution. Here:

- Harnesses only receive a workspace (a git worktree or a copy) and a
  prompt. They cannot see the state DB, the verdict logic, or any
  credentials beyond their own CLI's environment.
- The factory runs the acceptance check itself — never the agent's
  word for it — and runs the design, revert test, measure, critic,
  and post-keep stages as separate host-side steps.
- The built-in loop harness makes the boundary literal: the model
  replies with JSON actions; the host executes or refuses them
  (workspace-escape and human-only commands are refused).

## How each Cowork practice maps to a feature

| Practice (article lesson) | Implementation |
|---|---|
| 1. Spec before code | `items.parse_spec`: YAML front matter (id, areas, acceptance, limits, measure) + three required markdown sections. Invalid spec → `osf add` and the factory both refuse. |
| 2. Narrow agents, clear boundaries | One item = one spec = one git worktree (or copy). Host/agent split above. Per-stage model choice in `factory.yaml`. |
| 3. Checks prove they checked something | `checks.run_check`: exit code from the command itself (argv, no shell, no pipes); checked-count parsed from output and required ≥ `min_checked` (default 1); optional canary command that must fail. Plus the revert test in `factory._revert_test`. |
| 4. Learnings live in the repo | `rules.load_rules` injects `rules/*.md` into build and critic prompts; runs propose new rules in their reports (`HarnessResult.proposed_rule`). |
| 5. Shape work for parallel execution | Items declare touch-areas; `Factory.plan_waves` groups items so overlapping areas never share a wave, and `Factory.run_items` executes a wave's items concurrently (bounded pool, per-item worktree + store connection via `Factory.clone`). |
| 6. Loops have targets and limits | Per-item acceptance check + keep/revert verdict rule + must-not-worsen `Measure` (baseline vs after, direction-aware); `max_attempts`; same-failure circuit breaker keyed on a signature that includes an output digest (so different failures sharing an exit code don't merge); `human_only` list enforced at intake, in the builtin loop, and on harness-reported requests. Per-stage timeouts (check/harness/model) kill and record hung work. |
| (Factory section) Signals in, work items out | `intake.py`: deterministic rules only — labelled GitHub issues, a failing configured check, files over a line budget become *draft* specs. No model decides what becomes a work item; drafts fail the spec gate until a human completes them. |
| (Factory section) State in one database | `store.Store`: SQLite in WAL mode with a schema-version marker; items/runs/events/check_results/usage; `osf status`, `osf report`, `osf resume` all read it. Concurrent writers (parallel waves, separate processes) are covered by tests. |
| (Factory section) Cross-family critic | Critic is a separate provider config; `Factory.__init__` raises if `build.family == critic.family` unless `allow_same_family` — and likewise for the escalation model, so the rule still holds after an escalation swap. Findings parse from JSON into blocking/advisory; blocking → rejected. The critic also reviews the design artifact when the design stage ran. |
| (Factory section) A stage that designs first | Optional `design` stage (`design.required`): the design provider writes `design.md` (approach / files touched / risks) into the workspace before building; it ships with a kept change. |
| (Factory section) Follow the merge | Post-keep verification: after a keep, the measure re-runs (optional `post_keep.delay_seconds`); improved/held/regressed is recorded, and a regression files a follow-up draft work item (registered with no spec path, so it can never auto-run). |
| (Cleanup section) The ratchet | `ratchet.py` + `osf ratchet`: check exceptions as one file per entry; the recorded baseline can only be lowered — raising it raises `RatchetError`. `osf run` refuses to start over baseline. |
| (Implicit) Know what a run cost | Providers surface token usage (`Completion.usage`); `_UsageRecorder` wrappers persist per-stage usage + priced cost (from the `prices:` table) to the store; reports show usage and cost-or-unknown. |
| (Implicit) Escalate when stuck | `escalation.after_failures` + `models.escalate`: consecutive failed attempts swap the builtin loop's provider to the escalation model; the swap is a recorded run event. CLI harnesses (own model) log `escalation-skipped` honestly. |
| (v0.3) Watch agents work, and decide from one place | `tracking.py` formalizes the event stream with agent identities + heartbeats (`track_events`, `run_heartbeats`); `board.py` renders it as pipeline columns and records human decisions as data (`decisions`) that `osf run`/`osf resume` consume exactly once. |
| (v0.3) Runs learn from runs | `memory.py`: every finished run writes an episodic record; the next run's brief is retrieved lexically (areas → keywords → failure signatures) and injected into build + critic with the ids recorded; recurring failure signatures draft rule proposals under `rules/proposals/`, which `load_rules` cannot see. |

## Tracking, board, and memory (v0.3)

Three layers, one rule each:

- **Tracking records; it does not judge.** `_RunLog.event` — the
  pipeline's existing single choke point — now also emits a tracking
  event through `TrackRecorder`, which maps (stage, kind) pairs to
  tracking kinds (`run_started`, `stage_entered`, `check_result`,
  `escalation`, `human_stop`, `verdict`, …) and stamps the acting
  agent's identity: build-stage events carry the harness and build
  model, critic/design events their stage model, host actions the
  `factory` identity. A daemon thread beats the run's heartbeat
  every `tracking.heartbeat_seconds`; every emit also beats it.
  Staleness is computed at read time (`run_status`), never written —
  a stale run is a *view* of a silent run, and `osf resume` remains
  the actor. The scorecard aggregates only recorded facts; a single
  unpriced run makes that agent's total cost *unknown* rather than
  a partial sum wearing a dollar sign.
- **The board proposes; the runner disposes.** The board server
  (stdlib `http.server`, one file, no dependencies) reads the store
  for everything and writes exactly one thing: a `decisions` row
  via `POST /api/decide` (an explicit POST — a GET on that endpoint
  is a 405 and changes nothing; this is tested). `osf run` and
  `osf resume` consume unconsumed decisions for the items in the
  batch, exactly once: approve passes `human_approved=True` into
  the run (the intake gate and a mid-run human-action request both
  honor it, and both log that they did); reject closes the item as
  `rejected-by-human` without a run. Security posture, stated
  plainly: the board binds 127.0.0.1 by default and has **no
  authentication** — it is a local tool for the operator of the
  machine, and exposing it beyond localhost would hand strangers
  an approve button. There is deliberately no auth system to
  misconfigure; the boundary is the bind address.
- **Memory is evidence, not instructions.** A memory record is
  collected in `Factory._finish` from what the store already knows
  (check rows, events, usage) — never from the agent's summary.
  Retrieval is lexical and transparent: shared touch-areas
  (via `items.areas_overlap`) rank first, then shared title/spec
  keywords, then failure signatures the *item itself* has produced
  before; the brief is capped by characters, dropping the
  lowest-ranked records first. The injected ids are recorded as a
  run event, so any brief's influence can be audited. Failure
  signatures for memory are `check:<name>:<recorded reason>` and
  `harness:<summary>` — deliberately coarser than the circuit
  breaker's output-digest signatures, because check output is not
  persisted. Rule proposals close the loop the article describes
  ("the fix usually includes a new rule") without automating the
  judgment: at the threshold, a draft lands in
  `rules/proposals/<signature>.md` with memory/run ids as evidence;
  `load_rules` globs only `rules/*.md`, so a proposal can never
  leak into a run's context unreviewed.
- **Schema v3 is additive.** `track_events`, `run_heartbeats`,
  `decisions`, and `memories` are create-if-missing; the migration
  is the stamp moving 2 → 3. One correctness fix came with it: the
  store lock is now an `RLock`, because composed queries
  (search/evidence reading through `list_memories`) nest guarded
  calls and deadlocked on a plain lock — caught by a smoke run
  before release, now pinned by a regression test.

## Design decisions worth knowing

- **Commands are argv lists, never shell strings.** Check and measure
  commands are split with `shlex` and executed directly. This makes
  the article's `lint | tail -1` failure mode unrepresentable: there
  is no pipeline to swallow an exit code. (If you truly need a pipe,
  write a script and check that.)
- **The revert test separates tests from fix by declaration.** Files
  under the item's `test_paths` (plus common test-file patterns) are
  kept; everything else the harness changed is reverted — via git for
  tracked files, via the source repo for copies, deletion for new
  files — then acceptance re-runs. Fix files are restored afterwards
  regardless of outcome.
- **Failure signatures include an output digest.** Cowork's breaker
  is "the same CI failure three times". Exit codes alone are too
  coarse (every pytest failure is exit 1), so the signature is
  `check : reason : sha1(output tail)[:8]`.
- **"Kept" = a branch, not a merge.** The factory commits the change
  on `osf/<item>-<run>` in the target repo and deletes the scratch
  branch for any other verdict. Merging stays a human decision —
  consistent with the human-only boundary.
- **Families are configuration, not detection.** A provider's family
  is a string you set (`openai`, `anthropic`, `google`, `local`, …).
  The factory trusts it for the builder≠critic rule. This is honest
  and simple; it cannot stop someone deliberately mislabeling a
  model, and the docs don't pretend otherwise.
- **The built-in loop speaks a small JSON protocol** (read / write /
  run / done / fail) instead of each provider's native tool-calling
  format. That is what makes "any model" true without per-provider
  tool plumbing — at the cost of raw power versus a native agent CLI.
- **Parallel clones share providers, not state.** Each item in a
  wave gets a cloned Factory with its own SQLite connection and
  usage recorders; base providers and (stateless-per-run) harnesses
  are shared, except the builtin loop, which is re-created per clone
  so an escalation swap can't leak across items.
- **Cost is computed only from configured prices.** A model with no
  `prices:` entry — or a null per-token price — contributes tokens
  but no dollars, and any total containing it is reported as
  "unknown". The factory never estimates a price it wasn't given.
- **Config validation is structural, not semantic.** `osf validate`
  catches unknown keys, bad types, missing stage models, unknown
  providers/harnesses, and family collisions. It cannot catch a
  wrong-but-well-formed choice (a weak critic model, a meaningless
  acceptance command) — that remains the operator's judgment.

## Not built yet

- Multi-pass critics (call-graph walk, operational review,
  behavior-diff against the replaced code — Cowork runs several).
- Pull-request opening/closing and production-signal follow-up after
  merge (post-keep verification re-runs the measure locally; watching
  a deployed signal is not built).
- Board authentication / remote access. The board is local-only by
  design (see above); a hosted, multi-user board is a different
  product and is not on the roadmap disguised as a feature flag.
- Embeddings-based memory retrieval. The brief ranking is lexical
  today; swapping the scorer for a vector index is future work, and
  the recorded-ids audit trail is designed to survive that change.
- Check canaries are supported by the API and used in tests; the
  spec format does not yet expose a canary field per item (acceptance
  checks are single commands).
- Escalation for CLI harnesses (they own their model choice; the
  factory records the skip instead of swapping anything).
