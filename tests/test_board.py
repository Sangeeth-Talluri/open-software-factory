"""Tests for the local agent board (board.py)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from opensoftwarefactory.board import board_state, make_board_server
from opensoftwarefactory.store import Store


def _populate(db_path):
    s = Store(db_path)
    # Draft: no spec, no runs
    s.upsert_item("draft-1", "Draft Idea", None, [])
    # Spec ready: spec, no runs
    s.upsert_item("spec-1", "Spec Ready Item", "specs/spec-1.md", [])
    # Kept
    s.upsert_item("kept-1", "Kept Item", "specs/kept.md", [])
    r_kept = s.start_run("kept-1", "scripted", "alpha", "beta")
    s.log_track_event(r_kept, "run_started", stage="", harness="scripted",
                      model="model-a", family="alpha", payload={})
    s.finish_run(r_kept, "kept")
    # Needs human
    s.upsert_item("human-1", "Needs Human Item", "specs/human.md", [])
    r_human = s.start_run("human-1", "scripted", "alpha", "beta")
    s.log_track_event(r_human, "run_started", stage="", harness="scripted",
                      model="model-b", family="alpha", payload={})
    s.finish_run(r_human, "needs-human")
    # Building (running, build stage)
    s.upsert_item("build-1", "Building Item", "specs/build.md", [])
    r_build = s.start_run("build-1", "scripted", "alpha", "beta")
    s.log_track_event(r_build, "run_started", stage="", harness="scripted",
                      model="model-c", family="alpha", payload={})
    s.log_track_event(r_build, "stage_entered", stage="build",
                      harness="scripted", model="model-c", family="alpha",
                      payload={})
    s.close()
    return {"kept": r_kept, "human": r_human, "build": r_build}


def _find(state, column, item_id):
    return [c for c in state["columns"][column] if c["item_id"] == item_id]


# -- board_state --------------------------------------------------------

def test_board_state_kept(tmp_path):
    db = tmp_path / "state.db"
    ids = _populate(db)
    s = Store(db)
    state = board_state(s)
    cards = _find(state, "Kept", "kept-1")
    assert len(cards) == 1
    assert cards[0]["run_id"] == ids["kept"]
    assert cards[0]["verdict"] == "kept"
    assert cards[0]["model"] == "model-a"
    s.close()


def test_board_state_needs_human(tmp_path):
    db = tmp_path / "state.db"
    _populate(db)
    s = Store(db)
    state = board_state(s)
    assert len(_find(state, "Needs Human", "human-1")) == 1
    s.close()


def test_board_state_intake_draft(tmp_path):
    db = tmp_path / "state.db"
    _populate(db)
    s = Store(db)
    state = board_state(s)
    cards = _find(state, "Intake/Draft", "draft-1")
    assert len(cards) == 1 and cards[0]["run_id"] is None
    s.close()


def test_board_state_spec_ready(tmp_path):
    db = tmp_path / "state.db"
    _populate(db)
    s = Store(db)
    state = board_state(s)
    assert len(_find(state, "Spec Ready", "spec-1")) == 1
    # Column order is exact
    assert list(state["columns"].keys()) == [
        "Intake/Draft", "Spec Ready", "Designing", "Building",
        "Verifying", "In Critic", "Needs Human", "Kept", "Rejected",
    ]
    s.close()


def test_board_state_building(tmp_path):
    db = tmp_path / "state.db"
    _populate(db)
    s = Store(db)
    state = board_state(s)
    cards = _find(state, "Building", "build-1")
    assert len(cards) == 1
    assert cards[0]["stage"] == "build"
    assert cards[0]["model"] == "model-c"
    assert cards[0]["last_event_age_seconds"] is not None
    s.close()


# -- HTTP ---------------------------------------------------------------

@pytest.fixture
def board_server(tmp_path):
    db = tmp_path / "state.db"
    ids = _populate(db)
    server = make_board_server(db, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, server, ids, db
    server.shutdown()
    server.server_close()
    server.store.close()


def _get(base, path):
    try:
        with urllib.request.urlopen(base + path, timeout=5) as resp:
            return resp.status, resp.headers.get_content_type(), resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get_content_type() if e.headers else "", e.read().decode()


def _post(base, path, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    req = urllib.request.Request(base + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_api_board_returns_columns_and_titles(board_server):
    base, _, _, _ = board_server
    status, ctype, body = _get(base, "/api/board")
    assert status == 200 and ctype == "application/json"
    data = json.loads(body)
    assert "Kept" in data["columns"] and "Needs Human" in data["columns"]
    titles = [c["title"] for cards in data["columns"].values() for c in cards]
    assert "Kept Item" in titles and "Draft Idea" in titles


def test_index_html_contains_title(board_server):
    base, _, _, _ = board_server
    status, _, body = _get(base, "/")
    assert status == 200
    assert "Kept Item" in body


def test_api_run_returns_timeline(board_server):
    base, _, ids, _ = board_server
    status, _, body = _get(base, f"/api/run/{ids['kept']}")
    assert status == 200
    data = json.loads(body)
    assert data["run"]["id"] == ids["kept"]
    assert any(e["kind"] == "run_started" for e in data["track_events"])
    assert "usage_totals" in data and "decisions" in data


def test_run_html_contains_title(board_server):
    base, _, ids, _ = board_server
    status, _, body = _get(base, f"/run/{ids['kept']}")
    assert status == 200
    assert "Kept Item" in body


def test_post_decide_records(board_server):
    base, server, ids, _ = board_server
    status, body = _post(base, "/api/decide",
                         {"run_id": ids["human"], "decision": "approve",
                          "note": "looks good"})
    assert status == 200
    row = json.loads(body)
    assert row["decision"] == "approve"
    latest = server.store.latest_decision(ids["human"])
    assert latest is not None
    assert latest["decision"] == "approve"
    assert latest["who"] == "human-via-board"


def test_post_decide_invalid_400(board_server):
    base, _, ids, _ = board_server
    status, _ = _post(base, "/api/decide",
                      {"run_id": ids["human"], "decision": "maybe"})
    assert status == 400
    status2, _ = _post(base, "/api/decide", b"{not json")
    assert status2 == 400


def test_get_decide_405_and_no_decision(board_server):
    base, server, ids, _ = board_server
    status, _, _ = _get(base, "/api/decide")
    assert status == 405
    assert server.store.latest_decision(ids["human"]) is None
    assert server.store.decisions_for_run(ids["human"]) == []


def test_unknown_run_404(board_server):
    base, _, _, _ = board_server
    status, _, _ = _get(base, "/api/run/999999")
    assert status == 404
    status2, _, _ = _get(base, "/run/999999")
    assert status2 == 404
    status3, _, _ = _get(base, "/no-such-path")
    assert status3 == 404
