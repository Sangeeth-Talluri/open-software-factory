"""Agent tracking: one ordered event stream per run.

The factory has always recorded stage events (``events`` table).
Tracking formalizes them into a stream an operator — or the board —
can follow live: every event is stamped with the identity of the
agent acting at that moment (harness, model, model family), and live
runs beat a heartbeat so a working run can be told from a dead one.

    run_started ─► stage_entered ─► agent_action / check_result ─►
    stage_exited ─► … ─► escalation / human_stop ─► verdict

Kinds: ``run_started``, ``stage_entered``, ``stage_exited``,
``agent_action``, ``check_result``, ``escalation``, ``heartbeat``,
``human_stop``, ``verdict``, ``factory_problem``.

A ``factory_problem`` event is the run's structured way to report
that the *factory itself* — not the change being built — is
broken: a missing file, a credential that does not work, a tool
failing silently. See :func:`report_factory_problem`.

The scorecard at the bottom of this module is derived ONLY from
recorded facts (runs, check results, usage rows, track events). It
reports what the database can prove — attempts, verdicts, revert-test
kills, tokens — and marks cost *unknown* unless every recorded call
for the agent was priced in factory.yaml.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .store import Store

KINDS = (
    "run_started", "stage_entered", "stage_exited", "agent_action",
    "check_result", "escalation", "heartbeat", "human_stop", "verdict",
    "factory_problem",
)

# Categories for report_factory_problem: what kind of factory-side
# trouble a run hit. A closed list on purpose — a report an operator
# cannot classify at a glance is a report that gets ignored.
PROBLEM_CATEGORIES = (
    "missing_file", "dead_credential", "silent_tool_failure",
    "environment", "other",
)

# (stage, kind) pairs from the pipeline's run log -> tracking kind.
# Anything unmapped is an agent_action: something happened, and the
# stream should say so rather than drop it.
_KIND_MAP = {
    ("intake", "received"): "run_started",
    ("build", "start"): "stage_entered",
    ("build", "done"): "stage_exited",
    ("build", "escalated"): "escalation",
    ("build", "escalation-skipped"): "escalation",
    ("build", "human-only-requested"): "human_stop",
    ("intake", "human-only"): "human_stop",
    ("critic", "review"): "agent_action",
    ("design", "done"): "stage_exited",
    ("factory", "problem"): "factory_problem",
}


def kind_for(stage: str, kind: str) -> str:
    """Map a pipeline (stage, kind) event to a tracking kind."""
    if (stage, kind) in _KIND_MAP:
        return _KIND_MAP[(stage, kind)]
    if stage == "checks" or stage == "measure" or stage == "postkeep":
        return "check_result"
    if stage == "verdict":
        return "verdict"
    return "agent_action"


@dataclass
class AgentIdentity:
    """Who is acting: a harness driving a model of some family.
    The host itself acts as harness='factory' with no model."""

    harness: str
    model: str | None = None
    family: str | None = None


HOST = AgentIdentity("factory")


class TrackRecorder:
    """Emits tracking events for one factory (one store).

    ``identities`` maps a pipeline stage to the agent acting in it;
    stages without an entry are the host's own actions, except the
    run-level events (intake/verdict), which are attributed to the
    build agent — it is the run's principal actor.
    """

    def __init__(self, store: Store, identities: dict[str, AgentIdentity]):
        self.store = store
        self.identities = identities
        self.last_stage = ""

    def identity_for(self, stage: str) -> AgentIdentity:
        if stage in self.identities:
            return self.identities[stage]
        if stage in ("intake", "verdict"):
            return self.identities.get("build", HOST)
        return HOST

    def emit(self, run_id: int, stage: str, kind: str, detail: dict | None = None):
        detail = detail or {}
        ident = self.identity_for(stage)
        self.store.log_track_event(
            run_id, kind_for(stage, kind), stage,
            harness=ident.harness, model=ident.model, family=ident.family,
            payload=detail,
        )
        self.last_stage = stage
        self.store.beat_heartbeat(run_id, stage)

    def heartbeat(self, run_id: int):
        self.store.beat_heartbeat(run_id, self.last_stage)


# ----------------------------------------------------------------------
# Factory-problem reports
# ----------------------------------------------------------------------

def report_factory_problem(store: Store, run_id: int, category: str,
                           summary: str, *, detail: dict | None = None,
                           stage: str = "factory") -> None:
    """Record that the factory itself misbehaved during a run.

    This is the structured channel for problems with the run's
    *environment*, as opposed to problems with the change being
    built (those are check failures and critic findings): a spec or
    rules file that should exist and does not (``missing_file``), a
    credential that does not work (``dead_credential``), a tool that
    failed without surfacing an error (``silent_tool_failure``),
    other environment trouble (``environment``), or anything else
    (``other``). The report lands in the run's tracking stream as a
    ``factory_problem`` event attributed to the host, so the board
    and `osf track` surface it next to the run it hurt; it never
    changes the run's verdict by itself.
    """
    if category not in PROBLEM_CATEGORIES:
        raise ValueError(
            f"unknown factory-problem category {category!r}; expected "
            f"one of {', '.join(PROBLEM_CATEGORIES)}")
    payload = {"category": category, "summary": summary}
    if detail:
        payload.update(detail)
    store.log_track_event(run_id, "factory_problem", stage,
                          harness=HOST.harness, model=None, family=None,
                          payload=payload)


def factory_problems(store: Store, run_id: int) -> list[dict]:
    """A run's factory-problem reports, oldest first: the payload
    of each ``factory_problem`` tracking event (category, summary,
    plus any detail the reporter attached)."""
    return [dict(ev.get("payload") or {})
            for ev in store.track_events(run_id)
            if ev.get("kind") == "factory_problem"]


# ----------------------------------------------------------------------
# Views over the recorded stream
# ----------------------------------------------------------------------

def run_agent(store: Store, run: dict) -> AgentIdentity:
    """The run's principal agent. Model comes from the tracking
    stream (the runs table predates model recording); runs from
    before tracking existed honestly report model=None."""
    model = None
    for ev in store.track_events(run["id"]):
        if ev["kind"] == "run_started" and ev.get("model"):
            model = ev["model"]
            break
        if model is None and ev.get("model"):
            model = ev["model"]
    return AgentIdentity(run.get("harness") or "?", model, run.get("build_family"))


def run_status(store: Store, run: dict, *, stale_after: float = 120.0,
               now: float | None = None) -> dict:
    """A live view of one run: status, current/last stage, timing.

    Status: the verdict for finished runs; 'running' while the
    heartbeat is fresh; 'stale' when a still-open run's heartbeat is
    older than ``stale_after`` seconds (presumed dead — eligible for
    ``osf resume``); 'interrupted' for runs already marked so."""
    now = time.time() if now is None else now
    last = store.last_track_event(run["id"])
    hb = store.heartbeat(run["id"])
    last_ts = None
    for cand in (hb["ts"] if hb else None,
                 last["ts"] if last else None,
                 run["started_at"]):
        if cand is not None:
            last_ts = cand
            break
    stage = (hb or {}).get("stage") or (last or {}).get("stage") or ""
    if run["state"] == "finished":
        status = run["verdict"] or "finished"
    elif run["state"] == "interrupted":
        status = "interrupted"
    elif last_ts is not None and (now - last_ts) > stale_after:
        status = "stale"
    else:
        status = "running"
    end = run["finished_at"] or now
    return {
        "run_id": run["id"],
        "item_id": run["item_id"],
        "status": status,
        "stage": stage,
        "verdict": run["verdict"],
        "attempts": run["attempts"],
        "duration_seconds": max(0.0, end - run["started_at"]),
        "last_event_age_seconds": (now - last_ts) if last_ts is not None else None,
    }


def recent_runs_view(store: Store, *, stale_after: float = 120.0,
                     limit: int = 20, agent: str | None = None,
                     now: float | None = None) -> list[dict]:
    """Rows for `osf track`: recent runs with agent identity, live
    status, duration, and cost (None = unknown, never invented)."""
    now = time.time() if now is None else now
    rows = []
    for run in store.list_runs_recent(limit):
        ident = run_agent(store, run)
        if agent:
            needle = agent.lower()
            hay = " ".join(str(x or "") for x in
                           (ident.harness, ident.model, ident.family)).lower()
            if needle not in hay:
                continue
        view = run_status(store, run, stale_after=stale_after, now=now)
        item = store.get_item(run["item_id"]) or {}
        totals = store.usage_totals(run["id"])
        view.update({
            "title": item.get("title", ""),
            "harness": ident.harness,
            "model": ident.model,
            "family": ident.family,
            "dry_run": bool(run.get("dry_run")),
            "input_tokens": totals["input_tokens"],
            "output_tokens": totals["output_tokens"],
            "cost_usd": totals["cost_usd"],
        })
        rows.append(view)
    return rows


def scorecard(store: Store) -> list[dict]:
    """Per-agent scorecard, aggregated only from recorded facts.

    One row per (harness, model, family) that has run. ``revert_kills``
    counts runs where the revert-test check row recorded a failure —
    i.e. the acceptance check still passed with the fix reverted, so
    the change was rejected as unproven. ``avg_attempts`` is over
    finished runs. Cost follows the house rule: a number only when
    every recorded call for the agent was priced, else None.
    """
    agents: dict[tuple, dict] = {}
    for run in store.list_runs():
        ident = run_agent(store, run)
        key = (ident.harness, ident.model, ident.family)
        row = agents.setdefault(key, {
            "harness": ident.harness, "model": ident.model,
            "family": ident.family, "runs": 0, "keeps": 0, "rejects": 0,
            "needs_human": 0, "failed": 0, "stopped": 0, "unfinished": 0,
            "revert_kills": 0, "_attempt_sum": 0, "_finished": 0,
            "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
            "_cost_unknown": False,
        })
        row["runs"] += 1
        verdict = run["verdict"]
        if verdict == "kept":
            row["keeps"] += 1
        elif verdict == "rejected":
            row["rejects"] += 1
        elif verdict == "needs-human":
            row["needs_human"] += 1
        elif verdict == "failed":
            row["failed"] += 1
        elif verdict == "stopped":
            row["stopped"] += 1
        if run["state"] == "finished":
            row["_attempt_sum"] += run["attempts"]
            row["_finished"] += 1
        else:
            row["unfinished"] += 1
        checks = store.run_checks(run["id"])
        if any(c["name"] == "revert-test" and not c["passed"] for c in checks):
            row["revert_kills"] += 1
        totals = store.usage_totals(run["id"])
        row["input_tokens"] += totals["input_tokens"]
        row["output_tokens"] += totals["output_tokens"]
        if totals["cost_usd"] is None:
            row["_cost_unknown"] = True
        else:
            row["cost_usd"] += totals["cost_usd"]
    out = []
    for row in agents.values():
        finished = row.pop("_finished")
        attempt_sum = row.pop("_attempt_sum")
        unknown = row.pop("_cost_unknown")
        row["avg_attempts"] = (attempt_sum / finished) if finished else None
        row["cost_usd"] = None if unknown else row["cost_usd"]
        out.append(row)
    out.sort(key=lambda r: (-r["runs"], str(r["harness"]), str(r["model"])))
    return out
