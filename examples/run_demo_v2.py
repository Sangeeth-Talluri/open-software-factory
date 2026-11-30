#!/usr/bin/env python3
"""End-to-end demo of the OpenSoftwareFactory v0.2 features — offline.

Where run_demo.py shows the v0.1 pipeline (kept + rejected runs),
this demo shows what v0.2 added:

1. PARALLEL WAVES — two non-conflicting items whose builds sleep
   0.8s each finish overlapped in time, not back to back.
2. ESCALATION — a weak build model fails twice; the factory swaps in
   the configured escalation model and the run is kept.
3. INTAKE (fixture) — deterministic signals raise draft work items:
   an over-budget file and a failing check. Drafts are skeletons a
   human completes; intake never runs a build.
4. POST-KEEP VERIFICATION — a kept run whose measure then regresses
   files a follow-up draft work item automatically.

Run:  python examples/run_demo_v2.py
Everything runs on scripted providers/harnesses in a temp directory;
no API keys are needed or used.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import (BuiltinLoopHarness, HarnessResult,
                                            ScriptedHarness)
from opensoftwarefactory.intake import intake_ci, intake_size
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

REAL_TESTS = '''\
from stringtools import slugify


def test_lowercases():
    assert slugify("Hello World") == "hello-world"


def test_strips_punctuation():
    assert slugify("Hello, World!") == "hello-world"


def test_collapses_separators():
    assert slugify("a  --  b") == "a-b"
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


def spec(item_id, *, areas, max_attempts=3, same_failure_limit=3, measure=None):
    fm = [
        "---",
        f"id: {item_id}",
        f"title: Item {item_id}",
        "areas:",
        *[f"  - {a}" for a in areas],
        f'acceptance: "{PY} -m pytest tests/test_stringtools.py -q"',
        "test_paths: [tests/]",
        f"max_attempts: {max_attempts}",
        f"same_failure_limit: {same_failure_limit}",
    ]
    if measure:
        fm += ["measure:", *[f"  {k}: {v}" for k, v in measure.items()]]
    fm.append("---")
    body = f"""
# Item {item_id}

## What the change does

Fix slugify: lowercase and strip punctuation.

## How we will know it works

tests/test_stringtools.py passes, and fails again without the fix.

## What it must not break

