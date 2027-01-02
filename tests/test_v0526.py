"""v0.5.26: regression criteria must name red-on-base evidence.

A green test proves little if it also passes without the fix.
``osf validate --specs`` now flags a criterion that claims a
regression/bugfix test but names no failing-first evidence —
how the test fails on the unfixed code — in the criterion or
the spec body. Criteria making no such claim are untouched,
and nothing is executed: this is still the static bundle check.
"""

import json

import yaml

from opensoftwarefactory import __version__
from opensoftwarefactory.cli import main
from opensoftwarefactory.specbundle import validate_spec_bundle


def _spec(item_id="fix-001", criteria="", how=None):
    how = how or "The acceptance command passes."
    return f"""---
id: {item_id}
areas: [src/stringtools.py, tests/]
acceptance: "python -m pytest tests/test_stringtools.py -q"
{criteria}---

# {item_id} title

## What the change does

Slugify no longer keeps a trailing dash.

## How we will know it works

{how}

## What it must not break

Existing slugs stay identical.
"""


def _criteria(text, proof="test:python -m pytest tests/ -q"):
    return ("criteria:\n"
            f"  - text: {text}\n"
            f"    proof: \"{proof}\"\n")


def _bundle(tmp_path, files):
    specs = tmp_path / "specs"
    specs.mkdir(exist_ok=True)
    for name, text in files.items():
        (specs / name).write_text(text, encoding="utf-8")
    return specs


def _config(tmp_path):
    cfg = tmp_path / "factory.yaml"
    cfg.write_text(yaml.safe_dump({
        "repo": ".",
        "state_db": ".osf/state.db",
        "models": {
            "build": {"provider": "scripted", "family": "alpha",
                      "responses": []},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": []},
        },
        "harness": {"name": "scripted", "writes": {}},
    }), encoding="utf-8")
    return cfg


def test_version_is_0526():
    assert __version__ == "0.5.31"


def test_regression_claim_without_red_on_base_flagged(tmp_path):
    specs = _bundle(tmp_path, {
        "a.md": _spec(criteria=_criteria(
            "regression test covers the trailing-dash bug")),
    })
    report = validate_spec_bundle(specs)
    assert report["verdict"] == "problems"
    problems = report["files"][0]["problems"]
    assert len(problems) == 1
    assert "criteria[0] claims a regression test" in problems[0]
    assert "red-on-base" in problems[0]
    assert "passes on the unfixed code proves nothing" in problems[0]


def test_bugfix_claim_without_evidence_flagged(tmp_path):
    specs = _bundle(tmp_path, {
        "a.md": _spec(criteria=_criteria(
            "bug fix is covered by a test")),
        "b.md": _spec("fix-002", criteria=_criteria(
            "bugfix test for empty input")),
    })
    report = validate_spec_bundle(specs)
    assert report["verdict"] == "problems"
    assert report["counts"]["problems"] == 2


def test_evidence_in_criterion_text_passes(tmp_path):
    specs = _bundle(tmp_path, {
        "a.md": _spec(criteria=_criteria(
            "regression test fails on base before the fix, "
            "passes with it")),
    })
    assert validate_spec_bundle(specs)["verdict"] == "clean"


def test_evidence_in_proof_section_passes(tmp_path):
    specs = _bundle(tmp_path, {
        "a.md": _spec(
            criteria=_criteria("regression test covers the bug"),
            how="The new test is red on base: it fails on the "
                "unfixed code and passes once the fix lands."),
    })
    assert validate_spec_bundle(specs)["verdict"] == "clean"


def test_failing_first_phrasings_pass(tmp_path):
    for i, phrase in enumerate([
            "failing-first, written before the fix",
            "the test fails without the fix",
            "without the fix the new test fails",
            "verified red before the change",
            "it failed on main before this change"]):
        specs = _bundle(tmp_path, {
            f"s{i}.md": _spec(f"fix-00{i}", criteria=_criteria(
                f"regression test — {phrase}")),
        })
        assert validate_spec_bundle(specs)["verdict"] == "clean", phrase
        (specs / f"s{i}.md").unlink()


def test_no_regression_claim_untouched(tmp_path):
    specs = _bundle(tmp_path, {
        "a.md": _spec(criteria=_criteria(
            "slugs have no trailing dash")),
        "b.md": _spec("fix-002"),
    })
    assert validate_spec_bundle(specs)["verdict"] == "clean"


def test_only_claiming_criterion_flagged(tmp_path):
    criteria = ("criteria:\n"
                "  - text: slugs are lowercase\n"
                "    proof: \"test:python -m pytest tests/ -q\"\n"
                "  - text: regression test for the dash bug\n"
                "    proof: \"test:python -m pytest tests/ -q\"\n")
    specs = _bundle(tmp_path, {"a.md": _spec(criteria=criteria)})
    problems = validate_spec_bundle(specs)["files"][0]["problems"]
    assert len(problems) == 1
    assert problems[0].startswith("criteria[1] claims")


def test_cli_exit_code_and_json(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "a.md": _spec(criteria=_criteria(
            "regression test covers the bug")),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "red-on-base" in out
    assert main(["-c", str(cfg), "validate", "--specs", str(specs),
                 "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "problems"
    assert "red-on-base" in \
        payload["bundle"]["files"][0]["problems"][0]
    # Static means static: no state DB created to answer.
    assert not (tmp_path / ".osf").exists()
