"""Тесты ретранслятора сообщений, MQTT-хопов и состояний traceroute (v2.8.5)."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import api
import collector


class FakeHandler(api.ApiHandler):
    def __init__(self, path):
        self.path = path
        self.headers = {'Content-Length': '0'}
        self.rfile = io.BytesIO(b'')
        self.result = None

    def _json(self, data, code=200):
        self.result = data
        return data


class RelayAndMqttTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'test.db')
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE nodes (
                node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
                hw_model TEXT, role TEXT, last_seen TEXT, last_heard INTEGER,
                firmware_version TEXT, public_key TEXT,
                latitude REAL, longitude REAL, altitude INTEGER,
                battery_level INTEGER, voltage REAL, channel_utilization REAL,
                air_util_tx REAL, temperature REAL, humidity REAL, pressure REAL,
                snr REAL, hops_away INTEGER, has_hops_away INTEGER,
                uptime_seconds INTEGER, first_seen TEXT,
                favorite INTEGER DEFAULT 0, ignored INTEGER DEFAULT 0,
                via_mqtt INTEGER DEFAULT 0);
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                text TEXT, outgoing INTEGER DEFAULT 0, hops_away INTEGER DEFAULT 0,
                channel INTEGER DEFAULT 0, packet_id INTEGER DEFAULT 0,
                delivery_status TEXT DEFAULT 'SENT', error_reason TEXT,
                reply_id INTEGER DEFAULT NULL, relay_node INTEGER DEFAULT NULL);
            CREATE TABLE packets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                portnum TEXT, hops_away INTEGER DEFAULT 0, snr REAL, rssi INTEGER,
                raw TEXT, signature TEXT, ack_proof TEXT,
                pki_encrypted INTEGER DEFAULT 0, relay_node INTEGER DEFAULT NULL);
            CREATE TABLE traceroutes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                route TEXT, hops INTEGER DEFAULT 0, success INTEGER DEFAULT 0);
        """)
        self.old_get_db = api.get_db_connection
        self.old_get_my_id = api.get_my_id_func
        api.get_db_connection = lambda: self.conn
        api.get_my_id_func = lambda: '!11223344'

    def tearDown(self):
        api.get_db_connection = self.old_get_db
        api.get_my_id_func = self.old_get_my_id
        self.conn.close()
        self.tmp.cleanup()

    def test_extract_packet_relay_node_uses_low_byte(self):
        self.assertIsNone(collector.extract_packet_relay_node({}))
        self.assertIsNone(collector.extract_packet_relay_node({'relayNode': 0}))
        self.assertEqual(collector.extract_packet_relay_node({'relayNode': 0x5A}), 0x5A)
        self.assertEqual(collector.extract_packet_relay_node({'relayNode': 0x1234AA}), 0xAA)
        self.assertEqual(collector.extract_packet_relay_node({'relayNode': '90'}), 90)
        self.assertIsNone(collector.extract_packet_relay_node({'relayNode': 'bad'}))

    def test_api_exposes_relay_node_and_via_mqtt(self):
        self.conn.execute(
            "INSERT INTO nodes (node_id, long_name, via_mqtt) VALUES ('!aabbcc5a', 'Реле', 1)")
        self.conn.execute(
            "INSERT INTO messages (ts, from_id, to_id, text, outgoing, channel, packet_id, relay_node) "
            "VALUES ('2026-12-23T10:00:00', '!aabbcc5a', 'broadcast', 'привет', 0, 0, 111, 90)")
        self.conn.execute(
            "INSERT INTO packets (ts, from_id, to_id, portnum, raw, relay_node) "
            "VALUES ('2026-12-23T10:00:00', '!aabbcc5a', 'broadcast', 'TEXT_MESSAGE_APP', '{}', 90)")
        self.conn.commit()

        nodes = FakeHandler('/api/nodes')
        nodes._handle_nodes()
        self.assertTrue(nodes.result[0]['viaMqtt'])

        msgs = FakeHandler('/api/messages/broadcast?limit=10')
        msgs._handle_broadcast_messages()
        self.assertEqual(msgs.result[0]['relay_node'], 90)

        packets = FakeHandler('/api/packets?limit=10')
        packets._handle_packets_get()
        self.assertEqual(packets.result['packets'][0]['relay_node'], 90)

    def test_traceroute_states(self):
        now = datetime.now()
        self.conn.executemany(
            "INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success) VALUES (?,?,?,?,?,?)",
            [
                (now.isoformat(timespec='seconds'), '!11223344', '!aabbccdd', '[]', 0, 0),
                ((now - timedelta(minutes=5)).isoformat(timespec='seconds'),
                 '!11223344', '!aabbccdd', '[]', 0, 0),
                (now.isoformat(timespec='seconds'), '!11223344', '!aabbccdd',
                 json.dumps(['!11223344', '!ffffffff', '!aabbccdd']), 1, 1),
                (now.isoformat(timespec='seconds'), '!11223344', '!aabbccdd',
                 json.dumps(['!11223344']), 0, 0),
            ])
        self.conn.commit()

        handler = FakeHandler('/traceroutes?limit=10')
        handler._handle_traceroutes()
        states = {r['state'] for r in handler.result}
        self.assertEqual(states, {'waiting', 'no_response', 'success', 'error'})


if __name__ == '__main__':
    unittest.main()
