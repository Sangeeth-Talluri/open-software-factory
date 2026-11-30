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
        total_cost = (f"${totals['cost_usd']:.4f}" if totals["cost_usd"] is not None
                      else "unknown (not every model has a configured price)")
        lines.append("")
        lines.append(
            f"**Totals:** {totals['input_tokens']} input + "
            f"{totals['output_tokens']} output tokens across "
            f"{totals['calls']} model call(s); estimated cost: {total_cost}.")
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
