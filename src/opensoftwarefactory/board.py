"""Local agent board for OpenSoftwareFactory.

Security posture: this server is LOCAL-ONLY, has NO authentication,
and must never be exposed beyond localhost. It binds to 127.0.0.1 by
default. The only write it performs is recording a human approve /
reject decision via POST /api/decide; everything else is read-only.
Do not put it behind a public interface or reverse proxy.
"""

from __future__ import annotations

import html
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .decode import PayloadBoundError, PayloadTooLarge, bounded_json_loads
from .errors import StoreError
from .report import cost_summary
from .stops import classify_stop
from .store import Store

# Decode bounds for POST /api/decide (see decode.py): a decision is
# {run_id, decision, note}, so the body cap and note cap are
# generous for a human and closed to unbounded reads.
MAX_DECIDE_BODY_BYTES = 16 * 1024
MAX_DECIDE_NOTE_CHARS = 2000

COLUMNS = [
    "Intake/Draft",
    "Spec Ready",
    "Designing",
    "Building",
    "Verifying",
    "In Critic",
    "Needs Human",
    "Kept",
    "Rejected",
]

_STAGE_COLUMNS = {
    "design": "Designing",
    "build": "Building",
    "checks": "Verifying",
    "measure": "Verifying",
    "postkeep": "Verifying",
    "critic": "In Critic",
}


def _model_from_events(events) -> str | None:
    for ev in events:
        if ev.get("kind") == "run_started" and ev.get("model"):
            return ev["model"]
    for ev in events:
        if ev.get("model"):
            return ev["model"]
    return None


def board_state(store, *, stale_after: float = 120.0, now: float | None = None) -> dict:
    if now is None:
        now = time.time()
    columns: dict[str, list] = {name: [] for name in COLUMNS}
    # Group runs by item, latest = highest id (list_runs ordered by id).
    runs_by_item: dict[str, list] = {}
    for run in store.list_runs():
        runs_by_item.setdefault(run["item_id"], []).append(run)

    for item in store.list_items():
        item_id = item["id"]
        runs = runs_by_item.get(item_id, [])
        latest = runs[-1] if runs else None
        card = {
            "item_id": item_id,
            "title": item.get("title", ""),
            "run_id": latest["id"] if latest else None,
            "item_status": item.get("status"),
            "verdict": latest.get("verdict") if latest else None,
            "stop_kind": None,
            "harness": latest.get("harness") if latest else None,
            "model": None,
            "family": latest.get("build_family") if latest else None,
            "attempts": latest.get("attempts", 0) if latest else 0,
            "stage": None,
            "last_event_age_seconds": None,
            "cost_usd": None,
            "tokens": 0,
            "priced": False,
            "decision": None,
            "factory_problems": 0,
        }
        if latest is None:
            column = "Spec Ready" if item.get("spec_path") else "Intake/Draft"
            columns[column].append(card)
            continue

        run_id = latest["id"]
        try:
            events = store.track_events(run_id)
        except Exception:
            events = []
        last = events[-1] if events else None
        # Prefer store helper for last event consistency if available.
        try:
            last_helper = store.last_track_event(run_id)
            if last_helper is not None:
                last = last_helper
        except Exception:
            pass
        card["model"] = _model_from_events(events)
        card["factory_problems"] = sum(
            1 for ev in events if ev.get("kind") == "factory_problem")
        if card["model"] is None and last and last.get("model"):
            card["model"] = last["model"]

        heartbeat = None
        try:
            heartbeat = store.heartbeat(run_id)
        except Exception:
            heartbeat = None

        stage = None
        if last and last.get("stage"):
            stage = last["stage"]
        elif heartbeat and heartbeat.get("stage"):
            stage = heartbeat["stage"]
        card["stage"] = stage or None

        # last_event_age_seconds
        ref_ts = None
        if heartbeat and heartbeat.get("ts") is not None:
            ref_ts = heartbeat["ts"]
        elif last and last.get("ts") is not None:
            ref_ts = last["ts"]
        elif latest.get("started_at") is not None:
            ref_ts = latest["started_at"]
        if ref_ts is not None:
            card["last_event_age_seconds"] = float(now - ref_ts)

        try:
            totals = store.usage_totals(run_id)
            card["cost_usd"] = totals.get("cost_usd")
            card["tokens"] = (int(totals.get("input_tokens") or 0)
                              + int(totals.get("output_tokens") or 0))
            card["priced"] = totals.get("cost_usd") is not None
        except Exception:
            card["cost_usd"] = None
            card["tokens"] = 0
            card["priced"] = False
        try:
            card["decision"] = store.latest_decision(run_id)
        except Exception:
            card["decision"] = None

        verdict = latest.get("verdict")
        state = latest.get("state")
        if verdict:
            # Recorded kind wins; older runs (NULL) are classified
            # from their recorded verdict and events.
            card["stop_kind"] = latest.get("stop_kind")
            if not card["stop_kind"]:
                try:
                    run_events = store.run_events(run_id)
                except Exception:
                    run_events = []
                verdict_detail = next(
                    (str(e["detail"].get("detail") or "")
                     for e in reversed(run_events)
                     if e.get("stage") == "verdict"
                     and isinstance(e.get("detail"), dict)), "")
                card["stop_kind"] = classify_stop(
                    verdict, verdict_detail, run_events)
        if state == "running" or (state == "interrupted" and not verdict):
            if (last and last.get("kind") == "human_stop") or verdict == "needs-human":
                column = "Needs Human"
            else:
                column = _STAGE_COLUMNS.get(stage or "", "Building")
        else:
            # finished, or interrupted with a verdict
            if verdict == "kept":
                column = "Kept"
            elif verdict == "rejected":
                column = "Rejected"
            elif verdict == "needs-human":
                column = "Needs Human"
            elif verdict in ("failed", "stopped"):
                column = "Rejected"
            else:
                column = "Rejected"
        columns[column].append(card)

    return {"generated_at": now, "stale_after": stale_after, "columns": columns}


