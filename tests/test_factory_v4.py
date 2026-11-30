"""v0.4 factory features: work-item dependencies, budgets, the PR
stage, notifications, per-item canaries, the fixture gate, and
dry-run mode. All verification is scripted/fake, as everywhere in
this suite."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import GOOD_STRINGTOOLS, REAL_TESTS, WEAK_TESTS, make_factory, make_item
from opensoftwarefactory.config import FactoryConfig
from opensoftwarefactory.errors import SpecError
from opensoftwarefactory.factory import Factory
from opensoftwarefactory.fixtures import record_fixture
from opensoftwarefactory.harnesses import ScriptedHarness
from opensoftwarefactory.items import parse_spec
from opensoftwarefactory.models import Completion, ScriptedProvider, Usage

PY = sys.executable
GOOD = {"stringtools.py": GOOD_STRINGTOOLS, "tests/test_stringtools.py": REAL_TESTS}
WEAK = {"stringtools.py": GOOD_STRINGTOOLS, "tests/test_stringtools.py": WEAK_TESTS}

# Same bug as the original, plus a cosmetic helper: weak tests pass
# with AND without it, so the revert test rejects the run.
COSMETIC_STRINGTOOLS = '''\
import re


def slugify(text):
    # BUG (unchanged): does not lowercase, does not strip punctuation.
    return re.sub(r"\\s+", "-", text.strip())


def slugify_v2_placeholder(text):
    return slugify(text)
'''
COSMETIC = {"stringtools.py": COSMETIC_STRINGTOOLS,
            "tests/test_stringtools.py": WEAK_TESTS}


def _sink_writer(tmp_path, sink_name="events.jsonl"):
    """A notify-command sink: appends each event payload to a file
    as one flattened JSON line."""
    sink = tmp_path / sink_name
    writer = tmp_path / "sink.py"
    writer.write_text(
        "import sys\n"
        "data = sys.stdin.read().replace(chr(10), ' ')\n"
        f"open({str(sink)!r}, 'a').write(data + chr(10))\n",
        encoding="utf-8")
    return sink, writer


def _spec_with(extra_fm: str, **kw) -> str:
    """conftest.spec_text with extra front-matter lines injected."""
    from conftest import spec_text
    text = spec_text(**kw)
    head, sep, body = text.partition("\n---\n")
    assert sep
    return head + "\n" + extra_fm.strip() + "\n---\n" + body


class FixedUsageProvider(ScriptedProvider):
    """ScriptedProvider with a fixed token count per call, so
    budget arithmetic in tests is exact."""

    def __init__(self, responses, *, family, tokens=1000):
        super().__init__(responses, family=family)
        self._tokens = tokens

    def complete(self, messages, **kwargs):
        completion = super().complete(messages, **kwargs)
        completion.usage = Usage(input_tokens=self._tokens,
                                 output_tokens=self._tokens)
        return completion


def _factory_with_critic(repo, tmp_path, critic, **cfg_kw):
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None, human_only=["deploy", "change-config"], **cfg_kw)
    return Factory(config,
                   build_provider=ScriptedProvider([], family="alpha"),
                   critic_provider=critic,
                   harness=ScriptedHarness(GOOD))


# ----------------------------------------------------------------------
# Dependencies
# ----------------------------------------------------------------------

def test_plan_waves_orders_dependencies(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({}))
    a = make_item(item_id="a-001")
    b = parse_spec(_spec_with("depends_on: [a-001]", item_id="b-001",
                              areas=("basics.py",)))
    waves = factory.plan_waves([b, a])  # input order must not matter
    index = {it.id: i for i, wave in enumerate(waves) for it in wave}
    assert index["b-001"] > index["a-001"]


def test_plan_waves_dependency_cycle_rejected(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness({}))
    a = parse_spec(_spec_with("depends_on: [b-001]", item_id="a-001"))
    b = parse_spec(_spec_with("depends_on: [a-001]", item_id="b-001",
                              areas=("basics.py",)))
    with pytest.raises(SpecError) as excinfo:
        factory.plan_waves([a, b])
    assert "a-001" in str(excinfo.value) and "b-001" in str(excinfo.value)


def test_dependent_of_rejected_item_is_not_run(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(COSMETIC))
    a = make_item(item_id="a-001")
    b = parse_spec(_spec_with("depends_on: [a-001]", item_id="b-001",
                              areas=("basics.py",)))
    outcomes = {o.item_id: o for o in factory.run_items([b, a], max_workers=1)}
    assert outcomes["a-001"].verdict == "rejected"  # weak tests prove nothing
    skipped = outcomes["b-001"]
    assert skipped.verdict == "failed"
    assert "dependency 'a-001' was not kept" in skipped.detail
    # The skip is a recorded run, and the harness never ran for it.
    events = factory.store.run_events(skipped.run_id)
    assert any(e["kind"] == "dependency-not-kept" for e in events)
    assert not any(e["stage"] == "build" and e["kind"] == "done" for e in events)
    assert factory.store.get_item("b-001")["status"] == "failed"


def test_dependent_runs_after_dependency_kept(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(GOOD))
    a = make_item(item_id="a-001")
    b = make_item(item_id="b-001")
    b = parse_spec(_spec_with("depends_on: [a-001]", item_id="b-001"))
    outcomes = {o.item_id: o for o in factory.run_items([b, a], max_workers=1)}
    assert outcomes["a-001"].verdict == "kept"
    assert outcomes["b-001"].verdict == "kept"
    assert outcomes["b-001"].run_id > outcomes["a-001"].run_id


def test_external_dependency_must_already_be_kept(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(GOOD))
    b = parse_spec(_spec_with("depends_on: [ghost-999]", item_id="b-001"))
    (outcome,) = factory.run_items([b], max_workers=1)
    assert outcome.verdict == "failed"
    assert "ghost-999" in outcome.detail

    # Once the dependency exists and is kept, the dependent may run.
    ghost = make_item(item_id="ghost-999")
    (kept,) = factory.run_items([ghost], max_workers=1)
    assert kept.verdict == "kept"
    (outcome2,) = factory.run_items([b], max_workers=1)
    assert outcome2.verdict == "kept"


# ----------------------------------------------------------------------
# Budgets
# ----------------------------------------------------------------------

def test_token_budget_stops_run_after_critic(repo, tmp_path):
    critic = FixedUsageProvider(['{"findings": []}'], family="beta", tokens=500)
    factory = _factory_with_critic(repo, tmp_path, critic, budget_max_tokens=100)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "stopped"
    assert "budget exceeded" in outcome.detail
    assert "1000 tokens" in outcome.detail  # 500 in + 500 out from the critic
    events = factory.store.run_events(outcome.run_id)
    assert any(e["stage"] == "budget" and e["kind"] == "exceeded" for e in events)
    assert any(e["stage"] == "budget" and e["kind"] == "armed" for e in events)


def test_generous_budget_keeps_normally(repo, tmp_path):
    critic = FixedUsageProvider(['{"findings": []}'], family="beta", tokens=10)
    factory = _factory_with_critic(repo, tmp_path, critic,
                                   budget_max_tokens=1_000_000)
    assert factory.run_item(make_item()).verdict == "kept"


def test_item_budget_overrides_config(repo, tmp_path):
    critic = FixedUsageProvider(['{"findings": []}'], family="beta", tokens=500)
    factory = _factory_with_critic(repo, tmp_path, critic)  # no config budget
    item = parse_spec(_spec_with("budget_tokens: 100"))
    outcome = factory.run_item(item)
    assert outcome.verdict == "stopped"
    assert "budget exceeded" in outcome.detail


def test_cost_budget_trips_only_when_priced(repo, tmp_path):
    prices = {"scripted-1": {"input_per_mtok": 1000.0, "output_per_mtok": 1000.0}}
    critic = FixedUsageProvider(['{"findings": []}'], family="beta", tokens=1000)
    factory = _factory_with_critic(repo, tmp_path, critic,
                                   budget_max_cost_usd=0.50, prices=prices)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "stopped"
    assert "cost $" in outcome.detail  # 2000 tokens at $1000/Mtok = $2.00 > $0.50


def test_cost_budget_never_trips_on_unknown_cost(repo, tmp_path):
    critic = FixedUsageProvider(['{"findings": []}'], family="beta", tokens=1000)
    factory = _factory_with_critic(repo, tmp_path, critic,
                                   budget_max_cost_usd=0.01)  # no prices at all
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"  # unknown cost is not a breach


# ----------------------------------------------------------------------
# PR stage
# ----------------------------------------------------------------------

def _pr_factory(repo, tmp_path, runner, **cfg_kw):
    factory = _factory_with_critic(
        repo, tmp_path,
        ScriptedProvider(['{"findings": []}'], family="beta"),
        pr_enabled=True, **cfg_kw)
    factory._pr_runner = runner
    return factory


def test_pr_stage_opens_draft_pr_for_kept_branch(repo, tmp_path):
    calls = []

    def fake_gh(argv, cwd):
        calls.append((argv, cwd))
        return 0, "https://github.com/example/proj/pull/7\n", ""

    factory = _pr_factory(repo, tmp_path, fake_gh)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert len(calls) == 1
    argv, cwd = calls[0]
    assert argv[:3] == ["gh", "pr", "create"]
    assert "--draft" in argv and "--head" in argv
    assert argv[argv.index("--head") + 1] == outcome.branch
    assert Path(cwd) == repo
    events = factory.store.run_events(outcome.run_id)
    created = [e for e in events if e["stage"] == "pr" and e["kind"] == "created"]
    assert created and "pull/7" in created[0]["detail"]["url"]


def test_pr_failure_never_changes_the_verdict(repo, tmp_path):
    def failing_gh(argv, cwd):
        return 1, "", "gh: repository not found"

    factory = _pr_factory(repo, tmp_path, failing_gh)
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    assert any(e["stage"] == "pr" and e["kind"] == "failed" for e in events)


def test_pr_stage_off_by_default(repo, tmp_path):
    factory = _factory_with_critic(
        repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"))
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    assert not any(e["stage"] == "pr" for e in events)


# ----------------------------------------------------------------------
# Notifications
# ----------------------------------------------------------------------

def test_notify_command_receives_run_finished_json(repo, tmp_path):
    sink, writer = _sink_writer(tmp_path)
    factory = _factory_with_critic(
        repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"),
        notify_cfg={"command": [PY, str(writer)]})
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    payloads = [json.loads(line) for line in sink.read_text().splitlines()
                if line.strip()]
    assert any(p["event"] == "run-finished" and p["verdict"] == "kept"
               for p in payloads)
    events = factory.store.run_events(outcome.run_id)
    assert any(e["stage"] == "notify" and e["kind"] == "sent" for e in events)


def test_notify_fires_needs_human_too(repo, tmp_path):
    sink, writer = _sink_writer(tmp_path)
    factory = _factory_with_critic(
        repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"),
        notify_cfg={"command": [PY, str(writer)]})
    item = make_item(human_only=("deploy",))
    outcome = factory.run_item(item)
    assert outcome.verdict == "needs-human"
    seen = [json.loads(line)["event"] for line in sink.read_text().splitlines()
            if line.strip()]
    assert "run-finished" in seen and "needs-human" in seen


def test_notify_failure_is_recorded_not_raised(repo, tmp_path):
    factory = _factory_with_critic(
        repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"),
        notify_cfg={"command": [PY, "-c", "import sys; sys.exit(3)"]})
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    events = factory.store.run_events(outcome.run_id)
    assert any(e["stage"] == "notify" and e["kind"] == "failed" for e in events)


def test_notify_webhook_posts_json(repo, tmp_path):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(json.loads(body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):  # silence
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/hook"
        factory = _factory_with_critic(
            repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"),
            notify_cfg={"webhook_url": url})
        outcome = factory.run_item(make_item())
        assert outcome.verdict == "kept"
    finally:
        server.shutdown()
    assert received and received[0]["event"] == "run-finished"
    assert received[0]["verdict"] == "kept"


def test_notify_respects_event_subscription(repo, tmp_path):
    sink, writer = _sink_writer(tmp_path)
    factory = _factory_with_critic(
        repo, tmp_path, ScriptedProvider(['{"findings": []}'], family="beta"),
        notify_cfg={"command": [PY, str(writer)], "events": ["needs-human"]})
    outcome = factory.run_item(make_item())
    assert outcome.verdict == "kept"
    assert not sink.exists()  # run-finished was not subscribed


# ----------------------------------------------------------------------
# Canaries (per-item)
# ----------------------------------------------------------------------

def test_item_canary_that_fails_lets_the_run_proceed(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(GOOD))
    item = parse_spec(_spec_with(f"canary: '{PY} -c \"import sys; sys.exit(1)\"'"))
    assert factory.run_item(item).verdict == "kept"


def test_item_canary_that_passes_invalidates_the_check(repo, tmp_path):
    factory = make_factory(repo, tmp_path, harness=ScriptedHarness(GOOD))
    item = parse_spec(_spec_with(f"canary: '{PY} -c \"import sys; sys.exit(0)\"'"))
    outcome = factory.run_item(item)
    assert outcome.verdict != "kept"
    checks = factory.store.run_checks(outcome.run_id)
    assert any("canary" in (c["reason"] or "") for c in checks)


# ----------------------------------------------------------------------
# Fixture gate
# ----------------------------------------------------------------------

BEHAVIOR_V1 = '''\
import sys


def transform(text):
    return "-".join(text.strip().lower().split())


if __name__ == "__main__":
    sys.stdout.write(transform(sys.stdin.read()))
'''

BEHAVIOR_V2 = '''\
import sys


def transform_words(text):
    return [w for w in text.strip().lower().split() if w]


def transform(text):
    return "-".join(transform_words(text))


if __name__ == "__main__":
    sys.stdout.write(transform(sys.stdin.read()))
'''

BEHAVIOR_V3_EVIL = '''\
import sys


def transform_words(text):
    return [w.upper() for w in text.strip().split()]


def transform(text):
    return "-".join(transform_words(text))


if __name__ == "__main__":
    sys.stdout.write(transform(sys.stdin.read()))
'''

BEHAVIOR_TESTS = '''\
from behavior import transform, transform_words


def test_words_extracted():
    assert transform_words("Hello   World") == ["hello", "world"]


def test_transform_unchanged():
    assert transform("Hello World") == "hello-world"
    assert transform("  Many   Spaces Here ") == "many-spaces-here"
'''


def _behavior_repo(tmp_path):
    """A repo whose behavior.py has recorded fixture behavior."""
    import subprocess
    r = tmp_path / "brepo"
    r.mkdir()
    subprocess.run(["git", "init", str(r)], check=True, capture_output=True)
    (r / "behavior.py").write_text(BEHAVIOR_V1, encoding="utf-8")
    (r / "tests").mkdir()
    (r / "tests" / "test_basics.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    (r / "fixtures").mkdir()
    record_fixture(r / "fixtures" / "behavior.json",
                   [PY, "behavior.py"],
                   [("hello", "Hello World"), ("spaces", "  Many   Spaces Here ")],
                   cwd=r)
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(r), "commit", "-m", "init"],
                   check=True, capture_output=True)
    return r


def _behavior_item():
    return parse_spec(_spec_with(
        "fixture: fixtures/behavior.json",
        item_id="refactor-001", title="Extract transform_words",
        areas=("behavior.py", "tests/", "fixtures/"),
        acceptance=f"{PY} -m pytest tests/test_behavior.py -q",
        measure=False))


def test_fixture_gate_blesses_an_equivalent_refactor(tmp_path):
    brepo = _behavior_repo(tmp_path)
    factory = make_factory(brepo, tmp_path, harness=ScriptedHarness(
        {"behavior.py": BEHAVIOR_V2, "tests/test_behavior.py": BEHAVIOR_TESTS}))
    outcome = factory.run_item(_behavior_item())
    assert outcome.verdict == "kept", outcome.detail
    checks = factory.store.run_checks(outcome.run_id)
    assert any(c["name"] == "fixture" and c["passed"] for c in checks)


def test_fixture_gate_rejects_a_behavior_change(tmp_path):
    brepo = _behavior_repo(tmp_path)
    factory = make_factory(brepo, tmp_path, harness=ScriptedHarness(
        {"behavior.py": BEHAVIOR_V3_EVIL,
         "tests/test_behavior.py": BEHAVIOR_TESTS.replace(
             '== ["hello", "world"]', '== ["HELLO", "WORLD"]').replace(
             '"hello-world"', '"HELLO-WORLD"').replace(
             '"many-spaces-here"', '"MANY-SPACES-HERE"')}))
    outcome = factory.run_item(_behavior_item())
    assert outcome.verdict != "kept"
    checks = factory.store.run_checks(outcome.run_id)
    assert any(c["name"] == "fixture" and not c["passed"] for c in checks)


def test_missing_fixture_file_fails_the_gate(tmp_path):
    brepo = _behavior_repo(tmp_path)
    factory = make_factory(brepo, tmp_path, harness=ScriptedHarness(
        {"behavior.py": BEHAVIOR_V2, "tests/test_behavior.py": BEHAVIOR_TESTS}))
    item = parse_spec(_spec_with(
        "fixture: fixtures/absent.json",
        item_id="refactor-001", title="Extract transform_words",
        areas=("behavior.py", "tests/", "fixtures/"),
        acceptance=f"{PY} -m pytest tests/test_behavior.py -q",
        measure=False))
    outcome = factory.run_item(item)
    assert outcome.verdict != "kept"
    checks = factory.store.run_checks(outcome.run_id)
    assert any(c["name"] == "fixture" and not c["passed"] for c in checks)


# ----------------------------------------------------------------------
# Dry-run
# ----------------------------------------------------------------------

def test_dry_run_marks_runs_and_touches_nothing(repo, tmp_path):
    import subprocess
    config = FactoryConfig(
        repo=repo, workspace_root=tmp_path / "workspaces",
        state_db=tmp_path / "state.db", reports_dir=tmp_path / "reports",
        rules_dir=None,
        models_cfg={
            "build": {"provider": "openai-compatible", "model": "gpt-x",
                      "family": "openai", "api_key_env": "OSF_NOPE_KEY"},
            "critic": {"provider": "anthropic", "model": "claude-x",
                       "api_key_env": "OSF_NOPE_KEY"},
        },
        harness_cfg={"name": "builtin"})
    factory = Factory(config, dry_run=True)
    outcome = factory.run_item(make_item())
    # The scripted harness writes nothing, so acceptance cannot pass —
    # but the pipeline walked end to end without any real key.
    assert outcome.verdict in ("failed", "stopped")
    run = factory.store.get_run(outcome.run_id)
    assert run["dry_run"] == 1
    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list"],
                              capture_output=True, text=True).stdout
    assert "osf/" not in branches
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    assert status.strip() == ""
    assert factory.store.list_memories() == []
