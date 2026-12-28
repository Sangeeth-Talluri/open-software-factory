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

  v0.4 additions:
  fixtures.py — behavior fixtures: record/replay, hash-verified,
                shrink-only known-gaps list.
  pr.py       — opens (never merges) a PR for a kept branch via gh.
  notify.py   — run-finished / needs-human hooks (command/webhook).
  Dependencies, budgets, dry-run, doctor and draft live in
  factory.py / items.py / cli.py — they are pipeline concerns,
  not separate layers.
```

Modules (`src/opensoftwarefactory/`):

| Module | Responsibility |
|---|---|
| `items.py` | WorkItem + spec parsing/validation; touch-area overlap |
| `models.py` | ModelProvider interface; OpenAI-compatible, Anthropic, Gemini, Azure OpenAI, Scripted adapters; family tags; token usage |
| `harnesses.py` | Harness interface; builtin loop, Claude Code, Codex, Aider, Gemini CLI, Copilot CLI, OpenHands, shell, scripted adapters |
| `checks.py` | Check runner: argv-only execution, checked-counts, canaries, timeouts |
| `factory.py` | The pipeline (design, escalation, post-keep), parallel wave execution, revert test, verdicts |
| `store.py` | SQLite state (WAL): items, runs, events, check results, usage, track events, heartbeats, decisions, memories; schema versioning (v4) |
| `tracking.py` | The tracking stream: (stage, kind) → tracking kinds, agent identities, heartbeat staleness, recent-run views, per-agent scorecard |
| `board.py` | Local web board (stdlib http.server): pipeline columns, run timelines, decision POST — the board's only write |
| `memory.py` | Episodic memory: record collection from run facts, lexical brief retrieval, failure-signature rule proposals |
| `fixtures.py` | Behavior fixtures: golden-file record/replay, SHA-256 tamper evidence, known-gaps list with a shrink-only baseline |
| `pr.py` | PR stage: `gh pr create` for a kept branch (injectable runner); never merges |
| `notify.py` | Notify hooks: command (JSON on stdin) and/or webhook POST; never raises into the pipeline |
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
| 1. Spec before code | `items.parse_spec`: YAML front matter (id, areas, acceptance, limits, measure, optional criteria each naming its proof) + three required markdown sections. Invalid spec → `osf add` and the factory both refuse. |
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

## Dependencies, budgets, PR stage, notifications, fixtures (v0.4)

v0.4 was driven by [RETROSPECTIVE.md](RETROSPECTIVE.md) — an audit
of v0.3 against the article, the 18 surveyed projects, and a
new-user walk. The full gap list with dispositions lives there;
this section is the architecture of what was built.

**Dependencies.** `WorkItem.depends_on` (spec front matter).
`plan_waves` places an item only in a wave strictly after every
in-batch dependency, on top of the area-conflict rule; a cycle
raises `SpecError` naming the stuck items. `run_items` gates each
wave: an in-batch dependency is judged by its run verdict, an
external one by its recorded item status. A blocked item gets a
real run row finished as `failed` with the dependency and its
verdict in the detail (`_skip_dependency`) — the board and tracker
show it like any other run.

**Budgets.** Ceilings live in config (`budgets:`) with per-item
overrides (`budget_tokens` / `budget_cost_usd`). The usage recorder
latches a breach on the factory after each model call
(`_check_budget`, reading `store.usage_totals`); the pipeline
checks the latch at stage boundaries (after design, after each
build attempt, after the critic) and finishes the run `stopped`
with the arithmetic in the detail. Cost enforcement inherits the
project's cost rule: `usage_totals` returns `cost_usd=None` when
any call is unpriced, and a `None` cost can never trip the ceiling.

**PR stage.** `pr.py: open_pr()` shells out to `gh pr create`
(argv list, injectable runner for tests). It runs after the keep
commit and post-keep verification, inside the pipeline but outside
the verdict: every outcome — created URL, `gh` failure, `gh`
missing — is a run event. There is deliberately no merge function
anywhere in the codebase.

**Notifications.** `notify.py: notify_event()` posts the event
JSON to a webhook URL and/or pipes it to a command's stdin. It
never raises; `_finish` logs `notify/sent|failed` events. It is
called from `_finish` only, so every verdict path (including the
intake human-only gate and dependency skips) notifies consistently.

**Behavior fixtures.** `fixtures.py` implements the article's
migration pattern as a check type. The golden file is JSON:
`{command, cases: [{name, input, output, exit_code}], known_gaps,
gaps_baseline, sha256}` where the hash covers everything except
itself. `check_fixture` verifies the hash before replaying —
a hand-edit is a failed check with the reason stated, and the
sanctioned editors (`add_gap`/`remove_gap`/`set_gaps_baseline`)
refuse to touch a tampered file. The gaps baseline follows the
ratchet rule (first set free, afterwards only down). In the
pipeline, a spec's `fixture:` path becomes a gate after acceptance
and before the revert test, recorded as a check row named
`fixture`; its failure signature feeds the same circuit breaker.

**Dry-run.** `Factory(dry_run=True)` substitutes scripted
providers (families `scripted-build`/`scripted-critic`, so the
cross-family invariant holds by construction) and a no-write
scripted harness before any real provider is constructed, forces
copy-mode workspaces, and suppresses every outward side effect:
no PR, no notifications, no memories, no follow-up filing.
Schema v4 adds `runs.dry_run` so the marking survives in the DB
(the migration is an additive `ALTER TABLE`, like all migrations
here).

**Doctor / draft / init template.** `osf doctor` is a read-only
report assembled from the same facts a run would hit (it checks
key *env presence* per stage, mirroring `provider_from_config`'s
defaults, because providers only fail on missing keys at call
time). `osf draft` is a single build-provider call whose output is
written verbatim and then judged by `parse_spec` in front of the
user. The init template's front matter omits `areas`/`acceptance`
on purpose: `osf add`'s `SpecError` enumerates exactly those,
which is the lesson.

## Evals: proving the factory itself (v0.5)

Everything above proves *one change*. The eval layer proves *the
factory*: whether swapping a model, changing a harness, editing the
rules, or upgrading the factory made its output better or worse.
Per-change checks cannot answer that — every individual change can
pass while the overall keep rate quietly drops. None of the 18
landscape projects ships this layer in-product (OpenHands and
SWE-agent plug into SWE-bench for research; SWE-Factory builds eval
*data*; Aider's benchmark is external), which is why it is built
here rather than borrowed.

**Golden suites.** A suite is a directory of cases
(`evals/starter/` ships five). Each case is a starting repo (a
`setup.py` generator or a static `repo/` — tiny, generated, never
downloaded), a normal factory spec, the expected outcome class
(`keep` / `reject-revert` / `reject-checks` / `reject` /
`human-stop`), optional expected properties (files that must exist
on the kept branch, a command that must pass there), and a `hard`
flag for cases that must never regress. A case may ship its own
`factory.yaml`; otherwise the operator's config applies.

**Runner.** `osf eval run` drives each case through the *real*
pipeline — no special eval path — in isolated staging: a fresh
fixture repo, a per-repetition state DB, and **absolutized paths**
(a relative-path run taught us why: `git -C <repo> worktree add`
resolves relative paths against the repo, not the CWD, and the
copy-mode change detector skips any path containing `.osf` — either
one silently corrupts the revert test's view of what changed).
Repetitions (`--k`, default 1) exist because pass^k is meaningless
at k=1; the scorecard says so rather than printing a fake number.
Every rep is recorded in the project state DB (schema v5:
`eval_runs`, `eval_case_results`), including the per-rep state DB
path, so traces stay exportable after the staging is gone.

**Scoring.** Resolved = the verdict matched the expectation *and*,
for keeps, the expected properties verified on the kept branch.
Alongside the resolved rate and pass^k, the scorecard reports
revert-kill precision (of the cases designed to be unproven, the
fraction the revert test actually caught), cost per resolved case
(tokens always; money only when every call was priced — otherwise
"unknown", never invented), and **false keeps and false rejects
first, before any average**: a false keep — the factory kept a
change the suite says it must not — is the worst outcome a factory
can produce, and it never hides inside a mean.

**Fingerprints.** Every scorecard carries a configuration
fingerprint: the factory version, each case's stage models,
harness, and rules hash, combined. `compare` and `gate` warn when
two scorecards' fingerprints differ — scores from different
configurations are different measurements, not a trend.

**The gate.** `osf eval gate` applies the keep/revert rule from
Microsoft's document-quality loop, exactly as stated there: a
candidate replaces the baseline only if (1) it wins more case
comparisons than it loses, (2) the weakest decile of case scores
does not get worse, and (3) no `hard` case regresses and no new
false keep appears. Rule 2 is the interesting one — it reverts
changes that win overall while their weakest outputs rot — and it
is unit-tested in exactly that shape.

**OpenAgentEval export.** `osf eval export` writes an eval run's
traces in OpenAgentEval's import format: one Trace per rep (the
tracking stream as spans, one `llm` span per recorded model call,
`final_state.outcome` as the graded fact) plus a dataset whose
expectations are the cases' declared outcome classes, so
`oae replay` re-grades the factory with an independent
implementation. Spans inherit the build attempt number from the
tracking stream — without it, a check re-run after attempt 3 reads
as the same call repeated, and loop detection fires on honest
retries.

**Honest limits.**

- Scores from **scripted providers measure the pipeline's
  discipline** — the gates, the revert test, the critic wiring —
  **not any real model's skill**. The scorecard prints this
  wherever scripted scores appear. Point a case's `factory.yaml`
  at real models to measure those; the machinery is the same.
- With a scripted *harness* the build provider is never called
  (the harness writes files directly), so recorded tokens are the
  critic's alone. Token totals on scripted runs are real but
  partial in exactly that way.
- A case declared with the generic expectation `reject` exports
  that literal class to OpenAgentEval; specific actual outcomes
  (reject-revert / reject-checks) will not equal it under
  `final_state_match`. Declare specific expectations for cases
  you export.
- The suite is only as honest as its cases. Five starter cases
  prove the machinery; a team adopting this should grow the suite
  from its own escaped defects — every production false keep
  deserves to become a `hard` case.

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
- **Cost is computed only from recorded prices.** A `prices:` entry
  in factory.yaml wins; catalogued models fall back to the built-in
  defaults in `prices.py` (each rate records its source and date).
  A model in neither place — or a deliberate null per-token price —
  contributes tokens but no dollars, and any total containing it is
  reported as "unknown". The factory never estimates a price it
  wasn't given.
- **Config validation is structural, not semantic.** `osf validate`
  catches unknown keys, bad types, missing stage models, unknown
  providers/harnesses, and family collisions. It cannot catch a
  wrong-but-well-formed choice (a weak critic model, a meaningless
  acceptance command) — that remains the operator's judgment.
  `osf validate --specs [dir]` applies the same structural idea to
  the whole spec bundle, statically: every spec parses through the
  spec gate, ids are unique, `depends_on` resolves in the bundle
  or the state DB (read read-only), proof naming is valid, a
  regression/bugfix criterion must name failing-first
  (red-on-base) evidence, oversized front matter and dependency
  cycles are named — nothing executed, no model called.

## Not built yet

- Multi-pass critics (call-graph walk, operational review,
  full-file read — Cowork runs several). The v0.4 fixture gate
  covers the behavior-diff slice mechanically, not by review.
- Production-signal follow-up after merge (post-keep verification
  re-runs the measure locally; watching a deployed signal needs an
  external source and merge rights the factory doesn't hold).
- Posting run outcomes back to the GitHub issue an item came from
  (intake reads issues; v0.4 opens PRs; the round-trip is not wired).
- Container/sandbox isolation for harness execution (isolation
  today is a git worktree plus the host boundary).
- Multi-repo work items; per-item model overrides (models are
  per-stage, with escalation); mid-stage checkpoint resume
  (resume is item-granular); fenced holdout tests the builder
  cannot read (needs workspace permission enforcement).
- Board authentication / remote access. The board is local-only by
  design (see above); a hosted, multi-user board is a different
  product and is not on the roadmap disguised as a feature flag.
- Embeddings-based memory retrieval. The brief ranking is lexical
  today; swapping the scorer for a vector index is future work, and
  the recorded-ids audit trail is designed to survive that change.
- Escalation for CLI harnesses (they own their model choice; the
  factory records the skip instead of swapping anything).
