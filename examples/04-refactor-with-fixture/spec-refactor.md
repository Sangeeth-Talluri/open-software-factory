---
id: refactor-001
title: Extract transform_words from behavior.transform
areas:
  - behavior.py
  - tests/
  - fixtures/
acceptance: "python -m pytest tests/test_behavior.py -q"
test_paths:
  - tests/
fixture: fixtures/behavior.json
---

# Extract transform_words from behavior.transform

## What the change does

Refactor behavior.py: extract the word-splitting logic from
transform() into a transform_words() helper that transform() then
joins. This is a pure refactor — the observable behavior of
transform() (and of the module run as a script) must not change
for any input.

## How we will know it works

Two proofs, both run by the factory: (1) new tests assert
transform_words exists and transform's outputs are unchanged;
(2) the behavior fixture at fixtures/behavior.json — recorded
from the pre-refactor code — replays exactly against the new
code. A single divergent case fails the run.

## What it must not break

Behavior, above all: the fixture is the contract. The module's
command-line interface (stdin in, transformed text out) and
transform's signature stay as they are.
