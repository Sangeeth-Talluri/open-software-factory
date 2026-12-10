"""Run reports: one markdown file per run, rendered from the state DB.

The report is the run's own record — stages, check results with
checked-counts, the revert test, critic findings, the verdict, and
any rule the run proposes adding to rules/.
"""

from __future__ import annotations

import time
from pathlib import Path

from .config import FactoryConfig
from .items import WorkItem
from .store import Store

VERDICT_EMOJI = {
    "kept": "✅ kept",
    "rejected": "⛔ rejected",
    "needs-human": "✋ needs a human",
    "failed": "❌ failed",
    "stopped": "🛑 stopped (circuit breaker)",
}


def cost_summary(store: Store, run_id: int) -> dict:
    """A run's cost/usage summary (v0.5.2): tokens by stage, and
    the money cost when — and only when — every recorded call was
    priced from configured rates. ``priced`` is False and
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
    return {
        "stages": stages,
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
                  verdict: str, detail: str) -> str:
    run = store.get_run(run_id) or {}
    events = store.run_events(run_id)
    checks = store.run_checks(run_id)
    lines = [
        f"# Factory run {run_id} — {item.id}: {item.title}",
        "",
        f"**Verdict:** {VERDICT_EMOJI.get(verdict, verdict)} — {detail}",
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
    usage_rows = store.run_usage(run_id)
    if usage_rows:
        totals = store.usage_totals(run_id)
        lines += ["", "## Usage & cost", "",
                  "| Stage | Model | Family | Input tokens | Output tokens | Cost (USD) |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for u in usage_rows:
            cost = f"{u['cost_usd']:.4f}" if u["cost_usd"] is not None else "unknown"
            lines.append(
                f"| {u['stage']} | {u['model']} | {u['family']} | "
                f"{u['input_tokens']} | {u['output_tokens']} | {cost} |"
            )
        summary = cost_summary(store, run_id)
        lines += ["", "**Cost summary (by stage):**", "",
                  "| Stage | Calls | Input | Output | Total tokens | Cost (USD) |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for s in summary["stages"]:
            scost = (f"{s['cost_usd']:.4f}" if s["cost_usd"] is not None
                     else "unpriced")
            lines.append(
                f"| {s['stage']} | {s['calls']} | {s['input_tokens']} | "
                f"{s['output_tokens']} | {s['total_tokens']} | {scost} |")
        if summary["priced"]:
            money = f"${summary['cost_usd']:.4f} (from configured prices)"
        else:
            money = ("unpriced — money cost unknown "
                     "(not every model has a configured price; never estimated)")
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
                 item: WorkItem, verdict: str, detail: str) -> str:
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    path = config.reports_dir / f"run-{run_id}-{item.id}.md"
    path.write_text(render_report(store, run_id, item, verdict, detail), encoding="utf-8")
    return str(path)
