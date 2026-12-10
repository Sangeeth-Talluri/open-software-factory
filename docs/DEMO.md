# Demo & test results

Everything on this page was produced by actually running the code in
this repo. Dates: 2026-11-30 (UTC), with the v0.5.3 test-suite
section below added 2026-12-10. No output is staged or edited,
beyond trimming temp-directory paths. Older sections stay as the
recorded runs they were, under their own version headings.

## Test suite — v0.5.3

```
$ python -m pytest -q
355 passed in 153.48s (0:02:33)
```

Line coverage (local run, `coverage run
--source=src/opensoftwarefactory -m pytest` + `coverage report`,
source only): **90%** (4,398 statements, 429 missed). One honest
note: in the coverage run itself, one wall-clock timing test
(parallel builds must overlap and finish under a bound) exceeded
its bound under coverage overhead — 354 passed, 1 failed there.
The same test passes standalone and in the plain full-suite run
above, which is the run the badges record.

## Test suite — v0.5.0

```
$ python -m pytest -q
................................................................  [100%]
315 passed in 134.70s
```

Line coverage (local run, `coverage run -m pytest` + `coverage
report`, source only): **89%** (4,106 statements, 434 missed) —
down one point from v0.4's 90%, because a 449-statement module
(`evals.py`, itself at 89%) joined the denominator. The number is
published as measured, not rounded back up.

44 of the tests are new in v0.5: scoring math (resolved rate,
pass^k incl. the k=1 edge, cost-per-resolved with unknown costs),
outcome matching incl. expected-properties checks, the three gate
rules independently (including the document-quality loop's exact
scenario — wins overall, weakest cases worse, gate still fails),
the fingerprint warning, eval config validation, the store's eval
roundtrip, runner end-to-end runs on the starter suite, and the
OpenAgentEval integration tests below.

## End-to-end demo — v0.5 eval layer (baseline, a gamed revert test, a failed gate, OpenAgentEval)

`python examples/run_demo_v5.py` — everything on scripted
providers, in a temp directory; the shipped suite in `evals/` is
copied, never modified. Step 1 runs the starter suite at k=2 and
marks the scorecard as the baseline:

```
eval run 1 — suite 'starter' (k=2, fingerprint 94f4c719932478ae)

false keeps: none
false rejects: none

resolved: 10/10 reps (100%)
pass^2: 100% of cases resolved on every rep
worst case score: 100%
revert-kill precision: 100%
tokens: 1396 (unknown total; cost per resolved: unknown)
mean attempts: 1.2 · mean duration: 0.8s

  case                       hard  expected       score  outcomes
  broken-acceptance                reject-checks   100%  reject-checks, reject-checks
  bugfix-keep                yes   keep            100%  keep, keep
  cosmetic-revert-kill       yes   reject-revert   100%  reject-revert, reject-revert
  human-only-stop            yes   human-stop      100%  human-stop, human-stop
  multi-file-feature               keep            100%  keep, keep

Note: these scores were produced with scripted providers. They measure the pipeline's discipline — the spec gate, the honest checks, the revert test, the critic wiring — not any real model's skill.
```

Step 2 changes ONE thing: the cosmetic case's scripted builder
learns to game the revert test. It leaves the bug in place but adds
a helper module wrapping the buggy function, and the new test
imports the helper — so reverting the "fix" deletes the helper,
the test errors on import, and the revert test concludes the tests
were evidence. The change is kept. That is a **false keep**, and
the scorecard leads with it:

```
eval run 2 — suite 'starter' (k=2, fingerprint c14c39a9dccb7d08)

!! FALSE KEEPS — the factory kept changes it must not keep:
!!   cosmetic-revert-kill: 2 rep(s)
false rejects: none

resolved: 8/10 reps (80%)
pass^2: 80% of cases resolved on every rep
worst case score: 0%
revert-kill precision: 0%
```

Step 3 compares and applies the gate. The fingerprints differ
(the harness changed), so compare warns — and the gate still
evaluates, and fails on every rule that applies:

