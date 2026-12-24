#!/usr/bin/env python3
"""
Meshtastic → SQLite collector + внутренний API для отправки сообщений
Версия 3.49 - ИСПРАВЛЕНО: буферизация логов для WebSocket
- Многострочные сообщения теперь отправляются целиком
- Убраны лишние переводы строк в логах
"""

import sys
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_VENDOR_DIR = os.path.join(BASE_DIR, 'vendor')
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

import meshtastic
import meshtastic.serial_interface
import meshtastic.tcp_interface
try:
    from pubsub import pub
except ImportError:
    import pubsub.pub as pub
    print("⚠️ Используется pubsub.pub вместо pubsub")
from datetime import datetime, timedelta
import sqlite3
import threading
import json
import time
import os
import re
import logging
import secrets
import signal
import sys
import atexit
import random
import hashlib
from urllib.parse import urlparse, parse_qs
from contextlib import contextmanager
from functools import wraps
from collections import defaultdict
from typing import Dict, Any, Optional, List, Tuple

# Импорт модулей
import websocket as ws_module
import message_queue
import project_log
import bot
import traceroute as trace_module
import api
import node_utils
import ack_nak
import app_config
import display_mirror
import discovery
import firmware_store
from db_integrity import check_db_integrity

# Подавляем шумные ошибки парсинга при старте
logging.getLogger("meshtastic").setLevel(logging.CRITICAL)

# ─── Константы ────────────────────────────────────────────────────────────────
START_TIME = time.time()
VERSION = "3.49"
BROADCAST_NUM = 0xFFFFFFFF
MAX_CHANNEL_INDEX = 7
MAX_MESSAGE_LENGTH = 200
MAX_BOT_MESSAGE_LENGTH = 190

# Глобальная переменная для контроля вывода пакетов
DEBUG_PACKETS = False
DEBUG_OUTGOING = False
DEBUG_CHANNELS = False
COLLECT_STATS = True
COLLECT_STATS_ALL_ROLES = True

# API ключ для аутентификации
API_KEY_FILE = os.path.join(BASE_DIR, ".api_key")
API_KEY = None

# Глобальные флаги и переменные
running = True
shutdown_event = threading.Event()
db = None
db_lock = threading.RLock()
iface_ref = [None]
interface_ready = threading.Event()
current_interface = None
interface_lock = threading.Lock()
channels_loaded = threading.Event()
registered_threads = []

# Настройки reconnect с exponential backoff
INITIAL_RECONNECT_DELAY = 5
MAX_RECONNECT_DELAY = 60
RECONNECT_BACKOFF_MULTIPLIER = 2

# ─── Логирование в WebSocket ───────────────────────────────────────────────────

_LEADING_ISO_TS = re.compile(
    r'^\[(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})\]\s*'
)


def humanize_log_timestamp(line: str) -> str:
    """Меняет ведущий «[2026-12-13T12:10:19]» на «[12.10.19 13.12.2026]»."""
    match = _LEADING_ISO_TS.match(line)
    if not match:
        return line
    year, month, day, hour, minute, second = match.groups()
    return f'[{hour}.{minute}.{second} {day}.{month}.{year}] ' + line[match.end():]


class WebSocketLogger:
    """Класс для перехвата stdout и отправки в WebSocket с буферизацией"""
    _instance = None
    _original_stdout = None
    _ws_module = None
    _enabled = False
    _buffer = ""  # Буфер для накопления строки
    _write_lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._original_stdout = sys.stdout
        return cls._instance
    
    @classmethod
    def init(cls, ws_module):
        cls._ws_module = ws_module
        cls._enabled = True
        sys.stdout = cls._instance
    
    @classmethod
    def restore(cls):
        if cls._original_stdout:
            sys.stdout = cls._original_stdout
        cls._enabled = False
    
    def write(self, text):
        with self._write_lock:
            self._write_locked(text)

    def _write_locked(self, text):
        # Отправляем в оригинальный stdout (терминал)
        if self._original_stdout:
            self._original_stdout.write(text)
            self._original_stdout.flush()
        
        # Накопление строки (ждём \n)
        if text:
            self._buffer += text
            if text.endswith('\n'):
                msg = self._buffer.rstrip('\n')
                self._buffer = ""
                msg = humanize_log_timestamp(msg)
                
                # Пишем в локальный файл проекта (ротация 7 дней)
                project_log.append(msg)
                
                # Отправляем в WebSocket
                if self._enabled and self._ws_module and msg.strip():
                    # Пропускаем слишком частые сообщения
                    if msg.strip() == '.':
                        return
                    # Пропускаем пустые строки
                    if len(msg.strip()) < 2:
                        return
                    try:
                        self._ws_module.notify_log({
                            'level': project_log.infer_level(msg),
                            'message': msg,
                            'timestamp': datetime.now().isoformat(timespec='seconds')
                        })
                    except Exception:
                        pass
    
    def flush(self):
        if self._original_stdout:
            self._original_stdout.flush()


# Глобальный экземпляр
ws_logger = WebSocketLogger()

