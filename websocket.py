#!/usr/bin/env python3
"""
WebSocket сервер для Meshtastic коллектора
Обеспечивает real-time уведомления для дашборда
"""

import asyncio
import json
import threading
import websockets
from websockets.server import WebSocketServerProtocol

# Глобальные переменные
ws_clients = set()
ws_lock = threading.Lock()
ws_loop = None
WEBSOCKET_PORT = 8766
ENABLE_AUTH = False
API_KEY = None

def init_websocket(port=8766, enable_auth=False, api_key=None):
    """Инициализирует WebSocket модуль с настройками"""
    global WEBSOCKET_PORT, ENABLE_AUTH, API_KEY
    WEBSOCKET_PORT = port
    ENABLE_AUTH = enable_auth
    API_KEY = api_key
    print(f"🔌 WebSocket модуль инициализирован (порт: {WEBSOCKET_PORT}, аутентификация: {'вкл' if enable_auth else 'выкл'})")

async def broadcast_to_ws(message: dict):
    """Отправляет сообщение всем подключенным WebSocket клиентам"""
    with ws_lock:
        clients = ws_clients.copy()
    
    if not clients:
        return
    
    message_json = json.dumps(message, ensure_ascii=False, default=str)
    disconnected = set()
    
    for client in clients:
        try:
            await client.send(message_json)
        except:
            disconnected.add(client)
    
    if disconnected:
        with ws_lock:
            ws_clients.difference_update(disconnected)

def notify_new_message(message_data: dict):
    """Уведомляет о новом сообщении"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'new_message',
                    'data': message_data
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

def notify_node_update(node_data: dict):
    """Уведомляет об обновлении узла"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'node_update',
                    'data': node_data
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

def notify_traceroute(trace_data: dict):
    """Уведомляет о новом traceroute"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'traceroute_update',
                    'data': trace_data
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

def notify_chat_cleared(dest: str, deleted_messages: int):
    """Уведомляет об очистке чата"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'chat_cleared',
                    'dest': dest,
                    'deleted_messages': deleted_messages
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

def notify_stats_update(stats_data: dict):
    """Уведомляет об обновлении статистики"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'stats_update',
                    'data': stats_data
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

def notify_node_deleted(node_id: str):
    """Уведомляет об удалении узла"""
    try:
        if ws_loop:
            asyncio.run_coroutine_threadsafe(
                broadcast_to_ws({
                    'type': 'node_deleted',
                    'node_id': node_id
                }),
                ws_loop
            )
    except Exception as e:
        print(f"WebSocket notify error: {e}")

async def websocket_handler(websocket: WebSocketServerProtocol, path: str):
    """Обработчик WebSocket соединений"""
    # Аутентификация
    if ENABLE_AUTH and API_KEY:
        auth_header = websocket.request_headers.get('Authorization', '')
        if not auth_header.startswith('Bearer ') or auth_header[7:] != API_KEY:
            await websocket.close(1008, 'Unauthorized')
            return
    
    with ws_lock:
        ws_clients.add(websocket)
    print(f"🔌 WebSocket клиент подключен (всего: {len(ws_clients)})")
    
    try:
        async for message in websocket:
            try:
                data = json.loads(message)
                # Обработка команд от клиента
                if data.get('type') == 'ping':
                    await websocket.send(json.dumps({'type': 'pong'}))
                elif data.get('type') == 'get_messages':
                    # Можно добавить отправку истории
                    pass
                elif data.get('type') == 'subscribe':
                    # Подписка на определенные события
                    event = data.get('event')
                    if event:
                        # Сохраняем подписки клиента (можно расширить)
                        pass
            except json.JSONDecodeError:
                await websocket.send(json.dumps({'type': 'error', 'message': 'Invalid JSON'}))
    except websockets.exceptions.ConnectionClosed:
        print(f"WebSocket клиент отключен")
    finally:
        with ws_lock:
            ws_clients.discard(websocket)
        print(f"🔌 WebSocket клиент отключен (всего: {len(ws_clients)})")

async def start_websocket_server():
    """Запускает WebSocket сервер"""
    async with websockets.serve(
        websocket_handler, 
        '0.0.0.0', 
        WEBSOCKET_PORT,
        compression=None,
        ping_interval=20,
        ping_timeout=10
    ):
        print(f"🔌 WebSocket сервер запущен на порту {WEBSOCKET_PORT} (ping_interval=20с, ping_timeout=10с)")
        await asyncio.Future()  # Бесконечное ожидание

def run_websocket_server():
    """Запускает WebSocket сервер в отдельном потоке"""
    global ws_loop
    ws_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(ws_loop)
    ws_loop.run_until_complete(start_websocket_server())

def start():
    """Запускает WebSocket сервер в фоновом потоке"""
    ws_thread = threading.Thread(target=run_websocket_server, daemon=True)
    ws_thread.start()
    return ws_thread

def stop():
    """Останавливает WebSocket сервер"""
    global ws_loop
    if ws_loop:
        ws_loop.call_soon_threadsafe(ws_loop.stop)
        ws_loop = None
    with ws_lock:
        ws_clients.clear()
    print("🔌 WebSocket сервер остановлен")

def get_clients_count() -> int:
    """Возвращает количество подключенных клиентов"""
    with ws_lock:
        return len(ws_clients)

def is_running() -> bool:
    """Проверяет, запущен ли WebSocket сервер"""
    return ws_loop is not None and ws_loop.is_running()
