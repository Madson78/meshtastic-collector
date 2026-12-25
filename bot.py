#!/usr/bin/env python3
"""
Bot module for Meshtastic collector
Автоответчик на команды в разных чатах:
- Broadcast (общий чат)
- Private channels (приватные каналы)
- Private messages (личные сообщения) - опционально
Управление через дашборд (вкл/выкл, настройка правил)
Версия 2.7 - улучшенный graceful shutdown и обработка ошибок
"""

import json
import os
import sqlite3
import time
import threading
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List, Tuple
import copy
from bot_state_lock import bot_state_lock, atomic_write_json
import app_config

# Конфигурация (абсолютные пути от каталога модуля)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOT_CONFIG_FILE = os.path.join(BASE_DIR, "bot_config.json")
BOT_STATE_FILE = os.path.join(BASE_DIR, "bot_state.json")
DB_PATH = app_config.get_db_path()
API_URL = "http://127.0.0.1:8765"
WEATHER_CACHE_DIR = os.path.join(BASE_DIR, "weather")
WEATHER_CACHE_FILE = os.path.join(WEATHER_CACHE_DIR, "sochi.json")
WEATHER_CACHE_TTL = 70 * 60  # 1 час 10 минут
WEATHER_CITY = "Sochi,RU"
WEATHER_CITY_LABEL = "Сочи"

DEBUG = True
MAX_RETRIES = 3
RETRY_DELAY = 1
BOT_WORKER_INTERVAL = 2  # секунды
MAX_CONFIG_SIZE = 1024 * 1024  # 1 MB


def format_timestamp(value) -> str:
    """Приводит ISO/DB-время к понятному виду «чч.мм.сс дд.мм.гггг»."""
    if not value:
        return ''
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace(' ', 'T')).strftime('%H.%M.%S %d.%m.%Y')
    except ValueError:
        return text


def truncate_message_utf8(text: str, max_bytes: int = 200) -> str:
    """Обрезает текст по границе UTF-8, чтобы прошивка не резала сообщение.

    Лимит Meshtastic считается в байтах, а не в символах: кириллица и
    эмодзи занимают 2-4 байта.
    """
    text = text or ''
    data = text.encode('utf-8')
    if len(data) <= max_bytes:
        return text
    ellipsis = '…'
    budget = max(0, max_bytes - len(ellipsis.encode('utf-8')))
    return data[:budget].decode('utf-8', 'ignore') + ellipsis


def _hard_split_utf8(text: str, max_bytes: int) -> List[str]:
    """Разбивает одну строку на куски, не ломая UTF-8 и ничего не теряя."""
    data = (text or '').encode('utf-8')
    parts: List[str] = []
    while data:
        cut = min(max_bytes, len(data))
        while cut > 0:
            try:
                piece = data[:cut].decode('utf-8')
                break
            except UnicodeDecodeError:
                cut -= 1
        if cut <= 0:
            piece = data[:max_bytes].decode('utf-8', 'ignore')
            cut = len(piece.encode('utf-8'))
        if not piece:
            break
        parts.append(piece)
        data = data[cut:]
    return parts


def split_message_utf8(text: str, max_bytes: int = 200) -> List[str]:
    """Делит ответ бота на сообщения <= max_bytes без потери данных.

    Сначала режем по строкам, затем по разделителям маршрута « → ».
    Так все узлы traceroute остаются видимыми даже если ответ не помещается
    в один пакет Meshtastic (лимит 200 байт UTF-8).
    """
    max_bytes = max(1, int(max_bytes))
    text = text or ''
    if len(text.encode('utf-8')) <= max_bytes:
        return [text] if text else []

    result: List[str] = []
    current = ''
    for line in text.split('\n'):
        candidate = line if not current else current + '\n' + line
        if len(candidate.encode('utf-8')) <= max_bytes:
            current = candidate
            continue
        if current:
            result.append(current)
            current = ''
        if len(line.encode('utf-8')) <= max_bytes:
            current = line
            continue

        buf = ''
        for token in line.split(' → '):
            piece = token if not buf else ' → ' + token
            if len((buf + piece).encode('utf-8')) <= max_bytes:
                buf += piece
                continue
            if buf:
                result.append(buf)
                buf = ''
            if len(token.encode('utf-8')) <= max_bytes:
                buf = token
            else:
                result.extend(_hard_split_utf8(token, max_bytes))
                buf = ''
        if buf:
            current = buf
    if current:
        result.append(current)
    return [part for part in result if part]


def _load_weather_cache() -> Optional[Dict[str, Any]]:
    try:
        if not os.path.exists(WEATHER_CACHE_FILE):
            return None
        with open(WEATHER_CACHE_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        return data
    except Exception as e:
        debug_print(f"weather cache read error: {e}")
        return None


def _save_weather_cache(payload: Dict[str, Any]) -> None:
    try:
        os.makedirs(WEATHER_CACHE_DIR, exist_ok=True)
        tmp = WEATHER_CACHE_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, WEATHER_CACHE_FILE)
    except Exception as e:
        debug_print(f"weather cache write error: {e}")


