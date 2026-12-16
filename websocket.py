#!/usr/bin/env python3
"""
WebSocket сервер для Meshtastic коллектора
Обеспечивает real-time уведомления для дашборда
Версия 2.5 - добавлены уведомления о логах
"""

import asyncio
import json
import threading
import time
import logging
import websockets
from typing import Any

import project_log

# Настройка логирования
logger = logging.getLogger("websocket")
logger.setLevel(logging.INFO)

# Глобальные переменные
ws_clients = set()
ws_lock = threading.Lock()
ws_loop = None
ws_server = None
ws_thread = None
ws_running = False
ws_ready = threading.Event()
WEBSOCKET_PORT = 8766
ENABLE_AUTH = False
API_KEY = None

# Таймауты и интервалы
PING_INTERVAL = 20
PING_TIMEOUT = 10
CLOSE_TIMEOUT = 5
BROADCAST_SEND_TIMEOUT = 5
MAX_MESSAGE_SIZE = 10 * 1024 * 1024  # 10 MB


def init_websocket(port=8766, enable_auth=False, api_key=None):
    """Инициализирует WebSocket модуль с настройками"""
    global WEBSOCKET_PORT, ENABLE_AUTH, API_KEY
    WEBSOCKET_PORT = port
    ENABLE_AUTH = enable_auth
    API_KEY = api_key
    print(f"🔌 WebSocket модуль инициализирован (порт: {WEBSOCKET_PORT}, аутентификация: {'вкл' if enable_auth else 'выкл'})")


async def broadcast_to_ws(message: dict):
    """Отправляет сообщение всем клиентам параллельно, с таймаутом на каждого."""
    if not ws_running:
        return

    with ws_lock:
        clients = list(ws_clients)

    if not clients:
        return

    try:
        message_json = json.dumps(message, ensure_ascii=False, default=str)
    except Exception as e:
        logger.error(f"Cannot serialize WebSocket message: {e}")
        return

    async def send_one(client):
        try:
            await asyncio.wait_for(client.send(message_json), timeout=BROADCAST_SEND_TIMEOUT)
            return True
        except asyncio.TimeoutError:
            logger.warning("WebSocket broadcast timeout, dropping stalled client")
            return False
        except websockets.exceptions.ConnectionClosed:
            return False
        except Exception as e:
            logger.error(f"Broadcast error: {e}")
            return True

    results = await asyncio.gather(
        *(send_one(client) for client in clients), return_exceptions=True
    )
    disconnected = {
        client for client, result in zip(clients, results) if result is not True
    }
    if disconnected:
        with ws_lock:
            ws_clients.difference_update(disconnected)


def _log_future_result(future):
    try:
        future.result()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"WebSocket notification failed: {e}")


def _schedule(coro, loop=None):
    """Планирует корутину в цикле WebSocket с контролем результата."""
    loop = loop or ws_loop
    if not ws_running or not loop or loop.is_closed():
        coro.close()
        return
    try:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        future.add_done_callback(_log_future_result)
    except RuntimeError as e:
        coro.close()
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        coro.close()
        logger.error(f"WebSocket notify error: {e}")


def notify_new_message(message_data: dict):
    """Уведомляет о новом сообщении"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'new_message',
                'data': message_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_node_update(node_data: dict):
    """Уведомляет об обновлении узла"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'node_update',
                'data': node_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_traceroute(trace_data: dict):
    """Уведомляет о новом traceroute"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'traceroute_update',
                'data': trace_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_chat_cleared(dest: str, deleted_messages: int):
    """Уведомляет об очистке чата"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'chat_cleared',
                'dest': dest,
                'deleted_messages': deleted_messages
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_stats_update(stats_data: dict):
    """Уведомляет об обновлении статистики"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'stats_update',
                'data': stats_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_node_deleted(node_id: str):
    """Уведомляет об удалении узла из локальной БД"""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'node_deleted',
                'node_id': node_id
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_message_status(status_data: dict):
    """
    Уведомляет об изменении статуса доставки сообщения (ACK)
    
    Args:
        status_data: Словарь с полями:
            - packet_id: ID пакета
            - status: статус доставки ('SENDING', 'DELIVERED', 'FAILED')
            - error: описание ошибки (если есть)
    """
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'message_status',
                'data': status_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_device_removal_complete(data: dict):
    """
    Уведомляет о завершении фонового удаления узлов с устройства
    
    Args:
        data: Словарь с полями:
            - task_id: ID задачи удаления
            - results: результаты удаления по каждому узлу
            - node_ids: список удалённых узлов
    """
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'device_removal_complete',
                'data': data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_channels_update(data: dict):
    """
    Уведомляет об обновлении списка каналов
    
    Args:
        data: Словарь с полями:
            - channels: список каналов
            - count: количество каналов
    """
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'channels_update',
                'data': data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_log(log_data: dict):
    """
    Уведомляет о новом сообщении в логе
    
    Args:
        log_data: Словарь с полями:
            - level: уровень лога (INFO, WARNING, ERROR, DEBUG)
            - message: текст сообщения
            - timestamp: время сообщения
    """
    project_log.remember(log_data)
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return
    
    try:
        _schedule(
            broadcast_to_ws({
                'type': 'log_message',
                'data': log_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


async def websocket_handler(websocket: Any, *_legacy_args):
    """
    Обработчик WebSocket-соединений.

    websockets >= 14 передаёт в handler только соединение; старые версии
    передавали вторым аргументом path. Принимаем оба варианта, чтобы сервер
    работал с любой версией библиотеки из requirements.txt.
    """
    client_address = None
    try:
        if hasattr(websocket, 'remote_address'):
            client_address = websocket.remote_address
        
        if ENABLE_AUTH and API_KEY:
            headers = getattr(websocket, 'request_headers', None) or {}
            auth_header = headers.get('Authorization', '')
            if not auth_header.startswith('Bearer ') or auth_header[7:] != API_KEY:
                await websocket.close(1008, 'Unauthorized')
                return
        
        with ws_lock:
            ws_clients.add(websocket)
        
        # Отдаём историю логов новому клиенту: после обновления страницы
        # панель не должна начинать с единственной строки «клиент подключён».
        try:
            history = project_log.recent(200)
            if history:
                await websocket.send(json.dumps({
                    'type': 'log_history',
                    'data': history,
                }, ensure_ascii=False))
        except Exception as e:
            logger.debug(f"Cannot send log history: {e}")
        
        print(f"🔌 WebSocket клиент подключен (всего: {get_clients_count()})")
        
        try:
            await asyncio.wait_for(
                _handle_messages(websocket),
                timeout=None
            )
        except asyncio.CancelledError:
            pass
        except websockets.exceptions.ConnectionClosed as e:
            if e.code != 1000:
                print(f"WebSocket клиент отключен: code={e.code}")
        except Exception as e:
            logger.error(f"WebSocket handler error: {e}")
            
    finally:
        with ws_lock:
            ws_clients.discard(websocket)
        print(f"🔌 WebSocket клиент отключен (всего: {len(ws_clients)})")


async def _handle_messages(websocket):
    """Обработка сообщений от клиента"""
    async for message in websocket:
        try:
            if len(message) > MAX_MESSAGE_SIZE:
                await websocket.send(json.dumps({
                    'type': 'error',
                    'message': 'Message too large'
                }))
                continue
            
            data = json.loads(message)
            
            if data.get('type') == 'ping':
                await websocket.send(json.dumps({'type': 'pong'}))
            elif data.get('type') == 'get_messages':
                # Можно добавить отправку истории
                pass
            elif data.get('type') == 'subscribe':
                event = data.get('event')
                if event:
                    # Сохраняем подписки клиента (можно расширить)
                    pass
                    
        except json.JSONDecodeError:
            await websocket.send(json.dumps({
                'type': 'error',
                'message': 'Invalid JSON'
            }))
        except Exception as e:
            logger.error(f"Message handling error: {e}")
            await websocket.send(json.dumps({
                'type': 'error',
                'message': 'Internal error'
            }))


async def start_websocket_server():
    """Запускает WebSocket сервер"""
    global ws_server, ws_running
    
    try:
        async with websockets.serve(
            websocket_handler,
            '0.0.0.0',
            WEBSOCKET_PORT,
            compression=None,
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
            close_timeout=CLOSE_TIMEOUT,
            max_size=MAX_MESSAGE_SIZE
        ) as server:
            ws_server = server
            ws_running = True
            ws_ready.set()
            
            print(f"🔌 WebSocket сервер запущен на порту {WEBSOCKET_PORT}")
            print(f"   ping_interval={PING_INTERVAL}с, ping_timeout={PING_TIMEOUT}с")
            print(f"   Поддерживаемые типы уведомлений: new_message, node_update, traceroute_update, "
                  f"chat_cleared, stats_update, node_deleted, message_status, device_removal_complete, channels_update, log_message")
            
            while ws_running:
                try:
                    await asyncio.sleep(1)
                except asyncio.CancelledError:
                    break
                    
    except asyncio.CancelledError:
        print("🔌 WebSocket сервер остановлен (CancelledError)")
    except Exception as e:
        print(f"❌ WebSocket сервер ошибка: {e}")
        logger.error(f"WebSocket server error: {e}", exc_info=True)
        ws_ready.set()
    finally:
        ws_running = False
        ws_server = None
        ws_ready.clear()


def notify_discovery_update(discovery_data: dict):
    """Уведомляет о статусе/прогрессе сканирования MESH."""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return

    try:
        _schedule(
            broadcast_to_ws({
                'type': 'discovery_update',
                'data': discovery_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def notify_display_frame(frame_data: dict):
    """Уведомляет о новом кадре зеркала экрана ноды."""
    if not ws_running or not ws_loop or ws_loop.is_closed():
        return

    try:
        _schedule(
            broadcast_to_ws({
                'type': 'display_frame',
                'data': frame_data
            }),
            ws_loop
        )
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            logger.error(f"WebSocket notify error: {e}")
    except Exception as e:
        logger.error(f"WebSocket notify error: {e}")


def run_websocket_server():
    """Запускает WebSocket сервер в отдельном потоке"""
    global ws_loop
    
    try:
        ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(ws_loop)
        
        ws_loop.run_until_complete(start_websocket_server())
        
    except RuntimeError as e:
        if "Event loop stopped" not in str(e):
            logger.error(f"WebSocket loop error: {e}")
    except Exception as e:
        logger.error(f"WebSocket server error: {e}", exc_info=True)
    finally:
        ws_loop = None


def start():
    """Запускает WebSocket сервер в фоновом потоке"""
    global ws_thread, ws_running
    
    if ws_thread and ws_thread.is_alive():
        print("WebSocket уже запущен")
        return ws_thread
    
    ws_running = False
    ws_ready.clear()
    
    ws_thread = threading.Thread(
        target=run_websocket_server,
        daemon=False,
        name="WebSocket-Thread"
    )
    ws_thread.start()
    
    if ws_ready.wait(timeout=5):
        if not ws_thread.is_alive() and not is_running():
            raise RuntimeError("Не удалось запустить WebSocket сервер")
        print("✅ WebSocket сервер успешно запущен")
    else:
        print("⚠️ WebSocket сервер запускается...")
    
    return ws_thread


def stop():
    """Останавливает WebSocket сервер"""
    global ws_running, ws_loop, ws_server, ws_thread
    
    print("🔌 Остановка WebSocket сервера...")
    ws_running = False
    
    with ws_lock:
        clients = list(ws_clients)
        
    for client in clients:
        try:
            if ws_loop and not ws_loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    client.close(1000, "Server shutdown"),
                    ws_loop
                )
        except Exception as e:
            logger.debug(f"Error closing client: {e}")
    
    time.sleep(0.5)
    
    if ws_server and ws_loop and not ws_loop.is_closed():
        try:
            ws_server.close()
            time.sleep(0.5)
        except Exception as e:
            logger.debug(f"Error closing server: {e}")
    
    if ws_loop and ws_loop.is_running() and not ws_loop.is_closed():
        try:
            ws_loop.call_soon_threadsafe(ws_loop.stop)
            time.sleep(1)
        except Exception as e:
            logger.debug(f"Error stopping loop: {e}")
    
    if ws_loop and not ws_loop.is_closed():
        try:
            ws_loop.close()
        except Exception as e:
            logger.debug(f"Error closing loop: {e}")
    
    with ws_lock:
        ws_clients.clear()
    
    ws_loop = None
    ws_server = None
    
    if ws_thread and ws_thread.is_alive():
        ws_thread.join(timeout=3)
        if ws_thread.is_alive():
            print("⚠️ WebSocket поток не завершился")
        else:
            print("✅ WebSocket поток завершен")
    
    print("✅ WebSocket сервер остановлен")
    ws_thread = None


def get_clients_count() -> int:
    """Возвращает количество подключенных клиентов"""
    with ws_lock:
        return len(ws_clients)


def is_running() -> bool:
    """Проверяет, запущен ли WebSocket сервер"""
    if not ws_running or ws_server is None:
        return False
    loop = ws_loop
    try:
        return loop is not None and not loop.is_closed()
    except RuntimeError:
        return False


def get_status() -> dict:
    """Возвращает статус WebSocket сервера"""
    return {
        'running': is_running(),
        'clients': get_clients_count(),
        'port': WEBSOCKET_PORT,
        'auth_enabled': ENABLE_AUTH
    }


def notify_message(message_data):
    """Алиас для notify_new_message (совместимость)"""
    notify_new_message(message_data)


if __name__ == '__main__':
    import signal
    import sys
    
    def signal_handler(sig, frame):
        print("\n⏹ Остановка...")
        stop()
        sys.exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    print("Запуск WebSocket сервера в тестовом режиме...")
    init_websocket(8766, False, None)
    start()
    
    try:
        while True:
            time.sleep(1)
            print(f"\rКлиентов: {get_clients_count()}", end="")
    except KeyboardInterrupt:
        print("\nОстановка...")
        stop()
