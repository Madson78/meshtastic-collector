#!/usr/bin/env python3
"""
Утилиты для работы с узлами Meshtastic
Версия 4.6 - УБРАН жёсткий дефолт, все настройки только из конфига
"""

import os
import json
import shutil
import sqlite3
import subprocess
import sys
import time
import threading
import base64
import zlib
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List

# Глобальные переменные
iface_ref = None
interface_lock = None
get_db_connection = None
update_node_from_user_data = None

# Конфигурация (только из переданного deps, без жёстких дефолтов!)
CONFIG = {
    'mode': None,
    'tcp_host': None,
    'usb_port': None
}

# Schmidt: во время ожидания ребута после сброса NodeDB подавляем ранние
# connection.established от внутреннего TCP-реконнекта, чтобы не писать
# «Подключено | узлов: 1» до реальной перезагрузки устройства.
_nodedb_reset_wait_active = False
_nodedb_reset_wait_lock = threading.Lock()
_deferred_connection = None


def begin_nodedb_reset_wait() -> None:
    global _nodedb_reset_wait_active, _deferred_connection
    with _nodedb_reset_wait_lock:
        _nodedb_reset_wait_active = True
        _deferred_connection = None


def is_nodedb_reset_wait_active() -> bool:
    with _nodedb_reset_wait_lock:
        return _nodedb_reset_wait_active


def defer_connection_during_nodedb_reset(interface) -> bool:
    """True = событие connection.established отложено до конца ожидания ребута."""
    global _deferred_connection
    with _nodedb_reset_wait_lock:
        if not _nodedb_reset_wait_active:
            return False
        _deferred_connection = interface
        return True


def end_nodedb_reset_wait() -> object:
    """Снимает подавление и возвращает отложенное событие подключения, если было."""
    global _nodedb_reset_wait_active, _deferred_connection
    with _nodedb_reset_wait_lock:
        _nodedb_reset_wait_active = False
        deferred = _deferred_connection
        _deferred_connection = None
        return deferred

# Узлы, для которых автоматический запрос NodeInfo уже отправлялся
# (однократно на появление узла, чтобы не засорять эфир).
_name_auto_requested = set()
_name_auto_requested_lock = threading.Lock()


def node_name_was_auto_requested(node_id) -> bool:
    with _name_auto_requested_lock:
        return node_id in _name_auto_requested


def mark_node_name_auto_requested(node_id) -> None:
    with _name_auto_requested_lock:
        _name_auto_requested.add(node_id)


def forget_node_name_auto_requests(node_ids=None) -> None:
    """Сбросить отметку запроса (при удалении узлов/сбросе NodeDB)."""
    with _name_auto_requested_lock:
        if node_ids is None:
            _name_auto_requested.clear()
        else:
            _name_auto_requested.difference_update(set(node_ids))


def init_node_utils(deps):
    global iface_ref, interface_lock, get_db_connection, update_node_from_user_data, CONFIG
    iface_ref = deps.get('iface_ref')
    interface_lock = deps.get('interface_lock')
    get_db_connection = deps.get('get_db')
    update_node_from_user_data = deps.get('update_node')
    
    config = deps.get('config', {})
    if config:
        CONFIG['mode'] = config.get('mode')
        CONFIG['tcp_host'] = config.get('tcp_host')
        CONFIG['usb_port'] = config.get('usb_port')
    else:
        print("[NodeUtils] ⚠️ ВНИМАНИЕ: конфигурация не передана! Удаление узлов с устройства может не работать.")
    
    print(f"✅ NodeUtils модуль инициализирован (v4.6)")
    print(f"   - Режим: {CONFIG.get('mode', 'не задан')}")
    if CONFIG.get('mode') == 'tcp':
        print(f"   - TCP хост: {CONFIG.get('tcp_host', 'не задан')}")
    elif CONFIG.get('mode') == 'usb':
        print(f"   - USB порт: {CONFIG.get('usb_port', 'не задан')}")
    print(f"   - remove_node_from_device доступна")


def now():
    return datetime.now().isoformat(timespec='seconds')


BROADCAST_NUM = 0xFFFFFFFF


def node_num_to_id(num, is_dest: bool = False) -> str:
    """Convert a numeric Meshtastic node number to the '!xxxxxxxx' id form.

    The meshtastic library leaves packet['fromId'] as None when the sender is
    not in its local node DB yet - which is exactly the case for the first
    NODEINFO packet from a new node. In that situation the numeric 'from'/'to'
    field is the only source of the node id.
    """
    try:
        num = int(num)
    except (TypeError, ValueError):
        return ''
    if num == BROADCAST_NUM:
        return '^all' if is_dest else ''
    if num <= 0:
        return ''
    return f'!{num:08x}'


def _to_b64(value) -> str:
    if not value:
        return ''
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode('ascii')
    return str(value)


def extract_packet_security(decoded, packet=None) -> Dict[str, Any]:
    """Извлекает поля безопасности Meshtastic 2.8 из пакета.

    Возвращает XEdDSA-подпись Data, ack_proof из Routing и признак
    PKI-шифрования MeshPacket. Значения bytes приводятся к base64.
    """
    decoded = decoded or {}
    packet = packet or {}
    routing = decoded.get('routing') or {}
    signature = decoded.get('xeddsaSignature') or decoded.get('xeddsa_signature') or ''
    ack_proof = routing.get('ackProof') or routing.get('ack_proof') or ''
    pki_encrypted = bool(packet.get('pkiEncrypted') or packet.get('pki_encrypted'))
    return {
        'signature': _to_b64(signature),
        'ack_proof': _to_b64(ack_proof),
        'pki_encrypted': pki_encrypted,
    }


def timestamp_seconds():
    return int(datetime.now().timestamp())

def time_ago(delta_secs: int) -> str:
    if delta_secs <= 0:
        return "только что"
    intervals = (("год", 31536000), ("месяц", 2592000), ("день", 86400),
                 ("час", 3600), ("мин", 60), ("сек", 1))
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


def validate_node_name(name: str, max_length: int = 63, is_short: bool = False) -> Optional[str]:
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


def validate_node_id(node_id: str) -> bool:
    if not node_id:
        return False
    node_id = node_id.replace('!', '')
    if len(node_id) != 8:
        return False
    try:
        int(node_id, 16)
        return True
    except ValueError:
        return False


def truncate_text(text: str, max_length: int = 100) -> str:
    if not text:
        return ''
    if len(text) <= max_length:
        return text
    return text[:max_length - 3] + '...'


def safe_int(value, default=0):
    try:
        if value is None:
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def safe_float(value, default=0.0):
    try:
        if value is None:
            return default
        return float(value)
    except (ValueError, TypeError):
        return default


