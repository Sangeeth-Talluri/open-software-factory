<p align="center">
  <img src="assets/logo.png" alt="OpenSoftwareFactory logo" width="180">
</p>

<h1 align="center">OpenSoftwareFactory</h1>

<p align="center">
  <strong>An open software factory: spec-gated, honestly checked, cross-model reviewed automated code changes — on any model and any agent harness.</strong><br>
  <em>A spec-driven AI coding factory in Python — by Sangeeth Talluri.</em>
</p>

<p align="center">
  <a href="docs/DEMO.md"><img src="https://img.shields.io/badge/tests-550%20passing-brightgreen.svg" alt="Tests: 550 passing"></a>
  <a href="docs/DEMO.md"><img src="https://img.shields.io/badge/coverage-90%25-brightgreen.svg" alt="Coverage: 90%"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+"></a>
</p>

<p align="center">
  <em>The tests badge records a local run — 550 passing.
  A GitHub Actions workflow is not in this repo yet, so there is no live CI status to show.</em>
</p>

## What it is

OpenSoftwareFactory turns work items into verified code changes. You
write a markdown spec; the factory hands it to an agent, then checks
the result harder than most teams check a pull request:

- **Model-agnostic.** Every pipeline stage takes its own model config
  — build, design, critic, and an optional escalation model.
  Native adapters: OpenAI-compatible endpoints, Anthropic, Google
  Gemini, and Azure OpenAI. Anything else that speaks the OpenAI API
  (Groq, Together, Mistral, Cohere, Fireworks, a local vLLM/llama.cpp
  server, Ollama) works through the compatible adapter:

  | Provider kind | Use for | Key env (default) |
  |---|---|---|
  | `openai-compatible` | OpenAI, Groq, Together, Mistral, Cohere, local servers | `OPENAI_API_KEY` (none for localhost) |
  | `ollama` | local Ollama (`http://localhost:11434/v1`) | none |
  | `anthropic` | Anthropic Messages API | `ANTHROPIC_API_KEY` |
  | `gemini` | Google Gemini API (native) | `GEMINI_API_KEY` |
  | `azure` | Azure OpenAI (needs `base_url`; `model` = deployment) | `AZURE_OPENAI_API_KEY` |
  | `scripted` | tests and the offline demo | — |

- **Harness-agnostic.** The agent that does the work is a pluggable
  runner behind one adapter interface. A harness whose CLI isn't
  installed reports itself missing with the reason and `run()` raises
  — it never fakes a run:

  | Harness | Invoked as | Notes |
  |---|---|---|
  | `builtin` | in-process | bounded JSON-action loop over the build model; the host executes/refuses actions |
  | `claude-code` | `claude -p <prompt>` | Claude Code headless mode |
  | `codex` | `codex exec <prompt>` | OpenAI Codex CLI |
  | `aider` | `aider --message <prompt> --yes-always --no-auto-commits` | |
  | `gemini-cli` | `gemini -p <prompt>` | Google Gemini CLI headless mode |
  | `copilot-cli` | `copilot -p <prompt> --allow-all-tools` | GitHub Copilot CLI |
  | `openhands` | `openhands --headless -t <prompt>` | OpenHands headless mode |
  | `shell` | your `harness.command` template | any other CLI agent |
  | `scripted` | in-process | deterministic writes for tests/demos |

- **Spec before code.** No spec, no build. Every work item is a
  markdown spec with three required sections: what the change does,
  how we'll know it works, what it must not break.
- **Every criterion names its proof.** A spec may list
  `criteria:` in its front matter; each criterion is
  `{text, proof}` where the proof is `test:<command>` or
  `cmd:<command>` (the factory runs it itself as a check after
  the acceptance check passes — a failing proof fails the
  attempt, with feedback naming the criterion) or
  `flow:<description>` / `manual:<description>` (proof a machine
  cannot run: the run ends needs-human naming the criterion as
  awaiting human proof, never as verified and never kept as
  proven). A criterion without text, without a proof, with an
  unknown proof kind, or with an empty proof body is refused at
  the spec gate, naming the criterion index. No `criteria:` —
  exactly the behaviour specs have always had.
- **Unknown spec keys are refused, not ignored.** Only the
  front-matter keys the spec gate actually reads are allowed; any
  other top-level key refuses the spec by name, with the allowed
  set and a did-you-mean hint for near misses — so a misspelling
  like `acceptence` or `depends-on` cannot silently drop part of
  the spec while its author believes it took effect. Detail that
  is not a spec parameter belongs in the spec body.
- **Specs cannot redirect endpoints.** A spec is project-local
  content, so its front matter may not set `base_url`, `endpoint`,
  `host`, `provider`, `model`, `api_key_env`, or kin (nested counts
  too) — the spec gate refuses it by name. Model endpoints and key
  sources are operator settings: `factory.yaml` plus keys read from
  the operator's environment. osf reads no `.env` file from the
  workdir, and an endpoint URL in `factory.yaml` must be plain
  http(s) with a host and no embedded credentials.
- **Payloads are bounded at decode.** Spec front matter and the
  board's decide endpoint refuse over-nested, oversized, or cyclic
  payloads before validation — byte size first, then nesting depth,
  per-container entries, and total values — naming the bound that
  was crossed, never echoing content, never silently trimming.
  Aliased (shared) front-matter subtrees still parse; a redirect
  key hiding inside one is still refused.
