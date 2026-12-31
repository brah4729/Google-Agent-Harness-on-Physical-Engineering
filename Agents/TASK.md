# task.md — Remaining work for PLE submission

**Status as of:** 2026-12-30
**Deadline:** 2027-01-05 11:59 PM UTC (Kaggle Writeup + committed GitHub repo)

The pre-live-run hardening queue (Tasks 1–6) is **DONE** — see
`Agents/COMPLTED.MD`. Current code state and cross-check results are in
`Agents/INFO.md`; `Agents/PLE.md` is the authoritative workflow and
`Agents/AGENTS.md` holds the architecture/guardrails.

**Current state:** code, tests, docs cleanup, and local checks are green;
`submission.yaml` targets `google-cloud/gemma-4-26b` with all five symbolic
layers enabled and validates with the official kit. Final dev `artifacts/` and
the Kaggle writeup/figures are the remaining deliverables.

---

## Hard Constraints (Do Not Violate)

- **Do not edit `taskbridge.py`** (vendored verbatim from `google-research/ple`).
- **Keep `build_system()` static.** Mutable state belongs only in append-only
  `<harness_state>` tool-result blocks.
- **Never log task content** (file contents, raw bash commands, or MCP argument
  bodies). Log metadata only.
- **Never retry HTTP 400** (`BadRequestError`) in `core/llm.py`.
- **Never add heavy/plotting deps** (`matplotlib`, `pandas`, etc.) to
  `pyproject.toml` or `requirements.txt`.
- **Never commit `.env`, secrets, or hand-edited `artifacts/`.**
- **Never read or use graders/reference files or `artifacts/` at run time**
  (fair-play rules).

---

## Task 1: Choose the final sponsored model

### Changes
1. Pick the final `model_api` in `submission.yaml` from the Google-sponsored
   `google-cloud/<id>` roster and update the comment.
   - Current upstream `docs/models.md` / `kit/models.py` list **11** models
     (including `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen`);
     `Agents/PLE.md` and part of the Kaggle page still show **8**.
   - `gemini-3.8-flash` is in both lists but is the weakest leaderboard model.
     Among the 8-model list, `google-cloud/claude-opus-5-5` (0.483) or
     `google-cloud/gemini-4-argon` (0.406) are stronger safe choices; Gemini 4
     Neon/Carbon lead the leaderboard but are only in the 11-model docs.
2. Confirm the model id is accepted by the kit.

### Acceptance Criteria
- [x] `submission.yaml` `model_api` is the chosen `google-cloud/<id>`.
- [x] `uv run python -m kit validate ../Agent-Harness-on-Physical-Engineering-Googles`
      passes.
- [x] No `.env`, hardcoded keys, or `model_base_url` remain in the committed entry.

---

## Task 2: Generate committed dev-set `artifacts/`

### Changes
1. Obtain access to the selected model:
   - Sponsored path: local Vertex AI proxy via `kit/model_proxy/start.sh`
     (`VERTEXAI_PROJECT`, `MODEL_PROXY_URL`, `MODEL_PROXY_KEY`), or
   - Local permitted path: self-hosted/open-weight model through a throwaway
     `openai-compatible/<model>` entry; document the local model and judge in
     the writeup. The committed `submission.yaml` must still use the chosen
     `google-cloud/<id>` model.
   - **LiteLLM proxy option (local runs, pinned with Nix in this repo):**
     LiteLLM serves the declared sponsored model name over an OpenAI-compatible
     `/v1` endpoint while routing to an AI Studio / Vertex AI backend. The kit
     explicitly allows other LiteLLM proxies that serve the declared names for
     local runs.
     - Config lives in `flake.nix`, `flake.lock`, and `nix/`:
       - `nix/litellm.ai-studio.config.yaml` for `gemini/<model>` +
         `GEMINI_API_KEY`;
       - `nix/litellm.vertex.config.yaml` for `vertex_ai/<model>` +
         `VERTEXAI_PROJECT` / ADC credentials;
       - `nix/litellm-proxy.sh` reads the bare `model_name` from
         `submission.yaml` automatically;
       - secrets stay in git-ignored env files outside the repo, documented in
         `nix/README.md` (`nix/litellm.env.example`,
         `nix/kit-local.env.example`).
       See `nix/README.md` for full setup.
     - Start the proxy with Nix (config is in-repo, nixpkgs is pinned):
       ```bash
       set -a; . ~/.config/ple/litellm.env; set +a   # copy nix/litellm.env.example
       nix run .#litellm-proxy
       ```
       Then point `MODEL_PROXY_URL`/`MODEL_PROXY_KEY` at it in
       `kit-local.env` (copy `nix/kit-local.env.example`) and keep
       `submission.yaml` on the sponsored `google-cloud/<id>` model:
       ```bash
       uv run python -m kit check ../Agent-Harness-on-Physical-Engineering-Googles \
         --env-file ~/.config/ple/kit-local.env
       ```
     - The model name in `submission.yaml` (bare ID sent as `MODEL_NAME`) must
       match LiteLLM's `model_name`. The harness uses only OpenAI Chat
       Completions, so LiteLLM can translate to Gemini; verify streaming and
       tool calls work through it. Use a strong model (not LFM 1.7B) for
       artifacts.
     - Routing to AI Studio with a personal key is allowed for local dev but
       must be documented in the writeup (local model + judge setup); routing
       LiteLLM to your own Vertex AI project is closer to the official gateway.
     - On this NixOS host containers cannot reach host loopback (firewall
       allows only port 22): build the pinned image with
       `nix build .#litellm-proxy-image`, `docker load < result`, and run the
       container on `plebench-serve-egress`
       (`docker run --network plebench-serve-egress ...`), pointing
       `MODEL_PROXY_URL` at that container (see `nix/README.md`).
