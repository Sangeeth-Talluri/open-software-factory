# 02 — Cross-family cloud (Claude builder + OpenAI-family critic)

**Status: validate-only — needs API keys.** This configuration
passes `osf validate`. Running it needs `ANTHROPIC_API_KEY` and
`OPENAI_API_KEY` in the environment and a logged-in Claude Code
CLI; the verification environment for this repo has no keys, so it
is verified structurally, not end-to-end.

## The setup

```bash
export ANTHROPIC_API_KEY=...        # your key; never commit it
export OPENAI_API_KEY=...
cp factory.yaml /path/to/your/repo/factory.yaml
cd /path/to/your/repo
osf doctor                          # both stage rows should read "is set"
osf add specs/your-spec.md
osf run
```

## What happens, stage by stage

1. **Intake/spec gate** — your spec is validated (three sections,
   declared areas, an acceptance command) before anything runs.
2. **Build** — the Claude Code harness works in an isolated git
   worktree, driven by the spec + your `rules/`.
3. **Acceptance** — the factory runs your acceptance command itself
   and counts what it checked. Claude doesn't grade this; the host
   runs the command.
4. **Revert test** — the fix is reverted, tests stay: acceptance
   must now *fail*, or the change is rejected as unproven.
5. **Critic** — the OpenAI-family model reviews the diff against
   the spec. Different family from the builder, enforced by config
   validation: swap the critic to another Anthropic model and the
   factory refuses to start.
6. **Verdict** — kept changes land on an `osf/<item>-<run>` branch.
   Merging is yours.

Swap the vendors freely — Gemini building with an Anthropic critic,
a local model building with a cloud critic — as long as the two
`family:` labels differ and each stage's key env is set.