- **A design stage.** When `design.required: true`, a design model
  writes `design.md` (approach, files touched, risks) into the
  workspace before any build attempt; the critic reviews the design
  alongside the diff, and the artifact is committed with a kept change.
- **Checks that prove they checked something.** Every check reports
  how many items it checked; a check over 0 items fails. Checks can
  ship a *canary* — a deliberately broken case they must fail on — and
  check commands run as argv, never through a shell pipeline that
  could mask the exit code.
- **The revert test.** After a fix passes, the factory reverts the fix
  (keeping the tests) and re-runs them. If they still pass without the
  fix, the change is **rejected as unproven**.
- **A critic from a different model family.** The review stage is
  configured independently, and the factory refuses to run when the
  critic's family equals the builder's — including after escalation.
  Findings split into **blocking** (stop the pipeline) and **advisory**.
- **Review scrutiny scaled to reversibility.** Every change is
  classified by whether a revert would undo it, and the restraint
  report derives how many review seats that calls for: 1 (light)
  for a small reversible change, 2 (standard) for a reversible
  change that is risky or larger than small, 3 seated upfront —
  before it is kept or runs — for a hard-to-reverse change
  (deletion, migration/schema, payment/money, secrets/credentials),
  and `unproven` (at least standard, never single-seat) when
  reversibility is unknown. The factory seats its one critic and
  records required versus actually seated in the critic prompt,
  the critic event, and the run report; when fewer seats were
  seated than required, coverage is labelled **degraded** and the
  critic is told to preserve its strongest dissenting concern as
  its own finding. This is mechanical derivation and labelling —
  it does not call extra models and is not a gate; seating the
  remaining reviewers before merge stays a human act.
- **Escalation.** After a configurable number of consecutive failed
  attempts, the built-in loop's model is swapped for the configured
  escalation model (a stronger one, typically), and the swap is
  recorded in the run. Harnesses that bring their own model log the
  escalation as deliberately skipped.
- **Loops with targets and limits.** Each item carries an acceptance
  check the factory runs itself, a keep/revert rule, a
  must-not-get-worse measure, attempt limits, and a same-failure
  circuit breaker. A configurable human-only list (deploy, config
  change, …) stops the run for a person — the factory never does
  those itself. Every stage has a timeout; a hung check, harness, or
  model call is killed and recorded as a failure, never waited on.
- **Stop permanence.** Every terminal verdict records a
  `stop_kind`: `none` for kept, `retryable` when a corrected or
  later attempt may proceed (same-failure circuit breaker, failed
  check, quota/model error), `permanent` when a human must act
  first (human-only gate, criteria awaiting human proof, explicit
  human stop, budget ceiling). Classification is mechanical, from
  the verdict plus its recorded detail and events; missing or
  unknown evidence is `permanent`, never silently retryable. The
  kind shows in the run report, `osf status`, and board cards, and
  `osf resume` refuses to auto-requeue a permanent stop.
- **Hold states.** A human ship-hold, a tamper/integrity stop, and
  a stale machine refusal are different states with different
  release rules, classified mechanically from recorded fields
  (`holds.py`): a human hold stays enforced across commits until a
  recorded human lift (a new HEAD does not release it); an
  integrity stop stays locked until a recorded human decision
  after a recorded investigation, never auto-superseded; a machine
  refusal recorded against an old HEAD is `stale-refusal` —
  superseded, not blocking — only when a clean follow-up at a new
  HEAD is recorded, and `active-refusal` (still blocking) at the
  current HEAD or with follow-up checks not clean. Missing
  evidence is `unknown` and blocks, never silently released. The
  failed evaluation behind a refusal stays on the record as a
  lead, never a check weakened to pass. Hold records a caller
  records on a run's events are labelled in the run report's
  Holds section; recording holds is the caller's job — this
  labels and blocks, it does not create holds.
- **Recorded text cannot forge the report.** Titles, verdict
  details, event summaries, check reasons, model ids, file paths,
  hold details, and proposed rules can all carry agent-generated
  text, so the run report escapes and bounds every recorded field
  before rendering it as markdown: newlines collapse (a finding
  cannot forge its own heading or verdict line), HTML and markdown
  controls are escaped (no raw HTML, links, images, or
  table-breaking pipes), invisible Unicode is stripped, and
  over-long fields are truncated with a marker naming the original
  length. The spec is reproduced whole inside a fence longer than
  any backtick run it contains. The state DB keeps the original
  text untouched — only the rendering is escaped, and no gate
  changes.
- **Post-keep verification.** After a keep verdict, the factory
  re-runs the item's measure (after an optional delay) and records
  whether the signal improved, held, or regressed. A regression
  automatically files a follow-up *draft* work item — drafts never
  auto-run.
- **Deterministic intake.** Work items can be raised by rules, never
  by model judgment: `osf intake github` drafts items from labelled
  GitHub issues, `osf intake ci` from a failing check command,
  `osf intake size` from files over a line budget. Intake writes spec
  skeletons a human completes — the spec gate still applies.
- **A ratchet gate for check exceptions.** Known exceptions live one
  file per entry; a recorded baseline can only go down
  (`osf ratchet`). A run that starts over budget is refused.
- **Cost accounting.** Providers report token usage when the API
  returns it; runs record per-stage usage in the state DB and price
  it from your `prices:` table, falling back to built-in defaults
  for catalogued models (the Gemini family ships priced — see
  `prices.py`, where every rate records its source and date). A
  `prices:` entry always wins, including a deliberate null.
  Unpriced models report cost as **unknown** — never invented —
  and the eval money claim stays labelled PARTIAL until every
  rep's calls are priced. `osf report` shows the table:
  per-request cost (one row per recorded model call) and a
  by-canonical-model summary, where the canonical model name is
  the same on every host — the same model under two hosts' ids
  groups as one model instead of splitting by spelling.
