---
id: slugify-001
title: Fix slugify
areas:
  - stringtools.py
  - tests/
acceptance: "python -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
max_attempts: 3
same_failure_limit: 3
measure:
  name: existing basics tests still pass
  command: "python -m pytest tests/test_basics.py -q"
  count_regex: "(\\d+) passed"
  direction: not-lower
---

# Fix slugify

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world".

## How we will know it works

New tests in tests/test_stringtools.py assert the lowercased,
punctuation-free output for several inputs, and the factory's revert
test must show those tests failing without the fix.

## What it must not break

The existing basics module and its three tests keep passing.