def normalize_node_id(node_id):
    if not node_id:
        return node_id
    node_id_str = str(node_id)
    if node_id_str.startswith('!'):
        return node_id_str
    if len(node_id_str) == 8 and all(c in '0123456789abcdefABCDEF' for c in node_id_str):
        return '!' + node_id_str
    return node_id_str


def get_node_num_from_id(node_id):
    clean = node_id.replace('!', '')
    try:
        return int(clean, 16)
    except ValueError:
        return 0


class DeliveryStatus:
    SENDING = 'SENDING'
    SENT = 'SENT'
    DELIVERED = 'DELIVERED'
    READ = 'READ'
    FAILED = 'FAILED'
    TIMEOUT = 'TIMEOUT'
    STALE = 'STALE'
    NAK = 'NAK'
    ACK = 'ACK'
    IMPLICIT_ACK = 'IMPLICIT_ACK'


class NodeRole:
    CLIENT = 'CLIENT'
    CLIENT_MUTE = 'CLIENT_MUTE'
    ROUTER = 'ROUTER'
    REPEATER = 'REPEATER'
    TRACKER = 'TRACKER'
    SENSOR = 'SENSOR'
    TAK = 'TAK'
    TAK_TRACKER = 'TAK_TRACKER'
    
    @classmethod
    def translate(cls, role):
        translations = {
            cls.CLIENT: 'Клиент', cls.CLIENT_MUTE: 'Клиент (немой)',
            cls.ROUTER: 'Маршрутизатор', cls.REPEATER: 'Ретранслятор',
            cls.TRACKER: 'Трекер', cls.SENSOR: 'Сенсор',
            cls.TAK: 'TAK', cls.TAK_TRACKER: 'TAK Трекер'
        }
        return translations.get(role, role)


def get_connection_config() -> Dict[str, Any]:
    """
    Возвращает конфигурацию подключения для CLI.
    Только из переданного CONFIG, без жёстких дефолтов!
    """
    if CONFIG.get('mode') == 'tcp':
        host = CONFIG.get('tcp_host')
        if not host:
            print("[NodeUtils] ❌ Ошибка: TCP режим, но tcp_host не задан в конфиге")
            return {'mode': 'tcp', 'host': None}
        return {'mode': 'tcp', 'host': host}
    elif CONFIG.get('mode') == 'usb':
        port = CONFIG.get('usb_port')
        if not port:
            print("[NodeUtils] ❌ Ошибка: USB режим, но usb_port не задан в конфиге")
            return {'mode': 'usb', 'port': None}
        return {'mode': 'usb', 'port': port}
    else:
        print("[NodeUtils] ❌ Ошибка: режим подключения не задан в конфиге")
        return {'mode': None, 'host': None, 'port': None}


def _meshtastic_cli():
    """Возвращает (команда, env) для запуска meshtastic CLI.

    Ищет скрипт в venv рядом с текущим Python, затем в PATH, и только потом
    запускает ``python -m meshtastic`` с vendor в PYTHONPATH.
    """
    exe = 'meshtastic.exe' if os.name == 'nt' else 'meshtastic'
    venv_cli = os.path.join(os.path.dirname(sys.executable), exe)
    if os.path.isfile(venv_cli):
        return [venv_cli], None
    found = shutil.which('meshtastic')
    if found:
        return [found], None
    env = os.environ.copy()
    vendor = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vendor')
    if os.path.isdir(vendor):
        env['PYTHONPATH'] = vendor + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    shim = (
        "import sys, importlib.metadata as m; "
        "_orig = m.version; "
        "m.version = lambda n: '2.7.11' if n == 'meshtastic' else _orig(n); "
        "sys.argv[0] = 'meshtastic'; "
        "from meshtastic.__main__ import main; main()"
    )
    return [sys.executable, '-c', shim], env


INTERFACE_WAIT_TIMEOUT = 45
_last_admin_refresh = 0.0


def is_interface_online() -> bool:
    """Проверяет, что интерфейс подключён и готов принимать admin-команды."""
    try:
        if iface_ref is None or interface_lock is None:
            return False
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
        if iface is None:
            return False
        # Во время внутреннего реконнекта TCPInterface._startConfig() временно
        # сбрасывает myInfo в None, хотя isConnected может оставаться установленным.
        if hasattr(iface, 'myInfo') and getattr(iface, 'myInfo', None) is None:
            return False
        connected = getattr(iface, 'isConnected', None)
        if connected is not None and hasattr(connected, 'is_set'):
            return connected.is_set()
        return True
    except Exception:
        return False


