"""v0.5.30: failed check output is distilled before it enters a
repair prompt.

Repair feedback used to carry the blind last-1500-characters
tail of a failed check's output: mostly runner noise, and the
one explanatory line could be cut in half or buried above the
tail entirely. Now the feedback carries a deterministic
distillation — the failure lines with a little context, bounded
and de-duplicated — labelled as an excerpt of the full recorded
output, with its size stated and the full text retained in the
run's output index. No marker lines means a labelled tail
fallback, never a silent tail.
"""

from opensoftwarefactory import __version__
from opensoftwarefactory.outputs import distill_failure_output


def test_version():
    assert __version__ == "0.5.31"


def test_failure_lines_picked_over_noise_the_tail_would_miss():
    noise = "\n".join(f"collecting item {i}" for i in range(200))
    output = (noise
              + "\nFAILED tests/test_x.py::test_y - "
                "AssertionError: assert 1 == 2\n"
              + noise)
    # The old blind tail never reaches the failure line.
    assert "AssertionError" not in output[-1500:]
    rendered = distill_failure_output(output)
    assert "AssertionError: assert 1 == 2" in rendered
    # Noise far from the failure is not carried into the prompt.
    assert "collecting item 100" not in rendered


def test_context_window_and_block_separator():
    output = "\n".join([
        "setup line",
        "Error: first thing broke",
        "after first",
        "unrelated middle",
        "more unrelated",
        "before second",
        "Traceback (most recent call last):",
        "after second",
    ])
    rendered = distill_failure_output(output)
    for kept in ("setup line", "Error: first thing broke",
                 "after first", "before second",
                 "Traceback (most recent call last):",
                 "after second"):
        assert kept in rendered
    assert "unrelated middle" not in rendered
    assert "[...]" in rendered  # the gap is shown, not hidden


def test_markers_are_case_insensitive():
    output = "noise\nASSERT 3 == 4\nnoise\nValueERROR happened\nnoise"
    rendered = distill_failure_output(output)
    assert "ASSERT 3 == 4" in rendered
    assert "ValueERROR happened" in rendered


def test_duplicate_lines_shown_once():
    output = "\n".join(["Error: same failure"] * 20)
    rendered = distill_failure_output(output)
    assert rendered.count("Error: same failure") == 1
    assert "showing 1 of" in rendered


def test_bound_respected_and_truncation_stated():
    output = "\n".join(
        f"Error number {i}: {'x' * 80}" for i in range(100))
    rendered = distill_failure_output(output, max_chars=1500)
    header, _, excerpt = rendered.partition("\n")
    assert len(excerpt) <= 1500 + 1  # bound plus the ellipsis
    assert "truncated at the 1500-char bound" in header


def test_single_very_long_line_cannot_eat_the_budget():
    output = ("Error: " + "y" * 5000
              + "\nAssertionError: the real reason")
    rendered = distill_failure_output(output)
    assert "AssertionError: the real reason" in rendered
    assert "y" * 400 not in rendered


def test_header_states_counts_and_never_claims_the_whole_output():
    output = "one\nError: broke\nthree"
    rendered = distill_failure_output(output)
    assert "Distilled excerpt" in rendered
    assert "not the whole output" in rendered
    assert f"3 lines / {len(output)} chars" in rendered
    assert "retained in the run's output index" in rendered


def test_no_marker_lines_means_labelled_tail_fallback():
    output = "\n".join(f"quiet line {i}" for i in range(300))
    rendered = distill_failure_output(output)
    assert "Tail fallback" in rendered
    assert "no failure-marker lines matched" in rendered
    assert "not the whole output" in rendered
    assert f"300 lines / {len(output)} chars" in rendered
    assert "retained in the run's output index" in rendered
    # The tail itself is what is shown, bounded as before.
    assert "quiet line 299" in rendered
    assert "quiet line 0\n" not in rendered


def test_empty_output_is_stated_plainly():
    rendered = distill_failure_output("")
    assert "produced no output" in rendered
    assert "0 lines / 0 chars" in rendered
