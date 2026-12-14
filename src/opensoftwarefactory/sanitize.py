"""Strip invisible Unicode from untrusted text at load and intake.

A spec is instructions a model will follow. Invisible characters
— Unicode tag characters (U+E0000–U+E007F), bidi overrides, and
zero-width joiners/spaces — can hide a second instruction set
inside text that looks clean to the human who approved it.
Sanitizing at the choke points where outside text enters the
factory — spec load and intake drafts — means hidden text never
reaches a prompt, and the strip count is recorded so the attempt
is visible, not silent.

Honest limit: this closes the invisible-character vector only.
Visible-text injection (a spec that plainly says the wrong
thing) is what the spec gate and human review are for.
"""

from __future__ import annotations

__all__ = ["sanitize_untrusted_text", "INVISIBLE_RANGES"]

# (low, high, label) inclusive codepoint ranges.
INVISIBLE_RANGES = (
    (0xE0000, 0xE007F, "unicode-tag"),
    (0x202A, 0x202E, "bidi-control"),
    (0x2066, 0x2069, "bidi-control"),
    (0x200B, 0x200D, "zero-width"),
    (0xFEFF, 0xFEFF, "zero-width"),
    (0x00AD, 0x00AD, "soft-hyphen"),
)


def _label(cp: int) -> str | None:
    for low, high, label in INVISIBLE_RANGES:
        if low <= cp <= high:
            return label
    return None


def sanitize_untrusted_text(text: str) -> tuple[str, dict[str, int]]:
    """Return (clean_text, {kind: count_stripped})."""
    counts: dict[str, int] = {}
    out = []
    for ch in text:
        label = _label(ord(ch))
        if label is None:
            out.append(ch)
        else:
            counts[label] = counts.get(label, 0) + 1
    return "".join(out), counts