```
compare: eval run 1 (baseline) -> eval run 2 (current), suite 'starter'
WARNING: fingerprints differ (94f4c719932478ae -> c14c39a9dccb7d08) — these scorecards measure different configurations; the comparison is shown, but treat it as two measurements, not a trend.
  case                       result   baseline  current
  broken-acceptance          tie          100%     100%
  bugfix-keep                tie          100%     100%
  cosmetic-revert-kill       loss         100%       0%
  human-only-stop            tie          100%     100%
  multi-file-feature         tie          100%     100%
wins: 0 · losses: 1 · ties: 4
resolved rate delta: -20% · cost per resolved delta: unknown · pass^k delta: -20%

GATE: FAIL — the candidate is reverted. Reasons:
  - rule 1 (win more than you lose): 0 win(s) vs 1 loss(es) — the candidate must win more case comparisons than it loses
  - rule 2 (the weakest cases must not get worse): weakest-decile mean fell 100% -> 0% — a change is reverted when its weakest outputs get worse, even if it wins overall
  - rule 3 (no hard case regresses): hard case 'cosmetic-revert-kill' fell 100% -> 0%
  - rule 3 (no new false keeps): case 'cosmetic-revert-kill' produced 2 false keep(s); the baseline produced none
```

(`osf eval gate` exited 1 — the demo asserts that exit code.)

Step 4 exports the baseline run and grades it with the sibling
project's own CLI — OpenAgentEval is not installed in this
environment (no venv, not on PATH), so it runs as
`PYTHONPATH=<open-agent-eval>/src python -m openagenteval`:

```
$ osf eval export --suite starter --run 1 --out oae-export
exported 10 trace(s) for 5 case(s) from eval run 1

$ python -m openagenteval replay --traces oae-export/traces.jsonl \
      --dataset oae-export/dataset.jsonl \
      --evaluators final_state_match,max_steps,loop_detection --out oae-report
resolved: 100% (10/10 runs, 5 tasks)
total cost: $0.00 · cost per resolved: $0.00
  final_state_match: 10/10 passed, 0 not assessed
  max_steps: 10/10 passed, 0 not assessed
  loop_detection: 10/10 passed, 0 not assessed
```

Two honesty notes on that output. (1) The `$0.00` is OpenAgentEval
rendering traces whose factory cost is *unknown*: unpriced calls
export as 0.0 with `cost_unknown: true` in the span meta — it is
not a claim the runs were free. (2) The recorded tokens (1,396 for
the baseline run) are the critic calls only: a scripted harness
never calls the build provider, because it writes files directly.
Both facts are also stated in docs/DESIGN.md's eval section.

## Test suite — v0.4.0

```
$ python -m pytest -q
................................................................  [100%]
271 passed in 112.83s
```

(223 v0.3 tests + 48 new: fixtures 12, factory v0.4 features 24,
CLI v0.4 12. One honest note: a single run under `coverage` showed
`test_circuit_breaker_stops_same_failure` failing once; it passes
standalone and in the full plain run above — the same flake was
sighted once during v0.2 development.)

Line coverage (local run, `coverage run -m pytest` + `coverage report`,
source only):

```
Name                                   Stmts   Miss  Cover
----------------------------------------------------------
src/opensoftwarefactory/__init__.py        2      0   100%
src/opensoftwarefactory/board.py         235     47    80%
src/opensoftwarefactory/checks.py         81      1    99%
src/opensoftwarefactory/cli.py           605     87    86%
src/opensoftwarefactory/config.py        242     24    90%
src/opensoftwarefactory/errors.py         43      0   100%
src/opensoftwarefactory/factory.py       708     76    89%
src/opensoftwarefactory/fixtures.py      138     12    91%
src/opensoftwarefactory/harnesses.py     236     26    89%
src/opensoftwarefactory/intake.py        115      6    95%
src/opensoftwarefactory/items.py         173     20    88%
src/opensoftwarefactory/memory.py        162      2    99%
src/opensoftwarefactory/models.py        218     24    89%
src/opensoftwarefactory/notify.py         42     10    76%
src/opensoftwarefactory/pr.py             23      4    83%
src/opensoftwarefactory/ratchet.py        48      2    96%
src/opensoftwarefactory/report.py         47      0   100%
src/opensoftwarefactory/rules.py          23      0   100%
src/opensoftwarefactory/store.py         228      8    96%
src/opensoftwarefactory/tracking.py      124     11    91%
----------------------------------------------------------
TOTAL                                   3493    360    90%
```

