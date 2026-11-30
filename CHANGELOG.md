# Changelog

## 0.1.0 — 2026-11-30

First release.

- Pipeline: intake → spec gate → isolated workspace (git worktree or
  copy) → build → acceptance checks → revert test → must-not-worsen
  measure → cross-family critic → keep/reject verdict → report.
- Specs: markdown with YAML front matter; three required sections
  (what it does / how we'll know / what it must not break); declared
  touch-areas, acceptance command, attempt limits, human-only flags.
- Models: OpenAI-compatible, Anthropic, and scripted providers behind
  one interface, configured per stage, tagged by family; the factory
  refuses same-family builder/critic pairs by default.
- Harnesses: built-in JSON-action loop over any provider, Claude
  Code, Codex, Aider, generic shell template, and scripted — behind
  one adapter interface, with honest availability detection.
- Checks: argv-only execution (no shell pipelines), required
  checked-counts (0 = fail), canary self-tests.
- Loops: attempt limits, same-failure circuit breaker with
  output-digest signatures, human-only action list enforced at
  intake, in the builtin loop, and on agent requests.
- State: one SQLite database (items, runs, stage events, check
  results); `osf status` / `osf report` / `osf resume`.
- Rules: `rules/*.md` loaded into every run; runs propose new rules
  in their reports.
- Scheduler: conflict-free waves from declared touch-areas.
- 64 tests; offline end-to-end demo (kept run + revert-test
  rejection); landscape survey of 18 OSS projects in
  docs/LANDSCAPE.md.
