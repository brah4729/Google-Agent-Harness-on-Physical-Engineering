# Nix dev tooling: local LiteLLM proxy

A reproducible, pinned LiteLLM proxy for local dev runs of the PLE harness.
This is **dev-only tooling**: the competition build container is Debian, does not
run Nix, and `install` still installs only `requirements.txt`. Never commit real
API keys.

## What is pinned

- `flake.nix` + `flake.lock`: pinned nixpkgs, LiteLLM package (from nixpkgs),
  proxy wrapper, configs, and an optional Docker image for the NixOS/Docker
  firewall workaround. The current pin provides LiteLLM 1.108.0.
- `nix/litellm.ai-studio.config.yaml`: routes a Google AI Studio backend
  (`gemini/<model>`, key from `GEMINI_API_KEY`).
- `nix/litellm.vertex.config.yaml`: routes a Vertex AI backend
  (`vertex_ai/<model>`, project/location from env, ADC credentials).
- `nix/litellm-proxy.sh`: wrapper used by `nix run .#litellm-proxy`.
- Config uses `model_name: os.environ/LITELLM_MODEL_NAME`, which defaults to the
  bare id parsed from `submission.yaml`'s `model_api` (e.g.
  `google-cloud/gemini-3.8-flash` → `gemini-3.8-flash`), so the proxy name and
  committed entry stay in sync.

Secrets and environment-specific values live outside the repo (`.env`, `nix/*.env`
are git-ignored; `nix/*.env.example` are examples only).

## Quick start (normal Linux/macOS host)

1. Copy the examples outside the repo and fill them in:

   ```bash
   mkdir -p ~/.config/ple
   cp nix/litellm.env.example ~/.config/ple/litellm.env
   cp nix/kit-local.env.example ~/.config/ple/kit-local.env
   chmod 600 ~/.config/ple/*.env
   ```

   Set `MODEL_PROXY_KEY` to the same random value in both files
   (`openssl rand -hex 24`), set `GEMINI_API_KEY` (AI Studio) or the Vertex
   variables, and set `LITELLM_UPSTREAM_MODEL` to a strong model (e.g.
   `gemini/gemini-3.8-flash` for exact-name parity, or
   `vertex_ai/gemini-3.1-pro-preview`). Do not use LFM 1.7B for artifacts.

   For a `MODEL_PROXY_URL` judge, `eval/run.py` asks the proxy for
   `<JUDGE_MODEL>-judge`. Set `JUDGE_MODEL` in `kit-local.env` to the same bare
   id as `LITELLM_MODEL_NAME` (e.g. `gemini-3.8-flash`); the wrapper renders
   `router_settings.model_group_alias` for it, so the judge reaches the same
   deployment. Without it the judge defaults to `claude-opus-5-5-judge`, which
   this single-deployment proxy does not serve.

2. Start the proxy (one terminal):

   ```bash
   set -a; . ~/.config/ple/litellm.env; set +a
   nix run .#litellm-proxy
   ```

   Or enter the dev shell with `nix develop` (provides `litellm-proxy`/LiteLLM,
   uv, Python, Docker client, jq, curl, openssl) and run `litellm-proxy`.

3. Smoke-test and then run the dev set from the `google-research/ple` checkout:

   ```bash
   uv run python -m kit check ../Agent-Harness-on-Physical-Engineering-Googles \
     --env-file ~/.config/ple/kit-local.env
   uv run python eval/run.py ../Agent-Harness-on-Physical-Engineering-Googles \
     --env-file ~/.config/ple/kit-local.env
   ```

The entry stays on its sponsored `google-cloud/<id>` `model_api`; the kit only
sees the local proxy configured by `MODEL_PROXY_URL`/`MODEL_PROXY_KEY`.

## Docker image (NixOS / container firewall workaround)

On hosts where serve containers cannot reach host loopback (this NixOS box
allows only port 22), build and run the proxy in a container on the same Docker
network as the kit's egress proxy:

```bash
nix build .#litellm-proxy-image
docker load < result
docker run -d --name ple-litellm --network plebench-serve-egress \
  -e MODEL_PROXY_KEY -e GEMINI_API_KEY -e LITELLM_UPSTREAM_MODEL \
  -e LITELLM_MODEL_NAME -p 127.0.0.1:4000:4000 \
  ple-litellm-proxy:local
```

Point `MODEL_PROXY_URL` at a container-reachable address (e.g.
`http://ple-litellm:4000`, or the container IP) in `kit-local.env`, not
`127.0.0.1`. For Vertex AI, also mount ADC credentials and pass
`-e GOOGLE_APPLICATION_CREDENTIALS=/path/in/container -v ...:ro`.

## Caveats

- The official competition entry is still evaluated against the sponsored
  `google-cloud/<id>` gateway. A local proxy validates the harness and produces
  local dev artifacts; document the local model and judge in the Kaggle writeup
  if the artifacts were generated with a personal/AI Studio/Vertex key.
- AI Studio simulation parity is partial: the nix configs do not load the kit's
  `effort_default` / `judge_fallback` callbacks (the kit pins LiteLLM 1.90.0;
  this flake pins 1.108.0, whose 3-argument
  `_map_reasoning_effort_to_thinking_level` breaks the kit's 2-argument
  `gemini_level`). Requests therefore get the provider's default reasoning
  effort rather than the evaluation server's "highest", and the `-judge` alias
  does not lower effort. Set `REASONING_EFFORT=high` in the harness env if you
  want explicit effort. Also only ids LiteLLM 1.108 knows work upstream:
  `gemini-3.8-flash` and `gemini-3.1-pro-preview` are in its price map;
  `gemini-4-carbon` / `gemini-4-neon` / `gemini-4-hydrogen` are not.
- Never commit `.env` files, `~/.config/ple/*`, or credentials; `flake.nix` and
  the YAML configs contain only `os.environ/...` references.
- Flake outputs cover `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`, and
  `aarch64-darwin`; the Docker image output is exposed on Linux only.
