"""v0.5.7: canonical model name + per-request cost in run reports.

The same model served by two hosts arrives under two ids, so
per-model totals used to split by spelling. Now every recorded
request carries a canonical model name (same on every host), the
cost summary groups by it, and the report shows per-request cost
plus the by-canonical-model table. The honesty rule is unchanged:
a group with any unpriced call reports unpriced, never estimated.
"""

import pytest

from opensoftwarefactory.items import WorkItem
from opensoftwarefactory.models import canonical_model
from opensoftwarefactory.report import cost_summary, render_report
from opensoftwarefactory.store import Store


def _store_with_run(tmp_path):
    s = Store(tmp_path / "state.db")
    s.upsert_item("i1", "Title", "specs/i1.md", [])
    run_id = s.start_run("i1", "scripted", "alpha", "beta")
    return s, run_id


def test_canonical_model_same_name_across_hosts():
    assert canonical_model("openai/gpt-oss-120b") == "gpt-oss-120b"
    assert canonical_model("gpt-oss-120b") == "gpt-oss-120b"
    assert canonical_model("google/gemma-4-31b-it:free") == "gemma-4-31b-it"
    assert canonical_model("models/gemini-3.5-flash-lite") == \
        "gemini-3.5-flash-lite"
    assert canonical_model("  Llama-3.3-70B:latest ") == "llama-3.3-70b"


def test_canonical_model_keeps_what_is_not_a_host_prefix():
    # A router alias is not a model; do not invent one called "free".
    assert canonical_model("openrouter/free") == "openrouter/free"
    # Size tags are different models and stay distinct.
    assert canonical_model("qwen3:7b") == "qwen3:7b"
    assert canonical_model("qwen3:32b") != canonical_model("qwen3:7b")
    assert canonical_model("") == ""
    assert canonical_model(None) == ""


def test_cost_summary_groups_by_canonical_model(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "openai/gpt-oss-120b", "openai",
                   100, 50, 0.0)
    s.record_usage(run_id, "critic", "gpt-oss-120b", "openai",
                   40, 10, 0.0)
    s.record_usage(run_id, "build", "gemini-3.5-flash-lite", "google",
                   200, 20, 0.01)
    summary = cost_summary(s, run_id)
    by_model = {g["canonical_model"]: g for g in summary["by_model"]}
    assert set(by_model) == {"gpt-oss-120b", "gemini-3.5-flash-lite"}
    group = by_model["gpt-oss-120b"]
    assert group["models"] == ["gpt-oss-120b", "openai/gpt-oss-120b"]
    assert group["calls"] == 2
    assert group["total_tokens"] == 200
    assert group["priced"] is True and group["cost_usd"] == 0.0
    # Per-request rows keep the raw id and gain the canonical name.
    assert [r["canonical_model"] for r in summary["requests"]] == [
        "gpt-oss-120b", "gpt-oss-120b", "gemini-3.5-flash-lite"]
    assert summary["requests"][0]["model"] == "openai/gpt-oss-120b"
    assert summary["requests"][2]["cost_usd"] == pytest.approx(0.01)
    s.close()


def test_by_model_group_unpriced_when_any_call_unpriced(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "acme/model-x", "acme", 100, 50, 0.02)
    s.record_usage(run_id, "critic", "model-x", "acme", 40, 10)  # no price
    summary = cost_summary(s, run_id)
    (group,) = summary["by_model"]
    assert group["canonical_model"] == "model-x"
    assert group["priced"] is False
    assert group["cost_usd"] is None  # never a partial sum as fact
    assert summary["priced"] is False and summary["cost_usd"] is None
    s.close()


def test_report_shows_per_request_and_by_canonical_model(tmp_path):
    s, run_id = _store_with_run(tmp_path)
    s.record_usage(run_id, "build", "openai/gpt-oss-120b", "openai",
                   100, 50, 0.0)
    s.record_usage(run_id, "critic", "gpt-oss-120b", "openai",
                   40, 10, 0.0)
    item = WorkItem(id="i1", title="Title", spec_text="spec",
                    sections={}, areas=[], acceptance="true")
    text = render_report(s, run_id, item, "kept", "ok")
    assert "Per-request cost" in text
    assert "Canonical model" in text
    assert "Cost summary (by canonical model)" in text
    assert "| gpt-oss-120b | gpt-oss-120b, openai/gpt-oss-120b | 2 |" in text
    s.close()
