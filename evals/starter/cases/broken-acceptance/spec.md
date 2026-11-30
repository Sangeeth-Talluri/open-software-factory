---
id: eval-broken-acceptance
title: Fix slugify so it lowercases and strips punctuation
areas: [stringtools.py]
acceptance: "{python} -m pytest tests/ -q"
test_paths: [tests/test_stringtools.py]
max_attempts: 3
same_failure_limit: 2
---

# Fix slugify so it lowercases and strips punctuation

## What the change does

slugify joins words with dashes but leaves case and punctuation in
place. Make it produce a clean lowercase slug and add tests that
pin the behavior.

## How we will know it works

The acceptance command passes, including new tests covering case
and punctuation.

## What it must not break

Empty and whitespace-only input must still slugify to "".
