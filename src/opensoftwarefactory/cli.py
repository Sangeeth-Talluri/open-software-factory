"""osf — the OpenSoftwareFactory command line.

    osf init                      scaffold factory.yaml, rules/, specs/
    osf add <spec.md>             validate + register a work item
    osf run [--item ID]           run pending items through the factory
                                  (conflict-free waves run in parallel;
                                  --dry-run walks it with scripted stand-ins)
    osf doctor                    environment check: the first command
                                  a new user should run
    osf audit-files [path]        audit agent context files (CLAUDE.md,
                                  AGENTS.md, ...) for bloat and leakage,
                                  and executable agent config (settings,
                                  tasks, rules) as code; advisory, exits 0
    osf audit-repo [path]         pre-open quarantine audit of a repo:
                                  auto-run editor tasks, agent hooks,
                                  unpinned tool servers, broad
                                  permissions, skill install-time run
                                  instructions, committed secret shapes
                                  (names only); read-only, exits 1 on
                                  any high finding
    osf blind-checks <spec.md>    design verification checks from the
                                  spec contract only — diff/patch
                                  inputs refused unread, provenance
                                  + spec digest recorded, uncovered
                                  criteria flagged; read-only,
                                  exits 1 when coverage has gaps
    osf draft "<description>"     the build model drafts a spec for editing
    osf fixture record|check|gap|ungap|baseline
                                  behavior fixtures: record / replay /
                                  known-gaps list
    osf status                    items and runs from the state DB
    osf report <run-id>           print a run's report (incl. usage & cost)
    osf resume                    re-run items whose runs were interrupted
                                  (and act on recorded human decisions)
    osf track [run-id]            agent tracking: recent runs, one run's
                                  timeline, --scorecard, --export json
    osf board [--port N]          local web board over the state DB
    osf memory list|search|show|digest|consolidate
                                  episodic memories from finished runs;
                                  consolidate is a read-only housekeeping
                                  report (duplicates, proposal-worthy
                                  signatures, stale records)
    osf validate [--specs [dir]]  schema-check factory.yaml; with
                                  --specs, also statically validate
                                  the whole spec bundle (parse, ids,
                                  depends_on, proof naming — nothing
                                  run, no model called)
    osf intake github|ci|size     raise draft work items from signals
    osf ratchet                   check-exception ratchet gate status
    osf harnesses                 list harnesses and their availability
    osf models                    show configured stage models + families
    osf eval run|list|baseline|compare|gate|export
                                  evaluate the factory itself against
                                  a golden suite (scorecard, gate,
                                  OpenAgentEval export)

Exit codes: 0 ok / kept · 1 run finished with a non-kept verdict, a
failed gate, or a usage error · 2 spec or configuration error (no
work started) · 3 harness, model, or intake source unavailable.
All deliberate factory errors are OSFError subclasses (errors.py)
with a stable `kind` and `exit_code`; the CLI renders them as
``error (<kind>): <message>``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import DEFAULT_CONFIG, load_config, validate_config_file
from .errors import EvalError, OSFError
from .evals import (compare_scorecards, experiment_review_problems,
                    export_oae, gate_decision, load_suite,
                    render_comparison, render_scorecard, run_suite)
from .harnesses import (AiderHarness, ClaudeCodeHarness, CodexHarness,
                        CopilotCliHarness, GeminiCliHarness, HarnessUnavailable,
                        OpenHandsHarness, ShellHarness)
from .items import SpecError, load_spec
from .models import ModelError
from .stops import classify_stop, has_permanent_stop_evidence
from .store import Store


def _load_factory(args):
    from .factory import Factory
    config = load_config(args.config)
    return Factory(config, dry_run=bool(getattr(args, "dry_run", False))), config


EXAMPLE_SPEC = """\
---
# EXAMPLE — a template, not a runnable spec. Copy it, rename the
# file, and fill in the two TODO fields below. Until then `osf add`
# refuses it, and the refusal lists exactly what is missing — that
# error is the fastest way to learn the format.
id: example-001
title: Example — rename me and write a real title
# TODO: the files/areas this item touches, e.g. [src/login.py, tests/]
# areas: [...]
# TODO: the check command the factory runs itself, e.g.
# acceptance: python -m pytest tests/test_login.py -q
# Optional fields: test_paths, depends_on, canary, budget_tokens,
# budget_cost_usd, fixture, human_only, measure, max_attempts,
# criteria (each criterion names its proof: test:/cmd:/flow:/manual:).
---

