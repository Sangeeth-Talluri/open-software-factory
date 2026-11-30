# Landscape: the open-source software-factory field, reviewed

*Surveyed 2026-11-30 (UTC). Stars, license, and last-push dates are
exact values from the GitHub API (`gh api repos/<owner>/<repo>`);
feature ratings come from each project's README (and, for Attractor,
its published spec). "Not documented" means the README/spec was
searched and the practice was not stated — for adoption decisions
that is itself the finding: an undocumented safety practice cannot
be relied on. Star counts move daily.*

## The projects

| Project | Stars | License | Last push | What it is |
|---|---:|---|---|---|
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | 188,229 | NOASSERTION* | 2026-11-30 | Now a hosted agent platform; the classic autonomous loop is legacy |
| [GitHub spec-kit](https://github.com/github/spec-kit) | 152,912 | MIT | 2026-11-26 | Spec-driven development toolkit (not an agent): constitution → spec → plan → tasks for an external coding agent |
| [OpenHands](https://github.com/OpenHands/OpenHands) | 94,564 | MIT | 2026-11-30 | "Agent Canvas" control plane; runs its own agent plus Claude Code, Codex, Gemini, OpenCode via ACP |
| [MetaGPT](https://github.com/FoundationAgents/MetaGPT) | 71,523 | MIT | 2026-01-21 | Multi-agent "software company" with SOP roles (PM → architect → engineer) |
| [BMAD-METHOD](https://github.com/bmad-code-org/BMAD-METHOD) | 55,901 | NOASSERTION* | 2026-11-29 | Method + agent-skills pack installed into a host coding tool; Full Depth and Fast Lane paths |
| [gpt-engineer](https://github.com/AntonOsika/gpt-engineer) | 54,932 | MIT | 2025-05-14 | Prompt-to-code CLI precursor to Lovable. **Archived** |
| [Aider](https://github.com/Aider-AI/aider) | 50,313 | Apache-2.0 | 2026-05-22 | Terminal pair-programming agent (human in the loop by design) |
| [ChatDev](https://github.com/OpenBMB/ChatDev) | 34,902 | Apache-2.0 | 2026-11-06 | ChatDev 2.0: general multi-agent workflow platform (1.0 was the "virtual software company") |
| [GPT Pilot](https://github.com/Pythagora-io/gpt-pilot) | 33,632 | NOASSERTION* | 2026-06-18 | Role-pipeline app builder with SQLite-backed resumable runs. README: no longer actively maintained |
| [SWE-agent](https://github.com/SWE-agent/SWE-agent) | 20,891 | MIT | 2026-11-23 | Research agent that fixes GitHub issues (SWE-bench lineage) |
| [Devika](https://github.com/stitionai/devika) | 19,547 | MIT | 2025-09-25 | Early open-source "AI software engineer" (Devin alternative) |
| [Fabro](https://github.com/fabro-sh/fabro) | 1,910 | MIT | 2026-11-23 | Workflow-graph factory: DOT pipelines, per-node model routing, human gates, durable event streams |
| [Attractor](https://github.com/strongdm/attractor) | 1,356 | Apache-2.0 | 2026-03-17 | Not code — StrongDM's published *specs* for building a factory (per-node retries, checkpoints, CLI-agent backends) |
| [eve Foreman](https://github.com/vercel-labs/eve-software-factory-template) | 1,198 | MIT | 2026-11-25 | Vercel template factory: ticket → stations → reviewed **draft** PR; humans merge |
| [SWE-AF](https://github.com/Agent-Field/SWE-AF) | 1,142 | Apache-2.0 | 2026-11-23 | Agent fleet with 5 runtimes (incl. Claude Code, Codex), per-role models, checkpointed resume |
| [Super Simple Software Factory](https://github.com/disler/super-simple-software-factory) | 1,084 | MIT | 2026-08-04 | Deterministic Python owns the graph; one harness (pi); SQLite trace DB; cross-provider reviewer by default |
| [coleam00/ai-software-factory](https://github.com/coleam00/ai-software-factory) | 564 | MIT | 2026-11-13 | Archon-driven factory: PRD + mission, fenced holdout tests builders cannot read, deterministic merge gate |
| [SWE-Factory](https://github.com/DeepSoftwareAnalytics/swe-factory) | 203 | NOASSERTION* | 2026-05-12 | Despite the name: a research pipeline that builds SWE-bench-style training/eval data, not shipped code |

\* NOASSERTION means GitHub could not map the repo's license file to
an SPDX id — not that the project is unlicensed.

Closed/commercial reference points: **Factory.ai**, **Devin**
(Cognition), **OpenAI Codex (cloud)**, and **Microsoft Copilot
Cowork** — the last is the benchmark for this survey (below).

## The benchmark

Microsoft's ["Lessons from building Copilot Cowork"](https://commandline.microsoft.com/how-we-built-copilot-cowork-python-to-rust-migration/)
(2026-11-02) documents the internal factory harness behind their
agent-written codebase. Its practices, in their words:

- **Spec gate:** "no code without a markdown spec written first" —
  what the change does, how we'll know it works, what it must not break.
- **Honest checks:** "Every check reports how many files it checked"
  and "Every new check comes with a test that makes it fail on
  purpose" — learned after a check piped through `tail` stayed green
  forever, and a formatter handed an empty file list passed.
- **Revert test:** "Before a pull request opens, the harness reverts
  the fix and runs the new tests again. If a test still passes
  without the fix, it isn't considered evidence, and the change
  doesn't go out."
- **Cross-family critic:** "Every stage that matters has a critic
  running on a different model family from the agent it checks,"
  with blocking vs advisory findings.
- **Loop limits:** keep/revert rule declared up front; a measure
  that may not get worse; "stops after 20 rounds or after hitting
  the same CI failure three times."
- **Durable state:** "All of the factory's state lives in one
  database, so any machine can pick up any run, and a crash loses
  a process, never a fact."
- **Human-only boundary:** deploying to production and changing
  configuration need a person.

## Gap matrix

Y = yes, documented · P = partial / possible by configuration /
weaker form · N = no, or not documented. Cowork is the closed
benchmark, shown for contrast and not counted.

| Project | Any model | Any harness | Spec gate | Honest checks | Revert test | Cross-family critic | Loop limits | Durable state | Human-only |
|---|---|---|---|---|---|---|---|---|---|
| MetaGPT | Y | N | P | N | N | N | N | P | N |
| ChatDev | Y | N | N | N | N | N | N | P | N |
| GPT Pilot | Y | N | P | N | N | N | N | Y | P |
| gpt-engineer (archived) | P | N | N | N | N | N | N | N | N |
| OpenHands | Y | Y | N | N | N | N | N | P | N |
| SWE-agent | Y | N | N | N | N | N | N | N | N |
| Aider | Y | N | N | P | N | N | N | N | N |
| Devika | Y | N | N | N | N | N | N | P | N |
| GitHub spec-kit | P | Y | **Y** | P | N | N | N | P | N |
| BMAD-METHOD | P | Y | P | N | N | N | N | P | P |
| SWE-Factory | P | N | N | P | **P** | N | **Y** | P | N |
| AutoGPT | P | N | N | N | N | N | N | P | N |
| Fabro | Y | P | P | P | N | P | N | Y | P |
| Attractor (spec) | Y | Y | P | N | N | N | **Y** | Y | P |
| Super Simple SW Factory | Y | P | P | P | N | **Y** | P | Y | N |
| coleam00/ai-software-factory | Y | Y | **Y** | **Y** | P | P | P | P | P |
| SWE-AF | Y | Y | P | P | N | P | P | Y | N |
| eve Foreman | P | N | P | P | N | P | N | P | **Y** |
| **Copilot Cowork (closed)** | Y | P | **Y** | **Y** | **Y** | **Y** | **Y** | **Y** | **Y** |

Column totals (18 OSS projects):

| Practice | Yes | Partial | No / not documented |
|---|---:|---:|---:|
| Model-agnostic | 12 | 6 | 0 |
| Harness-agnostic | 6 | 2 | 10 |
| Spec gate | 2 | 8 | 8 |
| Honest checks | 1 | 7 | 10 |
| **Revert test** | **0** | 2 | 16 |
| Cross-family critic | 1 | 4 | 13 |
| Loop limits (documented) | 2 | 3 | 13 |
| Durable state | 5 | 10 | 3 |
| Human-only boundary | 1 | 4 | 13 |

## The gaps that drove this project's feature list

1. **The revert test: 0 of 18.** No open-source project reverts the
   agent's fix and re-runs the new tests to reject changes whose
   tests pass without the fix. The only partials apply the principle
   elsewhere: SWE-Factory's Fail2Pass validation (validates benchmark
   *data*, not shipped fixes) and coleam00's one-time deliberate-fault
   calibration of its merge gate. → OpenSoftwareFactory runs the
   revert test on every change.
2. **Honest checks in the Cowork sense: 0 of 18.** Nobody documents
   "every check reports how many items it checked" + "every check
   ships with a fail-on-purpose test". coleam00 reaches a strong
   partial by a different route (a holdout set builders are
   hook-blocked from reading). → OpenSoftwareFactory: checked-counts
   are required (0 checked = fail) and checks support canaries.
3. **Human-only boundary: 1 of 18.** Only Foreman states an enforced
   boundary (draft PRs only, humans merge, approval-needing actions
   refused); **0 of 18** publish a deploy/config never-do list. →
   OpenSoftwareFactory: a configurable `human_only` list, enforced
   at intake, in the built-in loop, and on agent requests.
4. **Cross-family critic: 1 of 18 by default, 0 as an invariant.**
   SSSSF's starter roster reviews with a different provider and
   blocks on it — but one config line collapses it. The classic
   multi-agent systems have "reviewer" roles on the same model in
   the same loop. → OpenSoftwareFactory refuses to start when
   builder and critic share a family (unless explicitly overridden).
5. **Loop limits: 2 of 18 document numeric caps** (SWE-Factory's
   `--conv-round-limit 10`; Attractor's per-node `max_retries`).
   → Per-item attempt limits + a same-failure circuit breaker with
   output-digest signatures, both recorded in the state DB.
6. **Spec gate: 2 of 18 require one** (spec-kit; coleam00). Eight
   more generate a plan/PRD themselves or let you bypass it. →
   A hard gate: three required sections, validated before any build.
7. **Durable state is common but rarely "one database".** 15 of 18
   persist *something*; 5 document genuinely resumable run state.
   → One SQLite database holds items, runs, stage events, and check
   results; `osf resume` re-runs interrupted items.

**Not gaps:** model lock-in is dead (12 yes, 6 partial, 0 locked),
and harness-agnosticism is the clear 2025–26 trend (OpenHands,
spec-kit, BMAD, Attractor, coleam00, SWE-AF). OpenSoftwareFactory
treats both as table stakes — any model per stage, five harness
adapters — and competes on the verification practices above.

## Two cautionary tales from the survey

- GPT Pilot's README currently leads with a security notice: a
  malicious commit disguised as a routine revert ("Revert
  'Implemented weekend discount'") was pushed to the unmaintained
  repo and went unnoticed. Verification theatre is not a theoretical
  risk.
- SWE-Factory is not a factory for shipping code at all — it builds
  training/eval data. Names in this space overpromise; read the
  README, not the title. (This survey did, for all 18.)

## Methodology

- Numbers: `gh api` on 2026-11-30 UTC. Feature facts: READMEs via
  the GitHub API; the Attractor spec file read in full; the Cowork
  article read in full.
- This project's own scraping tool (OpenScrapeAgent) was tried first
  for GitHub repo pages: it fetched them (HTTP 200) but simple CSS
  selectors returned nulls against GitHub's current markup — so the
  API, not scraping, is the source of record here. A useful reminder
  that GitHub data should come from the API.