def _weather_code_desc(code: Any) -> str:
    try:
        code = int(code)
    except Exception:
        return 'нет данных'
    mapping = {
        0: 'ясно',
        1: 'преим. ясно',
        2: 'переменная облачность',
        3: 'пасмурно',
        45: 'туман',
        48: 'изморозь',
        51: 'морось слабая',
        53: 'морось',
        55: 'морось сильная',
        56: 'ледяная морось',
        57: 'ледяная морось',
        61: 'дождь слабый',
        63: 'дождь',
        65: 'дождь сильный',
        66: 'ледяной дождь',
        67: 'ледяной дождь',
        71: 'снег слабый',
        73: 'снег',
        75: 'снег сильный',
        77: 'снежная крупа',
        80: 'ливень слабый',
        81: 'ливень',
        82: 'ливень сильный',
        85: 'снегопад',
        86: 'сильный снегопад',
        95: 'гроза',
        96: 'гроза с градом',
        99: 'гроза с градом',
    }
    return mapping.get(code, f'код {code}')


def _format_weather_message(payload: Dict[str, Any], cached: bool = False) -> str:
    current = payload.get('current') or {}
    temp = current.get('temperature_2m')
    feels = current.get('apparent_temperature')
    hum = current.get('relative_humidity_2m')
    wind_speed = current.get('wind_speed_10m')
    desc = _weather_code_desc(current.get('weather_code'))
    fetched_at = payload.get('_fetched_at') or ''
    ts = ''
    if fetched_at:
        try:
            ts = datetime.fromtimestamp(float(fetched_at)).strftime('%H.%M')
        except Exception:
            ts = ''
    parts = [f"🌤 Погода {WEATHER_CITY_LABEL}"]
    if temp is not None:
        line = f"Температура {round(float(temp))}°C"
        if feels is not None:
            line += f", ощ. {round(float(feels))}°C"
        parts.append(line)
    if desc:
        parts.append(str(desc)[:40])
    tail = []
    if hum is not None:
        tail.append(f"Влажность {int(hum)}%")
    if wind_speed is not None:
        tail.append(f"ветер {round(float(wind_speed))} м/с")
    if tail:
        parts.append(", ".join(tail))
    if ts:
        parts.append(("кэш " if cached else "обн. ") + ts)
    return truncate_message_utf8("\n".join(parts), 200)


def get_weather_sochi() -> str:
    """Погода для Сочи с кэшем в weather/ (обновление раз в 70 минут)."""
    cache = _load_weather_cache() or {}
    now_ts = time.time()
    fetched_at = float(cache.get('_fetched_at') or 0)
    if cache and fetched_at and (now_ts - fetched_at) < WEATHER_CACHE_TTL:
        return _format_weather_message(cache, cached=True)

    try:
        from urllib.parse import urlencode
        params = urlencode({
            'latitude': '43.5992',
            'longitude': '39.7257',
            'current': 'temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m',
            'timezone': 'Europe/Moscow',
            'wind_speed_unit': 'ms',
        })
        url = f"https://api.open-meteo.com/v1/forecast?{params}"
        req = Request(url, headers={'User-Agent': 'Mesh3-Bot/1.0'})
        with urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode('utf-8') or '{}')
        if not isinstance(payload, dict) or not isinstance(payload.get('current'), dict):
            raise ValueError(f"bad response: {str(payload)[:120]}")
        payload['_fetched_at'] = now_ts
        _save_weather_cache(payload)
        return _format_weather_message(payload, cached=False)
    except Exception as e:
        debug_print(f"weather fetch error: {e}")
        if cache:
            msg = _format_weather_message(cache, cached=True)
            return truncate_message_utf8(msg + "\n(нет обновления)", 200)
        return "🌤 Погода Сочи: ошибка получения данных"

DEFAULT_BOT_CONFIG = {
    "enabled": True,
    "enabled_in_broadcast": True,
    "enabled_in_channels": True,
    "enabled_in_private": False,
    "rules": {
        "ping": {
            "enabled": True,
            "reply_in_broadcast": True,
            "reply_in_channels": False,
            "reply_in_private": False,
            "response_template": "🏓 Pong! Я онлайн. 🕐 Время: {time}\n{route_info}"
        },
        "status": {
            "enabled": True,
            "reply_in_broadcast": True,
            "reply_in_channels": False,
            "reply_in_private": False,
            "response_template": "📊 Статус бота: активен\n🕐 Время работы: {uptime}\n📡 Версия: 3.18"
        },
        "help": {
            "enabled": True,
            "reply_in_broadcast": True,
            "reply_in_channels": False,
            "reply_in_private": False,
            "response_template": "🤖 Доступные команды (регистр не важен):\n• ping - ответ с traceroute\n• status - статус бота\n• погода - погода в Сочи\n• help - эта справка"
        },
        "погода": {
            "enabled": True,
            "reply_in_broadcast": True,
            "reply_in_channels": True,
            "reply_in_private": True,
            "response_template": "{weather}"
        }
    }
}

RULE_REPLY_DEFAULTS = {
    "reply_in_broadcast": True,
    "reply_in_channels": True,
    "reply_in_private": True,
}

