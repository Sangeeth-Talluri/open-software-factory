# Demo & test results

Everything on this page was produced by actually running the code in
this repo. Dates: 2026-11-30 (UTC). No output is staged or edited,
beyond trimming temp-directory paths.

## Test suite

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

## End-to-end demo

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

- Real model calls. This environment has no API keys, so the demo and
  tests use scripted providers; the OpenAI-compatible and Anthropic
  adapters are verified against mock transports, and they fail with a
  clear setup message when unconfigured.
- The Claude Code / Aider CLI harnesses executing. On the demo
  machine, `claude` and `aider` are not installed, and `osf harnesses`
  says so honestly; `codex` is installed and detected. The CLI
  adapters are covered by tests using a deliberately missing CLI and
  a fake shell agent.
