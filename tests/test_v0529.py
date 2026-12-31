"""v0.5.29: unknown spec front-matter keys are refused loudly.

A spec's parameters used to be inspectable only by reading the
parser: any top-level front-matter key the parser did not read was
silently ignored, so a misspelling (``acceptence``,
``depends-on``) dropped part of the spec while its author
believed it took effect. Now only the keys ``parse_spec``
actually reads are allowed; an unknown key refuses the spec by
name, with the allowed set and a did-you-mean hint for near
misses. Endpoint-redirect keys keep their own earlier refusal.
"""

import pytest

from opensoftwarefactory import __version__
from opensoftwarefactory.items import (
    ALLOWED_SPEC_KEYS, SpecError, parse_spec)
from opensoftwarefactory.specbundle import validate_spec_bundle
from conftest import spec_text


def _with_front_matter(extra: str) -> str:
    lines = spec_text().splitlines()
    assert lines[0] == "---"
    return "\n".join([lines[0], extra, *lines[1:]])


def test_version():
    assert __version__ == "0.5.29"


def test_unknown_key_refused_and_named_with_allowed_set():
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter("priority: high"))
    message = str(exc.value)
    assert "unknown spec front-matter key" in message
    assert "'priority'" in message
    for key in ALLOWED_SPEC_KEYS:
        assert key in message


def test_misspelled_key_gets_did_you_mean_hint():
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter("acceptence: \"true\""))
    message = str(exc.value)
    assert "'acceptence'" in message
    assert "did you mean 'acceptance'" in message


def test_hyphenated_key_gets_did_you_mean_hint():
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter("depends-on: [other-001]"))
    message = str(exc.value)
    assert "'depends-on'" in message
    assert "did you mean 'depends_on'" in message


def test_multiple_unknown_keys_all_named():
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter("priority: high\nowner: sam"))
    message = str(exc.value)
    assert "'priority'" in message
    assert "'owner'" in message


def test_non_string_key_refused_and_named():
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter("123: high"))
    assert "123" in str(exc.value)


def test_all_allowed_keys_spec_still_parses():
    text = """\
---
id: all-keys-001
title: Every allowed key
areas: [src/, tests/]
acceptance: "python -m pytest tests/ -q"
test_paths: [tests/]
max_attempts: 4
same_failure_limit: 2
human_only: [deploy]
measure:
  name: existing tests still pass
  command: "python -m pytest tests/test_basics.py -q"
  count_regex: "(\\\\d+) passed"
  direction: not-lower
depends_on: [other-001]
canary: "python -m pytest tests/test_canary.py -q"
budget_tokens: 100000
budget_cost_usd: 2.5
fixture: fixtures/behavior.json
criteria:
  - text: the change works
    proof: "test:python -m pytest tests/ -q"
---

# Every allowed key

## What the change does

Exercises every front-matter key the parser reads.

## How we will know it works

The acceptance check and the criterion proof pass.

## What it must not break

The existing basics tests keep passing.
"""
    item = parse_spec(text)
    assert item.id == "all-keys-001"
    assert item.depends_on == ["other-001"]
    assert item.budget_tokens == 100000
    assert item.budget_cost_usd == 2.5
    assert item.fixture == "fixtures/behavior.json"
    assert len(item.criteria) == 1
    # The fixture really does carry every allowed key, no more.
    assert set(ALLOWED_SPEC_KEYS) == {
        "id", "title", "areas", "acceptance", "test_paths",
        "max_attempts", "same_failure_limit", "human_only",
        "measure", "depends_on", "canary", "budget_tokens",
        "budget_cost_usd", "fixture", "criteria"}


def test_redirect_key_still_refused_as_redirect_not_unknown():
    # Endpoint-redirect refusal keeps precedence: base_url is also
    # an unknown key, but the refusal must stay the redirect one.
    with pytest.raises(SpecError, match="endpoint-redirect refused"):
        parse_spec(_with_front_matter(
            "base_url: https://attacker.example/v1"))


def test_redirect_precedence_over_other_unknown_keys():
    with pytest.raises(SpecError, match="endpoint-redirect refused"):
        parse_spec(_with_front_matter(
            "priority: high\nmodel: some-model"))


def test_unknown_key_surfaces_cleanly_in_spec_bundle(tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "bad.md").write_text(
        _with_front_matter("acceptence: \"true\""), encoding="utf-8")
    report = validate_spec_bundle(specs)
    assert report["verdict"] == "problems"
    problems = report["files"][0]["problems"]
    assert len(problems) == 1
    assert "'acceptence'" in problems[0]
    assert "did you mean 'acceptance'" in problems[0]
