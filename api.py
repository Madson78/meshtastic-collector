#!/usr/bin/env python3
"""
API модуль для Meshtastic коллектора
Версия 2.13 - ИСПРАВЛЕНО: отображение модели и ID ноды в /myconfig
- _handle_myconfig теперь правильно получает модель из iface.nodes
- Добавлено поле my_id в ответ
"""

import json
import sqlite3
import time
import threading
import sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Dict, Any, List, Optional

import logutil
import message_queue
import firmware_store
import app_config
import lora_config as lora_config_module
import device_config as device_config_module
from api_routes import GET_ROUTES, POST_ROUTES

# Глобальные переменные
API_PORT = 8765
ENABLE_AUTH = False
API_KEY = None
DEBUG_PACKETS = False
DEBUG_OUTGOING = False
VERSION = "3.49"

# Ссылки на внешние компоненты
db = None
db_lock = None
iface_ref = None
interface_lock = None
bot_module = None
trace_module = None
ws_module = None
get_name_func = None
get_my_id_func = None
get_db_func = None
node_utils = None
ack_nak_module = None
display_module = None
discovery_module = None
send_text_with_ack_func = None

# Конфигурация подключения
MODE = None
TCP_HOST = None
TCP_PORT = None
USB_PORT = None

# Флаги
running = True

# Порог для асинхронного удаления
ASYNC_DELETE_THRESHOLD = 3
MAX_NODES_PER_DELETE = 500  # Увеличено с 100 до 500
REMOVE_NODE_DELAY = 0.5      # пауза между CLI-вызовами (как в эталоне)
REMOVE_RETRY_DELAY = 1.5     # пауза перед повтором неудачного удаления
RESET_NODEDB_MIN = 3         # сбрасывать NodeDB одним вызовом, если удаляются все удалённые узлы


class RateLimiter:
    def __init__(self, max_requests=100, window_seconds=60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.requests = defaultdict(list)
    
    def is_allowed(self, client_ip):
        now = datetime.now().timestamp()
        window_start = now - self.window_seconds
        self.requests[client_ip] = [req_time for req_time in self.requests[client_ip] if req_time > window_start]
        if len(self.requests[client_ip]) >= self.max_requests:
            return False
        self.requests[client_ip].append(now)
        return True


rate_limiter = RateLimiter(max_requests=200, window_seconds=60)


# Хранилище для фоновых задач удаления
_device_removal_tasks = {}
_device_removal_lock = threading.Lock()

# Ограничение частоты запросов NeighborInfo (по узлу)
_neighbor_request_lock = threading.Lock()
_neighbor_request_times = {}
NEIGHBOR_INFO_COOLDOWN_SECONDS = 30
_task_counter = 0


def now():
    return datetime.now().isoformat(timespec='seconds')


def get_name(node_id):
    if get_name_func:
        return get_name_func(node_id)
    return node_id


def get_my_id():
    if get_my_id_func:
        return get_my_id_func()
    return None


def normalize_firmware_version(version):
    """0.0.0 / пустая строка означают «версия неизвестна»."""
    if not version:
        return None
    version = str(version).strip()
    if version in ('', '0.0.0', '0.0.0.0', 'unknown'):
        return None
    return version


def get_interface_firmware_version(iface):
    """Версия прошивки локального устройства из DeviceMetadata."""
    if iface is None:
        return None
    metadata = getattr(iface, 'metadata', None)
    if metadata is None:
        return None
    version = getattr(metadata, 'firmware_version', None)
    if not version and isinstance(metadata, dict):
        version = metadata.get('firmwareVersion') or metadata.get('firmware_version')
    return normalize_firmware_version(version)


def _get_device_node_snapshot():
    """Возвращает (IDs узлов на устройстве, ID локального узла)."""
    if iface_ref is None or interface_lock is None:
        return set(), None
    try:
        my_id = None
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
            if iface is None:
                return set(), None
            device_ids = set((iface.nodes or {}).keys())
            # get_my_id() сам берёт interface_lock — внутри нельзя, иначе deadlock
            info = getattr(iface, 'myInfo', None)
            if info is not None:
                my_id = '!' + format(info.my_node_num, 'x')
        if not my_id:
            my_id = get_my_id()
        return device_ids, my_id
    except Exception:
        return set(), None


def _should_reset_nodedb(selected_ids, device_ids, my_id, min_remote=RESET_NODEDB_MIN):
    """True, если выбраны все удалённые узлы устройства (локальный не в счёт)."""
    if not device_ids or not my_id:
        return False
    remote = set(device_ids)
    remote.discard(my_id)
    if len(remote) < min_remote:
        return False
    return remote.issubset(set(selected_ids))


def set_connection_config(mode: str, tcp_host: str = None, tcp_port: int = None, usb_port: str = None):
    global MODE, TCP_HOST, TCP_PORT, USB_PORT
    MODE = mode
    TCP_HOST = tcp_host
    TCP_PORT = tcp_port
    USB_PORT = usb_port
    print(f"[API] Установлена конфигурация: mode={MODE}, host={TCP_HOST}")


def get_certificates_from_interface(iface):
    try:
        main_module = sys.modules.get('__main__')
        if main_module and hasattr(main_module, 'get_certificates_from_interface'):
            return main_module.get_certificates_from_interface(iface)
        for name, module in sys.modules.items():
            if name.startswith('collector') and hasattr(module, 'get_certificates_from_interface'):
                return module.get_certificates_from_interface(iface)
        return {}
    except Exception as e:
        print(f"[API ERROR] get_certificates_from_interface: {e}")
        return {}


def load_channels_from_interface(iface):
    try:
        main_module = sys.modules.get('__main__')
        if main_module and hasattr(main_module, 'load_channels_from_interface'):
            return main_module.load_channels_from_interface(iface)
        for name, module in sys.modules.items():
            if name.startswith('collector') and hasattr(module, 'load_channels_from_interface'):
                return module.load_channels_from_interface(iface)
        return []
    except Exception as e:
        print(f"[API ERROR] load_channels_from_interface: {e}")
        return []


def require_auth(func):
    def wrapper(self, *args, **kwargs):
        if API_KEY is None or not ENABLE_AUTH:
            return func(self, *args, **kwargs)
        auth_header = self.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer ') or auth_header[7:] != API_KEY:
            try:
                self.send_response(401)
                self.send_header('Content-Type', 'application/json')
                self.send_header('WWW-Authenticate', 'Bearer')
                self.end_headers()
                self.wfile.write(json.dumps({'error': 'Unauthorized'}).encode())
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            return
        return func(self, *args, **kwargs)
    return wrapper


def get_db_connection():
    if get_db_func:
        return get_db_func()
    return db


def read_json_body(handler):
    try:
        length = int(handler.headers.get('Content-Length', 0))
        raw = handler.rfile.read(length) if length > 0 else b'{}'
        data = json.loads(raw or b'{}')
        if not isinstance(data, dict):
            return None
        return data
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        print(f"[API ERROR] invalid JSON body: {e}")
        return None


def retention_cutoff(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec='seconds')


def parse_channel_id(value):
    try:
        return int(str(value).split('_')[-1])
    except (ValueError, TypeError, IndexError):
        return None


def parse_int_param(params, key, default, minimum=None, maximum=None):
    try:
        value = int(params.get(key, [str(default)])[0])
    except (ValueError, TypeError, IndexError):
        value = default
    if minimum is not None:
        value = max(value, minimum)
    if maximum is not None:
        value = min(value, maximum)
    return value


def ensure_extra_columns(conn):
    if not conn:
        return
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(nodes)")}
        for column, ddl in (
            ('favorite', "ALTER TABLE nodes ADD COLUMN favorite INTEGER DEFAULT 0"),
            ('ignored', "ALTER TABLE nodes ADD COLUMN ignored INTEGER DEFAULT 0"),
            ('last_heard', "ALTER TABLE nodes ADD COLUMN last_heard INTEGER DEFAULT NULL"),
            ('via_mqtt', "ALTER TABLE nodes ADD COLUMN via_mqtt INTEGER DEFAULT 0"),
        ):
            if column not in columns:
                conn.execute(ddl)
        conn.execute("""CREATE TABLE IF NOT EXISTS chat_notifications (
            chat_id TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1)""")
        conn.commit()
    except Exception as e:
        print(f"[API ERROR] ensure_extra_columns: {e}")


def ensure_message_columns(conn):
    """Добавляет поле relay_node в старые БД."""
    if not conn:
        return
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
        if columns and 'relay_node' not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN relay_node INTEGER DEFAULT NULL")
            conn.commit()
    except Exception as e:
        print(f"[API ERROR] ensure_message_columns: {e}")


def ensure_packet_columns(conn):
    """Добавляет поля 2.8 (подпись/ack_proof/PKI) в старые БД."""
    if not conn:
        return
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(packets)")}
        if columns:
            if 'signature' not in columns:
                conn.execute("ALTER TABLE packets ADD COLUMN signature TEXT")
            if 'ack_proof' not in columns:
                conn.execute("ALTER TABLE packets ADD COLUMN ack_proof TEXT")
            if 'pki_encrypted' not in columns:
                conn.execute("ALTER TABLE packets ADD COLUMN pki_encrypted INTEGER DEFAULT 0")
            if 'relay_node' not in columns:
                conn.execute("ALTER TABLE packets ADD COLUMN relay_node INTEGER DEFAULT NULL")
            conn.commit()
    except Exception as e:
        print(f"[API ERROR] ensure_packet_columns: {e}")


def _cleanup_old_removal_tasks(max_age_seconds: int = 3600):
    """Очищает старые задачи удаления"""
    now_time = time.time()
    with _device_removal_lock:
        to_remove = []
        for task_id, task in _device_removal_tasks.items():
            started_str = task.get('started_at', '')
            if started_str:
                try:
                    started = datetime.fromisoformat(started_str.replace(' ', 'T'))
                    age = (datetime.now() - started).total_seconds()
                    if age > max_age_seconds:
                        to_remove.append(task_id)
                except Exception:
                    to_remove.append(task_id)
        for task_id in to_remove:
            del _device_removal_tasks[task_id]
        if to_remove:
            print(f"[API] 🧹 Очищено {len(to_remove)} старых задач")


def _snapshot_node_rows(node_ids: List[str]) -> List[Dict[str, Any]]:
    """Снимает полные строки избранных узлов перед сбросом NodeDB."""
    if not node_ids:
        return []
    conn = get_db_connection()
    if not conn:
        return []
    try:
        ensure_extra_columns(conn)
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(nodes)")
        columns = [row[1] for row in cur.fetchall()]
        if 'node_id' not in columns:
            return []
        quoted = ', '.join(f'"{col}"' for col in columns)
        placeholders = ','.join('?' * len(node_ids))
        cur.execute(
            f"SELECT {quoted} FROM nodes WHERE node_id IN ({placeholders})",
            tuple(node_ids),
        )
        return [dict(zip(columns, row)) for row in cur.fetchall()]
    except Exception as e:
        print(f"[API] ⚠️ Не удалось снять снимок избранных узлов: {e}")
        return []
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _restore_favorite_node_rows(rows: List[Dict[str, Any]]) -> int:
    """Восстанавливает избранные узлы в БД после сброса NodeDB.

    На устройство ничего не отправляется: это только локальная база.
    Если узел уже был добавлен collector'ом после ребута, принудительно
    выставляем favorite=1 и не затираем свежие поля.
    """
    if not rows:
        return 0
    conn = get_db_connection()
    if not conn:
        return 0
    try:
        ensure_extra_columns(conn)
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(nodes)")
        columns = [row[1] for row in cur.fetchall()]
        if 'node_id' not in columns:
            return 0
        restored = 0
        for row in rows:
            node_id = row.get('node_id')
            if not node_id or app_config.is_ignored_service_node(node_id):
                continue
            values = {col: row.get(col) for col in columns}
            values['node_id'] = node_id
            if 'favorite' in columns:
                values['favorite'] = 1
            quoted_cols = ', '.join(f'"{col}"' for col in columns)
            placeholders = ', '.join('?' * len(columns))
            cur.execute(
                f"INSERT INTO nodes ({quoted_cols}) VALUES ({placeholders}) "
                "ON CONFLICT(node_id) DO UPDATE SET favorite=1",
                tuple(values[col] for col in columns),
            )
            restored += 1
        conn.commit()
        return restored
    except Exception as e:
        print(f"[API] ⚠️ Не удалось восстановить избранные узлы в БД: {e}")
        return 0
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _delete_nodes_from_db(node_ids: List[str], clear_stats: bool = False) -> Dict[str, Any]:
    """Удаляет узлы из локальной БД.

    ``clear_stats=True`` дополнительно очищает накопленную статистику
    (пакеты, телеметрию и сетевую статистику), в том числе по локальной ноде.
    """
    conn = get_db_connection()
    if not conn:
        return {'success': False, 'error': 'database not available', 'deleted_count': 0}

    # Все узлы в выборке избранные — удалять из БД нечего, но статистику
    # при clear_stats всё равно нужно очистить.
    if not node_ids:
        try:
            cursor = conn.cursor()
            cleared = {}
            if clear_stats:
                for table_name in ('packets', 'telemetry', 'network_stats'):
                    try:
                        cursor.execute(f"DELETE FROM {table_name}")
                        cleared[table_name] = cursor.rowcount
                    except sqlite3.OperationalError:
                        cleared[table_name] = 0
                conn.commit()
            return {
                'success': True,
                'deleted_count': 0,
                'stats': {
                    'nodes': 0, 'messages': 0, 'packets': cleared.get('packets', 0),
                    'positions': 0, 'telemetry': cleared.get('telemetry', 0),
                    'traceroutes': 0, 'network_stats': cleared.get('network_stats', 0),
                },
            }
        except Exception as e:
            return {'success': False, 'error': str(e), 'deleted_count': 0}

    try:
        cursor = conn.cursor()
        placeholders = ','.join('?' * len(node_ids))
        
        if bot_module:
            for node_id in node_ids:
                bot_module.remove_node_from_bot_state(node_id)
        
        if ack_nak_module:
            ack_nak_module.clear_pending_for_nodes(node_ids)
        
        cursor.execute(f"DELETE FROM messages WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                       node_ids + node_ids)
        messages_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM packets WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                       node_ids + node_ids)
        packets_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM positions WHERE node_id IN ({placeholders})", node_ids)
        positions_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM telemetry WHERE node_id IN ({placeholders})", node_ids)
        telemetry_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM traceroutes WHERE from_id IN ({placeholders}) OR to_id IN ({placeholders})", 
                       node_ids + node_ids)
        traceroutes_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM certificates WHERE node_id IN ({placeholders})", node_ids)
        certificates_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM network_stats WHERE node_id IN ({placeholders})", node_ids)
        stats_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM last_read WHERE node_id IN ({placeholders})", node_ids)
        last_read_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM node_name_changes WHERE node_id IN ({placeholders})", node_ids)
        name_changes_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM message_acks WHERE node_id IN ({placeholders})", node_ids)
        acks_deleted = cursor.rowcount
        
        cursor.execute(f"DELETE FROM nodes WHERE node_id IN ({placeholders})", node_ids)
        nodes_deleted = cursor.rowcount

        # После удаления/сброса узлов при их повторном появлении разрешаем
        # один автоматический запрос NodeInfo заново.
        if node_utils and hasattr(node_utils, 'forget_node_name_auto_requests'):
            try:
                node_utils.forget_node_name_auto_requests(node_ids)
            except Exception:
                pass

        cleared_stats = {}
        if clear_stats:
            # Очищаем всю накопленную статистику, включая данные локальной ноды
            # (при удалении всех нод локальная нода остаётся в таблице nodes).
            for table_name in ('packets', 'telemetry', 'network_stats'):
                try:
                    cursor.execute(f"DELETE FROM {table_name}")
                    cleared_stats[table_name] = cursor.rowcount
                except sqlite3.OperationalError:
                    cleared_stats[table_name] = 0
            packets_deleted += cleared_stats.get('packets', 0)
            telemetry_deleted += cleared_stats.get('telemetry', 0)
            stats_deleted += cleared_stats.get('network_stats', 0)
        
        conn.commit()
        
        for node_id in node_ids:
            if ws_module:
                try:
                    ws_module.notify_node_deleted(node_id)
                except Exception:
                    pass

        if clear_stats and ws_module:
            try:
                ws_module.notify_stats_update({'cleared': True})
            except Exception:
                pass
        
        print(f"[{now()}] 🗑️ Удалены узлы из БД: {len(node_ids)} узлов")
        
        return {
            'success': True,
            'deleted_count': nodes_deleted,
            'stats': {
                'nodes': nodes_deleted,
                'messages': messages_deleted,
                'packets': packets_deleted,
                'positions': positions_deleted,
                'telemetry': telemetry_deleted,
                'traceroutes': traceroutes_deleted,
                'certificates': certificates_deleted,
                'network_stats': stats_deleted,
                'last_read': last_read_deleted,
                'name_changes': name_changes_deleted,
                'message_acks': acks_deleted
            }
        }
        
    except Exception as e:
        print(f"[API ERROR] Delete nodes from DB error: {e}")
        return {'success': False, 'error': str(e), 'deleted_count': 0}


