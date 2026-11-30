"""OpenAgentEval wiring, verified against the real sibling project.

These tests export traces from a real starter-suite eval run and
grade them with OpenAgentEval's OWN importer, dataset loader,
evaluators, and replay runner — not a re-implementation. They skip
cleanly when the sibling repo is absent (a fresh clone of this
project alone), and run for real wherever both repos are present.
"""
import sys
import textwrap
from pathlib import Path

import pytest

from opensoftwarefactory import evals
from opensoftwarefactory.config import load_config
from opensoftwarefactory.evals import export_oae, load_suite
from opensoftwarefactory.store import Store

REPO_ROOT = Path(__file__).resolve().parents[1]
STARTER = REPO_ROOT / "evals" / "starter"
OAE_ROOT = REPO_ROOT.parent / "open-agent-eval"
OAE_SRC = OAE_ROOT / "src"

pytestmark = pytest.mark.skipif(
    not (OAE_SRC / "openagenteval").is_dir(),
    reason="sibling open-agent-eval repo not present")


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """Run the starter suite once (scripted) and export its traces."""
    tmp = tmp_path_factory.mktemp("oae-export")
    cfg_file = tmp / "factory.yaml"
    cfg_file.write_text(textwrap.dedent("""\
        models:
          build: {provider: scripted, family: alpha, responses: []}
          critic: {provider: scripted, family: beta, responses: ['{"findings": []}']}
        harness: {name: scripted, writes: {}}
        human_only: [deploy]
        """))
    cfg = load_config(cfg_file)
    store = Store(cfg.state_db)
    card = evals.run_suite(cfg, load_suite(STARTER), k=1, store=store)
    result = export_oae(store, card["eval_run_id"], tmp / "export")
    store.close()
    return card, result


def _oae():
    if str(OAE_SRC) not in sys.path:
        sys.path.insert(0, str(OAE_SRC))
    import openagenteval.dataset as dataset
    import openagenteval.evaluators as evaluators
    import openagenteval.ingest as ingest
    import openagenteval.runner as runner
    return ingest, dataset, evaluators, runner


def test_export_loads_with_oae_importer(exported):
    _, result = exported
    ingest, dataset, _, _ = _oae()
    traces = ingest.load_traces(result["traces_path"])
    cases = dataset.load_dataset(result["dataset_path"])
    assert len(traces) == 5                      # one per case rep
    assert {t.task_id for t in traces} == {c.id for c in cases}
    for t in traces:
        assert t.agent == "open-software-factory"
        assert t.final_state["outcome"]            # classified outcome present
        assert len(t.spans) >= 3                   # the tracking stream, as spans
    # A scripted harness makes no build-model call (it writes files
    # directly); the critic call is the one recorded model call, and
    # only kept runs reach it. The export must reflect exactly that.
    kept = [t for t in traces if t.final_state["outcome"] == "keep"]
    assert len(kept) == 2
    assert all(any(s.kind == "llm" for s in t.spans) for t in kept)


def test_export_replays_resolved_in_oae(exported):
    """OAE's own deterministic evaluators re-grade the factory:
    every exported trace's final_state.outcome must equal the
    dataset's declared expectation (final_state_match), within
    step and loop limits."""
    _, result = exported
    ingest, dataset, evaluators, runner = _oae()
    traces = ingest.load_traces(result["traces_path"])
    cases = dataset.load_dataset(result["dataset_path"])
    evs = evaluators.build_evaluators(
        ["final_state_match", "max_steps", "loop_detection"])
    report = runner.replay_evaluation(traces, cases, evs)
    summary = report.summary()
    assert summary["resolved_rate"] == 1.0
    by_eval = summary["evaluators"]
    assert by_eval["final_state_match"]["assessed"] == 5
    assert by_eval["final_state_match"]["passed"] == 5


def test_export_unknown_eval_run(tmp_path):
    store = Store(tmp_path / "state.db")
    with pytest.raises(Exception, match="no such eval run"):
        export_oae(store, 999, tmp_path / "out")
    store.close()