REPLY_TARGET_FIELDS = {
    "broadcast": "reply_in_broadcast",
    "channels": "reply_in_channels",
    "private": "reply_in_private",
}


# Глобальные флаги
_bot_running = True
_bot_thread: Optional[threading.Thread] = None
_state_reload_requested = threading.Event()


def debug_print(msg: str):
    """Отладочный вывод"""
    if DEBUG:
        print(f"[BOT DEBUG] {msg}")


def is_db_available() -> bool:
    """Проверяет, доступна ли база данных"""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=1.0)
        conn.execute("SELECT 1")
        conn.close()
        return True
    except Exception as e:
        debug_print(f"БД недоступна: {e}")
        return False


def _normalize_rules(rules: Any) -> Dict[str, Any]:
    """Приводит правила к единому виду: без дублей по регистру и с флагами чатов."""
    normalized: Dict[str, Any] = {}
    canonical_names: Dict[str, str] = {}
    if not isinstance(rules, dict):
        return normalized

    for raw_name, raw_data in rules.items():
        name = str(raw_name).strip()
        if not name:
            continue
        data = copy.deepcopy(raw_data) if isinstance(raw_data, dict) else {}
        data["enabled"] = True
        for field, default in RULE_REPLY_DEFAULTS.items():
            data.setdefault(field, default)

        canonical = name.casefold()
        if canonical not in canonical_names:
            canonical_names[canonical] = name
            normalized[name] = data
            continue

        existing = normalized[canonical_names[canonical]]
        if data.get("enabled", True):
            existing["enabled"] = True
        for field in RULE_REPLY_DEFAULTS:
            if data.get(field, True):
                existing[field] = True
        if not existing.get("response_template") and data.get("response_template"):
            existing["response_template"] = data["response_template"]

    return normalized


def _normalize_bot_config(config: Dict[str, Any]) -> Dict[str, Any]:
    config.setdefault("enabled", True)
    config.setdefault("enabled_in_broadcast", True)
    config.setdefault("enabled_in_channels", True)
    config.setdefault("enabled_in_private", False)
    rules = _normalize_rules(config.get("rules", {}))
    for key, value in DEFAULT_BOT_CONFIG["rules"].items():
        if key.casefold() not in {name.casefold() for name in rules}:
            rules[key] = copy.deepcopy(value)
    config["rules"] = rules
    return config


def load_bot_config() -> Dict[str, Any]:
    """Загружает конфигурацию бота из файла"""
    if os.path.exists(BOT_CONFIG_FILE):
        if os.path.getsize(BOT_CONFIG_FILE) > MAX_CONFIG_SIZE:
            debug_print(f"Файл конфигурации слишком большой, используем значения по умолчанию")
            return _normalize_bot_config(copy.deepcopy(DEFAULT_BOT_CONFIG))
        
        try:
            with open(BOT_CONFIG_FILE, 'r') as f:
                config = json.load(f)
                if not isinstance(config, dict):
                    raise ValueError("config must be an object")
                return _normalize_bot_config(config)
        except json.JSONDecodeError as e:
            debug_print(f"Ошибка парсинга конфигурации: {e}")
            return _normalize_bot_config(copy.deepcopy(DEFAULT_BOT_CONFIG))
        except Exception as e:
            debug_print(f"Ошибка загрузки конфигурации: {e}")
            return _normalize_bot_config(copy.deepcopy(DEFAULT_BOT_CONFIG))
    return _normalize_bot_config(copy.deepcopy(DEFAULT_BOT_CONFIG))


def save_bot_config(config: Dict[str, Any]):
    """Сохраняет конфигурацию бота в файл"""
    try:
        with bot_state_lock(BOT_CONFIG_FILE):
            atomic_write_json(BOT_CONFIG_FILE, config)
        debug_print("Конфигурация бота сохранена")
    except Exception as e:
        debug_print(f"Ошибка сохранения конфигурации: {e}")


def _clamp_bot_state_to_db(state: Dict[str, Any]) -> Dict[str, Any]:
    """Не даёт офсетам из старого bot_state.json опережать реальные ID в БД."""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        try:
            max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
        finally:
            conn.close()
        state["broadcast_last_id"] = min(int(state.get("broadcast_last_id", 0)), max_id)
        for group in ("channels", "private"):
            values = state.get(group) or {}
            state[group] = {
                key: min(int(value), max_id)
                for key, value in values.items()
            }
    except Exception as e:
        debug_print(f"Не удалось сверить офсеты бота с БД: {e}")
    return state


def load_bot_state() -> Dict[str, Any]:
    """Загружает состояние бота (последние ID для разных типов чатов)"""
    if os.path.exists(BOT_STATE_FILE):
        try:
            with open(BOT_STATE_FILE, 'r') as f:
                state = json.load(f)
                if "last_message_id" in state and "broadcast_last_id" not in state:
                    state = {
                        "broadcast_last_id": state["last_message_id"],
                        "channels": {},
                        "private": {}
                    }
                    save_bot_state(state)
                if "channels" not in state:
                    state["channels"] = {}
                if "private" not in state:
                    state["private"] = {}
                return _clamp_bot_state_to_db(state)
        except json.JSONDecodeError:
            debug_print("Ошибка парсинга состояния бота, создаем новое")
        except Exception as e:
            debug_print(f"Ошибка загрузки состояния: {e}")
    return {"broadcast_last_id": 0, "channels": {}, "private": {}}


