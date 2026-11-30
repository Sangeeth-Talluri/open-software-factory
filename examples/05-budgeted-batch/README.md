# 05 — Budgeted batch (dependencies + budgets + waves)

**Status: runs for real (scripted).** No keys. Verified end-to-end
on 2026-11-30 — outcomes quoted below.

## Set up

Use the same buggy slugify scratch repo as example 03, then:

```bash
cp <this dir>/factory.yaml <this dir>/spec-batch-*.md .
osf add spec-batch-a.md && osf add spec-batch-b.md && osf add spec-batch-c.md
osf run
```

## What happens

```
[batch-a] run 1: kept — all gates passed
[batch-b] run 2: kept — all gates passed
[batch-c] run 3: stopped — budget exceeded: N tokens used > ceiling of 25 tokens for this run
```

(exit code 1 overall, because not everything was kept — `osf run`
is honest in its exit code too.)

Three mechanisms in one batch:

- **Waves + dependencies.** batch-b declares `depends_on:
  [batch-a]`, so the scheduler places it in a later wave even
  though the batch was submitted together — it runs only after
  batch-a's keep. Had batch-a been rejected, batch-b would appear
  as a recorded `failed` run ("dependency 'batch-a' was not
  kept — item not run"), not as a silent absence.
- **Budgets.** The config gives every run a 100,000-token ceiling
  (`budgets.max_tokens_per_run`). batch-c's spec tightens its own
  ceiling to 25 tokens (`budget_tokens:`), so its run stops at the
  first stage boundary after the spend crosses 25 — here, right
  after the critic call — with the arithmetic recorded. A stopped
  run keeps nothing.
- **Cost ceilings** work the same way (`max_cost_usd_per_run` /
  `budget_cost_usd`) but only when every model in the run has a
  configured price: with scripted models there are no prices, so a
  cost ceiling here would never trip — by design, because unknown
  cost is never invented. Token ceilings are the enforceable
  budget when prices are unknown.

Watch it live with `osf track` (batch-c's row shows the stop) or
`osf board` while the batch runs.