def wait_for_interface(timeout: float = INTERFACE_WAIT_TIMEOUT) -> bool:
    """Ждёт переподключения интерфейса после сбоя."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_interface_online():
            return True
        time.sleep(0.5)
    return False


def wait_for_interface_reconnect(timeout: float = 120,
                                 previous_interface: Any = None,
                                 min_offline_sec: float = 0.0,
                                 reset_started_at: float | None = None) -> bool:
    """
    Ждёт реальной перезагрузки устройства: сначала спад connection, затем новый
    интерфейс. Обычный wait_for_interface() возвращает True сразу, если старое
    TCP-соединение ещё считается живым, и поэтому даёт ложное «переподключилось».

    min_offline_sec задаёт минимальное время, которое интерфейс должен пробыть
    offline после сброса NodeDB. Важно: offline должен быть НАБЛЮДЁН, а не
    просто «прошло время с начала сброса» — иначе внутренний TCP-reconnect
    до реальной перезагрузки даёт ложное «переподключилось».
    reset_started_at оставлен для совместимости вызовов и в логике не участвует.
    """
    deadline = time.time() + timeout
    if previous_interface is None:
        return wait_for_interface(timeout)

    offline_since = None
    while time.time() < deadline:
        with interface_lock:
            current = iface_ref[0] if iface_ref else None
        online = is_interface_online()
        if current is None or not online:
            if offline_since is None:
                offline_since = time.time()
        elif offline_since is not None:
            # Разрешаем переподключение только после реально наблюдаемого
            # offline-периода заданной длительности.
            if time.time() - offline_since >= min_offline_sec:
                return True
        time.sleep(0.1)
    return False

def refresh_admin_session(force=False):
    """Запрашивает свежий admin-сеансовый ключ перед массовым удалением."""
    global _last_admin_refresh
    if not force and (time.time() - _last_admin_refresh) < 60:
        return
    try:
        if iface_ref is None or interface_lock is None:
            return
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
            if iface is None:
                return
            local = iface.localNode
            old_key = None
            if iface.nodesByNum:
                old_key = iface.nodesByNum.get(local.nodeNum, {}).get('adminSessionPassKey')
            from meshtastic.protobuf import admin_pb2
            local.requestConfig(admin_pb2.AdminMessage.SESSIONKEY_CONFIG)
            deadline = time.time() + 3.0
            while time.time() < deadline:
                new_key = None
                if iface.nodesByNum:
                    new_key = iface.nodesByNum.get(local.nodeNum, {}).get('adminSessionPassKey')
                if new_key and new_key != old_key:
                    break
                time.sleep(0.1)
        _last_admin_refresh = time.time()
    except Exception as e:
        print(f"[NodeUtils] ⚠️ Не удалось обновить admin-сессию: {e}")


def remove_node_from_device(node_id: str, connection_config: Dict[str, Any] = None, force_cli: bool = False) -> Dict[str, Any]:
    """
    Удаляет узел из устройства через CLI.
    
    Команда: meshtastic --host 192.168.88.27 --remove-node aca9d4a0
    
    ВАЖНО: без корректной конфигурации (из collector.conf) команда не выполнится!
    """
    if not validate_node_id(node_id):
        return {'success': False, 'error': 'Invalid node ID'}
    # КРИТИЧНО: CLI без префикса трактует ID как decimal, если он из одних цифр
    clean_node_id = node_id.replace('!', '')
    node_arg = '!' + clean_node_id
    
    # Сначала пробуем через уже подключённый интерфейс — внешний CLI не нужен
    if not force_cli and iface_ref is not None and interface_lock is not None:
        if not is_interface_online():
            print(f"[NodeUtils] ⏳ {node_id}: интерфейс не готов, ждём переподключения...")
            wait_for_interface()
        iface = None
        try:
            with interface_lock:
                iface = iface_ref[0] if iface_ref else None
                if iface is not None:
                    iface.localNode.removeNode(node_arg)
        except Exception as e:
            print(f"[NodeUtils] ⚠️ Удаление через интерфейс не удалось: {e}. Пробую CLI")
            iface = None
        if iface is not None:
            print(f"[NodeUtils] ✅ Узел {node_id} удалён через подключённый интерфейс")
            return {
                'success': True,
                'message': f'Узел {node_id} удалён из устройства',
                'node_id': node_id,
                'clean_node_id': clean_node_id,
                'command': 'in-process removeNode'
            }
    
    if not connection_config:
        connection_config = get_connection_config()
    
    # Проверка наличия конфигурации
    if not connection_config.get('mode'):
        return {
            'success': False, 
            'error': 'Режим подключения не задан. Проверьте collector.conf',
            'node_id': node_id
        }
    
    cmd, cli_env = _meshtastic_cli()
    
    if connection_config.get('mode') == 'tcp':
        host = connection_config.get('host')
        if not host:
            return {
                'success': False, 
                'error': 'TCP host не задан в конфигурации (collector.conf)',
                'node_id': node_id
            }
        cmd.extend(['--host', host])
    elif connection_config.get('mode') == 'usb':
        port = connection_config.get('port')
        if not port:
            return {
                'success': False, 
                'error': 'USB port не задан в конфигурации (collector.conf)',
                'node_id': node_id
            }
        cmd.extend(['--port', port])
    else:
        return {
            'success': False, 
            'error': f"Неизвестный режим подключения: {connection_config.get('mode')}",
            'node_id': node_id
        }
    
    cmd.extend(['--remove-node', node_arg])
    
    print(f"[NodeUtils] 🔄 КОМАНДА: {' '.join(cmd)}")
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=cli_env)
        
        if result.returncode == 0:
            print(f"[NodeUtils] ✅ Узел {node_id} удалён")
            return {
                'success': True,
                'message': f'Узел {node_id} удалён из устройства',
                'node_id': node_id,
                'clean_node_id': clean_node_id,
                'command': ' '.join(cmd)
            }
        else:
            print(f"[NodeUtils] 📤 RETURNCODE: {result.returncode}")
            if result.stdout:
                print(f"[NodeUtils] 📤 STDOUT: {result.stdout.strip()}")
            if result.stderr:
                print(f"[NodeUtils] 📤 STDERR: {result.stderr.strip()}")
            error_msg = result.stderr or result.stdout or 'Unknown error'
            print(f"[NodeUtils] ❌ Ошибка: {error_msg}")
            return {
                'success': False,
                'error': error_msg,
                'node_id': node_id,
                'clean_node_id': clean_node_id,
                'command': ' '.join(cmd)
            }
            
    except subprocess.TimeoutExpired:
        print(f"[NodeUtils] ❌ Таймаут")
        return {'success': False, 'error': 'Timeout (30s)', 'node_id': node_id}
    except FileNotFoundError:
        print(f"[NodeUtils] ❌ CLI не найден")
        return {'success': False, 'error': 'meshtastic CLI not found. Install with: pip install meshtastic', 'node_id': node_id}
    except Exception as e:
        print(f"[NodeUtils] ❌ Исключение: {e}")
        return {'success': False, 'error': str(e), 'node_id': node_id}


def remove_nodes_batch_from_device(node_ids: List[str], connection_config: Dict[str, Any] = None) -> Dict[str, Any]:
    results = {}
    for node_id in node_ids:
        results[node_id] = remove_node_from_device(node_id, connection_config)
        time.sleep(0.5)
    success_count = sum(1 for r in results.values() if r.get('success'))
    return {
        'success': success_count > 0,
        'total': len(node_ids),
        'successful': success_count,
        'failed': len(node_ids) - success_count,
        'details': results
    }


def reset_nodedb(connection_config: Dict[str, Any] = None, force_cli: bool = False) -> Dict[str, Any]:
    if not force_cli and iface_ref is not None and interface_lock is not None:
        try:
            with interface_lock:
                iface = iface_ref[0] if iface_ref else None
                if iface is not None:
                    iface.localNode.resetNodeDb()
            return {'success': True, 'message': 'NodeDB сброшен'}
        except Exception as e:
            print(f"[NodeUtils] ⚠️ Сброс через интерфейс не удался: {e}. Пробую CLI")
    
    if not connection_config:
        connection_config = get_connection_config()
    
    if not connection_config.get('mode'):
        return {'success': False, 'error': 'Режим подключения не задан. Проверьте collector.conf'}
    
    cmd, cli_env = _meshtastic_cli()
    
    if connection_config.get('mode') == 'tcp':
        host = connection_config.get('host')
        if not host:
            return {'success': False, 'error': 'TCP host не задан в конфигурации'}
        cmd.extend(['--host', host])
    elif connection_config.get('mode') == 'usb':
        port = connection_config.get('port')
        if not port:
            return {'success': False, 'error': 'USB port не задан в конфигурации'}
        cmd.extend(['--port', port])
    else:
        return {'success': False, 'error': f"Неизвестный режим: {connection_config.get('mode')}"}
    
    cmd.append('--reset-nodedb')
    
    try:
        print(f"[NodeUtils] 🔄 Сброс NodeDB: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=45, env=cli_env)
        if result.returncode == 0:
            print(f"[NodeUtils] ✅ NodeDB сброшен, устройство перезагружается")
            return {
                'success': True,
                'message': 'NodeDB сброшен (устройство перезагружается)',
                'command': ' '.join(cmd)
            }
        else:
            print(f"[NodeUtils] 📤 RETURNCODE: {result.returncode}")
            if result.stdout:
                print(f"[NodeUtils] 📤 STDOUT: {result.stdout.strip()}")
            if result.stderr:
                print(f"[NodeUtils] 📤 STDERR: {result.stderr.strip()}")
            return {
                'success': False,
                'error': result.stderr or result.stdout or 'Unknown error',
                'command': ' '.join(cmd)
            }
    except subprocess.TimeoutExpired:
        return {'success': False, 'timeout': True, 'error': 'Timeout (45s)', 'command': ' '.join(cmd)}
    except Exception as e:
        return {'success': False, 'error': str(e), 'command': ' '.join(cmd)}


def delete_nodes_from_local_db(node_ids: List[str], keep_days: int = 0) -> Dict[str, Any]:
    if not node_ids:
        return {'success': False, 'error': 'no node ids', 'deleted_count': 0}
    conn = get_db_connection()
    if not conn:
        return {'success': False, 'error': 'database not available', 'deleted_count': 0}
    try:
        cursor = conn.cursor()
        placeholders = ','.join('?' * len(node_ids))
        stats = {}
        if keep_days > 0:
            cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat(timespec='seconds')
            cursor.execute(f"DELETE FROM messages WHERE (from_id IN ({placeholders}) OR to_id IN ({placeholders})) AND ts < ?",
                           node_ids + node_ids + [cutoff])
        else:
            cursor.execute(f"DELETE FROM messages WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", node_ids + node_ids)
        stats['messages'] = cursor.rowcount
        cursor.execute(f"DELETE FROM packets WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", node_ids + node_ids)
        stats['packets'] = cursor.rowcount
        cursor.execute(f"DELETE FROM positions WHERE node_id IN ({placeholders})", node_ids)
        stats['positions'] = cursor.rowcount
        cursor.execute(f"DELETE FROM telemetry WHERE node_id IN ({placeholders})", node_ids)
        stats['telemetry'] = cursor.rowcount
        cursor.execute(f"DELETE FROM traceroutes WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", node_ids + node_ids)
        stats['traceroutes'] = cursor.rowcount
        cursor.execute(f"DELETE FROM certificates WHERE node_id IN ({placeholders})", node_ids)
        stats['certificates'] = cursor.rowcount
        cursor.execute(f"DELETE FROM network_stats WHERE node_id IN ({placeholders})", node_ids)
        stats['network_stats'] = cursor.rowcount
        cursor.execute(f"DELETE FROM last_read WHERE node_id IN ({placeholders})", node_ids)
        stats['last_read'] = cursor.rowcount
        cursor.execute(f"DELETE FROM node_name_changes WHERE node_id IN ({placeholders})", node_ids)
        stats['name_changes'] = cursor.rowcount
        cursor.execute(f"DELETE FROM message_acks WHERE node_id IN ({placeholders})", node_ids)
        stats['message_acks'] = cursor.rowcount
        cursor.execute(f"DELETE FROM nodes WHERE node_id IN ({placeholders})", node_ids)
        stats['nodes'] = cursor.rowcount
        conn.commit()
        print(f"[NodeUtils] 🗑️ Удалено из БД: {stats['nodes']} узлов, {stats['messages']} сообщений")
        return {'success': True, 'deleted_count': stats['nodes'], 'stats': stats}
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return {'success': False, 'error': str(e), 'deleted_count': 0}


def backfill_packet_from_ids(cur) -> int:
    """Fill ``packets.from_id`` from the numeric ``from`` in the stored raw JSON.

    Older collector versions left ``from_id`` empty for packets whose sender was
    not in the library node DB (typically encrypted/``UNKNOWN`` payloads).  The
    numeric field is still present in the raw packet, so the id can be restored.
    """
    updated = 0
    rows = cur.execute(
        "SELECT id, raw FROM packets "
        "WHERE (from_id IS NULL OR from_id='') AND raw IS NOT NULL AND raw != ''"
    ).fetchall()
    for packet_id, raw in rows:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        from_id = node_num_to_id((data or {}).get('from'))
        if not from_id:
            continue
        cur.execute(
            "UPDATE packets SET from_id=? WHERE id=?", (from_id, packet_id)
        )
        updated += cur.rowcount
    return updated


def identity_id_for_public_key(public_key_b64: str) -> Optional[str]:
    """Return the firmware 2.8+ node id derived from a base64 public key.

    Firmware 2.8 sets ``my_node_num = crc32(public_key)`` (see NodeDB.cpp,
    ``createNewIdentity``).  The same physical node can therefore have a legacy
    MAC-based id and a new key-based id in the collector DB.
    """
    if not public_key_b64:
        return None
    try:
        key = base64.b64decode(public_key_b64)
    except Exception:
        return None
    if len(key) != 32:
        return None
    return f'!{zlib.crc32(key) & 0xffffffff:08x}'


def _node_identity_key(cur, node_id: str) -> str:
    row = cur.execute(
        "SELECT public_key FROM nodes WHERE node_id=?", (node_id,)
    ).fetchone()
    key = (row[0] if row else '') or ''
    if key:
        return key
    row = cur.execute(
        "SELECT public_key FROM certificates WHERE node_id=?", (node_id,)
    ).fetchone()
    return (row[0] if row else '') or ''


def _merge_optional_table(cur, table: str, column: str, source_id: str, target_id: str) -> int:
    try:
        cur.execute(
            f"UPDATE {table} SET {column}=? WHERE {column}=?",
            (target_id, source_id),
        )
        return cur.rowcount
    except sqlite3.Error:
        return 0


def _merge_primary_key_table(cur, table: str, key_column: str, source_id: str,
                             target_id: str, time_column: Optional[str] = None) -> int:
    """Merge a table where one node id is a PRIMARY KEY."""
    try:
        source = cur.execute(
            f"SELECT * FROM {table} WHERE {key_column}=?", (source_id,)
        ).fetchone()
        if not source:
            return 0
        target = cur.execute(
            f"SELECT * FROM {table} WHERE {key_column}=?", (target_id,)
        ).fetchone()
        if target:
            if time_column:
                columns = [d[0] for d in cur.description]
                if time_column in columns:
                    s_val = source[columns.index(time_column)]
                    t_val = target[columns.index(time_column)]
                    if s_val and (not t_val or s_val > t_val):
                        cur.execute(
                            f"UPDATE {table} SET {time_column}=? WHERE {key_column}=?",
                            (s_val, target_id),
                        )
            cur.execute(f"DELETE FROM {table} WHERE {key_column}=?", (source_id,))
        else:
            cur.execute(
                f"UPDATE {table} SET {key_column}=? WHERE {key_column}=?",
                (target_id, source_id),
            )
        return 1
    except sqlite3.Error:
        return 0


def merge_node_identity(cur, source_id: str, target_id: str) -> Dict[str, Any]:
    """Merge ``source_id`` into ``target_id`` when both are one physical node.

    The caller must pass a DB cursor.  The merge is refused unless both records
    carry the same non-empty public key, so two different devices that happen to
    share a display name are never combined.
    """
    if not source_id or not target_id or source_id == target_id:
        return {'success': False, 'error': 'invalid node ids'}

    try:
        node_ids = {
            row[0]
            for row in cur.execute(
                "SELECT node_id FROM nodes WHERE node_id IN (?, ?)",
                (source_id, target_id),
            ).fetchall()
        }
        if len(node_ids) != 2:
            return {'success': False, 'error': 'nodes not found'}

        source_key = _node_identity_key(cur, source_id)
        target_key = _node_identity_key(cur, target_id)
        if not source_key or not target_key or source_key != target_key:
            return {'success': False, 'error': 'public key mismatch'}

        stats = {}
        for table, column in (
            ('messages', 'from_id'), ('messages', 'to_id'),
            ('packets', 'from_id'), ('packets', 'to_id'),
            ('traceroutes', 'from_id'), ('traceroutes', 'to_id'),
            ('positions', 'node_id'),
            ('telemetry', 'node_id'),
            ('network_stats', 'node_id'),
            ('node_name_changes', 'node_id'),
            ('message_acks', 'node_id'),
        ):
            count = _merge_optional_table(cur, table, column, source_id, target_id)
            if count:
                stats[f'{table}.{column}'] = count

        stats['certificates'] = _merge_primary_key_table(
            cur, 'certificates', 'node_id', source_id, target_id, 'last_seen'
        )
        stats['last_read'] = _merge_primary_key_table(
            cur, 'last_read', 'node_id', source_id, target_id, 'last_read_time'
        )
        stats['chat_notifications'] = _merge_primary_key_table(
            cur, 'chat_notifications', 'chat_id', source_id, target_id
        )

        columns = [row[1] for row in cur.execute("PRAGMA table_info(nodes)").fetchall()]
        select_columns = ', '.join(f'"{column}"' for column in columns)
        target_row = cur.execute(
            f"SELECT {select_columns} FROM nodes WHERE node_id=?", (target_id,)
        ).fetchone()
        source_row = cur.execute(
            f"SELECT {select_columns} FROM nodes WHERE node_id=?", (source_id,)
        ).fetchone()
        if target_row and source_row:
            target = dict(zip(columns, target_row))
            source = dict(zip(columns, source_row))
            merged = dict(target)
            for column in columns:
                if column == 'node_id':
                    continue
                if column == 'first_seen':
                    values = [v for v in (target.get(column), source.get(column)) if v]
                    merged[column] = min(values) if values else None
                elif column == 'last_seen':
                    values = [v for v in (target.get(column), source.get(column)) if v]
                    merged[column] = max(values) if values else None
                elif column in ('favorite', 'ignored'):
                    merged[column] = 1 if (target.get(column) or source.get(column)) else 0
                elif column == 'temp_name':
                    merged[column] = 0 if (target.get(column) == 0 or source.get(column) == 0) else 1
                elif column == 'public_key':
                    merged[column] = target.get(column) or source.get(column)
                elif merged.get(column) in (None, ''):
                    merged[column] = source.get(column)

            assignments = ', '.join(
                f'"{column}"=?' for column in columns if column != 'node_id'
            )
            values = [merged[column] for column in columns if column != 'node_id']
            cur.execute(
                f"UPDATE nodes SET {assignments} WHERE node_id=?",
                values + [target_id],
            )

        cur.execute("DELETE FROM nodes WHERE node_id=?", (source_id,))
        stats['nodes'] = 1
        return {'success': True, 'source': source_id, 'target': target_id, 'stats': stats}
    except sqlite3.Error as e:
        return {'success': False, 'error': str(e)}


def merge_duplicate_identities(cur, public_key: Optional[str] = None) -> List[Any]:
    """Merge all node rows that share a public key.

    When a 2.8+ id (``crc32(public_key)``) is present it becomes the canonical
    target.  Otherwise the most recently heard row wins.  Returns a list of
    ``(source_id, target_id)`` pairs that were merged.
    """
    merged = []
    try:
        if public_key:
            groups = [(public_key,)]
        else:
            groups = cur.execute(
                "SELECT public_key FROM nodes "
                "WHERE public_key IS NOT NULL AND public_key != '' "
                "GROUP BY public_key HAVING COUNT(*) > 1"
            ).fetchall()

        for (key,) in groups:
            rows = cur.execute(
                "SELECT node_id FROM nodes WHERE public_key=? "
                "ORDER BY COALESCE(last_seen, '') DESC, COALESCE(first_seen, '') DESC",
                (key,),
            ).fetchall()
            ids = [row[0] for row in rows]
            if len(ids) < 2:
                continue

            canonical = identity_id_for_public_key(key)
            target_id = canonical if canonical in ids else ids[0]
            for source_id in ids:
                if source_id == target_id:
                    continue
                result = merge_node_identity(cur, source_id, target_id)
                if result.get('success'):
                    merged.append((source_id, target_id))
                    print(
                        f"[NodeUtils] 🔗 Объединена смена ID: {source_id} → {target_id} "
                        f"(один публичный ключ)"
                    )
                elif result.get('error') != 'public key mismatch':
                    print(
                        f"[NodeUtils] ⚠️ Не удалось объединить {source_id} → {target_id}: "
                        f"{result.get('error')}"
                    )
    except sqlite3.Error as e:
        print(f"[NodeUtils] Ошибка поиска дублей идентичности: {e}")
    return merged


def _build_my_user_protobuf(iface):
    """Build our own User protobuf for a NODEINFO_APP request."""
    try:
        from meshtastic.protobuf import config_pb2, mesh_pb2
    except ImportError:
        return None

    info = {}
    try:
        info = iface.getMyUser() or {}
    except Exception:
        info = {}
    if not info:
        try:
            my_node = iface.getMyNodeInfo() or {}
            info = my_node.get('user', {}) or {}
        except Exception:
            info = {}
    if not info:
        return None

    user = mesh_pb2.User()
    if info.get('id'):
        user.id = str(info['id'])
    if info.get('longName'):
        user.long_name = str(info['longName'])[:63]
    if info.get('shortName'):
        user.short_name = str(info['shortName'])[:4]

    hw_model = info.get('hwModel')
    if isinstance(hw_model, int):
        user.hw_model = hw_model
    elif hw_model:
        try:
            user.hw_model = mesh_pb2.HardwareModel.Value(hw_model)
        except Exception:
            pass

    role = info.get('role')
    if isinstance(role, int):
        user.role = role
    elif role:
        try:
            user.role = config_pb2.Config.DeviceConfig.Role.Value(role)
        except Exception:
            pass

    public_key = info.get('publicKey') or info.get('public_key')
    if public_key:
        try:
            key = base64.b64decode(public_key)
            if len(key) == 32:
                user.public_key = key
        except Exception:
            pass

    licensed = info.get('isLicensed', info.get('is_licensed'))
    if licensed is not None:
        user.is_licensed = bool(licensed)
    unmessagable = info.get('isUnmessagable', info.get('is_unmessagable'))
    if unmessagable is not None:
        user.is_unmessagable = bool(unmessagable)

    return user if user.id else None


def _send_node_info_request(iface, node_id):
    """Ask ``node_id`` to send its NodeInfo back (NODEINFO_APP + want_response)."""
    try:
        from meshtastic.protobuf import portnums_pb2
    except ImportError:
        return {'success': False, 'message': 'protobuf modules unavailable'}

    try:
        user = _build_my_user_protobuf(iface)
        if user is None:
            return {'success': False, 'message': 'own NodeInfo is not available'}
        number = int(node_id.lstrip('!'), 16)
        packet = iface.sendData(
            user,
            destinationId=number,
            portNum=portnums_pb2.PortNum.NODEINFO_APP,
            wantResponse=True,
            wantAck=False,
        )
        return {'success': True, 'packet_id': getattr(packet, 'id', None)}
    except Exception as e:
        print(f"[NodeUtils] NodeInfo request to {node_id} failed: {e}")
        return {'success': False, 'message': str(e)}


def _shared_contact_b64_to_bytes(value):
    """Decode base64 public key/macaddr from NodeInfo or local DB."""
    if not value:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        try:
            return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
        except Exception:
            return None


def send_shared_contact(iface, node_id):
    """Send a node's public key to the local firmware like Android's Send Shared Contact.

    Uses the live NodeInfo when available and falls back to the collector DB, so it
    still works right after --reset-nodedb when the device removed the node but the
    local DB kept its public key. This only informs our own radio; no key is sent
    over LoRa to the remote node.
    """
    try:
        from meshtastic.protobuf import admin_pb2, config_pb2, mesh_pb2
    except ImportError:
        return {'success': False, 'message': 'protobuf modules unavailable'}
    try:
        normalized = normalize_node_id(node_id)
        number = int(normalized.lstrip('!'), 16)
        if not iface or not getattr(iface, 'localNode', None):
            return {'success': False, 'message': 'radio not ready'}

        user = {}
        with interface_lock:
            live_node = (iface.nodesByNum or {}).get(number) or {}
            user = dict(live_node.get('user') or {})

        if not user.get('publicKey'):
            conn = get_db_connection() if get_db_connection else None
            if conn:
                try:
                    row = conn.execute(
                        """
                        SELECT public_key, long_name, short_name, hw_model, role, mac_addr
                        FROM nodes WHERE node_id=?
                        """, (normalized,)
                    ).fetchone()
                    if row:
                        keys = row.keys() if hasattr(row, 'keys') else None
                        def field(name, idx):
                            return row[name] if keys and name in keys else row[idx]
                        db_user = {
                            'publicKey': field('public_key', 0),
                            'longName': field('long_name', 1),
                            'shortName': field('short_name', 2),
                            'hwModel': field('hw_model', 3),
                            'role': field('role', 4),
                            'macaddr': field('mac_addr', 5),
                        }
                        user = {k: v for k, v in db_user.items() if v not in (None, '')}
                except Exception as e:
                    print(f"[NodeUtils] shared contact DB lookup failed: {e}")

        public_key = _shared_contact_b64_to_bytes(user.get('publicKey'))
        if not public_key:
            return {
                'success': False,
                'message': 'Публичный ключ узла неизвестен — сначала примите NodeInfo от узла',
            }

        contact = admin_pb2.SharedContact()
        contact.node_num = number
        contact.user.id = normalized
        long_name = str(user.get('longName') or '').strip()
        short_name = str(user.get('shortName') or '').strip()
        if long_name:
            contact.user.long_name = long_name[:60]
        if short_name:
            contact.user.short_name = short_name[:4]
        macaddr = _shared_contact_b64_to_bytes(user.get('macaddr'))
        if macaddr:
            contact.user.macaddr = macaddr
        contact.user.public_key = public_key

        hw_model = user.get('hwModel')
        if hw_model not in (None, '', 'UNSET'):
            try:
                contact.user.hw_model = (
                    hw_model if isinstance(hw_model, int)
                    else mesh_pb2.HardwareModel.Value(str(hw_model))
                )
            except Exception:
                pass
        role = user.get('role')
        if role not in (None, '', 'UNSET'):
            try:
                contact.user.role = (
                    role if isinstance(role, int)
                    else config_pb2.Config.DeviceConfig.Role.Value(str(role))
                )
            except Exception:
                pass
        if user.get('isLicensed'):
            contact.user.is_licensed = True
        if user.get('isUnmessagable') is not None:
            contact.user.is_unmessagable = bool(user.get('isUnmessagable'))

        p = admin_pb2.AdminMessage()
        p.add_contact.CopyFrom(contact)
        refresh_admin_session(force=False)
        packet = iface.localNode._sendAdmin(p, wantResponse=False, onResponse=None)
        packet_id = getattr(packet, 'id', None)
        print(f"[NodeUtils] 📨 Отправлен SharedContact для {normalized} (packet_id={packet_id})")
        return {'success': True, 'packet_id': packet_id,
                'message': f'Публичный ключ {normalized} отправлен устройству'}
    except Exception as e:
        print(f"[NodeUtils] SharedContact send failed: {e}")
        return {'success': False, 'message': str(e)}


def send_neighbor_info_request(iface, node_id):
    """Ask node_id to send its NeighborInfo back (NEIGHBORINFO_APP + want_response)."""
    try:
        from meshtastic.protobuf import mesh_pb2, portnums_pb2
    except ImportError:
        return {'success': False, 'message': 'protobuf modules unavailable'}
    try:
        normalized = normalize_node_id(node_id)
        number = int(normalized.lstrip('!'), 16)
        packet = iface.sendData(
            mesh_pb2.NeighborInfo(),
            destinationId=number,
            portNum=portnums_pb2.PortNum.NEIGHBORINFO_APP,
            wantResponse=True,
            wantAck=False,
        )
        return {'success': True, 'packet_id': getattr(packet, 'id', None)}
    except Exception as e:
        print(f"[NodeUtils] NeighborInfo request to {node_id} failed: {e}")
        return {'success': False, 'message': str(e)}


def request_node_info(node_id, timeout_sec=10):
    with interface_lock:
        iface = iface_ref[0] if iface_ref else None
    if not iface:
        return {'success': False, 'message': 'Radio not connected'}
    node_id = normalize_node_id(node_id)

    with interface_lock:
        my_info = getattr(iface, 'myInfo', None)
    if my_info and node_id == node_num_to_id(my_info.my_node_num):
        return {'success': False, 'message': 'Cannot request NodeInfo from ourselves'}

    response_event = threading.Event()
    response_data = {}
    subscribed = False
    try:
        try:
            from pubsub import pub
        except ImportError:
            import pubsub.pub as pub

        def _matches_node(node_data):
            user = node_data.get('user', {}) or {}
            nid = (user.get('id')
                   or node_data.get('id')
                   or node_data.get('nodeId')
                   or node_data.get('node_id'))
            if not nid and node_data.get('num') is not None:
                nid = node_num_to_id(node_data.get('num'))
            return bool(nid and normalize_node_id(nid) == node_id)

        # meshtastic publishes node DB updates as node=..., interface=...
        def on_node_update(node=None, interface=None, topic=pub.AUTO_TOPIC, **kwargs):
            node_data = node or kwargs.get('data') or kwargs.get('node') or {}
            if _matches_node(node_data):
                response_data['data'] = node_data.get('user', {}) or node_data
                response_event.set()

        # An over-the-air NodeInfo reply is NOT published as
        # meshtastic.node.updated: the library only updates its local node DB.
        # The actual packet arrives on meshtastic.receive(.user), so listen
        # there too — otherwise a successful reply looks like a timeout.
        def on_node_packet(packet=None, interface=None, topic=pub.AUTO_TOPIC, **kwargs):
            packet = packet or kwargs.get('packet') or {}
            decoded = packet.get('decoded', {}) or {}
            user = decoded.get('user', {}) or {}
            if not user:
                return
            nid = (user.get('id')
                   or packet.get('fromId')
                   or node_num_to_id(packet.get('from')))
            if nid and normalize_node_id(nid) == node_id:
                response_data['data'] = user
                response_data['packet'] = packet
                response_event.set()

        pub.subscribe(on_node_update, "meshtastic.node.updated")
        pub.subscribe(on_node_packet, "meshtastic.receive")
        subscribed = True

        with interface_lock:
            if hasattr(iface, 'nodes') and node_id in iface.nodes:
                del iface.nodes[node_id]

        # Ask over the air instead of only dropping the library's local cache.
        sent = _send_node_info_request(iface, node_id)

        with interface_lock:
            node_info = iface.nodes.get(node_id, {})

        if response_event.wait(timeout=timeout_sec):
            result = {
                'success': True,
                'data': response_data.get('data', node_info),
                'message': 'Node info refreshed',
                'request_sent': sent.get('success', False),
            }
        else:
            result = {
                'success': False,
                'data': node_info,
                'message': ('Запрос NodeInfo отправлен, но ответ не получен'
                            if sent.get('success') else
                            f"Запрос NodeInfo не отправлен: {sent.get('message', 'unknown error')}"),
                'request_sent': sent.get('success', False),
            }
        if result['data'] and update_node_from_user_data:
            payload = result['data']
            update_node_from_user_data(node_id, payload.get('user', payload))
        return result
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return {'success': False, 'message': str(e)}
    finally:
        if subscribed:
            for listener, topic_name in (
                (on_node_update, "meshtastic.node.updated"),
                (on_node_packet, "meshtastic.receive"),
            ):
                try:
                    pub.unsubscribe(listener, topic_name)
                except Exception:
                    pass


def request_node_info_simple(node_id):
    with interface_lock:
        iface = iface_ref[0] if iface_ref else None
    if not iface:
        return False
    node_id = normalize_node_id(node_id)
    try:
        with interface_lock:
            if hasattr(iface, 'nodes') and node_id in iface.nodes:
                del iface.nodes[node_id]
            iface.nodes.get(node_id, {})
        return True
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return False


def get_node_telemetry_history(node_id, limit=50):
    if not get_db_connection:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    node_id = normalize_node_id(node_id)
    limit = min(limit, 200)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ts, battery_level, voltage, channel_util, air_util_tx,
                   temperature, humidity, pressure, snr, rssi
            FROM telemetry WHERE node_id = ? ORDER BY ts DESC LIMIT ?
        """, (node_id, limit))
        rows = cursor.fetchall()
        result = [{'ts': r[0], 'battery_level': r[1], 'voltage': round(r[2], 2) if r[2] else None,
                   'channel_util': round(r[3], 2) if r[3] else None, 'air_util_tx': round(r[4], 2) if r[4] else None,
                   'temperature': round(r[5], 1) if r[5] else None, 'humidity': round(r[6], 1) if r[6] else None,
                   'pressure': round(r[7], 1) if r[7] else None, 'snr': round(r[8], 1) if r[8] else None, 'rssi': r[9]}
                  for r in reversed(rows)]
        return result
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