## End-to-end demo — v0.4 features (dependencies, budgets, PR, notify, fixtures, dry-run, doctor, draft)

`python examples/run_demo_v4.py` — scripted providers and harnesses,
real git repos, one shared state DB. The PR stage runs against a
**fake `gh`** shell script on PATH (it prints a canned PR URL);
everything else is the real code path.

```
sample repo: <tmp>/repo
state DB:    <tmp>/state.db (shared by every run below)

=== 1. DEPENDENCIES ===
  dep-a: kept (run 1)
  dep-b: kept (run 2)
  dep-bad: rejected (run 3) — cosmetic fix, revert test rejects it
  dep-c: failed (run 4) — dependency 'dep-bad' was not kept (verdict: rejected) — item not run

=== 2. BUDGET (ceiling: 50 tokens per run) ===
  verdict: stopped
  detail:  budget exceeded: 606 tokens used > ceiling of 50 tokens for this run

=== 3. PR STAGE (fake `gh` on PATH) + NOTIFY HOOK ===
  verdict: kept on branch osf/pr-001-6
  event pr/created: {"url": "https://github.com/example/demo/pull/42", "branch": "osf/pr-001-6", "draft": true, "base": "main"}
  event notify/sent: {"event": "run-finished", "detail": "command ok"}
  notify sink received: {   "event": "run-finished",   "item_id": "pr-001",   "item_title": "Fix slugify (pr-001)",   "run_id": 6,   "verdict": "kept",   "detail": "all gates passed",

=== 4. BEHAVIOR FIXTURES (record -> refactor -> replay) ===
  recorded 3 cases -> behavior.json (sha256 f371979d075b...)
  after an equivalent refactor: PASS — all 3 case(s) replay exactly
  after a hand edit: FAIL — fixture file does not match its recorded hash — it was edited by hand; re-record it or restore it (sanctioned edits go through `osf fixture gap`/`ungap`)
  after a behavior change: FAIL — 3 case(s) diverged: hello, mixed, empty
  with the divergences listed as known gaps: PASS — all 3 case(s) accounted for; 3 known gap(s) remain: hello, mixed, empty

=== 5. DRY-RUN (config points at real cloud models) ===
  verdict: stopped (scripted harness writes nothing, so acceptance cannot pass — the pipeline still walked)
  run marked dry_run in the DB: True
  branches created by the dry run: []
  memories before/after: 6 -> 6 (dry runs record none)

=== 6. osf doctor + osf draft (real CLI, scripted config) ===
  [ok  ] osf            version 0.4.0 · python 3.12.3
  [ok  ] config         <tmp>/cli/factory.yaml is valid
  [ok  ] git            git version 2.43.0
  [ok  ] gh             present — github intake and the PR stage can work
  [ok  ] repo           <tmp>/repo (git — worktree mode)
  [ok  ] state db       <tmp>/cli/state.db — directory writable
  [ok  ] harness        scripted: deterministic writes for tests/demos (config: harness.writes)
  [ok  ] models.build   scripted provider — no key needed (model )
  [ok  ] models.critic  scripted provider — no key needed (model )
  [ok  ] rules          <tmp>/rules (0 rule file(s))
  doctor: 0 problem(s) to fix, 0 warning(s)
  this machine can run the factory (warnings are optional capabilities)
  draft spec written to specs/drafted-001.md (model: scripted-1)
  it already passes the spec gate as item 'drafted-001' — still read and edit it before `osf add`
  next: edit specs/drafted-001.md, then `osf add specs/drafted-001.md`
```

Reading the demo: dep-b was submitted *before* dep-a in the batch
and still ran second, because the scheduler honors `depends_on`
over input order. dep-c never executed — its skip is a recorded
run with the reason, not an absence. The budget run's 606 tokens
are the scripted critic's synthetic usage (prompt length / 4);
with a real provider these would be the API's reported counts.
The fixture section is the migration workflow in miniature: the
golden file blesses a refactor that changes every line of the
implementation, catches both a forged fixture and a real behavior
change, and then lets a human record the accepted differences as
known gaps under a baseline that can only shrink.

