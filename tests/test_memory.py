"""Episodic memory: derivation from recorded run facts, brief
ranking, rule proposals, and the digest."""

from conftest import make_item

from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.memory import (
    build_memory_brief,
    collect_memory_record,
    digest,
    failure_signatures_for,
    maybe_write_proposal,
    proposal_filename,
    record_run_memory,
    spec_gist,
)
from opensoftwarefactory.rules import load_rules
from opensoftwarefactory.store import Store


def _store(tmp_path):
    s = Store(tmp_path / "state.db")
    return s


def _start(s, item, harness="scripted"):
    s.upsert_item(item.id, item.title, None, list(item.areas))
    return s.start_run(item.id, harness, "alpha", "beta")


def _direct_record(s, *, run_id=1, item_id="item-x", title="Some title",
                   areas=("src/",), spec_gist_text="some gist text",
                   harness="scripted", model="m-a", verdict="kept",
                   signatures=(), blocking=(), before=None, after=None,
                   attempts=1):
    return s.record_memory({
        "run_id": run_id,
        "item_id": item_id,
        "title": title,
        "areas": list(areas),
        "spec_gist": spec_gist_text,
        "harness": harness,
        "model": model,
        "family": "alpha",
        "verdict": verdict,
        "failure_signatures": list(signatures),
        "critic_blocking": list(blocking),
        "measure_before": before,
        "measure_after": after,
        "attempts": attempts,
        "duration_seconds": 1.5,
        "input_tokens": 10,
        "output_tokens": 5,
    })


# -- spec_gist -----------------------------------------------------------

def test_spec_gist_uses_title_and_first_what_lines(tmp_path):
    item = make_item()
    gist = spec_gist(item)
    assert gist.startswith("Fix slugify")
    assert "Make slugify lowercase its input" in gist
    assert "hello-world" in gist
    assert len(gist) <= 300


def test_spec_gist_truncates_to_300_chars():
    item = WorkItem(
        id="long-001",
        title="Long item",
        spec_text="body",
        sections={"What the change does": "\n".join(
            ["word " * 40, "second " * 40, "third " * 40, "fourth line"])},
        areas=["src/"],
        acceptance="true",
    )
    gist = spec_gist(item)
    assert len(gist) == 300
    assert "fourth" not in gist


# -- collect / record ------------------------------------------------------

def test_memory_recorded_for_kept_run(tmp_path):
    s = _store(tmp_path)
    item = make_item()
    run_id = _start(s, item)
    s.set_attempts(run_id, 2)
    s.log_event(run_id, "build", "done",
                {"attempt": 1, "success": True, "summary": "ok"})
    s.record_check(run_id, "acceptance", 0, 3, True)
    s.record_check(run_id, "revert-test", 1, 3, True,
                   "acceptance must FAIL without the fix")
    s.log_event(run_id, "measure", "baseline", {"name": "basics", "value": 3.0})
    s.log_event(run_id, "measure", "after",
                {"name": "basics", "value": 3.0, "baseline": 3.0})
    s.record_usage(run_id, "build", "m-a", "alpha", 100, 50, 0.01)
    s.finish_run(run_id, "kept")

    record = collect_memory_record(s, run_id, item, "kept",
                                   harness="scripted", model="m-a",
                                   family="alpha")
    assert record["verdict"] == "kept"
    assert record["failure_signatures"] == []
    assert record["critic_blocking"] == []
    assert record["measure_before"] == 3.0
    assert record["measure_after"] == 3.0
    assert record["attempts"] == 2
    assert record["duration_seconds"] is not None
    assert record["duration_seconds"] >= 0
    assert record["input_tokens"] == 100 and record["output_tokens"] == 50
    assert record["areas"] == list(item.areas)
    assert record["title"] == item.title
    assert record["spec_gist"] == spec_gist(item)

    mem_id = record_run_memory(s, run_id, item, "kept",
                                harness="scripted", model="m-a",
                                family="alpha")
    stored = s.get_memory(mem_id)
    assert stored["verdict"] == "kept"
    assert stored["failure_signatures"] == []
    s.close()


