---
name: Bug report
about: Something the factory did wrong, or failed to do
title: ""
labels: bug
assignees: ""
---

## What happened

<!-- The verdict, error, or behavior you saw. Quote the exact
`error (<kind>): …` line or the run's outcome line if there is one. -->

## What you expected

## To reproduce

1. Config (the relevant `factory.yaml` sections — **redact keys;
   keys belong in env vars, never in the file or this issue**):
2. The spec, if a spec is involved:
3. The command you ran (`osf …`):

## Environment

- `osf --version`:
- Output of `osf doctor` (paste it — it names git/gh/harness/key
  state without printing any key values):
- OS / Python version:
- Harness and stage models involved:

## Run evidence (if a run is involved)

- Run report (`.osf/reports/run-<id>-*.md`), or `osf track <run-id>`
  output:
- Anything in `osf status` that looks inconsistent with the above:
