---
id: slugify-001
title: Fix slugify
areas:
  - stringtools.py
  - tests/
acceptance: "python -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
---

# Fix slugify

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world". Today it only collapses
whitespace, so case and punctuation leak into slugs.

## How we will know it works

New tests in tests/test_stringtools.py assert the lowercased,
punctuation-free output for several inputs, and the factory's
acceptance check (above) passes with them in place.

## What it must not break

The existing basics module and its tests keep passing, and
slugify's signature (one string in, one string out) is unchanged.
