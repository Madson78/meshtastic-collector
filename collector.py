#!/usr/bin/env python3
"""
Meshtastic → SQLite collector + внутренний API для отправки сообщений
Поддержка traceroute + auto-reconnect + async traceroute + каналы + ПОДДЕРЖКА ПРИВАТНЫХ КАНАЛОВ
Добавлена поддержка PKI/сертификатов (зеленый/красный/желтый замок)
Добавлена поддержка сбора статистики LOCAL_STATS_APP
Добавлен встроенный бот-автоответчик
Добавлена настройка DEBUG_PACKETS в конфиг для включения/выключения вывода пакетов
Добавлено логирование исходящих пакетов
Интегрирован модуль traceroute.py
Исправлено: автоматическое создание узлов при получении любых пакетов
Исправлено: отображение сообщений из приватных каналов (channel берется из корня пакета)
Добавлен расширенный дебаг для просмотра всех полей пакета
ИСПРАВЛЕНО: отправка в приватные каналы и личные чаты
ИСПРАВЛЕНО: правильное определение типа получателя в /send
ИСПРАВЛЕНО: debug_print_outgoing_message показывает правильный номер канала
ДОБАВЛЕНЫ: API endpoints для управления ботом (broadcast/channels/private)
ИСПРАВЛЕНО: создание узлов с правильными именами (без !id)
ИСПРАВЛЕНО: защита от None в get_name и других функциях
ИСПРАВЛЕНО: SQL синтаксис в upsert_node
ИСПРАВЛЕНО: автоматическое создание записей в certificates при создании узла
ДОБАВЛЕНЫ: уведомления о новых узлах и изменениях имён
ДОБАВЛЕНЫ: настройки сбора статистики (collect_stats, collect_stats_all_roles)
Запуск: python3 collector72.py
"""

import meshtastic
import meshtastic.serial_interface
import meshtastic.tcp_interface
try:
    from pubsub import pub
except ImportError:
    import pubsub.pub as pub
    print("⚠️ Используется pubsub.pub вместо pubsub")
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import sqlite3, threading, json, time, os, logging, secrets
from urllib.parse import urlparse, parse_qs
from contextlib import contextmanager
from functools import wraps
import signal
import sys

# Импорт модулей
import websocket as ws_module
import bot
import traceroute as trace_module

# Подавляем шумные ошибки парсинга при старте
logging.getLogger("meshtastic").setLevel(logging.CRITICAL)

# ─── Константы ────────────────────────────────────────────────────────────────
START_TIME = time.time()
VERSION = "3.28"

# Глобальная переменная для контроля вывода пакетов
DEBUG_PACKETS = False  # По умолчанию отключено
DEBUG_OUTGOING = False  # Логирование исходящих пакетов
COLLECT_STATS = True  # Сбор статистики
COLLECT_STATS_ALL_ROLES = True  # Сбор статистики для всех ролей (иначе только роутеры)

# API ключ для аутентификации (генерируется при первом запуске)
API_KEY_FILE = ".api_key"
API_KEY = None

# Глобальные флаги и переменные
running = True
db = None
db_lock = threading.RLock()
iface_ref = [None]
interface_ready = threading.Event()
current_interface = None
interface_lock = threading.Lock()
channels_loaded = threading.Event()

def load_or_generate_api_key():
    """Загружает или генерирует API ключ для аутентификации"""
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
            print(f"✅ Сгенерирован новый API ключ: {API_KEY}")
            print(f"   Сохранен в {API_KEY_FILE}")
            print(f"   Для доступа к API используйте заголовок: Authorization: Bearer {API_KEY}")
    except Exception as e:
        print(f"⚠️ Ошибка с API ключом: {e}")
        API_KEY = None

def require_auth(func):
    """Декоратор для проверки аутентификации API"""
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        if API_KEY is None or not ENABLE_AUTH:
            return func(self, *args, **kwargs)
        
        auth_header = self.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer ') or auth_header[7:] != API_KEY:
            self.send_response(401)
            self.send_header('Content-Type', 'application/json')
            self.send_header('WWW-Authenticate', 'Bearer')
            self.end_headers()
            self.wfile.write(json.dumps({'error': 'Unauthorized'}).encode())
            return
        return func(self, *args, **kwargs)
    return wrapper

# ─── Загрузка конфигурации ─────────────────────────────────────────────────────

CONFIG_FILE = "collector.conf"

DEFAULT_CONFIG = {
    'mode': 'usb',
    'usb_port': '/dev/ttyACM0',
    'tcp_host': '192.168.88.27',
    'tcp_port': '4403',
    'db_name': 'mesh_data.db',
    'api_port': '8765',
    'websocket_port': '8766',
    'enable_auth': 'false',
    'max_messages_age_days': '30',
    'cleanup_interval_hours': '24',
    'debug_packets': 'false',
    'debug_outgoing': 'false',
    'collect_stats': 'true',
    'collect_stats_all_roles': 'true'
}

def load_config():
    """Загружает конфигурацию из файла в текущей директории"""
    global DEBUG_PACKETS, DEBUG_OUTGOING, COLLECT_STATS, COLLECT_STATS_ALL_ROLES
    config = DEFAULT_CONFIG.copy()
    
    if not os.path.exists(CONFIG_FILE):
        print(f"⚠️ Файл конфигурации не найден: {CONFIG_FILE}")
        print("   Создаю файл с настройками по умолчанию...")
        
        example_config = """# Meshtastic Collector Configuration File
# 
# Режимы подключения:
#   mode = usb    - подключение через USB (COM-порт)
#   mode = tcp    - подключение через TCP/IP (сеть)
#
# Для USB режима:
#   port = /dev/ttyACM0    - путь к USB устройству (Linux)
#   port = COM3            - путь к COM порту (Windows)
#
# Для TCP режима:
#   host = 192.168.88.27   - IP адрес Meshtastic устройства
#   tcp_port = 4403        - TCP порт (обычно 4403)

mode = tcp
host = 192.168.88.27
tcp_port = 4403

# mode = usb
# port = /dev/ttyACM0

# Порт для API
api_port = 8765

# Порт для WebSocket
websocket_port = 8766

# Аутентификация API (true/false)
enable_auth = false

# Автоматическая очистка старых данных (дней)
max_messages_age_days = 60
cleanup_interval_hours = 48

# Отладка входящих пакетов (true/false) - вывод всех входящих пакетов в консоль
debug_packets = false

# Отладка исходящих пакетов (true/false) - вывод всех исходящих сообщений в консоль
debug_outgoing = false

# Сбор статистики (телеметрия, позиции, статистика сети)
collect_stats = true

# Сбор статистики для всех ролей (true - все узлы, false - только роутеры)
collect_stats_all_roles = true
"""
        with open(CONFIG_FILE, 'w') as f:
            f.write(example_config)
        print(f"✅ Создан файл: {CONFIG_FILE}")
        print("   Отредактируйте его при необходимости и перезапустите коллектор")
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
                        elif key == 'collect_stats':
                            config['collect_stats'] = value.lower() == 'true'
                        elif key == 'collect_stats_all_roles':
                            config['collect_stats_all_roles'] = value.lower() == 'true'
            print(f"✅ Загружена конфигурация из: {CONFIG_FILE}")
        except Exception as e:
            print(f"❌ Ошибка загрузки конфигурации: {e}")
            print("   Использую настройки по умолчанию")
    
    DEBUG_PACKETS = config.get('debug_packets', False)
    DEBUG_OUTGOING = config.get('debug_outgoing', False)
    COLLECT_STATS = config.get('collect_stats', True)
    COLLECT_STATS_ALL_ROLES = config.get('collect_stats_all_roles', True)
    
    return config

config = load_config()

MODE = config['mode']
USB_PORT = config['usb_port']
TCP_HOST = config['tcp_host']
TCP_PORT = int(config['tcp_port'])
DB_NAME = config['db_name']
API_PORT = int(config['api_port'])
WEBSOCKET_PORT = int(config.get('websocket_port', 8766))
ENABLE_AUTH = config.get('enable_auth', False)
MAX_MESSAGES_AGE_DAYS = int(config.get('max_messages_age_days', 30))
CLEANUP_INTERVAL_HOURS = int(config.get('cleanup_interval_hours', 24))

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
print(f"Сбор статистики: {'Включен' if COLLECT_STATS else 'Выключен'}")
print(f"Сбор статистики для всех ролей: {'Включен' if COLLECT_STATS_ALL_ROLES else 'Выключен (только роутеры)'}")
print(f"{'='*50}\n")

# ─── БД с улучшенной блокировкой ─────────────────────────────────────────────

@contextmanager
def get_db():
    """Контекстный менеджер для работы с БД с автоматической блокировкой"""
    with db_lock:
        if db is None:
            raise Exception("Database not initialized")
        cursor = db.cursor()
        try:
            yield cursor
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            cursor.close()

