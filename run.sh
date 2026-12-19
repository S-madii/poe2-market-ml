#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
exec env PYTHONPATH="$DIR/src" "$DIR/.venv/bin/python" -m poe2_market_ml.main "$@"
