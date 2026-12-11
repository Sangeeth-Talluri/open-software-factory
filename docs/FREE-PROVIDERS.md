# Free-tier LLM providers

The factory can run on free-tier model APIs: every provider below
speaks the OpenAI chat-completions API, so each is a `provider:`
kind in `factory.yaml` with the right endpoint and key environment
variable built in — no `base_url` or `api_key_env` needed unless you
want to override them. This page ranks the options, shows working
stage configs, and states the catches plainly. Allowances and terms
were verified in December 2026; free tiers change often, so check
the provider's own pricing/terms page before relying on a number
here.

## Ranked options

| # | Provider (`provider:` kind) | Free allowance | Card required? | Example models | Privacy / training | Commercial terms |
|---|---|---|---|---|---|---|
| 1 | Groq (`groq`) | 30 requests/min, 1,000 requests/day, 8K tokens/min, 200K tokens/day | No | `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` | Check the provider's current data policy before sending private code | Free tier usable within its rate limits; paid tiers raise them |
| 2 | OpenRouter (`openrouter`) | 20 requests/min, 50 requests/day (1,000/day after $10 lifetime credits) | No | `nvidia/nemotron-3-ultra-550b-a55b:free`, `google/gemma-4-31b-it:free`, `openrouter/free` (router) | Free-variant providers may log prompts — treat prompts as visible | `:free` variants cost $0; the same model without `:free` is billed |
| 3 | SambaNova (`sambanova`) | 20 requests/min, 20 requests/day, 200K tokens/day | No | `gpt-oss-120b`, Gemma 4 31B (use the exact model id from the provider console) | Check the provider's current data policy | Preview/evaluation terms — read them before production use |
| 4 | Google Gemini (`gemini`) | Free tier on the small models (see README quick start) | No | `gemini-4-hydrogen` | **Free-tier content may be used to improve the provider's products** | Paid tier removes the training use; keep private code off the free tier |
| 5 | Cerebras (`cerebras`) | $5 trial credit, expires after 30 days | **Yes** | See provider console | Check the provider's current data policy | A trial, not a standing free tier; billing starts when credit runs out |
| 6 | NVIDIA NIM (`nvidia`) | Developer-program access | No (program signup) | See provider catalog | Check the program terms | **Prototyping/evaluation only** — not for production workloads |
| 7 | Mistral (`mistral`) | "Experiment" free tier, phone verification required | No (phone verify) | See provider console | **Trains on your data unless you opt out** | **Evaluation only** on the free tier |
| 8 | Cohere (`cohere`) | Trial/evaluation key | No | See provider console | Check the provider's current data policy | **Evaluation only** on trial keys |

Also wired as kinds with correct endpoints (paid, no free tier
claimed here): `together`, `openai`, `azure`, `anthropic`, and
`ollama` for a local server (no key, no allowance limits, your
hardware is the limit).

### How to choose

