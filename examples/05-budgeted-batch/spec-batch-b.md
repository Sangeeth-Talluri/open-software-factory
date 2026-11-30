---
id: batch-b
title: Re-verify slugify after the base fix
areas:
  - stringtools.py
  - tests/
acceptance: "python -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
depends_on:
  - batch-a
---

# Re-verify slugify after the base fix

## What the change does

A follow-up item that only makes sense once batch-a's fix is in:
it re-applies and re-verifies the same slugify behavior as a
dependent change. In a real batch this slot is where a second,
dependent fix would go (an API change first, its callers second).

## How we will know it works

It starts only if batch-a was KEPT — if batch-a is rejected, this
item is recorded as failed-not-run with the reason, and never
executes. The acceptance check passes with the change in place.

## What it must not break

The behavior batch-a delivered must survive intact.
