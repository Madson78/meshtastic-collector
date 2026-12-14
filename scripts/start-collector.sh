#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PY="$(bash "$ROOT/scripts/find-python.sh" "$ROOT")" || exit 1
echo "[start] Python: $PY ($("$PY" -V 2>&1))" >&2
export PYTHONUNBUFFERED=1
exec "$PY" -u collector.py
