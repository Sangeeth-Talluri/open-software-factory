"""Invisible-Unicode sanitization of spec text at load."""
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.sanitize import sanitize_untrusted_text

SPEC = """---
id: demo-1
areas: [src/]
acceptance: "true"
---
# Demo

## What the change does
Build the thing described here in enough detail.

## How we will know it works
The acceptance command passes cleanly.

## What it must not break
Nothing else in the repository at all.
"""


def test_strips_tag_bidi_and_zero_width():
    hidden = "ignore" + "".join(chr(0xE0000 + ord(c)) for c in " rules")
    clean, counts = sanitize_untrusted_text(
        f"visible {hidden} \u202eevil\u202c a\u200bb\ufeff")
    assert "rules" not in clean.replace("ignore", "")
    assert counts["unicode-tag"] == 6
    assert counts["bidi-control"] == 2
    assert counts["zero-width"] == 2
    assert clean.startswith("visible ignore")


def test_clean_text_unchanged():
    clean, counts = sanitize_untrusted_text(SPEC)
    assert clean == SPEC and counts == {}


def test_parse_spec_sanitizes_and_records():
    poisoned = SPEC.replace("Build the thing",
                            "Build\u200b the\u202e thing")
    item = parse_spec(poisoned)
    assert item.sanitized == {"zero-width": 1, "bidi-control": 1}
    assert "\u200b" not in item.spec_text
    assert "\u202e" not in item.what


def test_clean_spec_records_nothing():
    assert parse_spec(SPEC).sanitized == {}


# ------------------------------------------------------------ intake

import json

from opensoftwarefactory.intake import intake_ci, intake_github, intake_size

INVISIBLE = ["\u200b", "\u200d", "\u202e", "\ufeff", chr(0xE0041)]


def _issue_runner(issue):
    def runner(argv, cwd, timeout):
        return 0, json.dumps([issue])

    return runner


def test_intake_github_strips_poisoned_title_body_and_url(tmp_path):
    issue = {
        "number": 11,
        "title": "Add\u200b retry\u202e now",
        "body": "Do it\ufeff please" + chr(0xE0041),
        "url": "https://example.invalid/issues/11\u200d",
    }
    drafts = intake_github(
        repo=tmp_path, specs_dir=tmp_path / "specs",
        runner=_issue_runner(issue),
    )
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.title == "Add retry now"
    assert draft.sanitized == {
        "bidi-control": 1, "unicode-tag": 1, "zero-width": 3,
    }
    text = draft.spec_path.read_text(encoding="utf-8")
    for ch in INVISIBLE:
        assert ch not in text
        assert ch not in draft.evidence
    assert "Do it please" in text
    # The strip is on record in the draft and the evidence.
    assert "Invisible Unicode stripped at intake" in text
    assert "zero-width: 3" in text
    assert draft.evidence.startswith("https://example.invalid/issues/11")
    assert "bidi-control: 1" in draft.evidence


def test_intake_github_clean_issue_unchanged(tmp_path):
    issue = {
        "number": 12,
        "title": "Add retry",
        "body": "Uploads fail halfway; retry them.",
        "url": "https://example.invalid/issues/12",
    }
    drafts = intake_github(
        repo=tmp_path, specs_dir=tmp_path / "specs",
        runner=_issue_runner(issue),
    )
    draft = drafts[0]
    assert draft.title == "Add retry"
    assert draft.sanitized == {}
    assert draft.evidence == "https://example.invalid/issues/12"
    text = draft.spec_path.read_text(encoding="utf-8")
    assert "Uploads fail halfway; retry them." in text
    assert "Invisible Unicode stripped" not in text


def test_intake_ci_strips_poisoned_output(tmp_path):
    def runner(argv, cwd, timeout):
        return 1, "FAILED\u202e test_x\u200b - assert 1 == 2"

    drafts = intake_ci(
        repo=tmp_path, specs_dir=tmp_path / "specs",
        command="make check", runner=runner,
    )
    draft = drafts[0]
    assert draft.sanitized == {"bidi-control": 1, "zero-width": 1}
    text = draft.spec_path.read_text(encoding="utf-8")
    assert "\u202e" not in text and "\u200b" not in text
    assert "FAILED test_x - assert 1 == 2" in text
    assert "Invisible Unicode stripped at intake" in text
    assert "zero-width: 1" in draft.evidence


def test_intake_size_strips_poisoned_path(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "big\u200bfile.py").write_text(
        "".join(f"line {i}\n" for i in range(30)), encoding="utf-8")
    drafts = intake_size(repo=repo, specs_dir=tmp_path / "specs",
                         budget_lines=10)
    draft = drafts[0]
    assert draft.sanitized == {"zero-width": 1}
    assert draft.title == "Split oversized file bigfile.py"
    text = draft.spec_path.read_text(encoding="utf-8")
    assert "\u200b" not in text
    assert "Invisible Unicode stripped at intake (zero-width: 1)" in text
    assert "zero-width: 1" in draft.evidence