def _remove_node_with_retry(node_id: str) -> Dict[str, Any]:
    """Удаляет узел через CLI, повторяя попытку при сбое."""
    result = node_utils.remove_node_from_device(node_id, force_cli=True)
    error = str(result.get('error', ''))
    if result.get('success') or 'Invalid node ID' in error:
        return result

    print(f"[API] 🔁 Повторное удаление {node_id} через CLI...")
    time.sleep(REMOVE_RETRY_DELAY)
    retry = node_utils.remove_node_from_device(node_id, force_cli=True)
    if retry.get('success'):
        retry['retried'] = True
    return retry


def _sync_remove_from_device(node_ids: List[str]) -> Dict[str, Any]:
    """Синхронное удаление узлов с устройства (для малого количества)"""
    print(f"[API] Синхронное удаление {len(node_ids)} узлов с устройства...")
    results = {}
    
    for node_id in node_ids:
        print(f"[API] Удаление {node_id} с устройства...")
        if node_utils and hasattr(node_utils, 'remove_node_from_device'):
            result = _remove_node_with_retry(node_id)
            print(f"[API] Результат для {node_id}: {result}")
            results[node_id] = result
        else:
            print(f"[API] ❌ node_utils.remove_node_from_device не доступен!")
            results[node_id] = {'success': False, 'error': 'node_utils not available'}
        time.sleep(REMOVE_NODE_DELAY)

    for node_id, result in results.items():
        if not result.get('success'):
            print(f"[API] ⚠️ {node_id}: удаление с устройства не удалось")

    return results


def _start_async_removal(task_id: str, node_ids: List[str]):
    """Запускает фоновое удаление узлов с устройства"""
    def removal_worker():
        print(f"[API] 🚀 Асинхронное удаление {len(node_ids)} узлов (task_id={task_id})")
        results = {}
        
        total = len(node_ids)
        for idx, node_id in enumerate(node_ids, 1):
            print(f"[API] [{idx}/{total}] Удаление {node_id}...")
            if node_utils and hasattr(node_utils, 'remove_node_from_device'):
                result = _remove_node_with_retry(node_id)
            else:
                result = {'success': False, 'error': 'node_utils not available'}
            results[node_id] = result

            with _device_removal_lock:
                task = _device_removal_tasks.get(task_id)
                if task:
                    task['results'] = dict(results)
                    task['progress'] = {
                        'total': total,
                        'completed': len(results),
                        'success': sum(1 for r in results.values() if r.get('success')),
                        'failed': sum(1 for r in results.values() if not r.get('success'))
                    }

            if idx < total:
                time.sleep(REMOVE_NODE_DELAY)

        for node_id, result in results.items():
            if not result.get('success'):
                print(f"[API] ⚠️ Узел {node_id}: удаление с устройства не удалось")
        
        with _device_removal_lock:
            if task_id in _device_removal_tasks:
                _device_removal_tasks[task_id]['status'] = 'completed'
                _device_removal_tasks[task_id]['results'] = results
                _device_removal_tasks[task_id]['completed_at'] = now()
                _device_removal_tasks[task_id]['progress'] = {
                    'total': len(node_ids),
                    'completed': len(results),
                    'success': sum(1 for r in results.values() if r.get('success')),
                    'failed': sum(1 for r in results.values() if not r.get('success'))
                }
        
        # Уведомляем через WebSocket
        if ws_module:
            try:
                ws_module.notify_device_removal_complete({
                    'task_id': task_id,
                    'results': results,
                    'node_ids': node_ids,
                    'progress': {
                        'total': len(node_ids),
                        'success': sum(1 for r in results.values() if r.get('success')),
                        'failed': sum(1 for r in results.values() if not r.get('success'))
                    }
                })
            except Exception as e:
                print(f"[API] ⚠️ WebSocket notify error: {e}")
        
        print(f"[API] 🏁 Асинхронное удаление завершено (task_id={task_id})")
    
    thread = threading.Thread(target=removal_worker, daemon=True, name=f"AsyncDelete-{task_id[:8]}")
    thread.start()


def _start_node_db_reset(task_id: str, node_ids: List[str],
                         preserved_favorite_rows: Optional[List[Dict[str, Any]]] = None):
    """Сбрасывает NodeDB одним CLI-вызовом. Устройство перезагружается.

    ``preserved_favorite_rows`` — снимок избранных узлов, который нужно
    оставить/восстановить в локальной БД (на устройство не отправляется).
    """
    def reset_worker():
        print(f"[API] ♻️ Сброс NodeDB одним вызовом (task_id={task_id}), узлов в БД: {len(node_ids)}")
        old_iface = None
        try:
            with interface_lock:
                old_iface = iface_ref[0] if iface_ref else None
        except Exception:
            pass
        reset_started_at = time.time()
        # Подавляем ранние connection.established от внутреннего TCP-reconnect,
        # пока нода реально не перезагрузилась (иначе лог «Подключено | узлов: 1»
        # появляется до завершения ожидания ребута).
        node_utils.begin_nodedb_reset_wait()
        result = node_utils.reset_nodedb(force_cli=True)
        success = bool(result.get('success'))
        error_text = str(result.get('error', '')).lower()
        timeout_unknown = not success and (
            result.get('timeout') or
            any(part in error_text for part in (
                'timeout', 'connection', 'disconnected', 'reset by peer', 'broken pipe'
            ))
        )
        reconnected = False

        if success or timeout_unknown:
            print("[API] ⏳ Ожидание перезагрузки и переподключения устройства...")
            # Даём ноде время реально уйти в reboot: CLI может вернуться раньше,
            # чем TCP-сессия.collectora увидит offline. Иначе внутренний reconnect
            # TCPInterface даёт ложное «уже переподключилось».
            reboot_grace = 10
            time.sleep(reboot_grace)
            reconnected = node_utils.wait_for_interface_reconnect(
                120, old_iface, min_offline_sec=5, reset_started_at=reset_started_at
            )
            # Снимаем подавление только после подтверждённого recharge:
            # ранние connection.established от внутреннего TCP-reconnect
            # должны оставаться отложенными до реальной перезагрузки ноды.
            deferred = node_utils.end_nodedb_reset_wait()
            if reconnected and deferred is not None:
                try:
                    main_module = sys.modules.get('__main__')
                    handler = getattr(main_module, 'onConnection', None) if main_module else None
                    if handler is None:
                        for name, module in sys.modules.items():
                            if name.startswith('collector') and hasattr(module, 'onConnection'):
                                handler = module.onConnection
                                break
                    if handler:
                        handler(deferred)
                    else:
                        print("[API] ⚠️ Не найден onConnection для отложенного события")
                except Exception as e:
                    print(f"[API] ⚠️ Ошибка обработки отложенного подключения: {e}")
            if preserved_favorite_rows:
                restored = _restore_favorite_node_rows(preserved_favorite_rows)
                print(f"[API] ⭐ Восстановлено избранных узлов в БД после сброса NodeDB: {restored}")
            if reconnected:
                print("[API] ✅ Устройство переподключилось после сброса NodeDB")
            else:
                print("[API] ⚠️ Устройство не переподключилось за 120с после сброса NodeDB")

        if timeout_unknown and reconnected:
            device_ids, my_id = _get_device_node_snapshot()
            remote = set(device_ids) - ({my_id} if my_id else set())
            if not remote:
                success = True
                result['message'] = 'NodeDB сброшен (подтверждено после перезагрузки)'
                print("[API] ✅ Сброс подтверждён: удалённых узлов на устройстве нет")
            else:
                print(f"[API] ⚠️ После таймаута на устройстве остались узлы: {', '.join(sorted(remote))}")

        if not success:
            print(f"[API] ❌ Сброс NodeDB не удался: {result.get('error', '')}")
            print("[API] ⚠️ Сброс NodeDB не подтверждён")

        message = result.get('message', 'NodeDB сброшен')
        if success and not reconnected:
            message = 'NodeDB сброшен; устройство ещё не переподключилось'

        results = {
            node_id: ({'success': True, 'message': message, 'reboot': True}
                      if success else
                      {'success': False, 'error': result.get('error', 'reset failed')})
            for node_id in node_ids
        }

        node_utils.end_nodedb_reset_wait()

        with _device_removal_lock:
            task = _device_removal_tasks.get(task_id)
            if task:
                task['status'] = 'completed'
                task['mode'] = 'reset_nodedb'
                task['reset_node_db'] = True
                task['reboot_expected'] = True
                task['reconnected'] = reconnected
                task['results'] = results
                task['completed_at'] = now()
                task['progress'] = {
                    'total': len(node_ids),
                    'completed': len(results),
                    'success': sum(1 for r in results.values() if r.get('success')),
                    'failed': sum(1 for r in results.values() if not r.get('success'))
                }

        if ws_module:
            try:
                ws_module.notify_device_removal_complete({
                    'task_id': task_id,
                    'results': results,
                    'node_ids': node_ids,
                    'reset_node_db': True,
                    'reboot_expected': True,
                    'reconnected': reconnected,
                    'progress': {
                        'total': len(node_ids),
                        'success': sum(1 for r in results.values() if r.get('success')),
                        'failed': sum(1 for r in results.values() if not r.get('success'))
                    }
                })
            except Exception as e:
                print(f"[API] ⚠️ WebSocket notify error: {e}")

        print(f"[API] 🏁 Сброс NodeDB завершён (task_id={task_id})")

    thread = threading.Thread(target=reset_worker, daemon=True, name=f"ResetNodeDB-{task_id[:8]}")
    thread.start()


