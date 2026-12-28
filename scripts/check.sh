#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BIN="$ROOT/venv/bin"
"$BIN/ruff" check .
"$BIN/pyright"
"$BIN/python" -m pytest
