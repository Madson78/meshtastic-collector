"""Тесты API на временной БД. Запуск: python3 tests/test_api.py"""

import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import api
import dashboard as dash


class FakeHandler(api.ApiHandler):
    def __init__(self, path, body=None):
        self.path = path
        raw = json.dumps(body or {}).encode()
        self.headers = {'Content-Length': str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.result = None

    def _json(self, data, code=200):
        self.result = data
        return data


class FakeDashboardHandler(dash.Handler):
    def __init__(self, path, body=b''):
        self.path = path
        self.headers = {'Content-Length': str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.code = None
        self.proxied = None

    def _proxy_request(self, path, method='GET', data=None, **kwargs):
        self.proxied = (path, method, data)
        return b'{"ok": true}'

    def send_response(self, code):
        self.code = code

    def send_header(self, *args):
        pass

    def end_headers(self):
        pass


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'test.db')
        conn = sqlite3.connect(self.db_path)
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
                delivery_status TEXT DEFAULT 'SENT', error_reason TEXT,
                reply_id INTEGER DEFAULT NULL);
            CREATE TABLE packets (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT,
                to_id TEXT, portnum TEXT, hops_away INTEGER, snr REAL, rssi INTEGER, raw TEXT);
            CREATE TABLE last_read (node_id TEXT PRIMARY KEY, last_read_time TEXT);
            CREATE TABLE chat_notifications (chat_id TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1);
            INSERT INTO nodes (node_id, long_name, short_name, last_seen) VALUES
                ('!aaa', 'Alpha', 'A', '2026-12-03T10:00:00');
            INSERT INTO messages (ts, from_id, to_id, text, outgoing, channel, packet_id, reply_id) VALUES
                ('2026-12-03T10:00:00', '!aaa', 'broadcast', 'первое', 0, 0, 111, NULL),
                ('2026-12-03T10:00:01', '!aaa', 'broadcast', 'ответ', 0, 0, 112, 111);
            INSERT INTO packets (ts, from_id, to_id, portnum, raw) VALUES
                ('2026-12-03T10:00:00', '!aaa', '^all', 'TEXT_MESSAGE_APP', '{}');
        """)
        conn.commit()
        conn.close()

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=20)
        api.db = self.conn
        api.db_lock = threading.Lock()
        api.get_db_func = None
        api.get_my_id_func = lambda: '!me'
        dash.DB_PATH = self.db_path

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_nodes_have_flags(self):
        nodes = FakeHandler('/nodes')._handle_nodes()
        self.assertTrue(nodes)
        self.assertIn('favorite', nodes[0])
        self.assertIn('ignored', nodes[0])

    def test_node_flag(self):
        result = FakeHandler('/api/nodes/flag', {
            'node_id': '!aaa', 'flag': 'favorite', 'value': True,
        })._handle_node_flag()
        self.assertTrue(result['ok'])
        self.assertTrue(FakeHandler('/nodes')._handle_nodes()[0]['favorite'])

    def test_chat_notifications(self):
        FakeHandler('/api/chat_notifications', {
            'chat_id': 'broadcast', 'enabled': False,
        })._handle_chat_notifications_post()
        data = FakeHandler('/api/chat_notifications')._handle_chat_notifications_get()
        self.assertIs(data['broadcast'], False)

    def test_packets(self):
        data = FakeHandler('/api/packets?limit=10')._handle_packets_get()
        self.assertEqual(len(data['packets']), 1)
        self.assertIn('payloadHex', data['packets'][0])
        self.assertFalse(data['packets'][0]['signed'])
        self.assertIn('ack_proof', data['packets'][0])
        self.assertIn('pki_encrypted', data['packets'][0])
        ports = FakeHandler('/api/packets/ports')._handle_packet_ports()
        self.assertTrue(ports)

    def test_packet_security_fields(self):
        # Первый запрос добавляет колонки 2.8 в старую БД.
        FakeHandler('/api/packets?limit=10')._handle_packets_get()
        now = datetime.now().isoformat(timespec='seconds')
        self.conn.execute(
            "INSERT INTO packets (ts, from_id, to_id, portnum, raw, signature, ack_proof, pki_encrypted) "
            "VALUES (?, '!aaa', '!me', 'ROUTING_APP', '{}', 'c2ln', 'cHJvb2Y=', 1)",
            (now,))
        self.conn.execute(
            "INSERT INTO packets (ts, from_id, to_id, portnum, raw) "
            "VALUES (?, '!aaa', '^all', 'TEXT_MESSAGE_APP', '{\"pkiEncrypted\": true}')",
            (now,))
        self.conn.commit()
        data = FakeHandler('/api/packets?limit=10')._handle_packets_get()
        security = next(p for p in data['packets'] if p['signature'] == 'c2ln')
        self.assertTrue(security['signed'])
        self.assertEqual(security['ack_proof'], 'cHJvb2Y=')
        self.assertTrue(security['pki_encrypted'])
        fallback = next(p for p in data['packets'] if p['portnum'] == 'TEXT_MESSAGE_APP')
        self.assertTrue(fallback['pki_encrypted'])

    def test_unknown_firmware_is_none(self):
        self.conn.execute("UPDATE nodes SET firmware_version='0.0.0' WHERE node_id='!aaa'")
        self.conn.commit()
        self.assertIsNone(FakeHandler('/nodes')._handle_nodes()[0]['firmwareVersion'])

        self.conn.execute(
            "UPDATE nodes SET firmware_version='2.8.4.54c4bfa' WHERE node_id='!aaa'")
        self.conn.commit()
        self.assertEqual(
            FakeHandler('/nodes')._handle_nodes()[0]['firmwareVersion'],
            '2.8.4.54c4bfa',
        )

    def test_firmware_version_helpers(self):
        self.assertIsNone(api.normalize_firmware_version(None))
        self.assertIsNone(api.normalize_firmware_version(''))
        self.assertIsNone(api.normalize_firmware_version('0.0.0'))
        self.assertEqual(api.normalize_firmware_version(' 2.8.4.54c4bfa '),
                         '2.8.4.54c4bfa')

        iface = types.SimpleNamespace(
            metadata=types.SimpleNamespace(firmware_version='2.8.4.54c4bfa'))
        self.assertEqual(api.get_interface_firmware_version(iface),
                         '2.8.4.54c4bfa')
        iface_dict = types.SimpleNamespace(metadata={'firmwareVersion': '2.8.3'})
        self.assertEqual(api.get_interface_firmware_version(iface_dict), '2.8.3')
        self.assertIsNone(api.get_interface_firmware_version(
            types.SimpleNamespace(metadata=None)))

    def test_myconfig_includes_firmware_from_metadata(self):
        class Info:
            my_node_num = 0xabc

        class Iface:
            myInfo = Info()
            metadata = types.SimpleNamespace(firmware_version='2.8.4.54c4bfa')
            nodes = {'!me': {'user': {
                'longName': 'Me', 'shortName': 'M',
                'hwModel': 'TBEAM', 'role': 'CLIENT',
            }}}

        old_ref = api.iface_ref
        old_lock = api.interface_lock
        try:
            api.iface_ref = [Iface()]
            api.interface_lock = threading.Lock()
            data = FakeHandler('/api/myconfig')._handle_myconfig()
        finally:
            api.iface_ref = old_ref
            api.interface_lock = old_lock

        self.assertEqual(data['device']['firmware_version'], '2.8.4.54c4bfa')

    def test_myconfig_firmware_falls_back_to_db(self):
        class Info:
            my_node_num = 0xabc

        class Iface:
            myInfo = Info()
            metadata = None
            nodes = {'!me': {'user': {'longName': 'Me', 'shortName': 'M'}}}

        self.conn.execute(
            "INSERT OR REPLACE INTO nodes (node_id, long_name, short_name, firmware_version) "
            "VALUES ('!me', 'Me', 'M', '2.8.2.abc1234')")
        self.conn.commit()

        old_ref = api.iface_ref
        old_lock = api.interface_lock
        try:
            api.iface_ref = [Iface()]
            api.interface_lock = threading.Lock()
            data = FakeHandler('/api/myconfig')._handle_myconfig()
        finally:
            api.iface_ref = old_ref
            api.interface_lock = old_lock

        self.assertEqual(data['device']['firmware_version'], '2.8.2.abc1234')

    def test_reply_id_returned(self):
        data = FakeHandler('/api/messages/broadcast?limit=10')._handle_broadcast_messages()
        self.assertEqual(data[-1]['reply_id'], 111)
        self.assertEqual(data[-1]['packet_id'], 112)

    def test_local_stats_computed(self):
        now = datetime.now().isoformat(timespec='seconds')
        self.conn.execute(
            "INSERT INTO packets (ts, from_id, to_id, portnum, hops_away, snr, rssi, raw) "
            "VALUES (?, '!me', '^all', 'TEXT_MESSAGE_APP', 0, 1.5, -80, '{}')", (now,))
        self.conn.execute(
            "INSERT INTO packets (ts, from_id, to_id, portnum, hops_away, snr, rssi, raw) "
            "VALUES (?, '!aaa', '^all', 'UNKNOWN', 3, 0.5, -95, '{}')", (now,))
        self.conn.commit()
        try:
            data = FakeHandler('/api/local_stats?hours=24')._handle_local_stats()
            self.assertTrue(data['computed'])
            self.assertEqual(data['source'], 'packets')
            self.assertGreaterEqual(data['totals']['num_packets_tx'], 1)
            self.assertGreaterEqual(data['totals']['num_packets_rx'], 1)
            self.assertGreaterEqual(data['totals']['num_packets_rx_bad'], 1)
            self.assertTrue(data['series'])
        finally:
            self.conn.execute("DELETE FROM packets WHERE portnum = 'UNKNOWN' OR from_id = '!me'")
            self.conn.commit()

    def test_app_config_db_path(self):
        import app_config
        self.assertTrue(os.path.isabs(app_config.resolve_path('mesh_data.db')))
        self.assertEqual(app_config.resolve_path('/var/lib/mesh3/mesh_data.db'),
                         '/var/lib/mesh3/mesh_data.db')
        cfg_path = os.path.join(self.tmp.name, 'collector.conf')
        with open(cfg_path, 'w', encoding='utf-8') as f:
            f.write('db_path = /tmp/custom.db\n')
        cfg = app_config.read_config(cfg_path)
        self.assertEqual(app_config.get_db_path(cfg), '/tmp/custom.db')

    def test_dashboard_helpers(self):
        self.assertEqual(dash.parse_query_limit({'limit': ['-1']}), 100)
        self.assertEqual(dash.parse_query_limit({'limit': ['9999']}), 500)

    def test_device_snapshot_avoids_get_my_id_under_lock(self):
        class FakeLock:
            def __init__(self):
                self.held = False
            def __enter__(self):
                self.held = True
                return self
            def __exit__(self, *exc):
                self.held = False

        class Info:
            my_node_num = 0xabc

        class Iface:
            nodes = {'!aaa': {}, '!abc': {}}
            myInfo = Info()

        old_ref = api.iface_ref
        old_lock = api.interface_lock
        old_get = api.get_my_id_func
        try:
            api.iface_ref = [Iface()]
            api.interface_lock = FakeLock()
            api.get_my_id_func = lambda: (_ for _ in ()).throw(AssertionError('get_my_id called'))
            ids, my_id = api._get_device_node_snapshot()
        finally:
            api.iface_ref = old_ref
            api.interface_lock = old_lock
            api.get_my_id_func = old_get

        self.assertEqual(ids, {'!aaa', '!abc'})
        self.assertEqual(my_id, '!abc')

    def test_reset_nodedb_detection(self):
        device = {'!aaa', '!bbb', '!ccc', '!local'}
        self.assertTrue(api._should_reset_nodedb(['!aaa', '!bbb', '!ccc'], device, '!local'))
        self.assertTrue(api._should_reset_nodedb(['!aaa', '!bbb', '!ccc', '!local', '!gone'], device, '!local'))
        self.assertFalse(api._should_reset_nodedb(['!aaa', '!bbb'], device, '!local'))
        self.assertFalse(api._should_reset_nodedb(['!aaa', '!bbb', '!ccc'], set(), None))
        self.assertFalse(api._should_reset_nodedb(['!aaa', '!bbb', '!ccc', '!local'], device, None))
        self.assertFalse(api._should_reset_nodedb(['!aaa', '!bbb', '!ccc'], {'!aaa', '!bbb', '!local'}, '!local'))

    def test_send_utf8_byte_limit(self):
        old_send = api.send_text_with_ack_func
        calls = []
        api.send_text_with_ack_func = lambda text, dest, **kwargs: (
            calls.append(text) or {'ok': True, 'status': 'SENT'}
        )
        try:
            handler = FakeHandler('/send', {'text': 'я' * 100, 'dest': ''})
            handler._handle_send()
            self.assertTrue(handler.result.get('ok'))
            self.assertEqual(len(calls), 1)

            handler2 = FakeHandler('/send', {'text': 'я' * 101, 'dest': ''})
            handler2._handle_send()
            self.assertFalse(handler2.result.get('ok'))
            self.assertIn('200 bytes', handler2.result.get('error', ''))
            self.assertEqual(len(calls), 1)
        finally:
            api.send_text_with_ack_func = old_send

    def test_device_reboot_sends_admin_command(self):
        old_iface = api.iface_ref
        old_lock = api.interface_lock
        sent = []

        class LocalNode:
            def _sendAdmin(self, msg, wantResponse=False):
                sent.append((msg, wantResponse))

        class Iface:
            myInfo = types.SimpleNamespace(myNodeNum=1)
            localNode = LocalNode()

        class FakeLock:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        api.iface_ref = [Iface()]
        api.interface_lock = FakeLock()
        try:
            handler = FakeHandler('/api/device/reboot')
            handler._handle_device_reboot()
            self.assertTrue(handler.result.get('ok'))
            self.assertEqual(len(sent), 1)
            msg, want_response = sent[0]
            self.assertEqual(msg.reboot_seconds, 1)
            self.assertFalse(want_response)
        finally:
            api.iface_ref = old_iface
            api.interface_lock = old_lock

    def test_dashboard_proxies_device_reboot(self):
        handler = FakeDashboardHandler('/api/device/reboot', b'{}')
        handler.do_POST()
        self.assertEqual(handler.proxied, ('/api/device/reboot', 'POST', b'{}'))

    def test_dashboard_proxies_bot_rule_target(self):
        body = b'{"rule": "ping", "target": "channels", "enabled": true}'
        handler = FakeDashboardHandler('/api/bot/rule/target', body)
        handler.do_POST()
        self.assertEqual(handler.proxied, ('/api/bot/rule/target', 'POST', body))
        self.assertEqual(handler.wfile.getvalue(), b'{"ok": true}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
