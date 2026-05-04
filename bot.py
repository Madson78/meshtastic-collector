#!/usr/bin/env python3
"""
Bot module for Meshtastic collector
Автоответчик на команды в разных чатах:
- Broadcast (общий чат)
- Private channels (приватные каналы)
- Private messages (личные сообщения) - опционально
Управление через дашборд (вкл/выкл, настройка правил)
Версия 2.6 - полная синхронизация состояния с БД
"""

import json
import os
import sqlite3
import time
import threading
from urllib.request import urlopen, Request
from urllib.error import URLError
from datetime import datetime

# Конфигурация
BOT_CONFIG_FILE = "bot_config.json"
BOT_STATE_FILE = "bot_state.json"
DB_PATH = "mesh_data.db"
API_URL = "http://127.0.0.1:8765"

DEBUG = True

DEFAULT_BOT_CONFIG = {
    "enabled": True,
    "enabled_in_broadcast": True,
    "enabled_in_channels": True,
    "enabled_in_private": False,  # По умолчанию выключено
    "rules": {
        "ping": {
            "enabled": True,
            "response_template": "🏓 Pong! Я онлайн.\n\n📡 Traceroute к вам:\n{route_info}"
        },
        "Ping": {
            "enabled": True,
            "response_template": "🏓 Pong! Я онлайн.\n\n📡 Traceroute к вам:\n{route_info}"
        },
        "status": {
            "enabled": True,
            "response_template": "📊 Статус бота: активен\n🕐 Время работы: {uptime}\n📡 Версия: 3.18"
        },
        "help": {
            "enabled": True,
            "response_template": "🤖 Доступные команды:\n• ping/Ping - ответ с traceroute\n• status - статус бота\n• help - эта справка"
        }
    }
}

def debug_print(msg):
    if DEBUG:
        print(f"[BOT DEBUG] {msg}")

def load_bot_config():
    """Загружает конфигурацию бота из файла"""
    if os.path.exists(BOT_CONFIG_FILE):
        try:
            with open(BOT_CONFIG_FILE, 'r') as f:
                config = json.load(f)
                # Добавляем новые поля если их нет
                if "enabled_in_broadcast" not in config:
                    config["enabled_in_broadcast"] = True
                if "enabled_in_channels" not in config:
                    config["enabled_in_channels"] = True
                if "enabled_in_private" not in config:
                    config["enabled_in_private"] = False
                # Обновляем структуру правил
                for key, value in DEFAULT_BOT_CONFIG["rules"].items():
                    if key not in config.get("rules", {}):
                        config["rules"][key] = value
                return config
        except Exception as e:
            debug_print(f"Ошибка загрузки конфигурации: {e}")
            return DEFAULT_BOT_CONFIG.copy()
    return DEFAULT_BOT_CONFIG.copy()

