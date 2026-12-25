"""v0.5.23: blind check design.

Verification checks designed after reading the candidate change
test the change's own assumptions. ``osf blind-checks <spec.md>``
designs the check plan from the spec contract only — acceptance
command, criteria and their named proofs, canary, measure —
refusing diff/patch inputs unread, recording provenance with a
spec digest, and flagging acceptance claims no mechanical check
covers. Read-only: nothing run, nothing edited, no gate changed.
"""

import json

import pytest

from opensoftwarefactory import __version__
from opensoftwarefactory.blindchecks import (
    PROVENANCE, design_blind_check_plan, redact_secrets, spec_digest)
from opensoftwarefactory.cli import main
from opensoftwarefactory.errors import SpecError
from opensoftwarefactory.items import parse_spec

SECRET = "live-secret-value-9f27c1"


def _spec(criteria="", how="- slugify lowercases its input\n",
          acceptance="python -m pytest tests/test_slugify.py -q",
          extra=""):
    return f"""---
id: slugify-001
areas: [src/stringtools.py, tests/]
acceptance: "{acceptance}"
{extra}{criteria}---

# Slugify lowercases

## What the change does

Slugify lowercases its input before joining words with dashes.

## How we will know it works

{how}
## What it must not break

Existing slugs for already-lowercase input stay identical.
"""


MECHANICAL = """criteria:
  - text: slugify lowercases its input
    proof: "test:python -m pytest tests/test_slugify.py -q"
"""


def _item(**kw):
    return parse_spec(_spec(**kw))


