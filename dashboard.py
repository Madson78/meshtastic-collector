#!/usr/bin/env python3
"""
Meshtastic веб-дашборд с чатом, traceroute, ботом и каналами
HTML вынесен в отдельный файл static/index.html
Запуск: python3 mesh_dashboard.py
Открыть: http://<IP>:8080
Версия 2.5 - синхронизация состояния бота при удалении узлов и очистке чатов
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
import sqlite3
import json
import os
import threading
import time
from urllib.request import urlopen, Request
from urllib.error import URLError
from urllib.parse import urlparse, parse_qs
from datetime import datetime

DB_PATH = "mesh_data.db"
WEB_PORT = 8080
API_URL = "http://127.0.0.1:8765"
WS_URL = "ws://127.0.0.1:8766"
STATIC_DIR = "static"
BOT_STATE_FILE = "bot_state.json"

DEBUG = True

def debug_print(msg):
    if DEBUG:
        print(f"[DEBUG] {msg}")

def reset_bot_state_for_chat(chat_type, chat_id=None):
    """Сбрасывает состояние бота для конкретного чата"""
    try:
        if not os.path.exists(BOT_STATE_FILE):
            return False
        
        with open(BOT_STATE_FILE, 'r') as f:
            state = json.load(f)
        
        updated = False
        
        if chat_type == "broadcast":
            if state.get("broadcast_last_id", 0) != 0:
                state["broadcast_last_id"] = 0
                updated = True
                debug_print(f"Сброшено состояние Broadcast чата")
        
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
            with open(BOT_STATE_FILE, 'w') as f:
                json.dump(state, f, indent=2)
            debug_print(f"✅ Состояние бота обновлено для {chat_type}:{chat_id}")
        
        return updated
    except Exception as e:
        debug_print(f"Ошибка сброса состояния бота: {e}")
        return False

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    
    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)
    
    def _serve_static(self, path):
        filepath = os.path.join(STATIC_DIR, path)
        if os.path.exists(filepath) and os.path.isfile(filepath):
            self.send_response(200)
            if path.endswith('.css'):
                self.send_header('Content-Type', 'text/css')
            elif path.endswith('.html'):
                self.send_header('Content-Type', 'text/html')
            elif path.endswith('.js'):
                self.send_header('Content-Type', 'application/javascript')
            else:
                self.send_header('Content-Type', 'application/octet-stream')
            self.end_headers()
            with open(filepath, 'rb') as f:
                self.wfile.write(f.read())
            return True
        return False
    
    def _proxy_request(self, path, method='GET', data=None, content_type='application/json'):
        """Проксирует запрос к API коллектора"""
        try:
            url = f"{API_URL}{path}"
            req = Request(url, data=data, method=method)
            req.add_header('Content-Type', content_type)
            if self.headers.get('Authorization'):
                req.add_header('Authorization', self.headers.get('Authorization'))
            resp = urlopen(req, timeout=30)
            return resp.read()
        except Exception as e:
            debug_print(f"Proxy error for {path}: {e}")
            raise
    
    def do_GET(self):
        # --- СТАТИЧЕСКИЕ ФАЙЛЫ ---
        if self.path.startswith('/static/'):
            static_path = self.path[8:]
            if self._serve_static(static_path):
                return
        
        # --- ГЛАВНАЯ СТРАНИЦА ---
        if self.path == '/':
            if self._serve_static('index.html'):
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(b"<h1>Error: static/index.html not found</h1>")
            return
        
        # --- Health check (прокси к коллектору) ---
        if self.path == '/health':
            try:
                req = Request(f"{API_URL}/health")
                resp = urlopen(req, timeout=5)
                self._json(json.loads(resp.read()))
            except:
                self._json({'status': 'unhealthy', 'collector': 'offline'}, 503)
            return
        
        # --- API запросы к данным (из локальной БД) ---
        
        # Список узлов
        if self.path == '/api/nodes':
            try:
                conn = sqlite3.connect(DB_PATH)
                conn.row_factory = sqlite3.Row
                nodes_rows = conn.execute("""
                    SELECT node_id, long_name, short_name, hw_model, role, last_seen 
                    FROM nodes 
                    WHERE node_id IS NOT NULL AND node_id != ''
                    ORDER BY last_seen DESC
                """).fetchall()
                
                positions = {}
                try:
                    pos_rows = conn.execute("""
                        SELECT node_id, latitude, longitude 
                        FROM positions 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM positions)
                        ORDER BY ts DESC
                    """).fetchall()
                    for row in pos_rows:
                        if row['node_id'] not in positions:
                            positions[row['node_id']] = {'lat': row['latitude'], 'lon': row['longitude']}
                except:
                    pass
                
                telemetry = {}
                try:
                    tele_rows = conn.execute("""
                        SELECT node_id, battery_level, voltage 
                        FROM telemetry 
                        WHERE node_id IN (SELECT DISTINCT node_id FROM telemetry)
                        ORDER BY ts DESC
                    """).fetchall()
                    for row in tele_rows:
                        if row['node_id'] not in telemetry:
                            telemetry[row['node_id']] = {
                                'batteryLevel': row['battery_level'],
                                'voltage': row['voltage']
                            }
                except:
                    pass
                
                result = []
                for r in nodes_rows:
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
        
        # Непрочитанные сообщения (разделяем приватные каналы и личные чаты)
        if self.path == '/api/unread':
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            
            # Получаем ID нашей ноды
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            
            # Создаем таблицу если нет
            conn.execute("CREATE TABLE IF NOT EXISTS last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT)")
            
            result = {}
            
            # 1. ПРИВАТНЫЕ КАНАЛЫ (channel > 0) - групповые чаты с PSK
            channel_rows = conn.execute("""
                SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages 
                WHERE channel > 0 
                  AND outgoing = 0
                GROUP BY channel
            """).fetchall()
            
            for row in channel_rows:
                channel_id = f"channel_{row['channel']}"
                last_read = conn.execute(
                    "SELECT last_read_time FROM last_read WHERE node_id = ?", 
                    (channel_id,)
                ).fetchone()
                
                if last_read and last_read['last_read_time']:
                    cnt = conn.execute("""
                        SELECT COUNT(*) as cnt
                        FROM messages 
                        WHERE channel = ? AND outgoing = 0 AND ts > ?
                    """, (row['channel'], last_read['last_read_time'])).fetchone()
                    if cnt and cnt['cnt'] > 0:
                        result[channel_id] = cnt['cnt']
                else:
                    if row['cnt'] > 0:
                        result[channel_id] = row['cnt']
            
            # 2. ЛИЧНЫЕ ЧАТЫ (channel = 0, не broadcast) - переписка один на один
            private_rows = conn.execute("""
                SELECT 
                    CASE 
                        WHEN from_id = ? THEN to_id
                        ELSE from_id
                    END as contact_id,
                    COUNT(*) as cnt,
                    MAX(ts) as last_ts
                FROM messages 
                WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                  AND outgoing = 0
                  AND from_id != ?
                GROUP BY contact_id
            """, (my_id, my_id)).fetchall()
            
            for row in private_rows:
                contact_id = row['contact_id']
                if contact_id and contact_id not in ('broadcast', '^all', ''):
                    last_read = conn.execute(
                        "SELECT last_read_time FROM last_read WHERE node_id = ?", 
                        (contact_id,)
                    ).fetchone()
                    
                    if last_read and last_read['last_read_time']:
                        cnt = conn.execute("""
                            SELECT COUNT(*) as cnt
                            FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL)
                              AND outgoing = 0
                              AND ts > ?
                        """, (contact_id, my_id, my_id, contact_id, last_read['last_read_time'])).fetchone()
                        if cnt and cnt['cnt'] > 0:
                            result[contact_id] = cnt['cnt']
                    else:
                        if row['cnt'] > 0:
                            result[contact_id] = row['cnt']
            
            # 3. BROADCAST ЧАТ
            broadcast_last_read = conn.execute(
                "SELECT last_read_time FROM last_read WHERE node_id = 'broadcast'"
            ).fetchone()
            
            if broadcast_last_read and broadcast_last_read['last_read_time']:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                      AND ts > ?
                """, (broadcast_last_read['last_read_time'],)).fetchone()
                if cnt and cnt['cnt'] > 0:
                    result['broadcast'] = cnt['cnt']
            else:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                """).fetchone()
                if cnt and cnt['cnt'] > 0:
                    result['broadcast'] = cnt['cnt']
            
            conn.close()
            return self._json(result)
        
        # Время последних ЛИЧНЫХ сообщений
        if self.path == '/api/last_private_time':
            conn = sqlite3.connect(DB_PATH)
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            
            rows = conn.execute("""
                SELECT 
                    CASE 
                        WHEN from_id = ? THEN to_id
                        ELSE from_id
                    END as contact_id,
                    MAX(ts) as last_time
                FROM messages 
                WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                  AND from_id != ?
                GROUP BY contact_id
            """, (my_id, my_id)).fetchall()
            
            result = {}
            for row in rows:
                contact_id = row[0]
                if contact_id and contact_id not in ('broadcast', '^all', ''):
                    result[contact_id] = row[1]
            conn.close()
            return self._json(result)
        
        # Сообщения канала (приватного)
        if self.path.startswith('/api/messages/channel'):
            qs = parse_qs(urlparse(self.path).query)
            channel = qs.get('channel', [None])[0]
            lim = int(qs.get('limit', ['100'])[0])
            if channel is None:
                return self._json({'error': 'channel required'}, 400)
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away, channel
                FROM messages WHERE channel = ? ORDER BY ts DESC LIMIT ?
            """, (int(channel), lim)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        # Broadcast сообщения
        if self.path.startswith('/api/messages/broadcast'):
            qs = parse_qs(urlparse(self.path).query)
            lim = int(qs.get('limit', ['100'])[0])
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT id, ts, from_id, to_id, text, outgoing, hops_away
                FROM messages 
                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                ORDER BY ts DESC LIMIT ?
            """, (lim,)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        # Личные сообщения
        if self.path.startswith('/api/messages/private'):
            qs = parse_qs(urlparse(self.path).query)
            dest = qs.get('dest', [''])[0]
            lim = int(qs.get('limit', ['100'])[0])
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            if dest:
                rows = conn.execute("""
                    SELECT id, ts, from_id, to_id, text, outgoing, hops_away
                    FROM messages 
                    WHERE ((from_id=? AND to_id NOT IN ('broadcast', '^all', '')) 
                        OR (to_id=? AND to_id NOT IN ('broadcast', '^all', '')))
                      AND (channel = 0 OR channel IS NULL)
                    ORDER BY ts DESC LIMIT ?
                """, (dest, dest, lim)).fetchall()
            else:
                rows = conn.execute("""
                    SELECT id, ts, from_id, to_id, text, outgoing, hops_away
                    FROM messages 
                    WHERE to_id NOT IN ('broadcast', '^all', '')
                      AND (channel = 0 OR channel IS NULL)
                    ORDER BY ts DESC LIMIT ?
                """, (lim,)).fetchall()
            conn.close()
            return self._json([dict(r) for r in reversed(rows)])
        
        # Статистика
        if self.path == '/api/data':
            conn = sqlite3.connect(DB_PATH)
            try:
                nodes = conn.execute("SELECT COUNT(*) FROM nodes WHERE node_id IS NOT NULL").fetchone()[0]
                msgs = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            except:
                nodes = 0
                msgs = 0
            conn.close()
            return self._json({'stats': {'nodes': nodes, 'messages': msgs}})
        
        # Моя нода
        if self.path == '/api/me':
            conn = sqlite3.connect(DB_PATH)
            row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            conn.close()
            if row:
                return self._json({'id': row[0]})
            return self._json({'id': 'me'})
        
        # --- Прокси GET запросы к коллектору ---
        
        # Конфигурация бота
        if self.path == '/api/bot/config':
            try:
                data = self._proxy_request('/api/bot/config')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Bot config error: {e}")
                self._json({'enabled': True, 'rules': {}}, 200)
            return
        
        # Каналы
        if self.path == '/api/channels':
            try:
                data = self._proxy_request('/channels')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Channels error: {e}")
                self._json({'error': 'collector offline', 'channels': []}, 503)
            return
        
        # Обновление каналов
        if self.path == '/api/channels/refresh':
            try:
                data = self._proxy_request('/channels/refresh')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Channels refresh error: {e}")
                self._json({'error': 'collector offline'}, 503)
            return
        
        # LoRa конфиг
        if self.path == '/api/lora_config':
            try:
                data = self._proxy_request('/lora_config')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"LoRa config error: {e}")
                self._json({'error': 'collector offline'}, 503)
            return
        
        # Моя конфигурация
        if self.path == '/api/myconfig':
            try:
                data = self._proxy_request('/myconfig')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Config error: {e}")
                self._json({'error': 'collector offline'}, 503)
            return
        
        # Статистика сети
        if self.path.startswith('/api/network_stats'):
            try:
                data = self._proxy_request(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Network stats error: {e}")
                self._json([], 200)
            return
        
        # Traceroutes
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
                        except:
                            pass
                    if isinstance(route, list) and route:
                        item['route'] = {
                            'to': route,
                            'from': list(reversed(route)) if len(route) > 1 else route
                        }
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(traces).encode())
            except Exception as e:
                debug_print(f"Traceroutes error: {e}")
                self._json([], 200)
            return
        
        # Статус отладки
        if self.path == '/api/debug_status':
            try:
                data = self._proxy_request('/api/debug_status')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                debug_print(f"Debug status error: {e}")
                self._json({'debug_packets': False, 'debug_outgoing': False}, 200)
            return
        
        # Отладка непрочитанных
        if self.path == '/api/debug_unread':
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            
            last_reads = conn.execute("SELECT * FROM last_read").fetchall()
            
            channels = conn.execute("""
                SELECT channel, COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages WHERE channel > 0 AND outgoing = 0
                GROUP BY channel
            """).fetchall()
            
            private = conn.execute("""
                SELECT 
                    CASE 
                        WHEN from_id = ? THEN to_id
                        ELSE from_id
                    END as contact,
                    COUNT(*) as cnt,
                    MAX(ts) as last_ts
                FROM messages 
                WHERE (to_id NOT IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                  AND outgoing = 0
                  AND from_id != ?
                GROUP BY contact
            """, (my_id, my_id)).fetchall()
            
            broadcast = conn.execute("""
                SELECT COUNT(*) as cnt, MAX(ts) as last_ts
                FROM messages 
                WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                  AND (channel = 0 OR channel IS NULL)
                  AND outgoing = 0
            """).fetchone()
            
            conn.close()
            
            return self._json({
                'last_read': [dict(r) for r in last_reads],
                'channels': [dict(r) for r in channels],
                'private_chats': [dict(r) for r in private],
                'broadcast': dict(broadcast) if broadcast else None,
                'my_id': my_id
            })
        
        self.send_response(404)
        self.end_headers()
    
    def _check_unread_messages(self, conn, node_id):
        """Проверяет наличие непрочитанных сообщений для указанного чата"""
        if node_id == 'broadcast':
            last_read = conn.execute(
                "SELECT last_read_time FROM last_read WHERE node_id = ?", 
                ('broadcast',)
            ).fetchone()
            
            if last_read and last_read[0]:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                      AND ts > ?
                """, (last_read[0],)).fetchone()
                return cnt and cnt[0] > 0
            else:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                """).fetchone()
                return cnt and cnt[0] > 0
                
        elif node_id.startswith('channel_'):
            channel_idx = int(node_id.split('_')[1])
            last_read = conn.execute(
                "SELECT last_read_time FROM last_read WHERE node_id = ?", 
                (node_id,)
            ).fetchone()
            
            if last_read and last_read[0]:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE channel = ? 
                      AND outgoing = 0
                      AND ts > ?
                """, (channel_idx, last_read[0])).fetchone()
                return cnt and cnt[0] > 0
            else:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE channel = ? AND outgoing = 0
                """, (channel_idx,)).fetchone()
                return cnt and cnt[0] > 0
                
        else:
            # Личный чат
            my_id_row = conn.execute(
                "SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            
            last_read = conn.execute(
                "SELECT last_read_time FROM last_read WHERE node_id = ?", 
                (node_id,)
            ).fetchone()
            
            if last_read and last_read[0]:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                      AND ts > ?
                """, (node_id, my_id, my_id, node_id, last_read[0])).fetchone()
                return cnt and cnt[0] > 0
            else:
                cnt = conn.execute("""
                    SELECT COUNT(*) as cnt
                    FROM messages 
                    WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                      AND (channel = 0 OR channel IS NULL)
                      AND outgoing = 0
                """, (node_id, my_id, my_id, node_id)).fetchone()
                return cnt and cnt[0] > 0
    
    def _remove_node_from_bot_state(self, node_id):
        """Удаляет узел из состояния бота"""
        try:
            if not os.path.exists(BOT_STATE_FILE):
                return False
            
            with open(BOT_STATE_FILE, 'r') as f:
                state = json.load(f)
            
            updated = False
            
            # Удаляем из private чатов
            if "private" in state and node_id in state["private"]:
                del state["private"][node_id]
                updated = True
                debug_print(f"🗑️ Удален узел {node_id} из private чатов бота")
            
            if updated:
                with open(BOT_STATE_FILE, 'w') as f:
                    json.dump(state, f, indent=2)
                debug_print(f"✅ Состояние бота обновлено после удаления узла {node_id}")
            
            return updated
        except Exception as e:
            debug_print(f"Ошибка удаления узла из состояния бота: {e}")
            return False
    
    def do_POST(self):
        # --- ЛОКАЛЬНЫЕ POST ЗАПРОСЫ (обрабатываем сами) ---
        
        # Отметка прочитанных - ТОЛЬКО если есть непрочитанные сообщения
        if self.path == '/api/mark_read':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            node_id = body.get('node_id', '')
            
            if node_id:
                conn = sqlite3.connect(DB_PATH)
                current_time = datetime.now().isoformat(timespec='seconds')
                
                # Проверяем наличие непрочитанных сообщений
                has_unread = self._check_unread_messages(conn, node_id)
                
                # Обновляем время last_read ТОЛЬКО если есть непрочитанные
                if has_unread:
                    conn.execute("""
                        INSERT OR REPLACE INTO last_read (node_id, last_read_time) 
                        VALUES (?, ?)
                    """, (node_id, current_time))
                    conn.commit()
                    debug_print(f"✅ Marked as read: {node_id} at {current_time} (had {has_unread} unread)")
                    conn.close()
                    return self._json({'ok': True, 'had_unread': True})
                else:
                    debug_print(f"⏭️ Mark as read skipped for {node_id}: no unread messages")
                    conn.close()
                    return self._json({'ok': True, 'had_unread': False})
            else:
                return self._json({'ok': False, 'error': 'no node_id'}, 400)
        
        # Очистка traceroute (локальная)
        if self.path == '/api/clear_traceroutes':
            try:
                conn = sqlite3.connect(DB_PATH)
                conn.execute("DELETE FROM traceroutes")
                conn.commit()
                conn.close()
                print(f"[{datetime.now().isoformat(timespec='seconds')}] 🗑️ Данные traceroute очищены")
                self._json({'ok': True})
            except Exception as e:
                debug_print(f"Clear traceroutes error: {e}")
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        # --- ОЧИСТКА ЧАТА С СИНХРОНИЗАЦИЕЙ БОТА ---
        
        # Очистка чата по получателю
        if self.path == '/api/clear_chat_by_dest':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            dest = body.get('dest', 'broadcast')
            keep_days = body.get('keep_days', 0)
            
            try:
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                deleted_messages = 0
                chat_type = "broadcast"
                chat_id = None
                
                if dest == 'broadcast':
                    if keep_days > 0:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL)
                              AND ts < datetime('now', ?)
                        """, (f'-{keep_days} days',))
                    else:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                              AND (channel = 0 OR channel IS NULL)
                        """)
                    deleted_messages = cursor.rowcount
                    chat_type = "broadcast"
                    print(f"[{datetime.now().isoformat(timespec='seconds')}] 🧹 Очистка Broadcast чата, удалено {deleted_messages} сообщений")
                    
                elif dest.startswith('channel_'):
                    channel_idx = int(dest.split('_')[1])
                    if keep_days > 0:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE channel = ? AND ts < datetime('now', ?)
                        """, (channel_idx, f'-{keep_days} days'))
                    else:
                        cursor.execute("DELETE FROM messages WHERE channel = ?", (channel_idx,))
                    deleted_messages = cursor.rowcount
                    chat_type = "channel"
                    chat_id = channel_idx
                    print(f"[{datetime.now().isoformat(timespec='seconds')}] 🧹 Очистка канала #{channel_idx}, удалено {deleted_messages} сообщений")
                    
                else:
                    # Личный чат
                    my_id_row = cursor.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
                    my_id = my_id_row[0] if my_id_row else 'me'
                    
                    if keep_days > 0:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL)
                              AND ts < datetime('now', ?)
                        """, (dest, my_id, my_id, dest, f'-{keep_days} days'))
                    else:
                        cursor.execute("""
                            DELETE FROM messages 
                            WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
                              AND (channel = 0 OR channel IS NULL)
                        """, (dest, my_id, my_id, dest))
                    deleted_messages = cursor.rowcount
                    chat_type = "private"
                    chat_id = dest
                    print(f"[{datetime.now().isoformat(timespec='seconds')}] 🧹 Очистка личного чата с {dest}, удалено {deleted_messages} сообщений")
                
                conn.commit()
                conn.close()
                
                # Сбрасываем состояние бота если были удалены сообщения
                bot_state_reset = False
                if deleted_messages > 0:
                    bot_state_reset = reset_bot_state_for_chat(chat_type, chat_id)
                    if bot_state_reset:
                        print(f"[{datetime.now().isoformat(timespec='seconds')}] 🤖 Состояние бота сброшено для {chat_type}:{chat_id}")
                
                try:
                    ws_module.notify_chat_cleared(dest, deleted_messages)
                except:
                    pass
                
                return self._json({
                    'ok': True,
                    'deleted_messages': deleted_messages,
                    'dest': dest,
                    'bot_state_reset': bot_state_reset,
                    'message': f'Очищено {deleted_messages} сообщений'
                })
                
            except Exception as e:
                print(f"[ERROR] Clear chat error: {e}")
                import traceback
                traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 500)
        
        # Полная очистка всего чата
        if self.path == '/api/clear_chat':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length)) if length > 0 else b'{}'
            keep_days = body.get('keep_days', 0)
            
            try:
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                
                if keep_days > 0:
                    cursor.execute("""
                        DELETE FROM messages 
                        WHERE ts < datetime('now', ?)
                    """, (f'-{keep_days} days',))
                    messages_deleted = cursor.rowcount
                    
                    cursor.execute("""
                        DELETE FROM packets 
                        WHERE ts < datetime('now', ?)
                    """, (f'-{keep_days} days',))
                    packets_deleted = cursor.rowcount
                else:
                    cursor.execute("DELETE FROM messages")
                    messages_deleted = cursor.rowcount
                    
                    cursor.execute("DELETE FROM packets")
                    packets_deleted = cursor.rowcount
                
                conn.commit()
                conn.close()
                
                print(f"[{datetime.now().isoformat(timespec='seconds')}] 🗑️ Полная очистка чата: удалено сообщений={messages_deleted}, пакетов={packets_deleted}")
                
                # При полной очистке сбрасываем состояние бота для всех чатов
                bot_state_reset = False
                if messages_deleted > 0:
                    bot_state_reset = reset_bot_state_for_chat("all")
                    if bot_state_reset:
                        print(f"[{datetime.now().isoformat(timespec='seconds')}] 🤖 Состояние бота полностью сброшено")
                
                try:
                    ws_module.notify_chat_cleared('all', messages_deleted)
                except:
                    pass
                
                return self._json({
                    'ok': True,
                    'deleted_messages': messages_deleted,
                    'deleted_packets': packets_deleted,
                    'bot_state_reset': bot_state_reset,
                    'message': f'Очищено {messages_deleted} сообщений и {packets_deleted} пакетов'
                })
                
            except Exception as e:
                print(f"[ERROR] Clear all chat error: {e}")
                return self._json({'ok': False, 'error': str(e)}, 500)
        
        # --- УДАЛЕНИЕ УЗЛОВ С СИНХРОНИЗАЦИЕЙ БОТА ---
        
        # Удаление узлов
        if self.path == '/api/nodes/delete':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            node_ids = body.get('node_ids', [])
            
            if not node_ids:
                return self._json({'ok': False, 'error': 'no node_ids'}, 400)
            
            try:
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                
                # Для каждого удаляемого узла удаляем из состояния бота
                bot_state_updated = False
                for node_id in node_ids:
                    if self._remove_node_from_bot_state(node_id):
                        bot_state_updated = True
                
                placeholders = ','.join('?' * len(node_ids))
                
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
                
                # Очищаем last_read для broadcast если удаляем все сообщения
                if messages_deleted > 0:
                    # Проверяем, остались ли сообщения в broadcast
                    broadcast_count = cursor.execute("""
                        SELECT COUNT(*) FROM messages 
                        WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL)
                          AND (channel = 0 OR channel IS NULL)
                    """).fetchone()[0]
                    
                    if broadcast_count == 0:
                        cursor.execute("DELETE FROM last_read WHERE node_id = 'broadcast'")
                        debug_print("Очищен broadcast из last_read (нет сообщений)")
                
                cursor.execute(f"DELETE FROM nodes WHERE node_id IN ({placeholders})", node_ids)
                nodes_deleted = cursor.rowcount
                
                conn.commit()
                conn.close()
                
                for node_id in node_ids:
                    try:
                        ws_module.notify_node_deleted(node_id)
                    except:
                        pass
                
                print(f"[{datetime.now().isoformat(timespec='seconds')}] 🗑️ Удалены узлы: {node_ids}")
                return self._json({
                    'ok': True,
                    'deleted_count': nodes_deleted,
                    'bot_state_updated': bot_state_updated,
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
                import traceback
                traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 500)
        
        # --- ПРОКСИ POST ЗАПРОСОВ БОТА К КОЛЛЕКТОРУ ---
        
        if self.path == '/api/bot/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/toggle', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        if self.path == '/api/bot/rule/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/rule/toggle', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot rule toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        if self.path == '/api/bot/broadcast/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/broadcast/toggle', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot broadcast toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        if self.path == '/api/bot/channels/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/channels/toggle', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot channels toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        if self.path == '/api/bot/private/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/private/toggle', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot private toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        if self.path == '/api/bot/reset':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/api/bot/reset', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Bot reset error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return

        # --- ПРОКСИ ОСТАЛЬНЫХ POST ЗАПРОСОВ К КОЛЛЕКТОРУ ---
        
        # Отправка сообщения
        if self.path == '/send':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/send', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Send error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        # Traceroute
        if self.path == '/traceroute':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                resp_data = self._proxy_request('/traceroute', method='POST', data=body)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                debug_print(f"Traceroute error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        self.send_response(404)
        self.end_headers()

if __name__ == '__main__':
    # Импортируем вебсокет модуль
    import websocket as ws_module
    
    print("=" * 50)
    print("🌐 Meshtastic Dashboard with Bot & Private Channels v2.5")
    print("=" * 50)
    print(f"📡 Коллектор API: {API_URL}")
    print(f"🗄️  Локальная БД: {DB_PATH}")
    print(f"🌍 Дашборд: http://0.0.0.0:{WEB_PORT}")
    print(f"🔌 WebSocket: {WS_URL}")
    print("=" * 50)
    print("📁 Статические файлы из папки: static/")
    print("   - index.html (главная страница)")
    print("   - style.css (стили)")
    print("   - app.js (клиентский код)")
    print("=" * 50)
    print("🤖 Управление ботом проксируется на коллектор")
    print("📊 Traceroute поддерживает новый формат (to/from/snr)")
    print("🗑️ Очистка чата синхронизирует состояние бота")
    print("✅ ИСПРАВЛЕНО: разделены приватные каналы и личные чаты")
    print("✅ ОПТИМИЗИРОВАНО: отметка прочитанных только при новых сообщениях")
    print("✅ СИНХРОНИЗАЦИЯ: удаление узлов и очистка чата обновляют bot_state.json")
    print("=" * 50)
    
    if not os.path.exists(STATIC_DIR):
        os.makedirs(STATIC_DIR)
        print(f"✅ Создана папка {STATIC_DIR}/")
    
    print(f"\n🚀 Запуск дашборда на http://0.0.0.0:{WEB_PORT}")
    HTTPServer(('0.0.0.0', WEB_PORT), Handler).serve_forever()