# -- HTML rendering -----------------------------------------------------

def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _card_html(card) -> str:
    badges = " ".join(
        f'<span class="badge">{_esc(x)}</span>'
        for x in (card.get("harness"), card.get("model")) if x
    )
    age = card.get("last_event_age_seconds")
    age_text = f"{age:.0f}s ago" if isinstance(age, (int, float)) else "—"
    cost = card.get("cost_usd")
    cost_text = f"${cost:.4f}" if isinstance(cost, (int, float)) else "unpriced"
    tokens_text = f"{card.get('tokens') or 0} tokens"
    run_link = (
        f'<a href="/run/{card["run_id"]}">run {card["run_id"]}</a>'
        if card.get("run_id") else ""
    )
    decide = ""
    # Decision UI is added by JS for Needs Human; server render includes
    # buttons too so the markup is present without JS.
    if card.get("run_id"):
        decide = (
            f'<span class="decide" data-run="{card["run_id"]}"></span>'
        )
    return (
        f'<article class="card" data-run-id="{_esc(card.get("run_id") or "")}">'
        f"<h3>{_esc(card.get('title'))}</h3>"
        f'<div>{badges}</div>'
        f'<div class="meta">attempts: {_esc(card.get("attempts"))} · '
        f"last event: {_esc(age_text)} · {_esc(tokens_text)} · "
        f"{_esc(cost_text)}</div>"
        f'<div class="meta">{run_link} {_esc(card.get("stage") or "")} '
        f'{_esc(card.get("verdict") or "")}'
        + (f' · stop: {_esc(card["stop_kind"])}'
           if card.get("stop_kind") else "")
        + f'</div>{decide}</article>'
    )


_BOARD_JS = """
async function decide(runId, decision){
  await fetch('/api/decide',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({run_id:runId,decision:decision})});
  refresh();
}
function fmtAge(a){return a==null?'—':Math.round(a)+'s ago';}
function fmtCost(c){return c==null?'unpriced':'$'+Number(c).toFixed(4);}
function render(data){
  const root=document.getElementById('board'); root.innerHTML='';
  for(const col of Object.keys(data.columns)){
    const sec=document.createElement('section'); sec.className='col';
    sec.innerHTML='<h2>'+col+'</h2>';
    for(const card of data.columns[col]){
      const el=document.createElement('article'); el.className='card';
      let h='<h3>'+(card.title||'')+'</h3>';
      if(card.harness||card.model) h+='<div><span class="badge">'+(card.harness||'')+
        '</span> <span class="badge">'+(card.model||'')+'</span></div>';
      h+='<div class="meta">attempts: '+card.attempts+' · last event: '+
        fmtAge(card.last_event_age_seconds)+' · '+(card.tokens||0)+' tokens · '+
        fmtCost(card.cost_usd)+'</div>';
      if(card.run_id) h+='<div><a href="/run/'+card.run_id+'">run '+card.run_id+'</a>'+
        (card.verdict?' '+card.verdict:'')+
        (card.stop_kind?' · stop: '+card.stop_kind:'')+'</div>';
      if(col==='Needs Human'&&card.run_id){
        h+='<div><button onclick="decide('+card.run_id+',\\'approve\\')">Approve</button> '+
           '<button onclick="decide('+card.run_id+',\\'reject\\')">Reject</button></div>';
      }
      el.innerHTML=h; sec.appendChild(el);
    }
    root.appendChild(sec);
  }
}
async function refresh(){try{const r=await fetch('/api/board');render(await r.json());}catch(e){}}
refresh(); setInterval(refresh,2000);
"""