def get_node_position_history(node_id, limit=50):
    if not get_db_connection:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    node_id = normalize_node_id(node_id)
    limit = min(limit, 200)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ts, latitude, longitude, altitude, source
            FROM positions WHERE node_id = ? ORDER BY ts DESC LIMIT ?
        """, (node_id, limit))
        rows = cursor.fetchall()
        result = [{'ts': r[0], 'latitude': r[1], 'longitude': r[2], 'altitude': r[3], 'source': r[4] or 'unknown'}
                  for r in reversed(rows)]
        return result
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


def format_node_info_for_display(node_info):
    if not node_info:
        return {}
    user = node_info.get('user', {})
    position = node_info.get('position', {})
    device_metrics = node_info.get('deviceMetrics', {})
    environment_metrics = node_info.get('environmentMetrics', {})
    node_id = node_info.get('id') or node_info.get('nodeId') or node_info.get('node_id')
    node_id = normalize_node_id(node_id) if node_id else None
    snr = node_info.get('rxSnr')
    rssi = node_info.get('rxRssi')
    last_heard = node_info.get('lastHeard')
    is_online = False
    if last_heard:
        diff = timestamp_seconds() - last_heard
        is_online = diff < 3600
    return {
        'id': node_id,
        'long_name': user.get('longName', ''),
        'short_name': user.get('shortName', ''),
        'hw_model': user.get('hwModel', ''),
        'role': NodeRole.translate(user.get('role', 'CLIENT')),
        'firmware_version': node_info.get('firmwareVersion', '0.0.0'),
        'public_key': user.get('publicKey', '')[:16] + '...' if user.get('publicKey') else None,
        'latitude': position.get('latitude'), 'longitude': position.get('longitude'), 'altitude': position.get('altitude'),
        'battery_level': device_metrics.get('batteryLevel'),
        'voltage': round(device_metrics['voltage'], 2) if device_metrics.get('voltage') is not None else None,
        'channel_utilization': round(device_metrics['channelUtilization'], 2) if device_metrics.get('channelUtilization') is not None else None,
        'air_util_tx': round(device_metrics['airUtilTx'], 2) if device_metrics.get('airUtilTx') is not None else None,
        'uptime_seconds': device_metrics.get('uptimeSeconds'),
        'temperature': round(environment_metrics['temperature'], 1) if environment_metrics.get('temperature') is not None else None,
        'humidity': round(environment_metrics['relativeHumidity'], 1) if environment_metrics.get('relativeHumidity') is not None else None,
        'pressure': round(environment_metrics['barometricPressure'], 1) if environment_metrics.get('barometricPressure') is not None else None,
        'snr': round(snr, 1) if snr is not None else None, 'rssi': rssi,
        'is_online': is_online, 'last_heard': last_heard,
        'hop_start': node_info.get('hopStart'), 'hop_limit': node_info.get('hopLimit')
    }


def update_node_from_user_data_safe(node_id, node_data):
    if not update_node_from_user_data:
        return False
    node_id = normalize_node_id(node_id)
    user = node_data.get('user', {})
    if user:
        try:
            update_node_from_user_data(node_id, user)
            return True
        except Exception as e:
            print(f"[NodeUtils] Error: {e}")
            return False
    return False


def get_node_summary(node_id):
    if not get_db_connection:
        return None
    conn = get_db_connection()
    if not conn:
        return None
    node_id = normalize_node_id(node_id)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT node_id, long_name, short_name, role, hw_model, firmware_version,
                   last_seen, first_seen, battery_level, voltage, latitude, longitude
            FROM nodes WHERE node_id = ?
        """, (node_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return {
            'id': row[0], 'long_name': row[1] or row[0], 'short_name': row[2] or (row[0][-4:] if len(row[0]) > 4 else row[0]),
            'role': NodeRole.translate(row[3]) if row[3] else 'Клиент', 'hw_model': row[4] or '—',
            'firmware_version': row[5] or '0.0.0', 'last_seen': row[6], 'first_seen': row[7],
            'battery_level': row[8], 'voltage': round(row[9], 2) if row[9] else None,
            'latitude': row[10], 'longitude': row[11]
        }
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return None


def get_all_nodes_summary(limit=200):
    if not get_db_connection:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    limit = min(limit, 500)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT node_id, long_name, short_name, role, hw_model, firmware_version, last_seen, first_seen
            FROM nodes WHERE node_id IS NOT NULL AND node_id != '' ORDER BY last_seen DESC LIMIT ?
        """, (limit,))
        rows = cursor.fetchall()
        return [{'id': r[0], 'long_name': r[1] or r[0], 'short_name': r[2] or (r[0][-4:] if len(r[0]) > 4 else r[0]),
                 'role': NodeRole.translate(r[3]) if r[3] else 'Клиент', 'hw_model': r[4] or '—',
                 'firmware_version': r[5] or '0.0.0', 'last_seen': r[6], 'first_seen': r[7]} for r in rows]
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


def search_nodes(query: str, limit=50) -> List[Dict[str, Any]]:
    if not get_db_connection or not query:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    limit = min(limit, 100)
    search_pattern = f"%{query}%"
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT node_id, long_name, short_name, role, hw_model, last_seen
            FROM nodes WHERE node_id LIKE ? OR long_name LIKE ? OR short_name LIKE ?
            ORDER BY last_seen DESC LIMIT ?
        """, (search_pattern, search_pattern, search_pattern, limit))
        rows = cursor.fetchall()
        return [{'id': r[0], 'long_name': r[1] or r[0], 'short_name': r[2] or (r[0][-4:] if len(r[0]) > 4 else r[0]),
                 'role': NodeRole.translate(r[3]) if r[3] else 'Клиент', 'hw_model': r[4] or '—', 'last_seen': r[5]} for r in rows]
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