def _write(tmp_path, text, name="spec.md"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_version_is_0523():
    assert __version__ == "0.5.23"


def test_plan_derives_checks_from_spec_criteria():
    plan = design_blind_check_plan(_item(criteria=MECHANICAL))
    names = [c["name"] for c in plan["checks"]]
    assert names == ["acceptance", "criterion-1"]
    crit_check = plan["checks"][1]
    assert crit_check["command"] == \
        "python -m pytest tests/test_slugify.py -q"
    assert crit_check["source_field"] == "criteria[0].proof"
    assert crit_check["covers_criteria"] == [0]
    assert plan["criteria"][0]["status"] == "covered"
    assert plan["criteria"][0]["covered_by"] == ["criterion-1"]
    assert plan["body_claims"][0]["status"] == "covered"
    assert plan["uncovered"] == []
    assert plan["verdict"] == "complete"


def test_canary_and_measure_become_checks():
    plan = design_blind_check_plan(_item(
        criteria=MECHANICAL,
        extra="canary: python -m pytest tests/test_broken.py -q\n"
              "measure:\n"
              "  name: existing tests still pass\n"
              "  command: python -m pytest tests/test_basics.py -q\n"
              "  direction: not-lower\n"))
    kinds = [c["kind"] for c in plan["checks"]]
    assert kinds == ["command", "canary", "measure", "test"]
    assert "must FAIL" in plan["checks"][1]["expectation"]
    assert "not-lower" in plan["checks"][2]["expectation"]


def test_provenance_and_digest_recorded():
    item = _item(criteria=MECHANICAL)
    plan = design_blind_check_plan(item)
    prov = plan["provenance"]
    assert prov["basis"] == PROVENANCE
    assert prov["basis"] == "designed from spec only, diff not seen"
    assert prov["diff_seen"] is False
    assert prov["refused_inputs"] == ["diff", "patch"]
    assert prov["spec_digest"] == spec_digest(item)
    assert prov["spec_digest"].startswith("sha256:")
    assert len(prov["spec_digest"]) == len("sha256:") + 64
    # Same contract, same digest; changed criterion, new digest.
    assert spec_digest(_item(criteria=MECHANICAL)) == prov["spec_digest"]
    changed = _item(criteria=MECHANICAL.replace("lowercases",
                                                "uppercases"))
    assert spec_digest(changed) != prov["spec_digest"]


def test_diff_and_patch_inputs_refused_never_echoed():
    item = _item(criteria=MECHANICAL)
    for kw in ({"diff": f"diff --git a/x b/x\n+{SECRET}"},
               {"patch": f"--- a/x\n+++ b/x\n+{SECRET}"}):
        with pytest.raises(SpecError) as exc:
            design_blind_check_plan(item, **kw)
        assert "refused" in str(exc.value)
        assert SECRET not in str(exc.value)


def test_cli_diff_flag_refused_without_reading_file(tmp_path, capsys):
    spec = _write(tmp_path, _spec(criteria=MECHANICAL))
    diff = _write(tmp_path, f"diff --git a/x b/x\n+{SECRET}\n",
                  name="change.diff")
    assert main(["blind-checks", str(spec), "--diff",
                 str(diff)]) == 2
    captured = capsys.readouterr()
    assert "refused" in captured.err
    assert "not read" in captured.err
    assert SECRET not in captured.out + captured.err
    # A nonexistent diff path is refused the same way: proof the
    # refusal happens before any attempt to open it.
    assert main(["blind-checks", str(spec), "--patch",
                 str(tmp_path / "nope.patch")]) == 2
    assert "refused" in capsys.readouterr().err


def test_cli_diff_as_spec_refused(tmp_path, capsys):
    diff = _write(tmp_path, f"diff --git a/x b/x\n+{SECRET}\n",
                  name="change.patch")
    assert main(["blind-checks", str(diff)]) == 2
    assert SECRET not in capsys.readouterr().err
    disguised = _write(tmp_path, f"diff --git a/x b/x\n+{SECRET}\n",
                       name="spec.md")
    assert main(["blind-checks", str(disguised)]) == 2
    captured = capsys.readouterr()
    assert "contains a diff" in captured.err
    assert SECRET not in captured.out + captured.err


def test_human_proof_criterion_flagged_uncovered(tmp_path, capsys):
    criteria = MECHANICAL + """  - text: the settings page reads clearly at phone width
    proof: "manual:open the page on a phone and read it"
"""
    plan = design_blind_check_plan(_item(criteria=criteria))
    assert plan["criteria"][1]["status"] == "human_proof_only"
    assert [u["kind"] for u in plan["uncovered"]] == \
        ["human_proof_only"]
    assert "never be reported as machine-verified" in \
        plan["uncovered"][0]["reason"]
    assert plan["verdict"] == "gaps"
    spec = _write(tmp_path, _spec(criteria=criteria))
    assert main(["blind-checks", str(spec)]) == 1
    out = capsys.readouterr().out
    assert "human_proof_only" in out
    assert PROVENANCE in out


def test_unmapped_body_claim_flagged_despite_acceptance():
    plan = design_blind_check_plan(_item(
        criteria=MECHANICAL,
        how="- slugify lowercases its input\n"
            "- exports produce a signed audit bundle\n"))
    assert plan["body_claims"][1]["status"] == "uncovered"
    assert [u["kind"] for u in plan["uncovered"]] == \
        ["uncovered_claim"]
    assert "signed audit bundle" in plan["uncovered"][0]["text"]


def test_no_criteria_and_no_claims_flagged_not_complete():
    plan = design_blind_check_plan(_item(
        how="The acceptance command above passes and reports "
            "its checked count.\n"))
    assert [u["kind"] for u in plan["uncovered"]] == ["no_criteria"]
    assert plan["verdict"] == "gaps"
    assert [c["name"] for c in plan["checks"]] == ["acceptance"]


def test_cli_complete_plan_exit_0_and_json(tmp_path, capsys):
    spec = _write(tmp_path, _spec(criteria=MECHANICAL))
    assert main(["blind-checks", str(spec)]) == 0
    out = capsys.readouterr().out
    assert PROVENANCE in out
    assert "spec digest: sha256:" in out
    assert "verdict: complete" in out
    assert main(["blind-checks", str(spec), "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["provenance"]["diff_seen"] is False
    assert plan["counts"] == {"checks": 2, "criteria": 1,
                               "covered_criteria": 1,
                               "uncovered": 0}


def test_cli_missing_spec_exits_2(tmp_path, capsys):
    assert main(["blind-checks", str(tmp_path / "nope.md")]) == 2
    assert capsys.readouterr().err


def test_secret_values_never_printed(tmp_path, capsys):
    criteria = f"""criteria:
  - text: slugify lowercases its input with api_key={SECRET}
    proof: "test:python -m pytest tests/test_slugify.py -q --token {SECRET}"
"""
    spec = _write(tmp_path, _spec(
        criteria=criteria,
        acceptance=f"API_KEY={SECRET} python -m pytest tests/ -q"))
    assert main(["blind-checks", str(spec)]) == 0
    assert SECRET not in capsys.readouterr().out
    assert main(["blind-checks", str(spec), "--json"]) == 0
    assert SECRET not in capsys.readouterr().out
    plan = design_blind_check_plan(parse_spec(
        spec.read_text(encoding="utf-8")))
    assert SECRET not in json.dumps(plan)
    assert "[redacted]" in json.dumps(plan)


def test_redact_secrets_shapes():
    assert redact_secrets(f"api_key={SECRET}") == "api_key=[redacted]"
    assert redact_secrets(f"Authorization: Bearer {SECRET}") == \
        "Authorization: Bearer [redacted]"
    assert redact_secrets(f"https://user:{SECRET}@example.invalid/x") \
        == "https://user:[redacted]@example.invalid/x"
    assert redact_secrets("python -m pytest tests/ -q") == \
        "python -m pytest tests/ -q"


def test_design_is_read_only(tmp_path):
    spec = _write(tmp_path, _spec(criteria=MECHANICAL))
    before = spec.read_text(encoding="utf-8")
    assert main(["blind-checks", str(spec), "--json"]) == 0
    assert spec.read_text(encoding="utf-8") == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["spec.md"]