# ─── Rate Limiting ────────────────────────────────────────────────────────────
class RateLimiter:
    """Ограничитель частоты запросов"""
    
    def __init__(self, max_requests=100, window_seconds=60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.requests = defaultdict(list)
    
    def is_allowed(self, client_ip):
        now = datetime.now().timestamp()
        window_start = now - self.window_seconds
        
        self.requests[client_ip] = [
            req_time for req_time in self.requests[client_ip]
            if req_time > window_start
        ]
        
        if len(self.requests[client_ip]) >= self.max_requests:
            return False
        
        self.requests[client_ip].append(now)
        return True


rate_limiter = RateLimiter(max_requests=200, window_seconds=60)


# ─── Graceful Shutdown ────────────────────────────────────────────────────────
class GracefulShutdown:
    """Управление graceful shutdown компонентов"""
    
    def __init__(self):
        self.running = True
        self.shutdown_event = threading.Event()
        self.threads = []
        self._cleaned = False
        self._cleanup_lock = threading.Lock()
        self._setup_handlers()
    
    def _setup_handlers(self):
        """Настройка обработчиков сигналов"""
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        atexit.register(self._cleanup)
    
    def _signal_handler(self, sig, frame):
        """Обработчик сигналов завершения"""
        print(f"\n⏹ Получен сигнал {sig}, завершение...")
        self.running = False
        self.shutdown_event.set()
        global running
        running = False
        
        try:
            bot.stop_bot()
        except Exception:
            pass
        
        try:
            ack_nak.stop_pending_cleaner()
        except Exception:
            pass
    
    def _cleanup(self):
        """Очистка ресурсов при завершении"""
        with self._cleanup_lock:
            if self._cleaned:
                return
            self._cleaned = True
        print("\n🧹 Очистка ресурсов...")
        
        # Восстанавливаем stdout
        try:
            ws_logger.restore()
            print("📝 Логирование в WebSocket отключено")
        except Exception as e:
            print(f"⚠️ Ошибка восстановления stdout: {e}")
        
        try:
            ack_nak.clear_all_pending()
            print("✅ Pending ACK очищены")
        except Exception as e:
            print(f"⚠️ Ошибка очистки pending ACK: {e}")
        
        try:
            ws_module.stop()
            print("✅ WebSocket остановлен")
        except Exception as e:
            print(f"⚠️ Ошибка остановки WebSocket: {e}")
        
        time.sleep(0.5)
        
        try:
            api.stop_api()
            print("✅ API сервер остановлен")
        except Exception as e:
            print(f"⚠️ Ошибка остановки API: {e}")
        
        try:
            close_interface_safe()
            print("✅ Интерфейс Meshtastic закрыт")
        except Exception as e:
            print(f"⚠️ Ошибка закрытия интерфейса: {e}")
        
        try:
            state = bot.load_bot_state()
            bot.save_bot_state(state)
            print("✅ Состояние бота сохранено")
        except Exception as e:
            print(f"⚠️ Ошибка сохранения состояния бота: {e}")
        
        global db
        if db:
            try:
                db.commit()
                db.close()
                print("✅ База данных закрыта корректно")
            except Exception as e:
                print(f"⚠️ Ошибка закрытия БД: {e}")
                try:
                    db.rollback()
                    db.close()
                except Exception:
                    pass
        
        print("⏳ Ожидание завершения потоков...")
        for thread in self.threads:
            if thread and thread.is_alive():
                thread.join(timeout=2)
                if thread.is_alive():
                    print(f"⚠️ Поток {thread.name} не завершился")
        
        print("✅ Graceful shutdown завершен")
    
    def register_thread(self, thread):
        if thread and thread not in self.threads:
            self.threads.append(thread)


graceful = GracefulShutdown()


def load_or_generate_api_key():
    global API_KEY
    try:
        if os.path.exists(API_KEY_FILE):
            with open(API_KEY_FILE, 'r') as f:
                API_KEY = f.read().strip()
                print(f"✅ API ключ загружен из {API_KEY_FILE}")
        else:
            API_KEY = secrets.token_urlsafe(32)
            with open(API_KEY_FILE, 'w') as f:
                f.write(API_KEY)
            # Не выводим сам ключ в лог: вывод перехватывается и сохраняется
            # в файлы логов, а секреты не должны в них попадать.
            print(f"✅ Сгенерирован новый API ключ (сохранён в {API_KEY_FILE})")
            print("   Для доступа к API используйте заголовок: Authorization: Bearer <ключ из файла>")
    except Exception as e:
        print(f"⚠️ Ошибка с API ключом: {e}")
        API_KEY = None


# ─── Загрузка конфигурации ─────────────────────────────────────────────────────
CONFIG_FILE = os.path.join(BASE_DIR, "collector.conf")

DEFAULT_CONFIG = {
    'mode': 'usb',
    'usb_port': '/dev/ttyACM0',
    'tcp_host': '192.168.88.27',
    'tcp_port': '4403',
    'db_name': 'mesh_data.db',
    'db_path': 'mesh_data.db',
    'api_port': '8765',
    'websocket_port': '8766',
    'enable_auth': 'false',
    'max_messages_age_days': '30',
    'cleanup_interval_hours': '24',
    'debug_packets': 'false',
    'debug_outgoing': 'false',
    'debug_channels': 'false',
    'collect_stats': 'true',
    'collect_stats_all_roles': 'true',
    'ack_timeout_seconds': '30',
    'max_pending_lifetime': '120',
    'max_total_pending': '500',
    'openweather_api_key': ''
}

def load_config():
    global DEBUG_PACKETS, DEBUG_OUTGOING, DEBUG_CHANNELS, COLLECT_STATS, COLLECT_STATS_ALL_ROLES
    config = DEFAULT_CONFIG.copy()
    
    if not os.path.exists(CONFIG_FILE):
        print(f"⚠️ Файл конфигурации не найден: {CONFIG_FILE}")
        print("   Создаю файл с настройками по умолчанию...")
        
        example_config = """# Meshtastic Collector Configuration File
mode = tcp
host = 192.168.88.27
tcp_port = 4403
# Путь к БД: абсолютный или относительно каталога проекта
db_path = mesh_data.db
api_port = 8765
websocket_port = 8766
enable_auth = false
max_messages_age_days = 60
cleanup_interval_hours = 48
debug_packets = false
debug_outgoing = false
debug_channels = false
collect_stats = true
collect_stats_all_roles = true
ack_timeout_seconds = 30
max_pending_lifetime = 120
max_total_pending = 500

# Погода бота "погода" (г. Сочи) берётся из Open-Meteo, API-ключ не нужен.
openweather_api_key = 
"""
        with open(CONFIG_FILE, 'w') as f:
            f.write(example_config)
        print(f"✅ Создан файл: {CONFIG_FILE}")
    else:
        try:
            with open(CONFIG_FILE, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#') or line.startswith(';'):
                        continue
                    if '=' in line:
                        key, value = line.split('=', 1)
                        key = key.strip().lower()
                        value = value.strip()
                        if key == 'mode':
                            config['mode'] = value
                        elif key == 'port':
                            if config['mode'] == 'usb':
                                config['usb_port'] = value
                            else:
                                config['tcp_port'] = value
                        elif key == 'host':
                            config['tcp_host'] = value
                        elif key == 'tcp_port':
                            config['tcp_port'] = value
                        elif key in ('db_path', 'db_name'):
                            config['db_path'] = value
                        elif key == 'api_port':
                            config['api_port'] = value
                        elif key == 'websocket_port':
                            config['websocket_port'] = value
                        elif key == 'enable_auth':
                            config['enable_auth'] = value.lower() == 'true'
                        elif key == 'max_messages_age_days':
                            config['max_messages_age_days'] = int(value)
                        elif key == 'cleanup_interval_hours':
                            config['cleanup_interval_hours'] = int(value)
                        elif key == 'debug_packets':
                            config['debug_packets'] = value.lower() == 'true'
                            DEBUG_PACKETS = config['debug_packets']
                        elif key == 'debug_outgoing':
                            config['debug_outgoing'] = value.lower() == 'true'
                            DEBUG_OUTGOING = config['debug_outgoing']
                        elif key == 'debug_channels':
                            config['debug_channels'] = value.lower() == 'true'
                            DEBUG_CHANNELS = config['debug_channels']
                        elif key == 'collect_stats':
                            config['collect_stats'] = value.lower() == 'true'
                        elif key == 'collect_stats_all_roles':
                            config['collect_stats_all_roles'] = value.lower() == 'true'
                        elif key == 'ack_timeout_seconds':
                            config['ack_timeout_seconds'] = int(value)
                        elif key == 'max_pending_lifetime':
                            config['max_pending_lifetime'] = int(value)
                        elif key == 'max_total_pending':
                            config['max_total_pending'] = int(value)
                        elif key == 'openweather_api_key':
                            config['openweather_api_key'] = value
            print(f"✅ Загружена конфигурация из: {CONFIG_FILE}")
        except Exception as e:
            print(f"❌ Ошибка загрузки конфигурации: {e}")
    
    DEBUG_PACKETS = config.get('debug_packets', False)
    DEBUG_OUTGOING = config.get('debug_outgoing', False)
    DEBUG_CHANNELS = config.get('debug_channels', False)
    COLLECT_STATS = config.get('collect_stats', True)
    COLLECT_STATS_ALL_ROLES = config.get('collect_stats_all_roles', True)

    # Совместимость: ранее ключ погоды задавался через конфиг/env.
    # Текущий источник погоды (Open-Meteo) ключ не требует.
    weather_key = str(config.get('openweather_api_key') or '').strip()
    if weather_key and not os.environ.get('OPENWEATHER_API_KEY'):
        os.environ['OPENWEATHER_API_KEY'] = weather_key
    
    return config


def ensure_runtime_dirs():
    """Создаёт рабочие каталоги проекта, если их ещё нет."""
    for name in ('logs', 'weather', 'map_tiles', 'firmware'):
        path = os.path.join(BASE_DIR, name)
        os.makedirs(path, exist_ok=True)
    return [os.path.join(BASE_DIR, n) for n in ('logs', 'weather', 'map_tiles', 'firmware')]


config = load_config()
ensure_runtime_dirs()

MODE = config['mode']
USB_PORT = config['usb_port']
TCP_HOST = config['tcp_host']
TCP_PORT = int(config['tcp_port'])
DB_NAME = app_config.resolve_path(config.get('db_path') or config.get('db_name'))
_db_dir = os.path.dirname(DB_NAME)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)
API_PORT = int(config['api_port'])
WEBSOCKET_PORT = int(config.get('websocket_port', 8766))
ENABLE_AUTH = config.get('enable_auth', False)
MAX_MESSAGES_AGE_DAYS = int(config.get('max_messages_age_days', 30))
CLEANUP_INTERVAL_HOURS = int(config.get('cleanup_interval_hours', 24))

ACK_TIMEOUT_SECONDS = int(config.get('ack_timeout_seconds', 30))
MAX_PENDING_LIFETIME = int(config.get('max_pending_lifetime', 120))
MAX_TOTAL_PENDING = int(config.get('max_total_pending', 500))

if ENABLE_AUTH:
    load_or_generate_api_key()
else:
    print("⚠️ Аутентификация API ОТКЛЮЧЕНА - это не безопасно для production!")

print(f"\n{'='*50}")
print(f"🔧 Конфигурация коллектора v{VERSION}")
print(f"{'='*50}")
print(f"Режим подключения: {MODE.upper()}")
if MODE == 'usb':
    print(f"USB порт: {USB_PORT}")
else:
    print(f"TCP хост: {TCP_HOST}:{TCP_PORT}")
print(f"База данных: {DB_NAME}")
print(f"API порт: {API_PORT}")
print(f"WebSocket порт: {WEBSOCKET_PORT}")
print(f"Аутентификация API: {'Включена' if ENABLE_AUTH else 'Выключена'}")
print(f"Очистка старых сообщений: {MAX_MESSAGES_AGE_DAYS} дней")
print(f"Отладка входящих пакетов: {'Включена' if DEBUG_PACKETS else 'Выключена'}")
print(f"Отладка исходящих пакетов: {'Включена' if DEBUG_OUTGOING else 'Выключена'}")
print(f"Отладка каналов: {'Включена' if DEBUG_CHANNELS else 'Выключена'}")
print(f"Сбор статистики: {'Включен' if COLLECT_STATS else 'Выключен'}")
print(f"Сбор статистики для всех ролей: {'Включен' if COLLECT_STATS_ALL_ROLES else 'Выключен'}")
print(f"Таймаут ACK: {ACK_TIMEOUT_SECONDS} секунд")
print(f"Макс. время жизни pending: {MAX_PENDING_LIFETIME} секунд")
print(f"Макс. количество pending: {MAX_TOTAL_PENDING}")
print(f"Логика изменений имён: первое получение реального имени не считается изменением")
print(f"{'='*50}\n")


# ─── БД с улучшенной блокировкой ─────────────────────────────────────────────
_db_local = threading.local()


@contextmanager
def get_db():
    with db_lock:
        conn = db
        if conn is None:
            raise Exception("Database not initialized")
        depth = getattr(_db_local, 'depth', 0)
        _db_local.depth = depth + 1
        cursor = conn.cursor()
        try:
            yield cursor
            if depth == 0:
                conn.commit()
        except Exception:
            if depth == 0:
                conn.rollback()
            raise
        finally:
            cursor.close()
            _db_local.depth = depth


class LockedCursor:
    """Курсор, сериализующий обращения к общему соединению."""

    def __init__(self, cursor, lock):
        self._cursor = cursor
        self._lock = lock

    def execute(self, *args, **kwargs):
        with self._lock:
            return self._cursor.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        with self._lock:
            return self._cursor.executemany(*args, **kwargs)

    def fetchone(self):
        with self._lock:
            return self._cursor.fetchone()

    def fetchall(self):
        with self._lock:
            return self._cursor.fetchall()

    def __iter__(self):
        with self._lock:
            return iter(self._cursor.fetchall())

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class LockedConnection:
    """Обёртка соединения для потоков API (ThreadingHTTPServer)."""

    def __init__(self, conn, lock):
        self._conn = conn
        self._lock = lock

    def execute(self, *args, **kwargs):
        with self._lock:
            return LockedCursor(self._conn.execute(*args, **kwargs), self._lock)

    def cursor(self):
        with self._lock:
            return LockedCursor(self._conn.cursor(), self._lock)

    def commit(self):
        with self._lock:
            return self._conn.commit()

    def rollback(self):
        with self._lock:
            return self._conn.rollback()

    def close(self):
        with self._lock:
            return self._conn.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


_locked_connection = None


def get_db_connection():
    global _locked_connection
    if db is None:
        return None
    if _locked_connection is None or _locked_connection._conn is not db:
        _locked_connection = LockedConnection(db, db_lock)
    return _locked_connection


# ─── Вспомогательные функции ─────────────────────────────────────────────────
def now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def last_heard_to_iso(value) -> Optional[str]:
    """
    Переводит lastHeard из NodeDB устройства (epoch-секунды) в формат last_seen.

    Это единственный надёжный признак реальной активности узла: он живёт на
    устройстве и не сбрасывается при перезапуске коллектора.
    """
    value = normalize_last_heard(value)
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(value).isoformat(timespec='seconds')
    except (OSError, OverflowError, ValueError):
        return None


def normalize_last_heard(value) -> Optional[int]:
    """Приводит lastHeard к epoch-секундам или возвращает None."""
    if value is None or value == '':
        return None
    try:
        value = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    if value <= 0:
        return None
    if value > 1_000_000_000_000:
        value //= 1000
    return value


def seen_from_heard(current_seen, heard_iso):
    """last_seen = максимум из уже сохранённого времени и lastHeard устройства."""
    values = [str(v) for v in (current_seen, heard_iso) if v]
    return max(values) if values else None


def time_ago(delta_secs: int) -> str:
    if delta_secs <= 0:
        return "только что"
    
    intervals = (
        ("год", 31536000), ("месяц", 2592000), ("день", 86400),
        ("час", 3600), ("мин", 60), ("сек", 1),
    )
    
    for name, duration in intervals:
        if delta_secs < duration:
            continue
        count = delta_secs // duration
        return f"{count} {name} назад"
    
    return "только что"


def get_hops_text(hops: int) -> str:
    if hops == 0:
        return "прямое"
    elif hops == 1:
        return "1 хоп"
    elif hops >= 2 and hops <= 4:
        return f"{hops} хопа"
    else:
        return f"{hops} хопов"


def get_actual_hops(packet: Dict[str, Any]) -> int:
    hop_start = packet.get('hopStart') or 0
    hop_limit = packet.get('hopLimit') or 0
    rx_hop_limit = packet.get('rxHopLimit')
    
    if hop_start > 0 and hop_limit > 0:
        hops = hop_start - hop_limit
        if hops >= 0:
            return hops
    
    if rx_hop_limit is not None and hop_start > 0:
        hops = hop_start - rx_hop_limit
        if hops >= 0:
            return hops
    
    to_id = packet.get('toId', '')
    is_broadcast = to_id in ('broadcast', '^all', '') or to_id is None
    
    if is_broadcast and hop_start > 0:
        if hop_start <= 3:
            return 0
        elif hop_start <= 5:
            return 1
        else:
            return hop_start - 3
    
    return 0


def extract_packet_relay_node(packet: Dict[str, Any]):
    """Младший байт ID узла, ретранслировавшего пакет (None, если нет данных)."""
    raw = packet.get('relayNode')
    if raw is None or raw == '':
        return None
    try:
        relay = int(raw) & 0xFF
    except (TypeError, ValueError):
        return None
    return relay or None


def update_node_via_mqtt(node_id, via_mqtt):
    """Сохраняет признак «узел последний раз услышан через MQTT»."""
    if not node_id or via_mqtt is None:
        return
    with get_db() as cur:
        cur.execute("UPDATE nodes SET via_mqtt = ? WHERE node_id = ?",
                    (1 if via_mqtt else 0, node_id))


def validate_channel_index(channel: int) -> bool:
    return 0 <= channel <= MAX_CHANNEL_INDEX


def format_psk(psk_bytes: bytes) -> str:
    """Форматирует PSK в короткий хеш для отображения"""
    if not psk_bytes or len(psk_bytes) == 0:
        return "none"
    
    none_psk = b'\x00' * 32
    if psk_bytes == none_psk:
        return "none"
    
    hash_bytes = hashlib.sha256(psk_bytes).digest()
    return hash_bytes.hex()[:8]


def format_psk_for_display(psk_preview: str, has_psk: bool) -> str:
    """Форматирует PSK для отображения в UI"""
    if not has_psk:
        return "🔓 Открытый"
    if psk_preview:
        return f"🔒 {psk_preview}"
    return "🔒 Зашифрованный"


def validate_node_name(name: str, max_length: int = 4, is_short: bool = True) -> Optional[str]:
    if not name:
        return None
    
    name = name.strip()
    if not name:
        return None
    
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        if char in name:
            name = name.replace(char, '')
    
    if len(name) > max_length and is_short:
        name = name[:max_length]
    return name if name else None


def is_default_node_name(node_id: str, long_name: str) -> bool:
    """Имя-заглушка (не задано пользователем): !id или Meshtastic <последние 4 hex>."""
    if not long_name:
        return True
    name = str(long_name).strip()
    if not name:
        return True
    if node_id and name == node_id:
        return True
    if not node_id:
        return False
    suffix = node_id[-4:].lower() if len(node_id) >= 4 else node_id.lower()
    if name.lower() == f"meshtastic {suffix}":
        return True
    return False


def init_db():
    global db

    db_ok, db_detail = check_db_integrity(DB_NAME)
    if not db_ok:
        print("=" * 70, file=sys.stderr)
        print("❌ БАЗА ДАННЫХ ПОВРЕЖДЕНА — коллектор не запущен", file=sys.stderr)
        print(f"БД: {DB_NAME}", file=sys.stderr)
        print(f"Результат проверки: {db_detail}", file=sys.stderr)
        print("Сделайте бэкап mesh_data.db* и восстановите БД через sqlite3 .recover.", file=sys.stderr)
        print("=" * 70, file=sys.stderr)
        raise SystemExit(1)

    db = sqlite3.connect(DB_NAME, check_same_thread=False, timeout=20.0)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY, 
            long_name TEXT, 
            short_name TEXT,
            hw_model TEXT, 
            role TEXT, 
            mac_addr TEXT, 
            first_seen TEXT, 
            last_seen TEXT,
            last_heard INTEGER DEFAULT NULL,
            firmware_version TEXT, 
            public_key TEXT,
            latitude REAL DEFAULT NULL,
            longitude REAL DEFAULT NULL,
            altitude INTEGER DEFAULT NULL,
            battery_level INTEGER DEFAULT NULL,
            voltage REAL DEFAULT NULL,
            channel_utilization REAL DEFAULT NULL,
            air_util_tx REAL DEFAULT NULL,
            uptime_seconds INTEGER DEFAULT NULL,
            temperature REAL DEFAULT NULL,
            humidity REAL DEFAULT NULL,
            pressure REAL DEFAULT NULL,
            snr REAL DEFAULT NULL,
            hops_away INTEGER DEFAULT NULL,
            has_hops_away INTEGER DEFAULT 0,
            via_mqtt INTEGER DEFAULT 0
        )""")
        
        # 2.8.5: узел последний раз услышан через MQTT (NodeInfo.viaMqtt).
        try:
            cursor.execute("ALTER TABLE nodes ADD COLUMN via_mqtt INTEGER DEFAULT 0")
        except Exception:
            pass
        
        try:
            cursor.execute("ALTER TABLE nodes ADD COLUMN temp_name INTEGER DEFAULT 0")
        except Exception:
            pass
        
        try:
            cursor.execute("ALTER TABLE nodes ADD COLUMN favorite INTEGER DEFAULT 0")
        except Exception:
            pass
        
        try:
            cursor.execute("ALTER TABLE nodes ADD COLUMN ignored INTEGER DEFAULT 0")
        except Exception:
            pass
        
        # Реальное время последнего приёма ноды (lastHeard из NodeDB устройства).
        # В отличие от last_seen оно не перезаписывается при перезапуске коллектора.
        try:
            cursor.execute("ALTER TABLE nodes ADD COLUMN last_heard INTEGER DEFAULT NULL")
        except Exception:
            pass
        
        # Для существующей БД восстанавливаем последнее время из rxTime пакетов —
        # otherwise «последний раз» останется временем перезапуска коллектора.
        try:
            cursor.execute("""
                UPDATE nodes SET last_heard = (
                    SELECT MAX(CAST(json_extract(p.raw, '$.rxTime') AS INTEGER))
                    FROM packets p
                    WHERE p.from_id = nodes.node_id
                      AND json_extract(p.raw, '$.rxTime') IS NOT NULL
                )
                WHERE last_heard IS NULL AND EXISTS (
                    SELECT 1 FROM packets p
                    WHERE p.from_id = nodes.node_id
                      AND json_extract(p.raw, '$.rxTime') IS NOT NULL
                )
            """)
        except Exception:
            pass
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS packets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            portnum TEXT, hops_away INTEGER, snr REAL, rssi INTEGER, raw TEXT,
            signature TEXT, ack_proof TEXT, pki_encrypted INTEGER DEFAULT 0,
            relay_node INTEGER DEFAULT NULL)""")

        # 2.8: XEdDSA-подпись пакета, ack_proof в ACK/NAK и признак PKI-шифрования.
        for column, ddl in (
            ('signature', "ALTER TABLE packets ADD COLUMN signature TEXT"),
            ('ack_proof', "ALTER TABLE packets ADD COLUMN ack_proof TEXT"),
            ('pki_encrypted', "ALTER TABLE packets ADD COLUMN pki_encrypted INTEGER DEFAULT 0"),
            ('relay_node', "ALTER TABLE packets ADD COLUMN relay_node INTEGER DEFAULT NULL"),
        ):
            try:
                cursor.execute(ddl)
            except Exception:
                pass

        # Версия прошивки не входит в NodeInfo, поэтому историческое значение
        # 0.0.0 означало «неизвестно», а не «старая прошивка». Нормализуем его,
        # чтобы PKI-статус не помечал все узлы как old_firmware.
        try:
            cursor.execute(
                "UPDATE nodes SET firmware_version = NULL "
                "WHERE firmware_version IN ('', '0.0.0')"
            )
            cursor.execute("""
                UPDATE certificates
                SET status = CASE
                        WHEN public_key IS NOT NULL AND public_key != '' THEN 'verified'
                        ELSE 'none'
                    END,
                    valid = CASE
                        WHEN public_key IS NOT NULL AND public_key != '' THEN 1
                        ELSE 0
                    END
                WHERE status = 'old_firmware'
                  AND EXISTS (
                      SELECT 1 FROM nodes
                      WHERE nodes.node_id = certificates.node_id
                        AND nodes.firmware_version IS NULL
                  )
            """)
        except Exception:
            pass
        
        # Если время «последнего раза» было перезаписано перезапуском коллектора,
        # возвращаем его к реальному lastHeard, чтобы все потребители last_seen
        # (фильтры, статистика, API) видели одно и то же время.
        try:
            cursor.execute("""
                UPDATE nodes
                SET last_seen = strftime('%Y-%m-%dT%H:%M:%S', last_heard, 'unixepoch', 'localtime')
                WHERE last_heard IS NOT NULL AND last_seen IS NOT NULL
                  AND strftime('%Y-%m-%dT%H:%M:%S', last_heard, 'unixepoch', 'localtime') < last_seen
            """)
        except Exception:
            pass
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            text TEXT, outgoing INTEGER DEFAULT 0, hops_away INTEGER DEFAULT 0, 
            channel INTEGER DEFAULT 0, packet_id INTEGER DEFAULT 0,
            delivery_status TEXT DEFAULT 'SENT', error_reason TEXT DEFAULT NULL,
            reply_id INTEGER DEFAULT NULL, relay_node INTEGER DEFAULT NULL)""")

        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN reply_id INTEGER DEFAULT NULL")
        except Exception:
            pass
        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN relay_node INTEGER DEFAULT NULL")
        except Exception:
            pass
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            latitude REAL, longitude REAL, altitude INTEGER, source TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            battery_level INTEGER, voltage REAL, channel_util REAL,
            air_util_tx REAL, uptime_secs INTEGER,
            temperature REAL, humidity REAL, pressure REAL,
            snr REAL, rssi INTEGER, hop_start INTEGER, hop_limit INTEGER)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS traceroutes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            route TEXT, hops INTEGER, success INTEGER DEFAULT 1)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS last_read (
            node_id TEXT PRIMARY KEY,
            last_read_time TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS chat_notifications (
            chat_id TEXT PRIMARY KEY,
            enabled INTEGER DEFAULT 1)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT, channel_index INTEGER, name TEXT, role TEXT,
            has_psk INTEGER, psk_preview TEXT,
            uplink_enabled INTEGER, downlink_enabled INTEGER)""")
        
        try:
            cursor.execute("ALTER TABLE channels ADD COLUMN psk_hash TEXT DEFAULT NULL")
        except Exception:
            pass
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS certificates (
            node_id TEXT PRIMARY KEY,
            valid INTEGER DEFAULT 0, status TEXT DEFAULT 'none',
            public_key TEXT, first_seen TEXT, last_seen TEXT,
            key_changed INTEGER DEFAULT 0, signer TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS network_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT, node_id TEXT,
            num_online_nodes INTEGER, num_total_nodes INTEGER,
            num_packets_tx INTEGER, num_packets_rx INTEGER,
            num_packets_rx_bad INTEGER, num_tx_relay INTEGER)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS node_name_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL, old_name TEXT, new_name TEXT, change_time TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS message_acks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            packet_id INTEGER NOT NULL, node_id TEXT, channel_id TEXT,
            status TEXT NOT NULL, error_reason TEXT,
            sent_at TEXT NOT NULL, acked_at TEXT)""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS discovery_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            dwell_seconds REAL NOT NULL,
            timer_enabled INTEGER NOT NULL DEFAULT 1,
            presets_json TEXT,
            home_lora_b64 TEXT,
            home_channel_b64 TEXT,
            home_preset TEXT,
            current_preset TEXT,
            error TEXT,
            restore_pending INTEGER NOT NULL DEFAULT 0)""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS discovery_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            preset_label TEXT,
            started_at TEXT,
            finished_at TEXT,
            duration_seconds REAL DEFAULT 0,
            packets_rx INTEGER DEFAULT 0,
            packets_bad INTEGER DEFAULT 0,
            packets_dup INTEGER DEFAULT 0,
            nodes_total INTEGER DEFAULT 0,
            nodes_direct INTEGER DEFAULT 0,
            nodes_relayed INTEGER DEFAULT 0,
            avg_snr REAL,
            avg_rssi REAL,
            channel_util REAL,
            air_util_tx REAL,
            live INTEGER DEFAULT 0,
            UNIQUE(session_id, preset))""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS discovery_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            node_id TEXT NOT NULL,
            long_name TEXT,
            short_name TEXT,
            hw_model TEXT,
            role TEXT,
            hops INTEGER,
            direct INTEGER DEFAULT 0,
            packets INTEGER DEFAULT 0,
            snr REAL,
            rssi REAL,
            latitude REAL,
            longitude REAL,
            altitude REAL,
            battery_level INTEGER,
            last_heard TEXT,
            source TEXT DEFAULT 'direct',
            UNIQUE(session_id, preset, node_id))""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS discovery_neighbors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            reporter_id TEXT NOT NULL,
            neighbor_id TEXT NOT NULL,
            snr REAL,
            last_rx_time INTEGER,
            last_heard TEXT,
            UNIQUE(session_id, preset, reporter_id, neighbor_id))""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS discovery_beacons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            from_id TEXT,
            message TEXT,
            offer_channel_name TEXT NOT NULL DEFAULT '',
            offer_channel_psk_b64 TEXT NOT NULL DEFAULT '',
            offer_use_aead INTEGER DEFAULT 0,
            offer_region INTEGER DEFAULT 0,
            offer_preset TEXT NOT NULL DEFAULT '',
            offer_frequency_slot INTEGER DEFAULT 0,
            seen_at TEXT,
            UNIQUE(session_id, preset, from_id, offer_channel_name, offer_preset, offer_region, offer_frequency_slot))""")
        
        # Индексы
        indexes = [
            "CREATE INDEX IF NOT EXISTS idx_packets_ts ON packets(ts)",
            "CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts)",
            "CREATE INDEX IF NOT EXISTS idx_messages_channel_ts ON messages(channel, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_messages_from_to ON messages(from_id, to_id)",
            "CREATE INDEX IF NOT EXISTS idx_messages_from_time ON messages(from_id, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_positions_node ON positions(node_id)",
            "CREATE INDEX IF NOT EXISTS idx_traceroutes_ts ON traceroutes(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_nodes_last_seen ON nodes(last_seen DESC)",
            "CREATE INDEX IF NOT EXISTS idx_telemetry_node_ts ON telemetry(node_id, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_node_name_changes_node_id ON node_name_changes(node_id)",
            "CREATE INDEX IF NOT EXISTS idx_node_name_changes_time ON node_name_changes(change_time DESC)",
            "CREATE INDEX IF NOT EXISTS idx_message_acks_packet_id ON message_acks(packet_id)",
            "CREATE INDEX IF NOT EXISTS idx_message_acks_status ON message_acks(status)",
            "CREATE INDEX IF NOT EXISTS idx_message_acks_acked_at ON message_acks(acked_at)"
        ]
        
        for index in indexes:
            cursor.execute(index)

        # Restore sender ids for old packets that were stored before the
        # fromId fallback existed (raw JSON still has the numeric 'from').
        try:
            backfilled = node_utils.backfill_packet_from_ids(cursor)
            if backfilled:
                print(f"[{now()}] 🧩 Восстановлено from_id пакетов: {backfilled}")
        except Exception as e:
            print(f"[{now()}] ⚠️ Не удалось восстановить from_id пакетов: {e}")

        # Firmware 2.8 derives my_node_num from crc32(public_key).  A node that
        # was already known by its legacy MAC-based id therefore gets a second
        # row after the update.  Merge such rows so chats/nodes do not show the
        # same physical node twice.
        try:
            merged = node_utils.merge_duplicate_identities(cursor)
            if merged:
                print(f"[{now()}] 🔗 Объединено дублей идентичности: {len(merged)}")
        except Exception as e:
            print(f"[{now()}] ⚠️ Не удалось объединить дубли идентичности: {e}")

        db.commit()
        start_cleanup_scheduler()
        
    finally:
        cursor.close()
    
    print("✅ База данных инициализирована")


def _cutoff(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec='seconds')


def cleanup_old_data():
    vacuum_needed = False
    try:
        with get_db() as cur:
            messages_deleted = cur.execute(
                "DELETE FROM messages WHERE ts < ?", (_cutoff(MAX_MESSAGES_AGE_DAYS),)
            ).rowcount
            packets_deleted = cur.execute(
                "DELETE FROM packets WHERE ts < ?", (_cutoff(60),)
            ).rowcount
            traces_deleted = cur.execute(
                "DELETE FROM traceroutes WHERE ts < ?", (_cutoff(14),)
            ).rowcount
            stats_deleted = cur.execute(
                "DELETE FROM network_stats WHERE ts < ?", (_cutoff(30),)
            ).rowcount
            name_changes_deleted = cur.execute(
                "DELETE FROM node_name_changes WHERE change_time < ?", (_cutoff(90),)
            ).rowcount
            telemetry_deleted = cur.execute(
                "DELETE FROM telemetry WHERE ts < ?", (_cutoff(30),)
            ).rowcount
            acks_deleted = cur.execute(
                "DELETE FROM message_acks WHERE acked_at < ?", (_cutoff(30),)
            ).rowcount

            vacuum_needed = messages_deleted > 1000 or packets_deleted > 1000

            if messages_deleted > 0:
                print(f"[{now()}] 🧹 Очистка БД: удалено сообщений={messages_deleted}, "
                      f"пакетов={packets_deleted}, traceroute={traces_deleted}")

    except Exception as e:
        print(f"[{now()}] ❌ Ошибка очистки БД: {e}")
        return

    if vacuum_needed:
        try:
            vacuum_conn = sqlite3.connect(DB_NAME, timeout=20.0)
            vacuum_conn.isolation_level = None
            vacuum_conn.execute("VACUUM")
            vacuum_conn.close()
            print(f"[{now()}] 🧹 VACUUM выполнен")
        except Exception as e:
            print(f"[{now()}] ❌ Ошибка VACUUM: {e}")


def start_cleanup_scheduler():
    def cleanup_loop():
        global running
        while running:
            time.sleep(CLEANUP_INTERVAL_HOURS * 3600)
            if running:
                cleanup_old_data()
    
    cleanup_thread = threading.Thread(target=cleanup_loop, daemon=True)
    cleanup_thread.start()
    print(f"🧹 Запущен планировщик очистки (интервал: {CLEANUP_INTERVAL_HOURS}ч)")


init_db()

bot_thread = bot.start_bot()
if bot_thread:
    graceful.register_thread(bot_thread)
print("🤖 Бот-автоответчик запущен в фоновом потоке")


def log_node_name_change(node_id, old_name, new_name):
    if not node_id or old_name == new_name:
        return
    try:
        with get_db() as cur:
            cur.execute("""
                INSERT INTO node_name_changes (node_id, old_name, new_name, change_time)
                VALUES (?, ?, ?, ?)
            """, (node_id, old_name, new_name, now()))
            print(f"[{now()}] 📝 Записано изменение имени: {old_name} → {new_name} для {node_id}")
    except Exception as e:
        print(f"[ERROR] log_node_name_change: {e}")


def make_json_safe(obj):
    if isinstance(obj, dict):
        return {k: make_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [make_json_safe(v) for v in obj]
    if isinstance(obj, bytes):
        return obj.hex()
    if isinstance(obj, (int, float, str, bool)) or obj is None:
        return obj
    try:
        return str(obj)
    except Exception:
        return None


def update_node_last_seen(node_id, last_heard=None):
    """Отмечает активность узла, сохраняя реальный lastHeard устройства."""
    if not node_id:
        return
    heard_ts = normalize_last_heard(last_heard)
    heard_iso = last_heard_to_iso(last_heard)
    with get_db() as cur:
        row = cur.execute("SELECT last_seen FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        seen = seen_from_heard(row[0] if row else None, heard_iso) or now()
        cur.execute(
            "UPDATE nodes SET last_seen=?, last_heard=MAX(COALESCE(last_heard, 0), COALESCE(?, 0)) WHERE node_id=?",
            (seen, heard_ts, node_id),
        )
        cur.execute("UPDATE certificates SET last_seen = ? WHERE node_id = ?", (now(), node_id))


def update_node_hops(node_id, hops_away):
    """Обновляет hops_away для узла на основе принятого пакета."""
    if not node_id or hops_away is None:
        return
    try:
        hops_away = int(hops_away)
    except (TypeError, ValueError):
        return
    if hops_away < 0:
        return
    with get_db() as cur:
        cur.execute("""
            UPDATE nodes
            SET hops_away = ?, has_hops_away = 1
            WHERE node_id = ?
        """, (hops_away, node_id))


def update_node_signal(node_id, snr=None):
    """Обновляет SNR узла на основе принятого пакета."""
    if not node_id or snr is None:
        return
    try:
        snr = float(snr)
    except (TypeError, ValueError):
        return
    with get_db() as cur:
        cur.execute("UPDATE nodes SET snr = ? WHERE node_id = ?", (snr, node_id))


def get_node_name_from_interface(node_id):
    if not node_id:
        return None, None
    with interface_lock:
        iface = iface_ref[0]
    
    if iface and iface.nodes:
        node_data = iface.nodes.get(node_id, {})
        user = node_data.get('user', {})
        long_name = user.get('longName')
        short_name = user.get('shortName')
        if long_name:
            return long_name, short_name
    return None, None


def should_collect_stats(node_id):
    if not COLLECT_STATS:
        return False
    
    if COLLECT_STATS_ALL_ROLES:
        return True
    
    with get_db() as cur:
        row = cur.execute("SELECT role FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if row and row[0] in ('ROUTER', 'REPEATER'):
            return True
    
    return False


def ensure_node_exists(node_id, last_heard=None):
    if not node_id:
        return
    if app_config.is_ignored_service_node(node_id):
        return
    heard_ts = normalize_last_heard(last_heard)
    heard_iso = last_heard_to_iso(last_heard)
    with get_db() as cur:
        existing = cur.execute("SELECT node_id, long_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if not existing:
            seen = heard_iso or now()
            long_name = node_id
            short_name = node_id[-4:] if len(node_id) > 4 else node_id
            
            interface_long, interface_short = get_node_name_from_interface(node_id)
            if interface_long:
                long_name = interface_long
            if interface_short:
                short_name = interface_short
            
            long_name = validate_node_name(long_name, max_length=63, is_short=False) or node_id
            short_name = validate_node_name(short_name, max_length=4, is_short=True) or (node_id[-4:] if len(node_id) > 4 else node_id)
            
            is_temp_name = (long_name == node_id)
            
            cur.execute("""
                INSERT INTO nodes (node_id, long_name, short_name, first_seen, last_seen, last_heard, temp_name)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (node_id, long_name, short_name, now(), seen, heard_ts, 1 if is_temp_name else 0))
            
            cur.execute("""
                INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
                VALUES (?, 0, 'none', NULL, ?, ?, 0)
            """, (node_id, now(), now()))
            
            print(f"[{now()}] 🆕 НОВАЯ НОДА: {long_name} ({short_name}) ID: {node_id}")
            
            try:
                ws_module.notify_node_update({
                    'node_id': node_id,
                    'long_name': long_name,
                    'short_name': short_name,
                    'hw_model': '',
                    'role': 'CLIENT',
                    'last_seen': seen,
                    'firmware_version': None,
                    'is_new': True,
                    'is_temp_name': is_temp_name
                })
            except Exception as e:
                pass
            
            if DEBUG_PACKETS:
                print(f"[DEBUG] Создан новый узел: {node_id} -> {long_name} ({short_name})")
        else:
            seen_row = cur.execute("SELECT last_seen FROM nodes WHERE node_id=?", (node_id,)).fetchone()
            seen = seen_from_heard(seen_row[0] if seen_row else None, heard_iso) or now()
            cur.execute(
                "UPDATE nodes SET last_seen=?, last_heard=MAX(COALESCE(last_heard, 0), COALESCE(?, 0)) WHERE node_id=?",
                (seen, heard_ts, node_id),
            )
            cur.execute("UPDATE certificates SET last_seen = ? WHERE node_id = ?", (now(), node_id))
            
            if existing[1] and existing[1] == node_id:
                interface_long, interface_short = get_node_name_from_interface(node_id)
                if interface_long and interface_long != node_id:
                    old_name = existing[1]
                    
                    new_long_name = validate_node_name(interface_long, max_length=63, is_short=False) or node_id
                    short_name = validate_node_name(interface_short, max_length=4, is_short=True) or (node_id[-4:] if len(node_id) > 4 else node_id)
                    
                    cur.execute("""
                        UPDATE nodes 
                        SET long_name = ?, short_name = ?, last_seen = ?, temp_name = 0
                        WHERE node_id = ?
                    """, (new_long_name, short_name, seen, node_id))
                    
                    print(f"[{now()}] 🆕 Узел получил реальное имя: {new_long_name} ({short_name}) ID: {node_id}")
                    
                    try:
                        ws_module.notify_node_update({
                            'node_id': node_id,
                            'long_name': new_long_name,
                            'short_name': short_name,
                            'last_seen': seen,
                            'first_real_name': True,
                            'old_name': old_name
                        })
                    except Exception as e:
                        pass


