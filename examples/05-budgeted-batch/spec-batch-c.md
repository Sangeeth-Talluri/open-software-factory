---
id: batch-c
title: Fix slugify on a tiny budget (will stop)
areas:
  - stringtools.py
  - tests/
acceptance: "python -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
budget_tokens: 25
---

# Fix slugify on a tiny budget (will stop)

## What the change does

The same slugify fix as batch-a, but this spec caps its own run
at 25 tokens — far below what any real run spends. The cap is
deliberately impossible: this item exists to show a budget stop.

## How we will know it works

The run stops with verdict `stopped` and a detail like
"budget exceeded: N tokens used > ceiling of 25 tokens for this
run", recorded in the state DB and the run's report. The change
is NOT kept, even though the fix itself is fine.

## What it must not break

Nothing is kept from a stopped run; the repo is untouched.