# Example — rename me and write a real title

## What the change does

Describe the change itself: what exists today, what should exist
after, and the smallest scope that gets there. Be concrete enough
that a reviewer who has never seen the code can judge the result.

## How we will know it works

Name the evidence: the acceptance check above must pass, and say
what it proves. If the check would also pass without the change,
it proves nothing — the factory's revert test will catch that.

## What it must not break

List the behavior that must survive: neighbouring features, public
interfaces, performance or compatibility promises. The critic reads
this section when it reviews the change.
"""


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
    example = root / "specs" / "EXAMPLE.md"
    if not example.exists():
        example.write_text(EXAMPLE_SPEC, encoding="utf-8")
        print(f"wrote {example} (a spec template — copy it and fill in the TODOs)")
    print("Next: run `osf doctor` to check this machine, copy specs/EXAMPLE.md "
          "into a real spec, then `osf add specs/<file>.md`. "
          "Watch runs with `osf track` or the board: `osf board`.")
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
    for i, crit in enumerate(item.criteria):
        print(f"  criterion {i + 1}: {crit.text} [proof: {crit.proof}]")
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
    if getattr(args, "dry_run", False):
        print("dry run: scripted harness + providers, copy-only workspaces — "
              "no branches, no PRs, no notifications, no memories; "
              "runs are marked dry_run in the state DB")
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
        print(f"[{outcome.item_id}] run {outcome.run_id}: {outcome.verdict} "
              f"(stop: {outcome.stop_kind}) — {outcome.detail}")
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
        # A permanent stop is never auto-requeued: if the dead
        # run's recorded events name a human-only gate, human
        # proof, an explicit human stop, or a budget ceiling, it
        # waits for a recorded human decision instead of re-running.
        if has_permanent_stop_evidence(events=store.run_events(run["id"])):
            print(f"run {run['id']} ({run['item_id']}) was interrupted at a "
                  "permanent stop — not re-running it; record a human "
                  "decision on the board, then resume")
            continue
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
            stop_kind = run.get("stop_kind")
            if not stop_kind and run["verdict"]:
                stop_kind = classify_stop(
                    run["verdict"], events=store.run_events(run["id"]))
            print(f"  run {run['id']}: state={run['state']} verdict={run['verdict']} "
                  f"stop_kind={stop_kind} "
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
            item_label = r['item_id'] + (" (dry)" if r.get("dry_run") else "")
            print(f"{r['run_id']:>4}  {item_label:<18} {agent:<26} "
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
    if sub == "consolidate":
        from .memory import consolidate
        threshold = (args.threshold if args.threshold is not None
                     else config.memory_proposal_threshold)
        try:
            report = consolidate(
                store, threshold=threshold, stale_days=args.stale_days,
                rules_dir=config.rules_dir)
        except ValueError as exc:
            print(f"error (usage): {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
        print(f"memories: {report['total']} "
              f"(threshold {report['threshold']}, "
              f"stale after {report['stale_days']}d)")
        if report["nothing_pending"]:
            print("nothing pending — no duplicates, no proposal-worthy "
                  "signatures, no stale records")
            return 0
        if report["duplicates"]:
            print(f"  duplicate groups: {report['duplicates_total']}")
            for d in report["duplicates"]:
                print(f"    {d['count']}x mem {d['memory_ids']} "
                      f"{d['item_id']} '{d['title']}' — {d['verdict']}")
        if report["proposal_worthy"]:
            print(f"  proposal-worthy signatures: "
                  f"{report['proposal_worthy_total']}")
            for entry in report["proposal_worthy"]:
                print(f"    {entry['count']:>3}  {entry['signature']} "
                      f"(mem {entry['memory_ids']}, no draft proposal yet)")
        if report["stale"]:
            print(f"  stale records: {report['stale_total']}")
            for s in report["stale"]:
                print(f"    mem {s['memory_id']} {s['item_id']} "
                      f"'{s['title']}' — {s['age_days']}d old, superseded")
        print("advisory only — consolidate edits, archives, and deletes "
              "nothing")
        return 0
    return 1


def cmd_validate(args) -> int:
    """`osf validate [--specs [dir]] [--json]`: schema-check
    factory.yaml; with --specs, also statically validate the
    whole spec bundle in dir (default: the specs/ directory beside
    factory.yaml) — every spec parses through the spec gate,
    duplicate ids refused, depends_on resolves inside the bundle
    or against items registered in the state DB, criteria proof
    naming valid, oversized front matter flagged. Static: no
    acceptance command or proof is run, no model is called, and
    the state DB is read read-only (never created or migrated).
    Exit 2 on any config or bundle problem, 0 when clean."""
    config_problems = validate_config_file(args.config)
    if args.specs is None:
        if args.json:
            print(json.dumps({
                "config": str(args.config),
                "valid": not config_problems,
                "problems": config_problems,
            }, indent=2, sort_keys=True))
            return 2 if config_problems else 0
        if config_problems:
            for p in config_problems:
                print(f"error (config): {p}", file=sys.stderr)
            return 2
        print(f"{args.config}: valid")
        return 0

    from .errors import StoreError
    from .specbundle import render_bundle_report, validate_spec_bundle
    from .store import read_item_ids_readonly

    config = None
    if not config_problems:
        config = load_config(args.config)
    specs_dir = (Path(args.specs) if args.specs
                 else _specs_dir(config) if config is not None
                 else Path(args.config).parent / "specs")
    known_ids: set[str] = set()
    store_note = None
    store_problem = None
    if config is None:
        store_note = ("state DB not consulted — factory.yaml is "
                      "invalid, so depends_on must resolve inside "
                      "the bundle")
    elif not config.state_db.is_file():
        store_note = ("no state DB yet — depends_on must resolve "
                      "inside the bundle")
    else:
        try:
            known_ids = read_item_ids_readonly(config.state_db)
            store_note = (f"depends_on may also resolve against "
                          f"{len(known_ids)} item(s) registered in "
                          f"{config.state_db} (read read-only)")
        except StoreError as exc:
            store_problem = str(exc)
    bundle = validate_spec_bundle(specs_dir, known_ids=known_ids)
    problems = (len(config_problems) + bundle["counts"]["problems"]
                + (1 if store_problem else 0))
    if args.json:
        print(json.dumps({
            "config": str(args.config),
            "config_problems": config_problems,
            "store": {"note": store_note, "problem": store_problem,
                      "registered_items": len(known_ids)},
            "bundle": bundle,
            "verdict": "problems" if problems else "clean",
        }, indent=2, sort_keys=True))
    else:
        if config_problems:
            print(f"{args.config}: invalid")
            for p in config_problems:
                print(f"  problem: {p}")
        else:
            print(f"{args.config}: valid")
        if store_problem:
            print(f"  problem: {store_problem}")
        elif store_note:
            print(store_note)
        print(render_bundle_report(bundle))
    return 2 if problems else 0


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


def _harness_rows():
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
    return rows


def cmd_harnesses(args) -> int:
    for name, ok, note in _harness_rows():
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


# Default key env per provider kind — derived from
# models.OPENAI_COMPATIBLE_DEFAULTS so doctor can never drift from
# what provider_from_config will actually read.
from .models import OPENAI_COMPATIBLE_DEFAULTS as _OC_DEFAULTS

_KEY_ENV_DEFAULTS = {
    **{kind: d["api_key_env"] for kind, d in _OC_DEFAULTS.items()},
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY", "google": "GEMINI_API_KEY",
    "azure": "AZURE_OPENAI_API_KEY", "azure-openai": "AZURE_OPENAI_API_KEY",
}


def cmd_eval(args) -> int:
    config = load_config(args.config)
    store = Store(config.state_db)
    try:
        if args.eval_cmd == "run":
            suite_dir = args.suite or (
                str(config.eval_suite) if config.eval_suite else None)
            if not suite_dir:
                raise EvalError(
                    "no suite given: pass --suite <dir> or set eval.suite "
                    "in the config")
            suite = load_suite(suite_dir)
            # A review date that has arrived is flagged BEFORE the
            # run spends anything — the run still proceeds (its
            # scorecard is evidence for the decision), but never
            # silently: the flag prints here and on the scorecard.
            for problem in experiment_review_problems(suite.experiment):
                print(f"!! {problem}")
            k = args.k if args.k is not None else config.eval_k
            card = run_suite(config, suite, k=k, only_case=args.case,
                             store=store, progress=print)
            print()
            print(render_scorecard(card))
            print(f"\nscorecard stored as eval run {card['eval_run_id']} "
                  f"in {config.state_db}")
            return 0
        if args.eval_cmd == "list":
            runs = store.list_eval_runs(args.suite)
            if not runs:
                print("no eval runs recorded")
                return 0
            for r in runs:
                t = r["summary"].get("totals") or {}
                mark = " [baseline]" if r["is_baseline"] else ""
                rate = (f"{t['resolved_rate']:.0%}"
                        if "resolved_rate" in t else "?")
                print(f"eval run {r['id']}: suite {r['suite_id']!r} k={r['k']} "
                      f"fingerprint {r['fingerprint']} resolved {rate}{mark}")
            return 0
        if args.eval_cmd in ("baseline", "compare", "gate", "export"):
            suite_id = args.suite
            if args.eval_cmd == "baseline":
                run = (store.get_eval_run(args.run) if args.run
                       else store.latest_eval_run(suite_id) if suite_id
                       else None)
                if run is None and suite_id is None:
                    raise EvalError("--suite <suite-id> is required "
                                    "(or --run <eval-run-id>)")
                if run is None:
                    raise EvalError(f"no eval runs recorded for suite {suite_id!r}")
                marked = store.set_eval_baseline(run["id"])
                print(f"eval run {marked['id']} is now the baseline for "
                      f"suite {marked['suite_id']!r}")
                return 0
            if not suite_id:
                raise EvalError("--suite <suite-id> is required")
            if args.eval_cmd == "export":
                latest = store.latest_eval_run(suite_id)
                if latest is None:
                    raise EvalError(f"no eval runs recorded for suite {suite_id!r}")
                run_id = args.run or latest["id"]
                result = export_oae(store, run_id, args.out)
                print(f"exported {result['traces']} trace(s) for "
                      f"{result['cases']} case(s) from eval run {run_id}")
                print(f"  traces:  {result['traces_path']}")
                print(f"  dataset: {result['dataset_path']}")
                if result["skipped"]:
                    print("  skipped (per-rep state DB missing): "
                          + ", ".join(result["skipped"]))
                print("grade them with OpenAgentEval, e.g.:")
                print(f"  oae replay --traces {result['traces_path']} "
                      f"--dataset {result['dataset_path']} "
                      "--evaluators final_state_match,max_steps,loop_detection "
                      "--out <dir>")
                return 0
            baseline = store.baseline_eval_run(suite_id)
            if baseline is None:
                raise EvalError(
                    f"no baseline for suite {suite_id!r} — run `osf eval run` "
                    "then `osf eval baseline --suite " + suite_id + "`")
            current = store.latest_eval_run(suite_id)
            if current is None or current["id"] == baseline["id"]:
                raise EvalError(
                    "no eval run newer than the baseline to compare — "
                    "run `osf eval run` first")
            if args.eval_cmd == "compare":
                print(render_comparison(
                    compare_scorecards(baseline["summary"], current["summary"])))
                return 0
            decision = gate_decision(baseline["summary"], current["summary"])
            print(render_comparison(decision["comparison"]))
            if decision["passed"]:
                print("\nGATE: PASS — the candidate may replace the baseline.")
                return 0
            print("\nGATE: FAIL — the candidate is reverted. Reasons:")
            for reason in decision["reasons"]:
                print(f"  - {reason}")
            return 1
        raise EvalError(f"unknown eval subcommand: {args.eval_cmd}")
    finally:
        store.close()


def cmd_doctor(args) -> int:
    """Environment check (v0.4): the first thing a new user runs.
    Plain report, no fixes applied. FAIL = a run would fail; warn =
    an optional capability is missing."""
    from .factory import is_git_repo

    rows: list[tuple[str, str, str]] = []
    rows.append(("ok", "osf", f"version {__version__} · python {sys.version.split()[0]}"))

    config = None
    try:
        config = load_config(args.config)
        rows.append(("ok", "config", f"{args.config} is valid"))
    except OSFError as exc:
        rows.append(("FAIL", "config", str(exc).replace("\n", " ")[:220]))

    if shutil.which("git"):
        try:
            ver = subprocess.run(["git", "--version"], capture_output=True,
                                 text=True, timeout=10).stdout.strip()
        except Exception:
            ver = "git (version unknown)"
        rows.append(("ok", "git", ver or "git"))
    else:
        rows.append(("FAIL", "git",
                     "not on PATH — workspaces and worktrees need git"))

    if shutil.which("gh"):
        rows.append(("ok", "gh", "present — github intake and the PR stage can work"))
    else:
        rows.append(("warn", "gh",
                     "not on PATH — only needed for `osf intake github` and the pr stage"))

    if config is not None:
        if config.repo.is_dir():
            if is_git_repo(config.repo):
                rows.append(("ok", "repo", f"{config.repo} (git — worktree mode)"))
            else:
                rows.append(("warn", "repo",
                             f"{config.repo} is not a git repo — copy mode "
                             "(no branches, no PRs)"))
        else:
            rows.append(("FAIL", "repo", f"{config.repo} does not exist"))

        parent = config.state_db.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
            probe = parent / ".osf-doctor-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            rows.append(("ok", "state db", f"{config.state_db} — directory writable"))
        except OSError as exc:
            rows.append(("FAIL", "state db", f"{config.state_db} — not writable: {exc}"))

        harness_name = str((config.harness_cfg or {}).get("name", "builtin"))
        harness_map = {name: (ok, note) for name, ok, note in _harness_rows()}
        if harness_name in harness_map:
            ok, note = harness_map[harness_name]
            rows.append(("ok" if ok else "FAIL", "harness", f"{harness_name}: {note}"))
        else:
            rows.append(("warn", "harness", f"{harness_name}: not a known harness name"))

        stages = ["build", "critic"]
        for optional in ("design", "escalate"):
            if config.models_cfg.get(optional):
                stages.append(optional)
        for stage in stages:
            scfg = config.stage_model_cfg(stage)
            kind = str(scfg.get("provider", "openai-compatible")).lower()
            model = scfg.get("model", "")
            if kind == "scripted":
                rows.append(("ok", f"models.{stage}",
                             f"scripted provider — no key needed (model {model})"))
                continue
            base_url = str(scfg.get("base_url") or "")
            is_local = kind == "ollama" or any(
                h in base_url for h in ("localhost", "127.0.0.1", "0.0.0.0"))
            if is_local:
                rows.append(("ok", f"models.{stage}",
                             f"{kind} {model} — local endpoint, no key needed"))
                continue
            env_name = scfg.get("api_key_env") or _KEY_ENV_DEFAULTS.get(
                kind, "OPENAI_API_KEY")
            if os.environ.get(env_name):
                rows.append(("ok", f"models.{stage}",
                             f"{kind} {model} — {env_name} is set"))
            else:
                rows.append(("FAIL", f"models.{stage}",
                             f"{kind} {model} — set the {env_name} environment "
                             "variable; runs fail until it is set"))

        if config.rules_dir and config.rules_dir.is_dir():
            count = len(list(config.rules_dir.glob("*.md")))
            rows.append(("ok", "rules", f"{config.rules_dir} ({count} rule file(s))"))
        else:
            rows.append(("warn", "rules",
                         "no rules directory — runs proceed without project rules"))

    for level, check, detail in rows:
        print(f"[{level:<4}] {check:<14} {detail}")
    fails = sum(1 for r in rows if r[0] == "FAIL")
    warns = sum(1 for r in rows if r[0] == "warn")
    print(f"doctor: {fails} problem(s) to fix, {warns} warning(s)")
    if fails:
        print("fix the FAIL lines before `osf run` — each one names what to set")
    else:
        print("this machine can run the factory (warnings are optional capabilities)")
    return 1 if fails else 0


_DRAFT_PROMPT = """\
You are drafting a work-item spec for a software factory. A human
will edit this draft before anything runs. Write the spec as
markdown with YAML front matter, exactly in this shape:

