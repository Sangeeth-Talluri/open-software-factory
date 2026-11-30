"""Behavior fixtures — the migration practice from the article,
as a check type (v0.4, see docs/RETROSPECTIVE.md §1.24–1.27).

Record what a piece of code *does*: run a command over declared
inputs and store the outputs as a golden JSON file. Later — after a
refactor, a port, a rewrite — replay the same inputs against the
new implementation and diff. The new code is equivalent exactly
where the outputs match.

Honesty rules, same as every other check in this project:

* A fixture that replays **zero cases fails** — a check over
  nothing proves nothing.
* **Nobody edits a fixture by hand.** The file carries a SHA-256
  over its contents (command, cases, known gaps, gaps baseline);
  check mode verifies the hash before replaying anything. A
  mismatch means the file was edited outside the sanctioned
  commands, and the check fails saying so.
* Where the new code is *allowed* to differ, the case goes on the
  ``known_gaps`` list via ``osf fixture gap`` (which re-hashes).
  Divergences on the list are reported, not failures; divergences
  off it fail. The list **can only shrink**: ``gaps_baseline``
  records its sanctioned size and only ever moves down — the
  ratchet pattern from the ratchet gate.

The behavior command receives each case's input on stdin and
writes the behavior to stdout; the exit code is part of the
recorded behavior.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import FixtureError

FIXTURE_VERSION = 1
_DEFAULT_TIMEOUT = 120.0


@dataclass
class FixtureCheckResult:
    """Mirrors checks.CheckResult's shape so the factory can treat
    a fixture replay like any other check."""

    name: str = "fixture"
    passed: bool = False
    checked_count: int = 0
    reason: str = ""
    output: str = ""
    divergences: list[str] = field(default_factory=list)
    gaps_hit: list[str] = field(default_factory=list)


def _canonical(fixture: dict) -> str:
    payload = {
        "command": fixture.get("command"),
        "cases": fixture.get("cases"),
        "known_gaps": fixture.get("known_gaps"),
        "gaps_baseline": fixture.get("gaps_baseline"),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _hash(fixture: dict) -> str:
    return hashlib.sha256(_canonical(fixture).encode("utf-8")).hexdigest()


def _run_behavior(command: list[str], input_text: str, cwd: Path | None,
                  timeout: float) -> tuple[str, int]:
    try:
        proc = subprocess.run(
            command, input=input_text, capture_output=True, text=True,
            cwd=str(cwd) if cwd else None, timeout=timeout)
    except FileNotFoundError as exc:
        raise FixtureError(f"fixture command not found: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise FixtureError(
            f"fixture command timed out after {timeout}s: {command}") from exc
    return proc.stdout, proc.returncode


def record_fixture(path: str | Path, command: list[str],
                   cases: list[tuple[str, str]], *,
                   cwd: str | Path | None = None,
                   timeout: float = _DEFAULT_TIMEOUT) -> dict:
    """Run `command` over each (name, input) case and write the
    golden file. Returns the fixture dict. Recording zero cases is
    refused: a fixture over nothing proves nothing."""
    if not command:
        raise FixtureError("a fixture needs a behavior command")
    if not cases:
        raise FixtureError(
            "refusing to record a fixture with zero cases: "
            "a check over nothing proves nothing")
    names = [name for name, _ in cases]
    if len(set(names)) != len(names):
        raise FixtureError("fixture case names must be unique")
    workdir = Path(cwd) if cwd else None
    recorded = []
    for name, input_text in cases:
        output, exit_code = _run_behavior(command, input_text, workdir, timeout)
        recorded.append({"name": name, "input": input_text,
                         "output": output, "exit_code": exit_code})
    fixture = {
        "version": FIXTURE_VERSION,
        "command": list(command),
        "cases": recorded,
        "known_gaps": [],
        "gaps_baseline": None,
    }
    fixture["sha256"] = _hash(fixture)
    _write(path, fixture)
    return fixture


def _write(path: str | Path, fixture: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")


def load_fixture(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise FixtureError(f"fixture file not found: {p}")
    try:
        fixture = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FixtureError(f"fixture file is not valid JSON: {p}: {exc}") from exc
    if not isinstance(fixture, dict) or "cases" not in fixture \
            or "command" not in fixture or "sha256" not in fixture:
        raise FixtureError(f"fixture file is missing required fields: {p}")
    return fixture


def check_fixture(path: str | Path, *,
                  cwd: str | Path | None = None,
                  timeout: float = _DEFAULT_TIMEOUT) -> FixtureCheckResult:
    """Replay a recorded fixture against the current code.

    Fails (passed=False) when: the stored hash doesn't match the
    file's contents (hand-edited), the fixture has zero cases, the
    known-gaps list exceeds its baseline, or any case not on the
    gaps list diverges. Divergences on the gaps list are reported
    in `gaps_hit`, never silently ignored.
    """
    fixture = load_fixture(path)
    result = FixtureCheckResult(name=f"fixture:{Path(path).name}")
    if fixture["sha256"] != _hash(fixture):
        result.reason = (
            "fixture file does not match its recorded hash — it was "
            "edited by hand; re-record it or restore it (sanctioned "
            "edits go through `osf fixture gap`/`ungap`)")
        return result
    cases = fixture["cases"]
    result.checked_count = len(cases)
    if not cases:
        result.reason = "fixture replays zero cases: a check over nothing proves nothing"
        return result
    gaps = [str(g) for g in fixture.get("known_gaps") or []]
    baseline = fixture.get("gaps_baseline")
    if baseline is not None and len(gaps) > int(baseline):
        result.reason = (
            f"known gaps ({len(gaps)}) exceed the recorded baseline "
            f"({baseline}): the gaps list may only shrink")
        return result
    workdir = Path(cwd) if cwd else None
    lines = []
    for case in cases:
        output, exit_code = _run_behavior(
            fixture["command"], case["input"], workdir, timeout)
        if output == case["output"] and exit_code == case["exit_code"]:
            lines.append(f"case {case['name']}: match")
            continue
        note = (f"case {case['name']}: recorded exit {case['exit_code']} "
                f"output {case['output']!r}; replayed exit {exit_code} "
                f"output {output!r}")
        if case["name"] in gaps:
            result.gaps_hit.append(case["name"])
            lines.append(note + " (known gap)")
        else:
            result.divergences.append(case["name"])
            lines.append(note)
    result.output = "\n".join(lines)
    if result.divergences:
        result.reason = (
            f"{len(result.divergences)} case(s) diverged: "
            + ", ".join(result.divergences))
        return result
    result.passed = True
    if result.gaps_hit:
        result.reason = (
            f"all {len(cases)} case(s) accounted for; "
            f"{len(result.gaps_hit)} known gap(s) remain: "
            + ", ".join(result.gaps_hit))
    else:
        result.reason = f"all {len(cases)} case(s) replay exactly"
    return result


def add_gap(path: str | Path, case_name: str) -> dict:
    """Sanctioned edit: put a case on the known-gaps list and
    re-hash. The case must exist and not already be listed."""
    fixture = load_fixture(path)
    if fixture["sha256"] != _hash(fixture):
        raise FixtureError("fixture hash mismatch: refusing to edit a "
                           "hand-edited fixture; re-record or restore it first")
    names = [c["name"] for c in fixture["cases"]]
    if case_name not in names:
        raise FixtureError(f"no fixture case named {case_name!r}")
    gaps = fixture.setdefault("known_gaps", [])
    if case_name in gaps:
        raise FixtureError(f"case {case_name!r} is already a known gap")
    gaps.append(case_name)
    fixture["sha256"] = _hash(fixture)
    _write(path, fixture)
    return fixture


def remove_gap(path: str | Path, case_name: str) -> dict:
    """Sanctioned edit: take a case off the known-gaps list (the
    behavior now matches, or the divergence is being faced) and
    re-hash."""
    fixture = load_fixture(path)
    if fixture["sha256"] != _hash(fixture):
        raise FixtureError("fixture hash mismatch: refusing to edit a "
                           "hand-edited fixture; re-record or restore it first")
    gaps = fixture.setdefault("known_gaps", [])
    if case_name not in gaps:
        raise FixtureError(f"case {case_name!r} is not a known gap")
    gaps.remove(case_name)
    fixture["sha256"] = _hash(fixture)
    _write(path, fixture)
    return fixture


def set_gaps_baseline(path: str | Path) -> dict:
    """Record the current gaps count as the baseline. The baseline
    may only ever move down (the ratchet rule): setting it when the
    list has *grown* past the recorded baseline is refused."""
    fixture = load_fixture(path)
    if fixture["sha256"] != _hash(fixture):
        raise FixtureError("fixture hash mismatch: refusing to edit a "
                           "hand-edited fixture; re-record or restore it first")
    count = len(fixture.get("known_gaps") or [])
    current = fixture.get("gaps_baseline")
    if current is not None and count > int(current):
        raise FixtureError(
            f"known gaps grew from {current} to {count}: the baseline "
            "may only shrink — fix a gap or face the divergence")
    fixture["gaps_baseline"] = count
    fixture["sha256"] = _hash(fixture)
    _write(path, fixture)
    return fixture
