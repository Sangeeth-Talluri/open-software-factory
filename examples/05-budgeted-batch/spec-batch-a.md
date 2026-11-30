---
id: batch-a
title: Fix slugify (batch base)
areas:
  - stringtools.py
  - tests/
acceptance: "python -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
---

# Fix slugify (batch base)

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world".

## How we will know it works

Tests in tests/test_stringtools.py assert the corrected output;
the acceptance check above passes with the fix in place and
fails without it.

## What it must not break

slugify's signature is unchanged; the basics tests keep passing.
