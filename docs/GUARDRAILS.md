# Guardrails: what a simplification pass must never strip

Prompts and harness scaffolding should stay lean: plain
instructions, no ritual wording, no boosters, no budgets shown as
countdowns. Simplification is good — until it removes a guardrail.
The list below names what must **never** be removed, merged away, or
weakened by a prompt cleanup, a harness refactor, or a "lean mode"
pass without a human's explicit sign-off. Each entry says what the
guardrail is, where it lives in this codebase, and why it exists.

## Required human approvals

- **The human-only list.** A run that reaches an action on the
  human-only list stops for a person; it never talks its way past
  the list, and no prompt wording may soften that. (Harness task
  construction and the builtin loop's refusal path in
  `harnesses.py`; approvals are recorded decisions in the store.)
- **The factory never merges.** It may open a pull request for a
  kept branch; merging is a human act. (`pr.py`, the PR stage in
  `factory.py`.)
- **Rule proposals are drafts.** A run may *propose* a rule; the
  proposal lands in `rules/proposals/`, which is never auto-loaded.
  A human edits it and moves it into `rules/` to adopt it.
  (`memory.maybe_write_proposal`.)

## Hard resource backstops

- **Per-run budgets.** `budgets.max_tokens_per_run` and
  `budgets.max_cost_usd_per_run` (and per-item overrides) are hard
  stops enforced by the factory, not advice to the model. When a
  budget is armed, the build prompt states the real cap plainly so
  the builder can plan around it — it is never presented as a
  ticking countdown, and never hidden either.
- **Attempt and step limits.** `max_attempts`, the same-failure
  circuit breaker, and the builtin loop's `max_steps` bound every
  run. A simplification pass may retune the numbers with evidence;
  it may not remove the bounds.

## Boundary-enforcing checks (mechanical gates)

These are checks the *factory* runs, not wording in a prompt.
Prose that tells a model to "double-check its work" may be deleted
freely; these gates may not:

- **The spec gate** — a work item parses, names its areas, and
  declares an acceptance check before any build starts; every
  declared acceptance criterion names its proof
  (`test:`/`cmd:`/`flow:`/`manual:`), or the spec is refused.
  (`items.py`)
- **Specs cannot redirect endpoints.** Spec front matter carrying
  `base_url`/`endpoint`/`host`/`provider`/`model`/`api_key_env`
  (or kin, nested or not) is refused by name at the spec gate;
  endpoints and key sources are operator configuration
  (`factory.yaml`, keys from the operator's environment), and an
  operator endpoint URL must be plain http(s) with a host and no
  embedded credentials. Why: a spec is project-local content that
  can arrive from intake or a cloned repo — it must not choose
  where model traffic and the operator's key go. (`items.py`,
  `config.py`)
- **Payloads are bounded at decode.** Spec front matter and the
  board's decide body are refused — by name, before validation —
  when they cross byte, nesting-depth, per-container, or total-value
  bounds, and cyclic structures are refused outright. Why: both
  surfaces decode content the operator did not write; unbounded
  decoding turned over-nested front matter into a crash and let a
  declared `Content-Length` dictate an unbounded read. Bounds may
  be retuned with evidence; decoding first and bounding later may
  not come back. (`decode.py`, `items.py`, `board.py`)
- **The acceptance checks and their canary** — a check that cannot
  fail is rejected as broken. (`checks.py`)
- **The revert test** — a change is proven only when the acceptance
  check fails with the fix reverted. (`factory.py`)
- **The fixture gate** — a declared behavior fixture replays
  against the changed code; a missing fixture is a failed gate, not
  a skipped one. (`fixtures.py`)
- **The eval gate** — a candidate factory configuration replaces
  the baseline only under the win/weakest-decile/no-hard-regression
  rule, and a false keep blocks it outright. (`evals.py`)

## Domain rules (with when and why)

- **The critic runs on a different model family from the builder.**
  When: always, unless a human sets `allow_same_family: true`
  deliberately. Why: a model does not grade its own family's
  homework — the factory refuses to construct otherwise.
  (`factory.py`, `config.py`)
- **Cost is "unknown" unless every call was priced.** When: any
  total, scorecard, or report. Why: an invented number is worse
  than an honest gap; unknown is never silently replaced by an
  estimate. (`tracking.py`, `evals.py`, `report.py`)
- **Memory briefs are evidence, not instructions.** When: a brief
  from past runs is placed in a new run's context. Why: past runs
  record what happened, not what to do; treating them as orders
  would let one bad run steer every later one. (`memory.py`)
- **Verification claims carry their basis.** When: an eval
  scorecard states a result. Why: a claim read from recorded rows
  and a claim inferred from partial data are different kinds of
  knowledge, and a partial claim is never presented as complete.
  (`evals.py`)

## The rule for changing this list

Adding a guardrail takes a sentence here and a test there.
Removing one takes a human decision, recorded in the changelog,
with the reason stated. If a simplification pass and this list
disagree, this list wins until a human changes it.
