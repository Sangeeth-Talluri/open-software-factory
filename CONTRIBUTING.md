# Contributing

Thanks for your interest in OpenSoftwareFactory.

## Ground rules

This project exists to make automated code changes *verifiable*.
Contributions are held to the same standard the factory applies:

- **A change ships with a test that fails without it.** Pull requests
  whose tests would pass against the old code will be asked for
  better tests. (Yes, really — it's the revert test, applied to
  humans.)
- **Checks must report what they checked.** If you add a check,
  script, or gate, it must state how many items it examined, and a
  zero count must be a failure.
- **No fake success.** Adapters for tools that aren't installed must
  say so clearly. Tests use mock transports and scripted providers —
  never live API calls, never recorded "golden" network output
  presented as a live run.
- **Honest docs.** If a feature is partial, the README says so.
  "What's real, and what isn't (yet)" is a section we maintain, not
  marketing copy to delete.

## Development

```bash
git clone https://github.com/Sangeeth-Talluri/open-software-factory
cd open-software-factory
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/python examples/run_demo.py   # offline end-to-end demo
```

## Adding a model provider

Implement `ModelProvider.complete()` in `models.py`, set an accurate
`family`, and add a mock-transport test. Providers must raise
`ModelNotConfigured` with setup instructions when unconfigured.

## Adding a harness

Subclass `Harness` (or `CliHarness` for CLI agents) in
`harnesses.py`, implement `available()` honestly, register the kind
in `harness_from_config`, and test both the available and missing
paths.

## Style

- Standard library first; new dependencies need a reason in the PR.
- Commands are executed as argv lists. Do not introduce shell
  pipelines around checks — exit-code masking is the bug this
  project was founded on.
