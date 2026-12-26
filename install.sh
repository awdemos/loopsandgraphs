#!/usr/bin/env bash
# Install the Loops and Graphs agent skill from a local checkout.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/tools/lg.py" install "$@"