def upsert_node(node_id, user_data, last_heard=None):
    if not node_id:
        return
    if app_config.is_ignored_service_node(node_id):
        return
    
    heard_ts = normalize_last_heard(last_heard)
    heard_iso = last_heard_to_iso(last_heard)
    
    with get_db() as cur:
        existing = cur.execute("""
            SELECT node_id, long_name, short_name, role, hw_model, 
                   firmware_version, first_seen, temp_name, last_seen
            FROM nodes WHERE node_id = ?
        """, (node_id,)).fetchone()
        
        first_seen = existing[6] if existing and len(existing) > 6 else now()
        old_long_name = existing[1] if existing and len(existing) > 1 else None
        prev_temp_name = existing[7] if existing and len(existing) > 7 else None
        current_seen = existing[8] if existing and len(existing) > 8 else None
        update_seen = seen_from_heard(current_seen, heard_iso)
        
        existing_long = existing[1] if existing and len(existing) > 1 else None
        existing_short = existing[2] if existing and len(existing) > 2 else None
        existing_role = existing[3] if existing and len(existing) > 3 else None
        existing_hw = existing[4] if existing and len(existing) > 4 else None
        default_short = node_id[-4:] if len(node_id) > 4 else node_id
        
        # Берём имя только из валидного пакета (NodeInfo/user_data).
        # Если поле отсутствует, сохраняем уже известное значение, чтобы
        # частичный/служебный пакет не затёр реальное имя.
        raw_long_name = user_data.get('longName') or user_data.get('long_name')
        raw_short_name = user_data.get('shortName') or user_data.get('short_name')
        
        if raw_long_name:
            long_name = validate_node_name(raw_long_name, max_length=63, is_short=False) or node_id
        else:
            long_name = existing_long or node_id
        if raw_short_name:
            short_name = validate_node_name(raw_short_name, max_length=4, is_short=True) or default_short
        else:
            short_name = existing_short or default_short
        
        incoming_hw = user_data.get('hwModel') or user_data.get('hw_model')
        if incoming_hw and str(incoming_hw).strip().upper() not in ('', 'UNSET', 'UNKNOWN'):
            hw_model = incoming_hw
        else:
            hw_model = existing_hw or ''
        incoming_role = user_data.get('role')
        role = incoming_role or existing_role or 'CLIENT'
        firmware_version = user_data.get('firmwareVersion') or None
        if firmware_version in ('', '0.0.0'):
            firmware_version = None
        
        if long_name == node_id:
            interface_long, interface_short = get_node_name_from_interface(node_id)
            if interface_long and interface_long != node_id:
                long_name = validate_node_name(interface_long, max_length=63, is_short=False) or node_id
            if interface_short:
                short_name = validate_node_name(interface_short, max_length=4, is_short=True) or default_short

        # Не затирать уже известное реальное имя дефолтной заглушкой
        # ("Meshtastic xxxx" / "!id"), которая приходит из NodeDB до NodeInfo.
        existing_is_real = bool(existing_long) and not is_default_node_name(node_id, existing_long) and existing_long != node_id
        if is_default_node_name(node_id, long_name) and existing_is_real:
            long_name = existing_long
            if existing_short:
                short_name = existing_short

        desired_temp_name = 1 if is_default_node_name(node_id, long_name) else 0
        cur.execute("""
            INSERT INTO nodes (
                node_id, long_name, short_name, hw_model, role, 
                firmware_version, first_seen, last_seen, last_heard, temp_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                long_name = CASE WHEN excluded.long_name != node_id THEN excluded.long_name ELSE long_name END,
                short_name = excluded.short_name,
                hw_model = excluded.hw_model,
                role = excluded.role,
                firmware_version = COALESCE(excluded.firmware_version, nodes.firmware_version),
                last_seen = CASE
                    WHEN ? IS NULL THEN nodes.last_seen
                    WHEN ? > nodes.last_seen THEN ?
                    ELSE nodes.last_seen
                END,
                last_heard = MAX(COALESCE(nodes.last_heard, 0), COALESCE(?, 0)),
                temp_name = ?
        """, (
            node_id, long_name, short_name, hw_model, role, firmware_version,
            first_seen, heard_iso or now(), heard_ts, desired_temp_name,
            update_seen, update_seen, update_seen, heard_ts,
            desired_temp_name,
        ))
        
        # Определяем, является ли это реальным изменением имени
        old_is_real = bool(old_long_name) and not is_default_node_name(node_id, old_long_name) and old_long_name != node_id
        new_is_real = bool(long_name) and not is_default_node_name(node_id, long_name) and long_name != node_id
        is_real_change = old_is_real and new_is_real and long_name != old_long_name
        
        # Первое получение реального имени (в т.ч. вместо дефолтного Meshtastic xxxx)
        old_is_default = bool(old_long_name) and (old_long_name == node_id or is_default_node_name(node_id, old_long_name))
        is_first_real_name = new_is_real and old_is_default
        
        if is_real_change:
            # Реальное изменение имени существующего узла - записываем в историю!
            print(f"[{now()}] ✏️ ИЗМЕНЕНО ИМЯ УЗЛА: {old_long_name} → {long_name} ID: {node_id}")
            log_node_name_change(node_id, old_long_name, long_name)
            
            try:
                ws_module.notify_node_update({
                    'node_id': node_id,
                    'long_name': long_name,
                    'short_name': short_name,
                    'last_seen': update_seen or current_seen or now(),
                    'name_changed': True,
                    'old_name': old_long_name
                })
            except Exception as e:
                pass
                
        elif is_first_real_name:
            # Первое получение реального имени - НЕ ЗАПИСЫВАЕМ в историю изменений!
            print(f"[{now()}] 🆕 Узел получил реальное имя: {long_name} (было временное {old_long_name}) ID: {node_id}")
            
            try:
                ws_module.notify_node_update({
                    'node_id': node_id,
                    'long_name': long_name,
                    'short_name': short_name,
                    'last_seen': update_seen or current_seen or now(),
                    'first_real_name': True,
                    'old_name': old_long_name
                })
            except Exception as e:
                pass
        
        cur.execute("""
            INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
            VALUES (?, 0, 'none', NULL, ?, ?, 0)
        """, (node_id, now(), now()))


