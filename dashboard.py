#!/usr/bin/env python3
"""
Meshtastic веб-дашборд с чатом, traceroute, ботом и каналами
Версия 3.0 - поддержка массового удаления узлов с разбивкой на части
"""

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import sqlite3
import json
import os
import threading
import time
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError
from urllib.parse import urlparse, parse_qs, unquote
from datetime import datetime, timedelta
from bot_state_lock import bot_state_lock, atomic_write_json
import logutil
import app_config
import project_log

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = app_config.get_db_path()
WEB_PORT = 8080
API_URL = "http://127.0.0.1:8765"
WS_URL = "ws://127.0.0.1:8766"
STATIC_DIR = os.path.join(BASE_DIR, "static")
BOT_STATE_FILE = os.path.join(BASE_DIR, "bot_state.json")
MAP_TILE_CACHE_DIR = os.path.join(BASE_DIR, "map_tiles")
MAP_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
MAP_TILE_USER_AGENT = "Mesh3-Meshtastic-Dashboard/1.0 (local node map)"
_map_tile_lock = threading.Lock()

DEBUG = True

# Размер чанка для массового удаления
DELETE_CHUNK_SIZE = 100
MAX_QUERY_LIMIT = 500

_request_connections = threading.local()


def db_connect():
    """Соединение, автоматически закрываемое в конце запроса."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    if not hasattr(_request_connections, 'conns'):
        _request_connections.conns = []
    _request_connections.conns.append(conn)
    return conn


def parse_query_limit(qs, default=100):
    try:
        value = int(qs.get('limit', [str(default)])[0])
    except (ValueError, TypeError, IndexError):
        return default
    if value <= 0:
        return default
    return min(value, MAX_QUERY_LIMIT)


def resolve_static_path(path):
    """Преобразовать URL-путь в файл внутри STATIC_DIR или вернуть None.

    Защита от path traversal: путь нормализуется (включая %2e%2e и ведущий
    '/'), после чего проверяется, что результат остаётся внутри static/.
    """
    if not path or '\x00' in path:
        return None
    path = unquote(path.split('?', 1)[0].split('#', 1)[0]).lstrip('/')
    root = os.path.realpath(STATIC_DIR)
    filepath = os.path.realpath(os.path.join(root, path))
    if filepath != root and not filepath.startswith(root + os.sep):
        return None
    return filepath


def parse_map_tile_path(path):
    """Разобрать /api/map/tile/{z}/{x}/{y}.png -> (z, x, y) или None."""
    prefix = '/api/map/tile/'
    if not path or not path.startswith(prefix):
        return None
    tail = path[len(prefix):].split('?', 1)[0].split('#', 1)[0]
    if tail.endswith('.png'):
        tail = tail[:-4]
    parts = tail.split('/')
    if len(parts) != 3:
        return None
    try:
        z, x, y = (int(p, 10) for p in parts)
    except (TypeError, ValueError):
        return None
    if not (0 <= z <= 19):
        return None
    n = 1 << z
    if not (0 <= x < n and 0 <= y < n):
        return None
    return z, x, y


def resolve_map_tile_path(z, x, y):
    """Путь кэша плитки; z/x/y уже провалидированы."""
    return os.path.join(MAP_TILE_CACHE_DIR, str(int(z)), str(int(x)), f"{int(y)}.png")


def fetch_map_tile(z, x, y):
    """Вернуть PNG плитки из кэша или скачать с OSM (с кэшированием)."""
    n = 1 << int(z)
    if not (0 <= int(z) <= 19 and 0 <= int(x) < n and 0 <= int(y) < n):
        raise ValueError('invalid tile coordinates')
    path = resolve_map_tile_path(z, x, y)
    if os.path.isfile(path):
        try:
            with open(path, 'rb') as f:
                data = f.read()
            if data.startswith(b'\x89PNG\r\n\x1a\n'):
                return data
        except OSError:
            pass
    url = MAP_TILE_URL.format(z=z, x=x, y=y)
    req = Request(url, headers={
        'User-Agent': MAP_TILE_USER_AGENT,
        'Accept': 'image/png,image/*;q=0.8',
    })
    with urlopen(req, timeout=12) as resp:
        data = resp.read(1024 * 1024 + 1)
    if not data or len(data) > 1024 * 1024:
        raise RuntimeError('invalid tile size')
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise RuntimeError('tile is not PNG')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with _map_tile_lock:
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
    return data


def read_json_body(handler):
    try:
        length = int(handler.headers.get('Content-Length', 0))
        raw = handler.rfile.read(length) if length > 0 else b'{}'
        data = json.loads(raw or b'{}')
        if not isinstance(data, dict):
            return None
        return data
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        debug_print(f"Invalid JSON body: {e}")
        return None


def ensure_db_tables():
    conn = db_connect()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT)")
        conn.commit()
    finally:
        conn.close()


def debug_print(msg):
    if DEBUG:
        print(f"[DEBUG] {msg}")

def reset_bot_state_for_chat(chat_type, chat_id=None):
    try:
        if not os.path.exists(BOT_STATE_FILE):
            return False

        with bot_state_lock(BOT_STATE_FILE):
            with open(BOT_STATE_FILE, 'r') as f:
                state = json.load(f)

            updated = False

            if chat_type == "all":
                state["broadcast_last_id"] = 0
                state["channels"] = {}
                state["private"] = {}
                updated = True
                debug_print("Сброшено состояние бота целиком")

            elif chat_type == "broadcast":
                if state.get("broadcast_last_id", 0) != 0:
                    state["broadcast_last_id"] = 0
                    updated = True
                    debug_print("Сброшено состояние Broadcast чата")

            elif chat_type == "channel" and chat_id is not None:
                channel_key = str(chat_id)
                if channel_key in state.get("channels", {}):
                    del state["channels"][channel_key]
                    updated = True
                    debug_print(f"Сброшено состояние канала #{chat_id}")

            elif chat_type == "private" and chat_id is not None:
                if chat_id in state.get("private", {}):
                    del state["private"][chat_id]
                    updated = True
                    debug_print(f"Сброшено состояние личного чата с {chat_id}")

            if updated:
                atomic_write_json(BOT_STATE_FILE, state)
                debug_print(f"✅ Состояние бота обновлено для {chat_type}:{chat_id}")

            return updated
    except Exception as e:
        debug_print(f"Ошибка сброса состояния бота: {e}")
        return False

def format_psk_for_display(has_psk, psk_preview):
    if not has_psk:
        return "🔓 Открытый"
    if psk_preview:
        if psk_preview.startswith('🔒') or psk_preview.startswith('🔓'):
            return psk_preview
        return f"🔒 {psk_preview}"
    return "🔒 Зашифрованный"

class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        logutil.log_access(self, code, size)

    def log_message(self, fmt, *args):
        logutil.log_event('http', message=fmt % args)

    def finish(self):
        conns = getattr(_request_connections, 'conns', [])
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass
        _request_connections.conns = []
        super().finish()

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        try:
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
    
    def _serve_static(self, path):
        filepath = resolve_static_path(path)
        if filepath and os.path.isfile(filepath):
            self.send_response(200)
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
            if filepath.endswith('.css'):
                self.send_header('Content-Type', 'text/css')
            elif filepath.endswith('.html'):
                self.send_header('Content-Type', 'text/html')
            elif filepath.endswith('.js'):
                self.send_header('Content-Type', 'application/javascript')
            else:
                self.send_header('Content-Type', 'application/octet-stream')
            self.end_headers()
            with open(filepath, 'rb') as f:
                self.wfile.write(f.read())
            return True
        return False
    
    def _proxy_request(self, path, method='GET', data=None, content_type='application/json', timeout=30):
        try:
            url = f"{API_URL}{path}"
            req = Request(url, data=data, method=method)
            req.add_header('Content-Type', content_type)
            if self.headers.get('Authorization'):
                req.add_header('Authorization', self.headers.get('Authorization'))
            resp = urlopen(req, timeout=timeout)
            return resp.read()
        except Exception as e:
            debug_print(f"Proxy error for {path}: {e}")
            raise
    
    def _proxy_get_passthrough(self, path, timeout=10, offline_error=None):
        """Прокси GET с передачей HTTP-ошибок коллектора как есть."""
        try:
            raw = self._proxy_request(path, timeout=timeout)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(raw)
        except HTTPError as e:
            raw = e.read()
            self.send_response(e.code)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            payload = offline_error if offline_error is not None else {'error': 'collector offline'}
            self._json(payload, 503)

    def _proxy_json(self, path, method='GET', timeout=10):
        try:
            length = int(self.headers.get('Content-Length', 0))
            data = self.rfile.read(length) if method == 'POST' and length > 0 else None
            raw = self._proxy_request(path, method=method, data=data, timeout=timeout)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            if path.startswith('/api/display/') or path.startswith('/api/discovery/'):
                self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(raw)
        except HTTPError as e:
            raw = e.read()
            self.send_response(e.code)
            self.send_header('Content-Type', 'application/json')
            if path.startswith('/api/display/') or path.startswith('/api/discovery/'):
                self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(raw)
        except Exception as e:
            self._json({'ok': False, 'error': str(e)}, 502)

    def _handle_map_tile(self):
        parsed = parse_map_tile_path(self.path)
        if not parsed:
            return self._json({'ok': False, 'error': 'invalid tile coordinates'}, 400)
        z, x, y = parsed
        try:
            data = fetch_map_tile(z, x, y)
        except Exception as e:
            debug_print(f"Map tile error {z}/{x}/{y}: {e}")
            return self._json({'ok': False, 'error': 'tile unavailable'}, 502)
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Cache-Control', 'public, max-age=86400')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith('/api/map/tile/'):
            return self._handle_map_tile()

        if self.path.startswith('/static/'):
            static_path = self.path[8:]
            if self._serve_static(static_path):
                return
        
        if self.path == '/':
            if self._serve_static('index.html'):
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(b"<h1>Error: static/index.html not found</h1>")
            return
        
        if self.path == '/health':
            try:
                req = Request(f"{API_URL}/health")
                resp = urlopen(req, timeout=5)
                self._json(json.loads(resp.read()))
            except Exception:
                self._json({'status': 'unhealthy', 'collector': 'offline'}, 503)
            return
        
        # API запросы к локальной БД
        if self.path == '/api/nodes':
            # Авторитетные данные — у коллектора: он пишет в ту же БД
            try:
                raw = self._proxy_request('/nodes', timeout=10)
                if raw:
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(raw)
                    return
            except Exception:
                pass
            try:
                conn = db_connect()
                conn.row_factory = sqlite3.Row
                nodes_rows = conn.execute("""
                    SELECT node_id, long_name, short_name, hw_model, role, last_seen 
                    FROM nodes WHERE node_id IS NOT NULL AND node_id != ''
                    ORDER BY last_seen DESC
                """).fetchall()
                
                positions = {}
                try:
                    pos_rows = conn.execute("""
                        SELECT node_id, latitude, longitude FROM positions 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM positions) ORDER BY ts DESC
                    """).fetchall()
                    for row in pos_rows:
                        if row['node_id'] not in positions:
                            positions[row['node_id']] = {'lat': row['latitude'], 'lon': row['longitude']}
                except Exception:
                    pass
                
                telemetry = {}
                try:
                    tele_rows = conn.execute("""
                        SELECT node_id, battery_level, voltage FROM telemetry 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM telemetry) ORDER BY ts DESC
                    """).fetchall()
                    for row in tele_rows:
                        if row['node_id'] not in telemetry:
                            telemetry[row['node_id']] = {'batteryLevel': row['battery_level'], 'voltage': row['voltage']}
                except Exception:
                    pass
                
                result = []
                for r in nodes_rows:
                    if app_config.is_ignored_service_node(r['node_id']):
                        continue
                    node_data = {
                        'id': r['node_id'],
                        'longName': r['long_name'] or r['node_id'],
                        'shortName': r['short_name'] or r['node_id'][-4:],
                        'hwModel': r['hw_model'] or '—',
                        'role': r['role'] or 'CLIENT',
                        'lastSeen': r['last_seen']
                    }
                    if r['node_id'] in positions:
                        node_data['latitude'] = positions[r['node_id']]['lat']
                        node_data['longitude'] = positions[r['node_id']]['lon']
                    if r['node_id'] in telemetry:
                        node_data['batteryLevel'] = telemetry[r['node_id']]['batteryLevel']
                        node_data['voltage'] = telemetry[r['node_id']]['voltage']
                    result.append(node_data)
                conn.close()
                return self._json(result)
            except Exception as e:
                debug_print(f"Error in /api/nodes: {e}")
                return self._json([])
        
        if self.path == '/api/unread':
            conn = db_connect()
            conn.row_factory = sqlite3.Row
            
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            
            conn.execute("CREATE TABLE IF NOT EXISTS last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT)")
            result = {}
            
            channel_rows = conn.execute("""
                SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE channel > 0 AND outgoing = 0 GROUP BY channel
            """).fetchall()
            
            for row in channel_rows:
                channel_id = f"channel_{row['channel']}"
                last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (channel_id,)).fetchone()
                if last_read and last_read['last_read_time']:
                    cnt = conn.execute("""
                        SELECT COUNT(*) as cnt FROM messages WHERE channel = ? AND outgoing = 0 AND ts > ?
                    """, (row['channel'], last_read['last_read_time'])).fetchone()
                    if cnt and cnt['cnt'] > 0:
                        result[channel_id] = cnt['cnt']
                else:
                    if row['cnt'] > 0:
                        result[channel_id] = row['cnt']
            
            private_rows = conn.execute("""
                SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact_id,
                       COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND from_id != ?
                GROUP BY contact_id
            """, (my_id, my_id)).fetchall()
            
            for row in private_rows:
                contact_id = row['contact_id']
                if contact_id and contact_id not in ('broadcast', '^all', ''):
                    last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (contact_id,)).fetchone()
                    if last_read and last_read['last_read_time']:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
                        """, (contact_id, my_id, my_id, contact_id, last_read['last_read_time'])).fetchone()
                        if cnt and cnt['cnt'] > 0:
                            result[contact_id] = cnt['cnt']
                    else:
                        if row['cnt'] > 0:
                            result[contact_id] = row['cnt']
            
            broadcast_last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = 'broadcast'").fetchone()
            if broadcast_last_read and broadcast_last_read['last_read_time']:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
                """, (broadcast_last_read['last_read_time'],)).fetchone()
                if cnt and cnt['cnt'] > 0:
                    result['broadcast'] = cnt['cnt']
            else:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL) AND outgoing = 0
                """).fetchone()
                if cnt and cnt['cnt'] > 0:
                    result['broadcast'] = cnt['cnt']
            
            conn.close()
            return self._json(result)
        
        if self.path == '/api/last_private_time':
            conn = db_connect()
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            rows = conn.execute("""
                SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact_id, MAX(ts) as last_time
                FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND from_id != ? GROUP BY contact_id
            """, (my_id, my_id)).fetchall()
            result = {row[0]: row[1] for row in rows if row[0] and row[0] not in ('broadcast', '^all', '')}
            conn.close()
            return self._json(result)
        
        if self.path.startswith('/api/messages/channel'):
            qs = parse_qs(urlparse(self.path).query)
            channel = qs.get('channel', [None])[0]
            lim = parse_query_limit(qs)
            if channel is None:
                return self._json({'error': 'channel required'}, 400)
            conn = db_connect()
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away, channel, packet_id, reply_id,
                       delivery_status, error_reason
                FROM messages WHERE channel = ? ORDER BY ts DESC LIMIT ?
            """, (int(channel), lim)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        if self.path.startswith('/api/messages/broadcast'):
            qs = parse_qs(urlparse(self.path).query)
            lim = parse_query_limit(qs)
            conn = db_connect()
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                       delivery_status, error_reason
                FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
            """, (lim,)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        if self.path.startswith('/api/messages/private'):
            qs = parse_qs(urlparse(self.path).query)
            dest = qs.get('dest', [''])[0]
            lim = parse_query_limit(qs)
            conn = db_connect()
            conn.row_factory = sqlite3.Row
            my_id_row = conn.execute(
                "SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            my_id = my_id_row[0] if my_id_row else None
            if dest:
                rows = conn.execute("""
                    SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                           delivery_status, error_reason
                    FROM messages WHERE ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?))
                      AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
                """, (my_id, dest, dest, my_id, lim)).fetchall()
            else:
                rows = conn.execute("""
                    SELECT id, ts, from_id, to_id, text, outgoing, hops_away, packet_id, reply_id,
                           delivery_status, error_reason
                    FROM messages WHERE (from_id=? OR to_id=?)
                      AND to_id NOT IN ('broadcast', '^all', '')
                      AND (channel = 0 OR channel IS NULL) ORDER BY ts DESC LIMIT ?
                """, (my_id, my_id, lim)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        if self.path == '/api/data':
            conn = db_connect()
            try:
                nodes = conn.execute("SELECT COUNT(*) FROM nodes WHERE node_id IS NOT NULL").fetchone()[0]
                msgs = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            except Exception:
                nodes = 0
                msgs = 0
            conn.close()
            return self._json({'stats': {'nodes': nodes, 'messages': msgs}})
        
        if self.path == '/api/me':
            conn = db_connect()
            row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            conn.close()
            if row:
                return self._json({'id': row[0]})
            return self._json({'id': 'me'})
        
        # Прокси GET запросы к коллектору
        if self.path == '/api/bot/config':
            try:
                data = self._proxy_request('/api/bot/config')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'enabled': True, 'rules': {}}, 200)
            return
        
        if self.path == '/api/channels':
            try:
                data = self._proxy_request('/channels')
                channels_data = json.loads(data)
                if 'channels' in channels_data:
                    for ch in channels_data['channels']:
                        if 'psk_preview' in ch:
                            ch['psk_display'] = format_psk_for_display(ch.get('has_psk', False), ch.get('psk_preview', ''))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(channels_data).encode())
            except Exception as e:
                self._json({'error': 'collector offline', 'channels': []}, 503)
            return
        
        if self.path == '/api/channels/refresh':
            try:
                data = self._proxy_request('/channels/refresh')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'error': 'collector offline'}, 503)
            return
        
        if self.path == '/api/lora_config':
            return self._proxy_get_passthrough('/lora_config', timeout=10)

        if self.path == '/api/device_config':
            return self._proxy_get_passthrough('/device_config', timeout=10)
        
        if self.path == '/api/myconfig':
            return self._proxy_get_passthrough('/myconfig', timeout=10)
        
        if self.path.startswith('/api/network_stats'):
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json([], 200)
            return
        
        if self.path.startswith('/api/local_stats'):
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'source': 'packets', 'totals': {}, 'series': []}, 200)
            return
        
        if self.path == '/traceroutes' or self.path.startswith('/traceroutes?'):
            try:
                data = self._proxy_request(self.path)
                traces = json.loads(data)
                for item in traces:
                    route = item.get('route')
                    if isinstance(route, str):
                        try:
                            route = json.loads(route)
                            item['route'] = route
                        except Exception:
                            pass
                    if isinstance(route, list) and route:
                        item['route'] = {'to': route, 'from': list(reversed(route)) if len(route) > 1 else route}
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(traces).encode())
            except Exception as e:
                self._json([], 200)
            return
        
        if self.path == '/api/debug_status':
            try:
                data = self._proxy_request('/api/debug_status')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'debug_packets': False, 'debug_outgoing': False}, 200)
            return
        
        if self.path == '/api/debug_unread':
            conn = db_connect()
            conn.row_factory = sqlite3.Row
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            last_reads = conn.execute("SELECT * FROM last_read").fetchall()
            channels = conn.execute("""
                SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE channel > 0 AND outgoing = 0 GROUP BY channel
            """).fetchall()
            private = conn.execute("""
                SELECT CASE WHEN from_id = ? THEN to_id ELSE from_id END as contact,
                       COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND from_id != ? GROUP BY contact
            """, (my_id, my_id)).fetchall()
            broadcast = conn.execute("""
                SELECT COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL) AND outgoing = 0
            """).fetchone()
            conn.close()
            return self._json({
                'last_read': [dict(r) for r in last_reads],
                'channels': [dict(r) for r in channels],
                'private_chats': [dict(r) for r in private],
                'broadcast': dict(broadcast) if broadcast else None,
                'my_id': my_id
            })
        
        if self.path.startswith('/api/telemetry_history'):
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json([], 200)
            return
        
        if self.path == '/api/nodes_with_changes':
            try:
                data = self._proxy_request('/api/nodes_with_changes')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json([], 200)
            return
        
        if self.path == '/api/node_name_changes':
            try:
                data = self._proxy_request('/api/node_name_changes')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json([], 200)
            return
        
        if self.path == '/api/message_status':
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({}, 200)
            return
        
        if self.path == '/api/validate_name':
            try:
                data = self._proxy_request(self.path, method='GET')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'valid': False, 'error': 'collector offline'}, 503)
            return
        
        if self.path.startswith('/api/device_removal/status'):
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json({'tasks': [], 'active_tasks': 0}, 200)
            return

        if (self.path.startswith('/api/chat_notifications')
                or self.path.startswith('/api/packets')
                or self.path.startswith('/api/updater')
                or self.path.startswith('/api/firmware')
                or self.path.startswith('/api/display/')
                or self.path.startswith('/api/discovery/')):
            return self._proxy_json(self.path)

        self.send_response(404)
        self.end_headers()
    
    def do_POST(self):
        if self.path == '/api/mark_read':
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON'}, 400)
            node_id = body.get('node_id', '')
            if node_id:
                conn = db_connect()
                current_time = datetime.now().isoformat(timespec='seconds')
                # Проверяем наличие непрочитанных сообщений
                if node_id == 'broadcast':
                    last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", ('broadcast',)).fetchone()
                    if last_read and last_read[0]:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
                        """, (last_read[0],)).fetchone()
                        has_unread = cnt and cnt[0] > 0
                    else:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL) AND outgoing = 0
                        """).fetchone()
                        has_unread = cnt and cnt[0] > 0
                elif node_id.startswith('channel_'):
                    channel_idx = int(node_id.split('_')[1])
                    last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (node_id,)).fetchone()
                    if last_read and last_read[0]:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages WHERE channel = ? AND outgoing = 0 AND ts > ?
                        """, (channel_idx, last_read[0])).fetchone()
                        has_unread = cnt and cnt[0] > 0
                    else:
                        cnt = conn.execute("SELECT COUNT(*) as cnt FROM messages WHERE channel = ? AND outgoing = 0", (channel_idx,)).fetchone()
                        has_unread = cnt and cnt[0] > 0
                else:
                    my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
                    my_id = my_id_row[0] if my_id_row else 'me'
                    last_read = conn.execute("SELECT last_read_time FROM last_read WHERE node_id = ?", (node_id,)).fetchone()
                    if last_read and last_read[0]:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL) AND outgoing = 0 AND ts > ?
                        """, (node_id, my_id, my_id, node_id, last_read[0])).fetchone()
                        has_unread = cnt and cnt[0] > 0
                    else:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL) AND outgoing = 0
                        """, (node_id, my_id, my_id, node_id)).fetchone()
                        has_unread = cnt and cnt[0] > 0
                
                if has_unread:
                    conn.execute("INSERT OR REPLACE INTO last_read (node_id, last_read_time) VALUES (?, ?)", (node_id, current_time))
                    conn.commit()
                    conn.close()
                    return self._json({'ok': True, 'had_unread': True})
                else:
                    conn.close()
                    return self._json({'ok': True, 'had_unread': False})
            else:
                return self._json({'ok': False, 'error': 'no node_id'}, 400)
        
        if self.path == '/api/clear_traceroutes':
            try:
                conn = db_connect()
                conn.execute("DELETE FROM traceroutes")
                conn.commit()
                conn.close()
                self._json({'ok': True})
            except Exception as e:
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        if self.path == '/api/clear_chat_by_dest':
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON'}, 400)
            dest = body.get('dest', 'broadcast')
            keep_days = body.get('keep_days', 0)
            try:
                conn = db_connect()
                cursor = conn.cursor()
                deleted_messages = 0
                chat_type = "broadcast"
                chat_id = None
                cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat(timespec='seconds') if keep_days > 0 else None
                if dest == 'broadcast':
                    if keep_days > 0:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL) AND ts < ?
                        """, (cutoff,))
                    else:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL)
                        """)
                    deleted_messages = cursor.rowcount
                    chat_type = "broadcast"
                elif dest.startswith('channel_'):
                    channel_idx = int(dest.split('_')[1])
                    if keep_days > 0:
                        cursor.execute("DELETE FROM messages WHERE channel = ? AND ts < ?", (channel_idx, cutoff))
                    else:
                        cursor.execute("DELETE FROM messages WHERE channel = ?", (channel_idx,))
                    deleted_messages = cursor.rowcount
                    chat_type = "channel"
                    chat_id = channel_idx
                else:
                    my_id_row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
                    my_id = my_id_row[0] if my_id_row else 'me'
                    if keep_days > 0:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL) AND ts < ?
                        """, (dest, my_id, my_id, dest, cutoff))
                    else:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL)
                        """, (dest, my_id, my_id, dest))
                    deleted_messages = cursor.rowcount
                    chat_type = "private"
                    chat_id = dest
                conn.commit()
                conn.close()
                if deleted_messages > 0:
                    reset_bot_state_for_chat(chat_type, chat_id)
                try:
                    import websocket as ws_module
                    ws_module.notify_chat_cleared(dest, deleted_messages)
                except Exception:
                    pass
                return self._json({'ok': True, 'deleted_messages': deleted_messages, 'dest': dest, 'message': f'Очищено {deleted_messages} сообщений'})
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 500)
        
        if self.path == '/api/clear_chat':
            length = int(self.headers.get('Content-Length', 0))
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON'}, 400)
            keep_days = body.get('keep_days', 0)
            try:
                cutoff_all = (datetime.now() - timedelta(days=keep_days)).isoformat(timespec='seconds') if keep_days > 0 else None
                conn = db_connect()
                cursor = conn.cursor()
                if keep_days > 0:
                    cursor.execute("DELETE FROM messages WHERE ts < ?", (cutoff_all,))
                    messages_deleted = cursor.rowcount
                    cursor.execute("DELETE FROM packets WHERE ts < ?", (cutoff_all,))
                    packets_deleted = cursor.rowcount
                else:
                    cursor.execute("DELETE FROM messages")
                    messages_deleted = cursor.rowcount
                    cursor.execute("DELETE FROM packets")
                    packets_deleted = cursor.rowcount
                conn.commit()
                conn.close()
                if messages_deleted > 0:
                    reset_bot_state_for_chat("all")
                try:
                    import websocket as ws_module
                    ws_module.notify_chat_cleared('all', messages_deleted)
                except Exception:
                    pass
                return self._json({'ok': True, 'deleted_messages': messages_deleted, 'deleted_packets': packets_deleted, 'message': f'Очищено {messages_deleted} сообщений и {packets_deleted} пакетов'})
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 500)
        
        # Удаление узлов - с поддержкой массового удаления (разбивка на части)
        if self.path == '/api/nodes/delete':
            length = int(self.headers.get('Content-Length', 0))
            
            if length > 10 * 1024 * 1024:  # 10 MB
                self._json({'ok': False, 'error': 'Request too large'}, 400)
                return
            
            body = read_json_body(self)
            if body is None:
                return self._json({'ok': False, 'error': 'invalid JSON'}, 400)
            node_ids = body.get('node_ids', [])
            remove_from_device = body.get('remove_from_device', True)
            clear_stats = bool(body.get('clear_stats', False))
            force_reset_nodedb = bool(body.get('force_reset_nodedb', False))
            preserve_favorites = bool(body.get('preserve_favorites', False))
            
            print(f"[DASH] 🗑️ Удаление {len(node_ids)} узлов, remove_from_device={remove_from_device}, clear_stats={clear_stats}, force_reset_nodedb={force_reset_nodedb}, preserve_favorites={preserve_favorites}")
            
            if not node_ids:
                self._json({'ok': False, 'error': 'no node_ids'}, 400)
                return
            
            try:
                # Разбиваем на части для массового удаления
                all_results = []
                total_deleted = 0
                total_parts = (len(node_ids) + DELETE_CHUNK_SIZE - 1) // DELETE_CHUNK_SIZE
                
                for i in range(0, len(node_ids), DELETE_CHUNK_SIZE):
                    chunk = node_ids[i:i + DELETE_CHUNK_SIZE]
                    part_num = i // DELETE_CHUNK_SIZE + 1
                    print(f"[DASH] Отправка части {part_num}/{total_parts} ({len(chunk)} узлов)")
                    
                    req = Request(f"{API_URL}/api/nodes/delete", 
                                 data=json.dumps({
                                     'node_ids': chunk,
                                     'remove_from_device': remove_from_device,
                                     'clear_stats': clear_stats,
                                     'force_reset_nodedb': force_reset_nodedb,
                                     'preserve_favorites': preserve_favorites,
                                 }).encode(),
                                 method='POST')
                    req.add_header('Content-Type', 'application/json')
                    
                    if self.headers.get('Authorization'):
                        req.add_header('Authorization', self.headers.get('Authorization'))
                    
                    # Увеличенный таймаут для больших частей
                    timeout = 120 if len(chunk) > 50 else 60
                    resp = urlopen(req, timeout=timeout)
                    resp_data = json.loads(resp.read())
                    
                    all_results.append(resp_data)
                    total_deleted += resp_data.get('deleted_count', 0)
                    
                    # Небольшая пауза между частями
                    if part_num < total_parts:
                        time.sleep(1)
                
                # Объединяем результаты
                failed_parts = [i + 1 for i, r in enumerate(all_results) if not r.get('ok', False)]
                final_result = {
                    'ok': not failed_parts,
                    'failed_parts': failed_parts,
                    'deleted_count': total_deleted,
                    'parts': total_parts,
                    'async': any(r.get('async', False) for r in all_results),
                    'sync': any(r.get('sync', False) for r in all_results),
                    'device_removal_started': any(r.get('device_removal_started', False) for r in all_results),
                    'reset_node_db': any(r.get('reset_node_db', False) for r in all_results),
                    'reboot_expected': any(r.get('reboot_expected', False) for r in all_results),
                    'local_node_kept': any(r.get('local_node_kept', False) for r in all_results),
                    'stats_cleared': any(r.get('stats_cleared', False) for r in all_results),
                    'preserved_favorites': sum(int(r.get('preserved_favorites') or 0) for r in all_results),
                    'message': f'Удалено {total_deleted} узлов из БД. ' + 
                               ('Удаление с устройства запущено в фоне.' if remove_from_device else '')
                }
                
                # Суммируем детальную статистику удаления из всех частей.
                merged_details = {}
                for r in all_results:
                    for key, value in (r.get('details') or {}).items():
                        if isinstance(value, (int, float)):
                            merged_details[key] = merged_details.get(key, 0) + value
                if merged_details:
                    final_result['details'] = merged_details
                
                # Если есть асинхронные задачи, собираем task_id
                task_ids = [r.get('task_id') for r in all_results if r.get('task_id')]
                if task_ids:
                    final_result['task_id'] = task_ids[0]
                    final_result['task_ids'] = task_ids
                    final_result['message'] += f' Task IDs: {", ".join(task_ids)}. Статус: /api/device_removal/status?task_id=...'
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(final_result).encode())
                
            except URLError as e:
                print(f"[DASH] ❌ Ошибка связи с коллектором: {e}")
                self._json({'ok': False, 'error': 'collector offline', 'message': 'Коллектор временно недоступен'}, 200)
            except Exception as e:
                print(f"[DASH] ❌ Ошибка: {e}")
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        if self.path == '/api/validate_name':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/validate_name', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                self._json({'valid': False, 'error': 'collector offline'}, 503)
            return
        
        if self.path == '/api/nodes/remove_from_device':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/nodes/remove_from_device', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except URLError as e:
                self._json({'success': False, 'error': 'collector offline', 'message': 'Коллектор временно недоступен'}, 200)
            except Exception as e:
                self._json({'success': False, 'error': str(e)}, 500)
            return
        
        if self.path == '/api/nodes/refresh':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/nodes/refresh', method='POST', data=body)
                try:
                    result = json.loads(resp_data)
                except Exception:
                    result = {'ok': False, 'success': False, 'error': 'Invalid response', 'message': 'Неверный ответ от коллектора'}
                self._json(result, 200)
            except URLError as e:
                self._json({'ok': False, 'success': False, 'error': 'collector offline', 'message': 'Коллектор временно недоступен'}, 200)
            except Exception as e:
                self._json({'ok': False, 'success': False, 'error': str(e), 'message': f'Ошибка: {str(e)}'}, 200)
            return
        
        # Прокси остальных POST запросов
        proxy_endpoints = ['/api/bot/toggle', '/api/bot/rule/toggle', '/api/bot/rule/target',
                          '/api/bot/broadcast/toggle', '/api/bot/channels/toggle',
                          '/api/bot/private/toggle', '/api/bot/reset',
                          '/send', '/traceroute']
        
        for endpoint in proxy_endpoints:
            if self.path == endpoint:
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length)
                try:
                    resp_data = self._proxy_request(endpoint, method='POST', data=body)
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(resp_data)
                except Exception as e:
                    err = str(e)
                    if 'timed out' in err.lower():
                        self._json({'ok': False, 'error': 'collector timeout', 'message': 'Коллектор не ответил вовремя. Сообщение могло быть поставлено в очередь — проверьте статус доставки.'}, 504)
                    else:
                        self._json({'ok': False, 'error': 'collector offline', 'message': 'Коллектор временно недоступен'}, 503)
                return

        if self.path.startswith('/api/firmware/upload'):
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length > 0 else b''
            try:
                raw = self._proxy_request(
                    self.path, method='POST', data=body,
                    content_type=self.headers.get('Content-Type', 'application/octet-stream'),
                    timeout=120,
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(raw)
            except Exception as e:
                self._json({'ok': False, 'error': f'collector offline: {e}'}, 503)
            return
        if self.path == '/api/lora_config':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length > 0 else b''
            try:
                resp_data = self._proxy_request(
                    '/lora_config', method='POST', data=body,
                    content_type=self.headers.get('Content-Type', 'application/json'),
                    timeout=30,
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except HTTPError as e:
                raw = e.read()
                self.send_response(e.code)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(raw)
            except Exception as e:
                self._json({'ok': False, 'error': f'collector offline: {e}'}, 503)
            return
        if self.path == '/api/device_config':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length > 0 else b''
            try:
                resp_data = self._proxy_request(
                    '/device_config', method='POST', data=body,
                    content_type=self.headers.get('Content-Type', 'application/json'),
                    timeout=30,
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except HTTPError as e:
                raw = e.read()
                self.send_response(e.code)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(raw)
            except Exception as e:
                self._json({'ok': False, 'error': f'collector offline: {e}'}, 503)
            return

        if self.path.startswith('/api/firmware/backup'):
            return self._proxy_json(self.path, method='POST', timeout=90)

        if (self.path in ('/api/chat_notifications', '/api/nodes/flag', '/api/nodes/neighbor_info',
                          '/api/device/reboot')
                or self.path.startswith('/api/updater/')
                or self.path.startswith('/api/firmware/')
                or self.path.startswith('/api/display/')
                or self.path.startswith('/api/discovery/')):
            return self._proxy_json(self.path, method='POST', timeout=30)

        self.send_response(404)
        self.end_headers()

if __name__ == '__main__':
    import websocket as ws_module

    project_log.install_stdout_capture()
    project_log.cleanup()
    
    print("=" * 60)
    print("🌐 Meshtastic Dashboard with Bot & Private Channels v3.0")
    print("=" * 60)
    print(f"📡 Коллектор API: {API_URL}")
    print(f"🗄️  Локальная БД: {DB_PATH}")
    print(f"🌍 Дашборд: http://0.0.0.0:{WEB_PORT}")
    print(f"🔌 WebSocket: {WS_URL}")
    print("=" * 60)
    print("📁 Статические файлы из папки: static/")
    print("=" * 60)
    print(f"🗑️ Массовое удаление: разбивка на части по {DELETE_CHUNK_SIZE} узлов")
    print("📊 Traceroute поддерживает новый формат (to/from/snr)")
    print("✅ ИСПРАВЛЕНО: удаление большого количества узлов (HTTP 400 Bad Request)")
    print("=" * 60)
    
    if not os.path.exists(STATIC_DIR):
        os.makedirs(STATIC_DIR)
        print(f"✅ Создана папка {STATIC_DIR}/")
    
    ensure_db_tables()
    
    print(f"\n🚀 Запуск дашборда на http://0.0.0.0:{WEB_PORT}")
    ThreadingHTTPServer(('0.0.0.0', WEB_PORT), Handler).serve_forever()
