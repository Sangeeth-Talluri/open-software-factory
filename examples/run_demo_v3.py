#!/usr/bin/env python3
"""End-to-end demo of the v0.3 layers — tracking, board, memory.

No API keys needed: scripted models and harnesses throughout, real
git repos, one shared state DB (like a real installation).

1. Item A (slugify fix, real tests)        -> KEPT
2. Item B (same item, cosmetic "fix")      -> REJECTED by revert test
3. Item C (a second slugify-area item)     -> its memory brief cites
   A and B by id before it builds
4. Three items failing acceptance the same way -> the third repeat
   of the failure signature drafts a rule proposal under
   rules/proposals/ (never auto-applied)
5. Item D stops at the human-only boundary; the board shows it in
   Needs Human, a human approves via POST /api/decide, and the
   decision is honored on the next run -> KEPT

Run:  python examples/run_demo_v3.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from opensoftwarefactory.board import make_board_server
from opensoftwarefactory.cli import _apply_decisions
from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.memory import build_memory_brief
from opensoftwarefactory.models import ScriptedProvider
from opensoftwarefactory.rules import load_rules
from opensoftwarefactory.tracking import recent_runs_view, scorecard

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

MEASURE = f'''measure:
  name: existing basics tests still pass
  command: "{PY} -m pytest tests/test_basics.py -q"
  count_regex: "(\\\\d+) passed"
  direction: not-lower
'''


def spec(item_id, title, *, human_only=(), max_attempts=3, measure=True,
         what="Make slugify lowercase its input and strip punctuation, so "
              '"Hello, World!" becomes "hello-world".'):
    fm_human = ""
    if human_only:
        fm_human = "human_only:\n" + "".join(f"  - {h}\n" for h in human_only)
    return f"""\
---
id: {item_id}
title: {title}
areas:
  - stringtools.py
  - tests/
acceptance: "{PY} -m pytest tests/test_stringtools.py -q"
test_paths:
  - tests/
max_attempts: {max_attempts}
same_failure_limit: 3
{fm_human}{MEASURE if measure else ""}---

# {title}

## What the change does

{what}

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


