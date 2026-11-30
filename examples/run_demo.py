#!/usr/bin/env python3
"""End-to-end demo of OpenSoftwareFactory — no API keys needed.

Builds a small sample git repo with a buggy `slugify`, then runs the
SAME work item through the factory twice with two different scripted
harnesses:

1. A real fix + tests that actually test it  -> verdict: KEPT
   (committed on branch osf/slugify-001-1 in the sample repo)
2. A cosmetic "fix" + a test that passes with or without it
   -> verdict: REJECTED by the revert test

Run:  python examples/run_demo.py
Output goes to a temp directory (printed at the end) so you can
inspect the sample repo, the state DB, and the run reports.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.models import ScriptedProvider

PY = sys.executable

BUGGY = '''\
import re


def slugify(text):
    # BUG: does not lowercase, does not strip punctuation.
    return re.sub(r"\\s+", "-", text.strip())
'''

GOOD = '''\
import re


def slugify(text):
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")
'''

COSMETIC = '''\
import re


def slugify(text):
    # BUG (unchanged): does not lowercase, does not strip punctuation.
    return re.sub(r"\\s+", "-", text.strip())


def slugify_v2_placeholder(text):
    return slugify(text)
'''

REAL_TESTS = '''\
from stringtools import slugify


def test_lowercases():
    assert slugify("Hello World") == "hello-world"


def test_strips_punctuation():
    assert slugify("Hello, World!") == "hello-world"


def test_collapses_separators():
    assert slugify("a  --  b") == "a-b"
'''

WEAK_TESTS = '''\
from stringtools import slugify


def test_returns_hyphenated_string():
    out = slugify("Hello World")
    assert isinstance(out, str)
    assert out == "Hello-World"
'''

BASICS_TESTS = '''\
from basics import add


def test_add_small():
    assert add(1, 2) == 3


def test_add_zero():
    assert add(0, 0) == 0


def test_add_negative():
    assert add(-1, 1) == 0
'''

SPEC = f"""\
---
id: slugify-001
title: Fix slugify
areas:
  - stringtools.py
  - tests/
acceptance: "{PY} -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
max_attempts: 3
same_failure_limit: 3
measure:
  name: existing basics tests still pass
  command: "{PY} -m pytest tests/test_basics.py -q"
  count_regex: "(\\\\d+) passed"
  direction: not-lower
---

# Fix slugify

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world".

## How we will know it works

New tests in tests/test_stringtools.py assert the lowercased,
punctuation-free output for several inputs.

## What it must not break

The existing basics module and its three tests keep passing.
"""


def git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def build_sample_repo(root: Path) -> Path:
    repo = root / "sample-repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    (repo / "basics.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "stringtools.py").write_text(BUGGY)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_basics.py").write_text(BASICS_TESTS)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "init: basics + buggy slugify")
    return repo


def make_factory(root: Path, repo: Path, harness, label: str) -> Factory:
    config = FactoryConfig(
        repo=repo,
        workspace_root=root / label / "workspaces",
        state_db=root / label / "state.db",
        reports_dir=root / label / "reports",
        rules_dir=None,
        human_only=["deploy", "change-config"],
    )
    return Factory(
        config,
        build_provider=ScriptedProvider([], family="scripted-build"),
        critic_provider=ScriptedProvider(
            ['{"findings": [{"severity": "advisory", '
             '"message": "consider a docstring for slugify"}]}'],
            family="scripted-critic"),
        harness=harness,
    )


def show(factory: Factory, outcome, label: str):
    print(f"\n=== {label} ===")
    print(f"verdict: {outcome.verdict}  (run {outcome.run_id}, attempts {outcome.attempts})")
    print(f"detail:  {outcome.detail}")
    if outcome.branch:
        print(f"branch:  {outcome.branch}")
    print(f"report:  {outcome.report_path}")
    for c in factory.store.run_checks(outcome.run_id):
        print(f"  check {c['name']:<12} exit={c['exit_code']} "
              f"checked={c['checked_count']} passed={bool(c['passed'])}")
    for e in factory.store.run_events(outcome.run_id):
        if e["stage"] in ("critic", "measure"):
            print(f"  event {e['stage']}/{e['kind']}: {e['detail']}")


def main() -> int:
    os.environ.setdefault("GIT_AUTHOR_NAME", "OSF Demo")
    os.environ.setdefault("GIT_AUTHOR_EMAIL", "demo@example.com")
    os.environ.setdefault("GIT_COMMITTER_NAME", "OSF Demo")
    os.environ.setdefault("GIT_COMMITTER_EMAIL", "demo@example.com")

    root = Path(tempfile.mkdtemp(prefix="osf-demo-"))
    repo = build_sample_repo(root)
    item = parse_spec(SPEC)
    print(f"sample repo: {repo} (buggy slugify committed)")
    print(f"work item:   {item.id} — {item.title}")

    good = make_factory(root, repo, ScriptedHarness({
        "stringtools.py": GOOD,
        "tests/test_stringtools.py": REAL_TESTS,
    }, proposed_rule="Lowercase before stripping punctuation in slugify."),
        "kept-run")
    show(good, good.run_item(item), "RUN 1: real fix + real tests")

    cosmetic = make_factory(root, repo, ScriptedHarness({
        "stringtools.py": COSMETIC,
        "tests/test_stringtools.py": WEAK_TESTS,
    }), "rejected-run")
    show(cosmetic, cosmetic.run_item(item),
         "RUN 2: cosmetic fix + test that proves nothing")

    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list", "osf/*"],
                              capture_output=True, text=True).stdout.strip()
    print(f"\nosf branches left in the sample repo: {branches or '(none)'}")
    print(f"demo artifacts: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
