"""v0.5.5 — a model/provider failure in any pipeline stage ends the
run terminally instead of leaving the row dangling in state='running'.

Found live: a Gemini free-tier 429 during the build stage propagated
out of run_item, so `osf status` showed the run as still running and
only `osf resume`'s interruption marking would ever close it. Quota
deaths now finish as needs-human (held for quota reset/billing),
other model errors as failed, with the error detail recorded.
"""
from opensoftwarefactory.models import ModelError
from conftest import make_factory, make_item


class QuotaHarness:
    name = "quota-harness"

    def run(self, task):
        raise ModelError(
            "HTTP 429 from https://example.invalid: quota exceeded "
            "for metric generate_content_free_tier_requests")


class BrokenHarness:
    name = "broken-harness"

    def run(self, task):
        raise ModelError("unexpected response shape from provider")


def test_quota_death_finishes_needs_human_not_running(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=QuotaHarness())
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "needs-human"
    assert "429" in outcome.detail
    row = factory.store.get_run(outcome.run_id)
    assert row["state"] == "finished"
    assert row["verdict"] == "needs-human"


def test_model_error_finishes_failed_not_running(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=BrokenHarness())
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "failed"
    assert "model error" in outcome.detail
    row = factory.store.get_run(outcome.run_id)
    assert row["state"] == "finished"