def main() -> int:
    os.environ.setdefault("GIT_AUTHOR_NAME", "OSF Demo")
    os.environ.setdefault("GIT_AUTHOR_EMAIL", "demo@example.com")
    os.environ.setdefault("GIT_COMMITTER_NAME", "OSF Demo")
    os.environ.setdefault("GIT_COMMITTER_EMAIL", "demo@example.com")

    root = Path(tempfile.mkdtemp(prefix="osf-demo-v3-"))
    repo = build_sample_repo(root)
    rules_dir = root / "rules"
    rules_dir.mkdir()
    config = FactoryConfig(
        repo=repo,
        workspace_root=root / "workspaces",
        state_db=root / "state.db",
        reports_dir=root / "reports",
        rules_dir=rules_dir,
        human_only=["deploy", "change-config"],
    )
    critic = ScriptedProvider(['{"findings": []}'], family="scripted-critic")

    def factory(harness) -> Factory:
        return Factory(config,
                       build_provider=ScriptedProvider([], family="scripted-build"),
                       critic_provider=critic,
                       harness=harness)

    print(f"sample repo: {repo} (buggy slugify committed)")
    print(f"state DB:    {config.state_db} (shared by every run below)")

    # 1 + 2: kept, then rejected -------------------------------------
    item_a = parse_spec(spec("slugify-001", "Fix slugify"))
    fa = factory(ScriptedHarness({"stringtools.py": GOOD,
                                  "tests/test_stringtools.py": REAL_TESTS}))
    out_a = fa.run_item(item_a)
    print(f"\n=== RUN A: real fix ===\nverdict: {out_a.verdict} (run {out_a.run_id})")

    fb = factory(ScriptedHarness({"stringtools.py": COSMETIC,
                                  "tests/test_stringtools.py": WEAK_TESTS}))
    out_b = fb.run_item(item_a)
    print(f"\n=== RUN B: cosmetic fix, same item ===\nverdict: {out_b.verdict} "
          f"(run {out_b.run_id}) — {out_b.detail}")

    store = fa.store
    memories = store.list_memories()
    print(f"\nmemories recorded so far: {len(memories)} "
          f"(verdicts: {[m['verdict'] for m in memories]})")

    # 3: item C's memory brief cites A and B --------------------------
    item_c = parse_spec(spec("slugify-002", "Fix slugify for URLs",
                             what="Extend slugify so URL-ish inputs with "
                                  "slashes and dots also come out clean."))
    brief, ids = build_memory_brief(store, item_c,
                                    max_chars=config.memory_brief_max_chars)
    print(f"\n=== ITEM C: memory brief computed before the run (ids {ids}) ===")
    print(brief)
    fc = factory(ScriptedHarness({"stringtools.py": GOOD,
                                  "tests/test_stringtools.py": REAL_TESTS}))
    out_c = fc.run_item(item_c)
    injected = [e for e in fc.store.run_events(out_c.run_id)
                if e["stage"] == "memory" and e["kind"] == "injected"]
    print(f"verdict: {out_c.verdict} (run {out_c.run_id}); "
          f"injected-ids event recorded on the run: "
          f"{injected[0]['detail'] if injected else 'MISSING'}")

    # 4: same failure signature three times -> rule proposal ---------
    print("\n=== THREE RUNS FAILING ACCEPTANCE THE SAME WAY ===")
    for n in (1, 2, 3):
        item_f = parse_spec(spec(f"fail-00{n}", f"Doomed slugify attempt {n}",
                                 max_attempts=1, measure=False))
        ff = factory(ScriptedHarness({}))  # writes nothing: acceptance fails
        out_f = ff.run_item(item_f)
        print(f"  fail-00{n}: verdict {out_f.verdict} (run {out_f.run_id})")
    proposals = sorted((rules_dir / "proposals").glob("*.md"))
    print(f"rule proposals on disk: {[p.name for p in proposals]}")
    if proposals:
        print("--- proposal content ---")
        print(proposals[0].read_text(encoding="utf-8"))
    loaded = load_rules(rules_dir)
    print(f"load_rules() sees the proposal: {'Proposed rule' in loaded} "
          "(proposals/ is never auto-loaded)")

    # 5: needs-human item + board decision ---------------------------
    item_d = parse_spec(spec("slugify-003", "Fix slugify and deploy",
                             human_only=("deploy",)))
    fd = factory(ScriptedHarness({"stringtools.py": GOOD,
                                  "tests/test_stringtools.py": REAL_TESTS}))
    out_d = fd.run_item(item_d)
    print(f"\n=== RUN D: item declares human-only 'deploy' ===\n"
          f"verdict: {out_d.verdict} (run {out_d.run_id}) — {out_d.detail}")

    server = make_board_server(config.state_db, port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/board",
                                    timeout=10) as resp:
            board = json.loads(resp.read())
        needs = board["columns"]["Needs Human"]
        print(f"\nboard /api/board — Needs Human column: "
              f"{[(c['item_id'], c['verdict']) for c in needs]}")
        print(f"board columns: "
              f"{ {k: len(v) for k, v in board['columns'].items() if v} }")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/",
                                    timeout=10) as resp:
            html = resp.read().decode("utf-8")
        print(f"board HTML contains item D's title: {'Fix slugify and deploy' in html}")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/decide",
            data=json.dumps({"run_id": out_d.run_id,
                             "decision": "approve"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            decision = json.loads(resp.read())
        print(f"POST /api/decide -> {decision['decision']} "
              f"(who={decision['who']}, run {decision['run_id']})")
    finally:
        server.shutdown()
        server.server_close()

    # The exact helper `osf run` / `osf resume` use to honor decisions.
    remaining, approved = _apply_decisions(fd.store, [item_d])
    out_d2 = fd.run_items(remaining, approved_ids=approved)[0]
    print(f"after the recorded approval: verdict {out_d2.verdict} "
          f"(run {out_d2.run_id}) on branch {out_d2.branch}")

    # Tracking views ---------------------------------------------------
    print("\n=== osf track (recent runs) ===")
    for r in recent_runs_view(store, stale_after=config.stale_after_seconds):
        cost = f"${r['cost_usd']:.4f}" if r["cost_usd"] is not None else "unknown"
        print(f"  run {r['run_id']}: {r['item_id']:<12} {r['harness']}/{r['model']} "
              f"stage={r['stage']:<8} status={r['status']:<9} "
              f"dur={r['duration_seconds']:.1f}s cost={cost}")
    print("\n=== osf track --scorecard ===")
    for c in scorecard(store):
        cost = f"${c['cost_usd']:.4f}" if c["cost_usd"] is not None else "unknown"
        print(f"  {c['harness']}/{c['model']} (family {c['family']}): "
              f"runs={c['runs']} keeps={c['keeps']} rejects={c['rejects']} "
              f"revert_kills={c['revert_kills']} avg_attempts={c['avg_attempts']} "
              f"tokens={c['input_tokens'] + c['output_tokens']} cost={cost}")

    print(f"\ndemo artifacts: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
