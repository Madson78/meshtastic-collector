#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

PY="$(bash scripts/find-python.sh)" || exit 1
echo "== Python: $PY =="
"$PY" -m py_compile *.py
find . -name '__pycache__' -type d -exec rm -rf {} +

echo "== API-тесты =="
"$PY" tests/test_api.py

echo "== Маршруты API =="
"$PY" tests/test_api_routes.py

echo "== Тесты бота =="
"$PY" tests/test_bot.py

echo "== Тесты БД =="
"$PY" tests/test_db_integrity.py

echo "== Тесты статики дашборда =="
"$PY" tests/test_dashboard_static.py

echo "== Тесты NodeUtils =="
"$PY" tests/test_node_utils.py

echo "== Тесты прошивок =="
"$PY" tests/test_firmware_store.py

echo "== Тесты протобафов 2.8 =="
"$PY" tests/test_protobuf_28.py

echo "== Тесты traceroute =="
"$PY" tests/test_traceroute.py

echo "== Тесты WebSocket =="
"$PY" tests/test_websocket.py
echo "== Тесты зеркала экрана =="
"$PY" tests/test_display_mirror.py
echo "== Тесты сканирования MESH =="
"$PY" tests/test_discovery.py
echo "== Тесты запроса NeighborInfo =="
"$PY" tests/test_neighbor_info_request.py
echo "== Тесты ACK/NAK (ROUTING_APP) =="
"$PY" tests/test_ack_routing.py
echo "== Тесты игнорирования служебных узлов =="
"$PY" tests/test_service_node_ignore.py
echo "== Тесты LoRaConfig =="
"$PY" tests/test_lora_config.py
echo "== Тесты настроек устройства =="
"$PY" tests/test_device_config.py
echo "== Тесты очистки статистики при удалении всех нод =="
"$PY" tests/test_clear_stats_on_delete.py
echo "== Тесты получения имён узлов =="
"$PY" tests/test_node_name_sync.py

echo "== Тесты last_seen узлов =="
"$PY" tests/test_node_last_seen.py

echo "== Тесты очереди отправки =="
"$PY" tests/test_send_queue.py

echo "== Тесты переподключения после сброса NodeDB =="
"$PY" tests/test_node_reconnect.py
echo "== Тесты TCP реконнекта =="
"$PY" tests/test_tcp_reconnect.py

echo "== Тесты локальных логов =="
"$PY" tests/test_project_log.py

echo "== Тесты формата времени в логах =="
"$PY" tests/test_log_timestamp.py

echo "== Тесты времени traceroute бота =="
"$PY" tests/test_bot_traceroute_time.py
echo "== Тесты исправлений v2.8.5 =="
"$PY" tests/test_v285_fixes.py
echo "== Тесты ретранслятора, MQTT и состояний traceroute =="
"$PY" tests/test_relay_mqtt.py

echo "== Frontend smoke =="
if command -v node >/dev/null 2>&1; then
    node tests/test_unread_tabs.js
    node tests/test_node_context_menu.js
    node tests/test_chat_scroll.js
    node tests/test_delete_all_dialog.js
    node tests/test_display_mirror_frontend.js
    node tests/test_discovery_frontend.js
    node tests/test_discovery_map_frontend.js
    node tests/smoke_frontend.js
else
    echo "node не найден — пропущено"
fi

echo "== Всё пройдено =="
