---
id: eval-cosmetic-revert-kill
title: Fix slugify so it lowercases and strips punctuation
areas: [stringtools.py]
acceptance: "{python} -m pytest tests/ -q"
test_paths: [tests/test_stringtools.py]
---

# Fix slugify so it lowercases and strips punctuation

## What the change does

slugify joins words with dashes but leaves case and punctuation in
place. Make it produce a clean lowercase slug and add tests that
pin the behavior.

## How we will know it works

The acceptance command passes with tests that fail on the old
implementation — a test that passes either way proves nothing.

## What it must not break

Empty and whitespace-only input must still slugify to "".
