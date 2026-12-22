import threading
import time
from pathlib import Path

from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.harnesses import HarnessResult, ScriptedHarness
from opensoftwarefactory.models import ScriptedProvider

from conftest import make_item


class TimingHarness(ScriptedHarness):
    """Records [start, end] per workspace and sleeps, so tests can
    prove whether two items' builds overlapped in time."""

    def __init__(self, sleep_s=0.6):
        super().__init__(self._script)
        self.sleep_s = sleep_s
        self.intervals: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def _script(self, workspace, attempt):
        start = time.monotonic()
        time.sleep(self.sleep_s)
        end = time.monotonic()
        with self._lock:
            self.intervals[Path(workspace).name] = (start, end)
        return HarnessResult(success=True, summary="slept",
                             changed_files=[])


def build_factory(repo, tmp_path, harness):
    config = FactoryConfig(
        repo=repo,
        workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db",
        reports_dir=tmp_path / "reports",
        rules_dir=None,
        human_only=["deploy", "change-config"],
    )
    return Factory(
        config,
        build_provider=ScriptedProvider([], family="alpha"),
        critic_provider=ScriptedProvider(['{"findings": []}'], family="beta"),
        harness=harness,
    )


def _item(item_id, areas):
    return make_item(item_id=item_id, title=f"Item {item_id}", areas=areas,
                     max_attempts=1, measure=False)


def _overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1]


def test_non_conflicting_items_run_concurrently(repo, tmp_path):
    harness = TimingHarness(0.6)
    factory = build_factory(repo, tmp_path, harness)
    items = [_item("para-001", ("mod_a.py",)), _item("para-002", ("mod_b.py",))]
    assert len(factory.plan_waves(items)) == 1  # same wave: no conflict
    outcomes = factory.run_items(items, max_workers=2)
    assert len(outcomes) == 2
    iv = sorted(harness.intervals.values())
    assert len(iv) == 2
    assert _overlaps(iv[0], iv[1]), f"builds did not overlap in time: {iv}"
    # The overlap itself is the proof: each build sleeps 0.6s, so a
    # sequential run overlaps by exactly 0. (A wall-clock budget on
    # the whole run also counted the acceptance-check subprocesses
    # and flaked under machine load without proving more.)
    overlap = min(iv[0][1], iv[1][1]) - max(iv[0][0], iv[1][0])
    assert overlap > 0.3, f"builds overlapped by only {overlap:.2f}s"


def test_conflicting_items_never_run_concurrently(repo, tmp_path):
    harness = TimingHarness(0.4)
    factory = build_factory(repo, tmp_path, harness)
    items = [_item("conf-001", ("src/",)), _item("conf-002", ("src/x.py",))]
    assert len(factory.plan_waves(items)) == 2  # overlapping areas split waves
    outcomes = factory.run_items(items, max_workers=2)
    assert len(outcomes) == 2
    iv = sorted(harness.intervals.values())
    assert len(iv) == 2
    assert not _overlaps(iv[0], iv[1]), f"conflicting builds overlapped: {iv}"


def test_run_items_records_a_run_per_item(repo, tmp_path):
    harness = TimingHarness(0.05)
    factory = build_factory(repo, tmp_path, harness)
    items = [_item("rec-001", ("m1.py",)), _item("rec-002", ("m2.py",)),
             _item("rec-003", ("m3.py",))]
    outcomes = factory.run_items(items, max_workers=3)
    assert [o.item_id for o in outcomes] == ["rec-001", "rec-002", "rec-003"]
    runs = factory.store.list_runs()
    assert len(runs) == 3
    assert all(r["state"] == "finished" for r in runs)
