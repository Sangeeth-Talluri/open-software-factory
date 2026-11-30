# Examples

Worked configurations and runnable demos. Every `factory.yaml`
below passes `osf validate` (checked 2026-11-30). The scripted
examples were also **run end-to-end** on 2026-11-30 against
scratch git repos built exactly as their READMEs describe; the
outcomes quoted in each README are the outcomes observed. The two
key-requiring examples are validate-only, and say so in their own
READMEs — nothing here is presented as run that wasn't.

| Example | What it shows | Status |
|---|---|---|
| [01-local-ollama](01-local-ollama/) | Fully local factory: Ollama builder + a *different-family* Ollama critic on one machine | Validate-only (needs a local Ollama server) |
| [02-cross-family-cloud](02-cross-family-cloud/) | Claude Code builds, an OpenAI-family model critiques; keys via env | Validate-only (needs API keys) |
| [03-bugfix-with-revert-proof](03-bugfix-with-revert-proof/) | A real fix kept; a cosmetic fix with a green-but-weak test **rejected by the revert test** | **Runs for real** (scripted): kept → rejected |
| [04-refactor-with-fixture](04-refactor-with-fixture/) | Pure refactor guarded by a recorded behavior fixture: record → refactor → replay | **Runs for real** (scripted): fixture recorded, refactor kept |
| [05-budgeted-batch](05-budgeted-batch/) | A batch with `depends_on` ordering, wave scheduling, and a per-item token budget that stops its run | **Runs for real** (scripted): kept, kept, stopped (budget) |

Also in this directory:

- `factory.yaml` — the fully commented reference configuration
  (every section, including the v0.4 `budgets:` / `pr:` / `notify:`
  blocks).
- `specs/` — the original example spec.
- `rules/` — an example project rule.
- `run_demo.py`, `run_demo_v2.py`, `run_demo_v3.py`,
  `run_demo_v4.py` — self-contained offline demos of the pipeline
  and each release's features (scripted models/harnesses, real git
  repos, real checks). Outputs in [docs/DEMO.md](../docs/DEMO.md).

New here? Run `run_demo.py` first for the core loop, then example
03 for the revert test, then 04/05 for the v0.4 machinery. For your
own project, start from 01 or 02 and run `osf doctor` before your
first `osf run`.