class ApiHandler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        logutil.log_access(self, code, size)

    def log_message(self, fmt, *args):
        logutil.log_event('http', message=fmt % args)

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        try:
            self.send_response(code)
            self._cors()
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Клиент закрыл соединение (poll/refresh/timeout) — это не ошибка API.
            return

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _dispatch(self, routes):
        """Найти обработчик в таблице маршрутов или вернуть 404."""
        path = self.path
        for route in routes:
            if not route.matches(path):
                continue
            handler = getattr(self, route.handler)
            if route.arg == 'last_segment':
                return handler(path.rsplit('/', 1)[-1])
            return handler()
        self._json({'error': 'not found'}, 404)

    def _discovery_busy_response(self):
        """Вернуть 409, если сейчас идёт сканирование MESH."""
        if discovery_module is None:
            return False
        try:
            if discovery_module.is_active():
                self._json({
                    'ok': False,
                    'error': 'Идёт сканирование MESH — остановите его перед изменением настроек ноды',
                }, 409)
                return True
        except Exception:
            pass
        return False

    def _handle_health(self):
        return self._json(get_health_status())

    def _handle_ping(self):
        return self._json({'status': 'ok', 'time': now()})

    def _handle_debug_status(self):
        return self._json({
            'debug_packets': DEBUG_PACKETS,
            'debug_outgoing': DEBUG_OUTGOING,
            'version': VERSION,
            'send_queue': message_queue.default_queue.status(),
        })

    def _handle_device_removal_status(self):
        params = parse_qs(urlparse(self.path).query)
        task_id = params.get('task_id', [None])[0]
        return self._json(get_device_removal_status(task_id))

    @require_auth
    def do_GET(self):
        if not running:
            self._json({'error': 'Server shutting down'}, 503)
            return
        self._dispatch(GET_ROUTES)

    @require_auth
    def do_POST(self):
        client_ip = self.client_address[0]
        if not rate_limiter.is_allowed(client_ip):
            self._json({'error': 'Rate limit exceeded. Try again later.'}, 429)
            return

        if not running:
            self._json({'error': 'Server shutting down'}, 503)
            return

        self._dispatch(POST_ROUTES)

    # ==================== ОСНОВНЫЕ HANDLERS ====================
    
    def _handle_nodes(self):
        conn = get_db_connection()
        if not conn:
            return self._json([])
        try:
            ensure_extra_columns(conn)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT n.node_id, n.long_name, n.short_name, n.hw_model, n.role, n.last_seen,
                       n.last_heard, n.firmware_version, n.public_key, n.latitude, n.longitude, n.altitude,
                       n.battery_level, n.voltage, n.channel_utilization, n.air_util_tx,
                       n.temperature, n.humidity, n.pressure,                        n.snr, n.hops_away, n.has_hops_away,
                       n.uptime_seconds, n.first_seen, n.favorite, n.ignored, n.via_mqtt
                FROM nodes n WHERE n.node_id IS NOT NULL AND n.node_id != ''
                ORDER BY n.last_seen DESC
            """)
            rows = cursor.fetchall()
            result = []
            for row in rows:
                if app_config.is_ignored_service_node(row[0]):
                    continue
                result.append({
                    'id': row[0],
                    'longName': row[1] or row[0],
                    'shortName': row[2] or (row[0][-4:] if len(row[0]) > 4 else row[0]),
                    'hwModel': row[3] or '—',
                    'role': row[4] or 'CLIENT',
                    'lastHeard': (datetime.fromtimestamp(row[6]).isoformat(timespec='seconds')
                                  if row[6] else None),
                    'lastSeen': (datetime.fromtimestamp(row[6]).isoformat(timespec='seconds')
                                 if row[6] else row[5]),
                    'firmwareVersion': row[7] if row[7] and row[7] != '0.0.0' else None,
                    'publicKey': row[8] if len(row) > 8 else None,
                    'latitude': row[9],
                    'longitude': row[10],
                    'altitude': row[11],
                    'batteryLevel': row[12],
                    'voltage': round(row[13], 2) if row[13] is not None else None,
                    'channelUtilization': round(row[14], 1) if row[14] is not None else None,
                    'airUtilTx': round(row[15], 1) if row[15] is not None else None,
                    'temperature': round(row[16], 1) if row[16] is not None else None,
                    'humidity': round(row[17], 1) if row[17] is not None else None,
                    'pressure': round(row[18], 1) if row[18] is not None else None,
                    'snr': round(row[19], 1) if row[19] is not None else None,
                    'hopsAway': row[20] if row[21] else None,
                    'isDirectNeighbor': bool(row[21] and row[20] == 0),
                    'uptimeSeconds': row[22],
                    'firstSeen': row[23],
                    'favorite': bool(row[24]) if len(row) > 24 else False,
                    'ignored': bool(row[25]) if len(row) > 25 else False,
                    'viaMqtt': bool(row[26]) if len(row) > 26 else False
                })
            return self._json(result)
        except Exception as e:
            print(f"[API ERROR] /nodes: {e}")
            return self._json([])
    
    def _handle_me(self):
        my_id = get_my_id()
        if my_id:
            return self._json({'id': my_id})
        with interface_lock:
            iface = iface_ref[0]
        if iface and iface.myInfo:
            my_id = '!' + format(iface.myInfo.my_node_num, 'x')
            return self._json({'id': my_id})
        return self._json({'id': 'me'})
    
    def _handle_certificates(self):
        with interface_lock:
            iface = iface_ref[0]
        if not iface:
            return self._json({'error': 'radio not ready'}, 503)
        try:
            certificates = get_certificates_from_interface(iface)
            return self._json(certificates)
        except Exception as e:
            return self._json({})
    
    def _handle_network_stats(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        node_id = params.get('node_id', [None])[0]
        limit = parse_int_param(params, 'limit', 200, minimum=1, maximum=500)
        conn = get_db_connection()
        if not conn:
            return self._json([])
        cursor = conn.cursor()
        if node_id:
            cursor.execute("""
                SELECT ts, node_id, num_online_nodes, num_total_nodes,
                       num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay
                FROM network_stats WHERE node_id = ? ORDER BY ts DESC LIMIT ?
            """, (node_id, limit))
        else:
            cursor.execute("""
                SELECT ts, node_id, num_online_nodes, num_total_nodes,
                       num_packets_tx, num_packets_rx, num_packets_rx_bad, num_tx_relay
                FROM network_stats ORDER BY ts DESC LIMIT ?
            """, (limit,))
        result = [{'ts': r[0], 'node_id': r[1], 'num_online_nodes': r[2], 'num_total_nodes': r[3],
                   'num_packets_tx': r[4], 'num_packets_rx': r[5], 'num_packets_rx_bad': r[6], 'num_tx_relay': r[7]}
                  for r in cursor.fetchall()]
        return self._json(result)
    
    def _handle_local_stats(self):
        """Статистика своей ноды из пакетов — работает в любом режиме (не только ROUTER)."""
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        hours = parse_int_param(params, 'hours', 24, minimum=1, maximum=8760)
        my_id = get_my_id() or ''
        cutoff = (datetime.now() - timedelta(hours=hours)).isoformat(timespec='seconds')
        conn = get_db_connection()
        if not conn:
            return self._json({'source': 'packets', 'totals': {}, 'series': []})
        cursor = conn.cursor()

        if my_id:
            cursor.execute("""
                SELECT
                    SUM(CASE WHEN from_id = ? THEN 1 ELSE 0 END),
                    SUM(CASE WHEN from_id IS NULL OR from_id != ? THEN 1 ELSE 0 END),
                    SUM(CASE WHEN (from_id IS NULL OR from_id != ?)
                             AND (portnum = 'UNKNOWN' OR portnum IS NULL) THEN 1 ELSE 0 END)
                FROM packets WHERE ts >= ?
            """, (my_id, my_id, my_id, cutoff))
        else:
            cursor.execute("""
                SELECT 0, COUNT(*),
                       SUM(CASE WHEN portnum = 'UNKNOWN' OR portnum IS NULL THEN 1 ELSE 0 END)
                FROM packets WHERE ts >= ?
            """, (cutoff,))
        row = cursor.fetchone() or (0, 0, 0)
        tx, rx, bad = (int(v or 0) for v in row[:3])

        if my_id:
            cursor.execute("""
                SELECT substr(ts, 1, 13) AS hour,
                       SUM(CASE WHEN from_id = ? THEN 1 ELSE 0 END),
                       SUM(CASE WHEN from_id IS NULL OR from_id != ? THEN 1 ELSE 0 END),
                       SUM(CASE WHEN (from_id IS NULL OR from_id != ?)
                                AND (portnum = 'UNKNOWN' OR portnum IS NULL) THEN 1 ELSE 0 END)
                FROM packets WHERE ts >= ?
                GROUP BY hour ORDER BY hour
            """, (my_id, my_id, my_id, cutoff))
        else:
            cursor.execute("""
                SELECT substr(ts, 1, 13) AS hour, 0, COUNT(*),
                       SUM(CASE WHEN portnum = 'UNKNOWN' OR portnum IS NULL THEN 1 ELSE 0 END)
                FROM packets WHERE ts >= ?
                GROUP BY hour ORDER BY hour
            """, (cutoff,))
        series = [{
            'hour': r[0],
            'num_packets_tx': int(r[1] or 0),
            'num_packets_rx': int(r[2] or 0),
            'num_packets_rx_bad': int(r[3] or 0),
        } for r in cursor.fetchall()]

        online_cutoff = (datetime.now() - timedelta(hours=1)).isoformat(timespec='seconds')
        cursor.execute(
            "SELECT COUNT(*), SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END) FROM nodes",
            (online_cutoff,),
        )
        totals_row = cursor.fetchone() or (0, 0)
        total_nodes = int(totals_row[0] or 0)
        online_nodes = int(totals_row[1] or 0)

        cursor.execute("SELECT COUNT(*) FROM messages WHERE ts >= ?", (cutoff,))
        message_count = int((cursor.fetchone() or [0])[0] or 0)

        return self._json({
            'source': 'packets',
            'computed': True,
            'node_id': my_id,
            'hours': hours,
            'totals': {
                'num_packets_tx': tx,
                'num_packets_rx': rx,
                'num_packets_rx_bad': bad,
                'num_tx_relay': None,
                'num_online_nodes': online_nodes,
                'num_total_nodes': total_nodes,
                'messages': message_count,
            },
            'series': series,
        })

    def _handle_channel_messages(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        channel = params.get('channel', [None])[0]
        limit = parse_int_param(params, 'limit', 100, minimum=1, maximum=500)
        if channel is None:
            return self._json({'error': 'channel required'}, 400)
        conn = get_db_connection()
        if not conn:
            return self._json([])
        ensure_message_columns(conn)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, ts, from_id, to_id, text, outgoing, hops_away, channel, packet_id, reply_id,
                   delivery_status, error_reason, relay_node
            FROM messages WHERE channel = ? ORDER BY ts DESC LIMIT ?
        """, (parse_channel_id(channel) or 0, limit))
        result = [{'id': r[0], 'ts': r[1], 'from_id': r[2], 'to_id': r[3], 'text': r[4],
                   'outgoing': r[5], 'hops_away': r[6], 'channel': r[7],
                   'packet_id': r[8], 'reply_id': r[9],
                   'delivery_status': r[10], 'error_reason': r[11],
                   'relay_node': r[12]} for r in cursor.fetchall()]
        return self._json(list(reversed(result)))
    
    def _handle_traceroutes(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        dest = params.get('dest', [None])[0]
        limit = parse_int_param(params, 'limit', 50, minimum=1, maximum=200)
        conn = get_db_connection()
        if not conn:
            return self._json([])
        cursor = conn.cursor()
        if dest:
            cursor.execute("SELECT * FROM traceroutes WHERE to_id=? OR from_id=? ORDER BY ts DESC LIMIT ?", (dest, dest, limit))
        else:
            cursor.execute("SELECT * FROM traceroutes ORDER BY ts DESC LIMIT ?", (limit,))
        result = []
        current_time = datetime.now()
        for row in cursor.fetchall():
            route = row[4]
            if isinstance(route, str):
                try:
                    route = json.loads(route)
                except Exception:
                    route = []
            success = row[6] if len(row) > 6 else 1
            has_route = bool(route)
            if not has_route:
                try:
                    age = (current_time - datetime.fromisoformat(row[1])).total_seconds()
                except (TypeError, ValueError):
                    age = 999
                state = 'waiting' if age < 60 else 'no_response'
            elif success:
                state = 'success'
            else:
                state = 'error'
            result.append({'id': row[0], 'ts': row[1], 'from_id': row[2], 'to_id': row[3],
                           'route': route, 'hops': row[5], 'success': success, 'state': state})
        return self._json(result)
    
    def _handle_myconfig(self):
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'error': 'radio not ready'}, 503)
        try:
            my_id = get_my_id() or ('!' + format(iface.myInfo.my_node_num, 'x'))
            
            # Пытаемся получить данные о своей ноде из iface.nodes
            my_node_info = iface.nodes.get(my_id, {})
            user = my_node_info.get('user', {})

            # Версия прошивки локального устройства есть только в DeviceMetadata.
            firmware_version = get_interface_firmware_version(iface)

            config_data = {
                'owner': {
                    'long_name': user.get('longName', getattr(iface.myInfo, 'long_name', 'Unknown')),
                    'short_name': user.get('shortName', getattr(iface.myInfo, 'short_name', 'Unknown'))
                },
                'device': {
                    'model': user.get('hwModel', 'Unknown'),
                    'role': user.get('role', 'CLIENT'),
                    'firmware_version': firmware_version
                },
                'my_id': my_id,
                'region': None,
                'location': {'latitude': None, 'longitude': None, 'altitude': None},
                'power': {'battery_level': None, 'voltage': None}
            }
            
            # Загружаем позицию из БД
            conn = get_db_connection()
            if conn:
                cursor = conn.cursor()
                if not firmware_version:
                    try:
                        row = cursor.execute(
                            "SELECT firmware_version FROM nodes WHERE node_id=?",
                            (my_id,)
                        ).fetchone()
                        firmware_version = normalize_firmware_version(row[0] if row else None)
                        config_data['device']['firmware_version'] = firmware_version
                    except Exception:
                        pass
                try:
                    cursor.execute("SELECT latitude, longitude, altitude FROM positions WHERE node_id=? ORDER BY ts DESC LIMIT 1", (my_id,))
                    pos = cursor.fetchone()
                    if pos and pos[0] is not None:
                        config_data['location']['latitude'] = pos[0]
                        config_data['location']['longitude'] = pos[1]
                        config_data['location']['altitude'] = pos[2]
                except Exception:
                    pass
                try:
                    cursor.execute("SELECT battery_level, voltage FROM telemetry WHERE node_id=? ORDER BY ts DESC LIMIT 1", (my_id,))
                    tele = cursor.fetchone()
                    if tele:
                        config_data['power']['battery_level'] = tele[0]
                        config_data['power']['voltage'] = tele[1]
                except Exception:
                    pass
            
            return self._json(config_data)
        except Exception as e:
            print(f"[API ERROR] /myconfig: {e}")
            return self._json({'error': str(e)}, 500)
    
    def _handle_lora_config(self):
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'error': 'radio not ready'}, 503)
        try:
            lora = None
            local_node = getattr(iface, 'localNode', None)
            local_config = getattr(local_node, 'localConfig', None) if local_node else None
            if local_config is not None and hasattr(local_config, 'lora'):
                lora = local_config.lora
            if lora is None:
                return self._json({'error': 'no lora config available'}, 404)
            return self._json(lora_config_module.snapshot(lora))
        except Exception as e:
            print(f"[API ERROR] /lora_config: {e}")
            return self._json({'error': str(e)}, 500)

    def _handle_lora_config_save(self):
        if self._discovery_busy_response():
            return
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        field = body.get('field') if isinstance(body, dict) else None
        if not field:
            return self._json({'ok': False, 'error': 'field is required'}, 400)
        if 'value' not in body:
            return self._json({'ok': False, 'error': 'value is required'}, 400)
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'ok': False, 'error': 'radio not ready'}, 503)
        try:
            local_node = getattr(iface, 'localNode', None)
            local_config = getattr(local_node, 'localConfig', None) if local_node else None
            if local_config is None or not hasattr(local_config, 'lora'):
                return self._json({'ok': False, 'error': 'no lora config available'}, 503)
            new_config = lora_config_module.build_updated_config(
                local_config.lora, str(field), body.get('value')
            )
            lora_config_module.apply_config(iface, new_config)
            result = lora_config_module.snapshot(new_config)
            result['ok'] = True
            print(f"[API] LoRa config сохранён: {field}")
            return self._json(result)
        except lora_config_module.LoraConfigError as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        except Exception as e:
            print(f"[API ERROR] /lora_config save: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_device_config(self):
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'error': 'radio not ready'}, 503)
        try:
            return self._json(device_config_module.snapshot(iface))
        except Exception as e:
            print(f"[API ERROR] /device_config: {e}")
            return self._json({'error': str(e)}, 500)

    def _handle_device_config_save(self):
        if self._discovery_busy_response():
            return
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        field = body.get('field') if isinstance(body, dict) else None
        if not field:
            return self._json({'ok': False, 'error': 'field is required'}, 400)
        if 'value' not in body:
            return self._json({'ok': False, 'error': 'value is required'}, 400)
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'ok': False, 'error': 'radio not ready'}, 503)
        try:
            device_config_module.apply_field(iface, str(field), body.get('value'))
            result = device_config_module.snapshot(iface)
            result['ok'] = True
            print(f"[API] Настройка устройства сохранена: {field}")
            return self._json(result)
        except device_config_module.DeviceConfigError as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        except Exception as e:
            print(f"[API ERROR] /device_config save: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_device_reboot(self):
        """Принудительно отправить AdminMessage(reboot_seconds) локальной ноде."""
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'ok': False, 'error': 'radio not ready'}, 503)
        local_node = getattr(iface, 'localNode', None)
        if local_node is None or not hasattr(local_node, '_sendAdmin'):
            return self._json({'ok': False, 'error': 'local node unavailable'}, 503)
        try:
            from meshtastic.protobuf import admin_pb2
            msg = admin_pb2.AdminMessage()
            msg.reboot_seconds = 1
            local_node._sendAdmin(msg, wantResponse=False)
            print("[API] Отправлена принудительная команда перезагрузки устройства")
            return self._json({'ok': True, 'message': 'Команда перезагрузки отправлена на устройство'})
        except Exception as e:
            print(f"[API ERROR] /api/device/reboot: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_channels(self):
        """
        Обработчик GET /channels - возвращает список каналов из БД
        Каналы без PSK отображаются как DISABLED
        """
        try:
            conn = get_db_connection()
            if not conn:
                return self._json({'error': 'database not available'}, 503)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT channel_index, name, role, has_psk, psk_preview, uplink_enabled, downlink_enabled, ts 
                FROM channels 
                ORDER BY channel_index
            """)
            rows = cursor.fetchall()
            channels = []
            for row in rows:
                # Форматируем отображение PSK
                psk_preview = row[4] if len(row) > 4 else None
                has_psk = bool(row[3]) if len(row) > 3 else False
                
                if psk_preview:
                    psk_display = psk_preview
                else:
                    psk_display = '🔓 Открытый' if not has_psk else '🔒 Зашифрованный'
                
                # Определяем роль для отображения (работа по LoRa)
                role_value = row[2] if len(row) > 2 else 0
                # Преобразуем в int, если пришло как строка
                try:
                    role_value = int(role_value)
                except (ValueError, TypeError):
                    role_value = 0
                
                # Логика определения роли:
                # - PRIMARY только для канала 0
                # - Если нет PSK - DISABLED (неиспользуемые каналы)
                # - Если есть PSK - SECONDARY (активные приватные каналы)
                if role_value == 1:
                    role_display = 'PRIMARY'
                elif has_psk:
                    # Только каналы с PSK могут быть SECONDARY
                    role_display = 'SECONDARY'
                else:
                    # Каналы без PSK - DISABLED
                    role_display = 'DISABLED'
                
                # Читаем uplink_enabled и downlink_enabled из БД
                uplink_enabled = bool(row[5]) if len(row) > 5 and row[5] is not None else False
                downlink_enabled = bool(row[6]) if len(row) > 6 and row[6] is not None else False
                
                # Формируем строку для отображения MQTT настроек
                if uplink_enabled and downlink_enabled:
                    mqtt_display = '📡 UPLOAD/DOWNLOAD'
                    mqtt_icon = '🔄'
                elif uplink_enabled:
                    mqtt_display = '📤 UPLOAD'
                    mqtt_icon = '📤'
                elif downlink_enabled:
                    mqtt_display = '📥 DOWNLOAD'
                    mqtt_icon = '📥'
                else:
                    mqtt_display = '⛔ OFF'
                    mqtt_icon = '⛔'
                
                channels.append({
                    'index': row[0],
                    'name': row[1] or f"Канал {row[0]}",
                    'role': role_display,
                    'has_psk': has_psk,
                    'psk_preview': psk_display,
                    'uplink_enabled': uplink_enabled,
                    'downlink_enabled': downlink_enabled,
                    'mqtt_display': mqtt_display,
                    'mqtt_icon': mqtt_icon,
                    'ts': row[7] if len(row) > 7 else None
                })
            
            primary_channel = next((ch for ch in channels if ch['role'] == 'PRIMARY' or ch['index'] == 0), None)
            
            return self._json({
                'channels': channels, 
                'primary_channel': primary_channel, 
                'count': len(channels), 
                'cached_at': channels[0]['ts'] if channels else None
            })
        except Exception as e:
            print(f"[API ERROR] /channels: {e}")
            return self._json({'error': str(e)}, 500)
    
    def _handle_channels_refresh(self):
        """
        Обработчик GET /channels/refresh - принудительное обновление каналов с устройства
        """
        with interface_lock:
            iface = iface_ref[0]
        if not iface or not iface.myInfo:
            return self._json({'error': 'radio not ready'}, 503)
        try:
            # Используем функцию load_channels_from_interface из collector91.py
            channels_data = load_channels_from_interface(iface)
            
            # Дополнительно обновляем глобальный список каналов для WebSocket
            if ws_module:
                try:
                    ws_module.notify_channels_update({
                        'channels': channels_data,
                        'count': len(channels_data)
                    })
                except Exception as ws_e:
                    print(f"[API] WebSocket notify error: {ws_e}")
            
            return self._json({
                'ok': True, 
                'channels': channels_data, 
                'count': len(channels_data),
                'message': f'Загружено {len(channels_data)} каналов'
            })
        except Exception as e:
            print(f"[API ERROR] /channels/refresh: {e}")
            return self._json({'error': str(e)}, 500)
    
    def _handle_bot_config(self):
        if bot_module:
            return self._json(bot_module.get_bot_config())
        return self._json({'enabled': True, 'rules': {}})
    
    def _handle_unread(self):
        conn = get_db_connection()
        if not conn:
            return self._json({})
        cursor = conn.cursor()
        my_id = get_my_id()
        if not my_id:
            row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = row[0] if row else 'me'
        cursor.execute("CREATE TABLE IF NOT EXISTS last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT)")
        result = {}
        # Приватные каналы
        channel_rows = cursor.execute("SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts FROM messages WHERE channel > 0 AND outgoing = 0 GROUP BY channel").fetchall()
        for row in channel_rows:
            channel_id = f"channel_{row[0]}"
            last_read = cursor.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (channel_id,)).fetchone()
            if last_read and last_read[0]:
                cnt = cursor.execute("SELECT COUNT(*) as cnt FROM messages WHERE channel = ? AND outgoing = 0 AND ts > ?", (row[0], last_read[0])).fetchone()
                if cnt and cnt[0] > 0:
                    result[channel_id] = cnt[0]
            else:
                if row[1] > 0:
                    result[channel_id] = row[1]
        # Личные чаты
        private_rows = cursor.execute("""
            SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact_id,
                   COUNT(*) as cnt, MAX(ts) as last_ts
            FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
              AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND from_id != ?
            GROUP BY contact_id
        """, (my_id, my_id)).fetchall()
        for row in private_rows:
            contact_id = row[0]
            if contact_id and contact_id not in ('broadcast', '^all', ''):
                last_read = cursor.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (contact_id,)).fetchone()
                if last_read and last_read[0]:
                    cnt = cursor.execute("""
                        SELECT COUNT(*) as cnt FROM messages 
                        WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                          AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
                    """, (contact_id, my_id, my_id, contact_id, last_read[0])).fetchone()
                    if cnt and cnt[0] > 0:
                        result[contact_id] = cnt[0]
                else:
                    if row[1] > 0:
                        result[contact_id] = row[1]
        # Broadcast
        broadcast_last_read = cursor.execute("SELECT last_read_time FROM last_read WHERE node_id = 'broadcast'").fetchone()
        if broadcast_last_read and broadcast_last_read[0]:
            cnt = cursor.execute("""
                SELECT COUNT(*) as cnt FROM messages 
                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
            """, (broadcast_last_read[0],)).fetchone()
            if cnt and cnt[0] > 0:
                result['broadcast'] = cnt[0]
        else:
            cnt = cursor.execute("""
                SELECT COUNT(*) as cnt FROM messages 
                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND outgoing = 0
            """).fetchone()
            if cnt and cnt[0] > 0:
                result['broadcast'] = cnt[0]
        return self._json(result)
    
    def _handle_last_private_time(self):
        conn = get_db_connection()
        if not conn:
            return self._json({})
        cursor = conn.cursor()
        my_id = get_my_id()
        if not my_id:
            row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = row[0] if row else 'me'
        rows = cursor.execute("""
            SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact_id, MAX(ts) as last_time
            FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
              AND (channel = 0 OR channel IS NULL) AND from_id != ? GROUP BY contact_id
        """, (my_id, my_id)).fetchall()
        result = {row[0]: row[1] for row in rows if row[0] and row[0] not in ('broadcast', '^all', '')}
        return self._json(result)
    
    def _handle_broadcast_messages(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        lim = parse_int_param(params, 'limit', 100, minimum=1, maximum=500)
        conn = get_db_connection()
        if not conn:
            return self._json([])
        ensure_message_columns(conn)
        cursor = conn.cursor()
        rows = cursor.execute("""
            SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                   delivery_status, error_reason, relay_node
            FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
              AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
        """, (lim,)).fetchall()
        result = [{
            'id': r[0], 'ts': r[1], 'from_id': r[2], 'to_id': r[3], 'text': r[4],
            'outgoing': r[5], 'hops_away': r[6], 'packet_id': r[7], 'reply_id': r[8],
            'delivery_status': r[9], 'error_reason': r[10], 'relay_node': r[11]
        } for r in rows]
        return self._json(list(reversed(result)))
    
    def _handle_private_messages(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        dest = params.get('dest', [''])[0]
        lim = parse_int_param(params, 'limit', 100, minimum=1, maximum=500)
        conn = get_db_connection()
        if not conn:
            return self._json([])
        ensure_message_columns(conn)
        cursor = conn.cursor()
        my_id = get_my_id()
        if not my_id:
            row = cursor.execute(
                "SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            my_id = row[0] if row else None
        if dest:
            cursor.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                       delivery_status, error_reason, relay_node
                FROM messages WHERE ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?))
                  AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
            """, (my_id, dest, dest, my_id, lim))
        else:
            cursor.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                       delivery_status, error_reason, relay_node
                FROM messages WHERE (from_id=? OR to_id=?)
                  AND to_id NOT IN ('broadcast', '^all', '')
                  AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
            """, (my_id, my_id, lim))
        result = [{
            'id': r[0], 'ts': r[1], 'from_id': r[2], 'to_id': r[3], 'text': r[4],
            'outgoing': r[5], 'hops_away': r[6], 'packet_id': r[7], 'reply_id': r[8],
            'delivery_status': r[9], 'error_reason': r[10], 'relay_node': r[11]
        } for r in cursor.fetchall()]
        return self._json(list(reversed(result)))
    
    def _handle_data_stats(self):
        conn = get_db_connection()
        nodes, msgs = 0, 0
        if conn:
            cursor = conn.cursor()
            try:
                nodes = cursor.execute("SELECT COUNT(*) FROM nodes WHERE node_id IS NOT NULL").fetchone()[0]
                msgs = cursor.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            except Exception:
                pass
        return self._json({'stats': {'nodes': nodes, 'messages': msgs}})
    
    def _handle_debug_unread(self):
        conn = get_db_connection()
        if not conn:
            return self._json({})
        cursor = conn.cursor()
        my_id = get_my_id()
        if not my_id:
            row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = row[0] if row else 'me'
        last_reads = cursor.execute("SELECT * FROM last_read").fetchall()
        channels = cursor.execute("SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts FROM messages WHERE channel > 0 AND outgoing = 0 GROUP BY channel").fetchall()
        private = cursor.execute("""
            SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact,
                   COUNT(*) as cnt, MAX(ts) as last_ts
            FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
              AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND from_id != ? GROUP BY contact
        """, (my_id, my_id)).fetchall()
        broadcast = cursor.execute("""
            SELECT COUNT(*) as cnt, MAX(ts) as last_ts
            FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
              AND (channel = 0 OR channel IS NULL) AND outgoing = 0
        """).fetchone()
        return self._json({
            'last_read': [{'node_id': r[0], 'last_read_time': r[1]} for r in last_reads],
            'channels': [{'channel': r[0], 'cnt': r[1], 'last_ts': r[2]} for r in channels],
            'private_chats': [{'contact': r[0], 'cnt': r[1], 'last_ts': r[2]} for r in private],
            'broadcast': {'cnt': broadcast[0], 'last_ts': broadcast[1]} if broadcast else None,
            'my_id': my_id
        })
    
    def _handle_nodes_with_changes(self):
        conn = get_db_connection()
        if not conn:
            return self._json([])
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT n.node_id, n.long_name, n.short_name, c.key_changed, c.first_seen, c.last_seen, c.status, c.valid
                FROM nodes n LEFT JOIN certificates c ON n.node_id = c.node_id
                WHERE c.key_changed > 0 OR c.status = 'changed' OR c.status = 'old_firmware'
                ORDER BY c.last_seen DESC
            """)
            rows = cursor.fetchall()
            result = [{'node_id': r[0], 'long_name': r[1], 'short_name': r[2], 'change_count': r[3] or 0,
                       'first_seen': r[4], 'last_seen': r[5], 'status': r[6] or 'none', 'valid': bool(r[7]) if r[7] is not None else False,
                       'has_changes': (r[3] or 0) > 0}
                      for r in rows if not app_config.is_ignored_service_node(r[0])]
            return self._json(result)
        except Exception as e:
            return self._json([])
    
    def _handle_node_name_changes(self):
        conn = get_db_connection()
        if not conn:
            return self._json([])
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT nc.id, nc.node_id, nc.old_name, nc.new_name, nc.change_time, n.long_name, n.short_name
                FROM node_name_changes nc LEFT JOIN nodes n ON nc.node_id = n.node_id
                ORDER BY nc.change_time DESC LIMIT 100
            """)
            rows = cursor.fetchall()
            result = [{'id': r[0], 'node_id': r[1], 'old_name': r[2], 'old_name_display': r[2] if r[2] else '—',
                       'new_name': r[3], 'new_name_display': r[3] if r[3] else '—', 'change_time': r[4],
                       'current_long_name': r[5] or r[1], 'current_short_name': r[6] or (r[1][-4:] if r[1] else '—')}
                      for r in rows if not app_config.is_ignored_service_node(r[1])]
            return self._json(result)
        except Exception as e:
            return self._json([])
    
    def _handle_message_status(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        packet_id = params.get('packet_id', [None])[0]
        message_id = params.get('message_id', [None])[0]
        conn = get_db_connection()
        if not conn:
            return self._json({'error': 'database not available'}, 503)
        try:
            cursor = conn.cursor()
            if packet_id:
                cursor.execute("""
                    SELECT m.id, m.packet_id, m.delivery_status, m.error_reason, m.ts,
                           a.status as ack_status, a.acked_at, a.error_reason as ack_error
                    FROM messages m
                    LEFT JOIN message_acks a ON a.packet_id = m.packet_id
                    WHERE m.packet_id = ?
                    ORDER BY a.acked_at DESC, a.id DESC
                    LIMIT 1
                """, (packet_id,))
            elif message_id:
                cursor.execute("""
                    SELECT m.id, m.packet_id, m.delivery_status, m.error_reason, m.ts,
                           a.status as ack_status, a.acked_at, a.error_reason as ack_error
                    FROM messages m
                    LEFT JOIN message_acks a ON a.packet_id = m.packet_id
                    WHERE m.id = ?
                    ORDER BY a.acked_at DESC, a.id DESC
                    LIMIT 1
                """, (message_id,))
            else:
                return self._json({'error': 'packet_id or message_id required'}, 400)
            row = cursor.fetchone()
            if not row:
                return self._json({'error': 'message not found'}, 404)
            return self._json({
                'id': row[0], 'packet_id': row[1], 'delivery_status': row[2], 'error_reason': row[3], 'sent_at': row[4],
                'ack': {'status': row[5] if len(row) > 5 else None, 'acked_at': row[6] if len(row) > 6 else None, 'error': row[7] if len(row) > 7 else None}
            })
        except Exception as e:
            return self._json({'error': str(e)}, 500)
    
    def _handle_ack_stats(self):
        if not ack_nak_module:
            return self._json({'error': 'ACK/NAK module not available'}, 503)
        try:
            return self._json(ack_nak_module.get_ack_stats())
        except Exception as e:
            return self._json({'error': str(e)}, 500)
    
    def _handle_ack_pending(self):
        if not ack_nak_module:
            return self._json({'error': 'ACK/NAK module not available'}, 503)
        try:
            pending = ack_nak_module.get_all_pending_acks()
            result = [{'request_id': rid, 'packet_id': data.get('packet_id'), 'dest': data.get('dest'),
                       'channel_id': data.get('channel_id'), 'sent_at': data.get('sent_at'),
                       'waiting_seconds': int(time.time() - data.get('registered_at', time.time())),
                       'retry_count': data.get('retry_count', 0)} for rid, data in pending.items()]
            return self._json(result)
        except Exception as e:
            return self._json({'error': str(e)}, 500)
    
    def _handle_ack_configure(self):
        if not ack_nak_module:
            return self._json({'error': 'ACK/NAK module not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            timeout = body.get('timeout_seconds')
            ack_nak_module.configure(timeout_seconds=timeout)
            return self._json({'ok': True, 'message': 'Configuration updated'})
        except Exception as e:
            return self._json({'error': str(e)}, 500)
    
    def _handle_telemetry_history(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        node_id = params.get('node_id', [None])[0]
        limit = parse_int_param(params, 'limit', 50, minimum=1, maximum=200)
        if not node_id:
            return self._json({'error': 'node_id required'}, 400)
        conn = get_db_connection()
        if not conn:
            return self._json([])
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
            return self._json(result)
        except Exception as e:
            return self._json([])
    
    def _handle_node_refresh(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            node_id = body.get('node_id', '')
            if not node_id:
                return self._json({'ok': False, 'success': False, 'error': 'node_id required', 'message': 'Не указан ID узла'})
            print(f"[API] 🔄 Refreshing node: {node_id}")
            with interface_lock:
                iface = iface_ref[0]
            if not iface:
                return self._json({'ok': False, 'success': False, 'error': 'Radio not connected', 'message': 'Радио не подключено'})
            if node_utils:
                result = node_utils.request_node_info(node_id, timeout_sec=15)
                return self._json({'ok': result.get('success', False), 'success': result.get('success', False),
                                   'message': result.get('message', 'Node info refresh completed'), 'data': result.get('data')})
            else:
                if node_id in iface.nodes:
                    del iface.nodes[node_id]
                return self._json({'ok': True, 'success': True, 'message': 'Cache cleared', 'data': iface.nodes.get(node_id, {})})
        except Exception as e:
            return self._json({'ok': False, 'success': False, 'error': str(e), 'message': f'Ошибка: {str(e)}'})

    def _handle_node_neighbor_info(self):
        """Принудительно запросить NeighborInfo у выбранного узла."""
        if self._discovery_busy_response():
            return
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            node_id = str((body or {}).get('node_id', '')).strip()
            if not node_id:
                return self._json({'ok': False, 'error': 'node_id required'}, 400)
            if not node_id.startswith('!'):
                node_id = '!' + node_id
            try:
                int(node_id[1:], 16)
            except ValueError:
                return self._json({'ok': False, 'error': 'invalid node_id'}, 400)
            key = node_id.lower()
            now_mono = time.monotonic()
            with _neighbor_request_lock:
                last = _neighbor_request_times.get(key)
                if last is not None:
                    elapsed = now_mono - last
                    if elapsed < NEIGHBOR_INFO_COOLDOWN_SECONDS:
                        retry = max(1, int(NEIGHBOR_INFO_COOLDOWN_SECONDS - elapsed + 0.999))
                        return self._json({
                            'ok': False,
                            'error': f'Повторный запрос NeighborInfo возможен через {retry} с',
                            'retry_after': retry,
                        }, 429)
            with interface_lock:
                iface = iface_ref[0] if iface_ref else None
            if not iface or not getattr(iface, 'myInfo', None):
                return self._json({'ok': False, 'error': 'radio not ready'}, 503)
            if not node_utils or not hasattr(node_utils, 'send_neighbor_info_request'):
                return self._json({'ok': False, 'error': 'node_utils unavailable'}, 503)
            result = node_utils.send_neighbor_info_request(iface, node_id)
            if not result.get('success'):
                return self._json({
                    'ok': False,
                    'error': result.get('message') or result.get('error') or 'Не удалось отправить запрос',
                }, 503)
            with _neighbor_request_lock:
                _neighbor_request_times[key] = time.monotonic()
            print(f"[API] 📡 Запрошен NeighborInfo у {node_id} (packet_id={result.get('packet_id')})")
            return self._json({
                'ok': True,
                'node_id': node_id,
                'packet_id': result.get('packet_id'),
                'message': f'Запрос NeighborInfo отправлен узлу {node_id}',
            })
        except Exception as e:
            print(f"[API ERROR] node neighbor_info: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_node_shared_contact(self):
        """Передать локальной прошивке публичный ключ выбранного узла (как Android)."""
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            node_id = str((body or {}).get('node_id', '')).strip()
            if not node_id:
                return self._json({'ok': False, 'error': 'node_id required'}, 400)
            if not node_id.startswith('!'):
                node_id = '!' + node_id
            try:
                int(node_id[1:], 16)
            except ValueError:
                return self._json({'ok': False, 'error': 'invalid node_id'}, 400)
            with interface_lock:
                iface = iface_ref[0] if iface_ref else None
            if not iface or not getattr(iface, 'myInfo', None):
                return self._json({'ok': False, 'error': 'radio not ready'}, 503)
            if not node_utils or not hasattr(node_utils, 'send_shared_contact'):
                return self._json({'ok': False, 'error': 'node_utils unavailable'}, 503)
            result = node_utils.send_shared_contact(iface, node_id)
            if not result.get('success'):
                return self._json({
                    'ok': False,
                    'error': result.get('message') or result.get('error') or 'Не удалось отправить ключ',
                }, 400)
            print(f"[API] 🔑 Отправлен публичный ключ {node_id} на устройство (packet_id={result.get('packet_id')})")
            return self._json({
                'ok': True,
                'node_id': node_id,
                'packet_id': result.get('packet_id'),
                'message': result.get('message') or f'Публичный ключ {node_id} отправлен устройству',
            })
        except Exception as e:
            print(f"[API ERROR] node shared_contact: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_mark_read(self):
        length = int(self.headers.get('Content-Length', 0))
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        node_id = body.get('node_id', '')
        if not node_id:
            return self._json({'ok': False, 'error': 'no node_id'}, 400)
        current_time = datetime.now().isoformat(timespec='seconds')
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': True, 'had_unread': False})
        cursor = conn.cursor()
        try:
            if node_id == 'broadcast':
                cursor.execute("""
                    SELECT COUNT(*) FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL) AND outgoing = 0
                      AND ts > COALESCE((SELECT last_read_time FROM last_read WHERE node_id = 'broadcast'), '1970-01-01')
                """)
            elif node_id.startswith('channel_'):
                channel_idx = parse_channel_id(node_id)
                if channel_idx is None:
                    return self._json({'ok': True, 'had_unread': False})
                cursor.execute("""
                    SELECT COUNT(*) FROM messages WHERE channel = ? AND outgoing = 0
                      AND ts > COALESCE((SELECT last_read_time FROM last_read WHERE node_id = ?), '1970-01-01')
                """, (channel_idx, node_id))
            else:
                my_id = get_my_id()
                if not my_id:
                    row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
                    my_id = row[0] if row else 'me'
                cursor.execute("""
                    SELECT COUNT(*) FROM messages 
                    WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                      AND (channel = 0 OR channel IS NULL) AND outgoing = 0
                      AND ts > COALESCE((SELECT last_read_time FROM last_read WHERE node_id = ?), '1970-01-01')
                """, (node_id, my_id, my_id, node_id, node_id))
            has_unread = cursor.fetchone()[0] > 0
            if has_unread:
                cursor.execute("INSERT OR REPLACE INTO last_read (node_id, last_read_time) VALUES (?, ?)", (node_id, current_time))
                conn.commit()
                print(f"[{now()}] ✅ Marked as read: {node_id}")
                return self._json({'ok': True, 'had_unread': True})
            else:
                return self._json({'ok': True, 'had_unread': False})
        except Exception as e:
            print(f"[API ERROR] mark_read error: {e}")
            return self._json({'ok': True, 'had_unread': False})
    
    def _handle_display_state(self):
        if not display_module:
            return self._json({'ok': False, 'error': 'display module unavailable'}, 503)
        try:
            return self._json(display_module.get_state())
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_display_request(self):
        if not display_module:
            return self._json({'ok': False, 'error': 'display module unavailable'}, 503)
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
        if not iface:
            return self._json({'ok': False, 'error': 'radio offline'}, 503)
        try:
            ok = display_module.request_frame(iface)
            if not ok:
                return self._json({'ok': False, 'error': 'request failed'}, 503)
            return self._json({'ok': True})
        except Exception as e:
            print(f"[API ERROR] display request: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_display_mirror(self):
        if not display_module:
            return self._json({'ok': False, 'error': 'display module unavailable'}, 503)
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        enabled = bool(body.get('enabled'))
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
        if not iface:
            return self._json({'ok': False, 'error': 'radio offline'}, 503)
        try:
            ok = display_module.set_mirror_enabled(enabled, iface)
            return self._json({
                'ok': bool(ok),
                'enabled': display_module.is_mirroring(),
            })
        except Exception as e:
            print(f"[API ERROR] display mirror: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_display_input(self):
        if not display_module:
            return self._json({'ok': False, 'error': 'display module unavailable'}, 503)
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        # Кнопка переключения экранов работает только при активном зеркале.
        if not display_module.is_mirroring():
            return self._json({'ok': False, 'error': 'Сначала включите «Показать экран»'}, 409)
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
        if not iface:
            return self._json({'ok': False, 'error': 'radio offline'}, 503)
        try:
            # RIGHT (20) = короткое переключение экрана. SELECT (10) на части
            # устройств открывает меню (как долгое нажатие), поэтому не используем.
            event_code = body.get('event_code', 20)
            ok = display_module.send_input_event(
                event_code=event_code,
                kb_char=body.get('kb_char', 0),
                touch_x=body.get('touch_x', 0),
                touch_y=body.get('touch_y', 0),
                iface=iface,
            )
            if not ok:
                return self._json({'ok': False, 'error': 'input failed'}, 503)
            # После переключения экрана попросим свежий кадр.
            try:
                display_module.request_frame(iface, force=True)
            except Exception:
                pass
            return self._json({'ok': True})
        except Exception as e:
            print(f"[API ERROR] display input: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_updater_status(self):
        try:
            import updater
            return self._json(updater.status_payload())
        except Exception as e:
            print(f"[API ERROR] updater status: {e}")
            return self._json({'error': str(e), 'status': 'error'}, 500)

    def _handle_updater_action(self, action):
        try:
            import updater
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            if action == 'check':
                task = updater.start_check()
            elif action == 'update':
                task = updater.start_update(body.get('version'), bool(body.get('force')))
            elif action == 'rollback':
                task = updater.start_rollback()
            elif action == 'decline':
                version = updater.decline(body.get('version'))
                return self._json({'ok': True, 'declined_version': version,
                                   'status': updater.status_payload()})
            else:
                return self._json({'error': 'unknown updater action'}, 404)
            return self._json({'ok': True, 'task': task})
        except Exception as e:
            print(f"[API ERROR] updater action {action}: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_list(self):
        try:
            return self._json({
                'ok': True,
                'firmware': firmware_store.list_firmware(),
                'backups': firmware_store.list_backups(limit=10),
                'ota': firmware_store.get_ota_task(),
            })
        except Exception as e:
            print(f"[API ERROR] firmware list: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_backups(self):
        try:
            return self._json({
                'ok': True,
                'backups': firmware_store.list_backups(limit=50),
            })
        except Exception as e:
            print(f"[API ERROR] firmware backups: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_backup(self):
        try:
            with interface_lock:
                iface = iface_ref[0] if iface_ref else None
            entry = firmware_store.create_config_backup(iface, reason='manual')
            return self._json({'ok': True, 'backup': entry})
        except RuntimeError as e:
            return self._json({'ok': False, 'error': str(e)}, 409)
        except Exception as e:
            print(f"[API ERROR] firmware backup: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_backup_delete(self):
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            firmware_store.delete_backup(body.get('id'))
            return self._json({'ok': True})
        except ValueError as e:
            return self._json({'ok': False, 'error': str(e)}, 404)
        except Exception as e:
            print(f"[API ERROR] firmware backup delete: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_ota_status(self):
        try:
            return self._json({'ok': True, 'task': firmware_store.get_ota_task()})
        except Exception as e:
            print(f"[API ERROR] firmware ota status: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_upload(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            if length <= 0:
                return self._json({'ok': False, 'error': 'Пустой файл прошивки'}, 400)
            if length > firmware_store.MAX_FIRMWARE_SIZE:
                return self._json({'ok': False, 'error': 'Файл слишком большой'}, 413)
            data = self.rfile.read(length)
            params = parse_qs(urlparse(self.path).query)
            name = params.get('name', ['firmware.bin'])[0]
            version = params.get('version', [''])[0]
            entry = firmware_store.save_firmware(name, version, data)
            return self._json({'ok': True, 'firmware': entry})
        except ValueError as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        except Exception as e:
            print(f"[API ERROR] firmware upload: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_delete(self):
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            firmware_store.delete_firmware(body.get('id'))
            return self._json({'ok': True})
        except ValueError as e:
            return self._json({'ok': False, 'error': str(e)}, 404)
        except RuntimeError as e:
            return self._json({'ok': False, 'error': str(e)}, 409)
        except Exception as e:
            print(f"[API ERROR] firmware delete: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_firmware_ota(self):
        if self._discovery_busy_response():
            return
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            task = firmware_store.start_ota(body.get('id'), iface_ref, interface_lock)
            return self._json({'ok': True, 'task': task})
        except ValueError as e:
            return self._json({'ok': False, 'error': str(e)}, 404)
        except RuntimeError as e:
            return self._json({'ok': False, 'error': str(e)}, 409)
        except Exception as e:
            print(f"[API ERROR] firmware ota: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_chat_notifications_get(self):
        conn = get_db_connection()
        if not conn:
            return self._json({})
        try:
            ensure_extra_columns(conn)
            rows = conn.execute("SELECT chat_id, enabled FROM chat_notifications").fetchall()
            return self._json({row[0]: bool(row[1]) for row in rows})
        except Exception as e:
            print(f"[API ERROR] chat_notifications get: {e}")
            return self._json({})

    def _handle_chat_notifications_post(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        chat_id = str(body.get('chat_id', '')).strip()
        if not chat_id:
            return self._json({'ok': False, 'error': 'no chat_id'}, 400)
        enabled = 1 if body.get('enabled', True) else 0
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': False, 'error': 'no db'}, 503)
        try:
            ensure_extra_columns(conn)
            conn.execute(
                "INSERT OR REPLACE INTO chat_notifications (chat_id, enabled) VALUES (?, ?)",
                (chat_id, enabled),
            )
            conn.commit()
            return self._json({'ok': True, 'chat_id': chat_id, 'enabled': bool(enabled)})
        except Exception as e:
            print(f"[API ERROR] chat_notifications post: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_node_flag(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        node_id = str(body.get('node_id', '')).strip()
        flag = body.get('flag', '')
        if not node_id or flag not in ('favorite', 'ignored'):
            return self._json({'ok': False, 'error': 'invalid node_id or flag'}, 400)
        value = 1 if body.get('value', True) else 0
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': False, 'error': 'no db'}, 503)
        try:
            ensure_extra_columns(conn)
            conn.execute(f"UPDATE nodes SET {flag} = ? WHERE node_id = ?", (value, node_id))
            conn.commit()
            return self._json({'ok': True, 'node_id': node_id, 'flag': flag, 'value': bool(value)})
        except Exception as e:
            print(f"[API ERROR] node flag: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_packets_get(self):
        conn = get_db_connection()
        if not conn:
            return self._json({'packets': []})
        try:
            ensure_packet_columns(conn)
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            try:
                limit = parse_int_param(params, 'limit', 100, minimum=1, maximum=500)
                offset = parse_int_param(params, 'offset', 0, minimum=0)
            except ValueError:
                limit, offset = 100, 0
            direction = params.get('direction', ['all'])[0]
            portnum = params.get('portnum', [''])[0]
            node = params.get('node', [''])[0]
            search = params.get('search', [''])[0]
            my_id = get_my_id() or ''

            where, args = ['1=1'], []
            if direction in ('in', 'out'):
                if direction == 'out':
                    where.append("from_id = ?")
                    args.append(my_id)
                else:
                    where.append("(from_id IS NULL OR from_id != ?)")
                    args.append(my_id)
            if portnum:
                where.append("portnum = ?")
                args.append(portnum)
            if node:
                where.append("(from_id LIKE ? OR to_id LIKE ?)")
                args.extend([f'%{node}%', f'%{node}%'])
            if search:
                where.append("raw LIKE ?")
                args.append(f'%{search}%')

            sql = (
                "SELECT id, ts, from_id, to_id, portnum, hops_away, snr, rssi, raw, "
                "signature, ack_proof, pki_encrypted, relay_node "
                f"FROM packets WHERE {' AND '.join(where)} "
                "ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?"
            )
            args.extend([limit, offset])
            rows = conn.execute(sql, args).fetchall()

            packets = []
            for row in rows:
                try:
                    raw_obj = json.loads(row[8] or '{}')
                except (ValueError, TypeError):
                    raw_obj = {}
                decoded = raw_obj.get('decoded') or {}
                routing = decoded.get('routing') or {}
                signature = row[9] or ''
                if not signature:
                    signature = (decoded.get('xeddsaSignature')
                                 or decoded.get('xeddsa_signature') or '')
                ack_proof = row[10] or ''
                if not ack_proof:
                    ack_proof = routing.get('ackProof') or routing.get('ack_proof') or ''
                pki_encrypted = bool(row[11]) if row[11] is not None else False
                if not pki_encrypted:
                    pki_encrypted = bool(raw_obj.get('pkiEncrypted')
                                         or raw_obj.get('pki_encrypted'))
                packets.append({
                    'id': row[0],
                    'ts': row[1],
                    'from_id': row[2],
                    'to_id': row[3],
                    'portnum': row[4] or 'UNKNOWN',
                    'hops_away': row[5],
                    'snr': row[6],
                    'rssi': row[7],
                    'direction': 'out' if row[2] and row[2] == my_id else 'in',
                    'packetId': raw_obj.get('id'),
                    'payloadHex': decoded.get('payload', ''),
                    'signed': bool(signature),
                    'signature': signature,
                    'ack_proof': ack_proof,
                    'pki_encrypted': pki_encrypted,
                    'relay_node': row[12] if len(row) > 12 else None,
                    'decoded': decoded,
                    'raw': row[8] or '',
                })
            return self._json({'packets': packets, 'limit': limit, 'offset': offset})
        except Exception as e:
            print(f"[API ERROR] /api/packets: {e}")
            return self._json({'packets': [], 'error': str(e)})

    def _handle_packet_ports(self):
        conn = get_db_connection()
        if not conn:
            return self._json([])
        try:
            rows = conn.execute(
                "SELECT portnum, COUNT(*) FROM packets GROUP BY portnum ORDER BY COUNT(*) DESC"
            ).fetchall()
            return self._json([
                {'portnum': row[0] or 'UNKNOWN', 'count': row[1]} for row in rows
            ])
        except Exception as e:
            print(f"[API ERROR] /api/packets/ports: {e}")
            return self._json([])

    def _handle_validate_name(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'valid': False, 'error': 'invalid JSON body'}, 400)
            name = body.get('name', '')
            is_short = body.get('is_short', True)
            if not name:
                return self._json({'valid': False, 'error': 'Имя не может быть пустым'})
            name = name.strip()
            if not name:
                return self._json({'valid': False, 'error': 'Имя не может быть пустым'})
            max_bytes = 4 if is_short else 24
            encoded = name.encode('utf-8')
            if len(encoded) > max_bytes:
                suggested = encoded[:max_bytes].decode('utf-8', 'ignore')
                return self._json({
                    'valid': False,
                    'error': f'Имя слишком длинное (макс {max_bytes} байт UTF-8)',
                    'suggested': suggested
                })
            invalid_chars = '<>:"/\\|?*'
            for char in invalid_chars:
                if char in name:
                    return self._json({'valid': False, 'error': f'Имя содержит недопустимый символ: {char}'})
            return self._json({'valid': True, 'cleaned_name': name})
        except Exception as e:
            return self._json({'valid': False, 'error': str(e)}, 500)

    def _handle_send(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            if length > 10240:
                return self._json({'ok': False, 'error': 'Message too large'}, 413)
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            text = body.get('text', '').strip()
            dest = body.get('dest', '').strip()
            want_ack = body.get('want_ack', True)
            try:
                reply_id = int(body.get('reply_id')) if body.get('reply_id') else None
                hop_limit = int(body.get('hop_limit')) if body.get('hop_limit') is not None else None
                if hop_limit is not None and not (0 <= hop_limit <= 7):
                    hop_limit = None
            except (TypeError, ValueError):
                reply_id, hop_limit = None, None
            if not text:
                return self._json({'ok': False, 'error': 'empty'}, 400)
            if len(text.encode('utf-8')) > 200:
                return self._json({'ok': False, 'error': 'Text too long (max 200 bytes UTF-8)'}, 400)
            if send_text_with_ack_func:
                # Не держим HTTP слишком долго, но даём очереди шанс отправить.
                # 10с покрывает несколько сообщений при интервале 2с.
                # Если таймаут ожидания наступил, задача уже в очереди и будет
                # отправлена воркером; вернём queued=True без ложной ошибки.
                result = send_text_with_ack_func(
                    text, dest, want_ack=want_ack,
                    reply_id=reply_id, hop_limit=hop_limit,
                    _wait=True, _timeout=10.0
                )
                # enqueue() может вернуть queued+timeout, если сообщение ждало в
                # очереди дольше HTTP-таймаута. Задача остаётся в очереди и будет
                # отправлена воркером; не показываем ложную ошибку пользователю.
                if result.get('queued') and not result.get('packet_id'):
                    result = dict(result)
                    result['ok'] = True
                    result.setdefault('status', 'QUEUED')
                    result.setdefault('message', 'Сообщение поставлено в очередь отправки')
                    result.pop('error', None)
                return self._json(result)
            with interface_lock:
                iface = iface_ref[0]
            if not iface:
                return self._json({'ok': False, 'error': 'radio offline'}, 503)
            is_channel = dest.startswith('#')
            is_private = dest.startswith('!')
            BROADCAST_ADDR = 0xFFFFFFFF
            if is_channel:
                channel_num = int(dest[1:])
                try:
                    iface.sendText(text, destinationId=BROADCAST_ADDR, channelIndex=channel_num)
                except Exception:
                    try:
                        iface.sendData(text.encode('utf-8'), destinationId=BROADCAST_ADDR, channelIndex=channel_num)
                    except Exception:
                        iface.sendText(text)
            elif is_private:
                try:
                    iface.sendText(text, destinationId=dest)
                except Exception as e:
                    return self._json({'ok': False, 'error': f'Send to node failed: {str(e)}'}, 500)
            else:
                try:
                    iface.sendText(text)
                except Exception as e:
                    return self._json({'ok': False, 'error': f'Broadcast failed: {str(e)}'}, 500)
            ts = now()
            my_id = get_my_id() or ('!' + format(iface.myInfo.my_node_num, 'x') if iface.myInfo else 'me')
            conn = get_db_connection()
            if conn:
                cursor = conn.cursor()
                if is_channel:
                    channel_num = int(dest[1:])
                    cursor.execute("INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel,delivery_status) VALUES (?,?,?,?,?,?,?,?)",
                                   (ts, my_id, f"#{channel_num}", text, 1, 0, channel_num, 'SENT'))
                elif is_private:
                    cursor.execute("INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel,delivery_status) VALUES (?,?,?,?,?,?,?,?)",
                                   (ts, my_id, dest, text, 1, 0, 0, 'SENT'))
                else:
                    cursor.execute("INSERT INTO messages (ts,from_id,to_id,text,outgoing,hops_away,channel,delivery_status) VALUES (?,?,?,?,?,?,?,?)",
                                   (ts, my_id, 'broadcast', text, 1, 0, 0, 'SENT'))
                conn.commit()
            return self._json({'ok': True, 'status': 'SENT', 'warning': 'ACK tracking unavailable in fallback send path'})
        except Exception as e:
            print(f"[API ERROR] Send error: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_traceroute_send(self):
        length = int(self.headers.get('Content-Length', 0))
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        dest = body.get('dest', '').strip()
        if not dest:
            return self._json({'ok': False, 'error': 'no destination'}, 400)
        try:
            channel_index = int(body.get('channel', 0) or 0)
        except (TypeError, ValueError):
            channel_index = 0
        if not (0 <= channel_index <= 7):
            channel_index = 0
        with interface_lock:
            iface = iface_ref[0]
        if not iface:
            return self._json({'ok': False, 'error': 'radio offline'}, 503)
        try:
            if trace_module:
                result = trace_module.send_traceroute_request(iface, dest, channel_index=channel_index)
            else:
                clean_dest = dest.replace('!', '')
                node_num = int(clean_dest, 16)
                def send_async():
                    try:
                        iface.sendTraceRoute(node_num, 7, channel_index)
                    except Exception as e:
                        print(f"[API] Traceroute error: {e}")
                threading.Thread(target=send_async, daemon=True).start()
                result = True
            if not result:
                remaining = trace_module.traceroute_cooldown_remaining() if trace_module else 0
                retry_after = int(remaining) + (1 if remaining % 1 else 0)
                print(f"[API] Traceroute к {dest} отклонён: нужно подождать {retry_after} с")
                return self._json({'ok': False, 'error': 'rate_limited', 'retry_after': retry_after}, 429)
            ts = now()
            my_id = get_my_id() or ('!' + format(iface.myInfo.my_node_num, 'x') if iface.myInfo else 'me')
            conn = get_db_connection()
            if conn:
                cursor = conn.cursor()
                cursor.execute("INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success) VALUES (?, ?, ?, ?, ?, ?)",
                               (ts, my_id, dest, json.dumps([]), 0, 0))
                conn.commit()
            print(f"[{ts}] 🔍 Запрос traceroute к {dest}")
            return self._json({'ok': result, 'message': 'traceroute sent (async)'})
        except Exception as e:
            print("[API ERROR] Ошибка при отправке traceroute:", e)
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_clear_chat_by_dest(self):
        length = int(self.headers.get('Content-Length', 0))
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        dest = body.get('dest', 'broadcast')
        keep_days = body.get('keep_days', 0)
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': False, 'error': 'database not available'}, 503)
        try:
            cursor = conn.cursor()
            deleted_messages = 0
            reset_bot_needed = False
            if dest == 'broadcast':
                if keep_days > 0:
                    cursor.execute("DELETE FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL) AND (channel = 0 OR channel IS NULL) AND ts < ?", (retention_cutoff(keep_days),))
                else:
                    cursor.execute("DELETE FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL) AND (channel = 0 OR channel IS NULL)")
                deleted_messages = cursor.rowcount
                reset_bot_needed = True
                print(f"[{now()}] 🧹 Очистка Broadcast чата, удалено {deleted_messages} сообщений")
            elif dest.startswith('channel_'):
                channel_idx = parse_channel_id(dest)
                if channel_idx is None:
                    return self._json({'ok': False, 'error': 'invalid channel'}, 400)
                if keep_days > 0:
                    cursor.execute("DELETE FROM messages WHERE channel = ? AND ts < ?", (channel_idx, retention_cutoff(keep_days)))
                else:
                    cursor.execute("DELETE FROM messages WHERE channel = ?", (channel_idx,))
                deleted_messages = cursor.rowcount
                print(f"[{now()}] 🧹 Очистка канала #{channel_idx}, удалено {deleted_messages} сообщений")
            else:
                my_id = get_my_id()
                if not my_id:
                    row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
                    my_id = row[0] if row else 'me'
                if keep_days > 0:
                    cursor.execute("DELETE FROM messages WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)) AND (channel = 0 OR channel IS NULL) AND ts < ?",
                                   (dest, my_id, my_id, dest, retention_cutoff(keep_days)))
                else:
                    cursor.execute("DELETE FROM messages WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)) AND (channel = 0 OR channel IS NULL)",
                                   (dest, my_id, my_id, dest))
                deleted_messages = cursor.rowcount
                print(f"[{now()}] 🧹 Очистка личного чата с {dest}, удалено {deleted_messages} сообщений")
            conn.commit()
            if reset_bot_needed and bot_module:
                try:
                    bot_module.reset_bot_state("broadcast")
                except Exception as e:
                    print(f"[{now()}] ⚠️ Ошибка сброса состояния бота: {e}")
            if ws_module:
                try:
                    ws_module.notify_chat_cleared(dest, deleted_messages)
                except Exception:
                    pass
            return self._json({'ok': True, 'deleted_messages': deleted_messages, 'dest': dest, 'message': f'Очищено {deleted_messages} сообщений'})
        except Exception as e:
            print(f"[API ERROR] Clear chat error: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_clear_chat(self):
        length = int(self.headers.get('Content-Length', 0))
        body = read_json_body(self)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        keep_days = body.get('keep_days', 0)
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': False, 'error': 'database not available'}, 503)
        try:
            cursor = conn.cursor()
            if keep_days > 0:
                cursor.execute("DELETE FROM messages WHERE ts < ?", (retention_cutoff(keep_days),))
                messages_deleted = cursor.rowcount
                cursor.execute("DELETE FROM packets WHERE ts < ?", (retention_cutoff(keep_days),))
                packets_deleted = cursor.rowcount
            else:
                cursor.execute("DELETE FROM messages")
                messages_deleted = cursor.rowcount
                cursor.execute("DELETE FROM packets")
                packets_deleted = cursor.rowcount
            conn.commit()
            print(f"[{now()}] 🗑️ Полная очистка чата: удалено сообщений={messages_deleted}, пакетов={packets_deleted}")
            if bot_module:
                try:
                    bot_module.reset_bot_state("all")
                except Exception as e:
                    print(f"[{now()}] ⚠️ Ошибка сброса состояния бота: {e}")
            if ws_module:
                try:
                    ws_module.notify_chat_cleared('all', messages_deleted)
                except Exception:
                    pass
            return self._json({'ok': True, 'deleted_messages': messages_deleted, 'deleted_packets': packets_deleted, 'message': f'Очищено {messages_deleted} сообщений и {packets_deleted} пакетов'})
        except Exception as e:
            print(f"[API ERROR] Clear all chat error: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_clear_traceroutes(self):
        conn = get_db_connection()
        if not conn:
            return self._json({'ok': False, 'error': 'database not available'}, 503)
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM traceroutes")
            deleted = cursor.rowcount
            conn.commit()
            print(f"[{now()}] 🗑️ Данные traceroute очищены (удалено {deleted} записей)")
            return self._json({'ok': True, 'deleted': deleted})
        except Exception as e:
            print(f"[API ERROR] Clear traceroutes error: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_nodes_delete(self):
        """
        Удаление узлов с поддержкой асинхронного режима:
        - если выбраны все узлы устройства: --reset-nodedb (устройство перезагрузится)
        - до 3 узлов: синхронно (быстро)
        - более 3 узлов: асинхронно в фоне (чтобы избежать таймаута)
        - максимум 500 узлов за запрос
        """
        global _task_counter
        print("[API] ===== _handle_nodes_delete CALLED =====")
        if self._discovery_busy_response():
            return
        
        length = int(self.headers.get('Content-Length', 0))
        
        # Увеличиваем лимит для массовых операций
        if length > 50 * 1024 * 1024:  # 50 MB
            return self._json({'ok': False, 'error': 'Request too large (max 50MB)'}, 413)
        
        body = read_json_body(self)
        
        if body is None:
        
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        if body is None:
            return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
        node_ids = body.get('node_ids', [])
        remove_from_device = body.get('remove_from_device', True)
        clear_stats = bool(body.get('clear_stats', False))
        force_reset_nodedb = bool(body.get('force_reset_nodedb', False))
        preserve_favorites = bool(body.get('preserve_favorites', False))
        
        print(f"[API] node_ids count={len(node_ids)}, remove_from_device={remove_from_device}, clear_stats={clear_stats}, force_reset_nodedb={force_reset_nodedb}, preserve_favorites={preserve_favorites}")
        
        if not node_ids:
            return self._json({'ok': False, 'error': 'no node_ids'}, 400)
        
        # Проверка лимита
        if len(node_ids) > MAX_NODES_PER_DELETE:
            return self._json({'ok': False, 'error': f'Too many nodes to delete (max {MAX_NODES_PER_DELETE})'}, 400)
        
        # 0. Если выбраны все удалённые узлы устройства — сбрасываем NodeDB одним вызовом.
        # Кнопка «Удалить все ноды» передаёт force_reset_nodedb=True, чтобы
        # --reset-nodedb использовался всегда, даже если снимок узлов устройства
        # временно недоступен/не совпадает (например, во время перезагрузки ноды).
        device_ids, my_id = _get_device_node_snapshot()
        effective_node_ids = list(node_ids)
        preserved_favorite_ids = []
        preserved_favorite_rows = []
        if preserve_favorites:
            try:
                conn = get_db_connection()
                if conn:
                    ensure_extra_columns(conn)
                    placeholders = ','.join('?' * len(node_ids))
                    rows = conn.cursor().execute(
                        f"SELECT node_id FROM nodes WHERE favorite=1 AND node_id IN ({placeholders})",
                        tuple(node_ids),
                    ).fetchall()
                    preserved_favorite_ids = [row[0] for row in rows if row and row[0]]
            except Exception as fav_err:
                print(f"[API] ⚠️ Не удалось получить избранные узлы: {fav_err}")
            preserved_set = set(preserved_favorite_ids)
            effective_node_ids = [nid for nid in effective_node_ids if nid not in preserved_set]
            preserved_favorite_rows = _snapshot_node_rows(preserved_favorite_ids)
        # Кнопка «Удалить все ноды» всегда сбрасывает NodeDB одним вызовом,
        # в том числе когда избранные узлы сохраняются. Избранные остаются
        # только в локальной БД (на устройство ничего не отправляется).
        if remove_from_device and force_reset_nodedb:
            reset_node_db = True
            print(
                "[API] ♻️ Принудительный сброс NodeDB (--reset-nodedb) для удаления всех нод"
                + ("; избранные останутся в БД" if preserve_favorites else "")
            )
        elif remove_from_device and not preserve_favorites:
            reset_node_db = bool(_should_reset_nodedb(effective_node_ids, device_ids, my_id))
        else:
            reset_node_db = False
        local_node_kept = False

        if reset_node_db:
            if my_id and my_id in effective_node_ids:
                effective_node_ids = [nid for nid in effective_node_ids if nid != my_id]
                local_node_kept = True
            remote_count = len(set(device_ids) - ({my_id} if my_id else set()))
            print(f"[API] ♻️ Выбраны все удалённые узлы устройства ({remote_count}) — используем --reset-nodedb")

        # 1. Удаляем из локальной БД (всегда синхронно)
        db_result = _delete_nodes_from_db(effective_node_ids, clear_stats=clear_stats)
        
        if not db_result['success']:
            return self._json({'ok': False, 'error': db_result.get('error', 'DB deletion failed')}, 500)
        
        # 2. Удаляем с устройства (reset-nodedb / синхронно / асинхронно)
        device_removal_started = False
        task_id = None
        
        if remove_from_device and effective_node_ids:
            if reset_node_db:
                print(f"[API] ♻️ Сброс NodeDB устройства, в БД удалено {len(effective_node_ids)} узлов")
                with _device_removal_lock:
                    _task_counter += 1
                    task_id = f"async_{int(time.time())}_{_task_counter}"
                    _device_removal_tasks[task_id] = {
                        'status': 'running',
                        'node_ids': list(effective_node_ids),
                        'mode': 'reset_nodedb',
                        'reset_node_db': True,
                        'reboot_expected': True,
                        'preserve_favorites': preserve_favorites,
                        'preserved_favorites': len(preserved_favorite_ids),
                        'preserved_favorite_rows': preserved_favorite_rows,
                        'started_at': now(),
                        'results': {},
                        'progress': {
                            'total': len(effective_node_ids), 'completed': 0,
                            'success': 0, 'failed': 0
                        }
                    }
                _start_node_db_reset(
                    task_id, effective_node_ids,
                    preserved_favorite_rows=preserved_favorite_rows,
                )
                device_removal_started = True
                device_results = {}
            elif len(effective_node_ids) <= ASYNC_DELETE_THRESHOLD:
                # Синхронное удаление для малого количества узлов
                print(f"[API] Синхронное удаление {len(effective_node_ids)} узлов с устройства (порог: {ASYNC_DELETE_THRESHOLD})")
                device_results = _sync_remove_from_device(effective_node_ids)
                device_removal_started = True
            else:
                # Асинхронное удаление для большого количества узлов
                print(f"[API] Асинхронное удаление {len(effective_node_ids)} узлов с устройства (порог: {ASYNC_DELETE_THRESHOLD})")
                with _device_removal_lock:
                    _task_counter += 1
                    task_id = f"async_{int(time.time())}_{_task_counter}"
                    _device_removal_tasks[task_id] = {
                        'status': 'running',
                        'node_ids': list(effective_node_ids),
                        'started_at': now(),
                        'results': {},
                        'progress': {
                            'total': len(effective_node_ids), 'completed': 0,
                            'success': 0, 'failed': 0
                        }
                    }
                _start_async_removal(task_id, effective_node_ids)
                device_removal_started = True
                device_results = {}
        else:
            print(f"[API] Пропускаем удаление с устройства: remove_from_device={remove_from_device}")
            device_results = {}
        
        response = {
            'ok': True,
            'deleted_count': db_result['deleted_count'],
            'device_removal_started': device_removal_started,
            'reset_node_db': reset_node_db,
            'reboot_expected': reset_node_db,
            'local_node_kept': local_node_kept,
            'stats_cleared': clear_stats,
            'preserved_favorites': len(preserved_favorite_ids),
            'message': f'Удалено {db_result["deleted_count"]} узлов из БД.'
        }
        if preserved_favorite_ids:
            response['message'] += f' Сохранено избранных узлов: {len(preserved_favorite_ids)}.'
        
        if device_removal_started:
            if reset_node_db and task_id:
                response['async'] = True
                response['task_id'] = task_id
                response['message'] += (f' NodeDB устройства сбрасывается одним вызовом; '
                                        f'устройство перезагрузится (task_id={task_id}).')
                if preserve_favorites:
                    response['message'] += ' Избранные узлы останутся в локальной БД.'
            elif task_id:
                response['async'] = True
                response['task_id'] = task_id
                response['message'] += f' Удаление {len(effective_node_ids)} узлов с устройства запущено в фоне (task_id={task_id}). Статус: GET /api/device_removal/status?task_id={task_id}'
            else:
                response['sync'] = True
                response['device_results'] = device_results
                success_count = sum(1 for r in device_results.values() if r.get('success'))
                response['message'] += f' С устройства: {success_count} успешно, {len(device_results) - success_count} ошибок.'
        
        response['details'] = db_result.get('stats', {})
        
        return self._json(response)
    
    def _handle_remove_from_device(self):
        """Удаляет один узел с устройства через node_utils (CLI)"""
        print("[API] ===== _handle_remove_from_device CALLED =====")
        if self._discovery_busy_response():
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            node_id = body.get('node_id', '')
            if not node_id:
                return self._json({'success': False, 'error': 'node_id required'}, 400)
            
            print(f"[API] Вызов node_utils.remove_node_from_device для {node_id}")
            
            if node_utils and hasattr(node_utils, 'remove_node_from_device'):
                result = node_utils.remove_node_from_device(node_id, force_cli=True)
                print(f"[API] Результат: {result}")
                return self._json(result, 200)
            else:
                print(f"[API] ❌ node_utils не доступен или нет remove_node_from_device")
                return self._json({
                    'success': False,
                    'error': 'node_utils not available or missing remove_node_from_device',
                    'message': 'Модуль удаления узлов недоступен'
                }, 200)
        except Exception as e:
            print(f"[API ERROR] Remove from device error: {e}")
            import traceback
            traceback.print_exc()
            return self._json({'success': False, 'error': str(e)}, 500)
    
    def _handle_bot_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            enabled = body.get('enabled', True)
            return self._json(bot_module.toggle_bot(enabled))
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_bot_rule_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            rule_name = body.get('rule', '')
            enabled = body.get('enabled', True)
            if rule_name:
                return self._json(bot_module.toggle_rule(rule_name, enabled))
            return self._json({'ok': False, 'error': 'no rule name'}, 400)
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_bot_rule_target_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            rule_name = body.get('rule', '')
            target = body.get('target', '')
            enabled = body.get('enabled', True)
            if not rule_name or not target:
                return self._json({'ok': False, 'error': 'rule and target required'}, 400)
            return self._json(bot_module.set_rule_target(rule_name, target, enabled))
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_bot_broadcast_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            enabled = body.get('enabled', True)
            return self._json(bot_module.toggle_broadcast(enabled))
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_bot_channels_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            enabled = body.get('enabled', True)
            return self._json(bot_module.toggle_channels(enabled))
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_bot_private_toggle(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            enabled = body.get('enabled', True)
            return self._json(bot_module.toggle_private(enabled))
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)
    
    def _handle_bot_reset(self):
        if not bot_module:
            return self._json({'ok': False, 'error': 'bot not available'}, 503)
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            chat_type = body.get('chat_type', 'broadcast')
            chat_id = body.get('chat_id', None)
            if chat_type == 'all':
                result = bot_module.reset_bot_state('all')
            elif chat_type == 'broadcast':
                result = bot_module.reset_bot_state('broadcast')
            elif chat_type == 'channels':
                state = bot_module.load_bot_state()
                state['channels'] = {}
                bot_module.save_bot_state(state)
                result = {'ok': True}
            elif chat_type == 'private':
                state = bot_module.load_bot_state()
                state['private'] = {}
                bot_module.save_bot_state(state)
                result = {'ok': True}
            else:
                result = {'ok': False, 'error': 'unknown chat_type'}
            return self._json(result)
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)}, 500)

    # ==================== СКАНИРОВАНИЕ MESH ====================

    def _handle_discovery_presets(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        return self._json({'ok': True, 'presets': discovery_module.get_presets()})

    def _handle_discovery_status(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            return self._json(discovery_module.get_status())
        except Exception as e:
            print(f"[API ERROR] discovery status: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_results(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            params = parse_qs(urlparse(self.path).query)
            session_id = params.get('session_id', [None])[0]
            limit = params.get('limit', [100])[0]
            include_nodes = params.get('nodes', ['0'])[0] not in ('0', '', 'false', 'False')
            sid = int(session_id) if session_id not in (None, '') else None
            return self._json(
                discovery_module.get_results(session_id=sid, limit=limit, include_nodes=include_nodes)
            )
        except Exception as e:
            print(f"[API ERROR] discovery results: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_history(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            params = parse_qs(urlparse(self.path).query)
            limit = params.get('limit', [30])[0]
            return self._json(discovery_module.get_history(limit=limit))
        except Exception as e:
            print(f"[API ERROR] discovery history: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_beacons(self):
        """Получить принятые Mesh Beacon (вкладка «Маяк», только приём)."""
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            params = parse_qs(urlparse(self.path).query)
            limit = params.get('limit', [200])[0]
            return self._json(discovery_module.get_beacon_observations(limit=limit))
        except Exception as e:
            print(f"[API ERROR] discovery beacons: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_beacons_clear(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            return self._json(discovery_module.clear_beacon_observations())
        except Exception as e:
            print(f"[API ERROR] discovery beacons clear: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_start(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON body'}, 400)
            if not isinstance(body, dict):
                return self._json({'ok': False, 'error': 'invalid body'}, 400)
            presets = body.get('presets') or []
            dwell = body.get('dwell_seconds')
            if dwell is None:
                minutes = body.get('timer_minutes', 5)
                dwell = float(minutes) * 60.0
            timer_enabled = bool(body.get('timer_enabled', True))
            custom_channels = body.get('custom_channels') or []
            status = discovery_module.start_scan(
                presets, dwell, timer_enabled=timer_enabled,
                custom_channels=custom_channels,
            )
            return self._json(status)
        except ValueError as e:
            return self._json({'ok': False, 'error': str(e)}, 400)
        except RuntimeError as e:
            return self._json({'ok': False, 'error': str(e)}, 409)
        except Exception as e:
            print(f"[API ERROR] discovery start: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_stop(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            return self._json(discovery_module.stop_scan())
        except Exception as e:
            print(f"[API ERROR] discovery stop: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)

    def _handle_discovery_next(self):
        if discovery_module is None:
            return self._json({'ok': False, 'error': 'discovery module unavailable'}, 503)
        try:
            return self._json(discovery_module.next_preset())
        except RuntimeError as e:
            return self._json({'ok': False, 'error': str(e)}, 409)
        except Exception as e:
            print(f"[API ERROR] discovery next: {e}")
            return self._json({'ok': False, 'error': str(e)}, 500)


def get_device_removal_status(task_id: str = None) -> Dict[str, Any]:
    """Возвращает статус асинхронных задач удаления"""
    with _device_removal_lock:
        if task_id:
            task = _device_removal_tasks.get(task_id)
            if task:
                return {
                    'task_id': task_id,
                    'status': task.get('status', 'unknown'),
                    'started_at': task.get('started_at'),
                    'completed_at': task.get('completed_at'),
                    'node_ids': task.get('node_ids', []),
                    'results': task.get('results', {}),
                    'progress': task.get('progress', {})
                }
            return {'error': 'Task not found'}
        
        return {
            'tasks': [
                {
                    'task_id': tid,
                    'status': task.get('status', 'unknown'),
                    'started_at': task.get('started_at'),
                    'node_count': len(task.get('node_ids', [])),
                    'completed_at': task.get('completed_at'),
                    'progress': task.get('progress', {})
                }
                for tid, task in _device_removal_tasks.items()
            ],
            'active_tasks': sum(1 for t in _device_removal_tasks.values() if t.get('status') == 'running')
        }


def get_health_status():
    with interface_lock:
        iface_ok = iface_ref[0] is not None
    db_ok = False
    try:
        conn = get_db_connection()
        if conn:
            conn.cursor().execute("SELECT 1")
            db_ok = True
    except Exception:
        pass
    status = 'ok' if iface_ok and db_ok else 'degraded'
    ack_stats = {}
    if ack_nak_module:
        try:
            ack_stats = ack_nak_module.get_ack_stats()
        except Exception:
            pass
    return {
        'status': status, 'version': VERSION,
        'uptime': time.time() - getattr(get_health_status, 'start_time', time.time()),
        'interface': iface_ok, 'database': db_ok,
        'debug_packets': DEBUG_PACKETS, 'debug_outgoing': DEBUG_OUTGOING,
        'ack_stats': ack_stats, 'timestamp': now()
    }


def init_api(config, deps):
    global API_PORT, ENABLE_AUTH, API_KEY, DEBUG_PACKETS, DEBUG_OUTGOING, VERSION
    global db, db_lock, iface_ref, interface_lock, bot_module, trace_module, ws_module
    global get_name_func, get_my_id_func, get_db_func, node_utils
    global ack_nak_module, send_text_with_ack_func, TCP_HOST, TCP_PORT, running
    global display_module, discovery_module
    
    API_PORT = config.get('api_port', 8765)
    ENABLE_AUTH = config.get('enable_auth', False)
    API_KEY = config.get('api_key', None)
    DEBUG_PACKETS = config.get('debug_packets', False)
    DEBUG_OUTGOING = config.get('debug_outgoing', False)
    VERSION = config.get('version', '3.49')
    TCP_HOST = config.get('tcp_host', '192.168.88.27')
    TCP_PORT = int(config.get('tcp_port', 4403))
    
    db = deps.get('db')
    db_lock = deps.get('db_lock')
    iface_ref = deps.get('iface_ref')
    interface_lock = deps.get('interface_lock')
    bot_module = deps.get('bot')
    trace_module = deps.get('trace')
    ws_module = deps.get('websocket')
    get_name_func = deps.get('get_name')
    get_my_id_func = deps.get('get_my_id')
    get_db_func = deps.get('get_db')
    node_utils = deps.get('node_utils')
    ack_nak_module = deps.get('ack_nak')
    display_module = deps.get('display')
    discovery_module = deps.get('discovery')
    send_text_with_ack_func = deps.get('send_text_with_ack')
    
    get_health_status.start_time = time.time()
    
    print(f"🌐 API модуль инициализирован v2.13 (порт: {API_PORT})")
    print(f"   - node_utils доступен: {node_utils is not None}")
    if node_utils and hasattr(node_utils, 'remove_node_from_device'):
        print(f"   - remove_node_from_device: ДОСТУПЕН")
    else:
        print(f"   - remove_node_from_device: НЕ ДОСТУПЕН")
    print(f"   - Асинхронное удаление при >{ASYNC_DELETE_THRESHOLD} узлах")
    print(f"   - Максимум узлов за запрос: {MAX_NODES_PER_DELETE}")
    print(f"   - Добавлена колонка MQTT в список каналов")
    print(f"   - Каналы без PSK отображаются как DISABLED")
    print(f"   - Исправлено отображение модели и ID ноды в /myconfig")


def run_api():
    global running
    class GracefulHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True
        def serve_forever(self, poll_interval=0.5):
            while running:
                self.handle_request()
                if not running:
                    break
    server = GracefulHTTPServer(('0.0.0.0', API_PORT), ApiHandler)
    server.timeout = 1
    print(f"🌐 API сервер слушает на 0.0.0.0:{API_PORT}")
    try:
        while running:
            server.handle_request()
    except Exception as e:
        if running:
            print(f"API Server error: {e}")
    finally:
        server.server_close()
        print("🌐 API сервер остановлен")


def stop_api():
    global running
    running = False
    print("🌐 API сервер остановлен по запросу")


def is_running():
    return running


if __name__ == '__main__':
    print("=" * 50)
    print("🌐 API Module for Meshtastic Collector v2.13")
    print("=" * 50)
    print("Особенности:")
    print(f"  - До {ASYNC_DELETE_THRESHOLD} узлов: синхронное удаление (быстро)")
    print(f"  - Более {ASYNC_DELETE_THRESHOLD} узлов: асинхронное удаление в фоне")
    print(f"  - Максимум {MAX_NODES_PER_DELETE} узлов за запрос")
    print("  - Статус удаления: GET /api/device_removal/status?task_id=xxx")
    print("  - Добавлена колонка MQTT в список каналов")
    print("  - Каналы без PSK отображаются как DISABLED")
    print("  - Исправлено отображение модели и ID ноды в /myconfig")
    print("=" * 50)