def get_actual_hops(packet):
    """Рассчитывает фактическое количество хопов, которые прошло сообщение."""
    packet_copy = packet.copy() if isinstance(packet, dict) else packet
    
    hop_start = packet_copy.get('hopStart', 0)
    hop_limit = packet_copy.get('hopLimit', 0)
    to_id = packet_copy.get('toId', '')
    is_broadcast = to_id in ('broadcast', '^all', '') or to_id is None
    
    rx_hop_limit = packet_copy.get('rxHopLimit', None)
    
    if rx_hop_limit is not None:
        hops = hop_start - rx_hop_limit
        if hops >= 0:
            return hops
    elif hop_start > 0 and hop_limit >= 0:
        hops = hop_start - hop_limit
        if hops >= 0:
            return hops
    
    if is_broadcast and hop_start > 0:
        if hop_start <= 3:
            return 0
        elif hop_start <= 5:
            return 1
        else:
            return hop_start - 3
    
    return 0

def init_db():
    """Инициализация базы данных со всеми индексами"""
    global db
    db = sqlite3.connect(DB_NAME, check_same_thread=False, timeout=20.0)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
            hw_model TEXT, role TEXT, mac_addr TEXT, first_seen TEXT, last_seen TEXT,
            firmware_version TEXT, public_key TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS packets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            portnum TEXT, hops_away INTEGER, snr REAL, rssi INTEGER, raw TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            text TEXT, outgoing INTEGER DEFAULT 0, hops_away INTEGER DEFAULT 0, channel INTEGER DEFAULT 0)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            latitude REAL, longitude REAL, altitude INTEGER, source TEXT)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            battery_level INTEGER, voltage REAL, channel_util REAL,
            air_util_tx REAL, uptime_secs INTEGER)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS traceroutes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
            route TEXT, hops INTEGER, success INTEGER DEFAULT 1)""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS last_read (
            node_id TEXT PRIMARY KEY,
            last_read_time TEXT
        )""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            channel_index INTEGER,
            name TEXT,
            role TEXT,
            has_psk INTEGER,
            psk_preview TEXT,
            uplink_enabled INTEGER,
            downlink_enabled INTEGER
        )""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS certificates (
            node_id TEXT PRIMARY KEY,
            valid INTEGER DEFAULT 0,
            status TEXT DEFAULT 'none',
            public_key TEXT,
            first_seen TEXT,
            last_seen TEXT,
            key_changed INTEGER DEFAULT 0,
            signer TEXT
        )""")
        
        cursor.execute("""CREATE TABLE IF NOT EXISTS network_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            node_id TEXT,
            num_online_nodes INTEGER,
            num_total_nodes INTEGER,
            num_packets_tx INTEGER,
            num_packets_rx INTEGER,
            num_packets_rx_bad INTEGER,
            num_tx_relay INTEGER,
            FOREIGN KEY (node_id) REFERENCES nodes(node_id)
        )""")
        
        for table, column in [('messages', 'outgoing'), ('messages', 'hops_away'), 
                               ('messages', 'channel'), ('traceroutes', 'success'),
                               ('nodes', 'firmware_version'), ('nodes', 'public_key')]:
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} DEFAULT ''")
            except Exception:
                pass
        
        indexes = [
            "CREATE INDEX IF NOT EXISTS idx_packets_ts ON packets(ts)",
            "CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts)",
            "CREATE INDEX IF NOT EXISTS idx_messages_channel_ts ON messages(channel, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_messages_from_to ON messages(from_id, to_id)",
            "CREATE INDEX IF NOT EXISTS idx_positions_node ON positions(node_id)",
            "CREATE INDEX IF NOT EXISTS idx_traceroutes_ts ON traceroutes(ts)",
            "CREATE INDEX IF NOT EXISTS idx_traceroutes_nodes ON traceroutes(from_id, to_id, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_messages_channel ON messages(channel)",
            "CREATE INDEX IF NOT EXISTS idx_nodes_last_seen ON nodes(last_seen DESC)",
            "CREATE INDEX IF NOT EXISTS idx_network_stats_ts ON network_stats(ts)",
            "CREATE INDEX IF NOT EXISTS idx_network_stats_node ON network_stats(node_id)",
            "CREATE INDEX IF NOT EXISTS idx_messages_from_to_ts ON messages(from_id, to_id, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_telemetry_node_ts ON telemetry(node_id, ts DESC)"
        ]
        
        for index in indexes:
            cursor.execute(index)
        
        try:
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_packets_unique ON packets(ts, from_id, raw)")
        except:
            pass
        
        db.commit()
        start_cleanup_scheduler()
        
    finally:
        cursor.close()
    
    print("✅ База данных инициализирована (WAL режим)")
    print(f"   Индексы созданы, автоочистка через {CLEANUP_INTERVAL_HOURS}ч")

def cleanup_old_data():
    """Очищает старые данные из БД"""
    try:
        with get_db() as cur:
            cur.execute("""
                DELETE FROM messages 
                WHERE ts < datetime('now', ?)
            """, (f'-{MAX_MESSAGES_AGE_DAYS} days',))
            messages_deleted = cur.rowcount
            
            cur.execute("""
                DELETE FROM packets 
                WHERE ts < datetime('now', '-60 days')
            """)
            packets_deleted = cur.rowcount
            
            cur.execute("""
                DELETE FROM traceroutes 
                WHERE ts < datetime('now', '-14 days')
            """)
            traces_deleted = cur.rowcount
            
            cur.execute("""
                DELETE FROM network_stats 
                WHERE ts < datetime('now', '-30 days')
            """)
            stats_deleted = cur.rowcount
            
            if messages_deleted > 1000 or packets_deleted > 1000:
                cur.execute("VACUUM")
            
            if messages_deleted > 0 or packets_deleted > 0:
                print(f"[{now()}] 🧹 Очистка БД: удалено сообщений={messages_deleted}, "
                      f"пакетов={packets_deleted}, traceroute={traces_deleted}, статистики={stats_deleted}")
                
    except Exception as e:
        print(f"[{now()}] ❌ Ошибка очистки БД: {e}")

def start_cleanup_scheduler():
    """Запускает фоновый поток для периодической очистки"""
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

bot.start_bot()
print("🤖 Бот-автоответчик запущен в фоновом потоке")

def now():
    return datetime.now().isoformat(timespec='seconds')

def make_json_safe(obj):
    """Рекурсивно преобразует объект в JSON-безопасный формат"""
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

def update_node_last_seen(node_id):
    if not node_id:
        return
    with get_db() as cur:
        cur.execute("UPDATE nodes SET last_seen = ? WHERE node_id = ?", 
                   (now(), node_id))
        cur.execute("UPDATE certificates SET last_seen = ? WHERE node_id = ?", 
                   (now(), node_id))

def get_node_name_from_interface(node_id):
    """Пытается получить имя узла из интерфейса Meshtastic"""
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
    """Проверяет, нужно ли собирать статистику для узла"""
    if not COLLECT_STATS:
        return False
    
    if COLLECT_STATS_ALL_ROLES:
        return True
    
    # Собираем статистику только для роутеров и ретрансляторов
    with get_db() as cur:
        row = cur.execute("SELECT role FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if row and row[0] in ('ROUTER', 'REPEATER'):
            return True
    
    return False

def ensure_node_exists(node_id):
    """Создает узел в БД, если его нет, с минимальной информацией"""
    if not node_id:
        return
    with get_db() as cur:
        existing = cur.execute("SELECT node_id, long_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        if not existing:
            # Пытаемся получить имя узла из кэша интерфейса
            long_name = node_id
            short_name = node_id[-4:] if len(node_id) > 4 else node_id
            
            interface_long, interface_short = get_node_name_from_interface(node_id)
            if interface_long:
                long_name = interface_long
            if interface_short:
                short_name = interface_short
            
            cur.execute("""
                INSERT INTO nodes (node_id, long_name, short_name, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?)
            """, (node_id, long_name, short_name, now(), now()))
            
            # Создаём запись в certificates
            cur.execute("""
                INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
                VALUES (?, 0, 'none', NULL, ?, ?, 0)
            """, (node_id, now(), now()))
            
            # Уведомление о новой ноде
            print(f"[{now()}] 🆕 НОВАЯ НОДА: {long_name} ({short_name}) ID: {node_id}")
            
            # WebSocket уведомление
            try:
                ws_module.notify_node_update({
                    'node_id': node_id,
                    'long_name': long_name,
                    'short_name': short_name,
                    'hw_model': '',
                    'role': 'CLIENT',
                    'last_seen': now(),
                    'firmware_version': '0.0.0',
                    'is_new': True
                })
            except:
                pass
            
            if DEBUG_PACKETS:
                print(f"[DEBUG] Создан новый узел: {node_id} -> {long_name} ({short_name})")
        else:
            # Узел существует - обновляем last_seen
            cur.execute("UPDATE nodes SET last_seen = ? WHERE node_id = ?", (now(), node_id))
            cur.execute("UPDATE certificates SET last_seen = ? WHERE node_id = ?", (now(), node_id))
            
            # Если имя временное - обновляем из интерфейса
            if existing[1] and existing[1] == node_id:
                interface_long, interface_short = get_node_name_from_interface(node_id)
                if interface_long and interface_long != node_id:
                    old_name = existing[1]
                    short_name = interface_short if interface_short else (node_id[-4:] if len(node_id) > 4 else node_id)
                    cur.execute("""
                        UPDATE nodes 
                        SET long_name = ?, short_name = ?, last_seen = ?
                        WHERE node_id = ?
                    """, (interface_long, short_name, now(), node_id))
                    
                    # Уведомление об изменении имени
                    print(f"[{now()}] ✏️ ИЗМЕНЕНО ИМЯ УЗЛА: {old_name} → {interface_long} ({short_name}) ID: {node_id}")
                    
                    # WebSocket уведомление
                    try:
                        ws_module.notify_node_update({
                            'node_id': node_id,
                            'long_name': interface_long,
                            'short_name': short_name,
                            'last_seen': now(),
                            'name_changed': True,
                            'old_name': old_name
                        })
                    except:
                        pass
                    
                    if DEBUG_PACKETS:
                        print(f"[DEBUG] Обновлён узел: {node_id} -> {interface_long} ({short_name})")

def upsert_node(node_id, u):
    if not node_id:
        return
    with get_db() as cur:
        existing = cur.execute("SELECT first_seen, long_name, short_name FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        first = existing[0] if existing else now()
        
        # Проверяем, было ли изменение имени
        old_long_name = existing[1] if existing and len(existing) > 1 else None
        old_short_name = existing[2] if existing and len(existing) > 2 else None
        
        long_name = u.get('longName', node_id)
        short_name = u.get('shortName', node_id[-4:] if len(node_id) > 4 else node_id)
        hw_model = u.get('hwModel', '')
        role = u.get('role', 'CLIENT')
        mac_addr = u.get('macaddr', '')
        
        default_short = node_id[-4:] if len(node_id) > 4 else node_id
        
        # Не сохраняем временные имена (node_id как long_name)
        if long_name == node_id:
            interface_long, interface_short = get_node_name_from_interface(node_id)
            if interface_long and interface_long != node_id:
                long_name = interface_long
            if interface_short:
                short_name = interface_short
        
        cur.execute("""
            INSERT INTO nodes (node_id, long_name, short_name, hw_model, role, mac_addr, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
            long_name = CASE 
                WHEN excluded.long_name != node_id THEN excluded.long_name 
                ELSE long_name 
            END,
            short_name = CASE 
                WHEN excluded.short_name != ? THEN excluded.short_name 
                ELSE short_name 
            END,
            hw_model = excluded.hw_model, 
            role = excluded.role,
            mac_addr = excluded.mac_addr, 
            last_seen = excluded.last_seen
        """, (node_id, long_name, short_name, hw_model, role, mac_addr, first, now(), default_short))
        
        # Проверяем, изменилось ли имя
        name_changed = False
        if old_long_name and old_long_name != node_id and long_name != old_long_name:
            name_changed = True
            print(f"[{now()}] ✏️ ИЗМЕНЕНО ИМЯ УЗЛА: {old_long_name} → {long_name} ID: {node_id}")
        
        if old_short_name and short_name != old_short_name and short_name != default_short:
            if not name_changed:
                print(f"[{now()}] ✏️ ИЗМЕНЕНО КОРОТКОЕ ИМЯ УЗЛА: {old_short_name} → {short_name} ID: {node_id}")
            name_changed = True
        
        if name_changed:
            try:
                ws_module.notify_node_update({
                    'node_id': node_id,
                    'long_name': long_name,
                    'short_name': short_name,
                    'last_seen': now(),
                    'name_changed': True,
                    'old_name': old_long_name
                })
            except:
                pass
        
        # Убеждаемся, что запись в certificates существует
        cur.execute("""
            INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
            VALUES (?, 0, 'none', NULL, ?, ?, 0)
        """, (node_id, now(), now()))

def check_certificate_status(node_id, public_key, firmware_version='0.0.0'):
    try:
        ver_parts = firmware_version.split('.')
        major = int(ver_parts[0]) if len(ver_parts) > 0 else 0
        minor = int(ver_parts[1]) if len(ver_parts) > 1 else 1
        if major < 2 or (major == 2 and minor < 5):
            return 'old_firmware'
    except:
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

def update_certificate(node_id, public_key, firmware_version='0.0.0'):
    if not node_id:
        return
    
    status = check_certificate_status(node_id, public_key, firmware_version)
    
    with get_db() as cur:
        # Убеждаемся, что запись существует
        cur.execute("""
            INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
            VALUES (?, 0, 'none', NULL, ?, ?, 0)
        """, (node_id, now(), now()))
        
        existing = cur.execute(
            "SELECT public_key, first_seen FROM certificates WHERE node_id=?", 
            (node_id,)
        ).fetchone()
        
        key_changed = 0
        first_seen = now()
        
        if existing:
            if existing[0] and existing[0] != public_key and public_key:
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
            cur.execute("UPDATE nodes SET public_key = ?, firmware_version = ? WHERE node_id = ?",
                       (public_key, firmware_version, node_id))
        except:
            pass

def get_name(node_id):
    """Возвращает имя узла с защитой от None"""
    if not node_id:
        return "?"
    with interface_lock:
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

def get_hops_text(hops):
    if hops == 0:
        return "прямое"
    elif hops == 1:
        return "1 хоп"
    else:
        return f"{hops} хопов"

def save_channels_to_db(channels_data):
    with get_db() as cur:
        cur.execute("DELETE FROM channels")
        
        ts = now()
        for ch in channels_data:
            cur.execute("""
                INSERT INTO channels (ts, channel_index, name, role, has_psk, psk_preview, uplink_enabled, downlink_enabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ts,
                ch.get('index', 0),
                ch.get('name', ''),
                1 if ch.get('role') == 'PRIMARY' else 0,
                1 if ch.get('has_psk') else 0,
                ch.get('psk_preview', ''),
                1 if ch.get('uplink_enabled') else 0,
                1 if ch.get('downlink_enabled') else 0
            ))
    
    print(f"✅ Сохранено {len(channels_data)} каналов в БД")