The basics module and its tests keep passing.
"""
    return parse_spec("\n".join(fm) + "\n" + body)


def make_factory(root, repo, label, harness, **kw):
    config = FactoryConfig(
        repo=repo,
        workspace_root=root / label / "workspaces",
        state_db=root / label / "state.db",
        reports_dir=root / label / "reports",
        rules_dir=None,
        human_only=["deploy", "change-config"],
        **kw.get("cfg", {}),
    )
    return Factory(
        config,
        build_provider=kw.get("build") or ScriptedProvider([], family="scripted-build"),
        critic_provider=kw.get("critic") or ScriptedProvider(
            ['{"findings": []}'], family="scripted-critic"),
        design_provider=kw.get("design"),
        escalation_provider=kw.get("escalate"),
        harness=harness,
    )


# ----------------------------------------------------------------------
def demo_parallel(root, repo):
    print("\n=== 1. PARALLEL WAVE: two items, 0.8s builds ===")
    intervals = {}
    lock = threading.Lock()

    def slow_script(workspace, attempt):
        start = time.monotonic()
        time.sleep(0.8)
        with lock:
            intervals[Path(workspace).name] = (start, time.monotonic())
        return HarnessResult(success=True, summary="slept 0.8s", changed_files=[])

    factory = make_factory(root, repo, "parallel", ScriptedHarness(slow_script))
    items = [spec("para-001", areas=["mod_a.py"], max_attempts=1),
             spec("para-002", areas=["mod_b.py"], max_attempts=1)]
    print(f"waves: {[ [i.id for i in w] for w in factory.plan_waves(items) ]}")
    t0 = time.monotonic()
    outcomes = factory.run_items(items, max_workers=2)
    elapsed = time.monotonic() - t0
    for name, (s, e) in sorted(intervals.items()):
        print(f"  build {name}: start={s - t0:.2f}s end={e - t0:.2f}s")
    iv = sorted(intervals.values())
    overlapped = iv[0][0] < iv[1][1] and iv[1][0] < iv[0][1]
    print(f"  total wall time: {elapsed:.2f}s (sequential builds alone would be 1.60s)")
    print(f"  builds overlapped in time: {overlapped}")
    print(f"  verdicts: {[(o.item_id, o.verdict) for o in outcomes]} "
          "(acceptance fails here — the harness only slept; timing is the point)")


def demo_escalation(root, repo):
    print("\n=== 2. ESCALATION: weak model fails, stronger model finishes ===")
    weak = ScriptedProvider(
        lambda messages: '{"action": "fail", "summary": "too hard for me"}',
        family="scripted-weak", model="weak-1")
    strong = ScriptedProvider([
        json.dumps({"action": "write", "path": "stringtools.py", "content": GOOD}),
        json.dumps({"action": "write", "path": "tests/test_stringtools.py",
                    "content": REAL_TESTS}),
        json.dumps({"action": "done", "summary": "fixed slugify"}),
    ], family="scripted-strong", model="strong-1")
    factory = make_factory(
        root, repo, "escalation", BuiltinLoopHarness(weak),
        escalate=strong, cfg={"escalate_after_failures": 2})
    item = spec("esc-001", areas=["stringtools.py", "tests/"],
                max_attempts=4, same_failure_limit=10)
    outcome = factory.run_item(item)
    print(f"verdict: {outcome.verdict} (attempts {outcome.attempts})")
    for e in factory.store.run_events(outcome.run_id):
        if e["kind"] in ("escalated", "done") and e["stage"] == "build":
            print(f"  event build/{e['kind']}: {e['detail']}")
    totals = factory.store.usage_totals(outcome.run_id)
    print(f"  model usage recorded: {totals['calls']} call(s), "
          f"{totals['input_tokens']} in / {totals['output_tokens']} out tokens, "
          f"cost: {totals['cost_usd'] if totals['cost_usd'] is not None else 'unknown (no prices configured)'}")


def demo_intake(root):
    print("\n=== 3. INTAKE (fixture repo): signals -> draft work items ===")
    fixture = root / "fixture-repo"
    fixture.mkdir(parents=True)
    (fixture / "huge.py").write_text(
        "\n".join(f"value_{i} = {i}" for i in range(1200)) + "\n")
    (fixture / "small.py").write_text("x = 1\n")
    specs_dir = root / "intake-specs"
    drafts = intake_size(repo=fixture, specs_dir=specs_dir, budget_lines=1000)
    for d in drafts:
        print(f"  draft {d.id}: {d.spec_path.name} — {d.evidence}")
    drafts = intake_ci(repo=fixture, specs_dir=specs_dir,
                       command=f'{PY} -c "import sys; print(\'boom\'); sys.exit(1)"')
    for d in drafts:
        print(f"  draft {d.id}: {d.spec_path.name} — evidence: {d.evidence[:60]}...")
    print("  (drafts are spec skeletons: `osf add` refuses them until a "
          "human completes the TODO fields — the spec gate still applies)")


def demo_post_keep(root, repo):
    print("\n=== 4. POST-KEEP VERIFICATION: regression files a follow-up ===")
    state = root / "signal.txt"
    state.write_text("0")
    script = (
        "import pathlib;"
        f"p=pathlib.Path({str(state)!r});"
        "i=int(p.read_text());"
        "p.write_text(str(i+1));"
        "vals=[3, 3, 1];"
        "print(vals[min(i, 2)], 'passed')"
    )
    measure = {
        "name": "external signal",
        "command": f'"{PY} -c \\"{script}\\""',
        "count_regex": '"(\\\\d+) passed"',
        "direction": "not-lower",
    }
    proj = root / "postkeep-proj"
    proj.mkdir(parents=True)
    (proj / "factory.yaml").write_text("repo: .\n")
    factory = make_factory(
        root, repo, "postkeep",
        ScriptedHarness({"stringtools.py": GOOD,
                         "tests/test_stringtools.py": REAL_TESTS}),
        cfg={"source": proj / "factory.yaml"})
    item = spec("pk-001", areas=["stringtools.py", "tests/"], measure=measure)
    outcome = factory.run_item(item)
    print(f"verdict: {outcome.verdict}")
    for e in factory.store.run_events(outcome.run_id):
        if e["stage"] == "postkeep":
            print(f"  event postkeep/{e['kind']}: {e['detail']}")
    follow = factory.store.get_item(f"followup-pk-001-{outcome.run_id}")
    if follow:
        print(f"  follow-up registered: {follow['id']} status={follow['status']} "
              f"(draft — never auto-run)")


def main() -> int:
    os.environ.setdefault("GIT_AUTHOR_NAME", "OSF Demo")
    os.environ.setdefault("GIT_AUTHOR_EMAIL", "demo@example.com")
    os.environ.setdefault("GIT_COMMITTER_NAME", "OSF Demo")
    os.environ.setdefault("GIT_COMMITTER_EMAIL", "demo@example.com")
    root = Path(tempfile.mkdtemp(prefix="osf-demo-v2-"))
    repo = build_sample_repo(root)
    print(f"sample repo: {repo}")
    demo_parallel(root, repo)
    demo_escalation(root, repo)
    demo_intake(root)
    demo_post_keep(root, repo)
    print(f"\ndemo artifacts: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
