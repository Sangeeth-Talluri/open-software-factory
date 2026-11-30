# Retrospective: what v0.3 still couldn't do

*Written for v0.4.0, 2026-11-30. The factory was audited against
three checklists: (1) Microsoft's Copilot Cowork article, practice
by practice; (2) the 18 projects in [LANDSCAPE.md](LANDSCAPE.md) —
anything the best of them have that we lacked; (3) a real new-user
walk: a clean directory, `osf init`, the example spec, `osf run`
with no API keys, reading every message as a stranger would.*

*Dispositions: **COVERED** (already true before this audit, with
the version noted) · **COVERED in v0.4** (built for this release) ·
**DEFERRED** (a real gap, not built, with the reason) ·
**NOT-APPLICABLE** (not a gap for this kind of tool, with the
reason). Nothing is marked covered that the tests and demos in
[DEMO.md](DEMO.md) don't show.*

## 1. The article, practice by practice

| # | Practice | Disposition |
|---|---|---|
| 1.1 | Spec before code: 3 required sections, no spec → no build | COVERED (v0.1) |
| 1.2 | Specs often start spoken: an agent drafts the spec, a human edits | **COVERED in v0.4** — `osf draft "<description>"` has the build-stage model draft a spec for editing; the spec gate still judges the result |
| 1.3 | Narrow agents: one task, one spec, own copy of the repo | COVERED (v0.1, worktrees) |
| 1.4 | Model picked per task (quality/cost tradeoff) | DEFERRED — models are per-*stage* (v0.1) with escalation (v0.2); a per-*item* model override needs per-item provider wiring in the scheduler. Recorded as future work |
| 1.5 | Trusted-host boundary: the model holds no credentials; the host owns identity, policy, approvals, audit | COVERED (v0.1) for the built-in loop, which executes/refuses every action. Honest limit: CLI harnesses run with their own CLI's login — the factory cannot strip a credential it never held, and doesn't claim to |
| 1.6 | Every check reports how many it checked | COVERED (v0.1) |
| 1.7 | Every new check ships with a test that makes it fail on purpose | **COVERED in v0.4** — canaries were API-only; a spec can now declare a `canary` command, run before the acceptance check on every attempt |
| 1.8 | Reviewer bots that learn rules from their own misses, over thousands of generations | DEFERRED — the memory → rule-proposal loop (v0.3) is the deliberate human-gated version of this. Bots that rewrite their own rule sets unattended contradict the human-promotes rule; not building that |
| 1.9 | Multi-pass specialist reviews (call-graph, operational, full-file, behavior-diff) | DEFERRED — the critic is one pass (plus the design artifact). Behavior fixtures (v0.4) cover the behavior-diff slice mechanically. Multi-pass critics remain the largest known review gap |
| 1.10 | Findings split blocking vs advisory | COVERED (v0.1) |
| 1.11 | Instruction files under a size budget (their `lint \| tail` story) | DEFERRED — rules files are human-curated and small by convention; memory briefs are capped, rules are not. A budget + warning is plausible future work, low value today |
| 1.12 | Learnings live in the repo as rule files | COVERED (v0.1); per-*component* rule subdirectories DEFERRED — scoping rules to items by area needs a design (which rules apply to which item) that a glob change would fake |
| 1.13 | Conflict-shaped files redesigned (one file per registry entry; generated files regenerated, never merged; volatile values uncommitted) | NOT-APPLICABLE as a factory feature — it's guidance for the *target* codebase. The factory embodies it where it owns the files: ratchet exceptions are one file per entry (v0.2) |
| 1.14 | Codebase shaped for parallel work (contract/kit/impl/binary roles, dependency-depth gate) | NOT-APPLICABLE for the same reason; the transferable piece — work shaped so agents don't collide — is the conflict-free wave scheduler (v0.1/v0.2) |
| 1.15 | Loops: keep/revert rule, must-not-worsen measure, attempt limits, human-only list | COVERED (v0.1) |
| 1.16 | Loops: a budget the loop may not exceed | **COVERED in v0.4** — per-run token/cost ceilings (`budgets:` config, per-item override in the spec); cost ceilings enforce only when every call is priced — otherwise tokens are the budget and the run says so |
| 1.17 | Factory intake: production signals → work items by deterministic rules; no model raises the alarm | COVERED (v0.2: github / ci / size intake) |
| 1.18 | Each item starts from a production number, an acceptance check the harness runs itself, and a test that fails before the change | COVERED with a mechanism note (v0.1): the acceptance check is factory-run, and the revert test is where "the tests must fail without the fix" is *proven* — the same obligation, discharged at verification time rather than intake time |
| 1.19 | Stages: research → design → build → PR, each stage critiqued | Design COVERED (v0.2, critic reviews the artifact with the diff); PR stage **COVERED in v0.4**; a separate research stage DEFERRED — the design stage absorbs it in this pipeline |
| 1.20 | Critic on a different model family at every stage that matters | COVERED (v0.1) as an enforced invariant for build/escalate vs critic; the design artifact is critiqued with the change, not in a separate pre-build gate (noted, not hidden) |
| 1.21 | Revert the fix, re-run the tests, before a PR opens | COVERED (v0.1) |
| 1.22 | All state in one database; any machine can pick up any run | COVERED (v0.1; v0.3 added tracking/decisions/memories to the same DB) |
| 1.23 | Post-merge: follow the fix into production; if the signal returns, it becomes a new work item | DEFERRED — post-keep verification (v0.2) re-runs the measure locally and files the follow-up; watching a *deployed* signal needs an external signal source and merge rights the factory deliberately doesn't hold (merging is human-only). The v0.4 PR stage narrows the gap: the follow-up can now ride on a real PR workflow |
| 1.24 | Migration: record the old code's behavior as fixtures; the replacement must replay them exactly | **COVERED in v0.4** — the `fixture` check type: record mode stores outputs as a golden file; check mode replays and diffs |
| 1.25 | A fixture replay over zero cases would also pass — so assert the count | **COVERED in v0.4** — a fixture with zero cases fails its check, same honesty rule as every other check |
| 1.26 | Nobody edits fixtures by hand | **COVERED in v0.4** — the golden file carries a SHA-256 over its contents; check mode verifies it first. Sanctioned edits go through `osf fixture gap`/`ungap`, which re-hash |
| 1.27 | Known gaps: where the replacement may differ, the difference goes on a list that can only get shorter | **COVERED in v0.4** — fixture `known_gaps` + a gaps baseline that only lowers (the ratchet pattern); divergences on the list are reported, not failures; divergences off it fail |
| 1.28 | Cutover in reversible steps behind flags | NOT-APPLICABLE — the factory ships branches and PRs, not production traffic |

