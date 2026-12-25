#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

export PYTHONPATH="${SCRIPT_DIR}/src${PYTHONPATH:+:$PYTHONPATH}"
export GITPULSE_HOST="${GITPULSE_HOST:-127.0.0.1}"
export GITPULSE_PORT="${GITPULSE_PORT:-8765}"

exec python3 -m gitpulse serve