def get_channels_from_interface(interface):
    channels = []
    try:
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
                
                channel_info = {
                    'index': idx,
                    'name': '',
                    'role': 'DISABLED',
                    'has_psk': False,
                    'psk_preview': ''
                }
                
                if hasattr(channel, 'settings'):
                    settings = channel.settings
                    if hasattr(settings, 'name') and settings.name:
                        channel_info['name'] = settings.name
                    
                    if hasattr(settings, 'psk') and settings.psk:
                        psk = settings.psk
                        if psk and len(psk) > 0:
                            channel_info['has_psk'] = True
                            if isinstance(psk, bytes):
                                channel_info['psk_preview'] = psk.hex()[:16] + '...'
                            else:
                                channel_info['psk_preview'] = str(psk)[:16] + '...'
                    
                    if hasattr(settings, 'role'):
                        role_value = settings.role
                        if role_value == 0:
                            channel_info['role'] = 'PRIMARY'
                        elif role_value == 1:
                            channel_info['role'] = 'SECONDARY'
                        else:
                            channel_info['role'] = 'DISABLED'
                    else:
                        if idx == 0:
                            channel_info['role'] = 'PRIMARY'
                        else:
                            channel_info['role'] = 'DISABLED'
                
                channels.append(channel_info)
    except Exception as e:
        print(f"Ошибка получения каналов: {e}")
        import traceback
        traceback.print_exc()
    
    return channels

def load_channels_from_interface(interface):
    try:
        channels_data = get_channels_from_interface(interface)
        
        if channels_data:
            save_channels_to_db(channels_data)
            print(f"📻 Загружено {len(channels_data)} каналов")
            
            primary = next((ch for ch in channels_data if ch['role'] == 'PRIMARY'), None)
            if primary:
                print(f"   Первичный канал: {primary['name'] or 'Канал 0'}")
            
            private = [ch for ch in channels_data if ch['role'] == 'SECONDARY' and ch['has_psk']]
            if private:
                print(f"   Приватные каналы: {len(private)}")
                for ch in private:
                    print(f"     - #{ch['index']}: {ch['name'] or 'Без имени'}")
        else:
            print("⚠️ Не удалось загрузить каналы")
        
        return channels_data
        
    except Exception as e:
        print(f"❌ Ошибка загрузки каналов: {e}")
        import traceback
        traceback.print_exc()
        return []

def get_channels_from_db():
    with get_db() as cur:
        rows = cur.execute("""
            SELECT channel_index, name, role, has_psk, psk_preview, uplink_enabled, downlink_enabled, ts
            FROM channels 
            ORDER BY channel_index
        """).fetchall()
        
        channels = []
        for row in rows:
            channels.append({
                'index': row[0],
                'name': row[1],
                'role': 'PRIMARY' if row[2] == 1 else 'SECONDARY' if row[2] == 0 else 'DISABLED',
                'has_psk': bool(row[3]),
                'psk_preview': row[4] or '',
                'uplink_enabled': bool(row[5]),
                'downlink_enabled': bool(row[6]),
                'ts': row[7]
            })
        
        return channels

