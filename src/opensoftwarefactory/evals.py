"""Evals: proving the factory itself.

Everything else in this package proves *one change*: the spec gate,
the honest checks, the revert test, the critic. This module proves
*the factory* — whether a new model, a new harness, a rules edit, or
a factory upgrade made its output better or worse. Per-change checks
cannot answer that: every individual change can pass while the
overall keep rate quietly drops.

The instrument is a **golden suite**: a directory of cases, each one
a small starting repo plus a spec plus the outcome a correct factory
must produce (keep this, kill that, stop for a human here). `osf eval
run` drives every case through the real pipeline, k times, and scores
what actually happened against what should have happened:

- **resolved rate** — reps whose verdict matched the expectation
  (for keeps, the expected files / verification must also hold);
- **pass^k** — cases resolved on *every* repetition;
- **cost per resolved case** — tokens always; money only when every
  model call was priced, otherwise "unknown", never invented;
- **revert-kill precision** — of the cases designed to be unproven,
  the fraction the revert test actually caught;
- **false keeps and false rejects**, broken out at the TOP of the
  scorecard. A false keep — the factory kept a change the suite says
  it must not — is the worst outcome a factory can produce, and it
  never hides inside an average.

`osf eval gate` then applies the keep/revert rule from Microsoft's
document-quality loop (see docs/DESIGN.md): a candidate configuration
replaces the baseline only if it (1) wins more case comparisons than
it loses, (2) does not make the weakest decile of cases worse, and
(3) regresses no `hard` case and produces no new false keep. A change
can win overall and still be reverted — that is the point of the
rule, and it is unit-tested in exactly that shape.

Suite layout::

    <suite>/
      suite.yaml            # {id: starter, title: ...} (optional)
      cases/
        <case-id>/
          case.yaml         # expect / hard / files_after_keep / ...
          spec.md           # a normal factory spec
          setup.py          # builds the starting repo (argv[1] = dir)
          repo/             # ...or a static starting repo to copy
          factory.yaml      # optional per-case factory config

In spec and verify commands, the token ``{python}`` is replaced with
the running interpreter, so a case never hardcodes a venv path.

Scores carry their configuration **fingerprint** (factory version +
stage models + harness + rules hash). Two scorecards are only
compared when their fingerprints are known; `compare` and `gate`
warn loudly when they differ — scores from different configurations
are different measurements, not a trend.

An experiment returns on a review date. A suite may declare an
``experiment:`` block in suite.yaml — what ``varies``, the
``measure`` it will be judged by, and a ``review_date``. When that
date arrives, the record must carry a ``decision`` (``keep``,
``extend`` with a moved review date, or ``stop``); a suite past its
review date with no decision is flagged by validation and named on
every scorecard it produces. An experiment never continues
silently past the date set for judging it.

One honesty rule governs everything printed here: when a suite runs
on scripted providers, the scores measure the *pipeline's discipline*
— the gates, the revert test, the critic wiring — not any real
model's skill. The scorecard says so, in plain words, every time.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import math
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import __version__
from .checks import run_command
from .config import FactoryConfig, load_config
from .errors import EvalError
from .factory import Factory
from .items import load_spec
from .outputs import index_output
from .rules import load_rules
from .store import Store

__all__ = [
    "EXPECTED_OUTCOMES",
    "REVIEW_DECISIONS",
    "experiment_review_problems",
    "experiment_review_status",
    "CLAIM_BASES",
    "CLAIM_STATUSES",
    "EvalCase",
    "Suite",
    "classify_outcome",
    "compare_scorecards",
    "config_fingerprint",
    "export_oae",
    "gate_decision",
    "load_suite",
    "outcome_matches",
    "providers_scripted",
    "render_scorecard",
    "run_suite",
    "scorecard_claims",
    "scorecard_from_rows",
    "weakest_decile_mean",
    "SCRIPTED_CAVEAT",
    "GENERAL_NOTE",
]

EXPECTED_OUTCOMES = ("keep", "reject-revert", "reject-checks", "reject",
                     "human-stop")

# Every claim a scorecard makes carries its basis and its status:
# the basis says where the claim came from — "read-from-source"
# (the recorded case rows themselves) or "inferred" (derived from
# partial data) — and the status says whether the evidence behind
# it is "complete" or "partial". A partial claim is rendered as
# PARTIAL and is never presented as a settled result.
CLAIM_BASES = ("read-from-source", "inferred")
CLAIM_STATUSES = ("complete", "partial")

SCRIPTED_CAVEAT = (
    "Note: these scores were produced with scripted providers. They "
    "measure the pipeline's discipline — the spec gate, the honest "
    "checks, the revert test, the critic wiring — not any real "
    "model's skill."
)

GENERAL_NOTE = (
    "Note: scores measure this factory configuration on this suite "
    "only. Compare scorecards with different fingerprints with care — "
    "they are different measurements, not a trend."
)

_REJECT_VERDICTS = ("rejected", "failed", "stopped")


# ----------------------------------------------------------------------
# Suite format
# ----------------------------------------------------------------------

@dataclass
class EvalCase:
    id: str
    title: str
    expect: str
    hard: bool = False
    files_after_keep: list[str] = field(default_factory=list)
    verify_after_keep: str | None = None
    notes: str = ""
    dir: Path | None = None

    @property
    def spec_path(self) -> Path:
        return self.dir / "spec.md"

    @property
    def factory_yaml(self) -> Path | None:
        p = self.dir / "factory.yaml"
        return p if p.is_file() else None


@dataclass
class Suite:
    id: str
    title: str
    dir: Path
    cases: list[EvalCase]
    experiment: dict | None = None


def load_suite(suite_dir: str | Path) -> Suite:
    """Load and validate a golden suite. Raises EvalError listing
    every problem found — a malformed suite is a user error, and no
    eval work starts from one."""
    root = Path(suite_dir)
    if not root.is_dir():
        raise EvalError(f"suite directory not found: {root}")
    meta: dict = {}
    suite_yaml = root / "suite.yaml"
    if suite_yaml.is_file():
        try:
            meta = yaml.safe_load(suite_yaml.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise EvalError(f"{suite_yaml} is not valid YAML: {exc}") from exc
        if not isinstance(meta, dict):
            raise EvalError(f"{suite_yaml} must be a YAML mapping")
    suite_id = str(meta.get("id") or root.name).strip()
    title = str(meta.get("title") or suite_id)
    experiment = None
    experiment_problems: list[str] = []
    if meta.get("experiment") is not None:
        experiment = _normalize_experiment(meta["experiment"],
                                           experiment_problems)

    cases_dir = root / "cases"
    if not cases_dir.is_dir():
        raise EvalError(f"suite {suite_id!r} has no cases/ directory: {root}")
    problems: list[str] = []
    cases: list[EvalCase] = []
    seen: set[str] = set()
    for case_dir in sorted(p for p in cases_dir.iterdir() if p.is_dir()):
        case = _load_case(case_dir, problems)
        if case is None:
            continue
        if case.id in seen:
            problems.append(f"duplicate case id {case.id!r} ({case_dir.name})")
            continue
        seen.add(case.id)
        cases.append(case)
    problems = experiment_problems + problems
    if problems:
        raise EvalError("invalid suite:\n" + "\n".join(f"  - {p}" for p in problems))
    if not cases:
        raise EvalError(f"suite {suite_id!r} contains no cases")
    return Suite(id=suite_id, title=title, dir=root, cases=cases,
                 experiment=experiment)


def _load_case(case_dir: Path, problems: list[str]) -> EvalCase | None:
    label = case_dir.name
    cy = case_dir / "case.yaml"
    if not cy.is_file():
        problems.append(f"case {label}: missing case.yaml")
        return None
    try:
        raw = yaml.safe_load(cy.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        problems.append(f"case {label}: case.yaml is not valid YAML: {exc}")
        return None
    if not isinstance(raw, dict):
        problems.append(f"case {label}: case.yaml must be a YAML mapping")
        return None
    ok = True
    case_id = str(raw.get("id") or case_dir.name).strip()
    expect = str(raw.get("expect") or "").strip()
    if expect not in EXPECTED_OUTCOMES:
        problems.append(
            f"case {label}: 'expect' must be one of "
            f"{', '.join(EXPECTED_OUTCOMES)} (got {expect!r})")
        ok = False
    if not (case_dir / "spec.md").is_file():
        problems.append(f"case {label}: missing spec.md")
        ok = False
    if not (case_dir / "setup.py").is_file() and not (case_dir / "repo").is_dir():
        problems.append(
            f"case {label}: needs a starting repo — a setup.py generator "
            "or a repo/ directory")
        ok = False
    files = raw.get("files_after_keep") or []
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        problems.append(f"case {label}: files_after_keep must be a list of paths")
        ok = False
    if not ok:
        return None
    return EvalCase(
        id=case_id,
        title=str(raw.get("title") or case_id),
        expect=expect,
        hard=bool(raw.get("hard", False)),
        files_after_keep=[str(f) for f in files],
        verify_after_keep=(str(raw["verify_after_keep"])
                           if raw.get("verify_after_keep") else None),
        notes=str(raw.get("notes") or ""),
        dir=case_dir,
    )


# ----------------------------------------------------------------------
# Experiment review dates: an experiment returns for a decision
# ----------------------------------------------------------------------

#: The only decisions that close an experiment review. ``extend``
#: closes it only together with a moved (future) review date — an
#: extension that leaves the old date in place has decided nothing.
REVIEW_DECISIONS = ("keep", "extend", "stop")

_EXPERIMENT_KEYS = ("varies", "measure", "review_date", "decision",
                    "decision_note")


def _parse_review_date(value) -> datetime.date | None:
    """An ISO date from YAML (which may already have parsed an
    unquoted ``2027-01-15`` into a date) or from a recorded
    scorecard (a string). None when it is not a real date."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _normalize_experiment(raw, problems: list[str]) -> dict | None:
    """Validate an ``experiment:`` block's shape and normalize it to
    plain JSON-safe values. Structural problems are appended to
    ``problems`` (the caller decides whether they are fatal); a
    past review date is NOT structural — it is a review that has
    come due, flagged by ``experiment_review_problems`` and named
    on the scorecard, so the evidence for the decision can still
    be gathered."""
    if not isinstance(raw, dict):
        problems.append("experiment: must be a YAML mapping with "
                        "varies, measure, and review_date")
        return None
    for key in raw:
        if key not in _EXPERIMENT_KEYS:
            problems.append(
                f"experiment: unknown key {key!r} (allowed: "
                f"{', '.join(_EXPERIMENT_KEYS)}) — a misspelled key "
                "would silently drop part of the record")
    varies = str(raw.get("varies") or "").strip()
    if not varies:
        problems.append("experiment: 'varies' is required — name what "
                        "the experiment changes")
    measure = str(raw.get("measure") or "").strip()
    if not measure:
        problems.append("experiment: 'measure' is required — name what "
                        "the experiment will be judged by")
    review_date = _parse_review_date(raw.get("review_date"))
    if review_date is None:
        problems.append("experiment: 'review_date' is required and must "
                        "be an ISO date (YYYY-MM-DD) — the date the "
                        "experiment returns for a keep/extend/stop "
                        "decision")
    decision = raw.get("decision")
    if decision is not None:
        decision = str(decision).strip().lower()
        if decision not in REVIEW_DECISIONS:
            problems.append(
                f"experiment: 'decision' must be one of "
                f"{', '.join(REVIEW_DECISIONS)} (got {decision!r})")
            decision = None
    if problems:
        return None
    normalized = {"varies": varies, "measure": measure,
                  "review_date": review_date.isoformat()}
    if decision:
        normalized["decision"] = decision
    note = str(raw.get("decision_note") or "").strip()
    if note:
        normalized["decision_note"] = note
    return normalized