def save_bot_config(config):
    """Сохраняет конфигурацию бота в файл"""
    try:
        with open(BOT_CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        debug_print("Конфигурация бота сохранена")
    except Exception as e:
        debug_print(f"Ошибка сохранения конфигурации: {e}")

def load_bot_state():
    """Загружает состояние бота (последние ID для разных типов чатов)"""
    if os.path.exists(BOT_STATE_FILE):
        try:
            with open(BOT_STATE_FILE, 'r') as f:
                state = json.load(f)
                # Миграция старого формата
                if "last_message_id" in state and "broadcast_last_id" not in state:
                    state = {
                        "broadcast_last_id": state["last_message_id"],
                        "channels": {},
                        "private": {}
                    }
                    save_bot_state(state)
                # Добавляем недостающие поля
                if "channels" not in state:
                    state["channels"] = {}
                if "private" not in state:
                    state["private"] = {}
                return state
        except:
            pass
    return {"broadcast_last_id": 0, "channels": {}, "private": {}}

def save_bot_state(state):
    """Сохраняет состояние бота"""
    try:
        with open(BOT_STATE_FILE, 'w') as f:
            json.dump(state, f, indent=2)
        debug_print("Состояние бота сохранено")
    except Exception as e:
        debug_print(f"Ошибка сохранения состояния: {e}")

def reset_bot_state(chat_type="broadcast", chat_id=None):
    """
    Сбрасывает состояние бота для конкретного чата
    
    chat_type: "broadcast", "channel", "private", "all"
    chat_id: для channel - номер канала, для private - ID узла
    """
    state = load_bot_state()
    
    if chat_type == "broadcast":
        state["broadcast_last_id"] = 0
        debug_print("Сброшено состояние Broadcast чата")
    elif chat_type == "channel" and chat_id is not None:
        state["channels"][str(chat_id)] = 0
        debug_print(f"Сброшено состояние канала #{chat_id}")
    elif chat_type == "private" and chat_id is not None:
        state["private"][chat_id] = 0
        debug_print(f"Сброшено состояние личного чата с {chat_id}")
    elif chat_type == "all":
        state = {"broadcast_last_id": 0, "channels": {}, "private": {}}
        debug_print("Сброшено состояние всех чатов")
    
    save_bot_state(state)
    return state

def full_sync_bot_state():
    """
    Полная синхронизация состояния бота с реальными данными в БД
    Сбрасывает last_id для чатов, где сообщений больше нет
    Возвращает True если были изменения
    """
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        state = load_bot_state()
        updated = False
        
        # Проверяем Broadcast чат
        if state.get("broadcast_last_id", 0) > 0:
            # Проверяем, есть ли сообщения в Broadcast
            count = cursor.execute("""
                SELECT COUNT(*) FROM messages 
                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
            """).fetchone()[0]
            
            if count == 0:
                state["broadcast_last_id"] = 0
                updated = True
                debug_print("🔄 Broadcast: сброшен last_id (нет сообщений)")
            else:
                # Проверяем, что last_id не больше максимального ID
                max_id = cursor.execute("""
                    SELECT MAX(id) FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                """).fetchone()[0]
                
                if max_id and state["broadcast_last_id"] > max_id:
                    state["broadcast_last_id"] = max_id
                    updated = True
                    debug_print(f"🔄 Broadcast: last_id скорректирован -> {max_id}")
        
        # Проверяем каналы
        channels_copy = list(state.get("channels", {}).items())
        for channel_id, last_id in channels_copy:
            channel_num = int(channel_id)
            # Проверяем, есть ли сообщения в канале
            count = cursor.execute("""
                SELECT COUNT(*) FROM messages WHERE channel = ?
            """, (channel_num,)).fetchone()[0]
            
            if count == 0:
                del state["channels"][channel_id]
                updated = True
                debug_print(f"🔄 Канал #{channel_num}: удален из состояния (нет сообщений)")
            else:
                # Проверяем, что last_id не больше максимального ID
                max_id = cursor.execute("""
                    SELECT MAX(id) FROM messages WHERE channel = ?
                """, (channel_num,)).fetchone()[0]
                
                if max_id and last_id > max_id:
                    state["channels"][channel_id] = max_id
                    updated = True
                    debug_print(f"🔄 Канал #{channel_num}: last_id скорректирован -> {max_id}")
        
        # Проверяем личные чаты
        private_copy = list(state.get("private", {}).items())
        for node_id, last_id in private_copy:
            if not node_id:
                continue
            # Проверяем, есть ли сообщения от этого узла
            count = cursor.execute("""
                SELECT COUNT(*) FROM messages 
                WHERE (from_id = ? OR to_id = ?)
                  AND (channel = 0 OR channel IS NULL)
                  AND outgoing = 0
            """, (node_id, node_id)).fetchone()[0]
            
            if count == 0:
                del state["private"][node_id]
                updated = True
                debug_print(f"🔄 Личный чат {node_id}: удален из состояния (нет сообщений)")
            else:
                # Проверяем, что last_id не больше максимального ID
                max_id = cursor.execute("""
                    SELECT MAX(id) FROM messages 
                    WHERE (from_id = ? OR to_id = ?)
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                """, (node_id, node_id)).fetchone()[0]
                
                if max_id and last_id > max_id:
                    state["private"][node_id] = max_id
                    updated = True
                    debug_print(f"🔄 Личный чат {node_id}: last_id скорректирован -> {max_id}")
        
        # Дополнительная проверка: удаляем дубликаты и некорректные записи
        # Очищаем None значения
        if None in state.get("private", {}):
            del state["private"][None]
            updated = True
        
        conn.close()
        
        if updated:
            save_bot_state(state)
            debug_print("✅ Полная синхронизация состояния бота выполнена")
        
        return updated
    except Exception as e:
        debug_print(f"Ошибка синхронизации состояния бота: {e}")
        import traceback
        traceback.print_exc()
        return False

def remove_node_from_bot_state(node_id):
    """
    Удаляет узел из состояния бота (при удалении узла из БД)
    Возвращает True если были изменения
    """
    try:
        state = load_bot_state()
        updated = False
        
        # Удаляем из private чатов
        if node_id in state.get("private", {}):
            del state["private"][node_id]
            updated = True
            debug_print(f"🗑️ Удален узел {node_id} из private чатов бота")
        
        if updated:
            save_bot_state(state)
            debug_print(f"✅ Состояние бота обновлено после удаления узла {node_id}")
        
        return updated
    except Exception as e:
        debug_print(f"Ошибка удаления узла из состояния бота: {e}")
        return False

def remove_nodes_from_bot_state(node_ids):
    """
    Удаляет несколько узлов из состояния бота
    Возвращает количество удаленных узлов из состояния
    """
    try:
        state = load_bot_state()
        updated = False
        removed_count = 0
        
        for node_id in node_ids:
            if node_id in state.get("private", {}):
                del state["private"][node_id]
                updated = True
                removed_count += 1
                debug_print(f"🗑️ Удален узел {node_id} из private чатов бота")
        
        if updated:
            save_bot_state(state)
            debug_print(f"✅ Состояние бота обновлено после удаления {removed_count} узлов")
        
        return removed_count
    except Exception as e:
        debug_print(f"Ошибка удаления узлов из состояния бота: {e}")
        return 0

def cleanup_bot_state():
    """
    Очищает состояние бота от несуществующих узлов
    Выполняет синхронизацию между bot_state.json и БД
    """
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        # Получаем список существующих узлов из БД
        existing_nodes = set()
        rows = cursor.execute("SELECT node_id FROM nodes WHERE node_id IS NOT NULL AND node_id != ''").fetchall()
        for row in rows:
            if row[0]:
                existing_nodes.add(row[0])
        
        # Загружаем состояние бота
        state = load_bot_state()
        updated = False
        
        # Удаляем несуществующие узлы из private чатов
        private_copy = list(state.get("private", {}).keys())
        for node_id in private_copy:
            if node_id not in existing_nodes:
                del state["private"][node_id]
                updated = True
                debug_print(f"🧹 Очистка: удален несуществующий узел {node_id} из состояния бота")
        
        if updated:
            save_bot_state(state)
            debug_print(f"✅ Состояние бота синхронизировано с БД")
        
        conn.close()
        return updated
    except Exception as e:
        debug_print(f"Ошибка очистки состояния бота: {e}")
        return False

def get_short_node_name(node_id):
    """Возвращает короткое имя узла"""
    if not node_id:
        return node_id
    try:
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute("SELECT short_name, long_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        conn.close()
        if row:
            if row[0]:
                return row[0]
            elif row[1]:
                return row[1][:8] if len(row[1]) > 8 else row[1]
        return node_id[-4:] if len(node_id) > 4 else node_id
    except Exception as e:
        debug_print(f"get_short_node_name error: {e}")
        return node_id[-4:] if len(node_id) > 4 else node_id

def wait_for_traceroute(node_id, timeout=30):
    """Ожидает появления traceroute от указанного узла."""
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            row = conn.execute("""
                SELECT route, ts, hops, from_id, to_id
                FROM traceroutes 
                WHERE (from_id=? OR to_id=?)
                  AND ts > datetime('now', ? || ' seconds')
                ORDER BY ts DESC LIMIT 1
            """, (node_id, node_id, f'-{timeout}')).fetchone()
            conn.close()
            
            if row:
                route_data = row['route']
                if isinstance(route_data, str):
                    try:
                        route_data = json.loads(route_data)
                    except:
                        pass
                
                if isinstance(route_data, dict):
                    if route_data.get('to') and len(route_data['to']) > 0:
                        return dict(row)
                    if route_data.get('from') and len(route_data['from']) > 0:
                        return dict(row)
                elif isinstance(route_data, list) and len(route_data) > 0:
                    return dict(row)
        except Exception as e:
            debug_print(f"wait_for_traceroute error: {e}")
        time.sleep(1)
    return None

def get_traceroute_info_from_row(row):
    """Форматирует информацию о traceroute из записи БД в читаемый текст."""
    if not row:
        return "❌ Данные traceroute не получены (таймаут 30 сек). Попробуйте отправить команду еще раз."
    
    try:
        route_data = row['route']
        if isinstance(route_data, str):
            route_data = json.loads(route_data)
        
        ts = row['ts']
        
        if isinstance(route_data, dict):
            route_to = route_data.get('to', [])
            if route_to:
                intermediate = route_to[1:-1] if len(route_to) > 2 else []
                if intermediate:
                    route_str = ' → '.join([get_short_node_name(node) for node in intermediate])
                    return f"📡 Маршрут через: {route_str}\n📊 Хопов: {len(intermediate)}\n🕐 Время: {ts}"
                else:
                    return f"📡 Прямое соединение\n📊 Хопов: 0\n🕐 Время: {ts}"
            
            route_from = route_data.get('from', [])
            if route_from:
                intermediate = route_from[1:-1] if len(route_from) > 2 else []
                if intermediate:
                    route_str = ' → '.join([get_short_node_name(node) for node in intermediate])
                    return f"📡 Маршрут обратно через: {route_str}\n📊 Хопов: {len(intermediate)}\n🕐 Время: {ts}"
                else:
                    return f"📡 Прямое соединение обратно\n📊 Хопов: 0\n🕐 Время: {ts}"
        
        elif isinstance(route_data, list) and len(route_data) > 0:
            intermediate = route_data[1:-1] if len(route_data) > 2 else []
            if intermediate:
                route_str = ' → '.join([get_short_node_name(node) for node in intermediate])
                return f"📡 Маршрут через: {route_str}\n📊 Хопов: {len(intermediate)}\n🕐 Время: {ts}"
            else:
                return f"📡 Прямое соединение\n📊 Хопов: 0\n🕐 Время: {ts}"
        
        return "📡 Маршрут найден"
    
    except Exception as e:
        debug_print(f"get_traceroute_info_from_row error: {e}")
        return "❌ Ошибка форматирования данных traceroute"

def send_private_message(to_id, text):
    """Отправляет приватное сообщение узлу"""
    try:
        if len(text) > 200:
            text = text[:190] + "..."
        
        req = Request(f"{API_URL}/send", 
                     data=json.dumps({'text': text, 'dest': to_id}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Сообщение отправлено {to_id}: {text[:50]}...")
        return True
    except Exception as e:
        debug_print(f"Ошибка отправки сообщения: {e}")
        return False

def send_channel_message(channel_num, text):
    """Отправляет сообщение в канал"""
    try:
        if len(text) > 200:
            text = text[:190] + "..."
        
        req = Request(f"{API_URL}/send", 
                     data=json.dumps({'text': text, 'dest': f"#{channel_num}"}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Сообщение отправлено в канал #{channel_num}: {text[:50]}...")
        return True
    except Exception as e:
        debug_print(f"Ошибка отправки в канал: {e}")
        return False

def request_traceroute(node_id):
    """Запрашивает traceroute к узлу"""
    try:
        req = Request(f"{API_URL}/traceroute",
                     data=json.dumps({'dest': node_id}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Traceroute запрошен для {node_id}")
        return True
    except Exception as e:
        debug_print(f"Ошибка запроса traceroute: {e}")
        return False

def get_bot_uptime():
    """Возвращает время работы бота в формате Xд Xч Xм"""
    try:
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute("""
            SELECT ts FROM messages 
            WHERE outgoing=1 AND (to_id='broadcast' OR to_id IS NULL)
            ORDER BY ts ASC LIMIT 1
        """).fetchone()
        conn.close()
        
        if row and row[0]:
            start = datetime.fromisoformat(row[0].replace(' ', 'T'))
            delta = datetime.now() - start
            days = delta.days
            hours = delta.seconds // 3600
            minutes = (delta.seconds % 3600) // 60
            
            if days > 0:
                return f"{days}д {hours}ч"
            elif hours > 0:
                return f"{hours}ч {minutes}м"
            else:
                return f"{minutes}м"
    except Exception as e:
        debug_print(f"get_bot_uptime error: {e}")
    return "неизвестно"

def process_message(msg):
    """
    Обрабатывает сообщение из любого чата (broadcast, channel, private)
    """
    try:
        bot_config = load_bot_config()
        if not bot_config.get('enabled', True):
            return None
        
        # Определяем тип чата
        channel = msg.get('channel', 0)
        to_id = msg.get('to_id', '')
        is_broadcast = (to_id in ('broadcast', '^all', '') or to_id is None) and channel == 0
        is_channel = channel > 0
        is_private = not is_broadcast and not is_channel
        
        # Проверяем включен ли бот для этого типа чата
        if is_broadcast and not bot_config.get('enabled_in_broadcast', True):
            debug_print("Бот выключен для Broadcast чата")
            return None
        if is_channel and not bot_config.get('enabled_in_channels', True):
            debug_print(f"Бот выключен для каналов (канал #{channel})")
            return None
        if is_private and not bot_config.get('enabled_in_private', False):
            debug_print(f"Бот выключен для личных сообщений (от {msg.get('from_id')})")
            return None
        
        text = msg.get('text', '').strip()
        from_id = msg.get('from_id', '')
        
        if not text or not from_id:
            return None
        
        # Игнорируем слишком длинные сообщения
        if len(text) > 50:
            debug_print(f"Сообщение слишком длинное для команды: {text[:50]}...")
            return None
        
        # Удаляем точку/восклицательный знак в конце
        clean_text = text.rstrip('.!?').strip()
        
        # Игнорируем сообщения с пробелами
        if ' ' in clean_text or len(clean_text.split()) > 1:
            debug_print(f"Игнорируем сообщение с несколькими словами: '{text}'")
            return None
        
        # Проверяем правила
        for rule_name, rule_data in bot_config.get('rules', {}).items():
            if not rule_data.get('enabled', True):
                continue
            
            if clean_text.lower() == rule_name.lower():
                chat_type_str = "Broadcast" if is_broadcast else f"канал #{channel}" if is_channel else "личное сообщение"
                debug_print(f"Сработало правило '{rule_name}' для {from_id} в {chat_type_str}")
                
                # Обработка ping с traceroute
                if rule_name.lower() in ('ping', 'ping'):
                    request_traceroute(from_id)
                    debug_print(f"Ожидаем данные traceroute от {from_id}...")
                    
                    traceroute_row = wait_for_traceroute(from_id, timeout=30)
                    
                    if traceroute_row:
                        traceroute_info = get_traceroute_info_from_row(traceroute_row)
                        debug_print(f"Получены данные traceroute для {from_id}")
                    else:
                        traceroute_info = "❌ Данные traceroute не получены (таймаут 30 сек). Попробуйте отправить команду еще раз."
                        debug_print(f"Таймаут ожидания traceroute для {from_id}")
                    
                    response = rule_data.get('response_template', '🏓 Pong!').format(route_info=traceroute_info)
                
                elif rule_name.lower() == 'status':
                    uptime = get_bot_uptime()
                    response = rule_data.get('response_template', '📊 Статус бота: активен').format(uptime=uptime)
                
                else:
                    response = rule_data.get('response_template', '🤖 Команда получена')
                
                if len(response) > 200:
                    response = response[:190] + "..."
                
                # Отправляем ответ в зависимости от типа чата
                if is_channel:
                    send_channel_message(channel, response)
                else:
                    send_private_message(from_id, response)
                
                debug_print(f"Отправлен ответ для {from_id} в {chat_type_str}")
                return response
        
        return None
    
    except Exception as e:
        debug_print(f"process_message error: {e}")
        return None

def bot_worker():
    """Фоновый поток бота, обрабатывающий новые сообщения из разных чатов"""
    state = load_bot_state()
    debug_print(f"Бот запущен. Состояние: broadcast={state.get('broadcast_last_id', 0)}, "
                f"channels={len(state.get('channels', {}))}, private={len(state.get('private', {}))}")
    
    # Периодическая очистка состояния от несуществующих узлов (раз в час)
    last_cleanup = time.time()
    cleanup_interval = 3600  # 1 час
    
    # Периодическая полная синхронизация (раз в сутки)
    last_full_sync = time.time()
    full_sync_interval = 86400  # 24 часа
    
    while True:
        try:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            
            # Периодическая очистка состояния
            current_time = time.time()
            if current_time - last_cleanup > cleanup_interval:
                cleanup_bot_state()
                last_cleanup = current_time
            
            # Периодическая полная синхронизация
            if current_time - last_full_sync > full_sync_interval:
                full_sync_bot_state()
                last_full_sync = current_time
                # Перезагружаем состояние после синхронизации
                state = load_bot_state()
            
            # Получаем НОВЫЕ сообщения из всех чатов
            # Для каждого типа чата используем свой last_id
            bot_config = load_bot_config()
            
            # 1. Broadcast сообщения
            if bot_config.get('enabled_in_broadcast', True):
                last_id = state.get("broadcast_last_id", 0)
                rows = conn.execute("""
                    SELECT id, from_id, to_id, text, ts, channel
                    FROM messages 
                    WHERE outgoing=0 
                      AND id > ?
                      AND (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                    ORDER BY id ASC
                """, (last_id,)).fetchall()
                
                max_id = last_id
                for row in rows:
                    msg = dict(row)
                    if msg.get('channel', 0) == 0:
                        process_message(msg)
                    if msg['id'] > max_id:
                        max_id = msg['id']
                
                if max_id > last_id:
                    state["broadcast_last_id"] = max_id
                    save_bot_state(state)
                    debug_print(f"Broadcast состояние обновлено: last_id={max_id}")
            
            # 2. Сообщения из каналов (если включено)
            if bot_config.get('enabled_in_channels', True):
                channel_rows = conn.execute("""
                    SELECT DISTINCT channel FROM messages 
                    WHERE outgoing=0 AND channel > 0
                """).fetchall()
                
                for channel_row in channel_rows:
                    channel_num = channel_row['channel']
                    last_id = state.get("channels", {}).get(str(channel_num), 0)
                    
                    rows = conn.execute("""
                        SELECT id, from_id, to_id, text, ts, channel
                        FROM messages 
                        WHERE outgoing=0 
                          AND id > ?
                          AND channel = ?
                        ORDER BY id ASC
                    """, (last_id, channel_num)).fetchall()
                    
                    max_id = last_id
                    for row in rows:
                        msg = dict(row)
                        process_message(msg)
                        if msg['id'] > max_id:
                            max_id = msg['id']
                    
                    if max_id > last_id:
                        if "channels" not in state:
                            state["channels"] = {}
                        state["channels"][str(channel_num)] = max_id
                        save_bot_state(state)
                        debug_print(f"Канал #{channel_num} состояние обновлено: last_id={max_id}")
            
            # 3. Личные сообщения (если включено)
            if bot_config.get('enabled_in_private', False):
                # Получаем уникальных отправителей личных сообщений
                private_senders = conn.execute("""
                    SELECT DISTINCT from_id FROM messages 
                    WHERE outgoing=0 
                      AND (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND from_id IS NOT NULL
                      AND from_id != ''
                """).fetchall()
                
                for sender_row in private_senders:
                    from_id = sender_row['from_id']
                    if not from_id:
                        continue
                    
                    last_id = state.get("private", {}).get(from_id, 0)
                    
                    rows = conn.execute("""
                        SELECT id, from_id, to_id, text, ts, channel
                        FROM messages 
                        WHERE outgoing=0 
                          AND id > ?
                          AND from_id = ?
                          AND (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                          AND (channel = 0 OR channel IS NULL)
                        ORDER BY id ASC
                    """, (last_id, from_id)).fetchall()
                    
                    max_id = last_id
                    for row in rows:
                        msg = dict(row)
                        process_message(msg)
                        if msg['id'] > max_id:
                            max_id = msg['id']
                    
                    if max_id > last_id:
                        if "private" not in state:
                            state["private"] = {}
                        state["private"][from_id] = max_id
                        save_bot_state(state)
                        debug_print(f"Личный чат с {from_id} состояние обновлено: last_id={max_id}")
            
            conn.close()
        
        except Exception as e:
            debug_print(f"Ошибка в цикле бота: {e}")
            import traceback
            traceback.print_exc()
        
        time.sleep(2)

def start_bot():
    """Запускает бота в фоновом потоке"""
    # Выполняем полную синхронизацию состояния при старте
    debug_print("🔄 Выполняем начальную синхронизацию состояния бота...")
    full_sync_bot_state()
    
    # Выполняем очистку от несуществующих узлов
    cleanup_bot_state()
    
    bot_thread = threading.Thread(target=bot_worker, daemon=True)
    bot_thread.start()
    debug_print("🤖 Бот запущен в фоновом потоке")
    return bot_thread

# API функции для дашборда
def toggle_bot(enabled):
    """Включает/выключает бота"""
    config = load_bot_config()
    config['enabled'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled': enabled}

def toggle_broadcast(enabled):
    """Включает/выключает бота в Broadcast чате"""
    config = load_bot_config()
    config['enabled_in_broadcast'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_broadcast': enabled}

def toggle_channels(enabled):
    """Включает/выключает бота в приватных каналах"""
    config = load_bot_config()
    config['enabled_in_channels'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_channels': enabled}

def toggle_private(enabled):
    """Включает/выключает бота в личных сообщениях"""
    config = load_bot_config()
    config['enabled_in_private'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_private': enabled}

def toggle_rule(rule_name, enabled):
    """Включает/выключает правило бота"""
    config = load_bot_config()
    if rule_name in config.get('rules', {}):
        config['rules'][rule_name]['enabled'] = enabled
        save_bot_config(config)
        return {'ok': True}
    return {'ok': False, 'error': 'rule not found'}

def get_bot_config():
    """Возвращает текущую конфигурацию бота"""
    config = load_bot_config()
    # Добавляем статистику по состояниям
    state = load_bot_state()
    config['state'] = {
        'broadcast_last_id': state.get('broadcast_last_id', 0),
        'channels_count': len(state.get('channels', {})),
        'private_count': len(state.get('private', {}))
    }
    return config

def reset_bot(chat_type="broadcast", chat_id=None):
    """API функция для сброса состояния бота"""
    return reset_bot_state(chat_type, chat_id)

def get_bot_state():
    """Возвращает текущее состояние бота"""
    return load_bot_state()

def sync_bot_state():
    """API функция для ручной синхронизации состояния бота"""
    return full_sync_bot_state()

if __name__ == '__main__':
    print("=" * 50)
    print("🤖 Meshtastic Bot Module v2.6")
    print("=" * 50)
    print("Функции:")
    print("  - full_sync_bot_state() - полная синхронизация с БД")
    print("  - remove_node_from_bot_state(node_id) - удалить узел из состояния")
    print("  - remove_nodes_from_bot_state(node_ids) - удалить несколько узлов")
    print("  - cleanup_bot_state() - очистка от несуществующих узлов")
    print("  - sync_bot_state() - ручная синхронизация")
    print("=" * 50)
    
    start_bot()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n⏹ Bot stopped")