def get_nodes_with_telemetry(limit=100):
    if not get_db_connection:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    limit = min(limit, 200)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT t.node_id, n.long_name, n.short_name,
                   t.battery_level, t.voltage, t.temperature, t.humidity, t.ts as last_telemetry_ts
            FROM telemetry t LEFT JOIN nodes n ON t.node_id = n.node_id
            WHERE t.node_id IS NOT NULL ORDER BY t.ts DESC LIMIT ?
        """, (limit,))
        rows = cursor.fetchall()
        return [{'id': r[0], 'long_name': r[1] or r[0], 'short_name': r[2] or (r[0][-4:] if len(r[0]) > 4 else r[0]),
                 'battery_level': r[3], 'voltage': round(r[4], 2) if r[4] else None,
                 'temperature': round(r[5], 1) if r[5] else None, 'humidity': round(r[6], 1) if r[6] else None,
                 'last_telemetry': r[7]} for r in rows]
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


def get_nodes_with_position(limit=100):
    if not get_db_connection:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    limit = min(limit, 200)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT p.node_id, n.long_name, n.short_name,
                   p.latitude, p.longitude, p.altitude, p.ts as last_position_ts
            FROM positions p LEFT JOIN nodes n ON p.node_id = n.node_id
            WHERE p.node_id IS NOT NULL ORDER BY p.ts DESC LIMIT ?
        """, (limit,))
        rows = cursor.fetchall()
        return [{'id': r[0], 'long_name': r[1] or r[0], 'short_name': r[2] or (r[0][-4:] if len(r[0]) > 4 else r[0]),
                 'latitude': r[3], 'longitude': r[4], 'altitude': r[5], 'last_position': r[6]} for r in rows]
    except Exception as e:
        print(f"[NodeUtils] Error: {e}")
        return []


