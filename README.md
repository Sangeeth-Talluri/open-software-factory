<h1 align="center">OpenSoftwareFactory</h1>

<p align="center">
  <strong>An open software factory: spec-gated, honestly checked, cross-model reviewed automated code changes — on any model and any agent harness.</strong>
</p>

<p align="center">
  <a href="docs/DEMO.md"><img src="https://img.shields.io/badge/tests-64%20passing-brightgreen.svg" alt="Tests: 64 passing"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+"></a>
</p>

<p align="center">
  <em>The tests badge records a local run — 64 passing, see <a href="docs/DEMO.md">docs/DEMO.md</a>.
  A GitHub Actions workflow is not in this repo yet, so there is no live CI status to show.</em>
</p>

## What it is

OpenSoftwareFactory turns work items into verified code changes. You
write a markdown spec; the factory hands it to an agent, then checks
the result harder than most teams check a pull request:

- **Model-agnostic.** Every pipeline stage takes its own model config.
  Build on one provider, review on another: OpenAI-compatible endpoints
  (OpenAI, Groq, Together, local servers), Anthropic, and Ollama are
  supported out of the box — configured per stage in one `factory.yaml`.
- **Harness-agnostic.** The agent that does the work is a pluggable
  runner behind one adapter interface: a built-in agent loop over any
  model, **Claude Code**, **Codex**, **Aider**, or any CLI agent via a
  shell command template. A harness whose CLI isn't installed fails
  with a clear message — it never fakes a run.
- **Spec before code.** No spec, no build. Every work item is a
  markdown spec with three required sections: what the change does,
  how we'll know it works, what it must not break.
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
  critic's family equals the builder's. Findings split into
  **blocking** (stop the pipeline) and **advisory**.
- **Loops with targets and limits.** Each item carries an acceptance
  check the factory runs itself, a keep/revert rule, a
  must-not-get-worse measure, attempt limits, and a same-failure
  circuit breaker. A configurable human-only list (deploy, config
  change, …) stops the run for a person — the factory never does
  those itself.
- **State in one database.** Items, runs, stage events, and check
  results live in one SQLite file. A crash loses a process, never a
  fact; `osf resume` picks interrupted items back up.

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
osf add specs/fix-slugify.md          # validate + register a work item
osf run                               # run the pipeline
osf status                            # what happened, from the state DB
osf report 1                          # the full run report
```

No API keys handy? Run the offline demo — it drives the full pipeline
(spec gate → build → checks → revert test → critic → verdict → report)
with scripted models and harnesses, twice: once with a real fix that is
**kept**, once with a cosmetic fix that the revert test **rejects**.

```bash
python examples/run_demo.py
```

## How a run flows

```
spec.md ──► intake ──► git worktree ──► build (harness, attempt N)
                                              │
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
```

Items declare the files they touch; the scheduler groups items into
waves so two items with overlapping areas never run in the same wave.

## Configuration

One file, `factory.yaml` — models per stage (with families), harness
choice, limits, the human-only list, and paths. See
[examples/factory.yaml](examples/factory.yaml) for a commented copy.

```bash
osf harnesses   # which harnesses are available on this machine
osf models      # configured stage models + families
```

## What's real, and what isn't (yet)

- The pipeline, spec gate, honest checks, revert test, cross-family
  critic enforcement, circuit breaker, SQLite state, and all five
  harness adapters are implemented and tested (64 tests, including an
  end-to-end kept run and a revert-test rejection).
- The built-in harness drives models through a deliberately simple
  JSON action protocol (read / write / run / done). It works with any
  provider, but a native agent CLI (Claude Code, Codex) will usually
  be a stronger builder on real codebases.
- The critic reads the diff plus changed files and returns JSON
  findings. It is one pass, not the multi-pass specialist review
  (call-graph, operational, behavior-diff) that larger factories run.
- "Kept" means committed on an `osf/<item>-<run>` branch in your
  repo. Opening pull requests and merging stay with you — merging is
  a human decision here by design.
- Wave execution is sequential within a wave in this version; the
  scheduler already computes conflict-free waves.
- No LLM keys are bundled or needed for the test suite or demo —
  both run fully offline on scripted providers. Real runs need your
  own provider keys in environment variables.

## Docs

- [docs/LANDSCAPE.md](docs/LANDSCAPE.md) — 18 OSS projects reviewed
  (verified stars/license/activity) + the gap matrix
- [docs/DESIGN.md](docs/DESIGN.md) — architecture, and how each
  practice maps to a feature
- [docs/DEMO.md](docs/DEMO.md) — test results and the end-to-end demo,
  with real output
- [docs/LAUNCH.md](docs/LAUNCH.md) — launch posts
- [examples/](examples/) — example `factory.yaml`, spec, rules, and
  the runnable demo

## License

MIT — see [LICENSE](LICENSE).
