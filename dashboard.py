#!/usr/bin/env python3
"""
Meshtastic веб-дашборд с чатом, traceroute, ботом и каналами
HTML вынесен в отдельный файл static/index.html
Запуск: python3 mesh_dashboard.py
Открыть: http://<IP>:8080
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

DEBUG = True

def debug_print(msg):
    if DEBUG:
        print(f"[DEBUG] {msg}")

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    
    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode()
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
    
    def _proxy_request(self, path, method='GET', data=None):
        """Проксирует запрос к API коллектора"""
        try:
            url = f"{API_URL}{path}"
            req = Request(url, data=data, method=method)
            req.add_header('Content-Type', 'application/json')
            resp = urlopen(req, timeout=10)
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
        
        # Непрочитанные сообщения
        if self.path == '/api/unread':
            conn = sqlite3.connect(DB_PATH)
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            conn.execute("CREATE TABLE IF NOT EXISTS last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT)")
            rows = conn.execute("""
                SELECT m.from_id, COUNT(*) as cnt
                FROM messages m
                LEFT JOIN last_read lr ON m.from_id = lr.node_id
                WHERE m.to_id NOT IN ('broadcast', '^all', '')
                  AND m.from_id != ?
                  AND (lr.last_read_time IS NULL OR m.ts > lr.last_read_time)
                GROUP BY m.from_id
            """, (my_id,)).fetchall()
            result = {row[0]: row[1] for row in rows}
            channel_rows = conn.execute("""
                SELECT 'channel_' || CAST(channel AS TEXT) as channel_id, COUNT(*) as cnt
                FROM messages 
                WHERE channel > 0 AND outgoing = 0
                GROUP BY channel
            """).fetchall()
            for row in channel_rows:
                result[row[0]] = row[1]
            broadcast_row = conn.execute("""
                SELECT COUNT(*) as cnt
                FROM messages m
                LEFT JOIN last_read lr ON lr.node_id = 'broadcast'
                WHERE (m.to_id IN ('broadcast', '^all', '') OR m.to_id IS NULL)
                  AND (m.channel = 0 OR m.channel IS NULL)
                  AND m.outgoing = 0
                  AND (lr.last_read_time IS NULL OR m.ts > lr.last_read_time)
            """).fetchone()
            if broadcast_row and broadcast_row[0] > 0:
                result['broadcast'] = broadcast_row[0]
            conn.close()
            return self._json(result)
        
        # Время последних личных сообщений
        if self.path == '/api/last_private_time':
            conn = sqlite3.connect(DB_PATH)
            my_id_row = conn.execute("SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1").fetchone()
            my_id = my_id_row[0] if my_id_row else 'me'
            rows = conn.execute("""
                SELECT from_id, MAX(ts) as last_time
                FROM messages 
                WHERE to_id NOT IN ('broadcast', '^all', '') AND from_id != ?
                GROUP BY from_id
                UNION
                SELECT to_id, MAX(ts) as last_time
                FROM messages 
                WHERE to_id NOT IN ('broadcast', '^all', '') AND to_id != ?
                GROUP BY to_id
            """, (my_id, my_id)).fetchall()
            result = {}
            for row in rows:
                if row[0] and row[0] not in ('broadcast', '^all', ''):
                    result[row[0]] = row[1]
            conn.close()
            return self._json(result)
        
        # Сообщения канала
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
        
        # --- Прокси запросы к коллектору ---
        
        # Конфигурация бота (прокси)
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
        
        # Каналы (прокси - путь без /api)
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
        
        # Обновление каналов (прокси - путь без /api)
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
        
        # LoRa конфиг (прокси - путь без /api)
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
        
        # Моя конфигурация (прокси - путь без /api)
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
        
        # Статистика сети (прокси - путь с /api)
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
        
        # Traceroutes (прокси - путь без /api)
        if self.path == '/traceroutes' or self.path.startswith('/traceroutes?'):
            try:
                data = self._proxy_request(self.path)
                # Парсим и форматируем route
                traces = json.loads(data)
                for item in traces:
                    if isinstance(item.get('route'), str):
                        try:
                            item['route'] = json.loads(item['route'])
                        except:
                            pass
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(traces).encode())
            except Exception as e:
                debug_print(f"Traceroutes error: {e}")
                self._json([], 200)
            return
        
        self.send_response(404)
        self.end_headers()
    
    def do_POST(self):
        # --- Локальные POST запросы ---
        
        # Отметка прочитанных
        if self.path == '/api/mark_read':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            node_id = body.get('node_id', '')
            if node_id:
                conn = sqlite3.connect(DB_PATH)
                current_time = datetime.now().isoformat(timespec='seconds')
                read_node_id = 'broadcast' if node_id == '' else node_id
                conn.execute("INSERT OR REPLACE INTO last_read (node_id, last_read_time) VALUES (?, ?)", (read_node_id, current_time))
                conn.commit()
                conn.close()
                self._json({'ok': True})
            else:
                self._json({'ok': False, 'error': 'no node_id'}, 400)
            return
        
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
        
        # --- Прокси POST запросов к коллектору ---
        
        # Отправка сообщения
        if self.path == '/send':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/send", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=30)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Send error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        # Traceroute
        if self.path == '/traceroute':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/traceroute", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=30)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Traceroute error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        # Очистка чата по получателю
        if self.path == '/api/clear_chat_by_dest':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/api/clear_chat_by_dest", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=30)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Clear chat by dest error: {e}")
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        # Полная очистка чата
        if self.path == '/api/clear_chat':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length > 0 else b'{}'
            try:
                req = Request(f"{API_URL}/api/clear_chat", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=30)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Clear chat error: {e}")
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        # Удаление узлов
        if self.path == '/api/nodes/delete':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/api/nodes/delete", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=30)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Delete nodes error: {e}")
                self._json({'ok': False, 'error': str(e)}, 500)
            return
        
        # Управление ботом (прокси)
        if self.path == '/api/bot/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/api/bot/toggle", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=10)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Bot toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        if self.path == '/api/bot/rule/toggle':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            try:
                req = Request(f"{API_URL}/api/bot/rule/toggle", data=body, method='POST')
                req.add_header('Content-Type', 'application/json')
                resp = urlopen(req, timeout=10)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(resp.read())
            except Exception as e:
                debug_print(f"Bot rule toggle error: {e}")
                self._json({'ok': False, 'error': 'collector offline'}, 503)
            return
        
        self.send_response(404)
        self.end_headers()

if __name__ == '__main__':
    print("=" * 50)
    print("🌐 Meshtastic Dashboard with Bot & Private Channels")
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
    print("=" * 50)
    
    if not os.path.exists(STATIC_DIR):
        os.makedirs(STATIC_DIR)
        print(f"✅ Создана папка {STATIC_DIR}/")
    
    print(f"\n🚀 Запуск дашборда на http://0.0.0.0:{WEB_PORT}")
    HTTPServer(('0.0.0.0', WEB_PORT), Handler).serve_forever()
