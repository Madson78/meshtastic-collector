#!/usr/bin/env python3
"""
Bot module for Meshtastic collector
Автоответчик на команды ping/Ping в broadcast чате
Управление через дашборд (вкл/выкл, настройка правил)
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
                # Обновляем структуру при необходимости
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
    """Загружает состояние бота (последний обработанный ID сообщения)"""
    if os.path.exists(BOT_STATE_FILE):
        try:
            with open(BOT_STATE_FILE, 'r') as f:
                return json.load(f)
        except:
            return {"last_message_id": 0}
    return {"last_message_id": 0}

def save_bot_state(state):
    """Сохраняет состояние бота"""
    try:
        with open(BOT_STATE_FILE, 'w') as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        debug_print(f"Ошибка сохранения состояния: {e}")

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
    """
    Ожидает появления traceroute от указанного узла.
    Возвращает запись из БД или None.
    """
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
                
                # Проверяем, что есть маршрут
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
    """
    Форматирует информацию о traceroute из записи БД в читаемый текст.
    """
    if not row:
        return "❌ Данные traceroute не получены (таймаут 30 сек). Попробуйте отправить команду еще раз."
    
    try:
        route_data = row['route']
        if isinstance(route_data, str):
            route_data = json.loads(route_data)
        
        ts = row['ts']
        
        if isinstance(route_data, dict):
            # Новый формат с to/from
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
            # Старый формат - список узлов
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
    Обрабатывает сообщение из broadcast чата.
    Возвращает ответ или None.
    """
    try:
        bot_config = load_bot_config()
        if not bot_config.get('enabled', True):
            return None
        
        # Проверяем, что это broadcast сообщение
        to_id = msg.get('to_id', '')
        is_broadcast = to_id in ('broadcast', '^all', '') or to_id is None
        if not is_broadcast:
            return None
        
        text = msg.get('text', '').strip()
        from_id = msg.get('from_id', '')
        
        if not text or not from_id:
            return None
        
        # Игнорируем слишком длинные сообщения (вероятно, не команда)
        if len(text) > 50:
            debug_print(f"Сообщение слишком длинное для команды: {text[:50]}...")
            return None
        
        # Удаляем точку/восклицательный знак в конце
        clean_text = text.rstrip('.!?').strip()
        
        # Игнорируем сообщения с пробелами (не одиночная команда)
        if ' ' in clean_text or len(clean_text.split()) > 1:
            debug_print(f"Игнорируем сообщение с несколькими словами: '{text}'")
            return None
        
        # Проверяем правила
        for rule_name, rule_data in bot_config.get('rules', {}).items():
            if not rule_data.get('enabled', True):
                continue
            
            if clean_text.lower() == rule_name.lower():
                debug_print(f"Сработало правило '{rule_name}' для {from_id}")
                
                # Обработка ping с traceroute
                if rule_name.lower() in ('ping', 'ping'):
                    # Запрашиваем traceroute
                    request_traceroute(from_id)
                    debug_print(f"Ожидаем данные traceroute от {from_id}...")
                    
                    # Ждем ответ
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
                
                # Обрезаем длинные ответы
                if len(response) > 200:
                    response = response[:190] + "..."
                
                # Отправляем ответ
                send_private_message(from_id, response)
                debug_print(f"Отправлен ответ для {from_id}")
                return response
        
        return None
    
    except Exception as e:
        debug_print(f"process_message error: {e}")
        return None

def bot_worker():
    """Фоновый поток бота, обрабатывающий новые сообщения"""
    state = load_bot_state()
    last_message_id = state.get("last_message_id", 0)
    debug_print(f"Бот запущен, last_message_id = {last_message_id}")
    
    while True:
        try:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            
            # Получаем новые broadcast сообщения
            rows = conn.execute("""
                SELECT id, from_id, to_id, text, ts
                FROM messages 
                WHERE outgoing=0 
                  AND id > ?
                  AND (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                ORDER BY id ASC
            """, (last_message_id,)).fetchall()
            
            max_id = last_message_id
            for row in rows:
                msg = dict(row)
                process_message(msg)
                if msg['id'] > max_id:
                    max_id = msg['id']
            
            if max_id > last_message_id:
                last_message_id = max_id
                save_bot_state({"last_message_id": last_message_id})
                debug_print(f"Состояние сохранено, last_message_id = {last_message_id}")
            
            conn.close()
        
        except Exception as e:
            debug_print(f"Ошибка в цикле бота: {e}")
        
        time.sleep(2)

def start_bot():
    """Запускает бота в фоновом потоке"""
    bot_thread = threading.Thread(target=bot_worker, daemon=True)
    bot_thread.start()
    debug_print("Бот запущен в фоновом потоке")
    return bot_thread

# API функции для дашборда (через HTTP запросы)
def toggle_bot(enabled):
    """Включает/выключает бота"""
    config = load_bot_config()
    config['enabled'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled': enabled}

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
    return load_bot_config()

if __name__ == '__main__':
    # Тестовый запуск
    print("Bot module test")
    start_bot()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nBot stopped")
