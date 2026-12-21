"""Тест: удаление всех нод с clear_stats очищает накопленную статистику."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import api
import dashboard as dash

MY_ID = '!5139b29b'
OTHER_ID = '!aaaaaaaa'


def make_db(path):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.executescript("""
        CREATE TABLE nodes (node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
            hw_model TEXT, role TEXT, last_seen TEXT, firmware_version TEXT, public_key TEXT,
            latitude REAL, longitude REAL, altitude INTEGER, battery_level INTEGER,
            voltage REAL, channel_utilization REAL, air_util_tx REAL, temperature REAL,
            humidity REAL, pressure REAL, snr REAL, hops_away INTEGER, has_hops_away INTEGER,
            uptime_seconds INTEGER, first_seen TEXT, favorite INTEGER DEFAULT 0,
            ignored INTEGER DEFAULT 0);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT,
            to_id TEXT, text TEXT, outgoing INTEGER DEFAULT 0, hops_away INTEGER DEFAULT 0,
            channel INTEGER DEFAULT 0, packet_id INTEGER DEFAULT 0,
            delivery_status TEXT DEFAULT 'SENT', error_reason TEXT, reply_id INTEGER);
        CREATE TABLE packets (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT,
            to_id TEXT, portnum TEXT, hops_away INTEGER, snr REAL, rssi INTEGER, raw TEXT);
        CREATE TABLE positions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            latitude REAL, longitude REAL, altitude REAL, source TEXT);
        CREATE TABLE telemetry (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            battery_level INTEGER, voltage REAL);
        CREATE TABLE traceroutes (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT,
            to_id TEXT, route TEXT, hops INTEGER, success INTEGER);
        CREATE TABLE certificates (node_id TEXT PRIMARY KEY, valid INTEGER, status TEXT,
            public_key TEXT, first_seen TEXT, last_seen TEXT, key_changed INTEGER DEFAULT 0);
        CREATE TABLE network_stats (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, node_id TEXT,
            num_online_nodes INTEGER, num_total_nodes INTEGER, num_packets_tx INTEGER,
            num_packets_rx INTEGER, num_packets_rx_bad INTEGER, num_tx_relay INTEGER);
        CREATE TABLE last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT);
        CREATE TABLE node_name_changes (id INTEGER PRIMARY KEY AUTOINCREMENT, node_id TEXT,
            old_name TEXT, new_name TEXT, change_time TEXT);
        CREATE TABLE message_acks (id INTEGER PRIMARY KEY AUTOINCREMENT, node_id TEXT, ts TEXT);
    """)
    conn.execute("INSERT INTO nodes (node_id, long_name, short_name) VALUES (?, 'Me', 'ME')", (MY_ID,))
    conn.execute("INSERT INTO nodes (node_id, long_name, short_name) VALUES (?, 'Other', 'OTH')", (OTHER_ID,))
    conn.execute("INSERT INTO packets (ts, from_id, to_id, portnum) VALUES ('2026-12-14T12:00:00', ?, '^all', 'POSITION_APP')", (MY_ID,))
    conn.execute("INSERT INTO packets (ts, from_id, to_id, portnum) VALUES ('2026-12-14T12:00:01', ?, '^all', 'TELEMETRY_APP')", (OTHER_ID,))
    conn.execute("INSERT INTO telemetry (ts, node_id, battery_level) VALUES ('2026-12-14T12:00:00', ?, 90)", (MY_ID,))
    conn.execute("INSERT INTO telemetry (ts, node_id, battery_level) VALUES ('2026-12-14T12:00:01', ?, 80)", (OTHER_ID,))
    conn.execute("INSERT INTO network_stats (ts, node_id, num_packets_rx) VALUES ('2026-12-14T12:00:00', ?, 10)", (MY_ID,))
    conn.execute("INSERT INTO positions (ts, node_id, latitude, longitude) VALUES ('2026-12-14T12:00:00', ?, 1, 2)", (MY_ID,))
    conn.commit()
    return conn


class ClearStatsOnDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_db(os.path.join(self.tmp.name, 'test.db'))
        self.old = (api.db, api.db_lock, api.get_db_func, api.bot_module, api.ack_nak_module, api.ws_module)
        api.db = self.conn
        api.db_lock = threading.Lock()
        api.get_db_func = None
        api.bot_module = None
        api.ack_nak_module = None
        api.ws_module = None

    def tearDown(self):
        api.db, api.db_lock, api.get_db_func, api.bot_module, api.ack_nak_module, api.ws_module = self.old
        self.conn.close()
        self.tmp.cleanup()

    def test_delete_without_clear_stats_keeps_local_stats(self):
        result = api._delete_nodes_from_db([OTHER_ID], clear_stats=False)
        self.assertTrue(result['success'])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM packets").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM network_stats").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 1)

    def test_delete_with_clear_stats_wipes_statistics(self):
        result = api._delete_nodes_from_db([OTHER_ID], clear_stats=True)
        self.assertTrue(result['success'])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM packets").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM network_stats").fetchone()[0], 0)
        self.assertGreaterEqual(result['stats']['packets'], 2)
        self.assertGreaterEqual(result['stats']['telemetry'], 2)
        self.assertGreaterEqual(result['stats']['network_stats'], 1)
        # Локальная нода и её позиция остаются.
        self.assertEqual(self.conn.execute("SELECT node_id FROM nodes").fetchall(), [(MY_ID,)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0], 1)

    def test_dashboard_delete_passes_clear_stats_and_returns_fields(self):
        captured = {}

        class FakeResp:
            def __init__(self, payload):
                self.payload = payload
            def read(self):
                return json.dumps(self.payload).encode()

        def fake_urlopen(req, timeout=0):
            captured['url'] = req.full_url
            captured['body'] = json.loads(req.data.decode())
            return FakeResp({
                'ok': True, 'deleted_count': 1, 'reset_node_db': True,
                'reboot_expected': True, 'local_node_kept': True,
                'device_removal_started': True, 'async': True, 'stats_cleared': True,
                'task_id': 'task-42',
                'details': {'nodes': 1, 'messages': 2, 'packets': 3, 'positions': 0, 'telemetry': 4, 'traceroutes': 0},
            })

        class Handler(dash.Handler):
            def __init__(self, path, body):
                self.path = path
                raw = json.dumps(body).encode()
                self.headers = {'Content-Length': str(len(raw))}
                self.rfile = io.BytesIO(raw)
                self.wfile = io.BytesIO()
                self.status = None

            def send_response(self, code):
                self.status = code

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

        old_urlopen = dash.urlopen
        dash.urlopen = fake_urlopen
        try:
            handler = Handler('/api/nodes/delete', {
                'node_ids': [MY_ID, OTHER_ID], 'remove_from_device': True, 'clear_stats': True,
                'force_reset_nodedb': True,
            })
            handler.do_POST()
            result = json.loads(handler.wfile.getvalue().decode())
        finally:
            dash.urlopen = old_urlopen

        self.assertEqual(handler.status, 200)
        self.assertEqual(captured['body']['clear_stats'], True)
        self.assertEqual(captured['body']['force_reset_nodedb'], True)
        self.assertEqual(captured['body']['node_ids'], [MY_ID, OTHER_ID])
        self.assertEqual(result['stats_cleared'], True)
        self.assertEqual(result['reset_node_db'], True)
        self.assertEqual(result['task_id'], 'task-42')
        self.assertEqual(result['task_ids'], ['task-42'])
        self.assertEqual(result['details']['packets'], 3)
        self.assertEqual(result['details']['telemetry'], 4)

    def test_preserve_favorites_keeps_favorite_nodes_and_resets_nodedb(self):
        second_id = '!bbbbbbbb'
        self.conn.execute(
            "INSERT INTO nodes (node_id, long_name, short_name) VALUES (?, 'Second', 'SEC')",
            (second_id,),
        )
        self.conn.execute("UPDATE nodes SET favorite=1 WHERE node_id=?", (OTHER_ID,))
        self.conn.commit()

        old_snapshot = api._get_device_node_snapshot
        old_start_reset = api._start_node_db_reset
        old_start_async = api._start_async_removal
        old_sync = api._sync_remove_from_device
        old_iface_ref = api.iface_ref
        old_lock = api.interface_lock
        reset_calls = []
        async_calls = []
        sync_calls = []
        api._get_device_node_snapshot = lambda: ({'!local', OTHER_ID, second_id}, '!local')
        api._start_node_db_reset = (
            lambda task_id, ids, preserved_favorite_rows=None:
                reset_calls.append((task_id, list(ids), preserved_favorite_rows))
        )
        api._start_async_removal = lambda task_id, ids: async_calls.append((task_id, list(ids)))
        api._sync_remove_from_device = lambda ids: (sync_calls.append(list(ids)) or {i: {'success': True} for i in ids})
        api.iface_ref = []
        api.interface_lock = threading.Lock()

        class Handler(api.ApiHandler):
            def __init__(self, path, body=None):
                self.path = path
                raw = json.dumps(body or {}).encode()
                self.headers = {'Content-Length': str(len(raw))}
                self.rfile = io.BytesIO(raw)
                self.result = None

            def _json(self, data, code=200):
                self.result = (data, code)
                return data

        try:
            h = Handler('/api/nodes/delete', {
                'node_ids': [OTHER_ID, second_id],
                'remove_from_device': True,
                'clear_stats': True,
                'force_reset_nodedb': True,
                'preserve_favorites': True,
            })
            h._handle_nodes_delete()
            data, code = h.result
        finally:
            api._get_device_node_snapshot = old_snapshot
            api._start_node_db_reset = old_start_reset
            api._start_async_removal = old_start_async
            api._sync_remove_from_device = old_sync
            api.iface_ref = old_iface_ref
            api.interface_lock = old_lock

        self.assertEqual(code, 200)
        self.assertTrue(data['ok'])
        self.assertTrue(data['reset_node_db'], 'при удалении всех нод NodeDB сбрасывается и при сохранении избранных')
        self.assertEqual(data['preserved_favorites'], 1)
        self.assertEqual(len(reset_calls), 1)
        self.assertEqual(reset_calls[0][1], [second_id])
        snapshot = reset_calls[0][2] or []
        self.assertEqual([row.get('node_id') for row in snapshot], [OTHER_ID])
        # Избранный узел остался в БД, не-избранный удалён.
        remaining = {r[0] for r in self.conn.execute("SELECT node_id FROM nodes").fetchall()}
        self.assertIn(OTHER_ID, remaining)
        self.assertIn(MY_ID, remaining)
        self.assertNotIn(second_id, remaining)
        # Удаление с устройства идёт через сброс NodeDB, не по одному узлу.
        self.assertTrue(data['device_removal_started'])
        self.assertEqual(sync_calls, [])
        self.assertEqual(async_calls, [])
        self.assertEqual(data.get('device_results') or {}, {})

    def test_force_reset_nodedb_used_even_without_device_snapshot(self):
        calls = []
        old_snapshot = api._get_device_node_snapshot
        old_start_reset = api._start_node_db_reset
        old_iface_ref = api.iface_ref
        old_lock = api.interface_lock
        api._get_device_node_snapshot = lambda: (set(), None)  # нода недоступна/перезагружается
        api._start_node_db_reset = (
            lambda task_id, ids, preserved_favorite_rows=None:
                calls.append((task_id, list(ids)))
        )
        api.iface_ref = []
        api.interface_lock = threading.Lock()

        class Handler(api.ApiHandler):
            def __init__(self, path, body=None):
                self.path = path
                raw = json.dumps(body or {}).encode()
                self.headers = {'Content-Length': str(len(raw))}
                self.rfile = io.BytesIO(raw)
                self.result = None

            def _json(self, data, code=200):
                self.result = (data, code)
                return data

        try:
            h = Handler('/api/nodes/delete', {
                'node_ids': [OTHER_ID],
                'remove_from_device': True,
                'force_reset_nodedb': True,
            })
            h._handle_nodes_delete()
            data, code = h.result
        finally:
            api._get_device_node_snapshot = old_snapshot
            api._start_node_db_reset = old_start_reset
            api.iface_ref = old_iface_ref
            api.interface_lock = old_lock

        self.assertEqual(code, 200)
        self.assertTrue(data['ok'])
        self.assertTrue(data['reset_node_db'])
        self.assertTrue(data['async'])
        self.assertEqual(len(calls), 1, '--reset-nodedb должен запускаться даже без снимка устройства')
        self.assertEqual(calls[0][1], [OTHER_ID])


if __name__ == '__main__':
    unittest.main(verbosity=2)