def save_bot_offset(chat_type: str, key: str, value: int):
    """Обновляет один офсет, не перезаписывая чужие изменения состояния."""
    with bot_state_lock(BOT_STATE_FILE):
        try:
            with open(BOT_STATE_FILE, 'r') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {"broadcast_last_id": 0, "channels": {}, "private": {}}
        state.setdefault('channels', {})
        state.setdefault('private', {})
        if chat_type == 'broadcast':
            state['broadcast_last_id'] = value
        else:
            state.setdefault(chat_type, {})[key] = value
        atomic_write_json(BOT_STATE_FILE, state)


def save_bot_state(state: Dict[str, Any]):
    """Сохраняет состояние бота"""
    try:
        with bot_state_lock(BOT_STATE_FILE):
            atomic_write_json(BOT_STATE_FILE, state)
        debug_print("Состояние бота сохранено")
    except Exception as e:
        debug_print(f"Ошибка сохранения состояния: {e}")


def reset_bot_state(chat_type: str = "broadcast", chat_id: Optional[str] = None) -> Dict[str, Any]:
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
    _state_reload_requested.set()
    return state


def full_sync_bot_state() -> bool:
    """
    Полная синхронизация состояния бота с реальными данными в БД
    Сбрасывает last_id для чатов, где сообщений больше нет
    Возвращает True если были изменения
    """
    if not is_db_available():
        debug_print("БД недоступна, пропускаем синхронизацию")
        return False
    
    for attempt in range(MAX_RETRIES):
        try:
            conn = sqlite3.connect(DB_PATH, timeout=10.0)
            cursor = conn.cursor()
            state = load_bot_state()
            updated = False
            
            if state.get("broadcast_last_id", 0) > 0:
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
                    max_id = cursor.execute("""
                        SELECT MAX(id) FROM messages 
                        WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                          AND (channel = 0 OR channel IS NULL)
                    """).fetchone()[0]
                    
                    if max_id and state["broadcast_last_id"] > max_id:
                        state["broadcast_last_id"] = max_id
                        updated = True
                        debug_print(f"🔄 Broadcast: last_id скорректирован -> {max_id}")
            
            channels_copy = list(state.get("channels", {}).items())
            for channel_id, last_id in channels_copy:
                channel_num = int(channel_id)
                count = cursor.execute("""
                    SELECT COUNT(*) FROM messages WHERE channel = ?
                """, (channel_num,)).fetchone()[0]
                
                if count == 0:
                    del state["channels"][channel_id]
                    updated = True
                    debug_print(f"🔄 Канал #{channel_num}: удален из состояния (нет сообщений)")
                else:
                    max_id = cursor.execute("""
                        SELECT MAX(id) FROM messages WHERE channel = ?
                    """, (channel_num,)).fetchone()[0]
                    
                    if max_id and last_id > max_id:
                        state["channels"][channel_id] = max_id
                        updated = True
                        debug_print(f"🔄 Канал #{channel_num}: last_id скорректирован -> {max_id}")
            
            private_copy = list(state.get("private", {}).items())
            for node_id, last_id in private_copy:
                if not node_id:
                    continue
                    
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
            
            if None in state.get("private", {}):
                del state["private"][None]
                updated = True
            
            conn.close()
            
            if updated:
                save_bot_state(state)
                debug_print("✅ Полная синхронизация состояния бота выполнена")
            
            return updated
            
        except sqlite3.OperationalError as e:
            debug_print(f"Ошибка БД при синхронизации (попытка {attempt + 1}/{MAX_RETRIES}): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
            else:
                return False
        except Exception as e:
            debug_print(f"Ошибка синхронизации состояния бота: {e}")
            if DEBUG:
                import traceback
                traceback.print_exc()
            return False
    
    return False


def remove_node_from_bot_state(node_id: str) -> bool:
    """Удаляет узел из состояния бота"""
    try:
        state = load_bot_state()
        updated = False
        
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


def remove_nodes_from_bot_state(node_ids: List[str]) -> int:
    """Удаляет несколько узлов из состояния бота"""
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


def cleanup_bot_state() -> bool:
    """Очищает состояние бота от несуществующих узлов"""
    if not is_db_available():
        debug_print("БД недоступна, пропускаем очистку")
        return False
    
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        cursor = conn.cursor()
        
        existing_nodes = set()
        rows = cursor.execute("SELECT node_id FROM nodes WHERE node_id IS NOT NULL AND node_id != ''").fetchall()
        for row in rows:
            if row[0]:
                existing_nodes.add(row[0])
        
        state = load_bot_state()
        updated = False
        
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


def get_short_node_name(node_id: str) -> str:
    """Возвращает короткое имя узла"""
    if not node_id:
        return node_id
    
    if not is_db_available():
        return node_id[-4:] if len(node_id) > 4 else node_id
    
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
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


def wait_for_traceroute(node_id: str, timeout: int = 90) -> Optional[Dict[str, Any]]:
    """Ожидает появления traceroute от указанного узла."""
    start_time = time.time()
    # ts в БД локальный (datetime.now()), а datetime('now') в SQLite — UTC.
    # Сравниваем с локальным cutoff, иначе старые записи выглядят «свежими».
    cutoff = (datetime.now() - timedelta(seconds=timeout)).isoformat(timespec='seconds')
    
    while time.time() - start_time < timeout:
        if not _bot_running:
            return None
        
        try:
            if not is_db_available():
                time.sleep(1)
                continue
            
            conn = sqlite3.connect(DB_PATH, timeout=5.0)
            conn.row_factory = sqlite3.Row
            row = conn.execute("""
                SELECT route, ts, hops, from_id, to_id
                FROM traceroutes 
                WHERE (from_id=? OR to_id=?)
                  AND success=1
                  AND ts > ?
                ORDER BY ts DESC LIMIT 1
            """, (node_id, node_id, cutoff)).fetchone()
            conn.close()
            
            if row:
                route_data = row['route']
                if isinstance(route_data, str):
                    try:
                        route_data = json.loads(route_data)
                    except Exception:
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


def _format_traceroute_leg(route) -> tuple:
    """Возвращает (текст маршрута, число промежуточных хопов).

    Показываем все промежуточные узлы. Если ответ не помещается в один
    пакет Meshtastic, send-ветка разобьёт его на несколько сообщений.
    """
    if not route:
        return 'нет данных', 0
    intermediate = route[1:-1] if len(route) > 2 else []
    if not intermediate:
        return 'прямо', 0
    names = [get_short_node_name(node)[:6] for node in intermediate]
    return '→'.join(names), len(intermediate)


def get_traceroute_info_from_row(row: Optional[Dict[str, Any]]) -> str:
    """Форматирует traceroute компактно (влезает в 1 сообщение Meshtastic)."""
    if not row:
        return "❌ Нет traceroute (таймаут 90с)"

    try:
        route_data = row['route']
        if isinstance(route_data, str):
            try:
                route_data = json.loads(route_data)
            except Exception:
                pass

        if isinstance(route_data, dict):
            route_to = route_data.get('to') or []
            route_from = route_data.get('from') or []
        elif isinstance(route_data, list) and len(route_data) > 0:
            route_to = route_data
            route_from = list(reversed(route_data))
        else:
            return "📡 Маршрут найден"

        to_text, to_hops = _format_traceroute_leg(route_to)
        from_text, from_hops = _format_traceroute_leg(route_from)
        if from_text == '?':
            from_text = 'нет данных'
        if to_text == '?':
            to_text = 'нет данных'
        return f"📡 ДО({to_hops}):{to_text}\n📡 ОТ({from_hops}):{from_text}"

    except Exception as e:
        debug_print(f"get_traceroute_info_from_row error: {e}")
        return "❌ Ошибка traceroute"


def send_broadcast_message(text: str) -> bool:
    """Отправляет сообщение в общий чат (Broadcast)"""
    try:
        text = truncate_message_utf8(text, 200)
        
        req = Request(f"{API_URL}/send", 
                     data=json.dumps({'text': text, 'dest': 'broadcast'}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Сообщение отправлено в Broadcast: {text[:50]}...")
        return True
    except URLError as e:
        debug_print(f"Ошибка отправки в Broadcast (сеть): {e}")
        return False
    except Exception as e:
        debug_print(f"Ошибка отправки в Broadcast: {e}")
        return False


def send_private_message(to_id: str, text: str) -> bool:
    """Отправляет приватное сообщение узлу"""
    try:
        text = truncate_message_utf8(text, 200)
        
        req = Request(f"{API_URL}/send", 
                     data=json.dumps({'text': text, 'dest': to_id}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Сообщение отправлено {to_id}: {text[:50]}...")
        return True
    except URLError as e:
        debug_print(f"Ошибка отправки сообщения (сеть): {e}")
        return False
    except Exception as e:
        debug_print(f"Ошибка отправки сообщения: {e}")
        return False


def send_channel_message(channel_num: int, text: str) -> bool:
    """Отправляет сообщение в канал"""
    try:
        text = truncate_message_utf8(text, 200)
        
        req = Request(f"{API_URL}/send", 
                     data=json.dumps({'text': text, 'dest': f"#{channel_num}"}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=30)
        debug_print(f"Сообщение отправлено в канал #{channel_num}: {text[:50]}...")
        return True
    except URLError as e:
        debug_print(f"Ошибка отправки в канал (сеть): {e}")
        return False
    except Exception as e:
        debug_print(f"Ошибка отправки в канал: {e}")
        return False


def request_traceroute(node_id: str):
    """Запрашивает traceroute к узлу. Возвращает (ok, retry_after_seconds)."""
    try:
        req = Request(f"{API_URL}/traceroute",
                     data=json.dumps({'dest': node_id}).encode(),
                     method='POST')
        req.add_header('Content-Type', 'application/json')
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read() or b'{}')
        if not data.get('ok'):
            retry_after = int(data.get('retry_after') or 0)
            debug_print(f"Traceroute к {node_id} отклонён, повторить через {retry_after} с")
            return False, retry_after
        debug_print(f"Traceroute запрошен для {node_id}")
        return True, 0
    except HTTPError as e:
        retry_after = 0
        try:
            data = json.loads(e.read() or b'{}')
            retry_after = int(data.get('retry_after') or 0)
        except Exception:
            pass
        debug_print(f"Traceroute к {node_id} отклонён (HTTP {e.code}), повторить через {retry_after} с")
        return False, retry_after
    except URLError as e:
        debug_print(f"Ошибка запроса traceroute (сеть): {e}")
        return False, 0
    except Exception as e:
        debug_print(f"Ошибка запроса traceroute: {e}")
        return False, 0


def get_bot_uptime() -> str:
    """Возвращает время работы бота в формате Xд Xч Xм"""
    if not is_db_available():
        return "неизвестно"
    
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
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


_recently_processed_ids = {}
_RECENTLY_PROCESSED_TTL = 300

def _mark_processed(msg_id: int) -> bool:
    """Возвращает False, если msg_id уже обрабатывался недавно."""
    now_ts = time.time()
    stale = [k for k, v in _recently_processed_ids.items() if now_ts - v > _RECENTLY_PROCESSED_TTL]
    for k in stale:
        _recently_processed_ids.pop(k, None)
    if msg_id in _recently_processed_ids:
        return False
    _recently_processed_ids[msg_id] = now_ts
    return True

def process_message(msg: Dict[str, Any]) -> Optional[str]:
    """
    Обрабатывает сообщение из любого чата (broadcast, channel, private)
    """
    try:
        msg_id = msg.get('id')
        if msg_id is not None and not _mark_processed(int(msg_id)):
            debug_print(f"Пропуск уже обработанного сообщения id={msg_id}")
            return None
        bot_config = load_bot_config()
        if not bot_config.get('enabled', True):
            return None
        
        channel = msg.get('channel', 0)
        to_id = msg.get('to_id', '')
        is_broadcast = (to_id in ('broadcast', '^all', '') or to_id is None) and channel == 0
        is_channel = channel > 0
        is_private = not is_broadcast and not is_channel
        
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
        
        if len(text) > 50:
            debug_print(f"Сообщение слишком длинное для команды: {text[:50]}...")
            return None
        
        clean_text = text.rstrip('.!?').strip()
        
        if ' ' in clean_text or len(clean_text.split()) > 1:
            debug_print(f"Игнорируем сообщение с несколькими словами: '{text}'")
            return None
        
        for rule_name, rule_data in bot_config.get('rules', {}).items():
            if not rule_data.get('enabled', True):
                continue
            
            rule_key = str(rule_name).strip().casefold()
            msg_key = clean_text.casefold()
            matched = (msg_key == rule_key)
            # алиасы
            if not matched and rule_key == 'погода' and msg_key in ('погода', 'weather', 'pogoda'):
                matched = True
            if matched:
                chat_target = "broadcast" if is_broadcast else "channels" if is_channel else "private"
                if not rule_data.get(REPLY_TARGET_FIELDS[chat_target], True):
                    debug_print(f"Правило '{rule_name}' выключено для чата '{chat_target}'")
                    continue
                
                chat_type_str = "Broadcast" if is_broadcast else f"канал #{channel}" if is_channel else "личное сообщение"
                debug_print(f"Сработало правило '{rule_name}' для {from_id} в {chat_type_str}")
                
                if rule_key == 'ping':
                    sent, retry_after = request_traceroute(from_id)
                    traceroute_time = format_timestamp(datetime.now().isoformat(timespec='seconds'))
                    if sent:
                        debug_print(f"Ожидаем данные traceroute от {from_id}...")
                        traceroute_row = wait_for_traceroute(from_id, timeout=90)
                        if traceroute_row:
                            traceroute_info = get_traceroute_info_from_row(traceroute_row)
                            traceroute_time = format_timestamp(traceroute_row.get('ts', '')) or traceroute_time
                            debug_print(f"Получены данные traceroute для {from_id}")
                        else:
                            traceroute_info = "❌ Нет traceroute (таймаут 90с)"
                            debug_print(f"Таймаут ожидания traceroute для {from_id}")
                    else:
                        wait_s = retry_after or 30
                        traceroute_info = f"⏳ Traceroute отложен: лимит 30с, повторите через {wait_s}с."
                        debug_print(f"Traceroute к {from_id} не отправлен, ждать {wait_s} с")
                    
                    response = rule_data.get('response_template', '🏓 Pong!').format(
                        route_info=traceroute_info,
                        time=traceroute_time,
                    )
                    # ping должен укладываться в 1 сообщение Meshtastic (200 байт UTF-8)
                    # чтобы не приходили обрывки/несколько пакетов.
                    if rule_key == 'ping':
                        response = truncate_message_utf8(response, 200)
                
                elif rule_key == 'status':
                    uptime = get_bot_uptime()
                    response = rule_data.get('response_template', '📊 Статус бота: активен').format(uptime=uptime)
                
                elif rule_key in ('погода', 'weather'):
                    weather_text = get_weather_sochi()
                    response = rule_data.get('response_template', '{weather}').format(weather=weather_text)
                
                else:
                    response = rule_data.get('response_template', '🤖 Команда получена')
                
                # Не обрезаем ответ: длинный traceroute отправляется несколькими
                # сообщениями, чтобы отображались все узлы маршрута.
                parts = split_message_utf8(response, 200)
                if not parts:
                    parts = ['']
                for part_index, part in enumerate(parts, 1):
                    if is_broadcast:
                        ok = send_broadcast_message(part)
                    elif is_channel:
                        ok = send_channel_message(channel, part)
                    else:
                        ok = send_private_message(from_id, part)
                    debug_print(
                        f"Отправлен ответ для {from_id} в {chat_type_str} "
                        f"({part_index}/{len(parts)}, ok={ok}): {part[:60]}..."
                    )

                return '\n'.join(parts)
        
        return None
    
    except Exception as e:
        debug_print(f"process_message error: {e}")
        if DEBUG:
            import traceback
            traceback.print_exc()
        return None


def stop_bot():
    """Останавливает бота"""
    global _bot_running
    _bot_running = False
    debug_print("Бот остановлен по запросу")


def bot_worker():
    """Фоновый поток бота, обрабатывающий новые сообщения из разных чатов"""
    global _bot_running
    
    state = load_bot_state()
    debug_print(f"Бот запущен. Состояние: broadcast={state.get('broadcast_last_id', 0)}, "
                f"channels={len(state.get('channels', {}))}, private={len(state.get('private', {}))}")
    
    last_cleanup = time.time()
    cleanup_interval = 3600  # 1 час
    
    last_full_sync = time.time()
    full_sync_interval = 86400  # 24 часа
    
    error_count = 0
    max_error_delay = 60
    
    while _bot_running:
        try:
            if _state_reload_requested.is_set():
                state = load_bot_state()
                _state_reload_requested.clear()
                debug_print("🔄 Состояние бота перезагружено после сброса")

            if not is_db_available():
                debug_print("⚠️ База данных недоступна, ожидание...")
                time.sleep(5)
                continue
            
            conn = sqlite3.connect(DB_PATH, timeout=10.0)
            conn.row_factory = sqlite3.Row
            
            current_time = time.time()
            if current_time - last_cleanup > cleanup_interval:
                cleanup_bot_state()
                last_cleanup = current_time
            
            if current_time - last_full_sync > full_sync_interval:
                full_sync_bot_state()
                last_full_sync = current_time
                state = load_bot_state()
            
            error_count = 0
            
            bot_config = load_bot_config()
            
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
                    if not _bot_running:
                        break
                    msg = dict(row)
                    if msg['id'] > max_id:
                        max_id = msg['id']
                    # Сохраняем офсет ДО обработки, чтобы не дублировать ответ
                    # при рестарте/параллельном запуске.
                    save_bot_offset('broadcast', '', max_id)
                    state["broadcast_last_id"] = max_id
                    if (msg.get('channel') or 0) == 0:
                        process_message(msg)
                if max_id > last_id:
                    debug_print(f"Broadcast состояние обновлено: last_id={max_id}")
            
            if bot_config.get('enabled_in_channels', True):
                channel_rows = conn.execute("""
                    SELECT DISTINCT channel FROM messages 
                    WHERE outgoing=0 AND channel > 0
                """).fetchall()
                
                for channel_row in channel_rows:
                    if not _bot_running:
                        break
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
                        if not _bot_running:
                            break
                        msg = dict(row)
                        if msg['id'] > max_id:
                            max_id = msg['id']
                        if "channels" not in state:
                            state["channels"] = {}
                        save_bot_offset('channels', str(channel_num), max_id)
                        state["channels"][str(channel_num)] = max_id
                        process_message(msg)
                    if max_id > last_id:
                        debug_print(f"Канал #{channel_num} состояние обновлено: last_id={max_id}")
            
            if bot_config.get('enabled_in_private', False):
                private_senders = conn.execute("""
                    SELECT DISTINCT from_id FROM messages 
                    WHERE outgoing=0 
                      AND (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND from_id IS NOT NULL
                      AND from_id != ''
                """).fetchall()
                
                for sender_row in private_senders:
                    if not _bot_running:
                        break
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
                        if not _bot_running:
                            break
                        msg = dict(row)
                        if msg['id'] > max_id:
                            max_id = msg['id']
                        if "private" not in state:
                            state["private"] = {}
                        save_bot_offset('private', from_id, max_id)
                        state["private"][from_id] = max_id
                        process_message(msg)
                    if max_id > last_id:
                        debug_print(f"Личный чат с {from_id} состояние обновлено: last_id={max_id}")
            
            conn.close()
            
        except sqlite3.OperationalError as e:
            debug_print(f"Ошибка БД в цикле бота: {e}")
            error_count += 1
            delay = min(2 ** error_count, max_error_delay)
            time.sleep(delay)
        except Exception as e:
            debug_print(f"Ошибка в цикле бота: {e}")
            if DEBUG:
                import traceback
                traceback.print_exc()
            error_count += 1
            delay = min(2 ** error_count, max_error_delay)
            time.sleep(delay)
        
        if _bot_running:
            time.sleep(BOT_WORKER_INTERVAL)
    
    debug_print("🤖 Бот-воркер завершен")


def start_bot() -> Optional[threading.Thread]:
    """Запускает бота в фоновом потоке"""
    global _bot_thread, _bot_running

    if _bot_running and _bot_thread is not None and _bot_thread.is_alive():
        debug_print("🤖 Бот уже запущен, повторный запуск пропущен")
        return _bot_thread

    _bot_running = True

    debug_print("🔄 Выполняем начальную синхронизацию состояния бота...")
    full_sync_bot_state()

    cleanup_bot_state()

    _bot_thread = threading.Thread(target=bot_worker, daemon=True, name="bot_worker")
    _bot_thread.start()
    debug_print("🤖 Бот запущен в фоновом потоке")
    return _bot_thread


def is_bot_running() -> bool:
    """Проверяет, запущен ли бот"""
    return _bot_running and _bot_thread is not None and _bot_thread.is_alive()


def toggle_bot(enabled: bool) -> Dict[str, Any]:
    """Включает/выключает бота"""
    config = load_bot_config()
    config['enabled'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled': enabled}


def toggle_broadcast(enabled: bool) -> Dict[str, Any]:
    """Включает/выключает бота в Broadcast чате"""
    config = load_bot_config()
    config['enabled_in_broadcast'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_broadcast': enabled}


def toggle_channels(enabled: bool) -> Dict[str, Any]:
    """Включает/выключает бота в приватных каналах"""
    config = load_bot_config()
    config['enabled_in_channels'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_channels': enabled}


def toggle_private(enabled: bool) -> Dict[str, Any]:
    """Включает/выключает бота в личных сообщениях"""
    config = load_bot_config()
    config['enabled_in_private'] = enabled
    save_bot_config(config)
    return {'ok': True, 'enabled_in_private': enabled}


def toggle_rule(rule_name: str, enabled: bool) -> Dict[str, Any]:
    """Включает/выключает правило бота (во всех регистрациях имени)."""
    config = load_bot_config()
    rules = config.get('rules', {})
    matched = [key for key in rules if key.casefold() == str(rule_name).strip().casefold()]
    if matched:
        for key in matched:
            rules[key]['enabled'] = enabled
        save_bot_config(config)
        return {'ok': True}
    return {'ok': False, 'error': 'rule not found'}


def set_rule_target(rule_name: str, target: str, enabled: bool = True) -> Dict[str, Any]:
    """Включает/выключает ответ правила в одном из трёх чатов."""
    field = REPLY_TARGET_FIELDS.get(target)
    if not field:
        return {'ok': False, 'error': 'invalid target'}
    config = load_bot_config()
    rules = config.get('rules', {})
    matched = [key for key in rules if key.casefold() == str(rule_name).strip().casefold()]
    if not matched:
        return {'ok': False, 'error': 'rule not found'}
    for key in matched:
        rules[key][field] = bool(enabled)
    save_bot_config(config)
    return {'ok': True, 'target': target, field: bool(enabled)}


def get_bot_config() -> Dict[str, Any]:
    """Возвращает текущую конфигурацию бота"""
    config = load_bot_config()
    state = load_bot_state()
    config['state'] = {
        'broadcast_last_id': state.get('broadcast_last_id', 0),
        'channels_count': len(state.get('channels', {})),
        'private_count': len(state.get('private', {}))
    }
    config['running'] = is_bot_running()
    return config


def reset_bot(chat_type: str = "broadcast", chat_id: Optional[str] = None) -> Dict[str, Any]:
    """API функция для сброса состояния бота"""
    return reset_bot_state(chat_type, chat_id)


def get_bot_state() -> Dict[str, Any]:
    """Возвращает текущее состояние бота"""
    return load_bot_state()


def sync_bot_state() -> bool:
    """API функция для ручной синхронизации состояния бота"""
    return full_sync_bot_state()


if __name__ == '__main__':
    print("=" * 50)
    print("🤖 Meshtastic Bot Module v2.7")
    print("=" * 50)
    print("Функции:")
    print("  - full_sync_bot_state() - полная синхронизация с БД")
    print("  - remove_node_from_bot_state(node_id) - удалить узел из состояния")
    print("  - remove_nodes_from_bot_state(node_ids) - удалить несколько узлов")
    print("  - cleanup_bot_state() - очистка от несуществующих узлов")
    print("  - sync_bot_state() - ручная синхронизация")
    print("  - stop_bot() - остановка бота")
    print("  - is_bot_running() - проверка статуса")
    print("=" * 50)
    
    start_bot()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n⏹ Остановка бота...")
        stop_bot()
        if _bot_thread:
            _bot_thread.join(timeout=3)
        print("✅ Бот остановлен")