---
id: {item_id}
title: <short title>
areas: [<files or directories the change touches>]
acceptance: <a single shell command the factory can run to verify>
---

# <short title>

## What the change does
<what exists today, what should exist after, smallest scope>

## How we will know it works
<the evidence: what the acceptance check proves>

## What it must not break
<behavior that must survive>

Where you cannot know a fact (a real file path, the true test
command), make your best concrete guess and prefix that line with
"TODO (human):" inside the relevant section — never invent a
plausible-looking path without marking it.

The change to draft:
{description}
"""


def cmd_audit_files(args) -> int:
    """`osf audit-files [path]`: the periodic doctor's visit for
    agent context files and executable agent config. Advisory only
    — findings print with advice, nothing is edited, and the exit
    code is 0 whether the files are lean or bloated. A path may be
    a directory (known context and config files inside it are
    audited) or a single file."""
    from .promptaudit import (AGENT_FILE_NAMES, audit_agent_file,
                              audit_agent_files, find_agent_files,
                              find_executable_config_files)

    path = Path(args.path)
    if path.is_file():
        files, findings = [path], audit_agent_file(path)
    elif path.is_dir():
        files = (find_agent_files(path)
                 + find_executable_config_files(path))
        findings = audit_agent_files(path)
    else:
        print(f"error: no such file or directory: {path}", file=sys.stderr)
        return 2
    if not files:
        print(f"audit-files: ok — no agent context files in {path} "
              f"(looked for {', '.join(AGENT_FILE_NAMES)})")
        return 0
    if not findings:
        names = ", ".join(str(f) for f in files)
        print(f"audit-files: ok — {len(files)} agent file(s) "
              f"lean, no findings ({names})")
        return 0
    for f in findings:
        where = f["source"] + (f":{f['line']}" if f.get("line") else "")
        print(f"{where}: [{f['kind']}] {f['match']} — {f['why']}")
        print(f"  advice: {f['advice']}")
    print(f"audit-files: {len(findings)} finding(s) across "
          f"{len(files)} file(s) — advisory only, nothing changed; "
          "archive a file before deleting anything from it")
    return 0


def cmd_audit_repo(args) -> int:
    """`osf audit-repo [path] [--json]`: the pre-open quarantine
    audit. Scans a repo before an agent or editor opens it —
    auto-run editor tasks, agent hooks, unpinned tool servers,
    broad permission allowlists, skill install-time run
    instructions, and committed secret shapes (file and key name
    only, never values). Read-only, no network, nothing executed.
    Exits 1 when any high finding is present, else 0."""
    from .repoaudit import audit_repo, render_report

    try:
        report = audit_repo(args.path)
    except NotADirectoryError:
        print(f"error: no such directory: {args.path}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_report(report))
    return 1 if report["counts"]["high"] else 0


def cmd_blind_checks(args) -> int:
    """`osf blind-checks <spec.md> [--json]`: design the check
    plan from the spec contract alone. A --diff/--patch flag is
    refused without the named file ever being read, and a spec
    path that is itself a diff/patch is refused the same way —
    the design must not see the candidate change. Read-only:
    nothing is run or edited; exits 1 when criteria are
    uncovered, 0 when every claim maps to a mechanical check."""
    from .blindchecks import design_blind_check_plan, render_plan
    from .errors import SpecError
    from .items import parse_spec

    for flag, value in (("--diff", args.diff), ("--patch", args.patch)):
        if value is not None:
            raise SpecError(
                f"blind check design refused: {flag} was offered — "
                "checks are designed from the spec only, so the "
                "candidate change cannot shape its own "
                "verification; the file was not read")
    path = Path(args.spec)
    if path.suffix.lower() in (".diff", ".patch"):
        raise SpecError(
            "blind check design refused: the spec path is a "
            f"{path.suffix.lower()} file — design checks from the "
            "spec contract, not from the candidate change; the "
            "file was not read")
    text = path.read_text(encoding="utf-8")
    head = [line for line in text.splitlines() if line.strip()][:2]
    if head and (head[0].startswith("diff --git ")
                 or (head[0].startswith("--- ")
                     and len(head) > 1 and head[1].startswith("+++ "))):
        raise SpecError(
            "blind check design refused: the spec file contains a "
            "diff — design checks from the spec contract, not "
            "from the candidate change")
    item = parse_spec(text, source_path=str(path))
    plan = design_blind_check_plan(item)
    if args.json:
        print(json.dumps(plan, indent=2, sort_keys=True))
    else:
        print(render_plan(plan))
    return 0 if plan["verdict"] == "complete" else 1


def cmd_draft(args) -> int:
    """`osf draft` (v0.4): the build-stage model drafts a spec from
    a plain description — the article's 'specs start out spoken'.
    The draft is a starting point for editing; the spec gate still
    judges it at `osf add` time."""
    from .items import parse_spec
    from .models import Message, provider_from_config

    config = load_config(args.config)
    provider = provider_from_config(config.stage_model_cfg("build"))
    item_id = args.id or (re.sub(r"[^a-z0-9]+", "-", args.description.lower())
                          .strip("-")[:40] or "draft-item")
    prompt = _DRAFT_PROMPT.format(item_id=item_id, description=args.description)
    completion = provider.complete([Message("user", prompt)],
                                   timeout=config.timeout_model)
    text = completion.text.strip()
    if not text:
        print("error (provider): the model returned an empty draft", file=sys.stderr)
        return 3
    out = Path(args.out) if args.out else Path("specs") / f"{item_id}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"draft spec written to {out} (model: {completion.model})")
    try:
        item = parse_spec(text, source_path=str(out))
        print(f"it already passes the spec gate as item '{item.id}' — "
              "still read and edit it before `osf add`")
    except SpecError as exc:
        print(f"it does not pass the spec gate yet (expected for a draft): {exc}")
    print(f"next: edit {out}, then `osf add {out}`")
    return 0


def cmd_fixture(args) -> int:
    """Behavior fixtures (v0.4): record / check / gap / ungap /
    baseline. See fixtures.py for the honesty rules."""
    from .fixtures import (add_gap, check_fixture, record_fixture,
                           remove_gap, set_gaps_baseline)

    if args.fixture_command == "record":
        raw = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            print("error (fixture): the inputs file must be a JSON list",
                  file=sys.stderr)
            return 1
        cases: list[tuple[str, str]] = []
        for i, entry in enumerate(raw):
            if isinstance(entry, dict):
                cases.append((str(entry.get("name") or f"case-{i + 1}"),
                              str(entry.get("input", ""))))
            else:
                cases.append((f"case-{i + 1}", str(entry)))
        fixture = record_fixture(args.file, shlex.split(args.command), cases,
                                 cwd=args.cwd or ".")
        print(f"recorded {len(fixture['cases'])} case(s) -> {args.file}")
        print(f"  command: {' '.join(fixture['command'])}")
        print(f"  sha256: {fixture['sha256'][:16]}… (hand-edits are detectable)")
        return 0
    if args.fixture_command == "check":
        result = check_fixture(args.file, cwd=args.cwd or ".")
        if result.output:
            print(result.output)
        print(f"fixture check: {'PASS' if result.passed else 'FAIL'} — "
              f"{result.reason} (checked {result.checked_count} case(s))")
        return 0 if result.passed else 1
    if args.fixture_command == "gap":
        fixture = add_gap(args.file, args.case)
        print(f"case {args.case!r} is now a known gap "
              f"({len(fixture['known_gaps'])} total) in {args.file}")
        return 0
    if args.fixture_command == "ungap":
        fixture = remove_gap(args.file, args.case)
        print(f"case {args.case!r} removed from known gaps "
              f"({len(fixture['known_gaps'])} remain) in {args.file}")
        return 0
    if args.fixture_command == "baseline":
        fixture = set_gaps_baseline(args.file)
        print(f"gaps baseline recorded: {fixture['gaps_baseline']} known gap(s) "
              f"in {args.file} — from here the list may only shrink")
        return 0
    return 2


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
    p.add_argument("--dry-run", action="store_true",
                   help="walk the pipeline with the scripted harness: no real "
                        "models, no branches/PRs/notifications/memories; "
                        "runs are marked dry_run in the state DB")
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
    mp = msub.add_parser(
        "consolidate",
        help="read-only housekeeping report: duplicates, proposal-worthy "
             "signatures, stale records (advisory; edits nothing)")
    mp.add_argument("--json", action="store_true",
                    help="machine-readable report")
    mp.add_argument("--threshold", type=int, default=None,
                    help="proposal threshold (default: memory.proposal_threshold)")
    mp.add_argument("--stale-days", type=int, default=90,
                    help="age after which a superseded record is stale "
                         "(default: 90)")
    p.set_defaults(fn=cmd_memory)

    p = sub.add_parser(
        "validate",
        help="schema-check factory.yaml; --specs also statically "
             "validates the whole spec bundle (nothing run)")
    p.add_argument("--specs", nargs="?", const="", default=None,
                   metavar="DIR",
                   help="also statically validate the spec bundle "
                        "in DIR (default: specs/ beside "
                        "factory.yaml): every spec parses, ids "
                        "unique, depends_on resolves in the bundle "
                        "or the state DB, proof naming valid, "
                        "oversized front matter flagged; exit 2 "
                        "on problems")
    p.add_argument("--json", action="store_true",
                   help="machine-readable report")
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

    p = sub.add_parser("doctor", help="environment check (git, gh, harnesses, keys, DB)")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("audit-files",
                       help="audit agent context files for bloat/leakage "
                            "and executable agent config as code; "
                            "advisory, exits 0")
    p.add_argument("path", nargs="?", default=".",
                   help="directory to scan, or one context/config file "
                        "(default: current directory)")
    p.set_defaults(fn=cmd_audit_files)

    p = sub.add_parser("audit-repo",
                       help="pre-open quarantine audit of a repo "
                            "(auto-run tasks, hooks, unpinned tool "
                            "servers, broad permissions, skill "
                            "install-time runs, committed secrets); "
                            "read-only, exits 1 on any high finding")
    p.add_argument("path", nargs="?", default=".",
                   help="repository directory to audit "
                        "(default: current directory)")
    p.add_argument("--json", action="store_true",
                   help="machine-readable report")
    p.set_defaults(fn=cmd_audit_repo)

    p = sub.add_parser("eval", help="evaluate the factory itself against a golden suite")
    esub = p.add_subparsers(dest="eval_cmd", required=True)
    ep = esub.add_parser("run", help="run a golden suite through the real pipeline")
    ep.add_argument("--suite", help="suite directory (default: eval.suite from the config)")
    ep.add_argument("--k", type=int, default=None,
                    help="repetitions per case (default: eval.k from the config; "
                    "pass^k needs k >= 2)")
    ep.add_argument("--case", help="run only this case id")
    ep = esub.add_parser("list", help="list recorded eval runs")
    ep.add_argument("--suite", help="only this suite id")
    ep = esub.add_parser("baseline", help="mark an eval run as its suite's baseline")
    ep.add_argument("--suite", help="suite id (marks its latest run)")
    ep.add_argument("--run", type=int, help="eval run id to mark")
    ep = esub.add_parser("compare", help="compare the latest run against the baseline")
    ep.add_argument("--suite", required=True, help="suite id")
    ep = esub.add_parser("gate", help="apply the keep/revert gate to the latest run")
    ep.add_argument("--suite", required=True, help="suite id")
    ep = esub.add_parser("export", help="export eval traces in OpenAgentEval's import format")
    ep.add_argument("--suite", required=True, help="suite id")
    ep.add_argument("--run", type=int, help="eval run id (default: the suite's latest)")
    ep.add_argument("--out", required=True,
                    help="output directory for traces.jsonl + dataset.jsonl")
    p.set_defaults(fn=cmd_eval)

    p = sub.add_parser("blind-checks",
                       help="design verification checks from the "
                            "spec contract only (diff/patch inputs "
                            "refused unread; provenance + spec "
                            "digest recorded; uncovered criteria "
                            "flagged); read-only, exits 1 on gaps")
    p.add_argument("spec", help="work item spec (.md) to design checks for")
    p.add_argument("--json", action="store_true",
                   help="machine-readable plan")
    p.add_argument("--diff", metavar="PATH", default=None,
                   help="refused unread: blind design never sees a diff")
    p.add_argument("--patch", metavar="PATH", default=None,
                   help="refused unread: blind design never sees a patch")
    p.set_defaults(fn=cmd_blind_checks)

    p = sub.add_parser("draft", help="draft a spec from a plain description (build model)")
    p.add_argument("description")
    p.add_argument("--id", help="work-item id for the draft (default: from the description)")
    p.add_argument("--out", help="output path (default: specs/<id>.md)")
    p.set_defaults(fn=cmd_draft)

    p = sub.add_parser("fixture", help="behavior fixtures: record / replay / known gaps")
    fsub = p.add_subparsers(dest="fixture_command", required=True)
    fp = fsub.add_parser("record", help="run the behavior command over inputs, store the golden file")
    fp.add_argument("file")
    fp.add_argument("--command", required=True,
                    help="behavior command; receives each input on stdin")
    fp.add_argument("--inputs", required=True,
                    help='JSON list of {"name","input"} objects (or plain strings)')
    fp.add_argument("--cwd", help="directory to run the command in (default: .)")
    fp = fsub.add_parser("check", help="replay a fixture against the current code")
    fp.add_argument("file")
    fp.add_argument("--cwd", help="directory to run the command in (default: .)")
    fp = fsub.add_parser("gap", help="mark a case as a known gap (sanctioned edit, re-hashes)")
    fp.add_argument("file")
    fp.add_argument("case")
    fp = fsub.add_parser("ungap", help="remove a case from the known-gaps list")
    fp.add_argument("file")
    fp.add_argument("case")
    fp = fsub.add_parser("baseline", help="record the current gaps count as the shrink-only baseline")
    fp.add_argument("file")
    p.set_defaults(fn=cmd_fixture)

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