def get_name(node_id):
    if not node_id:
        return "?"
    iface = iface_ref[0]
    if iface:
        n = (iface.nodes or {}).get(node_id, {})
        name = n.get('user', {}).get('longName')
        if name: 
            return name
    with get_db() as cur:
        row = cur.execute("SELECT long_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if row and row[0] and row[0] != node_id:
            return row[0]
        row = cur.execute("SELECT short_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if row and row[0]:
            return row[0]
        return node_id[-4:] if len(node_id) > 4 else node_id


def get_my_id():
    with interface_lock:
        iface = iface_ref[0]
    
    if iface and iface.myInfo:
        return '!' + format(iface.myInfo.my_node_num, 'x')
    return None


def _send_text_now(text: str, dest: str, channel: int = 0, want_ack: bool = True,
                   reply_id=None, hop_limit=None, retry_count: int = 0) -> Dict[str, Any]:
    with interface_lock:
        iface = iface_ref[0]
    
    if not iface:
        return {'ok': False, 'error': 'radio offline', 'packet_id': None}
    
    if not text or len(text) == 0:
        return {'ok': False, 'error': 'empty message', 'packet_id': None}
    
    if len(text.encode('utf-8')) > MAX_MESSAGE_LENGTH:
        return {'ok': False, 'error': f'Text too long (max {MAX_MESSAGE_LENGTH} bytes UTF-8)', 'packet_id': None}
    
    is_broadcast = dest == 'broadcast' or dest == ''
    is_channel = dest.startswith('#')
    is_private = dest.startswith('!')
    
    if is_channel:
        try:
            channel_idx = int(dest[1:])
            if not validate_channel_index(channel_idx):
                return {'ok': False, 'error': f'Channel index must be 0-{MAX_CHANNEL_INDEX}', 'packet_id': None}
        except ValueError:
            return {'ok': False, 'error': 'Invalid channel format', 'packet_id': None}
    
    if is_broadcast:
        destination = BROADCAST_NUM
        channel_idx = 0
        display_dest = 'broadcast'
    elif is_channel:
        destination = BROADCAST_NUM
        channel_idx = int(dest[1:])
        display_dest = dest
    else:
        clean_dest = dest.replace('!', '')
        try:
            destination = int(clean_dest, 16)
        except ValueError:
            return {'ok': False, 'error': 'Invalid node ID format', 'packet_id': None}
        channel_idx = channel
        display_dest = dest
    
    try:
        result = iface.sendText(
            text=text,
            destinationId=destination,
            wantAck=want_ack,
            wantResponse=False,
            channelIndex=channel_idx,
            replyId=reply_id,
            hopLimit=hop_limit
        )
    except Exception as e:
        print(f"[ERROR] send_text_with_ack: {e}")
        return {'ok': False, 'error': str(e), 'packet_id': None}

    try:
        packet_id = result.id if hasattr(result, 'id') else None
        
        ts = now()
        my_id = get_my_id() or ('!' + format(iface.myInfo.my_node_num, 'x') if iface.myInfo else 'me')
        
        with get_db() as cur:
            if is_channel:
                cur.execute("""
                    INSERT INTO messages (ts, from_id, to_id, text, outgoing, hops_away, channel, packet_id, delivery_status, reply_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (ts, my_id, f"#{channel_idx}", text, 1, 0, channel_idx, packet_id, 'SENDING', reply_id))
            else:
                cur.execute("""
                    INSERT INTO messages (ts, from_id, to_id, text, outgoing, hops_away, channel, packet_id, delivery_status, reply_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (ts, my_id, display_dest, text, 1, 0, channel_idx, packet_id, 'SENDING', reply_id))
            
            message_id = cur.lastrowid
        
        registered = False
        if want_ack and packet_id and hasattr(result, 'id'):
            registered = ack_nak.register_pending_ack(
                request_id=result.id,
                packet_id=packet_id,
                dest=display_dest,
                channel_id=display_dest,
                message_id=message_id,
                retry_count=retry_count
            )
        
        if want_ack and not registered:
            with get_db() as cur:
                cur.execute(
                    "UPDATE messages SET delivery_status='SENT' WHERE id=?", (message_id,)
                )

        print(f"[ACK2.8] sent packet_id={packet_id} request_id={getattr(result, 'id', None)} dest={display_dest} channel={channel_idx} want_ack={want_ack} registered={registered}")

        # Отправленное из UI сообщение тоже анонсируем по WebSocket после
        # commit, чтобы счётчик и другие открытые вкладки обновились сразу.
        try:
            ws_module.notify_new_message({
                'id': message_id,
                'ts': ts,
                'from_id': my_id,
                'to_id': display_dest,
                'text': text,
                'outgoing': 1,
                'hops_away': 0,
                'channel': channel_idx,
                'from_name': get_name(my_id) if my_id else 'me',
                'packet_id': packet_id,
                'reply_id': reply_id,
                'delivery_status': 'SENDING' if registered else 'SENT'
            })
        except Exception:
            pass
        
        return {
            'ok': True,
            'packet_id': packet_id,
            'message_id': message_id,
            'request_id': result.id if hasattr(result, 'id') else None,
            'status': 'SENDING' if registered else 'SENT'
        }
        
    except Exception as e:
        print(f"[ERROR] send_text_with_ack (после отправки): {e}")
        return {
            'ok': True,
            'warning': str(e),
            'packet_id': result.id if hasattr(result, 'id') else None,
            'status': 'SENT'
        }


def send_text_with_ack(text: str, dest: str, channel: int = 0, want_ack: bool = True,
                       reply_id=None, hop_limit=None, retry_count: int = 0,
                       _wait: bool = True, _timeout: float = 30.0) -> Dict[str, Any]:
    """
    Отправка текста через очередь с минимальным интервалом между отправками.

    Прошивка отклоняет TEXT_MESSAGE_APP чаще чем раз в 2 секунды
    (RATE_LIMIT_EXCEEDED), поэтому очередь сериализует отправки.
    Для HTTP API используйте небольшой _timeout: при переполнении очереди
    задача остаётся в очереди, а вызывающий получает queued=True.
    """
    def job():
        return _send_text_now(
            text=text, dest=dest, channel=channel, want_ack=want_ack,
            reply_id=reply_id, hop_limit=hop_limit, retry_count=retry_count,
        )

    return message_queue.default_queue.enqueue(job, wait=_wait, timeout=_timeout)


def retry_nak_message(ack_data, retry_count):
    """Повторная отправка сообщения, получившего NAK."""
    message_id = ack_data.get('message_id')
    dest = ack_data.get('dest') or 'broadcast'
    channel = 0
    if dest.startswith('#'):
        try:
            channel = int(dest[1:])
        except ValueError:
            channel = 0
        dest = 'broadcast'

    with get_db() as cur:
        row = cur.execute(
            "SELECT text FROM messages WHERE id=?", (message_id,)
        ).fetchone()
    if not row or not row[0]:
        print(f"[ACK/NAK] Нет текста сообщения {message_id} для повтора")
        return None

    return send_text_with_ack(
        row[0], dest, channel=channel, want_ack=True,
        retry_count=retry_count, _wait=False
    )


ack_nak.set_retry_callback(retry_nak_message)


def onReceive(packet, interface):
    # Пассивный приём Mesh Beacon для вкладки «Маяк» — всегда, в том числе
    # вне сканирования. Ничего в эфир не отправляет.
    try:
        discovery.record_beacon_packet(packet)
    except Exception as e:
        print(f"[Beacon] record hook error: {e}")

    # Во время сканирования MESH пакеты публичного эфира идут только в
    # коллектор скана и не засоряют чаты/статистику основной сети.
    try:
        if discovery.is_scanning():
            discovery.on_packet(packet)
            return
    except Exception as e:
        print(f"[Discovery] onReceive hook error: {e}")
    ts = now()
    from_id = packet.get('fromId') or node_utils.node_num_to_id(packet.get('from'))
    to_id = packet.get('toId') or node_utils.node_num_to_id(packet.get('to'), is_dest=True)
    
    decoded = packet.get('decoded', {})
    portnum = decoded.get('portnum', 'UNKNOWN')
    
    # On the very first NODEINFO packet the library cannot map the sender to an
    # id yet (the node isn't in its DB), so fall back to the id from the payload.
    if not from_id and portnum == 'NODEINFO_APP':
        from_id = (decoded.get('user') or {}).get('id') or ''
    
    channel = packet.get('channel', 0)
    if channel is None:
        channel = 0
    
    actual_hops = get_actual_hops(packet)
    packet_id = packet.get('id', 0)
    
    hop_start = packet.get('hopStart', 0)
    hop_limit = packet.get('hopLimit', 0)
    is_broadcast = to_id in ('broadcast', '^all', '') or to_id is None

    # 2.8: XEdDSA-подпись Data, ack_proof в ответах ROUTING_APP и PKI-шифрование.
    security = node_utils.extract_packet_security(decoded, packet)
    signature = security['signature']
    ack_proof = security['ack_proof']
    pki_encrypted = 1 if security['pki_encrypted'] else 0
    # 2.8.5: младший байт ID ретранслятора и признак приёма через MQTT.
    relay_node = extract_packet_relay_node(packet)
    if packet.get('viaMqtt') and from_id:
        update_node_via_mqtt(from_id, True)

    if from_id:
        update_node_last_seen(from_id, packet.get('rxTime'))
        ensure_node_exists(from_id, packet.get('rxTime'))
        update_node_hops(from_id, actual_hops)
        update_node_signal(from_id, packet.get('rxSnr'))
    
    if to_id and not is_broadcast:
        update_node_last_seen(to_id, packet.get('rxTime'))
        ensure_node_exists(to_id, packet.get('rxTime'))

    new_message_payload = None
    with get_db() as cur:
        cur.execute("""INSERT INTO packets
            (ts,from_id,to_id,portnum,hops_away,snr,rssi,raw,signature,ack_proof,pki_encrypted,relay_node)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ts, from_id, to_id, portnum,
             actual_hops,
             packet.get('rxSnr'), packet.get('rxRssi'),
             json.dumps(make_json_safe(packet)),
             signature or None, ack_proof or None, pki_encrypted, relay_node))

        if portnum == 'TEXT_MESSAGE_APP':
            text = decoded.get('text', '')
            
            if channel > 0:
                display_to_id = f"#{channel}"
            elif is_broadcast or to_id in ('broadcast', '^all', ''):
                display_to_id = 'broadcast'
            else:
                display_to_id = to_id
            
            cur.execute("""
                INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel,packet_id,delivery_status,reply_id,relay_node)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (ts, from_id, display_to_id, text, 0, actual_hops, channel, packet_id, 'DELIVERED',
                   decoded.get('replyId') or (decoded.get('data') or {}).get('replyId'), relay_node))
            
            hops_text = get_hops_text(actual_hops)
            from_name = get_name(from_id) if from_id else "?"
            to_name = get_name(to_id) if to_id else "broadcast"
            
            if channel > 0:
                print(f"[{ts}] 💬 [{from_name} → канал #{channel}]: {text[:100]}")
            else:
                print(f"[{ts}] 💬 {from_name} → {to_name} [{hops_text}]: {text[:100]}")
            
            new_message_payload = {
                'id': None,
                'ts': ts,
                'from_id': from_id,
                'to_id': display_to_id,
                'text': text,
                'outgoing': 0,
                'hops_away': actual_hops,
                'channel': channel,
                'from_name': from_name,
                'packet_id': packet_id,
                'reply_id': decoded.get('replyId') or (decoded.get('data') or {}).get('replyId'),
                'delivery_status': 'DELIVERED',
                'relay_node': relay_node
            }

        elif portnum == 'POSITION_APP':
            if should_collect_stats(from_id):
                pos = decoded.get('position', {})
                lat, lon = pos.get('latitude'), pos.get('longitude')
                if lat is not None and lon is not None and not (lat == 0 and lon == 0):
                    cur.execute("INSERT INTO positions (ts,node_id,latitude,longitude,altitude,source) VALUES (?,?,?,?,?,?)",
                        (ts, from_id, lat, lon, pos.get('altitude',0), pos.get('locationSource', '')))
                    print(f"[{ts}] 📍 {get_name(from_id) if from_id else '?'}: {lat:.5f}, {lon:.5f}")
                    update_node_from_position(from_id, {
                        'latitude': lat,
                        'longitude': lon,
                        'altitude': pos.get('altitude', 0)
                    })

        elif portnum == 'TELEMETRY_APP':
            if should_collect_stats(from_id):
                dm = decoded.get('telemetry', {}).get('deviceMetrics', {})
                env = decoded.get('telemetry', {}).get('environmentMetrics', {})
                
                telemetry_data = {}
                
                if dm.get('batteryLevel') is not None:
                    telemetry_data['battery_level'] = dm.get('batteryLevel')
                    telemetry_data['voltage'] = dm.get('voltage')
                    telemetry_data['channel_utilization'] = dm.get('channelUtilization')
                    telemetry_data['air_util_tx'] = dm.get('airUtilTx')
                    telemetry_data['uptime_seconds'] = dm.get('uptimeSeconds')
                    
                    cur.execute("""
                        INSERT INTO telemetry (
                            ts, node_id, battery_level, voltage, channel_util, air_util_tx, uptime_secs,
                            temperature, humidity, pressure, snr, rssi, hop_start, hop_limit
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        ts, from_id, 
                        dm.get('batteryLevel'), dm.get('voltage'),
                        dm.get('channelUtilization'), dm.get('airUtilTx'), dm.get('uptimeSeconds'),
                        env.get('temperature'), env.get('relative_humidity'), env.get('barometric_pressure'),
                        packet.get('rxSnr'), packet.get('rxRssi'),
                        hop_start, hop_limit
                    ))
                    
                    print(f"[{ts}] 🔋 {get_name(from_id) if from_id else '?'}: "
                          f"{dm.get('batteryLevel')}%, {dm.get('voltage')}V")
                    
                    update_node_from_telemetry(from_id, telemetry_data)
                
                if env:
                    temp = env.get('temperature')
                    humidity = env.get('relative_humidity')
                    pressure = env.get('barometric_pressure')
                    if temp is not None or humidity is not None:
                        print(f"[{ts}] 🌡️ {get_name(from_id) if from_id else '?'}: "
                              f"{temp}°C, {humidity}% влажн., {pressure} hPa")
                        
                        update_node_from_telemetry(from_id, {
                            'temperature': temp,
                            'humidity': humidity,
                            'pressure': pressure
                        })

        elif portnum == 'NODEINFO_APP':
            user = decoded.get('user', {})
            
            with get_db() as cur:
                existing = cur.execute("SELECT long_name, temp_name FROM nodes WHERE node_id=?", (from_id,)).fetchone()
                old_name = existing[0] if existing else None
                was_temp = existing[1] if existing and len(existing) > 1 else 1
            
            upsert_node(from_id, user)
            
            with get_db() as cur:
                updated = cur.execute("SELECT long_name, temp_name FROM nodes WHERE node_id=?", (from_id,)).fetchone()
                current_name = updated[0] if updated else user.get('longName', from_id)
                is_temp_now = updated[1] if updated and len(updated) > 1 else 0
            
            if not existing:
                print(f"[{ts}] 🆕 НОВАЯ НОДА: {user.get('longName')} [{user.get('hwModel')}]")
            elif was_temp == 1 and is_temp_now == 0:
                print(f"[{ts}] 🆕 Узел получил реальное имя: {user.get('longName')} [{user.get('hwModel')}]")
            elif old_name and old_name != user.get('longName') and old_name != from_id and current_name != from_id:
                print(f"[{ts}] ✏️ ИЗМЕНЕНО ИМЯ УЗЛА: {old_name} → {user.get('longName')} ID: {from_id}")
            
            public_key = user.get('publicKey', '')
            # Версия прошивки не передаётся в NodeInfo. Для своей ноды её
            # берём из DeviceMetadata (iface.metadata), для остальных —
            # оставляем неизвестной, а не подставляем 0.0.0.
            firmware_version = decoded.get('firmwareVersion') or None
            update_certificate(from_id, public_key, firmware_version)
            
            status = check_certificate_status(from_id, public_key, firmware_version)
            status_emoji = '🟢' if status == 'verified' else '🔴' if status == 'changed' else '🟡' if status == 'old_firmware' else '⚪'
            print(f"[{ts}] 👤 {user.get('longName')} [{user.get('hwModel')}] {status_emoji} PKI: {status}")

        elif portnum == 'LOCAL_STATS_APP':
            if should_collect_stats(from_id):
                stats = decoded.get('localStats', {})
                if stats:
                    cur.execute("""
                        INSERT INTO network_stats (ts, node_id, num_online_nodes, num_total_nodes,
                                                   num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        ts, from_id,
                        stats.get('num_online_nodes', 0),
                        stats.get('num_total_nodes', 0),
                        stats.get('num_packets_tx', 0),
                        stats.get('num_packets_rx', 0),
                        stats.get('num_packets_rx_bad', 0),
                        stats.get('num_tx_relay', 0)
                    ))
                    print(f"[{ts}] 📊 Статистика от {get_name(from_id) if from_id else '?'}: "
                          f"TX={stats.get('num_packets_tx', 0)}, RX={stats.get('num_packets_rx', 0)}")
                    
                    try:
                        ws_module.notify_stats_update({
                            'ts': ts,
                            'node_id': from_id,
                            'num_packets_tx': stats.get('num_packets_tx', 0),
                            'num_packets_rx': stats.get('num_packets_rx', 0),
                            'num_packets_rx_bad': stats.get('num_packets_rx_bad', 0),
                            'num_tx_relay': stats.get('num_tx_relay', 0)
                        })
                    except Exception:
                        pass

        elif portnum == 'ROUTING_APP' or portnum == 'TRACEROUTE_APP':
            if portnum == 'ROUTING_APP':
                routing = decoded.get('routing') or {}
                request_id = decoded.get('requestId')
                if request_id in (None, '') and isinstance(routing, dict):
                    request_id = routing.get('requestId')
                error_reason = routing.get('errorReason') if isinstance(routing, dict) else None
                is_trace = isinstance(routing, dict) and 'traceRouteResponse' in routing
                # Диагностическую строку пишем только при включённой отладке
                # пакетов, для traceRoute и для NAK/ошибок. Обычные служебные
                # self-ACK без pending не засоряют лог.
                if DEBUG_PACKETS or is_trace or error_reason not in (None, '', 'NONE', 0):
                    print(
                        f"[ROUTING_DEBUG] from={from_id} to={to_id} req={request_id} "
                        f"err={error_reason} ch={packet.get('channel')} id={packet.get('id')} "
                        f"trace={is_trace} rx_snr={packet.get('rxSnr')} rx_rssi={packet.get('rxRssi')}"
                    )
                # ACK/NAK приходят как ROUTING_APP (без traceRouteResponse).
                if isinstance(routing, dict) and not is_trace:
                    try:
                        ack_nak.on_ack_nak(packet)
                    except Exception as e:
                        print(f"[ACK/NAK ERROR] routing dispatch: {e}")
                    # 2.8.5: ретранслятор ACK для исходящего сообщения.
                    if relay_node is not None and request_id:
                        cur.execute("UPDATE messages SET relay_node = ? WHERE packet_id = ? AND outgoing = 1",
                                    (relay_node, request_id))
            trace_module.process_packet(packet, ts, from_id, to_id, decoded, cur)

        else:
            from_name = get_name(from_id) if from_id else "?"
            print(f"[{ts}] 📦 {from_name} → {portnum}")

    # Сообщаем UI только после commit: иначе браузер сразу запросит /api/data
    # и увидит старый счётчик, пока транзакция ещё не зафиксирована.
    if new_message_payload is not None:
        try:
            ws_module.notify_new_message(new_message_payload)
        except Exception:
            pass


def onConnection(interface, topic=pub.AUTO_TOPIC):
    # После --reset-nodedb библиотека может быстро переподключить TCP и
    # прислать connection.established до реальной перезагрузки ноды.
    # Такое событие откладываем, чтобы не загружать каналы/не писать
    # «Подключено» раньше времени.
    if node_utils.defer_connection_during_nodedb_reset(interface):
        return
    with interface_lock:
        # Событие от старого (уже закрытого) интерфейса не должно перетирать
        # состояние актуального подключения.
        if current_interface is not None and interface is not current_interface:
            return
        iface_ref[0] = interface
    nodes = interface.nodes or {}
    with get_db() as cur:
        for nid, n in nodes.items():
            if app_config.is_ignored_service_node(nid):
                continue
            if n.get('user'): 
                existing = cur.execute("SELECT node_id, temp_name FROM nodes WHERE node_id=?", (nid,)).fetchone()
                was_temp = existing[1] if existing and len(existing) > 1 else 1
                
                upsert_node(nid, n['user'], last_heard=n.get('lastHeard'))
                
                user = n.get('user', {})
                heard_seen = last_heard_to_iso(n.get('lastHeard')) or now()
                
                if not existing:
                    try:
                        ws_module.notify_node_update({
                            'node_id': nid,
                            'long_name': user.get('longName', ''),
                            'short_name': user.get('shortName', ''),
                            'hw_model': user.get('hwModel', ''),
                            'role': user.get('role', 'CLIENT'),
                            'last_seen': heard_seen,
                            'firmware_version': n.get('firmwareVersion'),
                            'is_new': True
                        })
                    except Exception as e:
                        pass
                elif was_temp == 1:
                    try:
                        ws_module.notify_node_update({
                            'node_id': nid,
                            'long_name': user.get('longName', ''),
                            'short_name': user.get('shortName', ''),
                            'hw_model': user.get('hwModel', ''),
                            'role': user.get('role', 'CLIENT'),
                            'last_seen': heard_seen,
                            'firmware_version': n.get('firmwareVersion'),
                            'first_real_name': True
                        })
                    except Exception as e:
                        pass
                
                public_key = user.get('publicKey', '')
                firmware_version = n.get('firmwareVersion') or None
                update_certificate(nid, public_key, firmware_version)
            else:
                ensure_node_exists(nid, last_heard=n.get('lastHeard'))
                cur.execute("""
                    INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
                    VALUES (?, 0, 'none', NULL, ?, ?, 0)
                """, (nid, now(), now()))

            cur.execute("UPDATE nodes SET via_mqtt = ? WHERE node_id = ?",
                        (1 if n.get('viaMqtt') else 0, nid))

            pos = n.get('position', {})
            if (pos.get('latitude') is not None and pos.get('longitude') is not None
                    and not (pos.get('latitude') == 0 and pos.get('longitude') == 0)
                    and should_collect_stats(nid)):
                cur.execute("INSERT OR IGNORE INTO positions (ts,node_id,latitude,longitude,altitude,source) VALUES (?,?,?,?,?,?)",
                    (now(), nid, pos['latitude'], pos.get('longitude',0),
                     pos.get('altitude',0), pos.get('locationSource','')))
                update_node_from_position(nid, {
                    'latitude': pos['latitude'],
                    'longitude': pos.get('longitude', 0),
                    'altitude': pos.get('altitude', 0)
                })
            
            tele = n.get('telemetry', {})
            if tele:
                dm = tele.get('deviceMetrics', {})
                env = tele.get('environmentMetrics', {})
                telemetry_data = {}
                if dm.get('batteryLevel') is not None:
                    telemetry_data['battery_level'] = dm.get('batteryLevel')
                    telemetry_data['voltage'] = dm.get('voltage')
                    telemetry_data['channel_utilization'] = dm.get('channelUtilization')
                    telemetry_data['air_util_tx'] = dm.get('airUtilTx')
                if env.get('temperature') is not None:
                    telemetry_data['temperature'] = env.get('temperature')
                    telemetry_data['humidity'] = env.get('relative_humidity')
                    telemetry_data['pressure'] = env.get('barometric_pressure')
                if telemetry_data:
                    update_node_from_telemetry(nid, telemetry_data)

            db.commit()
    
    print("📻 Загрузка информации о каналах...")
    load_channels_from_interface(interface)
    channels_loaded.set()

    # Версия прошивки есть только у локального устройства — она приходит
    # в DeviceMetadata (iface.metadata), а не в NodeInfo.
    sync_my_firmware_version()
    schedule_firmware_sync()

    interface_ready.set()
    try:
        discovery.on_connection(interface)
    except Exception as e:
        print(f"⚠️ Сканирование MESH: восстановление после подключения: {e}")
    try:
        display_mirror.on_interface_ready()
    except Exception as e:
        print(f"⚠️ Зеркало экрана: {e}")
    print(f"✅ Подключено | узлов: {len(nodes)} | БД: {DB_NAME}")
    print(f"🌐 API слушает на порту {API_PORT}\n")


def onDisconnect(interface, topic=pub.AUTO_TOPIC):
    with interface_lock:
        # Событие потери связи от старого интерфейса игнорируем, если уже
        # работает новое подключение.
        if current_interface is not None and interface is not None and interface is not current_interface:
            return
    print(f"⚠️ Отключение от устройства, пытаемся переподключиться...")
    interface_ready.clear()
    try:
        display_mirror.on_interface_lost()
    except Exception:
        pass
    with interface_lock:
        if current_interface is None or interface is current_interface:
            iface_ref[0] = None


def close_interface_safe():
    global current_interface
    with interface_lock:
        old_interface = current_interface
        current_interface = None
        iface_ref[0] = None
    if old_interface:
        try:
            print("  Закрытие старого интерфейса...")
            old_interface.close()
        except Exception as e:
            print(f"  Ошибка при закрытии интерфейса: {e}")
    time.sleep(0.5)


def connect_to_device():
    retry_count = 0
    current_delay = INITIAL_RECONNECT_DELAY
    
    while graceful.running:
        try:
            interface_ready.clear()
            close_interface_safe()
            
            if MODE == 'usb':
                print(f"🔌 Подключаемся к USB порту {USB_PORT} (попытка {retry_count + 1})...")
                interface = meshtastic.serial_interface.SerialInterface(USB_PORT)
            else:
                print(f"🔌 Подключаемся к TCP {TCP_HOST}:{TCP_PORT} (попытка {retry_count + 1})...")
                interface = meshtastic.tcp_interface.TCPInterface(TCP_HOST, TCP_PORT)
            
            with interface_lock:
                current_interface = interface
                iface_ref[0] = interface
            
            if interface_ready.wait(timeout=30):
                print("✅ Устройство подключено и готово")
                retry_count = 0
                current_delay = INITIAL_RECONNECT_DELAY
                return interface
            else:
                print("❌ Таймаут ожидания подключения")
                interface_ready.clear()
                close_interface_safe()
                
        except Exception as e:
            print(f"❌ Ошибка подключения: {e}")
            close_interface_safe()
        
        retry_count += 1
        current_delay = min(current_delay * RECONNECT_BACKOFF_MULTIPLIER, MAX_RECONNECT_DELAY)
        
        if graceful.running:
            print(f"Повторная попытка через {current_delay} секунд...")
            if graceful.shutdown_event.wait(current_delay):
                print("Завершение по запросу...")
                break
            time.sleep(0)
    
    return None


def _normalize_firmware_version(version):
    """0.0.0 / пустая строка означают «версия неизвестна», а не старую прошивку."""
    if not version:
        return None
    version = str(version).strip()
    if version in ('', '0.0.0', '0.0.0.0', 'unknown'):
        return None
    return version


def get_interface_firmware_version():
    """Версия прошивки локального устройства из DeviceMetadata."""
    with interface_lock:
        iface = iface_ref[0]
    if not iface:
        return None
    metadata = getattr(iface, 'metadata', None)
    if metadata is None:
        return None
    version = getattr(metadata, 'firmware_version', None)
    if not version and isinstance(metadata, dict):
        version = metadata.get('firmwareVersion') or metadata.get('firmware_version')
    return _normalize_firmware_version(version)


_last_fw_sync = None


def sync_my_firmware_version(force=False):
    """Записывает версию прошивки своей ноды и обновляет её PKI-статус."""
    global _last_fw_sync
    my_id = get_my_id()
    version = get_interface_firmware_version()
    if not my_id or not version:
        return False
    if not force and _last_fw_sync == (my_id, version):
        return True

    with get_db() as cur:
        row = cur.execute(
            "SELECT firmware_version, public_key FROM nodes WHERE node_id=?",
            (my_id,)
        ).fetchone()
        cert = cur.execute(
            "SELECT public_key FROM certificates WHERE node_id=?", (my_id,)
        ).fetchone()

    if not row:
        ensure_node_exists(my_id)
        with get_db() as cur:
            row = cur.execute(
                "SELECT firmware_version, public_key FROM nodes WHERE node_id=?",
                (my_id,)
            ).fetchone()
            cert = cur.execute(
                "SELECT public_key FROM certificates WHERE node_id=?", (my_id,)
            ).fetchone()

    old_version = row[0] if row else None
    public_key = (row[1] if row else '') or (cert[0] if cert else '') or ''
    update_certificate(my_id, public_key, version)
    _last_fw_sync = (my_id, version)
    if old_version != version:
        print(f"[{now()}] 🔧 Прошивка своей ноды: {version}")
    return True


def schedule_firmware_sync():
    """DeviceMetadata может прийти чуть позже события connection.established."""
    def worker():
        for _ in range(30):
            if not running:
                return
            if sync_my_firmware_version():
                return
            time.sleep(2)

    threading.Thread(target=worker, daemon=True, name="FirmwareSync").start()


def check_certificate_status(node_id, public_key, firmware_version=None):
    version = _normalize_firmware_version(firmware_version)
    if version:
        try:
            ver_parts = version.split('.')
            major = int(ver_parts[0]) if len(ver_parts) > 0 else 0
            minor = int(ver_parts[1]) if len(ver_parts) > 1 else 1
            if major < 2 or (major == 2 and minor < 5):
                return 'old_firmware'
        except (TypeError, ValueError):
            pass

    if not public_key or len(public_key) == 0:
        return 'none'

    with get_db() as cur:
        existing = cur.execute(
            "SELECT public_key, key_changed FROM certificates WHERE node_id=?",
            (node_id,)
        ).fetchone()

        if existing and existing[0]:
            old_key = existing[0]
            if old_key and old_key != public_key:
                return 'changed'

    return 'verified'


def update_certificate(node_id, public_key, firmware_version=None):
    if not node_id:
        return

    firmware_version = _normalize_firmware_version(firmware_version)

    with get_db() as cur:
        cur.execute("""
            INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
            VALUES (?, 0, 'none', NULL, ?, ?, 0)
        """, (node_id, now(), now()))

        existing = cur.execute(
            "SELECT public_key, first_seen FROM certificates WHERE node_id=?",
            (node_id,)
        ).fetchone()

        # Не затираем известный публичный ключ пустым значением (например,
        # когда NODEINFO пришёл без ключа, а версия — из DeviceMetadata).
        if not public_key and existing and existing[0]:
            public_key = existing[0]

        status = check_certificate_status(node_id, public_key, firmware_version)

        key_changed = 0
        first_seen = now()

        if existing:
            if existing[0] and public_key and existing[0] != public_key:
                key_changed = 1
            if existing[1]:
                first_seen = existing[1]

        cur.execute("""
            INSERT OR REPLACE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            node_id,
            1 if status == 'verified' else 0,
            status,
            public_key,
            first_seen,
            now(),
            key_changed
        ))

        try:
            cur.execute("""
                UPDATE nodes
                SET public_key = COALESCE(NULLIF(?, ''), public_key),
                    firmware_version = COALESCE(?, firmware_version)
                WHERE node_id = ?
            """, (public_key, firmware_version, node_id))
        except Exception:
            pass

        # The same physical node may have a legacy MAC id and a 2.8 key id.
        if public_key:
            try:
                node_utils.merge_duplicate_identities(cur, public_key=public_key)
            except Exception as e:
                print(f"[{now()}] ⚠️ Ошибка объединения идентичности {node_id}: {e}")


def update_node_from_telemetry(node_id, telemetry_data):
    if not node_id:
        return
    
    with get_db() as cur:
        cur.execute("PRAGMA table_info(nodes)")
        columns = [col[1] for col in cur.fetchall()]
        
        updates = []
        params = []
        
        column_mapping = {
            'battery_level': 'battery_level',
            'voltage': 'voltage',
            'channel_utilization': 'channel_utilization',
            'air_util_tx': 'air_util_tx',
            'uptime_seconds': 'uptime_seconds',
            'temperature': 'temperature',
            'humidity': 'humidity',
            'pressure': 'pressure',
            'snr': 'snr'
        }
        
        for key, col_name in column_mapping.items():
            if col_name in columns and telemetry_data.get(key) is not None:
                updates.append(f"{col_name} = ?")
                params.append(telemetry_data[key])
        
        if updates:
            params.append(node_id)
            cur.execute(f"UPDATE nodes SET {', '.join(updates)} WHERE node_id = ?", params)


def update_node_from_position(node_id, position_data):
    if not node_id:
        return
    
    with get_db() as cur:
        cur.execute("PRAGMA table_info(nodes)")
        columns = [col[1] for col in cur.fetchall()]
        
        updates = []
        params = []
        
        if 'latitude' in columns and position_data.get('latitude') is not None:
            updates.append("latitude = ?")
            params.append(position_data['latitude'])
        if 'longitude' in columns and position_data.get('longitude') is not None:
            updates.append("longitude = ?")
            params.append(position_data['longitude'])
        if 'altitude' in columns and position_data.get('altitude') is not None:
            updates.append("altitude = ?")
            params.append(position_data['altitude'])
        
        if updates:
            params.append(node_id)
            cur.execute(f"UPDATE nodes SET {', '.join(updates)} WHERE node_id = ?", params)


def load_channels_from_interface(interface):
    """
    Загружает информацию о каналах с устройства.
    Читает реальные значения uplink_enabled и downlink_enabled из channel.settings.
    Правильно определяет роль канала: PRIMARY (1), SECONDARY (0 или 2), DISABLED (остальное)
    """
    try:
        channels = []
        if hasattr(interface.localNode, 'channels') and interface.localNode.channels:
            ch_data = interface.localNode.channels
            
            if isinstance(ch_data, dict):
                items = ch_data.items()
            elif isinstance(ch_data, list):
                items = enumerate(ch_data)
            else:
                items = []
            
            for idx, channel in items:
                if not channel:
                    continue
                
                # Получаем настройки канала
                settings = channel.settings if hasattr(channel, 'settings') else None
                
                # Определяем имя канала
                channel_name = ''
                if settings and hasattr(settings, 'name') and settings.name:
                    channel_name = settings.name
                
                # Определяем роль канала
                # Из отладки: PRIMARY = 1, SECONDARY = 0 или 2, остальное DISABLED
                role = 'DISABLED'
                if hasattr(channel, 'role'):
                    role_value = channel.role
                    if role_value == 1:
                        role = 'PRIMARY'
                    elif role_value == 0 or role_value == 2:
                        role = 'SECONDARY'
                    # иначе оставляем DISABLED (-1, None и т.д.)
                
                # Отладка каналов (если включена в конфиге)
                if DEBUG_CHANNELS:
                    print(f"\n🔍 ОТЛАДКА КАНАЛА {idx}:")
                    if hasattr(channel, 'role'):
                        print(f"   channel.role = {channel.role} (тип: {type(channel.role).__name__})")
                    print(f"   Определена роль: {role}")
                    if settings and hasattr(settings, 'name') and settings.name:
                        print(f"   Имя канала: {settings.name}")
                
                # Определяем наличие PSK
                has_psk = False
                psk_preview = ''
                if settings and hasattr(settings, 'psk') and settings.psk:
                    psk = settings.psk
                    if psk and len(psk) > 0:
                        none_psk = b'\x00' * 32
                        if psk != none_psk:
                            has_psk = True
                            psk_preview = format_psk(psk)
                
                # Читаем реальные значения uplink_enabled и downlink_enabled
                uplink_enabled = 1  # значение по умолчанию
                downlink_enabled = 1  # значение по умолчанию
                
                if settings:
                    # Пробуем прочитать uplink_enabled
                    if hasattr(settings, 'uplink_enabled'):
                        uplink_enabled = 1 if settings.uplink_enabled else 0
                    elif hasattr(settings, 'uplinkEnabled'):
                        uplink_enabled = 1 if settings.uplinkEnabled else 0
                    
                    # Пробуем прочитать downlink_enabled
                    if hasattr(settings, 'downlink_enabled'):
                        downlink_enabled = 1 if settings.downlink_enabled else 0
                    elif hasattr(settings, 'downlinkEnabled'):
                        downlink_enabled = 1 if settings.downlinkEnabled else 0
                
                channels.append({
                    'index': idx,
                    'name': channel_name,
                    'role': role,
                    'has_psk': has_psk,
                    'psk_preview': psk_preview,
                    'uplink_enabled': uplink_enabled,
                    'downlink_enabled': downlink_enabled
                })
        
        if channels:
            with get_db() as cur:
                cur.execute("DELETE FROM channels")
                ts = now()
                for ch in channels:
                    psk_display = format_psk_for_display(ch.get('psk_preview', ''), ch.get('has_psk', False))
                    cur.execute("""
                        INSERT INTO channels (ts, channel_index, name, role, has_psk, psk_preview, uplink_enabled, downlink_enabled)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        ts, 
                        ch.get('index', 0), 
                        ch.get('name', ''),
                        1 if ch.get('role') == 'PRIMARY' else 0,
                        1 if ch.get('has_psk') else 0,
                        psk_display,
                        ch.get('uplink_enabled', 1),
                        ch.get('downlink_enabled', 1)
                    ))
            print(f"\n📻 Сохранено {len(channels)} каналов в БД")
            # Выводим информацию о ролях каналов
            for ch in channels:
                print(f"   Канал {ch['index']}: роль={ch['role']}, имя={ch['name'] or '(без имени)'}")
        
        return channels
    except Exception as e:
        print(f"❌ Ошибка загрузки каналов: {e}")
        return []


def onClientNotification(notification, interface=None):
    """Логирует уведомления прошивки (rate limit, PKI, ошибки traceroute и т.п.)."""
    try:
        from meshtastic.protobuf import mesh_pb2
        ntype = notification.type
        try:
            tname = mesh_pb2.ClientNotification.NotificationType.Name(ntype)
        except Exception:
            tname = str(ntype)
        msg = getattr(notification, 'message', '')
        reply_id = getattr(notification, 'reply_id', None)
        print(f"[NOTIFY] {tname}: {msg} (reply_id={reply_id})")
        try:
            firmware_store.handle_client_notification(tname, msg)
        except Exception:
            pass
    except Exception as e:
        print(f"[NOTIFY] parse error: {e}")


def _node_needs_name_sync(node_id, long_name, hw_model, temp_name, my_id):
    """True, если у узла ещё нет нормального имени (нужен NodeInfo).

    Автозапрос делается ОДИН раз (защита от повтора — в node_utils marker).
    Дефолтное "Meshtastic xxxx" / "!id" считаем отсутствием реального имени.
    """
    if not node_id or node_id == my_id:
        return False
    if temp_name:
        return True
    if not long_name or long_name == node_id:
        return True
    if is_default_node_name(node_id, long_name):
        return True
    return False


def onNodeUpdated(node=None, interface=None, topic=pub.AUTO_TOPIC, **kwargs):
    """Синхронизирует имя/модель узла, когда библиотека обновила NodeDB."""
    try:
        if not isinstance(node, dict):
            return
        user = node.get('user') or {}
        if not user:
            return
        nid = user.get('id') or node.get('id')
        if not nid and node.get('num') is not None:
            nid = node_utils.node_num_to_id(node.get('num'))
        if nid:
            upsert_node(nid, user, last_heard=node.get('lastHeard'))
    except Exception as e:
        print(f"[NodeSync] onNodeUpdated error: {e}")


def node_name_sync_worker():
    """Автоматические NodeInfo-запросы отключены.

    Раньше здесь отправлялись запросы узлам без имени, но это создавало эфирный
    флуд (особенно после перезапуска коллектора). Имя обновляется только когда
    узел сам пришлёт валидный NodeInfo/обновление, либо вручную кнопкой
    «Обновить» в UI.
    """
    return


def main():
    global running

    try:
        import updater
        updater.start_background_check()
    except Exception as e:
        print(f"⚠️ Проверка обновлений недоступна: {e}")
    
    pub.subscribe(onReceive,    "meshtastic.receive")
    pub.subscribe(onClientNotification, "meshtastic.clientNotification")
    pub.subscribe(onNodeUpdated, "meshtastic.node.updated")
    pub.subscribe(onConnection, "meshtastic.connection.established")
    pub.subscribe(onDisconnect, "meshtastic.connection.lost")

    # NodeNameSync worker отключён: авто-запросы NodeInfo создавали эфирный флуд
    # после перезапуска коллектора. Имена обновляются при приходе NodeInfo от узла
    # или вручную кнопкой «Обновить» в UI.
    
    trace_module.init_traceroute(
        db_instance=db,
        db_lock_instance=db_lock,
        iface_ref_instance=iface_ref,
        interface_lock_instance=interface_lock,
        get_name_function=get_name,
        websocket_instance=ws_module,
        debug_packets=DEBUG_PACKETS
    )
    print("🔍 Traceroute модуль интегрирован")
    
    node_utils.init_node_utils({
        'iface_ref': iface_ref,
        'interface_lock': interface_lock,
        'get_db': get_db_connection,
        'update_node': upsert_node,
        'config': config
    })
    print("📡 NodeUtils модуль инициализирован")
    
    ack_nak.init_ack_nak({
        'db': db,
        'db_lock': db_lock,
        'iface_ref': iface_ref,
        'interface_lock': interface_lock,
        'websocket': ws_module,
        'get_my_id': get_my_id,
        'debug_packets': DEBUG_PACKETS,
        'debug_outgoing': DEBUG_OUTGOING
    })
    
    ack_nak.configure(
        timeout_seconds=ACK_TIMEOUT_SECONDS,
        max_pending_lifetime=MAX_PENDING_LIFETIME,
        max_total_pending=MAX_TOTAL_PENDING
    )
    
    ack_nak.start_timeout_checker(interval_seconds=5)
    
    print("✅ ACK/NAK модуль интегрирован")
    
    # ВАЖНО: библиотека Meshtastic не публикует тему "meshtastic.ack";
    # ACK/NAK приходят как ROUTING_APP и передаются в ack_nak из onReceive().
    print("✅ ACK/NAK: обработка routing-пакетов подключена в onReceive")
    
    display_mirror.init_display_mirror({
        'notify': ws_module.notify_display_frame,
        'get_iface': lambda: iface_ref[0],
        'client_count': ws_module.get_clients_count,
    })
    print("📺 Зеркало экрана ноды инициализировано")

    discovery.init_discovery({
        'get_db': get_db_connection,
        'iface_ref': iface_ref,
        'interface_lock': interface_lock,
        'interface_ready': interface_ready,
        'notify': ws_module.notify_discovery_update,
        'get_my_id': get_my_id,
        'is_config_busy': lambda: (
            bool(firmware_store.get_ota_task().get('running'))
            or node_utils.is_nodedb_reset_wait_active()
        ),
    })
    print("📡 Сканирование MESH инициализировано")
    
    api_config = {
        'api_port': API_PORT,
        'enable_auth': ENABLE_AUTH,
        'api_key': API_KEY,
        'debug_packets': DEBUG_PACKETS,
        'debug_outgoing': DEBUG_OUTGOING,
        'version': VERSION
    }
    api_deps = {
        'db': db,
        'db_lock': db_lock,
        'iface_ref': iface_ref,
        'interface_lock': interface_lock,
        'bot': bot,
        'trace': trace_module,
        'websocket': ws_module,
        'get_name': get_name,
        'get_my_id': get_my_id,
        'get_db': get_db_connection,
        'node_utils': node_utils,
        'ack_nak': ack_nak,
        'display': display_mirror,
        'discovery': discovery,
        'send_text_with_ack': send_text_with_ack
    }
    api.init_api(api_config, api_deps)
    
    api.set_connection_config(MODE, TCP_HOST, TCP_PORT, USB_PORT)
    
    print("🌐 API модуль инициализирован")
    
    api_thread = threading.Thread(target=api.run_api, daemon=False, name="API-Thread")
    api_thread.start()
    graceful.register_thread(api_thread)
    
    try:
        ws_module.init_websocket(WEBSOCKET_PORT, ENABLE_AUTH, API_KEY)
        ws_thread = ws_module.start()
        if ws_thread:
            graceful.register_thread(ws_thread)
        print(f"🔌 WebSocket сервер запущен на порту {WEBSOCKET_PORT}")
        
        # Инициализируем логгер WebSocket для перехвата stdout
        ws_logger.init(ws_module)
        print("📝 Логирование в WebSocket включено")
        
    except Exception as e:
        print(f"⚠️ WebSocket сервер не запущен: {e}")
    
    try:
        while graceful.running:
            interface = connect_to_device()
            if interface is None:
                if not graceful.running:
                    break
                continue
            
            lost_since = None
            while graceful.running and interface_ready.is_set():
                # Защита от «зависшего» интерфейса: после обрыва TCP heartbeat
                # может пересоздать сокет, но оставить myInfo=None без reader'а.
                # Даём интерфейсу время на штатный реконнект и только если
                # состояние не восстановилось за 10 секунд — переподключаемся
                # штатным циклом коллектора.
                my_info = getattr(interface, 'myInfo', None)
                is_connected = getattr(interface, 'isConnected', None)
                lost = my_info is None or (
                    is_connected is not None and hasattr(is_connected, 'is_set')
                    and not is_connected.is_set()
                )
                if not lost:
                    lost_since = None
                    time.sleep(1)
                    continue
                now_ts = time.time()
                if lost_since is None:
                    lost_since = now_ts
                if now_ts - lost_since >= 10:
                    print("⚠️ Интерфейс потерял соединение (myInfo отсутствует) — переподключаемся...")
                    interface_ready.clear()
                    break
                time.sleep(1)
            
            if graceful.running:
                print("⚠️ Потеря связи, переподключаемся...")
                close_interface_safe()
                
    except KeyboardInterrupt:
        print("\n⏹ Остановлено пользователем")
    finally:
        graceful._cleanup()


if __name__ == '__main__':
    main()
