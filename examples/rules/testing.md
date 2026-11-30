# Testing rules

- Every behavior change ships with a test that fails without it.
  The factory reverts your fix and re-runs the tests; a test that
  still passes is not evidence and the change is rejected.
- Tests must assert behavior, not types or shapes. `assert isinstance(x, str)`
  proves nothing.
- Never weaken an existing test to make a run pass. If an existing
  test is wrong, say so in the run report instead.
