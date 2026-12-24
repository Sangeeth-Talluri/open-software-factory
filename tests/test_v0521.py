"""v0.5.21: memory consolidation is a read-only report.

Episodic memory only ever grew: duplicate records, failure
signatures that had reached the proposal threshold without a
draft, and old records superseded by newer ones for the same item
were invisible until someone went looking. ``osf memory
consolidate`` reports all three — advisory only, it edits,
archives, and deletes nothing — and fast-exits with
``nothing_pending`` when there is nothing to look at, so it is
cheap to run on a schedule.
"""

import json
import time

import pytest

from opensoftwarefactory import __version__
from opensoftwarefactory.cli import main
from opensoftwarefactory.memory import consolidate, proposal_filename
from opensoftwarefactory.store import Store


def _record(store, *, run_id, item_id="item-x", title="Some title",
            gist="some gist text", verdict="kept", signatures=()):
    return store.record_memory({
        "run_id": run_id,
        "item_id": item_id,
        "title": title,
        "areas": ["src/"],
        "spec_gist": gist,
        "harness": "scripted",
        "model": "m-a",
        "family": "alpha",
        "verdict": verdict,
        "failure_signatures": list(signatures),
        "critic_blocking": [],
        "measure_before": None,
        "measure_after": None,
        "attempts": 1,
        "duration_seconds": 1.5,
        "input_tokens": 10,
        "output_tokens": 5,
    })


def _age(store, memory_id, days):
    store.db.execute(
        "UPDATE memories SET created_at=? WHERE id=?",
        (time.time() - days * 86400, memory_id))
    store.db.commit()


def test_version_is_current():
    assert __version__ == "0.5.22"


def test_empty_store_fast_exits_nothing_pending(tmp_path):
    report = consolidate(Store(tmp_path / "state.db"))
    assert report["total"] == 0
    assert report["nothing_pending"] is True
    assert report["duplicates"] == []
    assert report["proposal_worthy"] == []
    assert report["stale"] == []


def test_exact_duplicates_grouped_after_normalization(tmp_path):
    store = Store(tmp_path / "state.db")
    _record(store, run_id=1, title="Fix  Slugify", gist="Lowercase it")
    _record(store, run_id=2, title="fix slugify", gist="lowercase   it")
    _record(store, run_id=3, title="Other work", gist="different gist")
    report = consolidate(store)
    assert report["nothing_pending"] is False
    assert report["duplicates_total"] == 1
    group = report["duplicates"][0]
    assert group["count"] == 2
    assert group["memory_ids"] == [1, 2]
    assert group["run_ids"] == [1, 2]


def test_near_duplicates_are_history_not_duplication(tmp_path):
    store = Store(tmp_path / "state.db")
    _record(store, run_id=1, verdict="kept")
    _record(store, run_id=2, verdict="rejected")
    _record(store, run_id=3, signatures=("check:tests:boom",))
    report = consolidate(store)
    assert report["duplicates"] == []


def test_proposal_worthy_at_threshold_without_draft(tmp_path):
    store = Store(tmp_path / "state.db")
    for run_id in (1, 2, 3):
        _record(store, run_id=run_id, item_id=f"item-{run_id}",
                title=f"Title {run_id}", gist=f"gist {run_id}",
                verdict="rejected", signatures=("check:tests:boom",))
    _record(store, run_id=4, item_id="item-4", title="Title 4",
            gist="gist 4", verdict="rejected",
            signatures=("check:lint:rare",))
    report = consolidate(store, threshold=3, rules_dir=tmp_path / "rules")
    assert report["proposal_worthy_total"] == 1
    entry = report["proposal_worthy"][0]
    assert entry["signature"] == "check:tests:boom"
    assert entry["count"] == 3
    assert entry["memory_ids"] == [1, 2, 3]
    assert entry["proposal_exists"] is False


def test_existing_draft_proposal_is_not_pending(tmp_path):
    store = Store(tmp_path / "state.db")
    for run_id in (1, 2, 3):
        _record(store, run_id=run_id, item_id=f"item-{run_id}",
                title=f"Title {run_id}", gist=f"gist {run_id}",
                verdict="rejected", signatures=("check:tests:boom",))
    proposals = tmp_path / "rules" / "proposals"
    proposals.mkdir(parents=True)
    (proposals / proposal_filename("check:tests:boom")).write_text(
        "# draft\n", encoding="utf-8")
    report = consolidate(store, threshold=3, rules_dir=tmp_path / "rules")
    assert report["proposal_worthy"] == []
    assert report["nothing_pending"] is True


def test_stale_only_when_superseded_by_newer_same_item(tmp_path):
    store = Store(tmp_path / "state.db")
    old = _record(store, run_id=1, title="Old attempt", gist="old gist")
    _record(store, run_id=2, title="New attempt", gist="new gist")
    sole = _record(store, run_id=3, item_id="item-y",
                   title="Only history", gist="sole gist")
    _age(store, old, 200)
    _age(store, sole, 200)
    report = consolidate(store, stale_days=90)
    assert report["stale_total"] == 1
    assert report["stale"][0]["memory_id"] == old
    assert report["stale"][0]["age_days"] >= 199


def test_consolidate_is_read_only(tmp_path):
    store = Store(tmp_path / "state.db")
    for run_id in (1, 2, 3):
        _record(store, run_id=run_id, verdict="rejected",
                signatures=("check:tests:boom",))
    before = store.list_memories()
    report = consolidate(store, threshold=3, rules_dir=tmp_path / "rules")
    assert report["nothing_pending"] is False
    assert store.list_memories() == before
    assert not (tmp_path / "rules").exists()


def test_invalid_arguments_refused(tmp_path):
    store = Store(tmp_path / "state.db")
    with pytest.raises(ValueError):
        consolidate(store, threshold=0)
    with pytest.raises(ValueError):
        consolidate(store, stale_days=-1)


def _write_minimal_config(tmp_path):
    cfg = tmp_path / "factory.yaml"
    cfg.write_text(
        "repo: .\n"
        "state_db: state.db\n"
        "rules_dir: rules\n"
        "models:\n"
        "  build: {provider: scripted, model: m-a, family: alpha}\n"
        "  critic: {provider: scripted, model: m-b, family: beta}\n",
        encoding="utf-8")
    return cfg


def test_cli_consolidate_text_json_and_usage_error(tmp_path, capsys,
                                                   monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_minimal_config(tmp_path)
    store = Store(tmp_path / "state.db")
    for run_id in (1, 2, 3):
        _record(store, run_id=run_id, item_id=f"item-{run_id}",
                title=f"Title {run_id}", gist=f"gist {run_id}",
                verdict="rejected", signatures=("check:tests:boom",))
    assert main(["-c", str(cfg), "memory", "consolidate"]) == 0
    out = capsys.readouterr().out
    assert "proposal-worthy signatures: 1" in out
    assert "check:tests:boom" in out
    assert "advisory only" in out

    assert main(["-c", str(cfg), "memory", "consolidate", "--json"]) == 0
    dump = json.loads(capsys.readouterr().out)
    assert dump["nothing_pending"] is False
    assert dump["proposal_worthy"][0]["count"] == 3

    assert main(["-c", str(cfg), "memory", "consolidate",
                 "--threshold", "0"]) == 2
    assert "threshold" in capsys.readouterr().err


def test_cli_consolidate_nothing_pending(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_minimal_config(tmp_path)
    Store(tmp_path / "state.db")
    assert main(["-c", str(cfg), "memory", "consolidate"]) == 0
    assert "nothing pending" in capsys.readouterr().out