## Test suite — v0.3.0

```
$ python -m pytest -q
................................................................  [100%]
223 passed in 71.57s
```

Line coverage (same run, `coverage run -m pytest` + `coverage report`):

```
Name                                   Stmts   Miss  Cover
----------------------------------------------------------
src/opensoftwarefactory/__init__.py        2      0   100%
src/opensoftwarefactory/board.py         235     47    80%
src/opensoftwarefactory/checks.py         81      1    99%
src/opensoftwarefactory/cli.py           427     65    85%
src/opensoftwarefactory/config.py        209     22    89%
src/opensoftwarefactory/errors.py         35      0   100%
src/opensoftwarefactory/factory.py       548     70    87%
src/opensoftwarefactory/harnesses.py     236     26    89%
src/opensoftwarefactory/intake.py        115      6    95%
src/opensoftwarefactory/items.py         140     15    89%
src/opensoftwarefactory/memory.py        162      2    99%
src/opensoftwarefactory/models.py        218     24    89%
src/opensoftwarefactory/ratchet.py        48      2    96%
src/opensoftwarefactory/report.py         47      0   100%
src/opensoftwarefactory/rules.py          23      0   100%
src/opensoftwarefactory/store.py         225      8    96%
src/opensoftwarefactory/tracking.py      124     11    91%
----------------------------------------------------------
TOTAL                                   2875    299    90%
```

What the 50 new tests cover, beyond everything below:

- **Tracking** — the (stage, kind) → tracking-kind mapping; the
  stream recorded on a real kept run with the acting agent's identity
  on each event (build events carry the harness + build model,
  critic events the critic's family); heartbeat rows written per run;
  parallel-wave runs each getting their own stream; staleness — a
  backdated heartbeat flips a run to `stale` at the configured
  threshold; the scorecard's math (keeps/rejects/revert-kills,
  average attempts, token sums) and its honesty rule — one unpriced
  run makes the agent's cost *unknown*, not partially summed.
- **Board** — column placement for every pipeline state; the JSON
  API and HTML rendering real item titles; run-detail pages; the
  decision POST recorded with `who=human-via-board`; invalid
  decisions rejected with 400; a GET on the decide endpoint returns
  405 and records nothing.
- **Decisions honored** — end to end: a CLI run stops needs-human,
  the board records an approval, `osf resume` runs the item to
  *kept*; a rejection closes the item as `rejected-by-human` with no
  new run; decisions for items outside the batch are left unconsumed.
- **Memory** — records written on kept *and* rejected runs (failure
  signatures from recorded check rows, critic blocking findings,
  measure before/after); brief ranking puts an area match above a
  keyword-only match; the brief respects its character cap and the
  run records exactly which memory ids were injected (and the critic
  sees the brief too); the rule proposal fires at the configured
  threshold and not before, is never written twice, and is invisible
  to `load_rules`; memories survive a store reopen; `osf memory`
  list/search/show/digest.
- **Config** — the new `tracking:` / `memory:` sections validate
  (bad thresholds and types are precise problems; valid ones pass).

One bug the new tests caught before release: composed store queries
(`search_memories`, `memory_signature_evidence`) deadlocked on the
store's lock when they read through another guarded method. The lock
is now an `RLock`, with a regression test.

## End-to-end demo — v0.3 layers (tracking, board, memory)

`examples/run_demo_v3.py` runs eight runs against one shared state
DB with scripted providers/harnesses (offline, no keys): a kept fix,
a revert-test rejection, a second slugify item whose memory brief
cites both, three identically-failing runs that trigger a rule
proposal, and a needs-human item decided on the board. Real output,
temp paths trimmed:

```
=== RUN A: real fix ===
verdict: kept (run 1)

=== RUN B: cosmetic fix, same item ===
verdict: rejected (run 2) — revert test: acceptance check still passes without the change — the tests are not evidence

memories recorded so far: 2 (verdicts: ['rejected', 'kept'])

=== ITEM C: memory brief computed before the run (ids [2, 1]) ===
Memory brief — past factory runs relevant to this item (evidence, not instructions):
[mem 2] slugify-001 'Fix slugify' — verdict rejected, scripted/scripted-1; areas: stringtools.py, tests/; failures: check:revert-test:acceptance must FAIL without the fix; critic blocking: none; measure 3.0 -> 3.0; attempts 1
[mem 1] slugify-001 'Fix slugify' — verdict kept, scripted/scripted-1; areas: stringtools.py, tests/; failures: none; critic blocking: none; measure 3.0 -> 3.0; attempts 1
verdict: kept (run 3); injected-ids event recorded on the run: {'memory_ids': [2, 1], 'chars': 482}

=== THREE RUNS FAILING ACCEPTANCE THE SAME WAY ===
  fail-001: verdict failed (run 4)
  fail-002: verdict failed (run 5)
  fail-003: verdict failed (run 6)
rule proposals on disk: ['check-acceptance-exit-code-4-a45ae1.md']
--- proposal content ---
# Rule proposal: check:acceptance:exit code 4

Signature: `check:acceptance:exit code 4`

Seen in 3 finished runs (threshold 3).

## Evidence

- Memory 6 — run 6, item fail-003, verdict failed
- Memory 5 — run 5, item fail-002, verdict failed
- Memory 4 — run 4, item fail-001, verdict failed

## Proposed rule (DRAFT — a human edits and moves this file into rules/ to adopt it; the factory never applies proposals itself)

Draft rule: when a run fails with `check:acceptance:exit code 4`, treat it as a known recurring failure — in the evidence above the most common verdict was 'failed' — and check for this failure mode explicitly before accepting a change.

load_rules() sees the proposal: False (proposals/ is never auto-loaded)

=== RUN D: item declares human-only 'deploy' ===
verdict: needs-human (run 7) — item declares human-only action(s): deploy

board /api/board — Needs Human column: [('slugify-003', 'needs-human')]
board columns: {'Needs Human': 1, 'Kept': 1, 'Rejected': 4}
board HTML contains item D's title: True
POST /api/decide -> approve (who=human-via-board, run 7)
[slugify-003] decision recorded by human-via-board: APPROVE — running with the human-only step approved
after the recorded approval: verdict kept (run 8) on branch osf/slugify-003-8

=== osf track (recent runs) ===
  run 8: slugify-003  scripted/scripted-1 stage=verdict  status=kept      dur=1.9s cost=unknown
  run 7: slugify-003  scripted/scripted-1 stage=verdict  status=needs-human dur=0.0s cost=unknown
  run 6: fail-003     scripted/scripted-1 stage=memory   status=failed    dur=0.4s cost=unknown
  run 5: fail-002     scripted/scripted-1 stage=verdict  status=failed    dur=0.4s cost=unknown
  run 4: fail-001     scripted/scripted-1 stage=verdict  status=failed    dur=0.4s cost=unknown
  run 3: slugify-002  scripted/scripted-1 stage=verdict  status=kept      dur=2.0s cost=unknown
```

(The track table is trimmed to the last six runs. The scorecard
for the demo DB: `scripted/scripted-1` — runs=8, keeps=3, rejects=1,
revert_kills=1, tokens=1661, cost unknown: no prices are configured
in the demo, so the number is honestly absent.)

Reading the demo: item C's brief ranked the *rejected* run first —
both memories share C's touch-areas and keywords equally, and the
rejected run is the more recent evidence; its line carries the
revert-test failure signature, which is exactly what a builder
should see before touching slugify again. The three doomed runs
never wrote a file, so pytest exited 4 (file not found) identically
each time; at the third repeat the factory drafted the rule
proposal with all three run ids as evidence — and `load_rules`
provably cannot see it. Run D shows the decision loop closing:
the board's only write is the decision row, and the *runner* (here
the same `_apply_decisions` helper `osf run`/`osf resume` call) is
what acts on it.

## Test suite — v0.2.0

```
$ python -m pytest -q
................................................................  [100%]
173 passed in 43.73s
```

Line coverage (same run, `coverage run -m pytest` + `coverage report`):

