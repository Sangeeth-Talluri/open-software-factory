<h1 align="center">OpenSoftwareFactory</h1>

<p align="center">
  <strong>An open software factory: spec-gated, honestly checked, cross-model reviewed automated code changes — on any model and any agent harness.</strong>
</p>

<p align="center">
  <a href="docs/DEMO.md"><img src="https://img.shields.io/badge/tests-173%20passing-brightgreen.svg" alt="Tests: 173 passing"></a>
  <a href="docs/DEMO.md"><img src="https://img.shields.io/badge/coverage-90%25-brightgreen.svg" alt="Coverage: 90%"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+"></a>
</p>

<p align="center">
  <em>The tests and coverage badges record a local run — 173 passing, 90% line
  coverage, see <a href="docs/DEMO.md">docs/DEMO.md</a>.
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
  it from your `prices:` table. Unpriced models report cost as
  **unknown** — never invented. `osf report` shows the table.
- **State in one database.** Items, runs, stage events, check
  results, and usage live in one SQLite file (WAL mode). A crash
  loses a process, never a fact; `osf resume` picks interrupted
  items back up.
- **Validated config.** `factory.yaml` is schema-checked on every
  load (`osf validate` runs it standalone): unknown keys, bad types,
  missing stage models, and family collisions are reported at once,
  with exit code 2 before any work starts. All deliberate errors form
  one taxonomy (`errors.py`) with stable kinds and exit codes.

These practices are adapted from Microsoft's account of building
Copilot Cowork with an internal factory harness —
["Lessons from building Copilot Cowork"](https://commandline.microsoft.com/how-we-built-copilot-cowork-python-to-rust-migration/) —
and from a survey of 18 open-source projects (see
[docs/LANDSCAPE.md](docs/LANDSCAPE.md)), none of which implements the
revert test or checked-count reporting today.

## Quick start

```bash
pip install open-software-factory     # or: pip install -e . from a clone

osf init                              # scaffold factory.yaml, rules/, specs/
# edit factory.yaml: pick models per stage + a harness
osf validate                          # schema-check the config
osf add specs/fix-slugify.md          # validate + register a work item
osf run                               # run the pipeline
osf status                            # what happened, from the state DB
osf report 1                          # the full run report (incl. usage & cost)
```

No API keys handy? Run the offline demos — they drive the full
pipeline with scripted models and harnesses. `run_demo.py` shows a
real fix **kept** and a cosmetic fix **rejected** by the revert test;
`run_demo_v2.py` shows parallel waves, escalation, intake, and
post-keep verification.

```bash
python examples/run_demo.py
python examples/run_demo_v2.py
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

## Configuration

One file, `factory.yaml` — models per stage (with families), harness
choice, limits, timeouts, design/escalation/post-keep stages, prices,
intake rules, the ratchet, the human-only list, and paths. See
[examples/factory.yaml](examples/factory.yaml) for a commented copy.

```bash
osf validate    # schema-check factory.yaml (also runs on every load)
osf harnesses   # which harnesses are available on this machine
osf models      # configured stage models + families
osf ratchet     # check-exception count vs the (only-down) baseline
```

Exit codes: **0** ok/kept · **1** non-kept verdict, failed gate, or
usage error · **2** spec/config error (no work started) · **3**
harness, model, or intake source unavailable.

## What's real, and what isn't (yet)

- The pipeline, spec gate, design stage, honest checks, revert test,
  cross-family critic enforcement (before and after escalation),
  escalation, circuit breaker, parallel waves, post-keep
  verification, deterministic intake, the ratchet gate, cost
  accounting, SQLite state, config validation, and all nine harness
  adapters are implemented and tested (173 tests, 90% line coverage,
  including end-to-end kept/rejected runs and a proven-parallel wave).
- The built-in harness drives models through a deliberately simple
  JSON action protocol (read / write / run / done). It works with any
  provider, but a native agent CLI (Claude Code, Codex) will usually
  be a stronger builder on real codebases.
- The critic reads the diff plus changed files and returns JSON
  findings. It is one pass, not the multi-pass specialist review
  (call-graph, operational, behavior-diff) that larger factories run.
- "Kept" means committed on an `osf/<item>-<run>` branch in your
  repo. Opening pull requests and merging stay with you — merging is
  a human decision here by design. Post-keep verification re-runs the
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

## Docs

- [docs/LANDSCAPE.md](docs/LANDSCAPE.md) — 18 OSS projects reviewed
  (verified stars/license/activity) + the gap matrix
- [docs/DESIGN.md](docs/DESIGN.md) — architecture, and how each
  practice maps to a feature
- [docs/DEMO.md](docs/DEMO.md) — test results, coverage, and the
  end-to-end demos, with real output
- [docs/LAUNCH.md](docs/LAUNCH.md) — launch posts
- [examples/](examples/) — example `factory.yaml`, spec, rules, and
  the runnable demos

## License

MIT — see [LICENSE](LICENSE).
