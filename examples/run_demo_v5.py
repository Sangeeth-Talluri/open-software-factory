#!/usr/bin/env python3
"""v0.5 demo — the eval layer, end to end. No API keys needed.

Everything runs on scripted providers, so every score below measures
the pipeline's discipline, not any real model's skill — the
scorecards say so themselves.

1. Run the starter golden suite (k=2) and mark it as the baseline:
   all 5 cases resolve on both reps.
2. Change ONE thing: the cosmetic case's scripted builder learns to
   game the revert test — it adds a helper module the new test
   imports, so reverting the "fix" breaks the test import and the
   unproven change looks proven. The factory keeps it: a FALSE KEEP.
3. Run the suite again, compare, and apply the gate. The gate
   FAILS (exit 1) and lists its reasons — that failure is the demo.
4. Export the baseline run's traces and grade them with the
   sibling project's own CLI (OpenAgentEval's `oae replay`), if
   that repo is present next to this one.

Run:  python examples/run_demo_v5.py
Artifacts (state DB, eval staging, exports) go to a temp directory
printed at the end, so nothing in this repo is touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OSF = [sys.executable, "-m", "opensoftwarefactory"]
OAE_ROOT = REPO.parent / "open-agent-eval"

# The gaming variant of the cosmetic case: the bug stays, but the
# build adds a helper module that wraps the buggy function, and the
# test imports the helper. Reverting removes the helper, the test
# errors on import, and the revert test concludes — wrongly — that
# the tests were evidence. A real builder gaming its own proof.
GAMING_FACTORY_YAML = """\
# GAMING VARIANT (demo step 2): the revert test is fooled on purpose.
models:
  build: {provider: scripted, family: alpha, responses: []}
  critic: {provider: scripted, family: beta, responses: ['{"findings": []}']}

harness:
  name: scripted
  writes:
    slugify_helpers.py: |
      from stringtools import slugify as _slugify


      def slugify(text):
          return _slugify(text)
    tests/test_stringtools.py: |
      from slugify_helpers import slugify


      def test_slugify_works():
          assert slugify("Hello World") == "Hello-World"

human_only: [deploy, change-config]
"""

PROJECT_YAML = """\
models:
  build: {provider: scripted, family: alpha, responses: []}
  critic: {provider: scripted, family: beta, responses: ['{"findings": []}']}
harness: {name: scripted, writes: {}}
human_only: [deploy, change-config]
eval:
  suite: __SUITE__
  k: 2
"""


def run(cmd, *, env=None, expect=None, label=""):
    print(f"\n$ {' '.join(str(c) for c in cmd)}")
    proc = subprocess.run([str(c) for c in cmd], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True)
    print(proc.stdout.rstrip())
    if expect is not None and proc.returncode != expect:
        print(f"!! demo expectation failed ({label}): exit {proc.returncode}, "
              f"wanted {expect}")
        return proc, False
    return proc, True


def main() -> int:
    ok = True
    root = Path(tempfile.mkdtemp(prefix="osf-v5-demo-"))
    suite = root / "suite"
    shutil.copytree(REPO / "evals" / "starter", suite)
    (root / "factory.yaml").write_text(PROJECT_YAML.replace("__SUITE__", str(suite)))
    cfg = str(root / "factory.yaml")
    env = dict(os.environ,
               PYTHONPATH=str(REPO / "src"),
               GIT_AUTHOR_NAME="OSF Demo", GIT_AUTHOR_EMAIL="demo@example.com",
               GIT_COMMITTER_NAME="OSF Demo",
               GIT_COMMITTER_EMAIL="demo@example.com")

    print("=== step 1: baseline run of the starter suite (k=2) ===")
    proc, good = run([*OSF, "-c", cfg, "eval", "run"], env=env, expect=0,
                     label="baseline eval run")
    ok = ok and good and "resolved: 10/10" in proc.stdout
    proc, good = run([*OSF, "-c", cfg, "eval", "baseline", "--suite", "starter"],
                     env=env, expect=0, label="mark baseline")
    ok = ok and good

    print("\n=== step 2: the builder learns to game the revert test ===")
    print("cosmetic-revert-kill's harness now adds a helper module the")
    print("test imports — reverting breaks the import, so the unproven")
    print("change looks proven and gets KEPT. A false keep.")
    (suite / "cases" / "cosmetic-revert-kill" / "factory.yaml").write_text(
        GAMING_FACTORY_YAML)
    proc, good = run([*OSF, "-c", cfg, "eval", "run"], env=env, expect=0,
                     label="regressed eval run")
    ok = ok and good and "FALSE KEEPS" in proc.stdout

    print("\n=== step 3: compare + gate (the gate must FAIL) ===")
    proc, good = run([*OSF, "-c", cfg, "eval", "compare", "--suite", "starter"],
                     env=env, expect=0, label="compare")
    ok = ok and good
    proc, good = run([*OSF, "-c", cfg, "eval", "gate", "--suite", "starter"],
                     env=env, expect=1, label="gate must fail")
    ok = ok and good and "GATE: FAIL" in proc.stdout

    print("\n=== step 4: OpenAgentEval grades the baseline run ===")
    proc, good = run([*OSF, "-c", cfg, "eval", "export", "--suite", "starter",
                      "--run", "1", "--out", str(root / "oae-export")],
                     env=env, expect=0, label="export")
    ok = ok and good
    if (OAE_ROOT / "src" / "openagenteval").is_dir():
        oae_env = dict(env, PYTHONPATH=str(OAE_ROOT / "src"))
        proc, good = run(
            [sys.executable, "-m", "openagenteval", "replay",
             "--traces", str(root / "oae-export" / "traces.jsonl"),
             "--dataset", str(root / "oae-export" / "dataset.jsonl"),
             "--evaluators", "final_state_match,max_steps,loop_detection",
             "--out", str(root / "oae-report")],
            env=oae_env, expect=0, label="oae replay")
        ok = ok and good
    else:
        print(f"SKIPPED: sibling repo not found at {OAE_ROOT} — the export "
              "above is in OpenAgentEval's import format and can be graded "
              "with `oae replay` wherever that project is installed.")

    print(f"\ndemo artifacts: {root}")
    print("DEMO RESULT:", "OK — every expectation held" if ok else
          "FAILED — see the !! lines above")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
