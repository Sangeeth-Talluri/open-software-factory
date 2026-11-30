# Design

## Architecture

```
            factory.yaml
                 │
   ┌─────────────┴──────────────┐
   │           Factory          │  host: owns policy, checks, verdicts
   │  intake → workspace →      │
   │  build → checks → revert   │
   │  test → measure → critic   │
   └──┬───────┬───────┬─────┬───┘
      │       │       │     │
  Harness  Models   Checks  Store (SQLite)
  (agent)  (per     (argv,  items · runs ·
            stage)  counted) events · checks
      │
  rules/*.md loaded into every run's context
```

Modules (`src/opensoftwarefactory/`):

| Module | Responsibility |
|---|---|
| `items.py` | WorkItem + spec parsing/validation; touch-area overlap |
| `models.py` | ModelProvider interface; OpenAI-compatible, Anthropic, Scripted adapters; family tags |
| `harnesses.py` | Harness interface; builtin loop, Claude Code, Codex, Aider, shell, scripted adapters |
| `checks.py` | Check runner: argv-only execution, checked-counts, canaries |
| `factory.py` | The pipeline, scheduler waves, revert test, verdicts |
| `store.py` | SQLite state: items, runs, events, check results |
| `rules.py` | Load `rules/*.md` into run context |
| `report.py` | Per-run markdown report, rendered from the DB |
| `config.py` | `factory.yaml` loading |
| `cli.py` | `osf` commands |

## The boundary: agents propose, the host decides

Borrowed directly from Copilot Cowork's architecture: the model runs
without authority; a trusted host owns policy and execution. Here:

- Harnesses only receive a workspace (a git worktree or a copy) and a
  prompt. They cannot see the state DB, the verdict logic, or any
  credentials beyond their own CLI's environment.
- The factory runs the acceptance check itself — never the agent's
  word for it — and runs the revert test, the measure, and the critic
  as separate host-side stages.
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
| 5. Shape work for parallel execution | Items declare touch-areas; `Factory.plan_waves` groups items so overlapping areas never share a wave. |
| 6. Loops have targets and limits | Per-item acceptance check + keep/revert verdict rule + must-not-worsen `Measure` (baseline vs after, direction-aware); `max_attempts`; same-failure circuit breaker keyed on a signature that includes an output digest (so different failures sharing an exit code don't merge); `human_only` list enforced at intake, in the builtin loop, and on harness-reported requests. |
| (Factory section) State in one database | `store.Store`: SQLite with items/runs/events/check_results; `osf status`, `osf report`, `osf resume` all read it. |
| (Factory section) Cross-family critic | Critic is a separate provider config; `Factory.__init__` raises if `build.family == critic.family` unless `allow_same_family`. Findings parse from JSON into blocking/advisory; blocking → rejected. |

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
  is a string you set (`openai`, `anthropic`, `meta`, `local`, …).
  The factory trusts it for the builder≠critic rule. This is honest
  and simple; it cannot stop someone deliberately mislabeling a
  model, and the docs don't pretend otherwise.
- **The built-in loop speaks a small JSON protocol** (read / write /
  run / done / fail) instead of each provider's native tool-calling
  format. That is what makes "any model" true without per-provider
  tool plumbing — at the cost of raw power versus a native agent CLI.

## Not built yet

- Parallel execution inside a wave (waves are computed and enforced;
  execution is sequential in v0.1).
- Multi-pass critics (call-graph walk, operational review,
  behavior-diff against the replaced code — Cowork runs several).
- Pull-request opening/closing and post-merge signal follow-up
  (Cowork's factory turns a regressed production signal back into a
  work item; here, that loop is manual).
- Cost/token accounting per run (providers return raw responses; the
  factory does not yet total them).
- A web dashboard. The state DB is the interface; `osf status` and
  the markdown reports are the views.
- Check canaries are supported by the API and used in tests; the
  spec format does not yet expose a canary field per item (acceptance
  checks are single commands in v0.1).
