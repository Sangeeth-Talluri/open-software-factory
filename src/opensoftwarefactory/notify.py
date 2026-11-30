"""Run notifications (v0.4, docs/RETROSPECTIVE.md §2.4).

A config-gated hook fired when a run finishes and when a run stops
at the human-only boundary:

    notify:
      command: [python, notify.py]     # event JSON arrives on stdin
      webhook_url: https://…/hook      # event JSON is POSTed
      events: [run-finished, needs-human]

Either channel or both. A notification failure NEVER changes a
verdict and never raises into the pipeline — the factory records
the outcome as a run event and moves on. Notifications are
best-effort signals to the humans, not part of the proof chain.
"""

from __future__ import annotations

import json
import subprocess
import urllib.request

KNOWN_EVENTS = ("run-finished", "needs-human")


def notify_event(notify_cfg: dict, event: str, payload: dict) -> dict:
    """Fire the configured channels for `event`. Returns a summary
    dict the caller logs: {fired, ok, detail}. Never raises."""
    cfg = notify_cfg or {}
    if not cfg:
        return {"fired": False, "ok": True, "detail": "notifications not configured"}
    subscribed = cfg.get("events") or list(KNOWN_EVENTS)
    if event not in subscribed:
        return {"fired": False, "ok": True,
                "detail": f"event {event} not subscribed"}
    body = json.dumps({"event": event, **payload}, indent=2, default=str)
    results: list[str] = []
    ok = True

    command = cfg.get("command")
    if command:
        try:
            proc = subprocess.run(
                [str(x) for x in command], input=body, capture_output=True,
                text=True, timeout=30)
            if proc.returncode != 0:
                ok = False
                results.append(
                    f"command exited {proc.returncode}: "
                    f"{(proc.stderr or '').strip()[:200]}")
            else:
                results.append("command ok")
        except Exception as exc:  # noqa: BLE001 — notify must never raise
            ok = False
            results.append(f"command failed: {exc}")

    url = cfg.get("webhook_url")
    if url:
        try:
            request = urllib.request.Request(
                str(url), data=body.encode("utf-8"), method="POST",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as response:
                status = response.status
            if not 200 <= status < 300:
                ok = False
                results.append(f"webhook returned HTTP {status}")
            else:
                results.append(f"webhook ok (HTTP {status})")
        except Exception as exc:  # noqa: BLE001 — notify must never raise
            ok = False
            results.append(f"webhook failed: {exc}")

    if not results:
        return {"fired": False, "ok": True,
                "detail": "no notify channel configured"}
    return {"fired": True, "ok": ok, "detail": "; ".join(results)}
