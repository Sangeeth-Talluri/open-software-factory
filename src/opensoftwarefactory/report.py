"""Run reports: one markdown file per run, rendered from the state DB.

The report is the run's own record — stages, check results with
checked-counts, the revert test, critic findings, the verdict, and
any rule the run proposes adding to rules/.
"""

from __future__ import annotations

import time
from pathlib import Path

from .config import FactoryConfig
from .holds import hold_state
from .items import WorkItem
from .models import canonical_model
from .stops import STOP_KIND_LABELS, classify_stop
from .store import Store

VERDICT_EMOJI = {
    "kept": "✅ kept",
    "rejected": "⛔ rejected",
    "needs-human": "✋ needs a human",
    "failed": "❌ failed",
    "stopped": "🛑 stopped (circuit breaker)",
}


def cost_summary(store: Store, run_id: int) -> dict:
    """A run's cost/usage summary (v0.5.2; per-request rows and
    by-canonical-model grouping v0.5.7): tokens by stage, and
    the money cost when — and only when — every recorded call was
    priced from recorded rates. ``priced`` is False and
    ``cost_usd`` is None otherwise: the run is *unpriced*, its
    money cost unknown, never estimated. Shared by the run report
    and the board so the two surfaces cannot disagree."""
    totals = store.usage_totals(run_id)
    stages = []
    for stage in sorted(totals["by_stage"]):
        b = totals["by_stage"][stage]
        stages.append({
            "stage": stage,
            "calls": b["calls"],
            "input_tokens": b["input_tokens"],
            "output_tokens": b["output_tokens"],
            "total_tokens": b["input_tokens"] + b["output_tokens"],
            "cost_usd": b["cost_usd"],
            "priced": b["cost_usd"] is not None,
        })
    # Per-request rows and a by-canonical-model grouping (v0.5.7):
    # each recorded call is one request with its own cost, and the
    # same model served by two hosts groups under one canonical
    # name instead of splitting by id spelling. A group's cost is
    # a number only when every call in it was priced — the same
    # honesty rule as the run total, applied per group.
    requests = []
    by_model: dict[str, dict] = {}
    for u in store.run_usage(run_id):
        canon = canonical_model(u["model"])
        requests.append({
            "stage": u["stage"],
            "model": u["model"],
            "canonical_model": canon,
            "family": u["family"],
            "input_tokens": u["input_tokens"],
            "output_tokens": u["output_tokens"],
            "total_tokens": u["input_tokens"] + u["output_tokens"],
            "cost_usd": u["cost_usd"],
            "priced": u["cost_usd"] is not None,
        })
        g = by_model.setdefault(canon, {
            "canonical_model": canon, "models": set(), "calls": 0,
            "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
        })
        g["models"].add(u["model"])
        g["calls"] += 1
        g["input_tokens"] += u["input_tokens"]
        g["output_tokens"] += u["output_tokens"]
        if u["cost_usd"] is None:
            g["cost_usd"] = None
        elif g["cost_usd"] is not None:
            g["cost_usd"] += u["cost_usd"]
    models = []
    for canon in sorted(by_model):
        g = by_model[canon]
        models.append({
            "canonical_model": canon,
            "models": sorted(g["models"]),
            "calls": g["calls"],
            "input_tokens": g["input_tokens"],
            "output_tokens": g["output_tokens"],
            "total_tokens": g["input_tokens"] + g["output_tokens"],
            "cost_usd": g["cost_usd"],
            "priced": g["cost_usd"] is not None,
        })
    return {
        "stages": stages,
        "requests": requests,
        "by_model": models,
        "calls": totals["calls"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "total_tokens": totals["input_tokens"] + totals["output_tokens"],
        "cost_usd": totals["cost_usd"],
        "priced": totals["cost_usd"] is not None,
    }


# Event kinds that mean a human was needed, or a human decision
# was used, during a run. ``budget-exceeded`` is the (stage, kind)
# pair ("budget", "exceeded"); ``needs-human-verdict`` is the
# ("verdict", "needs-human") pair.
ATTENTION_KINDS = (
    "human-only",
    "human-only-requested",
    "human-approved",
    "human-approved-override",
    "budget-exceeded",
    "needs-human-verdict",
)

_ATTENTION_LABELS = {
    "human-only": "stopped at a human-only action at intake",
    "human-only-requested": "agent requested a human-only action",
    "human-approved": "recorded human approval used at intake",
    "human-approved-override":
        "recorded human approval covered a requested action",
    "budget-exceeded": "budget ceiling exceeded; run stopped",
    "needs-human-verdict": "run ended with a needs-human verdict",
}


def attention_summary(store: Store, run_id: int) -> dict:
    """A run's human-attention cost (v0.5.3): how many times the
    run needed a human, or used a recorded human decision.

    Counted only from the run's recorded events — never
    estimated. ``counts`` carries every kind in
    ``ATTENTION_KINDS`` (zero when absent). ``total`` is the
    number of human touches: every counted event, except that a
    needs-human verdict is not counted again when the human-only
    stop that caused it is already recorded — that is one time a
    human was needed, not two. The verdict still counts on its
    own when no stop event explains it, so a run that ended
    needing a human never reads as zero-touch. Efficiency is
    accepted work per unit of scarce resource, and human
    attention is one of those resources: a run that saves tokens
    by exhausting its user has only moved the bill."""
    counts = {kind: 0 for kind in ATTENTION_KINDS}
    for e in store.run_events(run_id):
        if e["stage"] == "budget" and e["kind"] == "exceeded":
            counts["budget-exceeded"] += 1
        elif e["stage"] == "verdict" and e["kind"] == "needs-human":
            counts["needs-human-verdict"] += 1
        elif e["kind"] in counts:
            counts[e["kind"]] += 1
    stops = counts["human-only"] + counts["human-only-requested"]
    total = (sum(counts.values()) - counts["needs-human-verdict"]
             + (counts["needs-human-verdict"] if stops == 0 else 0))
    return {"counts": counts, "total": total}


def render_report(store: Store, run_id: int, item: WorkItem,
                  verdict: str, detail: str,
                  stop_kind: str | None = None) -> str:
    run = store.get_run(run_id) or {}
    events = store.run_events(run_id)
    if stop_kind is None:
        # Recorded kind wins; older runs (NULL) are classified
        # from their recorded verdict, detail, and events.
        stop_kind = run.get("stop_kind") or classify_stop(
            verdict, detail, events)
    checks = store.run_checks(run_id)
    lines = [
        f"# Factory run {run_id} — {item.id}: {item.title}",
        "",
        f"**Verdict:** {VERDICT_EMOJI.get(verdict, verdict)} — {detail}",
        f"**Stop kind:** {STOP_KIND_LABELS.get(stop_kind, stop_kind)}",
        f"**Harness:** {run.get('harness')} · **Build model family:** "
        f"{run.get('build_family')} · **Critic model family:** {run.get('critic_family')}",
        f"**Attempts:** {run.get('attempts')}",
        "",
        "## Stages",
        "",
    ]
    for e in events:
        ts = time.strftime("%H:%M:%S", time.localtime(e["ts"]))
        det = e["detail"]
        summary = ", ".join(f"{k}={v}" for k, v in det.items())[:220]
        lines.append(f"- `{ts}` **{e['stage']} / {e['kind']}** — {summary}")
    lines += ["", "## Checks", ""]
    if checks:
        lines.append("| Check | Exit | Checked | Passed | Note |")
        lines.append("| --- | --- | --- | --- | --- |")
        for c in checks:
            lines.append(
                f"| {c['name']} | {c['exit_code']} | {c['checked_count']} | "
                f"{'yes' if c['passed'] else 'NO'} | {c['reason']} |"
            )
    else:
        lines.append("(no checks ran)")
    # Acceptance criteria (only when the spec declared them, so
    # reports for criteria-free specs are unchanged): each
    # criterion with the proof it named and its recorded state.
    # Mechanical proofs show their last recorded check result;
    # flow:/manual: proofs are awaiting human proof — never
    # reported as verified.
    if getattr(item, "criteria", None):
        last_check = {}
        for c in checks:
            last_check[c["name"]] = c
        lines += ["", "## Acceptance criteria", ""]
        for i, crit in enumerate(item.criteria):
            if crit.is_human:
                status = "awaiting human proof (not machine-verified)"
            else:
                row = last_check.get(f"criterion-{i + 1}")
                if row is None:
                    status = "proof not run"
                elif row["passed"]:
                    status = (f"proof passed "
                              f"(checked {row['checked_count']})")
                else:
                    status = f"proof FAILED ({row['reason']})"
            lines.append(f"{i + 1}. {crit.text} "
                         f"[proof: {crit.proof}] — {status}")
    usage_rows = store.run_usage(run_id)
    if usage_rows:
        totals = store.usage_totals(run_id)
        summary = cost_summary(store, run_id)
        lines += ["", "## Usage & cost", "",
                  "Per-request cost — one row per recorded model call. "
                  "The canonical model name is the same on every host, "
                  "so one model's requests group together below even "
                  "when their recorded ids differ.",
                  "",
                  "| Stage | Model | Canonical model | Family | Input tokens | Output tokens | Cost (USD) |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for u in summary["requests"]:
            cost = f"{u['cost_usd']:.4f}" if u["cost_usd"] is not None else "unknown"
            lines.append(
                f"| {u['stage']} | {u['model']} | {u['canonical_model']} | "
                f"{u['family']} | {u['input_tokens']} | "
                f"{u['output_tokens']} | {cost} |"
            )
        lines += ["", "**Cost summary (by stage):**", "",
                  "| Stage | Calls | Input | Output | Total tokens | Cost (USD) |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for s in summary["stages"]:
            scost = (f"{s['cost_usd']:.4f}" if s["cost_usd"] is not None
                     else "unpriced")
            lines.append(
                f"| {s['stage']} | {s['calls']} | {s['input_tokens']} | "
                f"{s['output_tokens']} | {s['total_tokens']} | {scost} |")
        lines += ["", "**Cost summary (by canonical model):**", "",
                  "| Canonical model | Recorded id(s) | Calls | Input | Output | Total tokens | Cost (USD) |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for g in summary["by_model"]:
            gcost = (f"{g['cost_usd']:.4f}" if g["cost_usd"] is not None
                     else "unpriced")
            lines.append(
                f"| {g['canonical_model']} | {', '.join(g['models'])} | "
                f"{g['calls']} | {g['input_tokens']} | "
                f"{g['output_tokens']} | {g['total_tokens']} | {gcost} |")
        if summary["priced"]:
            money = f"${summary['cost_usd']:.4f} (from recorded prices)"
        else:
            money = ("unpriced — money cost unknown "
                     "(not every model has a known price; never estimated)")
        lines.append("")
        lines.append(
            f"**Totals:** {totals['input_tokens']} input + "
            f"{totals['output_tokens']} output tokens across "
            f"{totals['calls']} model call(s); cost: {money}.")
    attention = attention_summary(store, run_id)
    total = attention["total"]
    noun = "human touch" if total == 1 else "human touches"
    lines += ["", "## Human attention", "",
              f"**{total} {noun}** recorded for this run "
              "(counted from recorded events only; never estimated)."]
    for kind in ATTENTION_KINDS:
        n = attention["counts"][kind]
        if not n:
            continue
        note = ""
        if kind == "needs-human-verdict" and (
                attention["counts"]["human-only"]
                or attention["counts"]["human-only-requested"]):
            note = " (the stop above; not counted twice)"
        lines.append(f"- {kind}: {n} — {_ATTENTION_LABELS[kind]}{note}")
    # Change restraint (v0.5.8): the deterministic risky-logic /
    # test report recorded when the critic saw the diff. A
    # warning for the human, never a gate; heuristic, not proof.
    restraint = [e["detail"] for e in events
                 if e["stage"] == "restraint" and e["kind"] == "report"]
    if restraint:
        r = restraint[-1]
        lines += ["", "## Change restraint", "",
                  f"**{r.get('verdict', 'ok')}** — {r.get('message', '')} "
                  "(deterministic path/keyword heuristic over the diff; "
                  "a warning, not a gate, and not proof).",
                  "",
                  f"- Files changed: {r.get('file_count', 0)} "
                  f"(+{r.get('lines_added', 0)} / "
                  f"-{r.get('lines_removed', 0)} lines)"
                  + (f"; deleted: {', '.join(r['files_deleted'])}"
                     if r.get("files_deleted") else ""),
                  f"- Test files touched: "
                  + (", ".join(r["test_files"]) if r.get("test_files")
                     else "none")]
        for area, paths in (r.get("risky_areas") or {}).items():
            lines.append(f"- Risky area **{area}**: {', '.join(paths)}")
        if not r.get("risky_areas"):
            lines.append("- Risky areas touched: none detected")
        # Reversibility (v0.5.15). Runs recorded before it existed
        # have no such fields: say so honestly instead of implying
        # the change was reversible.
        if r.get("reversibility"):
            irreversible = r.get("irreversible_areas") or []
            lines.append(
                f"- Reversibility: **{r['reversibility']}**"
                + (f" (irreversible areas: {', '.join(irreversible)})"
                   if irreversible else ""))
            if r.get("reversibility_note"):
                lines.append(f"- {r['reversibility_note']}")
        else:
            lines.append(
                "- Reversibility: **unknown** — not recorded for "
                "this run (it predates reversibility "
                "classification); judge from the risky areas above, "
                "and do not assume a revert would undo it")
        # Review scrutiny (v0.5.16): seats required by the
        # reversibility classification versus seats actually
        # seated. Older events carry neither: say unproven
        # instead of implying one seat was enough.
        if r.get("review_scrutiny_level"):
            lines.append(
                f"- Review scrutiny: "
                f"**{r['review_scrutiny_level']}** — "
                f"{r.get('review_seats_required', '?')} review "
                f"seat(s) required "
                f"({r.get('review_scrutiny_timing', 'before it is kept')}); "
                f"{r.get('review_seats_actual', 'not recorded')} "
                f"seated")
            if r.get("review_scrutiny_note"):
                lines.append(f"- {r['review_scrutiny_note']}")
            if r.get("review_coverage"):
                lines.append(
                    f"- Review coverage: "
                    f"**{r['review_coverage']}**")
                if r.get("review_coverage_note"):
                    lines.append(f"- {r['review_coverage_note']}")
            else:
                lines.append(
                    "- Review coverage: **unproven** — seats "
                    "actually seated were not recorded for this "
                    "run, so full scrutiny must not be assumed")
        else:
            lines.append(
                "- Review scrutiny: **unproven** — not recorded "
                "for this run (it predates review-scrutiny "
                "derivation); do not assume one review seat was "
                "enough")
    # Holds (v0.5.17): when a caller recorded hold/refusal
    # records on the run's events — a ``holds`` list in an
    # event's detail, or a single record as the detail of a
    # ``holds``-stage event — label each one's state (human
    # hold / integrity stop / stale or active refusal /
    # released / unknown) from its recorded fields. Recording
    # holds is the caller's job; this only labels what was
    # recorded, and a run with no hold records renders exactly
    # as before. Event-level ``current_head`` /
    # ``followup_clean`` in the same detail supply the
    # comparison a machine refusal needs.
    hold_rows = []
    for e in events:
        det = e["detail"] if isinstance(e["detail"], dict) else {}
        records = det.get("holds")
        if isinstance(records, list):
            pairs = [(r, det) for r in records]
        elif e["stage"] == "holds" and det.get("kind"):
            pairs = [(det, det)]
        else:
            continue
        for record, ctx in pairs:
            state = hold_state(
                record,
                current_head=ctx.get("current_head"),
                followup_clean=ctx.get("followup_clean"))
            detail_text = (record.get("detail")
                           if isinstance(record, dict) else None)
            hold_rows.append((state, detail_text))
    if hold_rows:
        blocking = sum(1 for s, _ in hold_rows if s["blocking"])
        lines += ["", "## Holds", "",
                  f"**{blocking} of {len(hold_rows)} recorded "
                  "hold(s) still block** (classified mechanically "
                  "from the recorded fields; a human hold and an "
                  "integrity stop are never released by a new "
                  "HEAD, a stale machine refusal is superseded "
                  "only by a clean follow-up at a new HEAD, and "
                  "missing evidence blocks)."]
        for state, detail_text in hold_rows:
            label = "blocking" if state["blocking"] else "not blocking"
            lines.append(
                f"- **{state['state']}** ({label})"
                + (f" — {detail_text}" if detail_text else "")
                + f": {state['note']}")
    proposed = [e["detail"].get("rule") for e in events
                if e["stage"] == "rules" and e["kind"] == "proposed"]
    proposed = [p for p in proposed if p]
    if proposed:
        lines += ["", "## Proposed rules (for rules/)", ""]
        for p in proposed:
            lines.append(f"- {p}")
    lines += ["", "## Spec", "", item.spec_text, ""]
    return "\n".join(lines)


def write_report(config: FactoryConfig, store: Store, run_id: int,
                 item: WorkItem, verdict: str, detail: str,
                 stop_kind: str | None = None) -> str:
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    path = config.reports_dir / f"run-{run_id}-{item.id}.md"
    path.write_text(render_report(store, run_id, item, verdict, detail,
                                  stop_kind=stop_kind), encoding="utf-8")
    return str(path)
