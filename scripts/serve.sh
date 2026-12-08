#!/usr/bin/env bash
# Start the Free-Ares web server with the cloud computer enabled.
#
# The cloud key is read from the environment and never written anywhere:
#
#   E2B_API_KEY=... ./scripts/serve.sh
#
# All Hands injects a registered secret into a command that names it, so the
# command above receives E2B_API_KEY without the value being typed or stored.
# Defaults: cloud backend e2b, port 12000, data dir ./data.
set -euo pipefail

backend="${FREEAGENT_CLOUD_BACKEND:-e2b}"

if [ "$backend" != "taskcloud" ] && [ -z "${E2B_API_KEY:-}" ]; then
    echo "E2B_API_KEY is not set." >&2
    echo "Start the server from a shell that has the secret exported;" >&2
    echo "without it the server runs with the cloud computer disabled." >&2
    exit 1
fi

export FREEAGENT_CLOUD_BACKEND="$backend"
export FREEAGENT_PORT="${FREEAGENT_PORT:-12000}"
export FREEAGENT_DATA_DIR="${FREEAGENT_DATA_DIR:-./data}"

exec python3 -m freeagent serve \
    --host "${FREEAGENT_HOST:-127.0.0.1}" \
    --port "$FREEAGENT_PORT" \
    --data-dir "$FREEAGENT_DATA_DIR"