- **Start with Groq for the build stage.** 1,000 requests/day is
  the only allowance here that survives a real build loop (each
  build attempt is many model calls). Mind the 8K tokens/minute
  cap: a large spec plus rules plus a long diff can hit it, and
  the run then ends `needs-human` (see "When the free tier says
  no" below) rather than retrying into the wall.
- **OpenRouter `:free` models make a good critic** — a different
  model family from the builder, which the factory requires — but
  50 requests/day is a handful of runs, not a workday. The
  1,000/day level needs $10 of lifetime credits.
- **SambaNova's 20 requests/day** suits an occasional critic or
  design call, not a build loop.
- Cerebras, NVIDIA, Mistral, and Cohere are trials or
  evaluation-only terms. They are fine for a smoke test; do not
  build a workflow — or a business — on them without reading the
  terms and, where required, moving to a paid plan.

## Configuration examples

Only `provider:` and `model:` are required; the endpoint and the
key environment variable default per provider. `family:` is
inferred from the model name for aggregator providers (a
`gpt-oss` model is family `openai` wherever it is hosted, a
`gemma` model is `google`, and so on) so the cross-family critic
rule checks the model's origin, not the host — setting `family:`
explicitly, as below, is still recommended so the config says
what it means.

Build on Groq, critic on OpenRouter (different families, both $0):

```yaml
models:
  build:
    provider: groq
    model: openai/gpt-oss-120b
    family: openai
    # key read from GROQ_API_KEY; endpoint defaults to
    # https://api.groq.com/openai/v1
  critic:
    provider: openrouter
    model: google/gemma-4-31b-it:free
    family: google
    # key read from OPENROUTER_API_KEY; endpoint defaults to
    # https://openrouter.ai/api/v1
```

SambaNova as the critic (pair it with a non-`openai`-family
builder, e.g. the Gemma critic above swapped into build, or a
local Ollama model):

```yaml
models:
  critic:
    provider: sambanova
    model: gpt-oss-120b
    family: openai
    # key read from SAMBANOVA_API_KEY; endpoint defaults to
    # https://api.sambanova.ai/v1
```

Any default can be overridden per stage — `base_url:`,
`api_key_env:`, and `family:` in the stage mapping always win
over the built-in defaults. That is also how a self-hosted or
proxied endpoint is configured:

```yaml
models:
  build:
    provider: openai-compatible
    model: my-model
    family: my-family
    base_url: https://my-endpoint.example/v1
    api_key_env: MY_ENDPOINT_KEY
```

### Cost accounting

The free models above price at $0 from the built-in price table
(`prices.py`), labelled free-tier, so run reports and eval
scorecards show a complete money cost of $0.00 instead of
"unpriced" — and any OpenRouter model id ending in `:free`
prices at $0 the same way. Two honest edges:

- The $0 default assumes the free tier. If you run the same
  model id on a paid endpoint, set a `prices:` entry in
  `factory.yaml` — config prices always win, including a
  deliberate `null` ("cost unknown").
- $0 is the money cost, not the whole cost: free tiers pay in
  rate limits, prompt visibility, and evaluation-only terms.
  The run report's human-attention accounting still applies.

## Setup

1. **Create your own account** with the provider (Groq,
   OpenRouter, SambaNova, …) and create an API key in its
   console. Keys are personal credentials: use an account you
   control, never a key someone pasted to you.
2. **Put the key in the environment, never in a file in the
   repo.** The factory reads keys only from environment
   variables named in the config (`GROQ_API_KEY`,
   `OPENROUTER_API_KEY`, `SAMBANOVA_API_KEY`, …). Set them in
   your shell, your CI secret store, or a secure credential
   connector that injects them at run time. Never paste a key
   into chat, into `factory.yaml`, or into any committed file —
   a key that has been pasted somewhere is a key to revoke and
   reissue.
3. **Configure the stages** as above, then check the machine:

   ```bash
   osf validate   # schema + cross-family check
   osf doctor     # names the key env var for each stage, set or missing
   osf models     # shows each stage's provider, model, and family
   ```

4. **Start small.** Run one small item first and watch the
   provider's usage page; free allowances are per-day and a
   build loop spends requests faster than intuition suggests.

## When the free tier says no

Free tiers say no with HTTP 429 (rate limit / quota). The
factory treats a 429 from any stage as a quota death: the run
ends terminally as `needs-human` with the provider's error
detail recorded, instead of dangling in `running` or retrying
against the wall. Wait for the allowance to reset (per-minute
limits clear quickly; per-day limits clear on the provider's
schedule), shrink the item, or move that stage to a paid tier —
then re-run. Nothing is half-committed: a `needs-human` run
kept no change.

## Warnings, in one place

- **Training on free data:** Mistral's Experiment tier trains on
  your data unless you opt out, and Gemini's free tier may use
  content to improve the provider's products. OpenRouter free
  variants may log prompts. Keep private or customer code on a
  paid tier or a local model unless you have read and accepted
  the specific terms.
- **Evaluation-only terms:** Cohere trial keys, NVIDIA's
  developer program (prototyping only), Mistral Experiment, and
  SambaNova's preview terms are not production licenses.
- **Card + expiry:** Cerebras is a $5 trial that requires a card
  and expires in 30 days — set a reminder before it converts to
  paid usage.
- **Allowances move.** Every number in the table is a snapshot
  (December 2026). The factory's defaults only encode endpoints
  and key names, never allowances, so a changed limit needs no
  code change — just a re-read of the provider's page.
