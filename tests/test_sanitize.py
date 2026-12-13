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
