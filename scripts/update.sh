#!/usr/bin/env bash
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="/home/Mesh3_build"
RESTART=0

for arg in "$@"; do
    case "$arg" in
        --restart) RESTART=1 ;;
        --target=*) TARGET="${arg#*=}" ;;
        -h|--help)
            echo "Использование: $0 [TARGET] [--restart]"
            exit 0
            ;;
        -*)
            echo "Неизвестный параметр: $arg" >&2
            exit 1
            ;;
        *) TARGET="$arg" ;;
    esac
done

if [ ! -d "$TARGET" ]; then
    echo "❌ Каталог не найден: $TARGET" >&2
    exit 1
fi

TARGET="$(cd "$TARGET" && pwd)"
if [ "$SRC" = "$TARGET" ]; then
    echo "❌ Источник и цель совпадают: $SRC" >&2
    exit 1
fi

case "$TARGET" in
    "$SRC"/*)
        echo "❌ Цель не должна находиться внутри источника: $TARGET" >&2
        exit 1
        ;;
esac

STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$TARGET/backups"
BACKUP="$TARGET/backups/code_${STAMP}.tar.gz"

echo "💾 Бэкап: $BACKUP"
tar -C "$TARGET" \
    --exclude='./venv' --exclude='./.venv' --exclude='./backups' \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='*.db' \
    --exclude='./.api_key' --exclude='./logs' --exclude='./dist' \
    --exclude='./bot_state.json' --exclude='./bot_state.json.lock' \
    --exclude='./update_status.json' \
    -czf "$BACKUP" .

echo "📦 Обновление: $SRC → $TARGET"
tar -C "$SRC" \
    --exclude='./dist' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='*.db' --exclude='./.api_key' --exclude='./backups' \
    --exclude='./vendor/backups' --exclude='./logs' \
    --exclude='./collector.conf' --exclude='./bot_config.json' \
    --exclude='./updater_config.json' \
    --exclude='./bot_state.json' --exclude='./bot_state.json.lock' \
    --exclude='./update_status.json' \
    -cf - . | tar -C "$TARGET" -xf -

if [ ! -f "$TARGET/collector.conf" ] && [ -f "$SRC/collector.conf.example" ]; then
    cp "$SRC/collector.conf.example" "$TARGET/collector.conf"
    echo "📝 Создан collector.conf из примера"
fi
if [ ! -f "$TARGET/bot_config.json" ] && [ -f "$SRC/bot_config.json" ]; then
    cp "$SRC/bot_config.json" "$TARGET/bot_config.json"
fi
if [ ! -f "$TARGET/updater_config.json" ] && [ -f "$SRC/updater_config.json" ]; then
    cp "$SRC/updater_config.json" "$TARGET/updater_config.json"
fi

chmod +x "$TARGET/scripts/"*.sh 2>/dev/null || true

if [ -f "$TARGET/scripts/install_deps.sh" ]; then
    echo "📦 Проверка и обновление зависимостей в venv проекта"
    bash "$TARGET/scripts/install_deps.sh"
else
    echo "⚠️ В обновлении нет scripts/install_deps.sh — зависимости не проверялись" >&2
fi

echo "✅ Файлы обновлены"
if [ "$RESTART" -eq 1 ]; then
    echo "🔄 Перезапуск сервисов"
    systemctl restart meshtastic-collector meshtastic-dashboard
    sleep 1
    systemctl --no-pager --lines=0 status meshtastic-collector meshtastic-dashboard || true
fi
