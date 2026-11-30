## What this changes

<!-- One or two sentences. Link the issue if there is one. -->

## The evidence

This project's bar: a change is proven, not plausible. Tick what
applies and link the output.

- [ ] Tests added or updated, and the full suite passes
      (`python -m pytest -q`) — paste the summary line
- [ ] Where relevant, the new tests **fail without the change**
      (the revert-test habit, applied to this repo itself) — say
      which test and what it does on the unmodified code
- [ ] Any new check reports **how many it checked**, and a check
      over zero items fails — no silent green
- [ ] Docs updated where behavior changed (README / DESIGN /
      CHANGELOG), with limitations stated as plainly as features
- [ ] No new runtime dependencies (stdlib-first is a design rule),
      or the dependency is justified above
- [ ] Nothing in this PR merges, deploys, or performs a human-only
      action — those boundaries are the product

## Notes for the reviewer

<!-- Anything you verified only against fakes/mocks, anything you
could not verify, and why. Honest gaps speed up review here. -->
