#!/usr/bin/env bash

set -eu

PLUGIN_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
VENV_DIR="$PLUGIN_DIR/.venv"
ENV_FILE="$PLUGIN_DIR/.env"

if [ -f "$ENV_FILE" ]; then
    set -a
    . "$ENV_FILE"
    set +a
fi

if [ ! -x "$VENV_DIR/bin/python" ]; then
    python3 -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install -r "$PLUGIN_DIR/requirements.txt"

export LITELLM_PROXY_URL="${LITELLM_PROXY_URL:-http://localhost:4000}"
: "${LITELLM_MASTER_KEY:?LITELLM_MASTER_KEY must be set in the environment or .env}"

exec "$VENV_DIR/bin/python" -m uvicorn app:app \
    --app-dir "$PLUGIN_DIR" \
    --host "${PLUGIN_HOST:-0.0.0.0}" \
    --port "${PLUGIN_PORT:-8090}"
