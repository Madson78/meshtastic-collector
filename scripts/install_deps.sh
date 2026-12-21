#!/usr/bin/env bash
# Проверка и установка зависимостей проекта в локальное окружение.
#
#   ./scripts/install_deps.sh            # создать/обновить venv проекта
#   ./scripts/install_deps.sh --check    # только проверить без установки
#   ./scripts/install_deps.sh --force    # пересоздать venv с нуля
#   MESH_PYTHON=/path/to/python ./scripts/install_deps.sh
#
# Скрипт не использует окружение конкретного пользователя: venv создаётся
# рядом с проектом и находится стартовыми скриптами через find-python.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

MODE="install"
FORCE=0
BASE_PY="${MESH_PYTHON:-}"

for arg in "$@"; do
    case "$arg" in
        --check) MODE="check" ;;
        --force) FORCE=1 ;;
        --python=*) BASE_PY="${arg#*=}" ;;
        -h|--help)
            sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "[deps] Неизвестный параметр: $arg" >&2
            exit 1
            ;;
    esac
done

# Предпочитаем venv проекта; .venv поддерживается для совместимости.
VENV_DIR="$ROOT/venv"
if [ ! -e "$ROOT/venv" ] && [ -e "$ROOT/.venv" ]; then
    VENV_DIR="$ROOT/.venv"
fi
PYTHON="$VENV_DIR/bin/python"

check_deps() {
    "$PYTHON" - "$ROOT" <<'PY'
import sys

root = sys.argv[1]
sys.path.insert(0, root + '/vendor')

modules = (
    'google.protobuf',
    'pubsub',
    'yaml',
    'requests',
    'serial',
    'tabulate',
    'packaging',
    'bleak',
    'websockets',
    'meshtastic',
)
failed = []
for name in modules:
    try:
        __import__(name)
    except Exception as exc:
        failed.append(f'{name}: {type(exc).__name__}: {exc}')

if failed:
    print('[deps] ❌ Отсутствуют или не импортируются зависимости:', file=sys.stderr)
    for item in failed:
        print('  - ' + item, file=sys.stderr)
    sys.exit(1)

import websockets
print(f'[deps] ✅ Зависимости в порядке (Python {sys.version.split()[0]}, websockets {websockets.__version__})')
PY
}

if [ "$MODE" = "check" ]; then
    if [ ! -x "$PYTHON" ]; then
        echo "[deps] ❌ Нет venv проекта: $PYTHON" >&2
        echo "[deps]    Запустите: bash $ROOT/scripts/install_deps.sh" >&2
        exit 1
    fi
    check_deps
    exit 0
fi

if [ ! -x "$PYTHON" ] || [ "$FORCE" -eq 1 ]; then
    if [ -z "$BASE_PY" ]; then
        BASE_PY="$(command -v python3 || true)"
    fi
    if [ -z "$BASE_PY" ] || [ ! -x "$BASE_PY" ]; then
        echo "[deps] ❌ Не найден python3. Укажите MESH_PYTHON=/path/to/python" >&2
        exit 1
    fi
    if [ "$FORCE" -eq 1 ] && [ -e "$VENV_DIR" ]; then
        echo "[deps] 🗑️ Удаляем старое окружение: $VENV_DIR"
        rm -rf "$VENV_DIR"
    fi
    echo "[deps] 🐍 Создаём окружение: $VENV_DIR (базовый Python: $BASE_PY)"
    "$BASE_PY" -m venv "$VENV_DIR"
fi

echo "[deps] 📦 Устанавливаем зависимости из requirements.txt"
if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
    "$PYTHON" -m ensurepip --upgrade
fi
"$PYTHON" -m pip install --disable-pip-version-check -r "$ROOT/requirements.txt"

# meshtastic лежит в vendor/ и не имеет dist-info, поэтому обычный console_script
# у него отсутствует. Создаём тонкую обёртку в venv, чтобы CLI запускался
# короткой командой вместо python -c с подменой importlib.metadata.version.
CLI="$VENV_DIR/bin/meshtastic"
if [ ! -e "$CLI" ]; then
    cat > "$CLI" <<PY
#!$PYTHON
"""meshtastic CLI из vendor/ (создан scripts/install_deps.sh)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'vendor'))

import importlib.metadata as m
_orig = m.version
try:
    _version = (ROOT / 'vendor' / 'VERSION').read_text(encoding='utf-8').strip()
except Exception:
    _version = '2.7.11'
m.version = lambda name: _version if name == 'meshtastic' else _orig(name)

from meshtastic.__main__ import main
main()
PY
    chmod +x "$CLI"
    echo "[deps] 🛠️ Создан CLI: $CLI"
fi

check_deps
echo "[deps] Готово. Стартовые скрипты будут использовать $PYTHON"