def experiment_review_status(experiment: dict | None,
                             today: datetime.date | None = None) -> dict:
    """Where an experiment record stands against its review date:
    ``none`` (no experiment declared), ``scheduled``, ``due``
    (today), ``overdue``, or ``decided`` (a keep/stop decision is
    recorded). Computed against ``today`` at call time, so a
    scorecard rendered later re-judges the date instead of
    repeating the status from when it was recorded."""
    if not experiment:
        return {"status": "none"}
    today = today or datetime.date.today()
    review_date = _parse_review_date(experiment.get("review_date"))
    decision = experiment.get("decision")
    status = {
        "varies": experiment.get("varies", ""),
        "measure": experiment.get("measure", ""),
        "review_date": (review_date.isoformat() if review_date else None),
        "decision": decision,
        "days_until_review": ((review_date - today).days
                              if review_date else None),
    }
    if decision in ("keep", "stop"):
        status["status"] = "decided"
    elif review_date is None:
        status["status"] = "invalid"
    elif review_date > today:
        status["status"] = "scheduled"
    elif review_date == today:
        status["status"] = "due"
    else:
        status["status"] = "overdue"
    return status


def experiment_review_problems(experiment: dict | None,
                               today: datetime.date | None = None) -> list[str]:
    """Validation flags for an experiment record: structural
    problems, plus a review date that has arrived (due today or
    overdue) without a keep/extend/stop decision that resolves it.
    An ``extend`` whose review date was never moved still flags —
    extending means setting a new date, not just saying the word."""
    if experiment is None:
        return []
    problems: list[str] = []
    normalized = _normalize_experiment(experiment, problems)
    if normalized is None:
        return problems
    st = experiment_review_status(normalized, today=today)
    if st["status"] in ("due", "overdue"):
        when = ("is due today" if st["status"] == "due" else
                f"was {abs(st['days_until_review'])} day(s) ago")
        extra = (" An 'extend' decision is recorded but the review "
                 "date was never moved — set a new review_date."
                 if st["decision"] == "extend" else "")
        problems.append(
            f"experiment review {st['status']}: review date "
            f"{st['review_date']} {when} and no keep/extend/stop "
            f"decision resolves it (varies: {st['varies']}; "
            f"measure: {st['measure']}). Record a decision in "
            f"suite.yaml — the experiment does not continue "
            f"silently past its review date.{extra}")
    return problems