_BOARD_CSS = """
body{font-family:system-ui,sans-serif;margin:1rem;background:var(--bg,#111);color:#eee}
#board{display:flex;gap:.75rem;overflow-x:auto;align-items:flex-start}
.col{min-width:200px;flex:1;background:#1c1c1c;border-radius:8px;padding:.5rem}
.card{background:#2a2a2a;border-radius:6px;padding:.5rem;margin:.5rem 0}
.badge{background:#444;border-radius:4px;padding:.1rem .3rem;font-size:.8em}
.meta{color:#bbb;font-size:.85em} a{color:#8ab4ff} button{cursor:pointer}
@media (prefers-color-scheme:light){body{background:#f5f5f5;color:#111}.col{background:#e8e8e8}.card{background:#fff}}
"""


def _board_page(store) -> str:
    state = board_state(store)
    cols_html = "".join(
        f'<section class="col"><h2>{_esc(name)}</h2>'
        + "".join(_card_html(c) for c in cards)
        + "</section>"
        for name, cards in state["columns"].items()
    )
    # Also embed titles in server-rendered markup above; JS re-renders.
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>OpenSoftwareFactory Board</title>"
        f"<style>{_BOARD_CSS}</style></head><body>"
        "<h1>OpenSoftwareFactory Board</h1>"
        f'<div id="board">{cols_html}</div>'
        f"<script>{_BOARD_JS}</script></body></html>"
    )


def _run_page(store, run) -> str:
    run_id = run["id"]
    item = store.get_item(run["item_id"]) if run.get("item_id") else None
    title = item["title"] if item else run.get("item_id", "")
    track = store.track_events(run_id)
    events = store.run_events(run_id)
    checks = store.run_checks(run_id)
    totals = store.usage_totals(run_id)
    decisions = store.decisions_for_run(run_id)
    if track:
        timeline = "".join(
            f"<li>{_esc(e.get('ts'))} · {_esc(e.get('kind'))} · "
            f"{_esc(e.get('stage'))} · {_esc(e.get('harness') or '')} "
            f"{_esc(e.get('model') or '')} — {_esc(json.dumps(e.get('payload', {})))}</li>"
            for e in track
        )
    else:
        timeline = "".join(
            f"<li>{_esc(e.get('ts'))} · {_esc(e.get('kind'))} · "
            f"{_esc(e.get('stage'))} — {_esc(json.dumps(e.get('detail', {})))}</li>"
            for e in events
        )
    checks_html = "".join(
        f"<li>{_esc(c.get('name'))}: passed={_esc(c.get('passed'))} "
        f"{_esc(c.get('reason') or '')}</li>" for c in checks
    )
    decisions_html = "".join(
        f"<li>{_esc(d.get('decision'))} by {_esc(d.get('who'))}: "
        f"{_esc(d.get('note') or '')}</li>" for d in decisions
    )
    summary = cost_summary(store, run_id)
    stage_rows = "".join(
        f"<li>{_esc(s['stage'])}: {s['total_tokens']} tokens "
        f"({s['calls']} call(s)) — "
        f"{('$' + format(s['cost_usd'], '.4f')) if s['priced'] else 'unpriced'}</li>"
        for s in summary["stages"]
    )
    money_line = (
        f"${summary['cost_usd']:.4f} (from recorded prices)"
        if summary["priced"] else
        "unpriced — money cost unknown, never estimated")
    cost_html = (
        f"<p>{summary['total_tokens']} tokens total · cost: {money_line}</p>"
        f"<ul>{stage_rows}</ul>")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>Run {run_id} — {_esc(title)}</title>"
        f"<style>{_BOARD_CSS}</style></head><body>"
        f"<h1>{_esc(title)}</h1>"
        f"<h2>Run {run_id}</h2>"
        f"<pre>{_esc(json.dumps(run, indent=2, default=str))}</pre>"
        f"<h3>Cost summary</h3>{cost_html}"
        f"<h3>Usage</h3><pre>{_esc(json.dumps(totals, indent=2, default=str))}</pre>"
        f"<h3>Timeline</h3><ul>{timeline}</ul>"
        f"<h3>Checks</h3><ul>{checks_html}</ul>"
        f"<h3>Decisions</h3><ul>{decisions_html}</ul>"
        "</body></html>"
    )


