#!/usr/bin/env python3
"""End-to-end demo of the v0.4 features — dependencies, budgets,
the PR stage, notifications, behavior fixtures, dry-run, doctor,
and spec drafting.

No API keys needed: scripted models and harnesses throughout, real
git repos, one shared state DB. The PR stage uses a FAKE `gh` shell
script on PATH (labelled as such below) — everything else is the
real code path.

1. Dependencies: B depends on A -> runs after A is kept; C depends
   on a rejected item -> recorded failed-not-run, never executed
2. Budget: a run with a 50-token ceiling stops after the critic
   call pushes it over, with the reason recorded
3. PR stage + notify hook: a kept run opens a (fake-gh) draft PR
   and fires the notify command; both are run events
4. Behavior fixtures: record shout.py's behavior, refactor it
   (replay passes), hand-edit the golden file (detected), break
   the behavior (divergences), list the divergences as known
   gaps under a shrink-only baseline
5. Dry-run: a config pointing at real cloud models walks the whole
   pipeline with scripted stand-ins — no keys, no branches, no
   memories; the run is marked dry_run
6. `osf doctor` on a scripted config, and `osf draft` producing a
   spec that passes the gate (both via the real CLI)

Run:  python examples/run_demo_v4.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.fixtures import (
    add_gap, check_fixture, record_fixture, set_gaps_baseline)
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.store import Store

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
'''

WEAK_TESTS = '''\
from stringtools import slugify


def test_returns_hyphenated_string():
    assert slugify("Hello World") == "Hello-World"
'''

BASICS = "def add(a, b):\n    return a + b\n"
BASICS_TESTS = "from basics import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def spec(item_id: str, *, depends_on: list[str] | None = None) -> str:
    fm = [
        "---",
        f"id: {item_id}",
        f"title: Fix slugify ({item_id})",
        "areas: [stringtools.py, tests/]",
        f"acceptance: \"{PY} -m pytest tests/test_stringtools.py -q\"",
        "test_paths: [tests/]",
    ]
    if depends_on:
        fm.append(f"depends_on: [{', '.join(depends_on)}]")
    fm.append("---")
    body = f"""# Fix slugify ({item_id})

## What the change does

Make slugify lowercase its input and strip punctuation, so
"Hello, World!" becomes "hello-world".

## How we will know it works

Tests in tests/test_stringtools.py assert the lowercased,
punctuation-free output.

## What it must not break

