# 04 — Refactor with a behavior fixture

**Status: runs for real (scripted).** No keys. Verified end-to-end
on 2026-11-30 — outcomes quoted below.

The problem this example solves: a pure refactor has no failing
test to fix, so "the tests pass" proves little. The article's
migration teams solved it with **behavior fixtures** — record what
the old code *does*, then require the new code to replay it
exactly. v0.4 makes that a pipeline gate.

## Set up the target repo (the OLD implementation)

```bash
mkdir behavior-demo && cd behavior-demo && git init
cat > behavior.py <<'EOF'
import sys


def transform(text):
    return "-".join(text.strip().lower().split())


if __name__ == "__main__":
    sys.stdout.write(transform(sys.stdin.read()))
EOF
mkdir tests fixtures
cat > tests/test_basics.py <<'EOF'
def test_ok():
    assert True
EOF
git add -A && git commit -m init
cp <this dir>/factory.yaml <this dir>/spec-refactor.md <this dir>/inputs.json .
```

## Record the behavior, then run

```bash
osf fixture record fixtures/behavior.json \
    --command "python behavior.py" --inputs inputs.json
# recorded 4 case(s) -> fixtures/behavior.json
#   sha256: … (hand-edits are detectable)
git add -A && git commit -m "record behavior fixture"

osf add spec-refactor.md
osf run
# [refactor-001] run 1: kept — all gates passed
```

Stage by stage: acceptance (the new tests, including one that
imports the new helper) passes → **the fixture gate** replays all
4 recorded inputs against the refactored code in the workspace —
outputs and exit codes match exactly → the revert test reverts
`behavior.py`: now the helper import fails, so acceptance fails
without the change (the refactor is proven to be the thing the
tests depend on) → critic → kept.

## See the gate bite

Edit the harness's `behavior.py` in factory.yaml so `transform`
uppercases instead of lowercases, then `osf run` again: acceptance
still passes if you also adjust the new tests — but the fixture
gate fails the run with `3 case(s) diverged` (the recorded
behavior is the one thing the change may not rewrite). And if you
hand-edit `fixtures/behavior.json` to make the divergence
"expected", the check fails differently: *fixture file does not
match its recorded hash*. Accepted differences go through
`osf fixture gap <file> <case>` — recorded, re-hashed, and counted
against a baseline that only shrinks.