def get_certificates_from_interface(interface):
    certificates = {}
    
    if not interface or not interface.nodes:
        return certificates
    
    try:
        for node_id, node_data in interface.nodes.items():
            user_data = node_data.get('user', {})
            public_key = user_data.get('publicKey', '')
            firmware_version = node_data.get('firmwareVersion', '0.0.0')
            hw_model = node_data.get('hwModel', '')
            
            status = check_certificate_status(node_id, public_key, firmware_version)
            
            certificates[node_id] = {
                'valid': status == 'verified',
                'status': status,
                'public_key': public_key[:16] + '...' if public_key else None,
                'firmware_version': firmware_version,
                'hw_model': hw_model,
                'last_check': now()
            }
            
            update_certificate(node_id, public_key, firmware_version)
            
    except Exception as e:
        print(f"Ошибка получения сертификатов: {e}")
        import traceback
        traceback.print_exc()
    
    return certificates

def debug_print_incoming_packet(packet, ts, from_id, to_id, portnum, actual_hops, decoded):
    global DEBUG_PACKETS
    if not DEBUG_PACKETS:
        return
    
    channel_from_packet = packet.get('channel', 0)
    
    from_name = get_name(from_id) if from_id else "?"
    to_name = get_name(to_id) if to_id else "broadcast"
    
    print(f"\n{'─' * 60}")
    print(f"📥 [INCOMING] Пакет от {now()}")
    print(f"   ├─ From: {from_id} ({from_name})")
    print(f"   ├─ To: {to_id} ({to_name})")
    print(f"   ├─ Portnum: {portnum}")
    print(f"   ├─ Hops: {actual_hops} (hopStart={packet.get('hopStart',0)}, hopLimit={packet.get('hopLimit',0)})")
    print(f"   ├─ SNR: {packet.get('rxSnr', 'N/A')} dB")
    print(f"   ├─ RSSI: {packet.get('rxRssi', 'N/A')}")
    print(f"   ├─ Channel (packet): {channel_from_packet}")
    print(f"   └─ Raw ID: {packet.get('id', 'N/A')}")
    
    if portnum == 'TEXT_MESSAGE_APP':
        text = decoded.get('text', '')
        print(f"   📝 Текст: {text[:100]}{'...' if len(text) > 100 else ''}")
    elif portnum == 'POSITION_APP':
        pos = decoded.get('position', {})
        lat, lon = pos.get('latitude'), pos.get('longitude')
        if lat and lon:
            print(f"   📍 Позиция: {lat:.6f}, {lon:.6f}")
    elif portnum == 'TELEMETRY_APP':
        dm = decoded.get('telemetry', {}).get('deviceMetrics', {})
        if dm:
            print(f"   🔋 Телеметрия: {dm.get('batteryLevel', 'N/A')}%, {dm.get('voltage', 'N/A')}V")
    elif portnum == 'NODEINFO_APP':
        user = decoded.get('user', {})
        print(f"   👤 Инфо узла: {user.get('longName', 'N/A')} ({user.get('hwModel', 'N/A')})")
    elif portnum == 'LOCAL_STATS_APP':
        stats = decoded.get('localStats', {})
        if stats:
            print(f"   📊 Статистика: TX={stats.get('num_packets_tx',0)}, RX={stats.get('num_packets_rx',0)}")
    elif portnum in ('ROUTING_APP', 'TRACEROUTE_APP'):
        print(f"   🔍 Traceroute/Routing пакет")
    
    if DEBUG_PACKETS:
        print(f"\n   📦 [RAW PACKET DUMP]")
        print(f"   ├─ Все поля пакета:")
        for key, value in packet.items():
            if key == 'decoded':
                continue
            print(f"   │   ├─ {key}: {value}")
        
        if 'decoded' in packet:
            print(f"   ├─ decoded поля:")
            for key, value in packet['decoded'].items():
                print(f"   │   ├─ {key}: {value}")
        
        print(f"   ├─ [CHANNEL DEBUG]")
        print(f"   │   ├─ packet.get('channel'): {packet.get('channel', 'NOT FOUND')}")
        print(f"   │   ├─ decoded.get('channel'): {decoded.get('channel', 'NOT FOUND')}")
        
        print(f"{'─' * 60}")

def debug_print_outgoing_message(to_id, text, channel_num=None, dest=None):
    global DEBUG_OUTGOING
    if not DEBUG_OUTGOING:
        return
    
    # Определяем правильное отображение
    if dest and dest.startswith('#'):
        display_dest = dest
        actual_channel = int(dest[1:]) if dest[1:].isdigit() else (channel_num or 0)
    elif channel_num is not None:
        display_dest = f"#{channel_num}"
        actual_channel = channel_num
    else:
        display_dest = "broadcast"
        actual_channel = 0
    
    print(f"\n{'─' * 60}")
    print(f"📤 [OUTGOING] Сообщение от {now()}")
    print(f"   ├─ To: {display_dest}")
    print(f"   ├─ Text: {text[:100]}{'...' if len(text) > 100 else ''}")
    print(f"   ├─ Channel: {actual_channel}")
    print(f"   └─ Length: {len(text)} символов")
    print(f"{'─' * 60}")

def debug_print_outgoing_traceroute(dest):
    global DEBUG_OUTGOING
    if not DEBUG_OUTGOING:
        return
    
    print(f"\n{'─' * 60}")
    print(f"🔍 [OUTGOING] Traceroute от {now()}")
    print(f"   ├─ Destination: {dest}")
    print(f"   ├─ Type: Запрос маршрута")
    print(f"   └─ Status: Отправлен асинхронно")
    print(f"{'─' * 60}")