## 2. What the best of the 18 have that we lacked

| # | Feature (seen in) | Disposition |
|---|---|---|
| 2.1 | Opens a real (draft) PR — eve Foreman | **COVERED in v0.4** — config-gated PR stage via `gh`; the factory never merges |
| 2.2 | Issue/PR round-tripping: results posted back to the originating issue (SWE-agent, Foreman) | DEFERRED — intake reads issues (v0.2) and v0.4 opens PRs, but posting run outcomes back to issues needs the PR/issue linkage model; follow-up |
| 2.3 | Sandbox / container isolation for agent execution (OpenHands, SWE-agent) | DEFERRED — large. Our isolation is a git worktree plus the host boundary; a container runner is a new harness class with its own image/lifecycle design, not a flag |
| 2.4 | Webhooks / notifications on run events (platform projects generally) | **COVERED in v0.4** — a notify hook (command and/or webhook URL) fired on run-finished and needs-human, config-gated |
| 2.5 | Multi-repo work items | DEFERRED — one repo per factory.yaml today; multi-repo touches workspaces, waves, and reports |
| 2.6 | Work-item dependencies / programs of items (Fabro graphs, Attractor spec, the article's 401-item program) | **COVERED in v0.4** — `depends_on` in the spec; the wave scheduler respects dependency order; cycles are refused at run time with the members named; an item whose dependency isn't kept is recorded as failed-not-run, never silently skipped. Program-level dashboards remain future work |
| 2.7 | Budgets as a first-class loop limit | **COVERED in v0.4** — see 1.16 |
| 2.8 | Fenced holdout tests the builder cannot read (coleam00) | DEFERRED — needs workspace permission enforcement; a CLI harness running as the user can read anything the user can. The revert test covers the "tests must prove something" goal by a route that works for every harness |
| 2.9 | Checkpointed mid-run resume (SWE-AF, GPT Pilot) | DEFERRED (partial today) — resume is item-granular (v0.1): an interrupted item re-runs from intake. Mid-*stage* checkpoints need stage-level state machines in every harness |
| 2.10 | Multi-agent role pipelines (MetaGPT/ChatDev SOPs) | NOT-APPLICABLE by design — the factory is a host-orchestrated builder + critic; role-play companies are a different architecture, not a missing feature |
| 2.11 | Benchmark suites (SWE-bench lineage) | NOT-APPLICABLE — this is a shipping factory; agent evaluation is OpenAgentEval's job (see README's stack section) |