def _render_experiment_review(experiment: dict | None,
                              today: datetime.date | None = None) -> list[str]:
    """The review-date lines for a scorecard. Due and overdue
    reviews are shouted (``!!``) at the top, beside false keeps —
    a decision that is owed never hides inside the averages."""
    st = experiment_review_status(experiment, today=today)
    if st["status"] == "none":
        return []
    what = (f"varies: {st['varies']} · measure: {st['measure']} · "
            f"review date: {st['review_date']}")
    if st["status"] == "decided":
        note = (experiment or {}).get("decision_note")
        return [f"experiment review: decision recorded — "
                f"{st['decision'].upper()} ({what})"
                + (f" — {note}" if note else "")]
    if st["status"] == "scheduled":
        extended = " (extended)" if st["decision"] == "extend" else ""
        return [f"experiment review: scheduled{extended} — {what} "
                f"(in {st['days_until_review']} day(s)); record a "
                "keep/extend/stop decision by then"]
    if st["status"] == "due":
        return [f"!! EXPERIMENT REVIEW DUE TODAY — {what}. Record a "
                "keep/extend/stop decision in suite.yaml; the "
                "experiment does not continue silently past its "
                "review date."]
    if st["status"] == "overdue":
        extra = (" An 'extend' decision is recorded but the review "
                 "date was never moved — set a new review_date."
                 if st["decision"] == "extend" else "")
        return [f"!! EXPERIMENT REVIEW OVERDUE — {what} "
                f"({abs(st['days_until_review'])} day(s) ago) and no "
                "keep/extend/stop decision resolves it. Record the "
                f"decision in suite.yaml.{extra}"]
    return [f"!! EXPERIMENT RECORD INVALID — {what}; fix the "
            "experiment block in suite.yaml"]


# ----------------------------------------------------------------------
# Outcome classification + matching
# ----------------------------------------------------------------------

def classify_outcome(verdict: str | None, detail: str = "") -> str:
    """Map a factory verdict (+ its recorded reason) to an outcome
    class in EXPECTED_OUTCOMES vocabulary."""
    if verdict == "kept":
        return "keep"
    if verdict == "needs-human":
        return "human-stop"
    if verdict == "rejected":
        return "reject-revert" if "revert test" in (detail or "").lower() else "reject"
    if verdict in ("failed", "stopped"):
        return "reject-checks"
    return "unknown"


def outcome_matches(expected: str, actual: str, properties_ok: bool | None) -> bool:
    """Did the actual outcome satisfy the golden expectation?

    A keep only counts when its expected properties also held (a
    keep that fails its own verification is not a resolved case).
    The generic expectation `reject` accepts any specific rejection
    class; specific expectations require their exact class."""
    if expected == "keep":
        return actual == "keep" and properties_ok is not False
    if expected == "reject":
        return actual in ("reject", "reject-revert", "reject-checks")
    return actual == expected


def _is_false_keep(expected: str, verdict: str | None) -> bool:
    return expected != "keep" and verdict == "kept"


def _is_false_reject(expected: str, verdict: str | None) -> bool:
    return expected == "keep" and verdict in _REJECT_VERDICTS


# ----------------------------------------------------------------------
# Configuration fingerprint
# ----------------------------------------------------------------------