- **State in one database.** Items, runs, stage events, check
  results, usage, tracking events, decisions, and memories live in
  one SQLite file (WAL mode). A crash loses a process, never a
  fact; `osf resume` picks interrupted items back up.
- **Agent tracking.** Every run emits an ordered tracking stream —
  run started, stage entered/exited, agent actions, check results,
  escalations, human stops, verdict — each event stamped with the
  acting agent's identity (harness, model, family). Live runs beat
  a heartbeat; a run whose heartbeat goes stale is presumed dead
  and eligible for resume. `osf track` shows recent runs, one run's
  timeline, a JSON export, and a per-agent **scorecard** (runs,
  keeps, rejects, revert-test kills, average attempts, tokens,
  cost-or-unknown) computed only from recorded facts.
- **An agent board.** `osf board` serves a local web board over the
  same database: items as cards in pipeline columns (Intake/Draft →
  Spec Ready → Designing → Building → Verifying → In Critic →
  Needs Human → Kept / Rejected), run timelines, and a human
  decision queue. The board's only write is recording an Approve /
  Reject decision; `osf run` / `osf resume` honor it. Local-only,
  no authentication — it binds 127.0.0.1 and is not meant to be
  exposed beyond localhost.
- **Episodic memory.** Every finished run leaves a memory record
  (spec gist, touch-areas, agent, verdict, failure signatures,
  critic blocking findings, measure before/after, attempts,
  tokens). A new run starts by retrieving the most relevant
  memories — shared touch-areas first, then shared keywords, then
  shared failure signatures — into a capped **memory brief** that
  is injected into both the build and the critic, with the exact
  memory ids recorded on the run. When the same failure signature
  recurs across enough runs, the factory drafts a rule proposal
  under `rules/proposals/` — a human edits and promotes it; the
  factory never applies its own proposals. `osf memory consolidate`
  is the read-only housekeeping report over the records —
  exact duplicates, signatures at the proposal threshold without a
  draft yet, stale records superseded by a newer one for the same
  item — advisory only, with a `nothing_pending` fast-exit when
  there is nothing to look at.
- **Validated config and spec bundle.** `factory.yaml` is
  schema-checked on every load (`osf validate` runs it standalone):
  unknown keys, bad types, missing stage models, and family
  collisions are reported at once, with exit code 2 before any work
  starts. `osf validate --specs [dir]` extends the same static
  check to the whole spec bundle — every spec parses through the
  spec gate, duplicate ids are refused, `depends_on` must resolve
  inside the bundle or against the state DB, criteria proof naming
  is checked, a criterion claiming a regression/bugfix test must
  name its failing-first (red-on-base) evidence — a green test
  that also passes on the unfixed code proves nothing — oversized
  front matter is flagged, and dependency cycles are named — with
  nothing executed and no model called.
  All deliberate errors form one taxonomy (`errors.py`) with stable
  kinds and exit codes.