> **Addendum (v0.5, after this retrospective was written):** the
> disposition above was half right. External benchmark suites
> (SWE-bench lineage) remain not-applicable — but the audit missed
> the distinction between *benchmarking agents* and *evaluating
> this factory's own output over time*. The second one is a
> shipping-factory concern: without it, a model swap or rules edit
> that quietly lowers the keep rate is invisible. v0.5 builds it
> (`osf eval`: golden suites, scorecards with false keeps broken
> out, the document-quality keep/revert gate, fingerprints) and
> wires it to OpenAgentEval by export rather than by absorbing it —
> the stack split in the README stands. The miss is recorded here
> rather than edited away: the original row is unchanged above.

## 3. Real-user readiness (the walk, 2026-11-30)

Walked as a stranger: clean directory → `osf init` → `osf validate`
→ example spec → `osf add` → `osf run` with no keys.

| # | Finding | Disposition |
|---|---|---|
| 3.1 | README quick start said `pip install open-software-factory`. The package is **not on PyPI** — that command fails for every real new user | **COVERED in v0.4** — quick start now leads with clone + editable install (and `pip install git+https://…`). The walk's most important find |
| 3.2 | No environment check: a new user discovers a missing `gh`, an absent harness CLI, or an unset key one failure at a time | **COVERED in v0.4** — `osf doctor`: git/gh/harness presence, per-stage key configuration, config validity, state-DB writability, one plain report |
| 3.3 | `osf init` scaffolds config + rules but no starter spec; the first spec is written blind | **COVERED in v0.4** — init also writes `specs/EXAMPLE.md`, a template whose front matter is deliberately incomplete, so `osf add` refuses it with the precise list of what's missing — the error teaches the format |
| 3.4 | Missing-key failure is clear and early: `model error: no API key: set the OPENAI_API_KEY …`, exit 3 | COVERED (v0.1) — verified in the walk, no change needed |
| 3.5 | `osf run` with no items exits 1 with a plain message | COVERED (v0.1) — verified in the walk |
| 3.6 | Trying the pipeline safely requires either keys or reading the demo scripts' source | **COVERED in v0.4** — `osf run --dry-run`: the whole pipeline with the scripted harness, copy-only workspaces, no branches, no PR, no notifications, no memories; runs are marked `dry_run` in the DB |
| 3.7 | Examples cover the pipeline and v0.2/v0.3 features, but there is no gallery of *configurations* (local-only, cross-family cloud, budgeted batch…) | DEFERRED to the follow-up presentation pass (examples gallery) — scheduled immediately after this release by the maintainer |
| 3.8 | `osf init`'s closing line doesn't mention track/board/memory/doctor | **COVERED in v0.4** — the Next line now points at `osf doctor` and the board |

## What v0.4 therefore builds

PR stage (2.1) · notifications (2.4) · budgets (1.16/2.7) ·
`depends_on` (2.6) · behavior fixtures with hand-edit detection
and a shrink-only gaps list (1.24–1.27) · `osf doctor` (3.2) ·
dry-run mode (3.6) · spec drafting (1.2) · per-item canaries (1.7)
· the install-line fix (3.1) · the init template + pointers (3.3,
3.8). Everything else above is deferred or not-applicable, with
its reason — the list is the roadmap, and it is deliberately
longer than one release.
