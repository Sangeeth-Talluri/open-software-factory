from opensoftwarefactory.store import Store


def test_store_persists_across_reopen(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    s.upsert_item("i1", "Title", "spec.md", ["src/"])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    s.log_event(run_id, "build", "done", {"attempt": 1})
    s.record_check(run_id, "acceptance", 0, 3, True)
    s.finish_run(run_id, "kept", "report.md")
    s.close()

    s2 = Store(db)
    item = s2.get_item("i1")
    assert item["title"] == "Title"
    run = s2.get_run(run_id)
    assert run["verdict"] == "kept"
    assert run["build_family"] == "alpha" and run["critic_family"] == "beta"
    events = s2.run_events(run_id)
    assert events and events[0]["stage"] == "build"
    checks = s2.run_checks(run_id)
    assert checks[0]["checked_count"] == 3 and checks[0]["passed"] == 1
    s2.close()


def test_interrupted_runs_are_found_and_marked(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "T", None, [])
    run_id = s.start_run("i1", "scripted", "a", "b")
    # Process "dies": run never finished.
    assert [r["id"] for r in s.interrupted_runs()] == [run_id]
    s.mark_interrupted(run_id)
    assert s.interrupted_runs() == []
    assert s.get_run(run_id)["state"] == "interrupted"
    s.close()


def test_item_status_roundtrip(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "T", None, [])
    s.set_item_status("i1", "kept")
    assert s.get_item("i1")["status"] == "kept"
    assert [i["id"] for i in s.list_items()] == ["i1"]
    s.close()