These practices are adapted from Microsoft's account of building
Copilot Cowork with an internal factory harness —
["Lessons from building Copilot Cowork"](https://commandline.microsoft.com/how-we-built-copilot-cowork-python-to-rust-migration/) —
and from a survey of 18 open-source projects (see
[docs/LANDSCAPE.md](docs/LANDSCAPE.md)), none of which implements the
revert test or checked-count reporting today.

## Quick start

```bash
# Not on PyPI yet — install from the repo:
git clone https://github.com/Sangeeth-Talluri/open-software-factory
cd open-software-factory && pip install -e .
# (or: pip install git+https://github.com/Sangeeth-Talluri/open-software-factory)

osf init                              # scaffold factory.yaml, rules/, specs/
osf doctor                            # check this machine: git, gh, harness, keys
osf audit-files                       # audit agent context files + executable agent config
osf audit-repo [path]                 # pre-open quarantine audit of an unfamiliar repo (exit 1 on high findings)
osf blind-checks specs/fix-slugify.md # design checks from the spec only; diff refused, uncovered criteria flagged
# edit factory.yaml: pick models per stage + a harness
osf validate                          # schema-check the config
osf validate --specs                  # + statically validate the whole spec bundle (nothing run)
osf add specs/fix-slugify.md          # validate + register a work item
osf run                               # run the pipeline
osf run --dry-run                     # walk it with scripted stand-ins, no side effects
osf status                            # what happened, from the state DB
osf report 1                          # the full run report (incl. usage & cost, human attention, change restraint)
osf track                             # agent tracking: runs, timelines, scorecard
osf board                             # local web board (http://127.0.0.1:8765)
osf memory list                       # episodic memories from finished runs
osf draft "fix the login redirect"    # the build model drafts a spec for editing
osf fixture record behavior.json --command "python app.py" --inputs inputs.json
```

**Choosing models — a zero-cost first run.** The cheapest way to
try the factory on a real model is Google's free tier:
`gemini-4-hydrogen` (provider `gemini`, key in `GEMINI_API_KEY`)
runs the build stage at no cost while you learn the pipeline, and
its prices are built in, so run reports and eval scorecards price
completely from the first run. Two honest warnings: Hydrogen's
thinking level defaults to `high` and thinking tokens bill at the
output rate, so set the level explicitly rather than inheriting
the expensive default; and free-tier content may be used to
improve Google's products, so keep private code on a paid tier or
a local model. When you move past the trial: `gemini-4-neon` is
the recommended build-stage tier for coding-agent work,
`gemini-4-carbon` only for the hardest long-horizon items, and
`gemini-3.5-flash-lite` stays the cheap critic/judge tier — a
different family from your builder, as the factory requires.
(`gemini-3.8-flash` is on introductory pricing through
2026-12-31, doubling 2027-01-01; the built-in price table
records that date.) Other free tiers work too — Groq,
OpenRouter `:free` models, and SambaNova are provider kinds
with endpoints, key variables, and $0 pricing built in; see
[docs/FREE-PROVIDERS.md](docs/FREE-PROVIDERS.md) for the ranked
comparison, allowances, and the privacy/terms warnings.

No API keys handy? Run the offline demos — they drive the full
pipeline with scripted models and harnesses. `run_demo.py` shows a
real fix **kept** and a cosmetic fix **rejected** by the revert test;
`run_demo_v2.py` shows parallel waves, escalation, intake, and
post-keep verification; `run_demo_v3.py` shows the tracking stream,
a memory brief citing past runs, a rule proposal drafted from a
recurring failure, and a board decision honored on resume;
`run_demo_v4.py` shows dependencies, a budget stop, the PR stage,
notifications, behavior fixtures, and a dry run. Or point
`osf run --dry-run` at your own config: the whole pipeline walks
with scripted stand-ins and leaves nothing behind but DB rows
marked `dry_run`.

```bash
python examples/run_demo.py
python examples/run_demo_v2.py
python examples/run_demo_v3.py
```

## How a run flows

```
spec.md ──► intake ──► git worktree ──► design.md (when required)
                                              │
                        build (harness, attempt N) ──► escalate model
                              │                          after N failures
                        acceptance check ◄────┘  (factory-run, counted)
                              │ pass
                        revert test — fix out, tests must FAIL
                              │ proven
                        measure — must not be worse than baseline
                              │
                        critic — different model family,
                        blocking findings stop the pipeline
                              │
                        verdict: kept (committed on osf/<item>-<run>)
                                 or rejected / failed / stopped /
                                 needs-human — all recorded in SQLite
                              │ kept
                        post-keep verification — measure again;
                        a regression files a follow-up draft item
```

Items declare the files they touch; the scheduler groups items into
conflict-free waves, and items inside a wave now execute **in
parallel** (bounded by `limits.max_workers`, one worktree and one
state-DB connection per item). Overlapping items never share a wave,
so they never run at the same time.

Every stage transition above also lands in the tracking stream and,
at the end, in the memory layer — the two sections below.

```mermaid
flowchart LR
    A["Intake<br/>(signals → draft items)"] --> B{"Spec gate<br/>3 required sections"}
    B -->|no spec, no build| X["Rejected at the gate"]
    B --> C["Design<br/>(when required)"]
    C --> D["Build<br/>any harness, any model"]
    D --> E["Honest checks<br/>counted · canary-proven"]
    E --> F["Revert test<br/>tests must fail without the fix"]
    F --> G["Measure<br/>must not get worse"]
    G --> H["Critic<br/>different model family"]
    H -->|kept| I["Keep: branch<br/>+ optional draft PR"]
    H -->|blocking| Y["Rejected"]
    I --> J["Post-keep verification<br/>regression → follow-up item"]
    subgraph Around["Around every run"]
        T["Tracking<br/>osf track"] -.-> D
        M["Memory brief in ·<br/>memory record out"] -.-> D
        Bd["Board<br/>osf board · human decisions"] -.-> D
    end
```

## How it compares

From the gap matrix in [docs/LANDSCAPE.md](docs/LANDSCAPE.md)
(18 open-source projects surveyed 2026-11-29; counts are
yes / partial / no across the 18):

| Practice | OpenSoftwareFactory | Best of the other 18 |
|---|---|---|
| Revert test (tests must fail without the fix) | **Yes — a verdict gate** | None (0 yes · 2 partial · 16 no) |
| Honest checks (checked-counts, fail-on-zero, canaries) | **Yes** | None in full (1 counts-only partial) |
| Cross-family critic, enforced as an invariant | **Yes — config refuses same-family** | None enforced (1 offers cross-family review) |
| Human-only boundary list | **Yes** | 1 of 18 |
| Spec gate (no spec → no build) | **Yes** | 2 of 18 require specs |
| Agent harnesses | 9 adapters | 6 of 18 support more than one |
| Models | Any (4 native adapters + any OpenAI-compatible endpoint) | 12 of 18 are model-agnostic |

The point is not that the other projects are weak — several are
far larger and do things this factory doesn't (container
sandboxes, hosted UIs, benchmark suites; see the retrospective's
deferred list). The point is that the four practices in the first
rows, which the Cowork team credits for trustworthy unattended
work, were absent from the field — so they are the core here.

## Tracking, board, and memory

Three layers sit on the same state database:

**Tracking** (`osf track`) — the run's black-box recorder. Each
event names the agent that acted (harness, model, family), so a
run driven by three different models reads as three agents' work,
not one blur. A heartbeat older than `tracking.stale_after_seconds`
(default 120) marks a still-open run **stale**: presumed dead,
eligible for `osf resume`. `osf track <run-id>` prints the run's
timeline, `--export json` dumps it for other tools, and
`--scorecard` aggregates per agent — including *revert-test kills*,
the count of an agent's changes rejected because their tests passed
without the fix. The stream also carries **factory problems**: when
the factory itself misbehaves mid-run (a design-stage failure, a
crash before the pipeline could record it), the run records a
structured `factory_problem` event — category, summary, detail —
attributed to the host, never to an agent, and never part of the
verdict. Board cards count them, so a run that struggled with its
own tooling is visibly different from a run whose change failed.

