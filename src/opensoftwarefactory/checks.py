"""Checks that prove they checked something.

Two rules from the Copilot Cowork factory, implemented literally:

1. **Every check reports how many items it checked.** A check that
   ran over 0 items FAILS, even if its exit code was 0. (Their
   formatting check was handed an empty file list and stayed green;
   their fixture replay asserts the case count before comparing.)
2. **Every check can be made to fail on purpose.** A check may declare
   a *canary*: a command that runs the same checking machinery against
   a deliberately broken input. If the canary does not fail, the check
   itself is broken and its passes mean nothing.

And the bug that taught them rule 1: a shell pipeline returns the
exit code of its LAST command (``lint | tail -1`` always passes).
So commands here are argv lists run directly with subprocess — never
through a shell, never through a pipe. There is no way to write a
pipeline in this API.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# Default patterns for extracting "how many did you check" from a
# check's output, tried in order. A check can override with its own.
DEFAULT_COUNT_PATTERNS = (
    r"(\d+)\s+passed",            # pytest: "3 passed"
    r"(\d+)\s+tests?\s+ran",      # unittest-ish
    r"checked\s+(\d+)",           # explicit "checked 12"
    r"(\d+)\s+files?\s+checked",  # explicit "12 files checked"
    r"(\d+)\s+cases?",            # fixture replays: "48 cases"
)


@dataclass
class CheckSpec:
    name: str
    command: list[str]
    # Minimum items the check must report having checked. 1 by default:
    # a check over nothing is a failed check.
    min_checked: int = 1
    count_patterns: tuple[str, ...] = DEFAULT_COUNT_PATTERNS
    # Canary: argv run against a deliberately broken input. The canary
    # MUST fail (non-zero exit). If it passes, the check is broken.
    canary_command: list[str] | None = None
    timeout: float = 600.0

    @classmethod
    def from_string(cls, name: str, command: str, **kw) -> "CheckSpec":
        return cls(name=name, command=shlex.split(command), **kw)


@dataclass
class CheckResult:
    name: str
    exit_code: int | None
    checked_count: int | None
    passed: bool
    output: str = ""
    reason: str = ""
    canary: "CheckResult | None" = None

    @property
    def signature(self) -> str:
        """Stable failure signature, for the circuit breaker. Includes
        a digest of the output tail so two *different* failures that
        share an exit code do not count as the same failure.

        Volatile timing text is normalized before digesting
        (v0.5.18): a test runner's summary duration (``1 failed
        in 0.13s``) changes on every run, so digesting it raw
        made the *same* failure look different each attempt and
        the breaker counted past its limit. Only the duration is
        normalized — the failure text itself still distinguishes
        different failures."""
        if self.passed:
            return ""
        import hashlib
        tail = _normalize_volatile(self.output[-500:])
        digest = hashlib.sha1(tail.encode("utf-8")).hexdigest()[:8]
        return f"{self.name}:{self.reason or self.exit_code}:{digest}"


# Runner-summary durations: "in 0.13s", "in 65.32s (0:01:05)".
_VOLATILE_DURATION = re.compile(
    r"\bin \d+(?:\.\d+)?s(?: \(\d+:\d{2}:\d{2}\))?")


def _normalize_volatile(text: str) -> str:
    """Replace volatile timing text with a placeholder so a
    failure signature is stable across identical re-runs."""
    return _VOLATILE_DURATION.sub("in <duration>", text)


def extract_checked_count(output: str, patterns=DEFAULT_COUNT_PATTERNS) -> int | None:
    """Pull the checked-count out of a check's output.

    For pytest-style summaries, 'passed' + 'failed' + 'error' counts
    are summed when several appear on the summary line, so a run of
    '2 passed, 1 failed' reports 3 checked, not 2.
    """
    total = 0
    found = False
    for pat in (r"(\d+)\s+passed", r"(\d+)\s+failed", r"(\d+)\s+errors?"):
        m = re.search(pat, output)
        if m:
            total += int(m.group(1))
            found = True
    if found:
        return total
    for pat in patterns:
        if pat in (r"(\d+)\s+passed",):
            continue  # already covered by the summing pass above
        m = re.search(pat, output)
        if m:
            return int(m.group(1))
    return None


def run_command(argv: list[str], cwd: Path, timeout: float = 600.0) -> tuple[int | None, str]:
    """Run argv directly. No shell, no pipes: the exit code you get is
    the command's own. Returns (exit_code, combined_output)."""
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or ""
    except FileNotFoundError:
        return None, f"command not found: {argv[0]}"
    except subprocess.TimeoutExpired as exc:
        return None, f"timed out after {timeout}s\n{exc.output or ''}"


def run_check(spec: CheckSpec, cwd: Path, *, run_canary: bool = True) -> CheckResult:
    """Run a check (and its canary first, if declared)."""
    canary_result = None
    if run_canary and spec.canary_command:
        code, out = run_command(spec.canary_command, cwd, spec.timeout)
        canary_ok = code not in (0, None)  # canary MUST fail
        canary_result = CheckResult(
            name=f"{spec.name} (canary)",
            exit_code=code,
            checked_count=None,
            passed=canary_ok,
            output=out[-2000:],
            reason="" if canary_ok else "canary did not fail — the check itself is broken",
        )
        if not canary_ok:
            return CheckResult(
                name=spec.name,
                exit_code=None,
                checked_count=None,
                passed=False,
                output=out[-2000:],
                reason="canary passed: this check cannot be trusted",
                canary=canary_result,
            )

    code, out = run_command(spec.command, cwd, spec.timeout)
    count = extract_checked_count(out, spec.count_patterns)
    if code is None and "timed out" in out:
        passed, reason = False, f"timed out after {spec.timeout}s (killed; recorded as a failure)"
    elif code is None:
        passed, reason = False, out.strip().splitlines()[-1] if out.strip() else "command failed to run"
    elif code != 0:
        passed, reason = False, f"exit code {code}"
    elif count is None:
        passed, reason = False, "check did not report how many items it checked"
    elif count < spec.min_checked:
        passed, reason = False, f"checked {count} items (< minimum {spec.min_checked}): a check over nothing proves nothing"
    else:
        passed, reason = True, ""
    return CheckResult(
        name=spec.name,
        exit_code=code,
        checked_count=count,
        passed=passed,
        output=out[-4000:],
        reason=reason,
        canary=canary_result,
    )