# -- HTTP server --------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    server: "ThreadingHTTPServer"  # has .store

    def log_message(self, format, *args):  # noqa: A002 - stdlib name
        pass

    @property
    def store(self):
        return self.server.store  # type: ignore[attr-defined]

    def _send(self, code, body: bytes, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _html(self, code, text):
        self._send(code, text.encode(), "text/html; charset=utf-8")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/decide":
            return self._json(405, {"error": "method not allowed"})
        if path == "/":
            return self._html(200, _board_page(self.store))
        if path == "/api/board":
            return self._json(200, board_state(self.store))
        if path.startswith("/api/run/"):
            return self._run_json(path[len("/api/run/"):])
        if path.startswith("/run/"):
            return self._run_html(path[len("/run/"):])
        return self._json(404, {"error": "not found"})

    def _parse_run_id(self, raw):
        try:
            return int(raw.strip("/"))
        except (ValueError, AttributeError):
            return None

    def _run_json(self, raw):
        run_id = self._parse_run_id(raw)
        run = self.store.get_run(run_id) if run_id is not None else None
        if run is None:
            return self._json(404, {"error": "run not found"})
        return self._json(200, {
            "run": run,
            "track_events": self.store.track_events(run_id),
            "events": self.store.run_events(run_id),
            "checks": self.store.run_checks(run_id),
            "usage_totals": self.store.usage_totals(run_id),
            "cost_summary": cost_summary(self.store, run_id),
            "decisions": self.store.decisions_for_run(run_id),
        })

    def _run_html(self, raw):
        run_id = self._parse_run_id(raw)
        run = self.store.get_run(run_id) if run_id is not None else None
        if run is None:
            return self._html(404, "<!DOCTYPE html><html><body><h1>Run not found</h1></body></html>")
        return self._html(200, _run_page(self.store, run))

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/decide":
            return self._json(404, {"error": "not found"})
        # Bound at decode: the declared length is checked before a
        # single body byte is read, and the body is decoded under
        # byte/nesting/shape caps before any field is looked at.
        # A decision is three small fields; 16 KiB is generous.
        # Errors stay generic — no parser detail, no echoed content.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "invalid Content-Length"})
        if length < 0:
            return self._json(400, {"error": "invalid Content-Length"})
        if length > MAX_DECIDE_BODY_BYTES:
            # Refuse without reading the body; the unread bytes
            # cannot be left to corrupt a kept-alive connection.
            self.close_connection = True
            return self._json(413, {"error": "payload too large"})
        raw = self.rfile.read(length) if length else b""
        if len(raw) < length:
            return self._json(400, {"error": "truncated body"})
        try:
            body = bounded_json_loads(
                raw or b"{}", max_bytes=MAX_DECIDE_BODY_BYTES,
                max_depth=8, max_container_items=64, max_nodes=256,
                label="decision payload")
        except PayloadTooLarge:
            return self._json(413, {"error": "payload too large"})
        except PayloadBoundError as exc:
            if "not valid JSON" in str(exc) or "not valid UTF-8" in str(exc):
                return self._json(400, {"error": "invalid JSON"})
            return self._json(400, {"error": "payload exceeds decode bounds"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "JSON object required"})
        run_id = body.get("run_id")
        decision = body.get("decision")
        note = body.get("note", "") or ""
        if not isinstance(run_id, int) or isinstance(run_id, bool):
            return self._json(400, {"error": "run_id must be an integer"})
        if decision not in ("approve", "reject"):
            return self._json(400, {"error": "decision must be 'approve' or 'reject'"})
        if not isinstance(note, str):
            return self._json(400, {"error": "note must be a string"})
        if len(note) > MAX_DECIDE_NOTE_CHARS:
            return self._json(400, {
                "error": f"note is too long "
                         f"(max {MAX_DECIDE_NOTE_CHARS} characters)"})
        run = self.store.get_run(run_id)
        if run is None:
            return self._json(400, {"error": "unknown run"})
        try:
            decision_id = self.store.record_decision(
                run_id, run["item_id"], decision, who="human-via-board", note=note)
        except StoreError as exc:
            return self._json(400, {"error": str(exc)})
        row = None
        for d in self.store.decisions_for_run(run_id):
            if d["id"] == decision_id:
                row = d
                break
        if row is None:
            row = self.store.latest_decision(run_id)
        return self._json(200, row)

    def _method_not_allowed_or_404(self):
        path = urlparse(self.path).path
        if path == "/api/decide":
            return self._json(405, {"error": "method not allowed"})
        return self._json(404, {"error": "not found"})

    do_PUT = _method_not_allowed_or_404
    do_DELETE = _method_not_allowed_or_404
    do_PATCH = _method_not_allowed_or_404


def make_board_server(db_path, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    store = Store(Path(db_path))
    server = ThreadingHTTPServer((host, port), _Handler)
    server.store = store  # type: ignore[attr-defined]
    server.daemon_threads = True
    return server


def serve_board(db_path, host: str = "127.0.0.1", port: int = 8765):
    server = make_board_server(db_path, host=host, port=port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        try:
            server.store.close()  # type: ignore[attr-defined]
        except Exception:
            pass