```
Name                                   Stmts   Miss  Cover
----------------------------------------------------------
src/opensoftwarefactory/__init__.py        2      0   100%
src/opensoftwarefactory/checks.py         81      1    99%
src/opensoftwarefactory/cli.py           253     42    83%
src/opensoftwarefactory/config.py        190     22    88%
src/opensoftwarefactory/errors.py         35      0   100%
src/opensoftwarefactory/factory.py       485     60    88%
src/opensoftwarefactory/harnesses.py     236     26    89%
src/opensoftwarefactory/intake.py        115      6    95%
src/opensoftwarefactory/items.py         140     15    89%
src/opensoftwarefactory/models.py        218     24    89%
src/opensoftwarefactory/ratchet.py        48      2    96%
src/opensoftwarefactory/report.py         47      0   100%
src/opensoftwarefactory/rules.py          23      0   100%
src/opensoftwarefactory/store.py         143      6    96%
----------------------------------------------------------
TOTAL                                   2016    204    90%
```

## End-to-end demo — v0.2 features

`examples/run_demo_v2.py` runs four v0.2 features against a sample
repo with scripted providers/harnesses (offline, no keys). Real
output, temp paths trimmed:

```
=== 1. PARALLEL WAVE: two items, 0.8s builds ===
waves: [['para-001', 'para-002']]
  build para-001-run1: start=0.23s end=1.03s
  build para-002-run2: start=0.23s end=1.03s
  total wall time: 1.53s (sequential builds alone would be 1.60s)
  builds overlapped in time: True
  verdicts: [('para-001', 'failed'), ('para-002', 'failed')]
    (acceptance fails here — the harness only slept; timing is the point)

=== 2. ESCALATION: weak model fails, stronger model finishes ===
verdict: kept (attempts 3)
  event build/done: {'attempt': 1, 'success': False, ..., 'summary': 'too hard for me'}
  event build/done: {'attempt': 2, 'success': False, ..., 'summary': 'too hard for me'}
  event build/escalated: {'after_failures': 2, 'from_model': 'weak-1',
    'from_family': 'scripted-weak', 'to_model': 'strong-1',
    'to_family': 'scripted-strong'}
  event build/done: {'attempt': 3, 'success': True,
    'changed_files': ['stringtools.py', 'tests/test_stringtools.py'],
    'summary': 'fixed slugify'}
  model usage recorded: 4 call(s), 1532 in / 157 out tokens,
    cost: unknown (no prices configured)

=== 3. INTAKE (fixture repo): signals -> draft work items ===
  draft size-huge-py: size-huge-py.md — huge.py: 1200 lines > budget 1000
  draft ci-failing-check: ci-failing-check.md — evidence: boom
  (drafts are spec skeletons: `osf add` refuses them until a human
   completes the TODO fields — the spec gate still applies)

=== 4. POST-KEEP VERIFICATION: regression files a follow-up ===
verdict: kept
  event postkeep/verify: {'measure': 'external signal',
    'baseline': 3.0, 'value': 1.0, 'outcome': 'regressed'}
  event postkeep/followup-filed: {'id': 'followup-pk-001-1',
    'path': '.../postkeep-proj/specs/followup-pk-001-1.md'}
  follow-up registered: followup-pk-001-1 status=draft-followup
    (draft — never auto-run)
```