**Board** (`osf board`) — the same facts as a web page. Columns are
the pipeline states; cards carry the item, its agent badges,
attempt count, last-event age, and cost-or-unknown. Runs open into
a timeline page. Items waiting on a human sit in **Needs Human**
with Approve / Reject buttons: the click records a decision row
(`who=human-via-board`, timestamp, run id) — the board itself
changes nothing else, and the next `osf run` / `osf resume` is what
acts on it (approve → the item runs with its human-only step
approved; reject → the item closes as `rejected-by-human`). The
server is stdlib-only, binds 127.0.0.1, and has **no
authentication**: run it on your own machine, never exposed.

**Memory** (`osf memory`) — the factory's episodic memory. A run
that finishes writes what happened: where it worked, which agent,
the verdict, the failure signatures it hit, what the critic blocked
on, the measure before and after. The next run over the same ground
gets a *memory brief* — the most relevant records, ranked by shared
touch-areas, then shared spec keywords, then failure signatures
this item has hit before — capped at `memory.brief_max_chars` and
injected into the builder's and the critic's context as evidence,
not instructions. Memories follow four hygiene rules: one record
per run, corrected in place (never duplicated) when it is wrong;
every record carries its provenance — `first-hand` when derived
from the run's own recorded facts; a brief relayed into a later
run is evidence there, never written back as that run's memory;
and a single run's failure is a decision, not a preference — it
stays episodic until it repeats past the proposal threshold. The run records exactly which memory ids it was
shown, so a brief's influence is auditable after the fact. And when
one failure signature keeps recurring (`memory.proposal_threshold`,
default 3 runs), the factory writes a draft rule under
`rules/proposals/` with the run ids as evidence. Promoting it into
`rules/` is a human's edit, never the factory's. Housekeeping is
`osf memory consolidate` (`--json`, `--threshold`, `--stale-days`):
a read-only report of exact-duplicate records (normalized, never
fuzzy — near-duplicates are history), failure signatures at the
proposal threshold with no draft proposal yet, and stale records
older than the limit that a newer memory for the same item has
superseded (a sole old record is the item's only history and is
never flagged). It edits, archives, and deletes nothing, and
reports `nothing_pending` when there is nothing for a human to
look at, so it is cheap to run on a schedule.

## Evals: proving the factory itself

Everything above proves *one change*. The eval layer (v0.5) proves
*the factory*: whether a new model, a new harness, a rules edit, or
a factory upgrade made its output better or worse — the question
per-change checks cannot answer, because every individual change
can pass while the overall keep rate quietly drops.

A **golden suite** is a directory of cases (five ship in
[`evals/starter/`](evals/starter/)): each is a tiny generated repo,
a normal spec, the outcome a correct factory must produce (`keep`,
`reject-revert`, `reject-checks`, `human-stop`), optional expected
files / a verification command for keeps, and a `hard` flag for
cases that must never regress. `osf eval run` drives every case
through the real pipeline, k times, and scores what happened:

```
$ osf eval run --suite evals/starter --k 2

eval run 1 — suite 'starter' (k=2, fingerprint 94f4c719932478ae)

false keeps: none
false rejects: none

resolved: 10/10 reps (100%)
pass^2: 100% (5/5 cases resolved on every rep)
worst case score: 100% (broken-acceptance: 2/2 reps (+4 tied))
revert-kill precision: 100% (2/2 reject-revert reps matched)
rates: numerator/denominator shown with each rate; a rate over few reps or cases moves in large steps — read the counts first
tokens: 1396 (unknown total; cost per resolved: unknown)
mean attempts: 1.2 · mean duration: 0.8s

  case                       hard  expected       score  outcomes
  broken-acceptance                reject-checks   100% (2/2)  reject-checks, reject-checks
  bugfix-keep                yes   keep            100% (2/2)  keep, keep
  cosmetic-revert-kill       yes   reject-revert   100% (2/2)  reject-revert, reject-revert
  human-only-stop            yes   human-stop      100% (2/2)  human-stop, human-stop
  multi-file-feature               keep            100% (2/2)  keep, keep

Note: these scores were produced with scripted providers. They measure
the pipeline's discipline — the spec gate, the honest checks, the
revert test, the critic wiring — not any real model's skill.
```