__all__ = [
    'init_node_utils', 'request_node_info', 'request_node_info_simple',
    'get_node_telemetry_history', 'get_node_position_history',
    'format_node_info_for_display', 'update_node_from_user_data_safe',
    'get_node_summary', 'get_all_nodes_summary', 'get_nodes_with_telemetry',
    'get_nodes_with_position', 'search_nodes', 'remove_node_from_device',
    'remove_nodes_batch_from_device', 'reset_nodedb', 'delete_nodes_from_local_db',
    'refresh_admin_session', 'send_shared_contact',
    'get_connection_config', 'normalize_node_id', 'validate_node_id', 'validate_node_name',
    'time_ago', 'get_hops_text', 'truncate_text', 'safe_int', 'safe_float',
    'DeliveryStatus', 'NodeRole', 'now', 'timestamp_seconds'
]


if __name__ == '__main__':
    print("=" * 50)
    print("📡 NodeUtils Module for Meshtastic Collector v4.6")
    print("=" * 50)
    print("Функции:")
    print("  - remove_node_from_device('!aca9d4a0')")
    print("  - reset_nodedb()")
    print("=" * 50)
    print("⚠️ ВНИМАНИЕ: Все настройки берутся из collector.conf")
    print("   Без корректной конфигурации удаление узлов не работает!")
    print("=" * 50)
