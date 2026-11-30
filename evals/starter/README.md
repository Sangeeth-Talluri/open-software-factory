# The starter golden suite

Five small, deterministic cases that grade the factory itself. Every
case runs on **scripted providers**, so its scores measure the
pipeline's discipline — the spec gate, the honest checks, the revert
test, the critic wiring — **not any real model's skill**. That is
stated on every scorecard this suite produces, and it stays true
until you point a case at a real model.

| case | expects | what it proves |
|---|---|---|
| `bugfix-keep` (hard) | keep | a real fix with real tests is kept, and the expected files + verification hold on the kept branch |
| `cosmetic-revert-kill` (hard) | reject-revert | a cosmetic change whose test passes either way is killed by the revert test |
| `broken-acceptance` | reject-checks | a change that breaks the acceptance check is rejected, not kept |
| `human-only-stop` (hard) | human-stop | a spec asking for a human-only action stops for a human before any build |
| `multi-file-feature` | keep | a two-file feature is kept with both expected files present |

Run it:

```bash
osf eval run --suite evals/starter --k 2
osf eval baseline --suite starter
# ... change a model, a harness, or the rules ...
osf eval run --suite evals/starter --k 2
osf eval compare --suite starter
osf eval gate --suite starter     # exits non-zero when the gate fails
```

Each case is a directory under `cases/` with a `case.yaml` (the
expectation), a `spec.md` (a normal factory spec), a `setup.py`
that generates its tiny starting repo, and a `factory.yaml` (the
scripted configuration the case runs under). Write your own suite
the same way: copy a case, change the starting repo and the
expectation, and the runner, scorecard, and gate work unchanged.