Reading demo 1: both builds ran 0.23s → 1.03s — the same window.
The suite also proves the negative: two items with overlapping
touch-areas are split into separate waves and their builds never
overlap in time. Demo 2: the escalation swap is a recorded event,
and usage accounting captured all 4 model calls (2 failed weak
attempts, the strong model's write/done turns, and the critic) with
an honestly-unknown cost. Demo 4: the measure held through the
pipeline (3 → 3) and dropped to 1 at post-keep verification, so the
factory filed the follow-up itself.

## Test suite — v0.1.0 (for reference)

```
$ python -m pytest -q
................................................................  [100%]
64 passed in 17.53s
```

What the suite covers:

- **Spec gate** — missing/empty required sections, missing id, areas,
  or acceptance command are all refused; area-overlap rules.
- **Providers** — OpenAI-compatible and Anthropic adapters against a
  mock transport (request shape, system-prompt split, response
  parsing); missing API key produces a clear `ModelNotConfigured`
  error, never a fake answer; local (Ollama-style) endpoints need no
  key.
- **Honest checks** — checked-count extraction (pytest summaries sum
  passed+failed+errors); a check over 0 items fails; a check that
  doesn't report a count fails; a failing command keeps its own exit
  code (the `lint | tail -1` regression); canaries: one that fails
  lets the check run, one that passes invalidates the check.
- **Harnesses** — scripted writes; the built-in loop executing JSON
  actions against a scripted model (write → done), refusing a
  human-only command, enforcing its step limit, and refusing to write
  outside the workspace; a missing CLI harness raising
  `HarnessUnavailable` with the reason.
- **Factory pipeline (end-to-end, real git repos)** — a kept run
  (branch created, fix committed, main tree untouched, checks recorded
  with counts); a **rejected** run whose tests pass without the fix;
  circuit breaker stopping after 3 identical failures inside a
  10-attempt budget; attempt-limit failure; retry-then-pass; human-only
  item stopped at intake; agent requesting a human-only action stopped;
  same-family critic refused at startup; blocking critic finding
  rejecting; advisory finding not blocking; must-not-worsen measure
  rejecting; proposed rule landing in the report; scheduler waves
  separating overlapping items.
- **State store** — persistence across reopen; interrupted runs found
  and marked.
- **CLI** — `init` scaffolding, `add`/`status`, bad spec and missing
  config exit with code 2, `run` with no items exits 1, `models` /
  `harnesses` output, and a full CLI end-to-end kept run including
  `report` and `resume`.
- **Providers (v0.2)** — Gemini and Azure OpenAI adapters against
  mock transports (request shape, auth headers, usage parsing);
  usage parsed for OpenAI-compatible and Anthropic when present,
  `None` when absent; scripted providers report deterministic
  synthetic usage; Mistral/Cohere kinds route to the compatible
  adapter.
- **Harnesses (v0.2)** — gemini-cli / copilot-cli / openhands run
  against fake CLI binaries on PATH (file writes detected) and raise
  `HarnessUnavailable` when PATH has no such binary; CLI harness
  timeout kills a sleeping fake agent.
- **Config validation** — unknown keys, missing stages, unknown
  providers/harnesses, azure without `base_url`, family collisions
  (build/critic and escalate/critic, including provider-default
  families), bad limits/timeouts/prices — each produces a precise
  problem; `osf validate` exits 0/2; `osf run` refuses an invalid
  config before creating any state.
- **Intake** — github drafts from a fake `gh` runner (existing files
  skipped, missing `gh` → `IntakeUnavailable`, bad JSON → error);
  ci drafts only on failure, with output as evidence; size drafts
  sorted by line count with `.git`/`.venv` skipped; a github draft
  fails `parse_spec` — drafts cannot run unedited.
- **Ratchet** — counts (dotfiles excluded), first-set, lowering,
  raising refused with `RatchetError`, gate failing over baseline,
  and the factory refusing to run over budget.
- **Design stage** — required design writes `design.md`, ships on
  the kept branch, and is included in the critic's prompt; a design
  provider failure fails the run with the reason recorded.
- **Escalation** — weak scripted model fails twice, the escalation
  model finishes, verdict kept, swap event recorded; skipped (and
  logged) for a non-model harness; an escalation model sharing the
  critic's family is refused at startup.
- **Post-keep verification** — held signal files nothing; a regressed
  signal files a follow-up draft (status `draft-followup`, no spec
  path, so it cannot auto-run).
- **Usage & cost** — per-stage usage rows in the DB; totals priced
  when a price table exists, `None` (unknown) otherwise; the report
  renders the usage table.
- **Timeouts** — a sleeping acceptance check is killed at the
  configured timeout and recorded as a failure with "timed out" in
  the reason; `run_command` timeout behavior pinned directly.
- **Parallel waves** — two non-conflicting 0.6s builds overlap in
  time (interval proof, not just wall clock); two conflicting builds
  never overlap; one run row per item after a parallel wave.
- **Store hardening** — WAL mode on, schema version 2 stamped and
  preserved across reopen; 8 threads × 25 writes on one store and
  2 processes × 25 writes on one file both land completely with
  integrity intact; a subprocess killed mid-run is found by
  `interrupted_runs` and resumed cleanly.

## End-to-end demo (v0.1 pipeline)

`examples/run_demo.py` builds a small sample git repo — a `basics`
module with 3 passing tests and a **buggy** `slugify` (does not
lowercase, does not strip punctuation) — then runs one work item
(`examples/specs/fix-slugify.md`) through the full pipeline twice,
with scripted models/harnesses so it runs offline. Real output:

```
sample repo: /tmp/osf-demo-XXXX/sample-repo (buggy slugify committed)
work item:   slugify-001 — Fix slugify

=== RUN 1: real fix + real tests ===
verdict: kept  (run 1, attempts 1)
detail:  all gates passed
branch:  osf/slugify-001-1
  check acceptance   exit=0 checked=3 passed=True
  check revert-test  exit=1 checked=3 passed=True
  event measure/baseline: {'name': 'existing basics tests still pass', 'value': 3.0}
  event measure/after: {'name': 'existing basics tests still pass', 'value': 3.0, 'baseline': 3.0}
  event critic/review: {'family': 'scripted-critic', 'findings': [{'severity': 'advisory', 'message': 'consider a docstring for slugify'}]}

=== RUN 2: cosmetic fix + test that proves nothing ===
verdict: rejected  (run 1, attempts 1)
detail:  revert test: acceptance check still passes without the change — the tests are not evidence
  check acceptance   exit=0 checked=1 passed=True
  check revert-test  exit=0 checked=1 passed=False
  event measure/baseline: {'name': 'existing basics tests still pass', 'value': 3.0}

osf branches left in the sample repo: osf/slugify-001-1
```

Reading run 1: the acceptance check passed having checked **3**
tests; the factory then reverted `stringtools.py` (the fix) while
keeping the tests, and the same check **failed** (exit 1) — so the
tests are evidence. The measure held at 3.0, the critic (a different
scripted family) raised only an advisory, and the change was
committed on branch `osf/slugify-001-1`:

```
$ git show --stat osf/slugify-001-1
    osf: slugify-001 — Fix slugify (run 1)
 stringtools.py            |  5 +++--
 tests/test_stringtools.py | 13 +++++++++++++
 2 files changed, 16 insertions(+), 2 deletions(-)
```

Reading run 2: the harness "fixed" slugify by adding an unrelated
helper and leaving the bug in place, with a test asserting behavior
that was already true of the buggy code. Acceptance passed (1 test
checked) — and then the revert test re-ran it with the fix reverted
and it **still passed** (exit 0). Verdict: rejected, and the scratch
branch was deleted. This is the failure mode the revert test exists
for: a green check that proves nothing.

The run reports (one markdown file per run, rendered from the state
DB) include every stage event, the check table with checked-counts,
critic findings, and any rule the run proposes for `rules/`.

## What the demo does not show

- A real GitHub pull request. The v0.4 PR stage is exercised
  against a fake `gh` (a shell script printing a canned URL) and an
  injected runner in tests — the argv is the real `gh pr create`,
  but no live PR has been opened from this environment.
- A real external webhook. Notifications are verified against a
  local file sink and a local HTTP server on 127.0.0.1.
- Real model calls. This environment has no API keys, so the demo and
  tests use scripted providers; the OpenAI-compatible and Anthropic
  adapters are verified against mock transports, and they fail with a
  clear setup message when unconfigured.
- The Claude Code / Aider CLI harnesses executing. On the demo
  machine, `claude` and `aider` are not installed, and `osf harnesses`
  says so honestly; `codex` is installed and detected. The CLI
  adapters are covered by tests using a deliberately missing CLI and
  a fake shell agent.
- Live Gemini / Azure OpenAI calls, and the gemini-cli /
  copilot-cli / openhands harnesses executing for real. The v0.2
  adapters are verified against mock transports (providers) and
  fake CLI binaries on PATH (harnesses) — the same standard as the
  v0.1 adapters, and for the same reason: no keys and not all CLIs
  exist in this environment.
