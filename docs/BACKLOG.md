# Backlog

Tracked ideas that are deliberately **not built yet**. Each entry
states what the pilot would be and the gate it must pass before it
becomes real work. An entry here is a decision to wait, with the
reason written down — not a TODO that quietly became a promise.

## Searchable tool-output index for the verify stage (pilot, gated)

**Idea.** During verification, a run reads large tool outputs —
test logs, diffs, check output. Instead of placing the full output
in the model's context (or only a file path it must re-read), keep
the output in a local, searchable index and hand the model just the
slices it asks for.

**Pilot shape.** One stage only (verify/critic), local storage
only, no hosted service, no telemetry. The index is an aid to the
existing evidence flow, never a replacement for the recorded check
rows: the store keeps the facts; the index only helps a model find
the relevant lines inside big outputs.

**Gate.** Adopt only if a measured rerun on this repo's own eval
suites shows **billed cost per successful task falls** with quality
held (the eval gate in `evals.py` decides; bytes kept out of
context are not the metric — a smaller context that costs more per
resolved case fails the gate). If the pilot cannot beat the plain
file-path flow on billed cost, it stays here.

**Status.** Not built. No dependency added. Revisit when a verify
stage run is demonstrably bottlenecked on re-reading large outputs.
