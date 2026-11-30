# 03 — Bugfix with revert proof

**Status: runs for real (scripted).** No keys: the models and the
harness are scripted stand-ins, the git repo and every check are
real. Verified end-to-end on 2026-11-30 — outcomes quoted below.

## Set up the target repo

The example needs the buggy starting code. Create a scratch project:

```bash
mkdir slugify-demo && cd slugify-demo && git init
cat > stringtools.py <<'EOF'
import re


def slugify(text):
    # BUG: does not lowercase, does not strip punctuation.
    return re.sub(r"\s+", "-", text.strip())
EOF
mkdir tests
cat > tests/test_basics.py <<'EOF'
def test_ok():
    assert True
EOF
git add -A && git commit -m init
cp <this dir>/factory.yaml <this dir>/spec-fix-slugify.md .
```

## Run A — the real fix is kept

```bash
osf add spec-fix-slugify.md
osf run
# [slugify-001] run 1: kept — all gates passed
#   kept on branch: osf/slugify-001-1
```

Stage by stage: the spec gate validates the spec → a worktree is
created → the (scripted) harness writes the fix + real tests →
the factory runs acceptance itself (3 tests checked) → **the
revert test** removes the fix, keeps the tests, and re-runs
acceptance: it fails (exit 1), which is the proof the tests bite →
the critic (a different scripted family) finds nothing blocking →
kept, committed on `osf/slugify-001-1`.

## Run B — the cosmetic fix is rejected by the revert test

```bash
cp <this dir>/factory-cosmetic.yaml factory.yaml
osf run
# [slugify-001] run 2: rejected — revert test: acceptance check
# still passes without the change — the tests are not evidence
```

Same spec, same green acceptance (1 test checked, passing). The
only difference is *what the change proves*: with the fix reverted,
the weak test still passes, because it asserted something that was
already true of the buggy code. A green check that cannot fail is
not evidence — so the run is rejected and its scratch branch is
deleted. This is the failure mode the revert test exists for, and
it is the demo to show anyone who asks why the factory doesn't
just trust the agent's tests.