The basics module and its test keep passing.
"""
    return "\n".join(fm) + "\n\n" + body


def make_factory(config: FactoryConfig, writes: dict) -> Factory:
    return Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(['{"findings": []}'], family="beta"),
        harness=ScriptedHarness(writes),
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="osf-demo-v4-"))
    repo = root / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    (repo / "stringtools.py").write_text(BUGGY, encoding="utf-8")
    (repo / "basics.py").write_text(BASICS, encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_basics.py").write_text(BASICS_TESTS, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "init")

    rules_dir = root / "rules"
    rules_dir.mkdir()
    config = FactoryConfig(
        repo=repo, workspace_root=root / "workspaces",
        state_db=root / "state.db", reports_dir=root / "reports",
        rules_dir=rules_dir, human_only=["deploy", "change-config"])
    print(f"sample repo: {repo}")
    print(f"state DB:    {config.state_db} (shared by every run below)")

    good_writes = {"stringtools.py": GOOD, "tests/test_stringtools.py": REAL_TESTS}
    factory = make_factory(config, good_writes)

    # -- 1. dependencies -------------------------------------------
    print("\n=== 1. DEPENDENCIES ===")
    item_a = parse_spec(spec("dep-a"))
    item_b = parse_spec(spec("dep-b", depends_on=["dep-a"]))
    outcomes = factory.run_items([item_b, item_a], max_workers=1)
    for o in outcomes:
        print(f"  {o.item_id}: {o.verdict} (run {o.run_id})")
    bad_factory = make_factory(config, {"stringtools.py": COSMETIC,
                                        "tests/test_stringtools.py": WEAK_TESTS})
    out_bad = bad_factory.run_item(parse_spec(spec("dep-bad")))
    print(f"  dep-bad: {out_bad.verdict} (run {out_bad.run_id}) — cosmetic fix, "
          "revert test rejects it")
    item_c = parse_spec(spec("dep-c", depends_on=["dep-bad"]))
    (out_c,) = factory.run_items([item_c], max_workers=1)
    print(f"  dep-c: {out_c.verdict} (run {out_c.run_id}) — {out_c.detail}")

    # -- 2. budget --------------------------------------------------
    print("\n=== 2. BUDGET (ceiling: 50 tokens per run) ===")
    budget_config = FactoryConfig(
        repo=repo, workspace_root=root / "workspaces",
        state_db=root / "state.db", reports_dir=root / "reports",
        rules_dir=rules_dir, human_only=["deploy", "change-config"],
        budget_max_tokens=50)
    budget_factory = make_factory(budget_config, good_writes)
    out_budget = budget_factory.run_item(parse_spec(spec("budget-001")))
    print(f"  verdict: {out_budget.verdict}")
    print(f"  detail:  {out_budget.detail}")

    # -- 3. PR stage + notifications --------------------------------
    print("\n=== 3. PR STAGE (fake `gh` on PATH) + NOTIFY HOOK ===")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    fake_gh = bin_dir / "gh"
    fake_gh.write_text('#!/bin/sh\necho "https://github.com/example/demo/pull/42"\n',
                       encoding="utf-8")
    fake_gh.chmod(0o755)
    os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
    sink = root / "notifications.jsonl"
    sink_writer = root / "sink.py"
    sink_writer.write_text(
        "import sys\n"
        "data = sys.stdin.read().replace(chr(10), ' ')\n"
        f"open({str(sink)!r}, 'a').write(data + chr(10))\n", encoding="utf-8")
    pr_config = FactoryConfig(
        repo=repo, workspace_root=root / "workspaces",
        state_db=root / "state.db", reports_dir=root / "reports",
        rules_dir=rules_dir, human_only=["deploy", "change-config"],
        pr_enabled=True, pr_draft=True,
        notify_cfg={"command": [PY, str(sink_writer)]})
    pr_factory = make_factory(pr_config, good_writes)
    out_pr = pr_factory.run_item(parse_spec(spec("pr-001")))
    print(f"  verdict: {out_pr.verdict} on branch {out_pr.branch}")
    for e in pr_factory.store.run_events(out_pr.run_id):
        if e["stage"] in ("pr", "notify"):
            print(f"  event {e['stage']}/{e['kind']}: "
                  f"{json.dumps(e['detail'])[:130]}")
    print(f"  notify sink received: {sink.read_text(encoding='utf-8').strip()[:160]}")

    # -- 4. behavior fixtures ---------------------------------------
    print("\n=== 4. BEHAVIOR FIXTURES (record -> refactor -> replay) ===")
    fx_dir = root / "fx"
    fx_dir.mkdir()
    shout = fx_dir / "shout.py"
    shout.write_text('import sys\nsys.stdout.write(sys.stdin.read().strip().upper() + "!")\n',
                     encoding="utf-8")
    fixture_path = fx_dir / "behavior.json"
    record_fixture(fixture_path, [PY, "shout.py"],
                   [("hello", "hello"), ("mixed", "Hello World"), ("empty", "")],
                   cwd=fx_dir)
    print(f"  recorded 3 cases -> {fixture_path.name} "
          f"(sha256 {json.loads(fixture_path.read_text())['sha256'][:12]}...)")
    shout.write_text(
        "import sys\n"
        "text = sys.stdin.read().strip()\n"
        "out = ''.join(chr(ord(c) - 32) if 'a' <= c <= 'z' else c for c in text)\n"
        "sys.stdout.write(out + '!')\n", encoding="utf-8")
    result = check_fixture(fixture_path, cwd=fx_dir)
    print(f"  after an equivalent refactor: {'PASS' if result.passed else 'FAIL'}"
          f" — {result.reason}")
    original_bytes = fixture_path.read_bytes()
    data = json.loads(original_bytes)
    data["cases"][0]["output"] = "FORGED!"
    fixture_path.write_text(json.dumps(data), encoding="utf-8")
    result = check_fixture(fixture_path, cwd=fx_dir)
    print(f"  after a hand edit: {'PASS' if result.passed else 'FAIL'}"
          f" — {result.reason}")
    fixture_path.write_bytes(original_bytes)
    shout.write_text('import sys\nsys.stdout.write(sys.stdin.read().strip().lower() + "?")\n',
                     encoding="utf-8")
    result = check_fixture(fixture_path, cwd=fx_dir)
    print(f"  after a behavior change: {'PASS' if result.passed else 'FAIL'}"
          f" — {result.reason}")
    for name in ("hello", "mixed", "empty"):
        add_gap(fixture_path, name)
    set_gaps_baseline(fixture_path)
    result = check_fixture(fixture_path, cwd=fx_dir)
    print(f"  with the divergences listed as known gaps: "
          f"{'PASS' if result.passed else 'FAIL'} — {result.reason}")

    # -- 5. dry-run ---------------------------------------------------
    print("\n=== 5. DRY-RUN (config points at real cloud models) ===")
    memories_before = len(factory.store.list_memories())
    dry_config = FactoryConfig(
        repo=repo, workspace_root=root / "workspaces",
        state_db=root / "state.db", reports_dir=root / "reports",
        rules_dir=rules_dir,
        models_cfg={
            "build": {"provider": "openai-compatible", "model": "gpt-x",
                      "family": "openai", "api_key_env": "OSF_DEMO_NO_KEY"},
            "critic": {"provider": "anthropic", "model": "claude-x",
                       "api_key_env": "OSF_DEMO_NO_KEY"},
        },
        harness_cfg={"name": "builtin"})
    dry_factory = Factory(dry_config, dry_run=True)
    out_dry = dry_factory.run_item(parse_spec(spec("dry-001")))
    run_row = dry_factory.store.get_run(out_dry.run_id)
    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list"],
                              capture_output=True, text=True).stdout
    print(f"  verdict: {out_dry.verdict} (scripted harness writes nothing, "
          "so acceptance cannot pass — the pipeline still walked)")
    print(f"  run marked dry_run in the DB: {run_row['dry_run'] == 1}")
    print(f"  branches created by the dry run: "
          f"{[b.strip() for b in branches.splitlines() if 'dry-001' in b]}")
    print(f"  memories before/after: {memories_before} -> "
          f"{len(dry_factory.store.list_memories())} (dry runs record none)")

    # -- 6. doctor + draft via the real CLI ---------------------------
    print("\n=== 6. osf doctor + osf draft (real CLI, scripted config) ===")
    import yaml
    cli_dir = root / "cli"
    cli_dir.mkdir()
    drafted_spec = spec("drafted-001")
    cli_cfg = {
        "repo": str(repo),
        "workspace_root": str(cli_dir / "ws"),
        "state_db": str(cli_dir / "state.db"),
        "reports_dir": str(cli_dir / "reports"),
        "rules_dir": str(rules_dir),
        "models": {
            "build": {"provider": "scripted", "family": "alpha",
                      "responses": [drafted_spec]},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": ['{"findings": []}']},
        },
        "harness": {"name": "scripted", "writes": {}},
        "human_only": ["deploy", "change-config"],
    }
    cfg_path = cli_dir / "factory.yaml"
    cfg_path.write_text(yaml.safe_dump(cli_cfg), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src")}
    proc = subprocess.run([PY, "-m", "opensoftwarefactory.cli", "-c", str(cfg_path),
                           "doctor"], capture_output=True, text=True, env=env)
    print("  " + "\n  ".join(proc.stdout.strip().splitlines()))
    proc = subprocess.run([PY, "-m", "opensoftwarefactory.cli", "-c", str(cfg_path),
                           "draft", "fix slugify", "--id", "drafted-001"],
                          capture_output=True, text=True, env=env, cwd=cli_dir)
    print("  " + "\n  ".join(proc.stdout.strip().splitlines()))

    print(f"\ndemo workspace kept at: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