def test_memory_recorded_for_rejected_run_with_check_and_critic(tmp_path):
    s = _store(tmp_path)
    item = make_item()
    run_id = _start(s, item)
    s.record_check(run_id, "acceptance", 1, 3, False, "2 failed")
    s.log_event(run_id, "critic", "review",
                {"family": "beta", "findings": [
                    {"severity": "blocking", "message": "old blocking"}]})
    s.log_event(run_id, "critic", "review",
                {"family": "beta", "findings": [
                    {"severity": "advisory", "message": "nit"},
                    {"severity": "blocking", "message": "latest blocking"},
                ]})
    s.finish_run(run_id, "rejected")

    mem_id = record_run_memory(s, run_id, item, "rejected",
                                harness="scripted", model="m-a",
                                family="alpha")
    stored = s.get_memory(mem_id)
    assert stored["verdict"] == "rejected"
    assert "check:acceptance:2 failed" in stored["failure_signatures"]
    # Only the LAST critic review counts.
    assert stored["critic_blocking"] == ["latest blocking"]
    s.close()


def test_failure_signatures_harness_and_empty_reason_forms(tmp_path):
    s = _store(tmp_path)
    item = make_item()
    run_id = _start(s, item)
    s.log_event(run_id, "build", "done",
                {"attempt": 1, "success": False,
                 "summary": "compiler exploded badly"})
    s.log_event(run_id, "build", "done",
                {"attempt": 2, "success": True, "summary": "fine"})
    s.record_check(run_id, "acceptance", 2, 0, False, "")

    sigs = failure_signatures_for(s, run_id)
    assert "harness:compiler exploded badly" in sigs
    assert "check:acceptance:exit 2" in sigs
    assert len(sigs) == len(set(sigs)) == 2
    s.close()


def test_collect_measure_after_falls_back_to_postkeep(tmp_path):
    s = _store(tmp_path)
    item = make_item()
    run_id = _start(s, item)
    s.log_event(run_id, "measure", "baseline", {"name": "basics", "value": 5.0})
    s.log_event(run_id, "postkeep", "verify",
                {"measure": "basics", "baseline": 5.0, "value": 4.0,
                 "outcome": "regressed"})
    s.finish_run(run_id, "kept")

    record = collect_memory_record(s, run_id, item, "kept",
                                   harness="scripted", model="m-a",
                                   family="alpha")
    assert record["measure_before"] == 5.0
    assert record["measure_after"] == 4.0
    s.close()


# -- brief -----------------------------------------------------------------

def test_brief_ranks_area_match_above_keyword_only(tmp_path):
    s = _store(tmp_path)
    item = make_item(item_id="new-001")
    area_id = _direct_record(
        s, run_id=11, item_id="area-item", title="Zebra quokka",
        areas=("stringtools.py",), spec_gist_text="zebra quokka vortex")
    kw_id = _direct_record(
        s, run_id=12, item_id="kw-item",
        title="Slugify lowercase punctuation",
        areas=("unrelated/area.py",),
        spec_gist_text="slugify lowercase punctuation hello world")

    text, ids = build_memory_brief(s, item)
    assert ids == [area_id, kw_id]
    assert text.startswith("Memory brief")
    assert f"[mem {area_id}]" in text and f"[mem {kw_id}]" in text
    s.close()


def test_brief_respects_max_chars(tmp_path):
    s = _store(tmp_path)
    item = make_item(item_id="new-002", areas=("src/",))
    for i in range(3):
        _direct_record(s, run_id=20 + i, item_id=f"item-{i}",
                       title=f"Alpha{i}", areas=("src/",),
                       spec_gist_text=f"alpha{i} gist")

    text, ids = build_memory_brief(s, item, max_chars=250)
    assert len(text) <= 250
    assert 1 <= len(ids) < 3
    for mem_id in ids:
        assert f"[mem {mem_id}]" in text
    assert text.count("[mem ") == len(ids)
    s.close()


def test_brief_returns_empty_when_nothing_relevant(tmp_path):
    s = _store(tmp_path)
    item = make_item(item_id="new-003")
    _direct_record(s, run_id=31, item_id="far-item", title="Zebra quokka",
                   areas=("far/away.py",),
                   spec_gist_text="zebra quokka vortex")
    assert build_memory_brief(s, item) == ("", [])
    s.close()


