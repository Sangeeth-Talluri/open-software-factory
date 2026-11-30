"""osf — the OpenSoftwareFactory command line.

    osf init                      scaffold factory.yaml, rules/, specs/
    osf add <spec.md>             validate + register a work item
    osf run [--item ID]           run pending items through the factory
                                  (conflict-free waves run in parallel)
    osf status                    items and runs from the state DB
    osf report <run-id>           print a run's report (incl. usage & cost)
    osf resume                    re-run items whose runs were interrupted
                                  (and act on recorded human decisions)
    osf track [run-id]            agent tracking: recent runs, one run's
                                  timeline, --scorecard, --export json
    osf board [--port N]          local web board over the state DB
    osf memory list|search|show|digest
                                  episodic memories from finished runs
    osf validate                  schema-check factory.yaml
    osf intake github|ci|size     raise draft work items from signals
    osf ratchet                   check-exception ratchet gate status
    osf harnesses                 list harnesses and their availability
    osf models                    show configured stage models + families

Exit codes: 0 ok / kept · 1 run finished with a non-kept verdict, a
failed gate, or a usage error · 2 spec or configuration error (no
work started) · 3 harness, model, or intake source unavailable.
All deliberate factory errors are OSFError subclasses (errors.py)
with a stable `kind` and `exit_code`; the CLI renders them as
``error (<kind>): <message>``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import DEFAULT_CONFIG, load_config, validate_config_file
from .errors import OSFError
from .harnesses import (AiderHarness, ClaudeCodeHarness, CodexHarness,
                        CopilotCliHarness, GeminiCliHarness, HarnessUnavailable,
                        OpenHandsHarness, ShellHarness)
from .items import SpecError, load_spec
from .models import ModelError
from .store import Store


def _load_factory(args):
    from .factory import Factory
    config = load_config(args.config)
    return Factory(config), config


def cmd_init(args) -> int:
    root = Path(args.dir)
    (root / "rules").mkdir(parents=True, exist_ok=True)
    (root / "specs").mkdir(parents=True, exist_ok=True)
    cfg = root / "factory.yaml"
    if cfg.exists():
        print(f"factory.yaml already exists at {cfg} — leaving it alone")
    else:
        cfg.write_text(DEFAULT_CONFIG, encoding="utf-8")
        print(f"wrote {cfg}")
    rule = root / "rules" / "README.md"
    if not rule.exists():
        rule.write_text(
            "# Rules\n\nRule files in this directory are loaded into every "
            "factory run's context.\nAdd one file per topic. When a run "
            "learns something, its report proposes a new rule;\npromote the "
            "good ones into this directory.\n", encoding="utf-8")
        print(f"wrote {rule}")
    print("Next: write a spec in specs/ (three required sections), then `osf add specs/<file>.md`")
    return 0


def cmd_add(args) -> int:
    config = load_config(args.config)
    item = load_spec(args.spec)
    store = Store(config.state_db)
    store.upsert_item(item.id, item.title, item.source_path, item.areas)
    store.set_item_status(item.id, "pending")
    print(f"added item {item.id}: {item.title}")
    print(f"  areas: {', '.join(item.areas)}")
    print(f"  acceptance: {item.acceptance}")
    return 0


def _apply_decisions(store, items):
    """Act on recorded human decisions for the items about to run.

    A decision is recorded against a run (today: by the board) and
    consumed here, once: 'reject' closes the item as
    rejected-by-human without running it; 'approve' lets the item
    run with its human-only step approved. Returns
    (items_to_run, approved_ids)."""
    by_id = {it.id: it for it in items}
    approved: set[str] = set()
    rejected: set[str] = set()
    for d in store.unconsumed_decisions():
        item_id = d["item_id"]
        if item_id not in by_id:
            continue
        store.consume_decision(d["id"])
        if d["decision"] == "reject":
            rejected.add(item_id)
            store.set_item_status(item_id, "rejected-by-human")
            print(f"[{item_id}] decision recorded by {d['who']}: REJECT — "
                  "item closed as rejected-by-human (not run)")
        else:
            approved.add(item_id)
            print(f"[{item_id}] decision recorded by {d['who']}: APPROVE — "
                  "running with the human-only step approved")
    return [it for it in items if it.id not in rejected], approved


def _run_items(args, only_ids: list[str] | None) -> int:
    factory, config = _load_factory(args)
    store = factory.store
    items = []
    for row in store.list_items():
        if only_ids and row["id"] not in only_ids:
            continue
        if not row["spec_path"]:
            print(f"skip {row['id']}: no spec path recorded (re-add the spec)")
            continue
        items.append(load_spec(row["spec_path"]))
    if not items:
        print("no items to run (add one with `osf add <spec.md>`)")
        return 1
    items, approved_ids = _apply_decisions(store, items)
    if not items:
        print("no items left to run after recorded decisions")
        return 0
    waves = factory.plan_waves(items)
    for i, wave in enumerate(waves, 1):
        if len(waves) > 1:
            print(f"wave {i}: {', '.join(it.id for it in wave)}")
    try:
        outcomes = factory.run_items(items, approved_ids=approved_ids)
    except HarnessUnavailable as exc:
        print(f"harness unavailable: {exc}")
        return 3
    except ModelError as exc:
        print(f"model error: {exc}")
        return 3
    worst = 0
    for outcome in outcomes:
        print(f"[{outcome.item_id}] run {outcome.run_id}: {outcome.verdict} — {outcome.detail}")
        if outcome.branch:
            print(f"  kept on branch: {outcome.branch}")
        if outcome.report_path:
            print(f"  report: {outcome.report_path}")
        if outcome.verdict != "kept":
            worst = 1
    return worst


def cmd_run(args) -> int:
    return _run_items(args, [args.item] if args.item else None)


def cmd_resume(args) -> int:
    config = load_config(args.config)
    store = Store(config.state_db)
    interrupted = store.interrupted_runs()
    ids = []
    for run in interrupted:
        store.mark_interrupted(run["id"])
        print(f"run {run['id']} ({run['item_id']}) was interrupted; marking it and re-running the item")
        ids.append(run["item_id"])
    # Items stopped at the human-only boundary with a recorded
    # decision (approve or reject) are also resume work: _run_items
    # applies the decision. The decision alone doesn't re-run an item
    # that isn't waiting for one.
    for d in store.unconsumed_decisions():
        item = store.get_item(d["item_id"])
        if item and item["status"] == "needs-human" and d["item_id"] not in ids:
            ids.append(d["item_id"])
    store.close()
    if not ids:
        print("no interrupted runs — nothing to resume")
        return 0
    return _run_items(args, ids)


def cmd_status(args) -> int:
    config = load_config(args.config)
    store = Store(config.state_db)
    items = store.list_items()
    if not items:
        print("no items yet (add one with `osf add <spec.md>`)")
        return 0
    for row in items:
        print(f"{row['id']}: {row['title']} — {row['status']}")
        for run in store.list_runs(row["id"]):
            print(f"  run {run['id']}: state={run['state']} verdict={run['verdict']} "
                  f"attempts={run['attempts']} harness={run['harness']} "
                  f"build={run['build_family']} critic={run['critic_family']}")
    return 0


def cmd_report(args) -> int:
    config = load_config(args.config)
    store = Store(config.state_db)
    run = store.get_run(args.run_id)
    if not run:
        print(f"no such run: {args.run_id}")
        return 1
    if run.get("report_path") and Path(run["report_path"]).is_file():
        print(Path(run["report_path"]).read_text(encoding="utf-8"))
        return 0
    # Fall back to re-rendering from the DB.
    item_row = store.get_item(run["item_id"])
    if not item_row or not item_row["spec_path"]:
        print("run exists but its report file and spec are gone")
        return 1
    from .report import render_report
    item = load_spec(item_row["spec_path"])
    print(render_report(store, args.run_id, item, run["verdict"] or "?", ""))
    return 0


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _fmt_cost(cost) -> str:
    return f"${cost:.4f}" if cost is not None else "unknown"


def cmd_track(args) -> int:
    import json as _json
    import time as _time

    from .tracking import recent_runs_view, run_agent, run_status, scorecard

    config = load_config(args.config)
    store = Store(config.state_db)
    stale = config.stale_after_seconds

    if args.run_id is not None:
        run = store.get_run(args.run_id)
        if not run:
            print(f"no such run: {args.run_id}")
            return 1
        events = store.track_events(args.run_id)
        if args.export == "json":
            print(_json.dumps({
                "run": run, "agent": vars(run_agent(store, run)),
                "status": run_status(store, run, stale_after=stale),
                "track_events": events,
                "events": store.run_events(args.run_id),
                "checks": store.run_checks(args.run_id),
                "usage_totals": store.usage_totals(args.run_id),
                "decisions": store.decisions_for_run(args.run_id),
            }, indent=2, default=str))
            return 0
        ident = run_agent(store, run)
        view = run_status(store, run, stale_after=stale)
        agent = ident.harness + (f"/{ident.model}" if ident.model else "")
        print(f"run {run['id']} — {run['item_id']}: status={view['status']} "
              f"agent={agent} family={ident.family} attempts={run['attempts']} "
              f"duration={_fmt_duration(view['duration_seconds'])}")
        if events:
            for ev in events:
                ts = _time.strftime("%H:%M:%S", _time.localtime(ev["ts"]))
                who = ev["harness"] or ""
                if ev["model"]:
                    who += f"/{ev['model']}"
                payload = ", ".join(f"{k}={v}" for k, v in ev["payload"].items())[:160]
                print(f"  {ts} {ev['kind']:<14} {ev['stage']:<10} {who:<28} {payload}")
        else:
            print("  (no tracking events — run predates tracking; stage events:)")
            for ev in store.run_events(args.run_id):
                ts = _time.strftime("%H:%M:%S", _time.localtime(ev["ts"]))
                print(f"  {ts} {ev['stage']}/{ev['kind']}")
        return 0

    rows = recent_runs_view(store, stale_after=stale, limit=args.limit,
                            agent=args.agent)
    if args.export == "json":
        dump = {"runs": rows}
        if args.scorecard:
            dump["scorecard"] = scorecard(store)
        print(_json.dumps(dump, indent=2, default=str))
        return 0
    if not rows and not args.scorecard:
        print("no runs recorded yet")
        return 0
    if rows:
        print(f"{'run':>4}  {'item':<18} {'agent':<26} {'stage':<10} "
              f"{'status':<12} {'dur':>6}  cost")
        for r in rows:
            agent = r["harness"] + (f"/{r['model']}" if r["model"] else "")
            print(f"{r['run_id']:>4}  {r['item_id']:<18} {agent:<26} "
                  f"{r['stage']:<10} {r['status']:<12} "
                  f"{_fmt_duration(r['duration_seconds']):>6}  "
                  f"{_fmt_cost(r['cost_usd'])}")
    if args.scorecard:
        cards = scorecard(store)
        if rows:
            print()
        if not cards:
            print("scorecard: no runs recorded yet")
        else:
            print("scorecard (recorded facts only):")
            print(f"  {'agent':<30} {'runs':>4} {'kept':>4} {'rej':>4} "
                  f"{'rev-kills':>9} {'avg-att':>7} {'tokens':>8}  cost")
            for c in cards:
                agent = c["harness"] + (f"/{c['model']}" if c["model"] else "")
                tokens = c["input_tokens"] + c["output_tokens"]
                avg = f"{c['avg_attempts']:.1f}" if c["avg_attempts"] is not None else "?"
                print(f"  {agent:<30} {c['runs']:>4} {c['keeps']:>4} "
                      f"{c['rejects']:>4} {c['revert_kills']:>9} {avg:>7} "
                      f"{tokens:>8}  {_fmt_cost(c['cost_usd'])}")
    return 0


def cmd_board(args) -> int:
    from .board import serve_board
    config = load_config(args.config)
    print(f"agent board: http://{args.host}:{args.port}/  "
          f"(state DB: {config.state_db})")
    print("local-only, no authentication — do not expose beyond localhost. "
          "Ctrl-C to stop.")
    try:
        serve_board(config.state_db, host=args.host, port=args.port)
    except KeyboardInterrupt:
        print("\nboard stopped")
    return 0


def cmd_memory(args) -> int:
    config = load_config(args.config)
    store = Store(config.state_db)
    sub = args.memory_command
    if sub == "list":
        rows = store.list_memories(limit=args.limit)
        if not rows:
            print("no memories recorded yet (memories are written when a run finishes)")
            return 0
        for m in rows:
            sigs = f" failures: {'; '.join(m['failure_signatures'])}" if m["failure_signatures"] else ""
            print(f"mem {m['id']}: run {m['run_id']} {m['item_id']} '{m['title']}' — "
                  f"{m['verdict']} via {m['harness']}/{m['model']}{sigs}")
        return 0
    if sub == "search":
        rows = store.search_memories(args.text)
        if not rows:
            print(f"no memories matching {args.text!r}")
            return 0
        for m in rows:
            print(f"mem {m['id']}: run {m['run_id']} {m['item_id']} '{m['title']}' — {m['verdict']}")
        return 0
    if sub == "show":
        m = store.get_memory(args.memory_id)
        if not m:
            print(f"no such memory: {args.memory_id}")
            return 1
        print(f"memory {m['id']} — run {m['run_id']}, item {m['item_id']}: {m['title']}")
        print(f"  verdict: {m['verdict']} · agent: {m['harness']}/{m['model']} "
              f"(family {m['family']}) · attempts: {m['attempts']} · "
              f"duration: {_fmt_duration(m['duration_seconds'])}")
        print(f"  areas: {', '.join(m['areas'])}")
        print(f"  gist: {m['spec_gist']}")
        print(f"  failure signatures: {'; '.join(m['failure_signatures']) or '(none)'}")
        print(f"  critic blocking: {'; '.join(m['critic_blocking']) or '(none)'}")
        print(f"  measure: {m['measure_before']} -> {m['measure_after']}")
        print(f"  tokens: {m['input_tokens']} in / {m['output_tokens']} out")
        return 0
    if sub == "digest":
        from .memory import digest
        d = digest(store)
        print(f"memories: {d['total']}")
        for label, counts in (("verdict", d["by_verdict"]),
                              ("harness", d["by_harness"]),
                              ("failure signature", d["by_signature"])):
            if counts:
                print(f"  by {label}:")
                for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
                    print(f"    {v:>3}  {k}")
        return 0
    return 1


def cmd_validate(args) -> int:
    problems = validate_config_file(args.config)
    if problems:
        for p in problems:
            print(f"error (config): {p}", file=sys.stderr)
        return 2
    print(f"{args.config}: valid")
    return 0


def _specs_dir(config) -> Path:
    return (config.source.parent / "specs") if config.source else Path("specs")


def cmd_intake(args) -> int:
    from .intake import intake_ci, intake_github, intake_size
    config = load_config(args.config)
    specs_dir = _specs_dir(config)
    drafts = []
    if args.source == "github":
        label = config.intake_cfg.get("github_label", "osf")
        drafts = intake_github(repo=config.repo, specs_dir=specs_dir, label=str(label))
        if not drafts:
            print(f"no new GitHub issues with label {label!r} to draft")
    elif args.source == "ci":
        command = args.command or config.intake_cfg.get("ci_command")
        if not command:
            print("error (config): intake ci needs a command: pass --command "
                  "or set intake.ci_command in factory.yaml", file=sys.stderr)
            return 2
        drafts = intake_ci(repo=config.repo, specs_dir=specs_dir, command=str(command))
        if not drafts:
            print(f"check passed ({command}) — no work item raised")
    elif args.source == "size":
        budget = args.budget or int(config.intake_cfg.get("size_budget_lines", 1000))
        drafts = intake_size(repo=config.repo, specs_dir=specs_dir, budget_lines=budget)
        if not drafts:
            print(f"no files over the {budget}-line budget")
    for d in drafts:
        print(f"draft {d.id}: {d.spec_path}  ({d.evidence})")
    if drafts:
        print("drafts are skeletons: complete the spec, then `osf add` it. "
              "Intake never runs a build.")
    return 0


def cmd_ratchet(args) -> int:
    from .ratchet import Ratchet
    config = load_config(args.config)
    if config.ratchet_exceptions_dir is None or config.ratchet_baseline_file is None:
        print("error (config): ratchet is not configured — set ratchet.exceptions_dir "
              "and ratchet.baseline_file in factory.yaml", file=sys.stderr)
        return 2
    ratchet = Ratchet(config.ratchet_exceptions_dir, config.ratchet_baseline_file)
    if args.set_baseline is not None:
        new = ratchet.set_baseline(args.set_baseline)
        print(f"ratchet baseline set to {new}")
        return 0
    if args.lower:
        new = ratchet.lower_to_current()
        print(f"ratchet baseline lowered to {new}")
        return 0
    ok, count, baseline = ratchet.check()
    if baseline is None:
        print(f"ratchet: {count} exception(s), no baseline recorded yet "
              "(gate reports but does not block; set one with "
              "`osf ratchet --set-baseline N`)")
        return 0
    print(f"ratchet: {count} exception(s), baseline {baseline} — "
          f"{'within budget' if ok else 'OVER BASELINE'}")
    return 0 if ok else 1


def cmd_harnesses(args) -> int:
    rows = [
        ("builtin", True, "built-in agent loop over the configured build model"),
        ("scripted", True, "deterministic writes for tests/demos (config: harness.writes)"),
    ]
    for cls in (ClaudeCodeHarness, CodexHarness, AiderHarness,
                GeminiCliHarness, CopilotCliHarness, OpenHandsHarness):
        h = cls()
        ok, reason = h.available()
        rows.append((h.name, ok, "ready" if ok else reason))
    rows.append(("shell", True, "any CLI agent via harness.command template"))
    for name, ok, note in rows:
        print(f"{name:<12} {'available' if ok else 'MISSING  '}  {note}")
    return 0


def cmd_models(args) -> int:
    from .models import provider_from_config
    config = load_config(args.config)
    stages = ["build", "critic"]
    if config.models_cfg.get("design"):
        stages.append("design")
    if config.models_cfg.get("escalate"):
        stages.append("escalate")
    for stage in stages:
        try:
            provider = provider_from_config(config.stage_model_cfg(stage))
            print(f"{stage:<9} {provider.describe()}")
        except Exception as exc:
            print(f"{stage:<9} (unconfigured: {exc})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="osf",
        description="OpenSoftwareFactory — spec-gated, honestly checked, "
                    "cross-model reviewed automated code changes, on any "
                    "model and any harness.")
    parser.add_argument("--version", action="version", version=f"osf {__version__}")
    parser.add_argument("-c", "--config", default="factory.yaml",
                        help="path to factory.yaml (default: ./factory.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="scaffold factory.yaml, rules/, specs/")
    p.add_argument("--dir", default=".")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("add", help="validate and register a work item spec")
    p.add_argument("spec")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("run", help="run pending items through the factory")
    p.add_argument("--item", help="run only this item id")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("status", help="items and runs from the state DB")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("report", help="print a run's report")
    p.add_argument("run_id", type=int)
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("resume", help="re-run items whose runs were interrupted")
    p.set_defaults(fn=cmd_resume)

    p = sub.add_parser("track", help="agent tracking: recent runs, timelines, scorecard")
    p.add_argument("run_id", nargs="?", type=int, help="show this run's timeline")
    p.add_argument("--agent", help="only runs whose harness/model/family contains this text")
    p.add_argument("--scorecard", action="store_true",
                   help="per-agent scorecard from recorded facts")
    p.add_argument("--export", choices=["json"], help="machine-readable dump")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_track)

    p = sub.add_parser("board", help="serve the local agent board (web UI over the state DB)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=cmd_board)

    p = sub.add_parser("memory", help="episodic memories from finished runs")
    msub = p.add_subparsers(dest="memory_command", required=True)
    mp = msub.add_parser("list", help="recent memories")
    mp.add_argument("--limit", type=int, default=20)
    mp = msub.add_parser("search", help="search memories by text")
    mp.add_argument("text")
    mp = msub.add_parser("show", help="one memory in full")
    mp.add_argument("memory_id", type=int)
    mp = msub.add_parser("digest", help="counts by verdict / harness / failure signature")
    p.set_defaults(fn=cmd_memory)

    p = sub.add_parser("validate", help="schema-check factory.yaml")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("intake", help="raise draft work items from deterministic signals")
    p.add_argument("source", choices=["github", "ci", "size"],
                   help="github: labelled issues · ci: a failing check · size: over-budget files")
    p.add_argument("--command", help="check command for 'ci' (or intake.ci_command)")
    p.add_argument("--budget", type=int, help="line budget for 'size' (or intake.size_budget_lines)")
    p.set_defaults(fn=cmd_intake)

    p = sub.add_parser("ratchet", help="check-exception ratchet gate")
    p.add_argument("--set-baseline", type=int, metavar="N",
                   help="set the baseline (refused if higher than the current baseline)")
    p.add_argument("--lower", action="store_true",
                   help="lower the baseline to the current exception count")
    p.set_defaults(fn=cmd_ratchet)

    p = sub.add_parser("harnesses", help="list harnesses and availability")
    p.set_defaults(fn=cmd_harnesses)

    p = sub.add_parser("models", help="show configured stage models and families")
    p.set_defaults(fn=cmd_models)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except OSFError as exc:
        print(f"error ({exc.kind}): {exc}", file=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
