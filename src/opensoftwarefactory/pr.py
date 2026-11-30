"""The PR stage (v0.4, docs/RETROSPECTIVE.md §2.1).

After a keep verdict, the factory may open a pull request for the
kept branch via the `gh` CLI:

    pr:
      enabled: true     # default false
      draft: true
      base: main

Boundaries, stated plainly:

* The factory **never merges**. Merging stays on the human-only
  list; no code path in this project calls `gh pr merge`.
* A PR failure never changes the verdict. The change is kept; the
  PR is a courtesy on top of it. Failures are recorded as run
  events, not verdicts.
* `gh` missing → the stage reports itself unavailable (a run
  event), it does not crash the run.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .errors import PRError, PRUnavailable


def _default_runner(argv: list[str], cwd: Path) -> tuple[int, str, str]:
    proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                          timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def open_pr(repo: str | Path, branch: str, title: str, body: str, *,
            draft: bool = True, base: str = "main",
            runner=None) -> str:
    """Open a PR for `branch` in `repo`; returns the PR URL.

    `runner(argv, cwd) -> (code, stdout, stderr)` is injectable for
    tests; the default shells out to `gh`.
    """
    if shutil.which("gh") is None and runner is None:
        raise PRUnavailable(
            "the `gh` CLI is not installed, so no PR can be opened "
            "(install GitHub CLI or disable the pr stage)")
    argv = ["gh", "pr", "create", "--head", branch, "--base", base,
            "--title", title, "--body", body]
    if draft:
        argv.append("--draft")
    run = runner or _default_runner
    code, stdout, stderr = run(argv, Path(repo))
    if code != 0:
        raise PRError(
            f"`gh pr create` failed (exit {code}): "
            f"{(stderr or stdout or '').strip()[:300]}")
    for line in (stdout or "").splitlines():
        line = line.strip()
        if line.startswith("http://") or line.startswith("https://"):
            return line
    raise PRError(
        f"`gh pr create` succeeded but printed no PR URL: "
        f"{(stdout or '').strip()[:200]}")