# -- proposals ---------------------------------------------------------------

_SIG = "check:acceptance:boom"


def _seed_evidence(s, count, start=0):
    ids = []
    for i in range(count):
        n = start + i
        ids.append(_direct_record(
            s, run_id=100 + n, item_id=f"ev-{n}", title=f"Evidence {n}",
            verdict="rejected", signatures=(_SIG,)))
    return ids


def test_proposal_fires_at_threshold_not_below(tmp_path):
    s = _store(tmp_path)
    rules_dir = tmp_path / "rules"
    record = {"failure_signatures": [_SIG]}

    _seed_evidence(s, 2)
    assert maybe_write_proposal(s, rules_dir, 3, record) is None
    assert not (rules_dir / "proposals").exists()

    _seed_evidence(s, 1, start=2)
    path = maybe_write_proposal(s, rules_dir, 3, record)
    assert path is not None
    assert path.parent == rules_dir / "proposals"
    assert path.name == proposal_filename(_SIG)
    content = path.read_text(encoding="utf-8")
    assert f"`{_SIG}`" in content
    assert "Seen in 3 finished runs (threshold 3)." in content
    for run_id in (100, 101, 102):
        assert str(run_id) in content
    s.close()


def test_proposal_not_written_twice(tmp_path):
    s = _store(tmp_path)
    rules_dir = tmp_path / "rules"
    _seed_evidence(s, 3)
    record = {"failure_signatures": [_SIG]}

    path = maybe_write_proposal(s, rules_dir, 3, record)
    assert path is not None
    before = path.read_text(encoding="utf-8")
    assert maybe_write_proposal(s, rules_dir, 3, record) is None
    assert path.read_text(encoding="utf-8") == before
    assert maybe_write_proposal(s, None, 3, record) is None
    s.close()


def test_proposal_not_loaded_by_load_rules(tmp_path):
    s = _store(tmp_path)
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "real.md").write_text("REAL RULE TEXT", encoding="utf-8")
    _seed_evidence(s, 3)
    path = maybe_write_proposal(s, rules_dir, 3, {"failure_signatures": [_SIG]})
    assert path is not None

    loaded = load_rules(rules_dir)
    assert "REAL RULE TEXT" in loaded
    assert _SIG not in loaded
    assert "Proposed rule" not in loaded
    s.close()


def test_proposal_filename_is_stable_and_safe():
    name = proposal_filename(_SIG)
    assert name.endswith(".md")
    assert name.startswith("check-acceptance-boom-")
    assert proposal_filename(_SIG) == name
    assert proposal_filename("check:acceptance:other") != name
    assert "/" not in name and " " not in name and ":" not in name


# -- persistence / digest / search --------------------------------------------

def test_memories_survive_store_reopen(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    item = make_item()
    run_id = _start(s, item)
    s.finish_run(run_id, "kept")
    mem_id = record_run_memory(s, run_id, item, "kept",
                                harness="scripted", model="m-a",
                                family="alpha")
    s.close()

    s2 = Store(db)
    memories = s2.list_memories()
    assert [m["id"] for m in memories] == [mem_id]
    assert memories[0]["item_id"] == item.id
    s2.close()


def test_digest_counts(tmp_path):
    s = _store(tmp_path)
    _direct_record(s, run_id=1, verdict="kept", harness="h1",
                   signatures=("sig:a",))
    _direct_record(s, run_id=2, verdict="kept", harness="h1",
                   signatures=("sig:a", "sig:b"))
    _direct_record(s, run_id=3, verdict="rejected", harness="h2",
                   signatures=())

    d = digest(s)
    assert d["total"] == 3
    assert d["by_verdict"] == {"kept": 2, "rejected": 1}
    assert d["by_harness"] == {"h1": 2, "h2": 1}
    assert d["by_signature"] == {"sig:a": 2, "sig:b": 1}
    s.close()


def test_search_memories_finds_signature_substring(tmp_path):
    s = _store(tmp_path)
    mem_id = _direct_record(s, run_id=1, signatures=(_SIG,))
    _direct_record(s, run_id=2, title="Other", signatures=("sig:zzz",))

    found = s.search_memories("acceptance:boom")
    assert [m["id"] for m in found] == [mem_id]
    s.close()
