# Launch kit

Hook: **Microsoft described its software factory. I built an open one
that runs on any model and any harness.**

Repo: https://github.com/Sangeeth-Talluri/open-software-factory

---

## Show HN

**Title:** Show HN: OpenSoftwareFactory – a spec-gated, revert-tested
software factory for any model and any agent harness

**Body:**

Microsoft's "Lessons from building Copilot Cowork" describes the
internal factory that writes most of their code: spec before code,
checks that report how much they checked, a revert test (revert the
fix, re-run the tests, reject the change if they still pass), critics
on a different model family, loop limits, all state in one database.

I surveyed 18 open-source projects in this space (MetaGPT, OpenHands,
spec-kit, SWE-agent, Fabro, Attractor, …) against those practices.
Model lock-in is dead and harness-agnosticism is trending — but 0 of
18 do the revert test, 0 document checked-count reporting, 1 has an
explicit human-only boundary, and 1 reviews cross-family by default.

So I built the missing combination. OpenSoftwareFactory:

- takes a markdown spec (three required sections — no spec, no build)
- runs any harness: a built-in loop, Claude Code, Codex, Aider, or
  any CLI agent, each stage on its own model config (OpenAI-compatible,
  Anthropic, Ollama); the factory refuses to start if the critic's
  model family equals the builder's
- runs the acceptance check itself, with checked-counts (0 checked =
  fail) and canary self-tests
- reverts the fix and re-runs the tests — still passing means rejected
- enforces attempt limits, a same-failure circuit breaker, a
  must-not-get-worse measure, and a human-only action list
- keeps all state in one SQLite DB; kept changes land on a branch,
  merging stays a human decision

64 tests, including an end-to-end kept run and a revert-test
rejection, plus an offline demo (scripted models) that shows both.
The landscape survey with the full gap matrix is in docs/LANDSCAPE.md.

---

## X thread

1/ Microsoft published how its Copilot Cowork factory works: agents
write most of the code, and the humans moved to specs, boundaries,
and verification. I built an open-source version that runs on any
model and any harness. 🧵

2/ First I checked what already exists. 18 OSS projects surveyed —
MetaGPT, OpenHands, spec-kit, SWE-agent, Fabro, Attractor, SWE-AF…
Model-agnostic: solved (12/18). Harness-agnostic: trending (6/18).
Verification: nearly empty.

3/ The gaps: 0/18 revert the fix and re-run the tests to reject
unproven changes. 0/18 require checks to report how much they
checked. 1/18 has an explicit human-only boundary. 1/18 reviews with
a different model family by default.

4/ OpenSoftwareFactory fills exactly those gaps. Spec gate (no spec,
no build). Checked-counts (0 checked = fail) + canary tests. The
revert test on every change. A critic the factory *forces* to be a
different model family from the builder.

5/ Plus the loop discipline: per-item acceptance checks the factory
runs itself, attempt limits, a same-failure circuit breaker, a
must-not-get-worse measure, and a human-only list (deploy, config)
the factory never performs.

6/ Any harness behind one interface: built-in loop, Claude Code,
Codex, Aider, or your own CLI. Any model per stage. All state in one
SQLite DB — a crash loses a process, never a fact.

7/ 64 tests, an offline demo showing a kept run AND a revert-test
rejection, and the full landscape survey:
github.com/Sangeeth-Talluri/open-software-factory

---

## LinkedIn

Microsoft described its software factory. I built an open one that
runs on any model and any harness.

The Copilot Cowork team's write-up is the best public description of
how agent-written code gets verified at scale: specs before code,
checks that report how much they checked, a revert test for every
change, critics on a different model family, hard loop limits, one
database for all factory state.

I reviewed 18 open-source projects against those practices. The
headline numbers: 0 of 18 do the revert test. 0 document
checked-count reporting. 1 has an explicit human-only boundary.
Model choice, by contrast, is solved — 12 of 18 are fully
model-agnostic, and driving external agent CLIs (Claude Code, Codex)
is the clear 2025–26 trend.

OpenSoftwareFactory is the combination that's missing: a spec gate,
honest checks with canaries, the revert test, an enforced
cross-family critic, circuit breakers, and SQLite state — behind a
harness interface that treats a built-in loop, Claude Code, Codex,
and Aider as equals.

64 tests and an offline demo (a kept run and a rejection, side by
side) are in the repo, along with the full survey:
https://github.com/Sangeeth-Talluri/open-software-factory

---

## Reddit (r/LocalLLaMA / r/ClaudeAI / r/opensource)

**Title:** I reviewed 18 open-source "software factories" against
Microsoft's Cowork practices — 0 do the revert test — so I built one
that does

**Body:**

The Microsoft Copilot Cowork article describes a "factory" harness:
work items with acceptance checks, a critic on a different model
family per stage, and — my favorite — before a PR opens, the harness
reverts the fix and re-runs the new tests. If a test still passes
without the fix, the change doesn't go out.

I went looking for an open-source version. Surveyed 18 projects
(gap matrix in the repo). Short version: models are solved, harnesses
are trending the right way, verification is the open field — 0/18
revert tests, 0/18 checked-count reporting, 2/18 documented loop
limits, 2/18 real spec gates.

OpenSoftwareFactory is my attempt at the missing stack. Python,
MIT, any OpenAI-compatible/Anthropic/Ollama model per stage, harness
adapters for a built-in loop + Claude Code + Codex + Aider + any
shell CLI, SQLite state, and the full gate sequence: spec → build →
counted checks → revert test → measure → cross-family critic →
keep/reject.

There's an offline demo using scripted models that shows a change
being kept and a cosmetic "fix" being rejected by the revert test.
Happy to hear where the design is wrong.

---

## 60-second launch video script

**[0–3s, face to camera]** "Microsoft described its software factory.
I built an open one — any model, any harness."

**[3–12s]** "Their rules: no code without a spec. Every check reports
how much it checked. And before anything ships, revert the fix and
re-run the tests — if they still pass, the change is rejected."

**[12–25s]** "I reviewed 18 open-source projects against those
rules. Zero do the revert test. Zero require checked-counts. One
reviews with a different model family by default."

**[25–45s, screen: demo output]** "So: OpenSoftwareFactory. Spec in,
agent builds — Claude Code, Codex, Aider, or a built-in loop. The
factory checks, reverts, re-checks, and a critic from a different
model family reviews. This run: kept. This cosmetic fix: rejected —
its test passed without the fix."

**[45–60s]** "All state in one database. Human-only actions stay
human. It's open source — link in the comments. Tell me which gate
your team would add first."

**Caption:** Microsoft described its software factory. I built an
open one that runs on any model and any harness. Spec gate, honest
checks, the revert test, cross-family critic — 0 of 18 OSS projects
had the combination. #aiagents #opensource #devtools

**Pinned comment:** Repo + the landscape survey (18 projects, gap
matrix): https://github.com/Sangeeth-Talluri/open-software-factory/blob/main/docs/LANDSCAPE.md
