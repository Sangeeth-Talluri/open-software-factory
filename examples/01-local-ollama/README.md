# 01 — Fully local (Ollama)

**Status: validate-only.** This configuration passes `osf validate`.
Running it needs a local Ollama server, which the verification
environment for this repo doesn't have — so it is verified
structurally, not end-to-end. The scripted examples (03–05) are the
ones verified by actually running.

## The setup

```bash
ollama pull llama3.1:8b
ollama pull qwen2.5:7b
ollama serve            # http://localhost:11434
cp factory.yaml /path/to/your/repo/factory.yaml
cd /path/to/your/repo
osf doctor              # models.build / models.critic: "local endpoint, no key needed"
osf add specs/your-spec.md
osf run
```

## The family question, honestly

The factory's core rule is that the critic must run on a **different
model family** from the builder — a model doesn't grade its own
family's homework. A single-vendor local setup looks impossible at
first: one Ollama server, one vendor.

It isn't, because "family" means the model lineage, not the server.
Ollama happily serves two lineages side by side — here Llama builds
and Qwen critiques. Both are local, both are free, and the invariant
holds for real: different weights, different training, different
blind spots.

What if you only have one family available locally? The factory
refuses to run until you either add a second family or set
`allow_same_family: true`. That override exists deliberately — and
the config comment where you'd set it is the honest place to record
that you traded away the independent review on purpose. This
example does not use it.
