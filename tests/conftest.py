import os
import subprocess
import sys
from pathlib import Path

import pytest

from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.models import ScriptedProvider

PY = sys.executable

BUGGY_STRINGTOOLS = '''\
import re


def slugify(text):
    # BUG: does not lowercase, does not strip punctuation.
    return re.sub(r"\\s+", "-", text.strip())
'''

GOOD_STRINGTOOLS = '''\
import re


def slugify(text):
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")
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

# Passes against BOTH the buggy and the "fixed" module: proves nothing.
WEAK_TESTS = '''\
from stringtools import slugify


def test_returns_hyphenated_string():
    out = slugify("Hello World")
    assert isinstance(out, str)
    assert out == "Hello-World"
'''

BASICS = "def add(a, b):\n    return a + b\n"

BASICS_TESTS = '''\
from basics import add


def test_add_small():
    assert add(1, 2) == 3


def test_add_zero():
    assert add(0, 0) == 0


def test_add_negative():
    assert add(-1, 1) == 0
'''


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "OSF Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "osf-test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "OSF Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "osf-test@example.com")


def _git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path) -> Path:
    """A small git repo: basics.py (3 passing tests) + buggy stringtools."""
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", str(r)], check=True, capture_output=True)
    (r / "basics.py").write_text(BASICS)
    (r / "stringtools.py").write_text(BUGGY_STRINGTOOLS)
    (r / "tests").mkdir()
    (r / "tests" / "test_basics.py").write_text(BASICS_TESTS)
    _git(r, "add", "-A")
    _git(r, "commit", "-m", "init")
    return r


def spec_text(*, item_id="slugify-001", title="Fix slugify",
              areas=("stringtools.py", "tests/"),
              acceptance=f"{PY} -m pytest tests/test_stringtools.py -q",
              test_paths=("tests/",), max_attempts=3, same_failure_limit=3,
              human_only=(), measure=True) -> str:
    fm = [
        "---",
        f"id: {item_id}",
        f"title: {title}",
        "areas:",
        *[f"  - {a}" for a in areas],
        f"acceptance: \"{acceptance}\"",
        "test_paths:",
        *[f"  - {t}" for t in test_paths],
        f"max_attempts: {max_attempts}",
        f"same_failure_limit: {same_failure_limit}",
    ]
    if human_only:
        fm.append("human_only:")
        fm += [f"  - {h}" for h in human_only]
    if measure:
        fm += [
            "measure:",
            "  name: existing basics tests still pass",
            f"  command: \"{PY} -m pytest tests/test_basics.py -q\"",
            "  count_regex: \"(\\\\d+) passed\"",
            "  direction: not-lower",
        ]
    fm.append("---")
    body = f"""# {title}

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world".

## How we will know it works

New tests in tests/test_stringtools.py assert the lowercased,
punctuation-free output for several inputs.

## What it must not break

The existing basics module and its three tests keep passing.
"""
    return "\n".join(fm) + "\n\n" + body


def make_item(**kw):
    return parse_spec(spec_text(**kw))


def make_factory(repo: Path, tmp_path: Path, *, harness,
                 critic_findings='{"findings": []}',
                 build_family="alpha", critic_family="beta",
                 human_only=("deploy", "change-config")) -> Factory:
    config = FactoryConfig(
        repo=repo,
        workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db",
        reports_dir=tmp_path / "reports",
        rules_dir=None,
        human_only=list(human_only),
    )
    return Factory(
        config,
        build_provider=ScriptedProvider([], family=build_family),
        critic_provider=ScriptedProvider([critic_findings], family=critic_family),
        harness=harness,
    )