2. Smoke-test the chosen endpoint with `kit check` (model/smoke/mcp stages)
   before spending the full 29-task dev run.
3. Run the dev set on all 29 public tasks with the **final harness**:
   ```bash
   uv run python eval/run.py ../Agent-Harness-on-Physical-Engineering-Googles
   ```
   - Ensure all 29 task folders are present (missing tasks score 0).
   - Never create or edit `artifacts/` by hand.
   - If harness files change after the run, rerun the dev set so `manifest.json`
     matches the committed harness.
4. If the LLM judge setup fails, fix it and use `--regrade runs/<name>-<time>`
   instead of repeating trials.

### Acceptance Criteria
- [ ] Chosen model endpoint passes a `kit check` smoke/mcp test first.
- [ ] `artifacts/` exists with one folder per dev task, `files/`,
      `final_message.md`, and `artifacts/manifest.json` generated by
      `eval/run.py`.
- [ ] Deliverables are in the exact paths requested by each task.
- [ ] No task is missing, and no file exceeds 95 MiB; total `artifacts/` is
      ≤ 512 MiB and ≤ 10,000 files, with no symlinks or Git LFS.
- [ ] `manifest.json` harness digest matches the final committed harness.

---

## Task 3: Validate and commit the entry

### Changes
1. Run the official artifact and container checks from the `google-research/ple`
   workspace:
   ```bash
   uv run python -m kit artifacts ../Agent-Harness-on-Physical-Engineering-Googles
   uv run python -m kit check ../Agent-Harness-on-Physical-Engineering-Googles --cancel-test --rebuild
   ```
2. Fix any failing stage (submission.yaml, files, build, model, listen, smoke,
   mcp, cancel, artifacts) until the check reports `ready to submit`.
3. Commit harness code and `artifacts/` together:
   ```bash
   git add -A && git commit -m "PLE harness submission: harness and dev artifacts"
   ```
4. Ensure the working tree is clean and the commit is the one that will be
   referenced in the writeup. Optionally sync local `prod` with `origin/prod`;
   keep work on `staging` unless the submission branch is intentionally changed.

### Acceptance Criteria
- [ ] `kit artifacts` accepts the committed `artifacts/` and harness.
- [ ] Every `kit check` stage passes (`submission.yaml`, `files`, `build`,
      `model`, `listen`, `smoke`, `mcp`, `cancel`, `artifacts`).
- [ ] One commit contains the harness and the matching `artifacts/`; working
      tree is clean.
- [ ] Commit is pushed to the GitHub repository used for submission.

---

## Task 4: Kaggle Writeup and required figures

### Changes
1. Gather writeup evidence on the 29 dev tasks (document local model/judge if
   used):
   - baseline vs `+ Blackboard`, `+ Qualitative Gate`, `+ ATMS`,
     `+ Nogoods & CBR` ablation results;
   - cross-model comparison on at least two model families;
   - score-vs-cost / compute-budget scaling sweep;
   - explicit negative-results log.
   Use `scripts/collect_metrics.py` to roll up `TRACE_METRICS` from kit/eval
   logs.
2. Create the required artifacts:
   - **Figure 1:** architecture diagram;
   - **Figure 2:** score-vs-cost plot marking plateau and remaining headroom;
   - **Figure 3:** 29-task failure breakdown;
   - Media Gallery cover image.
3. Write the Kaggle Writeup (≤ 2,000 words) targeting the 5 Stage 1 criteria:
   Insight & Failure Analysis (25), Engineering Reasoning (25), Cross-Model
   Generalizability (15), Efficiency & Scaling (20), Clarity & Visuals (15).
   - Put the headline finding, GitHub repo URL, and full 40-character commit
     SHA (`git rev-parse HEAD`) at the top.
   - State which local model/judge produced dev scores if not the official
     judge.

### Acceptance Criteria
- [ ] All three required figures and the cover image are created.
- [ ] Writeup is ≤ 2,000 words and covers all 5 rubric criteria.
- [ ] Writeup includes repo URL and the exact 40-character commit SHA of the
      submitted commit, plus local model/judge disclosure if applicable.
- [ ] Negative results and at least one controlled ablation are documented.

---

## Task 5: Documentation cleanup (housekeeping)

### Changes
- Refresh stale docs identified in `Agents/INFO.md`:
  - `Agents/CONTEXT.md` header/status and `prod` branch state (`7db0a4e`);
  - `Agents/AGENTS.md` layout tree (`Agents/TASK.md`, all test files),
    mandatory gate (separate the real-model tests from the 5-suite gate), and
    `task.md` → `Agents/TASK.md`;
  - `README.md` layout (`core/extract.py`, `scripts/collect_metrics.py`,
    `tests/fake_model_server.py`, `tests/e2e_local_model.py`,
    `tests/e2e_pdf_read.py`).
- Remember: doc-only changes after the dev run are only a note, but changing
  anything other than `README`, `LICENSE`, or `CHANGELOG` requires rerunning
  the dev set and recommitting artifacts.

### Acceptance Criteria
- [x] Docs match the actual repository layout and current competition state.
- [ ] Any docs changed after the dev run do not invalidate
      `artifacts/manifest.json` (or the dev set has been rerun and committed
      again).

---

## Final Submission Checklist

- [ ] Final `submission.yaml` uses the chosen `google-cloud/<id>` model.
- [ ] `artifacts/` generated by `eval/run.py` from the final harness and
      committed in the same commit.
- [ ] `kit check` reports `ready to submit`; `kit artifacts` passes.
- [ ] Repo pushed (public, or `ple-submission` GitHub App installed and made
      public at competition close).
- [ ] Kaggle Writeup submitted with 3 figures, cover image, repo URL, and
      40-character commit SHA before 2027-01-05 11:59 PM UTC.
