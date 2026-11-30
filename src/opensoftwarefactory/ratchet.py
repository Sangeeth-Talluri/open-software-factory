"""The ratchet: recorded exceptions that can only ever shrink.

From the Copilot Cowork factory article: every team accumulates
standing exceptions — files exempt from a lint rule, known-bad cases
a check is allowed to skip, legacy modules excused from a standard.
The ratchet is how those exceptions are kept from quietly growing:

- **One file per exception.** Each exception is a single file in a
  directory, so the count is just the number of files, every entry
  is individually reviewable in a diff, and adding one is a visible
  act — never an edit to a number in a config file.
- **The allowed count can only go down.** A *baseline* file records
  how many exceptions are currently tolerated. Lowering the baseline
  (as exceptions are fixed and their files deleted) is always
  allowed; raising it is refused with :class:`RatchetError`. To
  tolerate a genuinely new exception a human must first make the
  case for it — the gate will not silently absorb it.
- **No baseline, no block.** When no baseline has been recorded yet,
  :meth:`Ratchet.check` reports the count but passes: the ratchet
  informs before it enforces, so adopting it never breaks a build on
  day one. Recording the first baseline is the human's opt-in.
"""

from __future__ import annotations

import re
from pathlib import Path

from .errors import RatchetError


def _slugify(name: str, *, fallback: str = "exception") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or fallback


class Ratchet:
    """A one-way gate over a directory of exception files."""

    def __init__(self, exceptions_dir: Path, baseline_file: Path):
        self.exceptions_dir = Path(exceptions_dir)
        self.baseline_file = Path(baseline_file)

    def current_count(self) -> int:
        """Number of exception entries: regular files in the
        exceptions directory, excluding dotfiles. A missing
        directory counts as 0."""
        if not self.exceptions_dir.is_dir():
            return 0
        return sum(
            1
            for entry in self.exceptions_dir.iterdir()
            if entry.is_file() and not entry.name.startswith(".")
        )

    def baseline(self) -> int | None:
        """The recorded baseline, or None when no baseline file
        exists or its content is not a plain integer."""
        try:
            raw = self.baseline_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def check(self) -> tuple[bool, int, int | None]:
        """(passes, current_count, baseline).

        Passes when the current count is at or below the baseline.
        When no baseline is recorded yet, returns ``(True, count,
        None)``: the gate reports the count but does not block.
        """
        count = self.current_count()
        base = self.baseline()
        if base is None:
            return (True, count, None)
        return (count <= base, count, base)

    def set_baseline(self, n: int) -> int:
        """Record ``n`` as the new baseline and return it.

        The first-ever set is allowed at any ``n``. Once a baseline
        exists, ``n`` may only stay the same or go down — raising it
        raises :class:`RatchetError`.
        """
        base = self.baseline()
        if base is not None and n > base:
            raise RatchetError(
                f"ratchet baseline can only go down: current {base}, refused {n}"
            )
        self.baseline_file.parent.mkdir(parents=True, exist_ok=True)
        self.baseline_file.write_text(f"{n}\n", encoding="utf-8")
        return n

    def lower_to_current(self) -> int:
        """Tighten the baseline to the current count.

        With an existing baseline this records
        ``min(current, baseline)`` (so it never raises the baseline);
        with none, it records the current count as the first
        baseline.
        """
        count = self.current_count()
        base = self.baseline()
        if base is None:
            return self.set_baseline(count)
        return self.set_baseline(min(count, base))

    def add_exception(self, name: str, text: str) -> Path:
        """Write one exception entry — a single file named by the
        slugified ``name`` — and return its path."""
        self.exceptions_dir.mkdir(parents=True, exist_ok=True)
        path = self.exceptions_dir / _slugify(name)
        path.write_text(text, encoding="utf-8")
        return path
