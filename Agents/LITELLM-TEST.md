# LITELLM-TEST.md — live Gemini test through the local proxy

Recorded: 2026-12-22 (WIB). Run on the dev box against the user's own Google
AI Studio key, via `nix run .#litellm-proxy`. Nothing in `artifacts/`.

## What was tested

Three layers, in increasing order of realism:

1. **Direct upstream** — bare `curl` to
   `https://generativelanguage.googleapis.com/v1beta/models/<m>:generateContent?key=…`
   with `maxOutputTokens: 512`, prompt `Reply with exactly: proxy ok`.
   Establishes whether a model is servable at all on this key.
2. **Proxy** — `~/.config/ple/test-litellm.sh`: boots the proxy on port 4010,
   waits for `/health/readiness`, then sends one `POST /v1/chat/completions`
   for the plain proxy model name and one for the `-judge` alias. Prints
   content, finish_reason and token usage. Exit 0 = both succeeded.
3. **Harness** — the real `serve.py` driving the full websocket protocol
   (`tests/e2e_local_model.py`'s evaluator playbook) with
   `MODEL_BASE_URL=http://127.0.0.1:4016/v1`, model `gemini-3.8-flash`, key =
   `MODEL_PROXY_KEY`. Task: *"Create the file /app/thread.txt whose entire
   content is the single line OPEN-1234. Use write_file. Then reply done."*
   Pass = file written with correct content, usage reported, `done` frame
   received. Driver kept out of the repo at
   `~/.hermes/cache/scratch/harness_via_proxy.py` (reuses the repo test's
   `play_evaluator`).

The proxy renders `model_list` from `LITELLM_MODEL_NAME` (proxy name,
kept at `gemini-3.8-flash` for parity with `submission.yaml`) and
`LITELLM_UPSTREAM_MODEL` (what Google is actually asked for). The judge alias
`gemini-3.8-flash-judge` is rendered by `nix/litellm-proxy.sh` from
`@MODEL_NAME@`. Changing the upstream therefore does **not** touch
`submission.yaml` or `JUDGE_MODEL`.

## Model sweep (2026-12-22, latest run)

| Model                   | Direct upstream | Via proxy (plain + judge) | Harness e2e |
|-------------------------|-----------------|---------------------------|-------------|
| `gemini-3.8-flash`      | 503 UNAVAILABLE | — (upstream 503)          | —           |
| `gemini-3.7-flash`      | 503 UNAVAILABLE | —                         | —           |
| `gemini-3.6-flash`      | 200 once, then 503 on retry | 200 earlier   | —           |
| `gemini-3.5-flash`      | 200 earlier, 503 on later sweep | 200 earlier | —       |
| `gemini-3.1-flash-lite` | **200, stable** | **200, both aliases**     | **PASS**    |
| `gemini-3-flash-preview`| **200**         | **200, both aliases**     | rate-limited mid-run (429, 5 req/min free tier) |
| `gemini-3.1-pro-preview`| 429 quota (`limit: 0`/day, free tier) | —      | —           |

`gemini-3.1-flash-lite` is the only model that answered every call all evening;
`gemini-3-flash-preview` answers but the free tier allows 5 requests/min and the
harness needs ~5 calls, so it trips 429 (`generate_content_free_tier_requests,
limit: 5, model: gemini-3-flash`) partway through a harness run. It is fine for
single-call proxy checks, not for a full harness run without spacing the calls.

## Passing runs (evidence)

### Proxy, upstream `gemini/gemini-3.1-flash-lite`, port 4010

    proxy model name: gemini-3.8-flash  upstream: gemini/gemini-3.1-flash-lite
    === 1/2 model name: gemini-3.8-flash  (HTTP 200)   reply: proxy ok
    === 2/2 judge alias: gemini-3.8-flash-judge  (HTTP 200)   reply: proxy ok
    both calls succeeded

Earlier full-body check on port 4012 with upstream `gemini/gemini-3.6-flash`
showed the same shape (`"model":"gemini-3.8-flash-judge"`, `finish_reason:stop`,
`content:"proxy ok"`), and the proxy log carried
`GET /health/readiness 200` plus two `POST /v1/chat/completions 200`.

### Harness end-to-end through the proxy (upstream `gemini/gemini-3.1-flash-lite`)

    model      : gemini-3.8-flash via http://127.0.0.1:4016/v1
    done       : 'Done.'
    usage      : {'calls': 5, 'input_tokens': 3464, 'output_tokens': 109}
    files      : ['/app/thread.txt']
    thread.txt : 'OPEN-1234'
    trace      : {"failure_tag": "ok", "model_api":
                  "openai-compatible/gemini-3.8-flash", "runtime_sec": 92.953,
                  "tokens_in": 3464, "tokens_out": 109, "score": null, ...}
    harness-via-proxy: OK -- live Gemini wrote the file through the proxy

So the live path is proven: evaluator protocol → `serve.py` → `core/llm.py` →
local LiteLLM proxy → Google AI Studio → real Gemini tool call → file written.

## Current state of the key file

`~/.config/ple/litellm.env` (mode 600, outside the repo) holds:

    MODEL_PROXY_KEY=<random 48 hex>
    GEMINI_API_KEY=<set>
    LITELLM_MODEL_NAME=gemini-3.8-flash
    LITELLM_UPSTREAM_MODEL=gemini/gemini-3.1-flash-lite   <- temporary stand-in

`~/.config/ple/kit-local.env` holds the same `MODEL_PROXY_KEY` and
`JUDGE_MODEL=gemini-3.8-flash`. No secrets are in this repo.

**To restore parity once `gemini-3.8-flash` is serving again:** set
`LITELLM_UPSTREAM_MODEL=gemini/gemini-3.8-flash` in
`~/.config/ple/litellm.env` (choose a port that is free), then rerun
`~/.config/ple/test-litellm.sh`. Nothing in the repo changes.

## Failures that were NOT the proxy

- `503 UNAVAILABLE` — *"This model is currently experiencing high demand.
  Spikes in demand are usually temporary."* Reproduced with a bare `curl` to
  `generativelanguage.googleapis.com`, no proxy involved, for `gemini-3.8-flash`
  (repeatedly across ~90 min), `gemini-3.7-flash`, and intermittently
  `gemini-3.6-flash` / `gemini-3.5-flash`. This is Google-side capacity.
- `429 RESOURCE_EXHAUSTED` with `generate_content_free_tier_input_token_count,
  limit: 0, model: gemini-3.1-pro` — the free tier has no quota for
  `gemini-3.1-pro`; not a wiring problem.
- `429 … generate_content_free_tier_requests, limit: 5, model: gemini-3-flash` —
  free-tier 5 requests/minute ceiling; the 3-flash-preview harness run hit it
  after the initial calls succeeded.

## Failures that WERE in our local tooling, and the fixes

- `reply: null},` printed by the first version of `test-litellm.sh` — the sed
  parser matched `"content":null` (a thinking block) instead of
  `choices[0].message.content`. Replaced with `jq`.
- Truncated reply (`"content":"proxy"`, `finish_reason:"length"`) at
  `max_tokens:32`/`64` — Gemini 3.x spends most of a small budget in
  reasoning (`reasoning_tokens: 59` of `60`). `PLE_MAX_TOKENS` now defaults to
  1024.
- `curl: (28) Operation timed out after 120001 ms with 0 bytes received` on the
  first real-key call — LiteLLM retrying a 503-ing upstream twice; log showed
  `ServiceUnavailableError … status UNAVAILABLE`, no config defect.
- Proxy shutdown `asyncio.exceptions.CancelledError: Task cancelled, timeout
  graceful shutdown exceeded` after a timed-out request — harmless uvicorn
  shutdown noise.

## Verdict

- Your AI Studio key works: it authenticates, lists 75 models, and serves
  `gemini-3.1-flash-lite` and `gemini-3-flash-preview` reliably right now.
- The proxy wiring is correct: both the plain model name and the `-judge`
  alias route and return HTTP 200 with real content.
- The harness works end-to-end against live Gemini (`thread.txt = OPEN-1234`,
  5 calls, 93 s, `failure_tag: ok`).
- `gemini-3.8-flash` — the model named in `submission.yaml` — is the **only**
  blocker, and it is Google's 503, not ours. Retry before the 2027-01-05
  deadline; flip `LITELLM_UPSTREAM_MODEL` back to `gemini/gemini-3.8-flash`
  when it answers. In the meantime, `gemini-3.1-flash-lite` is the working
  stand-in for dev runs.

## Reproduce

    # proxy-level check (spins up its own proxy on 4010, tears it down)
    ~/.config/ple/test-litellm.sh

    # upstream-only check for one model (no proxy)
    set -a; . ~/.config/ple/litellm.env; set +a
    curl -sS "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent?key=$GEMINI_API_KEY" \
      -H 'Content-Type: application/json' \
      -d '{"contents":[{"parts":[{"text":"Reply with exactly: proxy ok"}]}],"generationConfig":{"maxOutputTokens":512}}'

    # harness e2e through the proxy (start the proxy on 4016 first)
    PROXY_BASE_URL=http://127.0.0.1:4016/v1 PROXY_MODEL=gemini-3.8-flash \
      PROXY_KEY="$MODEL_PROXY_KEY" .venv312/bin/python \
      ~/.hermes/cache/scratch/harness_via_proxy.py

Relevant files, all outside the repo and not committed:
`~/.config/ple/litellm.env`, `~/.config/ple/kit-local.env`,
`~/.config/ple/set-key.sh`, `~/.config/ple/test-litellm.sh`,
`~/.hermes/cache/scratch/harness_via_proxy.py`.