**False keeps and false rejects sit at the top of every
scorecard**, before any average: a false keep — the factory kept a
change the suite says it must not — is the worst outcome a factory
can produce, and it never hides inside a mean. Cost is reported
per resolved case, in tokens always and in money only when every
model call was priced; otherwise it says "unknown". Every
scorecard carries a **configuration fingerprint** (factory version
+ each case's models, harness, and rules hash); comparisons warn
when fingerprints differ, because scores from different
configurations are different measurements, not a trend. Every
scorecard also **labels its claims**: each claim — verdicts,
kept-change properties, token totals, money cost — states its
basis (`read-from-source` or `inferred`) and its status
(`complete` or `partial`). A claim whose evidence is incomplete —
an unpriced rep, a keep whose properties were never verified — is
rendered PARTIAL, never as a settled result.

**An experiment returns on a review date.** When a suite is
measuring a change you are trying — a new model, a rules edit —
declare it in `suite.yaml`, with what varies, the measure it will
be judged by, and the date it comes back for a decision:

```yaml
experiment:
  varies: critic model A vs B
  measure: resolved rate and false keeps
  review_date: 2027-01-15
  # decision: keep        # or extend (with a moved review_date), or stop
```

When the date arrives, the record must carry a `keep`, `extend`,
or `stop` decision. A review that is due or overdue with no
resolving decision is flagged before `osf eval run` spends
anything and named at the top of every scorecard the suite
produces, beside the false keeps — an experiment never continues
silently past the date set for judging it. (`extend` only counts
with a moved review date; saying the word while leaving the old
date in place still flags.)

**The gate** decides whether a changed configuration may replace
the baseline, using the keep/revert rule from Microsoft's
document-quality loop, exactly as stated there. A candidate passes
only if (1) it wins more case comparisons than it loses, (2) the
weakest decile of case scores does not get worse, and (3) no
`hard` case regresses and no new false keep appears:

```
$ osf eval baseline --suite starter     # after a good run
$ osf eval run --suite evals/starter    # after changing something
$ osf eval compare --suite starter
$ osf eval gate --suite starter         # exit 1 = the change is reverted
```

And the two projects connect: `osf eval export` writes a run's
traces in [OpenAgentEval](https://github.com/Sangeeth-Talluri/open-agent-eval)'s
import format (tracking stream → spans, `final_state.outcome` as
the graded fact), so an independent evaluator re-grades the
factory:

```
$ osf eval export --suite starter --out oae-export/
$ oae replay --traces oae-export/traces.jsonl --dataset oae-export/dataset.jsonl \
      --evaluators final_state_match,max_steps,loop_detection --out oae-report/
resolved: 100% (10/10 runs, 5 tasks)
```

The starter suite runs on scripted providers, so its scores
measure the pipeline's discipline, not a model's skill — point a
case's `factory.yaml` at real models to measure those. The full
demo, including a gate failure caused by a builder that learned to
game the revert test, is in [docs/DEMO.md](docs/DEMO.md) and
runnable as `python examples/run_demo_v5.py`.

## Dependencies, budgets, PRs, notifications, fixtures

v0.4 came out of a written retrospective
([docs/RETROSPECTIVE.md](docs/RETROSPECTIVE.md)) — every gap it
found is marked covered, deferred with a reason, or not-applicable
with a reason. What it built:

**Work-item dependencies** — a spec may declare `depends_on: [ids]`.
The wave scheduler never starts an item before its dependencies
are **kept**; a dependency cycle is refused with the members
named. An item whose dependency ends rejected/failed/stopped is
recorded as *failed — dependency not kept*, a run with a verdict,
never a silent skip.

**Budgets** — `budgets.max_tokens_per_run` /
`max_cost_usd_per_run` in factory.yaml (or `budget_tokens` /
`budget_cost_usd` in a spec) cap what one run may spend. Exceeding
a ceiling stops the run with the reason recorded. A cost ceiling
applies only when every model call in the run is priced — unknown
cost never trips a budget, and is never invented to satisfy one.

**PR stage** — with `pr.enabled: true`, a keep verdict opens a
pull request for the kept branch via `gh` (draft by default). The
factory **never merges** — merging stays human-only — and a PR
failure is recorded as a run event, never a verdict change.

**Notifications** — a `notify:` hook (a command that receives the
event JSON on stdin, and/or a webhook URL) fires on run-finished
and needs-human. Best-effort by design: a failed notification is
recorded, never fatal.

**Behavior fixtures** (`osf fixture`) — the migration practice:
record a command's behavior over declared inputs as a golden file
(`osf fixture record`), then replay it against a refactor or port
(`osf fixture check`). Replaying zero cases fails; the file carries
a SHA-256 so hand-edits are detected, not silently absorbed; cases
where the new code may legitimately differ go on a **known-gaps
list that can only shrink** (`osf fixture gap` / `baseline`). A
spec can declare `fixture: <path>` and the pipeline replays it as
a gate after acceptance.

**Agent-file audit** — `osf audit-files [path]` is the periodic
doctor's visit for agent context files (`CLAUDE.md`, `AGENTS.md`,
`.claude/CLAUDE.md`, `.cursorrules`, `GEMINI.md`). They are read
every session, so they bloat and go stale; the audit flags files
over ~200 lines (with the approximate token cost), style rules a
linter already enforces, generic advice a model follows anyway,
duplicated lines (within a file or across files), and long
procedures copied inline — each with advice on where that content
belongs instead (linter config, an on-demand skill or doc, a test /
hook / permission for rules that must always hold). A lean file
keeps only what a model cannot infer: expensive commands,
generated files, boundaries, safety rules, unusual conventions.
Advisory only — it never edits, always exits 0, and says to archive
before deleting. The same command also audits executable agent
config as code: `.claude/settings.json` (+ `.local`),
`.gemini/settings.json`, `.vscode/tasks.json`, `.cursor/rules/*`,
and large files under `.github/` are flagged `config-as-code` —
hooks, MCP servers, run-on-open tasks, always-apply rules, and
script invocations named, invalid JSON reported instead of
crashing. Review that config like a CI workflow, stop-and-ask
before opening an unfamiliar repo in an agent, and judge how new a
file is by push times, not commit dates (commit dates can be
backdated).

**Pre-open quarantine audit** — `osf audit-repo [path] [--json]`
reviews an unfamiliar repo *before* an agent or editor opens it,
because opening is already an execution decision. It flags editor
tasks that run on folder open, agent hooks (high when a hook pipes
downloaded content into a shell), tool-server configs launched
through a package runner without a pinned version or carrying
embedded credentials, broad permission allowlists, skill files
(`SKILL.md`) that instruct install-time script execution,
committed secret shapes, and — when two or more carrier kinds
(skill files, memory/instruction files, tool-server configs) are
present together — one medium joint-review finding listing the
combination by path and count only, since components that look
safe alone can chain unsafely — env files with values, private key
material, literal credential assignments in config — reported by
file and key name only, never by value. Strictly read-only: no
network, nothing executed, bounded file count/depth/read size,
vendor and VCS directories skipped, symlinks out of the root not
followed. Findings are grouped high/medium/low with a verdict
line; any high finding exits 1 (quarantine until reviewed). The
checks are pattern-based and coverage is not exhaustive — a clean
report means none of the audited shapes were found, not that the
repo is safe.


**Blind check design** — `osf blind-checks <spec.md> [--json]`
designs the verification plan from the spec contract alone:
the acceptance command, each criterion and the proof it names,
the canary, and the must-not-get-worse measure. Checks designed
after reading the candidate change tend to test the change's
own assumptions; designed from the spec, they stay aimed at
what was promised. There is no way to hand it the change —
`--diff`/`--patch` flags are refused without the named file
being read, and a diff passed as the spec is refused too. The
plan records its provenance ("designed from spec only, diff
not seen") with a SHA-256 digest of the canonical contract, so
a later reader can tell which spec version the checks were
designed against, and flags every claim no mechanical check
covers: `flow:`/`manual:` criteria awaiting human proof,
bullet claims in "How we will know it works" that no declared
criterion maps to (the generic acceptance command does not
count as covering a specific claim), and specs that declare no
criteria at all. Secret-shaped values in spec text or commands
are redacted from the plan. Read-only and advisory — it runs
nothing and changes no gate; exit 1 means coverage has gaps,
0 means every claim maps to a mechanical check. Prose-claim
matching is token overlap, so a heavily paraphrased claim is
flagged for a human to map rather than silently counted as
covered.

**Static spec-bundle validation** — `osf validate --specs [dir]
[--json]` checks the whole `specs/` directory as a bundle before
anything runs (default dir: `specs/` beside `factory.yaml`). Every
spec file parses through the same spec gate `osf add` uses —
required sections, front-matter bounds, criteria proof naming
(`test:`/`cmd:`/`flow:`/`manual:`), and a regression/bugfix
criterion naming no failing-first (red-on-base) evidence —
oversized front matter is
flagged by size against the loader cap, duplicate item ids are
refused with every declaring file named, each `depends_on` must
resolve inside the bundle or against items already registered in
the state DB (read read-only — validation never creates or
migrates the database), and a dependency cycle is named as a
cycle instead of surfacing mid-run. Problems are reported per
file, all at once; exit 2 on any problem, 0 when clean. Static
means static: acceptance commands and criterion proofs are read
as text, never run, and no model is called — so it is safe as a
CI gate on a specs directory. The `EXAMPLE.md` template `osf
init` scaffolds is skipped and named as skipped; unfinished
intake drafts are not skipped, they are reported until completed.
A clean bundle proves shape and cross-references only — not that
any spec is a good idea or its acceptance command passes.

**First-run help** — `osf doctor` reports git/gh/harness presence,
per-stage key configuration, and DB writability before you learn
by failing; `osf draft "<description>"` has the build model draft
a spec for editing (the spec gate still judges it); `osf init`
scaffolds a `specs/EXAMPLE.md` template whose missing fields make
`osf add`'s refusal itself the tutorial; a spec can also declare a
`canary` command — proof, per item, that its check can fail.

## Configuration

One file, `factory.yaml` — models per stage (with families), harness
choice, limits, timeouts, design/escalation/post-keep stages, prices,
intake rules, the ratchet, the human-only list, and paths. See
[examples/factory.yaml](examples/factory.yaml) for a commented copy.

```bash
osf validate    # schema-check factory.yaml (also runs on every load); --specs [dir] adds static spec-bundle validation
osf doctor      # environment check: git, gh, harness, keys, state DB
osf harnesses   # which harnesses are available on this machine
osf models      # configured stage models + families
osf ratchet     # check-exception count vs the (only-down) baseline
osf track       # recent runs + scorecard (--agent, --export json)
osf board       # local web board over the state DB
osf memory      # list / search / show / digest / consolidate the memories
osf draft       # draft a spec from a plain description
osf fixture     # behavior fixtures: record / check / gap / ungap / baseline
osf audit-files # context-file bloat/leakage + config-as-code audit, advisory
osf audit-repo  # pre-open quarantine audit; read-only, exit 1 on any high finding
osf blind-checks # check plan from the spec contract only; read-only, exit 1 on uncovered criteria
```

Exit codes: **0** ok/kept · **1** non-kept verdict, failed gate, or
usage error · **2** spec/config error (no work started) · **3**
harness, model, or intake source unavailable.

## What's real, and what isn't (yet)

- The pipeline, spec gate, design stage, honest checks, revert test,
  cross-family critic enforcement (before and after escalation),
  escalation, circuit breaker, parallel waves, post-keep
  verification, deterministic intake, the ratchet gate, cost
  accounting, SQLite state, config validation, all nine harness
  adapters, the tracking / board / memory layers, and the v0.4
  additions (dependencies, budgets, PR stage, notifications,
  behavior fixtures, doctor, draft, dry-run) are implemented
  and tested (550 tests, including end-to-end
  kept/rejected runs and a proven-parallel wave).
- The eval layer is verified end-to-end on scripted providers:
  the starter suite resolves 5/5 cases (10/10 reps at k=2), the
  demo (`examples/run_demo_v5.py`) produces a real false keep and
  a real gate failure from a builder that games the revert test,
  and the OpenAgentEval export is graded by that project's own
  CLI and importer in integration tests. No eval run against a
  real model has been done in this environment (no keys exist
  here) — scripted scores measure the pipeline's discipline, and
  every scripted scorecard says so in plain words.
- The PR stage is verified against a **fake `gh`** (a script on
  PATH) and an injected runner — no real GitHub PR has been opened
  by this code in testing, because this environment has no GitHub
  write need. The command it runs is the real `gh pr create`; the
  first real use should be watched once.
- Notifications are verified against a local file sink and a local
  HTTP sink on 127.0.0.1 — not against a real external webhook.
- Behavior fixtures compare stdout + exit code exactly; timing,
  ordering across parallel outputs, and environment-dependent
  output are the fixture author's problem to normalize in the
  behavior command, the same caveat the article's team hit with
  event ordering.
- The board is a local operations view, not a hosted product: no
  authentication, no TLS, one machine. Its decision buttons are a
  convenience for the same person who could run `osf resume` — the
  decision is recorded in the DB either way, and the runner, not
  the board, is what honors it.
- Memory ranking is lexical — shared areas, shared keywords, shared
  failure signatures — not embeddings or semantic search. It is
  transparent and auditable (the run records the ids it was shown),
  and it will miss paraphrases a vector search would catch.
  Memory failure signatures are coarser than the circuit breaker's
  (check name + recorded reason; check output is not persisted, so
  there is no output digest to match on).
- The built-in harness drives models through a deliberately simple
  JSON action protocol (read / write / run / done). It works with any
  provider, but a native agent CLI (Claude Code, Codex) will usually
  be a stronger builder on real codebases.
- The critic reads the diff plus changed files and returns JSON
  findings. It is one pass, not the multi-pass specialist review
  (call-graph, operational, behavior-diff) that larger factories run.
  When review scrutiny requires more seats than the one critic,
  coverage is labelled degraded rather than claimed complete —
  the extra seats are derived and recorded, not seated for you.
- "Kept" means committed on an `osf/<item>-<run>` branch in your
  repo. Since v0.4 the factory can also open a (draft) PR for that
  branch when you enable it — but merging stays with you: merging
  is a human decision here by design, and no code path in this
  project merges. Post-keep verification re-runs the
  item's measure locally; watching a production signal after merge
  (Cowork's factory does this) is not built.
- Escalation swaps the model only for the built-in loop harness;
  CLI harnesses bring their own model, so the factory records the
  escalation as skipped for them rather than pretending.
- No LLM keys are bundled or needed for the test suite or demos —
  both run fully offline on scripted providers and fake CLI binaries.
  Real runs need your own provider keys in environment variables.
  The Gemini/Azure adapters and the gemini-cli/copilot-cli/openhands
  harness adapters are verified against mock transports and fake
  binaries, not live services.

## The stack

Three small, single-purpose tools that fit together:

- **[OpenAgentEval](https://github.com/Sangeeth-Talluri/open-agent-eval)** — evaluate agents: score agent traces with deterministic evaluators and calibrated LLM judges.
- **[OpenScrapeAgent](https://github.com/Sangeeth-Talluri/open-scrape-agent)** — gather data: fetch and extract web content with an agent, including social sources.
- **OpenSoftwareFactory** (this repo) — build software: turn specs into verified, reviewed code changes.

Evaluate the agent, gather the data, build the software — each
tool is usable alone; together they cover the loop. Since v0.5 the
first and third are wired together: the factory's eval layer
exports its run traces in OpenAgentEval's import format, so the
evaluator independently re-grades what the factory produced (see
"Evals: proving the factory itself" above).

## Docs

- [docs/LANDSCAPE.md](docs/LANDSCAPE.md) — 18 OSS projects reviewed
  (verified stars/license/activity) + the gap matrix
- [docs/FREE-PROVIDERS.md](docs/FREE-PROVIDERS.md) — free-tier
  model providers ranked (Groq, OpenRouter, SambaNova, …):
  allowances, card requirements, privacy/training and
  commercial terms, working `factory.yaml` examples, setup
- [docs/GUARDRAILS.md](docs/GUARDRAILS.md) — the never-unhobble
  list: what a simplification pass must never strip without a
  human's sign-off
- [docs/BACKLOG.md](docs/BACKLOG.md) — tracked ideas not yet
  built, each with the gate that would justify building it
- [docs/DESIGN.md](docs/DESIGN.md) — architecture, and how each
  practice maps to a feature
- [docs/RETROSPECTIVE.md](docs/RETROSPECTIVE.md) — the v0.4 audit:
  every gap found, with its disposition
- [docs/DEMO.md](docs/DEMO.md) — test results, coverage, and the
  end-to-end demos, with real output
- [docs/LAUNCH.md](docs/LAUNCH.md) — launch posts
- [examples/](examples/) — worked configurations (local, cloud,
  revert-proof bugfix, fixture-guarded refactor, budgeted batch),
  an example `factory.yaml`, specs, rules, and the runnable demos

## License

MIT — see [LICENSE](LICENSE).
