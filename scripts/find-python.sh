#!/usr/bin/env bash
# Находит Python с зависимостями проекта. Сначала всегда смотрит venv проекта,
# затем (при наличии) окружение из MESH_PYTHON/VIRTUAL_ENV и системный python3.
# Никакого жёсткого HOME=/root или /root/*/venv.
set -uo pipefail

ROOT="${1:-$(cd "$(dirname "$0")/.." && pwd)}"

candidates=()
if [ -n "${MESH_PYTHON:-}" ]; then
    candidates+=("$MESH_PYTHON")
fi
# venv проекта важнее «случайно активированного» окружения из VIRTUAL_ENV.
candidates+=("$ROOT/venv/bin/python" "$ROOT/.venv/bin/python")
if [ -n "${VIRTUAL_ENV:-}" ]; then
    candidates+=("$VIRTUAL_ENV/bin/python")
fi
if command -v python3 >/dev/null 2>&1; then
    candidates+=("$(command -v python3)")
fi

has_deps() {
    "$1" - "$ROOT" <<'PY' >/dev/null 2>&1
import sys
root = sys.argv[1]
sys.path.insert(0, root + '/vendor')
import google.protobuf
import pubsub
import yaml
import requests
import serial
import websockets
import meshtastic
PY
}

seen=""
for candidate in "${candidates[@]}"; do
    [ -n "$candidate" ] || continue
    [ -x "$candidate" ] || continue
    case "$seen" in
        *"$candidate"*) continue ;;
    esac
    seen="$seen $candidate"
    if has_deps "$candidate"; then
        echo "$candidate"
        exit 0
    fi
done

echo "[find-python] ❌ Python с зависимостями не найден." >&2
echo "[find-python]    Запустите: bash $ROOT/scripts/install_deps.sh" >&2
echo "[find-python]    либо укажите MESH_PYTHON=/path/to/venv/bin/python" >&2
exit 1
