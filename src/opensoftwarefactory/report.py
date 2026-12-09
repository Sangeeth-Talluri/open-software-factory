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