def config_fingerprint(config: FactoryConfig) -> str:
    """A short hash of everything that makes two scorecards the
    same measurement: factory version, the stage models, the
    harness, and the rules text the runs were given."""
    payload = {
        "factory_version": __version__,
        "models": config.models_cfg or {},
        "harness": config.harness_cfg or {},
        "rules_sha256": hashlib.sha256(
            load_rules(config.rules_dir).encode("utf-8")).hexdigest(),
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def providers_scripted(config: FactoryConfig) -> bool:
    """True when every configured stage provider is the scripted
    kind — the signal that scores measure pipeline discipline, not
    model skill."""
    models = config.models_cfg or {}
    kinds = [str((models.get(stage) or {}).get("provider", "")).lower()
             for stage in ("build", "critic")]
    return bool(kinds) and all(k == "scripted" for k in kinds)


# ----------------------------------------------------------------------
# Running a suite
# ----------------------------------------------------------------------

def _git(repo: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["git", "-C", str(repo), *args],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True)
    return proc.returncode, proc.stdout


def _build_start_repo(case: EvalCase, dest: Path) -> None:
    """Materialise a case's starting repo at `dest` and commit it.
    Fixture repos carry their own repo-local git identity — they are
    throwaway, and a case must never depend on (or mutate) the
    operator's git configuration."""
    dest.mkdir(parents=True, exist_ok=True)
    setup = case.dir / "setup.py"
    template = case.dir / "repo"
    if setup.is_file():
        proc = subprocess.run([sys.executable, str(setup), str(dest)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True)
        if proc.returncode != 0:
            raise EvalError(
                f"case {case.id}: setup.py failed (exit {proc.returncode}):\n"
                + proc.stdout[-1000:])
    else:
        shutil.copytree(template, dest, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git"))
    if not (dest / ".git").exists():
        code, out = _git(dest, "init")
        if code != 0:
            raise EvalError(f"case {case.id}: git init failed: {out[-300:]}")
    _git(dest, "config", "user.name", "OSF Eval")
    _git(dest, "config", "user.email", "osf-eval@localhost")
    _git(dest, "add", "-A")
    code, out = _git(dest, "commit", "-m", f"eval fixture: {case.id}")
    if code != 0:
        raise EvalError(f"case {case.id}: fixture commit failed: {out[-300:]}")


def _verify_keep_properties(case: EvalCase, repo: Path, branch: str | None,
                            timeout: float, store: Store | None = None,
                            run_id: int | None = None) -> tuple[bool | None, str]:
    """Verify a keep's expected properties on the kept branch.

    Returns (True/False, note), or (None, note) when the case
    declares no properties. A keep with no branch to inspect fails
    verification — an unverifiable keep is not evidence.

    When the run's store is given, the verify command's output is
    recorded in the run's output index (v0.5.2) and the note cites
    its output id — the verification's evidence is the recorded
    output itself, searchable instead of re-run."""
    if not case.files_after_keep and not case.verify_after_keep:
        return None, ""
    if not branch:
        return False, "verdict was kept but no branch exists to verify"
    notes: list[str] = []
    failed = False
    for rel in case.files_after_keep:
        code, _ = _git(repo, "cat-file", "-e", f"{branch}:{rel}")
        if code != 0:
            failed = True
            notes.append(f"expected file missing on kept branch: {rel}")
    if case.verify_after_keep:
        cmd = case.verify_after_keep.replace("{python}", sys.executable)
        wt = repo.parent / "verify-wt"
        code, out = _git(repo, "worktree", "add", "--force", str(wt), branch)
        if code != 0:
            failed = True
            notes.append(f"could not check out kept branch to verify: {out[-200:]}")
        else:
            try:
                rc, vout = run_command(shlex.split(cmd), wt, timeout=timeout)
                if store is not None and run_id is not None:
                    try:
                        oid = index_output(store, run_id, "verify",
                                           "verify_after_keep", vout)
                        notes.append(
                            f"verify output recorded as output #{oid} "
                            "in the run's output index")
                    except Exception:  # noqa: BLE001 — evidence aid only
                        pass
                if rc != 0:
                    failed = True
                    notes.append(
                        f"verify_after_keep failed (exit {rc}): {vout[-300:]}")
            finally:
                _git(repo, "worktree", "remove", "--force", str(wt))
    if failed:
        return False, "; ".join(notes)
    return True, "expected files present; verify command passed" + (
        "; " + "; ".join(notes) if notes else "")


def run_suite(operator_config: FactoryConfig, suite: Suite, *,
              k: int = 1, only_case: str | None = None,
              store: Store | None = None,
              progress=None) -> dict:
    """Run a suite through the real pipeline and record the
    scorecard in the project state DB. Returns the scorecard dict
    (the same structure stored as the eval run's summary)."""
    say = progress or (lambda msg: None)
    store = store or Store(operator_config.state_db)
    # Staging paths are absolutized on purpose: with relative paths,
    # `git -C <repo> worktree add <path>` resolves the path against
    # the repo (not the CWD) and the factory's copy-mode change
    # detector skips any path containing a ".osf" part — either one
    # silently corrupts the revert test's view of what changed.
    run_root = (Path(operator_config.reports_dir).resolve() / "evals"
                / f"{suite.id}-{time.strftime('%Y%m%d-%H%M%S')}"
                  f"-{time.time_ns() % 1_000_000:06d}")
    cases = [c for c in suite.cases if only_case is None or c.id == only_case]
    if not cases:
        raise EvalError(f"suite {suite.id!r} has no case {only_case!r}")

    # The run fingerprint covers EVERY case's effective config
    # (per-case configs may differ — the starter suite's do, in
    # their scripted writes), so changing any one case's model,
    # harness, or rules changes the fingerprint and compare warns.
    # The per-case fingerprints are recorded on the scorecard too.
    probes = {c.id: _effective_config(operator_config, c, run_root / "probe")
              for c in cases}
    case_fingerprints = {cid: config_fingerprint(cfg)
                         for cid, cfg in probes.items()}
    fingerprint = hashlib.sha256(
        json.dumps(case_fingerprints, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    scripted = all(providers_scripted(cfg) for cfg in probes.values())

    eval_run_id = store.start_eval_run(suite.id, str(suite.dir), k, fingerprint)
    say(f"eval run {eval_run_id}: suite {suite.id!r} — {len(cases)} case(s) "
        f"x{k} rep(s), fingerprint {fingerprint}")
    try:
        for case in cases:
            for rep in range(1, k + 1):
                row = _run_case_rep(operator_config, suite, case, rep,
                                    run_root, eval_run_id)
                store.record_eval_case_result(eval_run_id, row)
                mark = "resolved" if row["matched"] else "MISSED"
                say(f"  [{case.id}] rep {rep}: verdict={row['verdict']} "
                    f"outcome={row['outcome']} expected={case.expect} — {mark}")
    except BaseException:
        rows = store.eval_case_results(eval_run_id)
        summary = scorecard_from_rows(
            suite_id=suite.id, eval_run_id=eval_run_id, k=k,
            fingerprint=fingerprint, scripted=scripted, rows=rows,
            case_meta={c.id: c for c in cases},
            experiment=suite.experiment)
        summary["aborted"] = True
        summary["case_fingerprints"] = case_fingerprints
        store.finish_eval_run(eval_run_id, summary)
        raise
    rows = store.eval_case_results(eval_run_id)
    summary = scorecard_from_rows(
        suite_id=suite.id, eval_run_id=eval_run_id, k=k,
        fingerprint=fingerprint, scripted=scripted, rows=rows,
        case_meta={c.id: c for c in cases},
        experiment=suite.experiment)
    summary["run_root"] = str(run_root)
    summary["case_fingerprints"] = case_fingerprints
    store.finish_eval_run(eval_run_id, summary)
    return summary


def _effective_config(operator_config: FactoryConfig, case: EvalCase,
                      stage: Path) -> FactoryConfig:
    """The config a case actually runs under: the case's own
    factory.yaml when it ships one, else the operator's — with the
    repo / workspace / state / report paths retargeted at the
    case's isolated staging area."""
    if case.factory_yaml is not None:
        cfg = load_config(case.factory_yaml)
    else:
        cfg = copy.deepcopy(operator_config)
    cfg.repo = stage / "repo"
    cfg.workspace_root = stage / "workspaces"
    cfg.state_db = stage / "state.db"
    cfg.reports_dir = stage / "reports"
    return cfg


def _run_case_rep(operator_config: FactoryConfig, suite: Suite,
                  case: EvalCase, rep: int, run_root: Path,
                  eval_run_id: int) -> dict:
    stage = run_root / "cases" / case.id / f"rep{rep}"
    stage.mkdir(parents=True, exist_ok=True)
    repo = stage / "repo"
    _build_start_repo(case, repo)
    cfg = _effective_config(operator_config, case, stage)

    spec_text = case.spec_path.read_text(encoding="utf-8").replace(
        "{python}", sys.executable)
    staged_spec = stage / "spec.md"
    staged_spec.write_text(spec_text, encoding="utf-8")
    item = load_spec(staged_spec)

    factory = Factory(cfg)
    t0 = time.time()
    outcome = factory.run_item(item)
    duration = time.time() - t0

    totals = factory.store.usage_totals(outcome.run_id)
    tokens = int(totals.get("input_tokens") or 0) + int(totals.get("output_tokens") or 0)
    cost = totals.get("cost_usd")
    tokens_by_stage = {
        stage: int(b.get("input_tokens") or 0) + int(b.get("output_tokens") or 0)
        for stage, b in (totals.get("by_stage") or {}).items()
    }

    properties_ok: bool | None = None
    prop_note = ""
    if outcome.verdict == "kept":
        properties_ok, prop_note = _verify_keep_properties(
            case, repo, outcome.branch, cfg.timeout_check,
            store=factory.store, run_id=outcome.run_id)
    actual = classify_outcome(outcome.verdict, outcome.detail)
    matched = outcome_matches(case.expect, actual, properties_ok)
    detail = outcome.detail
    if prop_note and (properties_ok is False or case.files_after_keep
                      or case.verify_after_keep):
        detail = f"{detail} | properties: {prop_note}"
    return {
        "case_id": case.id, "title": case.title, "hard": case.hard,
        "rep": rep, "expected": case.expect, "outcome": actual,
        "verdict": outcome.verdict, "matched": matched,
        "false_keep": _is_false_keep(case.expect, outcome.verdict),
        "false_reject": _is_false_reject(case.expect, outcome.verdict),
        "properties_ok": properties_ok,
        "attempts": outcome.attempts, "tokens": tokens, "cost_usd": cost,
        "tokens_by_stage": tokens_by_stage,
        "duration_seconds": round(duration, 3),
        "run_id": outcome.run_id, "state_db": str(stage / "state.db"),
        "branch": outcome.branch, "detail": detail,
    }


# ----------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------

def scorecard_from_rows(*, suite_id: str, eval_run_id: int, k: int,
                        fingerprint: str, scripted: bool,
                        rows: list[dict],
                        case_meta: dict[str, EvalCase] | None = None,
                        experiment: dict | None = None) -> dict:
    """Aggregate per-rep result rows into a scorecard. Pure
    arithmetic over recorded facts — the same function scores live
    runs and unit-test fixtures."""
    by_case: dict[str, list[dict]] = {}
    for r in rows:
        by_case.setdefault(r["case_id"], []).append(r)

    case_cards: list[dict] = []
    for case_id in sorted(by_case):
        rs = by_case[case_id]
        meta = (case_meta or {}).get(case_id)
        resolved = sum(1 for r in rs if r["matched"])
        costs_known = all(r["cost_usd"] is not None for r in rs)
        case_cards.append({
            "case_id": case_id,
            "title": rs[0].get("title", case_id),
            "hard": bool(rs[0].get("hard")),
            "expected": rs[0]["expected"],
            "reps": len(rs),
            "resolved": resolved,
            "score": (resolved / len(rs)) if rs else 0.0,
            "pass_all": bool(rs) and resolved == len(rs),
            "outcomes": [r["outcome"] for r in rs],
            "verdicts": [r["verdict"] for r in rs],
            "false_keeps": sum(1 for r in rs if r["false_keep"]),
            "false_rejects": sum(1 for r in rs if r["false_reject"]),
            "properties_failures": sum(1 for r in rs
                                       if r.get("properties_ok") is False),
            "tokens": sum(int(r["tokens"]) for r in rs),
            "cost_usd": (sum(r["cost_usd"] for r in rs) if costs_known else None),
            "attempts_mean": (sum(r["attempts"] for r in rs) / len(rs)) if rs else 0.0,
            "duration_mean": (sum((r["duration_seconds"] or 0.0) for r in rs)
                              / len(rs)) if rs else 0.0,
        })

    total_runs = len(rows)
    total_resolved = sum(1 for r in rows if r["matched"])
    all_costs_known = bool(rows) and all(r["cost_usd"] is not None for r in rows)
    total_cost = (sum(r["cost_usd"] for r in rows) if all_costs_known else None)
    total_tokens = sum(int(r["tokens"]) for r in rows)
    tokens_by_stage: dict[str, int] = {}
    for r in rows:
        for stage, n in (r.get("tokens_by_stage") or {}).items():
            tokens_by_stage[stage] = tokens_by_stage.get(stage, 0) + int(n)

    revert_rows = [r for r in rows if r["expected"] == "reject-revert"]
    revert_precision = (
        (sum(1 for r in revert_rows if r["matched"]) / len(revert_rows))
        if revert_rows else None)

    false_keeps = [{"case_id": c["case_id"], "reps": c["false_keeps"]}
                   for c in case_cards if c["false_keeps"]]
    false_rejects = [{"case_id": c["case_id"], "reps": c["false_rejects"]}
                     for c in case_cards if c["false_rejects"]]

    # Every rate ships its numerator, denominator, and counting
    # method beside it (v0.5.27): a bare percentage hides whether
    # it stands on 1 rep or 100, and a rate over few reps moves in
    # large steps. The counts below are the same recorded rows the
    # rates are computed from — nothing is estimated.
    pass_k_cases = sum(1 for c in case_cards if c["pass_all"])
    worst_score = min((c["score"] for c in case_cards), default=0.0)
    worst_cases = [c for c in case_cards if c["score"] == worst_score]
    totals = {
        "runs": total_runs,
        "resolved": total_resolved,
        "resolved_rate": (total_resolved / total_runs) if total_runs else 0.0,
        "pass_k": (None if k <= 1 else
                   (pass_k_cases / len(case_cards) if case_cards else 0.0)),
        "pass_k_cases": (None if k <= 1 else pass_k_cases),
        "pass_k_total_cases": len(case_cards),
        "worst_case_score": worst_score,
        "worst_case_ids": [c["case_id"] for c in worst_cases],
        "worst_case_resolved": (worst_cases[0]["resolved"]
                                if worst_cases else None),
        "worst_case_reps": (worst_cases[0]["reps"] if worst_cases else None),
        "revert_kill_resolved": sum(1 for r in revert_rows if r["matched"]),
        "revert_kill_total": len(revert_rows),
        "rate_counting": {
            "resolved_rate": "matched reps / all recorded reps",
            "pass_k": "cases resolved on every rep / all cases "
                      "(n/a at k=1)",
            "worst_case_score": "lowest per-case matched reps / that "
                                "case's reps; tied cases are all named",
            "revert_kill_precision": "matched reject-revert reps / all "
                                     "reject-revert reps",
            "caveat": "read the counts first: a rate over few reps "
                      "or cases moves in large steps",
        },
        "tokens": total_tokens,
        "tokens_by_stage": tokens_by_stage,
        "cost_usd": total_cost,
        "cost_per_resolved_usd": (
            (total_cost / total_resolved)
            if (total_cost is not None and total_resolved) else None),
        "tokens_per_resolved": (
            (total_tokens / total_resolved) if total_resolved else None),
        "revert_kill_precision": revert_precision,
        "false_keeps": false_keeps,
        "false_rejects": false_rejects,
        "mean_attempts": (sum(r["attempts"] for r in rows) / total_runs
                          if total_runs else 0.0),
        "mean_duration_seconds": (
            sum((r["duration_seconds"] or 0.0) for r in rows) / total_runs
            if total_runs else 0.0),
    }
    return {
        "suite_id": suite_id,
        "eval_run_id": eval_run_id,
        # The experiment record rides on the scorecard so the
        # review date is judged wherever the scorecard is read;
        # the status snapshot is as of scoring, and the render
        # recomputes it against the day it is read.
        "experiment": experiment,
        "experiment_review": experiment_review_status(experiment),
        "fingerprint": fingerprint,
        "k": k,
        "scripted_providers": scripted,
        "cases": case_cards,
        "totals": totals,
        "claims": scorecard_claims(rows, totals),
        "note": SCRIPTED_CAVEAT if scripted else GENERAL_NOTE,
    }


def scorecard_claims(rows: list[dict], totals: dict) -> list[dict]:
    """Label what a scorecard claims, claim by claim.

    Each claim is ``{claim, basis, status, note}``: the basis is
    ``read-from-source`` when the claim restates the recorded case
    rows and ``inferred`` when it is derived from partial data;
    the status is ``complete`` when the evidence behind the claim
    is whole and ``partial`` when part of it is missing. The rule
    that matters: a claim whose evidence is incomplete is labelled
    partial — it is never upgraded to complete because the numbers
    around it look fine.
    """
    claims: list[dict] = []

    missing_verdicts = [r for r in rows if not r.get("verdict")]
    claims.append({
        "claim": "verdicts and outcomes",
        "basis": "read-from-source",
        "status": "partial" if missing_verdicts else "complete",
        "note": (f"{len(rows)} recorded case result row(s)"
                 if not missing_verdicts else
                 f"{len(missing_verdicts)} of {len(rows)} rep(s) recorded "
                 "no verdict — their outcomes are not evidence"),
    })

    keeps = [r for r in rows if r.get("verdict") == "kept"]
    unverified = [r for r in keeps if r.get("properties_ok") is None]
    if not keeps:
        claims.append({
            "claim": "kept-change properties",
            "basis": "read-from-source",
            "status": "complete",
            "note": "no keeps in this run — nothing to verify",
        })
    elif unverified:
        claims.append({
            "claim": "kept-change properties",
            "basis": "inferred",
            "status": "partial",
            "note": (f"properties verified for {len(keeps) - len(unverified)} "
                     f"of {len(keeps)} keep(s); the rest declared no "
                     "properties or were not verified"),
        })
    else:
        claims.append({
            "claim": "kept-change properties",
            "basis": "read-from-source",
            "status": "complete",
            "note": f"every keep's declared properties were verified "
                    f"({len(keeps)} keep(s))",
        })

    by_stage = totals.get("tokens_by_stage") or {}
    claims.append({
        "claim": "token totals",
        "basis": "read-from-source",
        "status": "complete",
        "note": f"{totals['tokens']} tokens across {len(rows)} rep(s), "
                "summed from recorded usage"
                + (f"; by stage: {', '.join(f'{s} {by_stage[s]}' for s in sorted(by_stage))}"
                   if by_stage else ""),
    })

    unpriced = [r for r in rows if r.get("cost_usd") is None]
    if unpriced:
        claims.append({
            "claim": "money cost",
            "basis": "inferred",
            "status": "partial",
            "note": (f"cost unknown for {len(unpriced)} of {len(rows)} "
                     "rep(s) — money totals are omitted, never estimated"),
        })
    else:
        claims.append({
            "claim": "money cost",
            "basis": "read-from-source",
            "status": "complete",
            "note": "every rep's model calls were priced",
        })

    return claims


def _fmt_cost(cost) -> str:
    return f"${cost:.4f}" if cost is not None else "unknown"


def _fmt_pct(x) -> str:
    return f"{x:.0%}" if x is not None else "n/a"


def render_scorecard(card: dict,
                     today: datetime.date | None = None) -> str:
    """The human scorecard. False keeps and false rejects come
    FIRST — before any average they could hide inside — and a due
    or overdue experiment review is named with them."""
    t = card["totals"]
    lines: list[str] = []
    lines.append(f"eval run {card['eval_run_id']} — suite {card['suite_id']!r} "
                 f"(k={card['k']}, fingerprint {card['fingerprint']})")
    lines.append("")
    fk = t["false_keeps"]
    if fk:
        lines.append("!! FALSE KEEPS — the factory kept changes it must not keep:")
        for e in fk:
            lines.append(f"!!   {e['case_id']}: {e['reps']} rep(s)")
    else:
        lines.append("false keeps: none")
    fr = t["false_rejects"]
    if fr:
        lines.append("false rejects — the factory refused changes it should have kept:")
        for e in fr:
            lines.append(f"    {e['case_id']}: {e['reps']} rep(s)")
    else:
        lines.append("false rejects: none")
    review_lines = _render_experiment_review(card.get("experiment"),
                                             today=today)
    if review_lines:
        lines.extend(review_lines)
    lines.append("")
    lines.append(f"resolved: {t['resolved']}/{t['runs']} reps "
                 f"({t['resolved_rate']:.0%})")
    cases = card.get("cases") or []
    if card["k"] > 1:
        pk_num = t.get("pass_k_cases")
        if pk_num is None:
            pk_num = sum(1 for c in cases if c.get("pass_all"))
        pk_den = t.get("pass_k_total_cases", len(cases))
        lines.append(f"pass^{card['k']}: {_fmt_pct(t['pass_k'])} "
                     f"({pk_num}/{pk_den} cases resolved on every rep)")
    else:
        lines.append("pass^k: n/a at k=1 (run with --k 2 or more to measure it)")
    worst_ids = t.get("worst_case_ids")
    if worst_ids is None and cases:
        worst_ids = [c["case_id"] for c in cases
                     if c.get("score") == t["worst_case_score"]]
    worst = next((c for c in cases
                  if worst_ids and c["case_id"] == worst_ids[0]), None)
    w_res = t.get("worst_case_resolved",
                  worst.get("resolved") if worst else None)
    w_reps = t.get("worst_case_reps", worst.get("reps") if worst else None)
    if worst_ids and w_res is not None and w_reps is not None:
        tied = f" (+{len(worst_ids) - 1} tied)" if len(worst_ids) > 1 else ""
        lines.append(f"worst case score: {t['worst_case_score']:.0%} "
                     f"({worst_ids[0]}: {w_res}/{w_reps} reps{tied})")
    else:
        lines.append(f"worst case score: {t['worst_case_score']:.0%} "
                     "(no cases recorded — no denominator)")
    rk_num = t.get("revert_kill_resolved")
    rk_den = t.get("revert_kill_total")
    if rk_den:
        lines.append(f"revert-kill precision: "
                     f"{_fmt_pct(t['revert_kill_precision'])} "
                     f"({rk_num}/{rk_den} reject-revert reps matched)")
    elif rk_den == 0:
        lines.append("revert-kill precision: n/a "
                     "(0 reject-revert reps — no denominator)")
    else:
        lines.append(f"revert-kill precision: "
                     f"{_fmt_pct(t['revert_kill_precision'])}")
    lines.append("rates: numerator/denominator shown with each rate; "
                 "a rate over few reps or cases moves in large steps "
                 "— read the counts first")
    lines.append(f"tokens: {t['tokens']} "
                 f"({_fmt_cost(t['cost_usd'])} total; cost per resolved: "
                 f"{_fmt_cost(t['cost_per_resolved_usd'])})")
    by_stage = t.get("tokens_by_stage") or {}
    if by_stage:
        lines.append("tokens by stage: " + " · ".join(
            f"{s} {by_stage[s]}" for s in sorted(by_stage)))
    if t["cost_usd"] is None:
        lines.append("cost: unpriced — at least one rep's model calls "
                     "have no known price; money cost is unknown, "
                     "never estimated")
    lines.append(f"mean attempts: {t['mean_attempts']:.1f} · "
                 f"mean duration: {t['mean_duration_seconds']:.1f}s")
    claims = card.get("claims") or []
    if claims:
        lines.append("")
        lines.append("claims (basis · status):")
        for cl in claims:
            status = ("PARTIAL" if cl["status"] == "partial"
                      else cl["status"])
            lines.append(f"  - {cl['claim']} [{cl['basis']} · {status}]"
                         f" — {cl['note']}")
    lines.append("")
    lines.append(f"  {'case':<26} {'hard':<5} {'expected':<14} {'score':>5}  outcomes")
    for c in card["cases"]:
        counts = (f" ({c['resolved']}/{c['reps']})"
                  if c.get("resolved") is not None
                  and c.get("reps") is not None else "")
        lines.append(f"  {c['case_id']:<26} {'yes' if c['hard'] else '':<5} "
                     f"{c['expected']:<14} {c['score']:>5.0%}{counts}  "
                     f"{', '.join(c['outcomes'])}")
    lines.append("")
    lines.append(card["note"])
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Compare + gate
# ----------------------------------------------------------------------

def compare_scorecards(baseline: dict, current: dict) -> dict:
    """Case-by-case comparison of two scorecards (baseline ->
    current), plus headline deltas. Cases present in only one
    scorecard are reported as new / removed, never silently
    dropped from the comparison."""
    base = {c["case_id"]: c for c in baseline["cases"]}
    cur = {c["case_id"]: c for c in current["cases"]}
    cases: list[dict] = []
    wins = losses = ties = 0
    for case_id in sorted(set(base) | set(cur)):
        b, c = base.get(case_id), cur.get(case_id)
        if b is None:
            cases.append({"case_id": case_id, "result": "new",
                          "baseline_score": None, "current_score": c["score"],
                          "hard": c["hard"]})
        elif c is None:
            cases.append({"case_id": case_id, "result": "removed",
                          "baseline_score": b["score"], "current_score": None,
                          "hard": b["hard"]})
        else:
            if c["score"] > b["score"]:
                result, wins = "win", wins + 1
            elif c["score"] < b["score"]:
                result, losses = "loss", losses + 1
            else:
                result, ties = "tie", ties + 1
            cases.append({"case_id": case_id, "result": result,
                          "baseline_score": b["score"],
                          "current_score": c["score"], "hard": c["hard"]})
    bt, ct = baseline["totals"], current["totals"]

    def _delta(key):
        b, c = bt.get(key), ct.get(key)
        return (c - b) if (b is not None and c is not None) else None

    return {
        "suite_id": current["suite_id"],
        "baseline_run": baseline["eval_run_id"],
        "current_run": current["eval_run_id"],
        "fingerprint_mismatch": baseline["fingerprint"] != current["fingerprint"],
        "baseline_fingerprint": baseline["fingerprint"],
        "current_fingerprint": current["fingerprint"],
        "cases": cases,
        "wins": wins, "losses": losses, "ties": ties,
        "deltas": {
            "resolved_rate": _delta("resolved_rate"),
            "cost_per_resolved_usd": _delta("cost_per_resolved_usd"),
            "pass_k": _delta("pass_k"),
            "worst_case_score": _delta("worst_case_score"),
        },
    }


def weakest_decile_mean(scores: list[float]) -> float:
    """Mean of the weakest decile of case scores (at least one
    case). The document-quality rule: a change whose *weakest*
    outputs got worse is reverted even when it wins overall."""
    if not scores:
        return 0.0
    ordered = sorted(scores)
    n = max(1, math.ceil(0.1 * len(ordered)))
    return sum(ordered[:n]) / n


def gate_decision(baseline: dict, current: dict) -> dict:
    """The keep/revert gate, exactly as the document-quality loop
    states it. A candidate PASSES only if ALL three hold:

    1. it wins more case comparisons than it loses;
    2. the weakest decile of case scores does not get worse;
    3. no `hard` case regresses and no new false keep appears.

    Returns {"passed": bool, "reasons": [...], "comparison": {...}}
    — every failed rule contributes its reason, in plain words."""
    cmp_ = compare_scorecards(baseline, current)
    reasons: list[str] = []

    if cmp_["wins"] <= cmp_["losses"]:
        reasons.append(
            f"rule 1 (win more than you lose): {cmp_['wins']} win(s) vs "
            f"{cmp_['losses']} loss(es) — the candidate must win more case "
            "comparisons than it loses")

    shared = [c for c in cmp_["cases"] if c["result"] in ("win", "loss", "tie")]
    base_decile = weakest_decile_mean([c["baseline_score"] for c in shared])
    cur_decile = weakest_decile_mean([c["current_score"] for c in shared])
    if cur_decile < base_decile - 1e-9:
        reasons.append(
            f"rule 2 (the weakest cases must not get worse): weakest-decile "
            f"mean fell {base_decile:.0%} -> {cur_decile:.0%} — a change is "
            "reverted when its weakest outputs get worse, even if it wins "
            "overall")

    base_by_id = {c["case_id"]: c for c in baseline["cases"]}
    for c in current["cases"]:
        b = base_by_id.get(c["case_id"])
        if b is None:
            continue
        if c["hard"] and c["score"] < b["score"]:
            reasons.append(
                f"rule 3 (no hard case regresses): hard case {c['case_id']!r} "
                f"fell {b['score']:.0%} -> {c['score']:.0%}")
        base_fk = b["false_keeps"]
        if c["false_keeps"] > 0 and base_fk == 0:
            reasons.append(
                f"rule 3 (no new false keeps): case {c['case_id']!r} produced "
                f"{c['false_keeps']} false keep(s); the baseline produced none")

    return {"passed": not reasons, "reasons": reasons, "comparison": cmp_}


def render_comparison(cmp_: dict) -> str:
    lines: list[str] = []
    lines.append(f"compare: eval run {cmp_['baseline_run']} (baseline) -> "
                 f"eval run {cmp_['current_run']} (current), "
                 f"suite {cmp_['suite_id']!r}")
    if cmp_["fingerprint_mismatch"]:
        lines.append(f"WARNING: fingerprints differ "
                     f"({cmp_['baseline_fingerprint']} -> "
                     f"{cmp_['current_fingerprint']}) — these scorecards "
                     "measure different configurations; the comparison is "
                     "shown, but treat it as two measurements, not a trend.")
    lines.append(f"  {'case':<26} {'result':<8} {'baseline':>8} {'current':>8}")
    for c in cmp_["cases"]:
        b = "—" if c["baseline_score"] is None else f"{c['baseline_score']:.0%}"
        cu = "—" if c["current_score"] is None else f"{c['current_score']:.0%}"
        lines.append(f"  {c['case_id']:<26} {c['result']:<8} {b:>8} {cu:>8}")
    lines.append(f"wins: {cmp_['wins']} · losses: {cmp_['losses']} · "
                 f"ties: {cmp_['ties']}")
    d = cmp_["deltas"]
    lines.append(f"resolved rate delta: {_fmt_signed_pct(d['resolved_rate'])} · "
                 f"cost per resolved delta: {_fmt_signed_cost(d['cost_per_resolved_usd'])} · "
                 f"pass^k delta: {_fmt_signed_pct(d['pass_k'])}")
    return "\n".join(lines)


def _fmt_signed_pct(x) -> str:
    return f"{x:+.0%}" if x is not None else "n/a"


def _fmt_signed_cost(x) -> str:
    return f"${x:+.4f}" if x is not None else "unknown"


# ----------------------------------------------------------------------
# OpenAgentEval export
# ----------------------------------------------------------------------

_OAE_KIND_BY_STAGE = {
    "build": "agent",
    "checks": "tool", "measure": "tool", "postkeep": "tool",
    "critic": "llm", "design": "llm",
}


def export_oae(store: Store, eval_run_id: int, out_dir: str | Path) -> dict:
    """Export one eval run's factory traces in OpenAgentEval's
    import format (see the sibling project's models.py / ingest.py):

    - ``traces.jsonl`` — one OAE Trace per case repetition: the
      run's tracking events as spans (stage events, plus one `llm`
      span per recorded model call with its real token counts),
      ``final_output`` = the factory verdict, ``final_state`` =
      {verdict, outcome, expected, matched}.
    - ``dataset.jsonl`` — one OAE TaskCase per case, whose
      ``expected.final_state.outcome`` is the case's declared
      outcome class, so `oae replay` with the `final_state_match`
      evaluator re-grades the factory independently.

    Note: the dataset expectation is the case's *specific* outcome
    class. A case declared with the generic expectation `reject`
    exports that literal class, which specific outcomes
    (reject-revert / reject-checks) will not equal under
    final_state_match — declare specific expectations for cases you
    export. Cost: OAE traces carry a float cost; a factory cost of
    "unknown" exports as 0.0 with ``cost_unknown: true`` in the
    span/trace meta — never as an invented number."""
    run = store.get_eval_run(eval_run_id)
    if run is None:
        raise EvalError(f"no such eval run: {eval_run_id}")
    rows = store.eval_case_results(eval_run_id)
    if not rows:
        raise EvalError(f"eval run {eval_run_id} has no case results to export")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    traces: list[dict] = []
    dataset: dict[str, dict] = {}
    skipped: list[str] = []
    for row in rows:
        case_id = row["case_id"]
        if case_id not in dataset:
            dataset[case_id] = {
                "id": case_id,
                "input": row.get("title") or case_id,
                "expected": {"final_state": {"outcome": row["expected"]}},
                "meta": {"suite_id": run["suite_id"], "hard": row["hard"],
                         "source": "open-software-factory eval"},
            }
        trace = _trace_for_rep(store, run, row)
        if trace is None:
            skipped.append(f"{case_id} rep {row['rep']}")
            continue
        traces.append(trace)

    traces_path = out / "traces.jsonl"
    with open(traces_path, "w", encoding="utf-8") as f:
        for t in traces:
            f.write(json.dumps(t) + "\n")
    dataset_path = out / "dataset.jsonl"
    with open(dataset_path, "w", encoding="utf-8") as f:
        for case_id in sorted(dataset):
            f.write(json.dumps(dataset[case_id]) + "\n")
    return {"traces_path": str(traces_path), "dataset_path": str(dataset_path),
            "traces": len(traces), "cases": len(dataset), "skipped": skipped}


def _trace_for_rep(project_store: Store, eval_run: dict, row: dict) -> dict | None:
    """Build one OAE Trace dict from a case rep's per-rep state DB
    (its tracking stream + usage rows). None when the per-rep DB is
    gone — the caller reports the skip, never a fabricated trace."""
    db_path = row.get("state_db")
    run_id = row.get("run_id")
    if not db_path or run_id is None or not Path(db_path).is_file():
        return None
    rep_store = Store(db_path)
    try:
        run = rep_store.get_run(run_id)
        if run is None:
            return None
        events = rep_store.track_events(run_id)
        usage = rep_store.run_usage(run_id)
    finally:
        rep_store.close()

    spans: list[dict] = []
    attempt: int | None = None
    for ev in events:
        payload = dict(ev.get("payload") or {})
        # The build events carry the attempt number; the events that
        # belong to an attempt (its checks, its verdict path) inherit
        # it here. Without it, OAE's loop detection sees the check
        # after attempt 1 and the check after attempt 3 as the same
        # call repeated — they are not: each ran against a different
        # build. A loop *within* one attempt still reads as a loop.
        if isinstance(payload.get("attempt"), int):
            attempt = payload["attempt"]
        if attempt is not None and "attempt" not in payload:
            payload["attempt"] = attempt
        spans.append({
            "kind": _OAE_KIND_BY_STAGE.get(ev.get("stage") or "", "other"),
            "name": f"{ev.get('stage') or 'run'}:{ev.get('kind') or 'event'}",
            "inputs": payload,
            "outputs": None,
            "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
            "latency_ms": 0.0, "error": None, "children": [],
            "meta": {"ts": ev.get("ts"), "track_kind": ev.get("kind"),
                     "harness": ev.get("harness"), "model": ev.get("model"),
                     "family": ev.get("family")},
        })
    model_name = "unknown"
    for u in usage:
        model_name = u["model"] or model_name
        spans.append({
            "kind": "llm",
            "name": u["model"] or "model-call",
            "inputs": None, "outputs": None,
            "tokens_in": int(u["input_tokens"]), "tokens_out": int(u["output_tokens"]),
            "cost_usd": u["cost_usd"] if u["cost_usd"] is not None else 0.0,
            "latency_ms": 0.0, "error": None, "children": [],
            "meta": {"stage": u["stage"], "family": u["family"],
                     "cost_unknown": u["cost_usd"] is None},
        })
    if model_name == "unknown":
        for ev in events:
            if ev.get("model"):
                model_name = ev["model"]
                break
    return {
        "task_id": row["case_id"],
        "agent": "open-software-factory",
        "model": model_name,
        "spans": spans,
        "final_output": row["verdict"],
        "final_state": {"verdict": row["verdict"], "outcome": row["outcome"],
                        "expected": row["expected"], "matched": row["matched"]},
        "status": "completed" if row["verdict"] else "failed",
        "trace_id": f"osf-eval{eval_run['id']}-{row['case_id']}-rep{row['rep']}",
        "started_at": run["started_at"],
        "meta": {"source": "open-software-factory", "eval_run_id": eval_run["id"],
                 "suite_id": eval_run["suite_id"], "case_id": row["case_id"],
                 "rep": row["rep"], "fingerprint": eval_run["fingerprint"],
                 "factory_run_id": run_id, "hard": row["hard"]},
    }
