#!/usr/bin/env bash
# Launch the local-dev LiteLLM proxy for the PLE harness.
#
# Required environment:
#   MODEL_PROXY_KEY          local secret shared with the kit
#                            (openssl rand -hex 24)
#   LITELLM_UPSTREAM_MODEL   e.g. gemini/<ai-studio-model> or
#                            vertex_ai/<vertex-model>
#   GEMINI_API_KEY           for gemini/* (AI Studio) backends
#   VERTEXAI_PROJECT         for vertex_ai/* backends (plus ADC credentials)
# Optional:
#   LITELLM_MODEL_NAME       defaults to the bare id parsed from submission.yaml
#   LITELLM_PORT             default 4000
#   LITELLM_HOST             default 0.0.0.0
#   LITELLM_CONFIG           override the generated config path
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${LITELLM_CONFIG_DIR:-$SCRIPT_DIR}"
SUBMISSION_YAML="${PLE_SUBMISSION_YAML:-$SCRIPT_DIR/../submission.yaml}"

: "${MODEL_PROXY_KEY:?set MODEL_PROXY_KEY to a random local secret}"
: "${LITELLM_UPSTREAM_MODEL:?set LITELLM_UPSTREAM_MODEL (gemini/<model> or vertex_ai/<model>)}"

if [ -z "${LITELLM_MODEL_NAME:-}" ] && [ -r "$SUBMISSION_YAML" ]; then
  LITELLM_MODEL_NAME="$(
    sed -n 's/^[[:space:]]*model_api:[[:space:]]*google-cloud\/\([^[:space:]#]*\).*/\1/p' \
      "$SUBMISSION_YAML" | head -n 1
  )"
fi
: "${LITELLM_MODEL_NAME:?could not determine LITELLM_MODEL_NAME from submission.yaml; set it explicitly}"

case "$LITELLM_UPSTREAM_MODEL" in
  vertex_ai/*)
    : "${VERTEXAI_PROJECT:?set VERTEXAI_PROJECT for vertex_ai/* backends}"
    export VERTEXAI_PROJECT
    export VERTEXAI_LOCATION="${VERTEXAI_LOCATION:-global}"
    DEFAULT_CONFIG="$CONFIG_DIR/litellm.vertex.config.yaml"
    ;;
  *)
    : "${GEMINI_API_KEY:?set GEMINI_API_KEY for AI Studio gemini/* backends}"
    export GEMINI_API_KEY
    DEFAULT_CONFIG="$CONFIG_DIR/litellm.ai-studio.config.yaml"
    ;;
esac

export LITELLM_MODEL_NAME LITELLM_UPSTREAM_MODEL
export LITELLM_MASTER_KEY="${LITELLM_MASTER_KEY:-$MODEL_PROXY_KEY}"
export LITELLM_SALT_KEY="${LITELLM_SALT_KEY:-$MODEL_PROXY_KEY}"
LITELLM_CONFIG="${LITELLM_CONFIG:-$DEFAULT_CONFIG}"

if [ ! -r "$LITELLM_CONFIG" ]; then
  echo "litellm-proxy: config not readable: $LITELLM_CONFIG" >&2
  exit 1
fi

# LiteLLM expands `os.environ/...` in model_list but not inside
# router_settings, so the judge alias (`<model>-judge`, requested by
# eval/run.py for a MODEL_PROXY_URL judge) is shipped as @MODEL_NAME@ and
# rendered here for this run's model name.
if grep -q '@MODEL_NAME@' "$LITELLM_CONFIG"; then
  RENDER_DIR="${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}"
  mkdir -p "$RENDER_DIR"
  RENDERED_CONFIG="$RENDER_DIR/ple-litellm-${LITELLM_PORT:-4000}.yaml"
  (umask 077 && sed "s|@MODEL_NAME@|$LITELLM_MODEL_NAME|g" \
    "$LITELLM_CONFIG" > "$RENDERED_CONFIG")
  LITELLM_CONFIG="$RENDERED_CONFIG"
fi

echo "litellm-proxy: model=$LITELLM_MODEL_NAME upstream=$LITELLM_UPSTREAM_MODEL host=${LITELLM_HOST:-0.0.0.0} port=${LITELLM_PORT:-4000}" >&2
exec litellm --config "$LITELLM_CONFIG" --host "${LITELLM_HOST:-0.0.0.0}" --port "${LITELLM_PORT:-4000}"