def onReceive(packet, interface):
    ts = now()
    from_id = packet.get('fromId', '')
    to_id = packet.get('toId', '')
    
    # Защита от None
    if from_id is None:
        from_id = ''
    if to_id is None:
        to_id = ''
    
    decoded = packet.get('decoded', {})
    portnum = decoded.get('portnum', 'UNKNOWN')
    
    channel = packet.get('channel', 0)
    if channel is None:
        channel = 0
    
    actual_hops = get_actual_hops(packet)
    
    hop_start = packet.get('hopStart', 0)
    hop_limit = packet.get('hopLimit', 0)
    is_broadcast = to_id in ('broadcast', '^all', '') or to_id is None

    debug_print_incoming_packet(packet, ts, from_id, to_id, portnum, actual_hops, decoded)

    if from_id:
        update_node_last_seen(from_id)
        ensure_node_exists(from_id)
    
    if to_id and not is_broadcast:
        update_node_last_seen(to_id)
        ensure_node_exists(to_id)

    with get_db() as cur:
        cur.execute("INSERT INTO packets (ts,from_id,to_id,portnum,hops_away,snr,rssi,raw) VALUES (?,?,?,?,?,?,?,?)",
            (ts, from_id, to_id, portnum,
             actual_hops,
             packet.get('rxSnr'), packet.get('rxRssi'),
             json.dumps(make_json_safe(packet))))

        if portnum == 'TEXT_MESSAGE_APP':
            text = decoded.get('text', '')
            
            if channel > 0:
                display_to_id = f"#{channel}"
            elif is_broadcast or to_id in ('broadcast', '^all', ''):
                display_to_id = 'broadcast'
            else:
                display_to_id = to_id
            
            cur.execute("INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel) VALUES (?,?,?,?,?,?,?)",
                (ts, from_id, display_to_id, text, 0, actual_hops, channel))
            
            hops_text = get_hops_text(actual_hops)
            from_name = get_name(from_id) if from_id else "?"
            to_name = get_name(to_id) if to_id else "broadcast"
            
            if channel > 0:
                print(f"[{ts}] 💬 [{from_name} → канал #{channel}]: {text[:100]}")
            else:
                print(f"[{ts}] 💬 {from_name} → {to_name} [{hops_text}]: {text[:100]}")
            
            try:
                ws_module.notify_new_message({
                    'id': None,
                    'ts': ts,
                    'from_id': from_id,
                    'to_id': display_to_id,
                    'text': text,
                    'outgoing': 0,
                    'hops_away': actual_hops,
                    'channel': channel,
                    'from_name': from_name
                })
            except:
                pass

        elif portnum == 'POSITION_APP':
            if should_collect_stats(from_id):
                pos = decoded.get('position', {})
                lat, lon = pos.get('latitude'), pos.get('longitude')
                if lat and lon:
                    cur.execute("INSERT INTO positions (ts,node_id,latitude,longitude,altitude,source) VALUES (?,?,?,?,?,?)",
                        (ts, from_id, lat, lon, pos.get('altitude',0), pos.get('locationSource','')))
                    print(f"[{ts}] 📍 {get_name(from_id) if from_id else '?'}: {lat:.5f}, {lon:.5f}")
            elif DEBUG_PACKETS:
                print(f"[{ts}] 📍 Пропущена позиция от {get_name(from_id)} (статистика отключена)")

        elif portnum == 'TELEMETRY_APP':
            if should_collect_stats(from_id):
                dm = decoded.get('telemetry', {}).get('deviceMetrics', {})
                if dm.get('batteryLevel') is not None:
                    cur.execute("INSERT INTO telemetry (ts,node_id,battery_level,voltage,channel_util,air_util_tx,uptime_secs) VALUES (?,?,?,?,?,?,?)",
                        (ts, from_id, dm.get('batteryLevel'), dm.get('voltage'),
                         dm.get('channelUtilization'), dm.get('airUtilTx'), dm.get('uptimeSeconds')))
                    print(f"[{ts}] 🔋 {get_name(from_id) if from_id else '?'}: {dm.get('batteryLevel')}% {dm.get('voltage')}V")
                
                env = decoded.get('telemetry', {}).get('environmentMetrics', {})
                if env:
                    temp = env.get('temperature')
                    humidity = env.get('relative_humidity')
                    pressure = env.get('barometric_pressure')
                    if temp is not None or humidity is not None:
                        print(f"[{ts}] 🌡️ {get_name(from_id) if from_id else '?'}: {temp}°C, {humidity}% влажн.")
            elif DEBUG_PACKETS:
                print(f"[{ts}] 🔋 Пропущена телеметрия от {get_name(from_id)} (статистика отключена)")

        elif portnum == 'NODEINFO_APP':
            user = decoded.get('user', {})
            
            # Проверяем, новый ли это узел или изменилось ли имя
            with get_db() as cur:
                existing = cur.execute("SELECT long_name FROM nodes WHERE node_id=?", (from_id,)).fetchone()
                is_new = existing is None
                old_name = existing[0] if existing else None
            
            upsert_node(from_id, user)
            
            if is_new:
                print(f"[{ts}] 🆕 НОВАЯ НОДА: {user.get('longName')} [{user.get('hwModel')}]")
            elif old_name and old_name != user.get('longName') and old_name != from_id:
                print(f"[{ts}] ✏️ УЗЕЛ СМЕНИЛ ИМЯ: {old_name} → {user.get('longName')}")
            
            # Принудительно обновляем запись в certificates
            public_key = user.get('publicKey', '')
            firmware_version = decoded.get('firmwareVersion', '0.0.0')
            update_certificate(from_id, public_key, firmware_version)
            
            status = check_certificate_status(from_id, public_key, firmware_version)
            status_emoji = '🟢' if status == 'verified' else '🔴' if status == 'changed' else '🟡' if status == 'old_firmware' else '⚪'
            print(f"[{ts}] 👤 {user.get('longName')} [{user.get('hwModel')}] {status_emoji} PKI: {status}")
            
            try:
                ws_module.notify_node_update({
                    'node_id': from_id,
                    'long_name': user.get('longName', ''),
                    'short_name': user.get('shortName', ''),
                    'hw_model': user.get('hwModel', ''),
                    'role': user.get('role', 'CLIENT'),
                    'last_seen': ts,
                    'firmware_version': firmware_version
                })
            except:
                pass

        elif portnum == 'LOCAL_STATS_APP':
            if should_collect_stats(from_id):
                stats = decoded.get('localStats', {})
                if stats:
                    cur.execute("""
                        INSERT INTO network_stats (ts, node_id, num_online_nodes, num_total_nodes,
                                                   num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        ts,
                        from_id,
                        stats.get('num_online_nodes', 0),
                        stats.get('num_total_nodes', 0),
                        stats.get('num_packets_tx', 0),
                        stats.get('num_packets_rx', 0),
                        stats.get('num_packets_rx_bad', 0),
                        stats.get('num_tx_relay', 0)
                    ))
                    print(f"[{ts}] 📊 Статистика от {get_name(from_id) if from_id else '?'}: "
                          f"TX={stats.get('num_packets_tx', 0)}, "
                          f"RX={stats.get('num_packets_rx', 0)}, "
                          f"Bad={stats.get('num_packets_rx_bad', 0)}, "
                          f"Relay={stats.get('num_tx_relay', 0)}, "
                          f"Online={stats.get('num_online_nodes', 0)}/{stats.get('num_total_nodes', 0)}")
                    
                    try:
                        ws_module.notify_stats_update({
                            'ts': ts,
                            'node_id': from_id,
                            'num_packets_tx': stats.get('num_packets_tx', 0),
                            'num_packets_rx': stats.get('num_packets_rx', 0),
                            'num_packets_rx_bad': stats.get('num_packets_rx_bad', 0),
                            'num_tx_relay': stats.get('num_tx_relay', 0)
                        })
                    except:
                        pass
            elif DEBUG_PACKETS:
                print(f"[{ts}] 📊 Пропущена статистика от {get_name(from_id)} (статистика отключена)")

        elif portnum == 'ROUTING_APP' or portnum == 'TRACEROUTE_APP':
            trace_module.process_packet(packet, ts, from_id, to_id, decoded, cur)

        else:
            from_name = get_name(from_id) if from_id else "?"
            print(f"[{ts}] 📦 {from_name} → {portnum}")

def onConnection(interface, topic=pub.AUTO_TOPIC):
    with interface_lock:
        iface_ref[0] = interface
    interface_ready.set()
    nodes = interface.nodes or {}
    with get_db() as cur:
        for nid, n in nodes.items():
            if n.get('user'): 
                upsert_node(nid, n['user'])
                user = n.get('user', {})
                public_key = user.get('publicKey', '')
                firmware_version = n.get('firmwareVersion', '0.0.0')
                update_certificate(nid, public_key, firmware_version)
            else:
                ensure_node_exists(nid)
                # Также создаём запись в certificates, если её нет
                cur.execute("""
                    INSERT OR IGNORE INTO certificates (node_id, valid, status, public_key, first_seen, last_seen, key_changed)
                    VALUES (?, 0, 'none', NULL, ?, ?, 0)
                """, (nid, now(), now()))
            
            pos = n.get('position', {})
            if pos.get('latitude') and should_collect_stats(nid):
                cur.execute("INSERT OR IGNORE INTO positions (ts,node_id,latitude,longitude,altitude,source) VALUES (?,?,?,?,?,?)",
                    (now(), nid, pos['latitude'], pos.get('longitude',0),
                     pos.get('altitude',0), pos.get('locationSource','')))
    
    print("📻 Загрузка информации о каналах...")
    load_channels_from_interface(interface)
    channels_loaded.set()
    
    print(f"✅ Подключено | узлов: {len(nodes)} | БД: {DB_NAME}")
    print(f"🌐 API слушает на порту {API_PORT}\n")

def onDisconnect(interface, topic=pub.AUTO_TOPIC):
    print(f"⚠️  Отключение от устройства, пытаемся переподключиться...")
    interface_ready.clear()
    with interface_lock:
        iface_ref[0] = None

def get_health_status():
    with interface_lock:
        iface_ok = iface_ref[0] is not None
    
    db_ok = False
    try:
        with get_db() as cur:
            cur.execute("SELECT 1")
            db_ok = True
    except:
        pass
    
    status = 'ok' if iface_ok and db_ok else 'degraded'
    
    return {
        'status': status,
        'version': VERSION,
        'uptime': time.time() - START_TIME,
        'interface': iface_ok,
        'database': db_ok,
        'debug_packets': DEBUG_PACKETS,
        'debug_outgoing': DEBUG_OUTGOING,
        'timestamp': now()
    }

class ApiHandler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    @require_auth
    def do_GET(self):
        global DEBUG_PACKETS, DEBUG_OUTGOING
        
        if self.path == '/health':
            return self._json(get_health_status())
        
        if self.path == '/ping':
            return self._json({'status': 'ok', 'time': now()})
        
        if self.path == '/api/debug_status':
            return self._json({
                'debug_packets': DEBUG_PACKETS,
                'debug_outgoing': DEBUG_OUTGOING,
                'version': VERSION
            })
        
        if self.path == '/nodes':
            with get_db() as cur:
                if cur is None:
                    return self._json([])
                
                rows = cur.execute("""
                    SELECT node_id, long_name, short_name, hw_model, role, last_seen,
                           firmware_version, public_key
                    FROM nodes 
                    WHERE node_id IS NOT NULL AND node_id != ''
                    ORDER BY last_seen DESC
                """).fetchall()
                
                positions = {}
                try:
                    pos_rows = cur.execute("""
                        SELECT node_id, latitude, longitude 
                        FROM positions 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM positions)
                        ORDER BY ts DESC
                    """).fetchall()
                    for row in pos_rows:
                        if row[0] not in positions:
                            positions[row[0]] = {'lat': row[1], 'lon': row[2]}
                except:
                    pass
                
                telemetry = {}
                try:
                    tele_rows = cur.execute("""
                        SELECT node_id, battery_level, voltage 
                        FROM telemetry 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM telemetry)
                        ORDER BY ts DESC
                    """).fetchall()
                    for row in tele_rows:
                        if row[0] not in telemetry:
                            telemetry[row[0]] = {
                                'batteryLevel': row[1],
                                'voltage': row[2]
                            }
                except:
                    pass
                
                result = []
                for row in rows:
                    node_data = {
                        'id': row[0],
                        'longName': row[1] or row[0],
                        'shortName': row[2] or row[0][-4:],
                        'hwModel': row[3] or '—',
                        'role': row[4] or 'CLIENT',
                        'lastSeen': row[5],
                        'firmwareVersion': row[6] or '0.0.0',
                        'publicKey': row[7] if len(row) > 7 else None
                    }
                    if row[0] in positions:
                        node_data['latitude'] = positions[row[0]]['lat']
                        node_data['longitude'] = positions[row[0]]['lon']
                    if row[0] in telemetry:
                        node_data['batteryLevel'] = telemetry[row[0]]['batteryLevel']
                        node_data['voltage'] = telemetry[row[0]]['voltage']
                    result.append(node_data)
            
            return self._json(result)

        if self.path == '/me':
            with interface_lock:
                iface = iface_ref[0]
            if iface and iface.myInfo:
                my_id = '!' + format(iface.myInfo.my_node_num, 'x')
                return self._json({'id': my_id})
            return self._json({'id': 'me'})
        
        if self.path == '/api/certificates':
            with interface_lock:
                iface = iface_ref[0]
            
            if not iface:
                return self._json({'error': 'radio not ready'}, 503)
            
            try:
                certificates = get_certificates_from_interface(iface)
                return self._json(certificates)
            except Exception as e:
                print(f"[ERROR] Get certificates error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({})

        if self.path.startswith('/api/network_stats'):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            node_id = params.get('node_id', [None])[0]
            limit = min(int(params.get('limit', [200])[0]), 500)
            
            with get_db() as cur:
                if node_id:
                    rows = cur.execute("""
                        SELECT ts, node_id, num_online_nodes, num_total_nodes,
                               num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay
                        FROM network_stats 
                        WHERE node_id = ?
                        ORDER BY ts DESC LIMIT ?
                    """, (node_id, limit)).fetchall()
                else:
                    rows = cur.execute("""
                        SELECT ts, node_id, num_online_nodes, num_total_nodes,
                               num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay
                        FROM network_stats 
                        ORDER BY ts DESC LIMIT ?
                    """, (limit,)).fetchall()
                
                result = []
                for row in rows:
                    result.append({
                        'ts': row[0],
                        'node_id': row[1],
                        'num_online_nodes': row[2],
                        'num_total_nodes': row[3],
                        'num_packets_tx': row[4],
                        'num_packets_rx': row[5],
                        'num_packets_rx_bad': row[6],
                        'num_tx_relay': row[7]
                    })
            return self._json(result)

        if self.path.startswith('/api/messages/channel'):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            channel = params.get('channel', [None])[0]
            limit = min(int(params.get('limit', [100])[0]), 500)
            
            if channel is None:
                return self._json({'error': 'channel required'}, 400)
            
            with get_db() as cur:
                rows = cur.execute("""
                    SELECT id, ts, from_id, to_id, text, outgoing, hops_away, channel
                    FROM messages 
                    WHERE channel = ?
                    ORDER BY ts DESC LIMIT ?
                """, (int(channel), limit)).fetchall()
                
                result = []
                for row in rows:
                    msg = {
                        'id': row[0],
                        'ts': row[1],
                        'from_id': row[2],
                        'to_id': row[3],
                        'text': row[4],
                        'outgoing': row[5],
                        'hops_away': row[6],
                        'channel': row[7]
                    }
                    result.append(msg)
            
            return self._json(list(reversed(result)))

        if self.path == '/traceroutes' or self.path.startswith('/traceroutes?'):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            dest = params.get('dest', [None])[0]
            limit = min(int(params.get('limit', [50])[0]), 200)
            
            with get_db() as cur:
                if dest:
                    rows = cur.execute("""
                        SELECT * FROM traceroutes 
                        WHERE to_id=? OR from_id=?
                        ORDER BY ts DESC LIMIT ?
                    """, (dest, dest, limit)).fetchall()
                else:
                    rows = cur.execute("""
                        SELECT * FROM traceroutes 
                        ORDER BY ts DESC LIMIT ?
                    """, (limit,)).fetchall()
                
                result = []
                for row in rows:
                    route = row[4]
                    if isinstance(route, str):
                        try:
                            route = json.loads(route)
                        except:
                            pass
                    
                    result.append({
                        'id': row[0],
                        'ts': row[1],
                        'from_id': row[2],
                        'to_id': row[3],
                        'route': route,
                        'hops': row[5],
                        'success': row[6] if len(row) > 6 else 1
                    })
            return self._json(result)

        if self.path == '/myconfig':
            with interface_lock:
                iface = iface_ref[0]
            if not iface or not iface.myInfo:
                return self._json({'error': 'radio not ready'}, 503)
            
            try:
                my_id = '!' + format(iface.myInfo.my_node_num, 'x')
                
                config_data = {
                    'owner': {
                        'long_name': getattr(iface.myInfo, 'long_name', 'Unknown'),
                        'short_name': getattr(iface.myInfo, 'short_name', 'Unknown')
                    },
                    'device': {
                        'model': 'Unknown',
                        'role': 'CLIENT'
                    },
                    'region': None,
                    'location': {
                        'latitude': None,
                        'longitude': None,
                        'altitude': None
                    },
                    'power': {
                        'battery_level': None,
                        'voltage': None
                    }
                }
                
                node_info = iface.nodes.get(my_id, {})
                if node_info:
                    config_data['device']['model'] = node_info.get('hwModel', 'Unknown')
                    config_data['device']['role'] = node_info.get('role', 'CLIENT')
                    if node_info.get('user'):
                        config_data['owner']['long_name'] = node_info['user'].get('longName', config_data['owner']['long_name'])
                        config_data['owner']['short_name'] = node_info['user'].get('shortName', config_data['owner']['short_name'])
                
                with get_db() as cur:
                    try:
                        pos = cur.execute("""
                            SELECT latitude, longitude, altitude 
                            FROM positions 
                            WHERE node_id=? 
                            ORDER BY ts DESC LIMIT 1
                        """, (my_id,)).fetchone()
                        if pos:
                            config_data['location']['latitude'] = pos[0]
                            config_data['location']['longitude'] = pos[1]
                            config_data['location']['altitude'] = pos[2]
                    except:
                        pass
                    
                    try:
                        tele = cur.execute("""
                            SELECT battery_level, voltage 
                            FROM telemetry 
                            WHERE node_id=? 
                            ORDER BY ts DESC LIMIT 1
                        """, (my_id,)).fetchone()
                        if tele:
                            config_data['power']['battery_level'] = tele[0]
                            config_data['power']['voltage'] = tele[1]
                    except:
                        pass
                
                return self._json(config_data)
                
            except Exception as e:
                print(f"[ERROR] Get config error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'error': str(e)}, 500)

        if self.path == '/lora_config':
            with interface_lock:
                iface = iface_ref[0]
            if not iface or not iface.myInfo:
                return self._json({'error': 'radio not ready'}, 503)
            
            try:
                lora_config = {}
                
                if hasattr(iface.localNode, 'localConfig') and iface.localNode.localConfig:
                    try:
                        if hasattr(iface.localNode.localConfig, 'lora'):
                            lora = iface.localNode.localConfig.lora
                            if lora:
                                lora_config = {
                                    'region': str(lora.region) if hasattr(lora, 'region') else 'UNSET',
                                    'modem_preset': str(lora.modem_preset) if hasattr(lora, 'modem_preset') else 'LONG_FAST',
                                    'hop_limit': getattr(lora, 'hop_limit', 3),
                                    'tx_power': getattr(lora, 'tx_power', 0),
                                    'bandwidth': getattr(lora, 'bandwidth', 0),
                                    'spread_factor': getattr(lora, 'spread_factor', 0),
                                    'coding_rate': getattr(lora, 'coding_rate', 0),
                                    'frequency_offset': getattr(lora, 'frequency_offset', 0),
                                    'tx_enabled': getattr(lora, 'tx_enabled', True),
                                    'override_frequency': getattr(lora, 'override_frequency', 0)
                                }
                    except Exception as e:
                        print(f"[DEBUG] Error reading localConfig.lora: {e}")
                
                if not lora_config and hasattr(iface, 'radioConfig') and iface.radioConfig:
                    try:
                        if hasattr(iface.radioConfig, 'preferences'):
                            prefs = iface.radioConfig.preferences
                            if prefs:
                                lora_config = {
                                    'region': str(prefs.region) if hasattr(prefs, 'region') else 'UNSET',
                                    'modem_preset': str(prefs.modem_preset) if hasattr(prefs, 'modem_preset') else 'LONG_FAST',
                                    'hop_limit': getattr(prefs, 'hop_limit', 3),
                                    'tx_power': getattr(prefs, 'tx_power', 0),
                                    'tx_enabled': getattr(prefs, 'is_tx_enabled', True)
                                }
                    except Exception as e:
                        print(f"[DEBUG] Error reading radioConfig: {e}")
                
                return self._json(lora_config if lora_config else {'info': 'no lora config available'})
                
            except Exception as e:
                print(f"[ERROR] Get LoRa config error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'error': str(e)}, 500)

        if self.path == '/channels':
            try:
                channels_data = get_channels_from_db()
                
                primary_channel = None
                for ch in channels_data:
                    if ch['role'] == 'PRIMARY' or ch['index'] == 0:
                        primary_channel = ch
                        break
                
                return self._json({
                    'channels': channels_data,
                    'primary_channel': primary_channel,
                    'count': len(channels_data),
                    'cached_at': channels_data[0]['ts'] if channels_data else None
                })
                
            except Exception as e:
                print(f"[ERROR] Get channels error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'error': str(e)}, 500)

        if self.path == '/channels/refresh':
            with interface_lock:
                iface = iface_ref[0]
            if not iface or not iface.myInfo:
                return self._json({'error': 'radio not ready'}, 503)
            
            try:
                channels_data = load_channels_from_interface(iface)
                return self._json({
                    'ok': True,
                    'channels': channels_data,
                    'count': len(channels_data)
                })
            except Exception as e:
                print(f"[ERROR] Refresh channels error: {e}")
                return self._json({'error': str(e)}, 500)

        if self.path == '/api/bot/config':
            return self._json(bot.get_bot_config())

        self._json({'error': 'not found'}, 404)

    @require_auth
    def do_POST(self):
        global DEBUG_PACKETS, DEBUG_OUTGOING
        
        # --- ОТПРАВКА СООБЩЕНИЙ ---
        if self.path == '/send':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            text = body.get('text', '').strip()
            dest = body.get('dest', '').strip()

            if not text:
                return self._json({'ok': False, 'error': 'empty'}, 400)

            with interface_lock:
                iface = iface_ref[0]
            if not iface:
                return self._json({'ok': False, 'error': 'radio offline'}, 503)

            try:
                # Определяем тип получателя
                is_channel = dest.startswith('#')
                is_private = dest.startswith('!')
                
                BROADCAST_ADDR = 0xFFFFFFFF
                
                if is_channel:
                    channel_num = int(dest[1:])
                    print(f"[DEBUG] Отправка в канал #{channel_num}, текст: {text[:50]}...")
                    
                    sent = False
                    
                    if hasattr(iface, 'sendText'):
                        try:
                            iface.sendText(text, destinationId=BROADCAST_ADDR, channelIndex=channel_num)
                            print(f"[{now()}] 📤 → Приватный канал #{channel_num} (sendText): {text[:50]}...")
                            sent = True
                        except TypeError as e:
                            print(f"[DEBUG] sendText with channelIndex failed: {e}")
                        except Exception as e:
                            print(f"[DEBUG] sendText error: {e}")
                    
                    if not sent and hasattr(iface, 'sendData'):
                        try:
                            iface.sendData(
                                text.encode('utf-8'),
                                destinationId=BROADCAST_ADDR,
                                channelIndex=channel_num
                            )
                            print(f"[{now()}] 📤 → Приватный канал #{channel_num} (sendData): {text[:50]}...")
                            sent = True
                        except Exception as e:
                            print(f"[DEBUG] sendData error: {e}")
                    
                    if not sent:
                        iface.sendText(text)
                        print(f"[{now()}] 📤 → Приватный канал #{channel_num} (broadcast fallback): {text[:50]}...")
                    
                elif is_private:
                    try:
                        iface.sendText(text, destinationId=dest)
                        print(f"[{now()}] 📤 → Личное сообщение {dest}: {text[:50]}...")
                    except Exception as e:
                        print(f"[ERROR] Send to node error: {e}")
                        return self._json({'ok': False, 'error': f'Send to node failed: {str(e)}'}, 500)
                else:
                    try:
                        iface.sendText(text)
                        print(f"[{now()}] 📤 → Broadcast: {text[:50]}...")
                    except Exception as e:
                        print(f"[ERROR] Send broadcast error: {e}")
                        return self._json({'ok': False, 'error': f'Broadcast failed: {str(e)}'}, 500)

                # Сохраняем сообщение в БД
                ts = now()
                my_id = '!' + format(iface.myInfo.my_node_num, 'x') if iface.myInfo else 'me'
                
                with get_db() as cur:
                    if is_channel:
                        channel_num = int(dest[1:])
                        to_id = f"#{channel_num}"
                        cur.execute("""INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel) 
                            VALUES (?,?,?,?,?,?,?)""",
                            (ts, my_id, to_id, text, 1, 0, channel_num))
                    elif is_private:
                        cur.execute("""INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel) 
                            VALUES (?,?,?,?,?,?,?)""",
                            (ts, my_id, dest, text, 1, 0, 0))
                    else:
                        cur.execute("""INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel) 
                            VALUES (?,?,?,?,?,?,?)""",
                            (ts, my_id, 'broadcast', text, 1, 0, 0))
                
                return self._json({'ok': True})
                
            except Exception as e:
                print(f"[ERROR] Send error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 500)

        if self.path == '/traceroute':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            dest = body.get('dest', '').strip()

            if not dest:
                return self._json({'ok': False, 'error': 'no destination'}, 400)

            with interface_lock:
                iface = iface_ref[0]
            if not iface:
                return self._json({'ok': False, 'error': 'radio offline'}, 503)

            try:
                debug_print_outgoing_traceroute(dest)
                
                result = trace_module.send_traceroute_request(iface, dest)
                
                ts = now()
                my_id = '!' + format(iface.myInfo.my_node_num, 'x') if iface.myInfo else 'me'
                
                with get_db() as cur:
                    cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                        (ts, my_id, dest, json.dumps([]), 0, 0))
                
                print(f"[{ts}] 🔍 Запрос traceroute к {dest}")
                return self._json({'ok': result, 'message': 'traceroute sent (async)'})
                
            except Exception as e:
                import traceback
                print("[ERROR] Ошибка при отправке traceroute:")
                traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 500)

        if self.path == '/api/mark_read':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            node_id = body.get('node_id', '')
            
            if node_id:
                current_time = datetime.now().isoformat(timespec='seconds')
                with get_db() as cur:
                    cur.execute("""
                        INSERT OR REPLACE INTO last_read (node_id, last_read_time)
                        VALUES (?, ?)
                    """, (node_id, current_time))
                return self._json({'ok': True})
            else:
                return self._json({'ok': False, 'error': 'no node_id'}, 400)

        if self.path == '/api/clear_chat_by_dest':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            dest = body.get('dest', 'broadcast')
            keep_days = body.get('keep_days', 0)
            
            try:
                with get_db() as cur:
                    deleted_messages = 0
                    reset_bot_needed = False
                    
                    if dest == 'broadcast':
                        if keep_days > 0:
                            cur.execute("""
                                DELETE FROM messages 
                                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                                  AND (channel = 0 OR channel IS NULL)
                                  AND ts < datetime('now', ?)
                            """, (f'-{keep_days} days',))
                        else:
                            cur.execute("""
                                DELETE FROM messages 
                                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                                  AND (channel = 0 OR channel IS NULL)
                            """)
                        deleted_messages = cur.rowcount
                        reset_bot_needed = True
                        print(f"[{now()}] 🧹 Очистка Broadcast чата, удалено {deleted_messages} сообщений")
                        
                    elif dest.startswith('channel_'):
                        channel_idx = int(dest.split('_')[1])
                        if keep_days > 0:
                            cur.execute("""
                                DELETE FROM messages 
                                WHERE channel = ? AND ts < datetime('now', ?)
                            """, (channel_idx, f'-{keep_days} days'))
                        else:
                            cur.execute("DELETE FROM messages WHERE channel = ?", (channel_idx,))
                        deleted_messages = cur.rowcount
                        print(f"[{now()}] 🧹 Очистка канала #{channel_idx}, удалено {deleted_messages} сообщений")
                        
                    else:
                        if keep_days > 0:
                            cur.execute("""
                                DELETE FROM messages 
                                WHERE (from_id = ? OR to_id = ?)
                                  AND (channel = 0 OR channel IS NULL)
                                  AND ts < datetime('now', ?)
                            """, (dest, dest, f'-{keep_days} days'))
                        else:
                            cur.execute("""
                                DELETE FROM messages 
                                WHERE (from_id = ? OR to_id = ?)
                                  AND (channel = 0 OR channel IS NULL)
                            """, (dest, dest))
                        deleted_messages = cur.rowcount
                        print(f"[{now()}] 🧹 Очистка личного чата с {dest}, удалено {deleted_messages} сообщений")
                    
                    # Сбрасываем состояние бота ТОЛЬКО для broadcast чата
                    if reset_bot_needed:
                        try:
                            bot.reset_bot_state("broadcast")
                            print(f"[{now()}] 🤖 Состояние бота сброшено (broadcast_last_id=0)")
                        except Exception as e:
                            print(f"[{now()}] ⚠️ Ошибка сброса состояния бота: {e}")
                    
                    try:
                        ws_module.notify_chat_cleared(dest, deleted_messages)
                    except:
                        pass
                    
                    return self._json({
                        'ok': True,
                        'deleted_messages': deleted_messages,
                        'dest': dest,
                        'message': f'Очищено {deleted_messages} сообщений'
                    })
                    
            except Exception as e:
                print(f"[ERROR] Clear chat error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 500)

        if self.path == '/api/clear_chat':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length)) if length > 0 else {}
            keep_days = body.get('keep_days', 0)
            
            try:
                with get_db() as cur:
                    if keep_days > 0:
                        cur.execute("""
                            DELETE FROM messages 
                            WHERE ts < datetime('now', ?)
                        """, (f'-{keep_days} days',))
                        messages_deleted = cur.rowcount
                        
                        cur.execute("""
                            DELETE FROM packets 
                            WHERE ts < datetime('now', ?)
                        """, (f'-{keep_days} days',))
                        packets_deleted = cur.rowcount
                    else:
                        cur.execute("DELETE FROM messages")
                        messages_deleted = cur.rowcount
                        
                        cur.execute("DELETE FROM packets")
                        packets_deleted = cur.rowcount
                    
                    print(f"[{now()}] 🗑️ Полная очистка чата: удалено сообщений={messages_deleted}, пакетов={packets_deleted}")
                    
                    # При полной очистке сбрасываем состояние бота
                    try:
                        bot.reset_bot_state("all")
                        print(f"[{now()}] 🤖 Состояние бота полностью сброшено")
                    except Exception as e:
                        print(f"[{now()}] ⚠️ Ошибка сброса состояния бота: {e}")
                    
                    try:
                        ws_module.notify_chat_cleared('all', messages_deleted)
                    except:
                        pass
                    
                    return self._json({
                        'ok': True,
                        'deleted_messages': messages_deleted,
                        'deleted_packets': packets_deleted,
                        'message': f'Очищено {messages_deleted} сообщений и {packets_deleted} пакетов'
                    })
                    
            except Exception as e:
                print(f"[ERROR] Clear all chat error: {e}")
                return self._json({'ok': False, 'error': str(e)}, 500)

        if self.path == '/api/clear_traceroutes':
            try:
                with get_db() as cur:
                    deleted = trace_module.clear_traceroutes(cur)
                print(f"[{now()}] 🗑️ Данные traceroute очищены (удалено {deleted} записей)")
                return self._json({'ok': True, 'deleted': deleted})
            except Exception as e:
                print(f"[ERROR] Clear traceroutes error: {e}")
                return self._json({'ok': False, 'error': str(e)}, 500)

        if self.path == '/api/nodes/delete':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            node_ids = body.get('node_ids', [])
            
            if not node_ids:
                return self._json({'ok': False, 'error': 'no node_ids'}, 400)
            
            try:
                with get_db() as cur:
                    placeholders = ','.join('?' * len(node_ids))
                    
                    cur.execute(f"DELETE FROM messages WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                               node_ids + node_ids)
                    messages_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM packets WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                               node_ids + node_ids)
                    packets_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM positions WHERE node_id IN ({placeholders})", node_ids)
                    positions_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM telemetry WHERE node_id IN ({placeholders})", node_ids)
                    telemetry_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM traceroutes WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                               node_ids + node_ids)
                    traceroutes_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM certificates WHERE node_id IN ({placeholders})", node_ids)
                    certificates_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM network_stats WHERE node_id IN ({placeholders})", node_ids)
                    stats_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM last_read WHERE node_id IN ({placeholders})", node_ids)
                    last_read_deleted = cur.rowcount
                    
                    cur.execute(f"DELETE FROM nodes WHERE node_id IN ({placeholders})", node_ids)
                    nodes_deleted = cur.rowcount
                    
                    for node_id in node_ids:
                        try:
                            ws_module.notify_node_deleted(node_id)
                        except:
                            pass
                
                print(f"[{now()}] 🗑️ Удалены узлы: {node_ids}")
                return self._json({
                    'ok': True,
                    'deleted_count': nodes_deleted,
                    'details': {
                        'nodes': nodes_deleted,
                        'messages': messages_deleted,
                        'packets': packets_deleted,
                        'positions': positions_deleted,
                        'telemetry': telemetry_deleted,
                        'traceroutes': traceroutes_deleted,
                        'certificates': certificates_deleted,
                        'network_stats': stats_deleted,
                        'last_read': last_read_deleted
                    }
                })
            except Exception as e:
                print(f"[ERROR] Delete nodes error: {e}")
                return self._json({'ok': False, 'error': str(e)}, 500)

        # --- API для управления ботом ---
        # ВСЕ ЭНДПОИНТЫ БОТА С ЯВНОЙ ОТПРАВКОЙ JSON ОТВЕТА
        
        if self.path == '/api/bot/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            enabled = body.get('enabled', True)
            result = bot.toggle_bot(enabled)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
            return

        if self.path == '/api/bot/rule/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            rule_name = body.get('rule', '')
            enabled = body.get('enabled', True)
            if rule_name:
                result = bot.toggle_rule(rule_name, enabled)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())
                return
            else:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'ok': False, 'error': 'no rule name'}).encode())
                return

        if self.path == '/api/bot/broadcast/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            enabled = body.get('enabled', True)
            result = bot.toggle_broadcast(enabled)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
            return

        if self.path == '/api/bot/channels/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            enabled = body.get('enabled', True)
            result = bot.toggle_channels(enabled)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
            return

        if self.path == '/api/bot/private/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            enabled = body.get('enabled', True)
            result = bot.toggle_private(enabled)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
            return

        if self.path == '/api/bot/reset':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            chat_type = body.get('chat_type', 'broadcast')
            chat_id = body.get('chat_id', None)
            
            if chat_type == 'all':
                result = bot.reset_bot_state('all')
            elif chat_type == 'broadcast':
                result = bot.reset_bot_state('broadcast')
            elif chat_type == 'channels':
                state = bot.load_bot_state()
                state['channels'] = {}
                bot.save_bot_state(state)
                result = {'ok': True}
            elif chat_type == 'private':
                state = bot.load_bot_state()
                state['private'] = {}
                bot.save_bot_state(state)
                result = {'ok': True}
            else:
                result = {'ok': False, 'error': 'unknown chat_type'}
            
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
            return

        self._json({'error': 'not found'}, 404)

def run_api():
    server = ThreadingHTTPServer(('0.0.0.0', API_PORT), ApiHandler)
    print(f"🌐 API коллектора слушает на 0.0.0.0:{API_PORT}")
    if ENABLE_AUTH:
        print(f"🔐 Аутентификация включена. Используйте заголовок: Authorization: Bearer {API_KEY}")
    else:
        print(f"⚠️ Аутентификация выключена - небезопасно для production!")
    server.serve_forever()

def close_interface_safe():
    global current_interface
    with interface_lock:
        if current_interface:
            try:
                print("  Закрытие старого интерфейса...")
                current_interface.close()
            except:
                pass
            current_interface = None
            iface_ref[0] = None
    time.sleep(2)

def connect_to_device():
    retry_count = 0
    while running:
        try:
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
                return interface
            else:
                print("❌ Таймаут ожидания подключения")
                close_interface_safe()
                
        except Exception as e:
            print(f"❌ Ошибка подключения: {e}")
            close_interface_safe()
        
        retry_count += 1
        if running:
            print(f"Повторная попытка через 5 секунд...")
            time.sleep(5)
    
    return None

def signal_handler(sig, frame):
    global running
    print("\n⏹ Получен сигнал остановки...")
    running = False
    close_interface_safe()
    if db:
        db.close()
    sys.exit(0)

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

pub.subscribe(onReceive,    "meshtastic.receive")
pub.subscribe(onConnection, "meshtastic.connection.established")
pub.subscribe(onDisconnect, "meshtastic.connection.lost")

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

threading.Thread(target=run_api, daemon=True).start()

try:
    ws_module.init_websocket(WEBSOCKET_PORT, ENABLE_AUTH, API_KEY)
    ws_module.start()
    print(f"🔌 WebSocket сервер запущен на порту {WEBSOCKET_PORT}")
except Exception as e:
    print(f"⚠️ WebSocket сервер не запущен: {e}")

try:
    while running:
        interface = connect_to_device()
        if interface is None:
            continue
        
        while running and interface_ready.is_set():
            time.sleep(1)
        
        if running:
            print("⚠️  Потеря связи, переподключаемся...")
            close_interface_safe()
            
except KeyboardInterrupt:
    print("\n⏹ Остановлено")
    running = False
    close_interface_safe()
    if db:
        db.close()
