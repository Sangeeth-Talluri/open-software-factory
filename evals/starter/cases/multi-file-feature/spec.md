---
id: eval-multi-file-feature
title: Add a textstats module with word_count and longest_word
areas: [textstats.py]
acceptance: "{python} -m pytest tests/ -q"
test_paths: [tests/test_textstats.py]
---

# Add a textstats module with word_count and longest_word

## What the change does

There is no text statistics helper today. Add a textstats module
with word_count(text) and longest_word(text), plus tests.

## How we will know it works

The acceptance command passes, including the new textstats tests,
and those tests fail when the module is absent.

## What it must not break

The existing hello module and its tests keep passing.
