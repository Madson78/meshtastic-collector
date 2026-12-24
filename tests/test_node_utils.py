"""Тесты удаления узлов через CLI и in-process."""

import base64
import json
import sqlite3
import threading
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import node_utils


class FakeLocalNode:
    def __init__(self, on_remove=None):
        self.on_remove = on_remove
        self.removed = []

    def removeNode(self, node_id):
        self.removed.append(node_id)
        if self.on_remove:
            self.on_remove(node_id)


class FakeInterface:
    def __init__(self, on_remove=None):
        self.isConnected = threading.Event()
        self.isConnected.set()
        self.nodes = {'!abcdef12': {'num': 1, 'user': {}}}
        self.nodesByNum = {1: {}}
        self.localNode = FakeLocalNode(on_remove)


class NodeUtilsTests(unittest.TestCase):
    def setUp(self):
        self._old_ref = node_utils.iface_ref
        self._old_lock = node_utils.interface_lock

    def tearDown(self):
        node_utils.iface_ref = self._old_ref
        node_utils.interface_lock = self._old_lock

    def test_force_cli_skips_in_process(self):
        iface = FakeInterface(on_remove=lambda nid: self.fail('in-process removeNode must not be used'))
        node_utils.iface_ref = [iface]
        node_utils.interface_lock = threading.RLock()

        completed = types.SimpleNamespace(returncode=0, stdout='', stderr='')
        with mock.patch.object(node_utils, '_meshtastic_cli', return_value=(['meshtastic'], None)), \
                mock.patch.object(node_utils.subprocess, 'run', return_value=completed) as run:
            result = node_utils.remove_node_from_device(
                '!abcdef12',
                connection_config={'mode': 'tcp', 'host': '127.0.0.1'},
                force_cli=True,
            )

        self.assertTrue(result['success'])
        self.assertEqual(result['command'], 'meshtastic --host 127.0.0.1 --remove-node !abcdef12')
        self.assertEqual(iface.localNode.removed, [])
        self.assertEqual(run.call_count, 1)

    def test_digit_only_id_is_forced_hex(self):
        completed = types.SimpleNamespace(returncode=0, stdout='', stderr='')
        with mock.patch.object(node_utils, '_meshtastic_cli', return_value=(['meshtastic'], None)), \
                mock.patch.object(node_utils.subprocess, 'run', return_value=completed) as run:
            result = node_utils.remove_node_from_device(
                '!37265721',
                connection_config={'mode': 'tcp', 'host': '127.0.0.1'},
                force_cli=True,
            )

        self.assertTrue(result['success'])
        self.assertEqual(result['command'], 'meshtastic --host 127.0.0.1 --remove-node !37265721')
        self.assertEqual(run.call_args[0][0][-2:], ['--remove-node', '!37265721'])

    def test_reset_nodedb_force_cli_skips_in_process(self):
        iface = FakeInterface()
        node_utils.iface_ref = [iface]
        node_utils.interface_lock = threading.RLock()

        completed = types.SimpleNamespace(returncode=0, stdout='', stderr='')
        with mock.patch.object(node_utils, '_meshtastic_cli', return_value=(['meshtastic'], None)), \
                mock.patch.object(node_utils.subprocess, 'run', return_value=completed) as run:
            result = node_utils.reset_nodedb(
                connection_config={'mode': 'tcp', 'host': '127.0.0.1'},
                force_cli=True,
            )

        self.assertTrue(result['success'])
        self.assertEqual(result['command'], 'meshtastic --host 127.0.0.1 --reset-nodedb')
        self.assertEqual(run.call_args[0][0][-1], '--reset-nodedb')

    def test_send_node_info_request_uses_want_response(self):
        sys.path.insert(0, str(ROOT / 'vendor'))
        from meshtastic.protobuf import portnums_pb2

        class CaptureInterface:
            def __init__(self):
                self.sent = None

            def getMyUser(self):
                return {
                    'id': '!5139b29b',
                    'longName': 'Mesh_v4(SCH3)',
                    'shortName': 'SCH3',
                    'hwModel': 'HELTEC_V4',
                    'role': 'CLIENT',
                    'publicKey': NodeIdentityMergeTests.KEY,
                }

            def sendData(self, data, **kwargs):
                self.sent = (data, kwargs)
                return types.SimpleNamespace(id=42)

        iface = CaptureInterface()
        result = node_utils._send_node_info_request(iface, '!12b1c4b4')

        self.assertTrue(result['success'])
        self.assertEqual(result['packet_id'], 42)
        data, kwargs = iface.sent
        self.assertEqual(kwargs['destinationId'], 0x12b1c4b4)
        self.assertEqual(kwargs['portNum'], portnums_pb2.PortNum.NODEINFO_APP)
        self.assertTrue(kwargs['wantResponse'])
        self.assertEqual(data.id, '!5139b29b')
        self.assertEqual(data.long_name, 'Mesh_v4(SCH3)')
        self.assertEqual(
            data.public_key, base64.b64decode(NodeIdentityMergeTests.KEY)
        )

    def test_request_node_info_succeeds_on_receive_event(self):
        sys.path.insert(0, str(ROOT / 'vendor'))
        from pubsub import pub

        class RespondingInterface:
            def __init__(self):
                self.nodes = {}
                self.myInfo = types.SimpleNamespace(my_node_num=0x5139b29b)

            def getMyUser(self):
                return {
                    'id': '!5139b29b',
                    'longName': 'Mesh_v4(SCH3)',
                    'shortName': 'SCH3',
                    'publicKey': NodeIdentityMergeTests.KEY,
                }

            def sendData(self, data, **kwargs):
                # Real firmware reply is published on the NODEINFO_APP subtopic.
                pub.sendMessage('meshtastic.receive.user', packet={
                    'from': 0x3127b1fc,
                    'fromId': '!3127b1fc',
                    'decoded': {
                        'portnum': 'NODEINFO_APP',
                        'user': {
                            'id': '!3127b1fc',
                            'longName': 'KSMOL baSK',
                            'shortName': 'baSK',
                        },
                    },
                }, interface=self)
                return types.SimpleNamespace(id=7)

        iface = RespondingInterface()
        node_utils.iface_ref = [iface]
        node_utils.interface_lock = threading.RLock()

        result = node_utils.request_node_info('!3127b1fc', timeout_sec=1)

        self.assertTrue(result['success'])
        self.assertEqual(result['data']['longName'], 'KSMOL baSK')
        self.assertTrue(result['request_sent'])
        self.assertEqual(iface.nodes.get('!3127b1fc'), None)

    def test_interface_online_flag(self):
        iface = FakeInterface()
        node_utils.iface_ref = [iface]
        node_utils.interface_lock = threading.RLock()
        self.assertTrue(node_utils.is_interface_online())
        iface.isConnected.clear()
        self.assertFalse(node_utils.is_interface_online())

    def test_node_num_to_id_fallback(self):
        self.assertEqual(node_utils.node_num_to_id(2740610724), '!a35a66a4')
        self.assertEqual(node_utils.node_num_to_id('2740610724'), '!a35a66a4')
        self.assertEqual(node_utils.node_num_to_id(None), '')
        self.assertEqual(node_utils.node_num_to_id(0), '')
        self.assertEqual(node_utils.node_num_to_id('not-a-number'), '')
        self.assertEqual(node_utils.node_num_to_id(0xFFFFFFFF, is_dest=True), '^all')
        self.assertEqual(node_utils.node_num_to_id(0xFFFFFFFF), '')

    def test_extract_packet_security(self):
        decoded = {
            'xeddsaSignature': 'c2lnbmF0dXJl',
            'routing': {'ackProof': 'cHJvb2Y='},
        }
        packet = {'pkiEncrypted': True}
        result = node_utils.extract_packet_security(decoded, packet)
        self.assertEqual(result, {
            'signature': 'c2lnbmF0dXJl',
            'ack_proof': 'cHJvb2Y=',
            'pki_encrypted': True,
        })

    def test_extract_packet_security_bytes_and_missing(self):
        result = node_utils.extract_packet_security(
            {'xeddsaSignature': b'\x01\x02'},
            {'pki_encrypted': 1},
        )
        self.assertEqual(result['signature'], 'AQI=')
        self.assertEqual(result['ack_proof'], '')
        self.assertTrue(result['pki_encrypted'])

        empty = node_utils.extract_packet_security({}, {})
        self.assertEqual(empty, {
            'signature': '', 'ack_proof': '', 'pki_encrypted': False,
        })


    def test_format_node_info_keeps_zero_metrics(self):
        info = {
            'id': '!12345678',
            'deviceMetrics': {
                'batteryLevel': 0, 'voltage': 0,
                'channelUtilization': 0, 'airUtilTx': 0,
            },
            'environmentMetrics': {
                'temperature': 0, 'relativeHumidity': 0, 'barometricPressure': 0,
            },
            'rxSnr': 0, 'rxRssi': 0,
        }
        formatted = node_utils.format_node_info_for_display(info)
        self.assertEqual(formatted['snr'], 0)
        self.assertEqual(formatted['rssi'], 0)
        self.assertEqual(formatted['voltage'], 0)
        self.assertEqual(formatted['channel_utilization'], 0)
        self.assertEqual(formatted['air_util_tx'], 0)
        self.assertEqual(formatted['temperature'], 0)
        self.assertEqual(formatted['humidity'], 0)
        self.assertEqual(formatted['pressure'], 0)
        self.assertEqual(formatted['battery_level'], 0)
        # Отсутствующие поля остаются None.
        empty = node_utils.format_node_info_for_display({'id': '!12345678'})
        self.assertIsNone(empty['snr'])
        self.assertIsNone(empty['humidity'])
        self.assertIsNone(empty['voltage'])


class NodeIdentityMergeTests(unittest.TestCase):
    KEY = 'JYGxM6wd25hHCF6dVQwv6xEss2W87R6iI+50vsphGEw='

    def _make_db(self):
        conn = sqlite3.connect(':memory:')
        cur = conn.cursor()
        cur.execute("""CREATE TABLE nodes (
            node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
            first_seen TEXT, last_seen TEXT, public_key TEXT,
            firmware_version TEXT, temp_name INTEGER DEFAULT 0,
            favorite INTEGER DEFAULT 0, ignored INTEGER DEFAULT 0)""")
        cur.execute("CREATE TABLE messages (from_id TEXT, to_id TEXT, text TEXT)")
        cur.execute("CREATE TABLE packets (from_id TEXT, to_id TEXT)")
        cur.execute("CREATE TABLE positions (node_id TEXT)")
        cur.execute("CREATE TABLE telemetry (node_id TEXT)")
        cur.execute("CREATE TABLE traceroutes (from_id TEXT, to_id TEXT)")
        cur.execute("CREATE TABLE certificates (node_id TEXT PRIMARY KEY, "
                    "public_key TEXT, status TEXT, last_seen TEXT)")
        cur.execute("CREATE TABLE last_read (node_id TEXT PRIMARY KEY, "
                    "last_read_time TEXT)")
        cur.execute("CREATE TABLE chat_notifications (chat_id TEXT PRIMARY KEY, "
                    "enabled INTEGER DEFAULT 1)")
        cur.execute("CREATE TABLE network_stats (node_id TEXT)")
        cur.execute("CREATE TABLE node_name_changes (node_id TEXT)")
        cur.execute("CREATE TABLE message_acks (node_id TEXT)")
        return conn

    def test_identity_id_matches_firmware_crc32(self):
        self.assertEqual(
            node_utils.identity_id_for_public_key(self.KEY), '!5139b29b'
        )
        self.assertIsNone(node_utils.identity_id_for_public_key(''))
        self.assertIsNone(node_utils.identity_id_for_public_key('not-base64!'))

    def test_backfill_packet_from_ids(self):
        conn = sqlite3.connect(':memory:')
        cur = conn.cursor()
        cur.execute("CREATE TABLE packets (id INTEGER PRIMARY KEY, "
                    "from_id TEXT, raw TEXT)")
        cur.execute("INSERT INTO packets (id, from_id, raw) VALUES (1, NULL, ?)",
                    (json.dumps({'from': 313640116}),))
        cur.execute("INSERT INTO packets (id, from_id, raw) VALUES (2, '', ?)",
                    (json.dumps({'from': 0xFFFFFFFF}),))
        cur.execute("INSERT INTO packets (id, from_id, raw) VALUES (3, '', ?)",
                    ('not-json',))
        cur.execute("INSERT INTO packets (id, from_id, raw) VALUES (4, '!11111111', ?)",
                    (json.dumps({'from': 313640116}),))

        updated = node_utils.backfill_packet_from_ids(cur)

        self.assertEqual(updated, 1)
        self.assertEqual(
            cur.execute("SELECT from_id FROM packets WHERE id=1").fetchone()[0],
            '!12b1c4b4',
        )
        self.assertEqual(
            cur.execute("SELECT from_id FROM packets WHERE id=2").fetchone()[0],
            '',
        )
        self.assertEqual(
            cur.execute("SELECT from_id FROM packets WHERE id=4").fetchone()[0],
            '!11111111',
        )
        conn.close()

    def test_merge_duplicate_identities_uses_key_derived_id(self):
        conn = self._make_db()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!49b6d70c', 'Mesh_v4(SCH3)', 'SCH3', '2026-12-07T09:59:32',
             '2026-12-09T17:55:39', self.KEY, None, 0, 0, 0),
        )
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!5139b29b', 'Mesh_v4(SCH3)', 'SCH3', '2026-12-09T18:01:11',
             '2026-12-10T08:25:28', self.KEY, '2.8.4.54c4bfa', 0, 0, 0),
        )
        cur.execute("INSERT INTO messages VALUES ('!49b6d70c', '#1', 'old')")
        cur.execute("INSERT INTO packets VALUES ('!49b6d70c', '^all')")
        cur.execute("INSERT INTO positions VALUES ('!49b6d70c')")
        cur.execute("INSERT INTO telemetry VALUES ('!49b6d70c')")
        cur.execute("INSERT INTO traceroutes VALUES ('!49b6d70c', '!12345678')")
        cur.execute(
            "INSERT INTO certificates VALUES ('!49b6d70c', ?, 'verified', "
            "'2026-12-09T17:55:39')", (self.KEY,)
        )
        cur.execute(
            "INSERT INTO last_read VALUES ('!49b6d70c', '2026-12-09T17:55:39')"
        )
        cur.execute("INSERT INTO node_name_changes VALUES ('!49b6d70c')")
        cur.execute("INSERT INTO message_acks VALUES ('!49b6d70c')")
        cur.execute("INSERT INTO network_stats VALUES ('!49b6d70c')")

        merged = node_utils.merge_duplicate_identities(cur)

        self.assertEqual(merged, [('!49b6d70c', '!5139b29b')])
        self.assertEqual(
            cur.execute("SELECT COUNT(*) FROM nodes WHERE node_id='!49b6d70c'")
            .fetchone()[0], 0
        )
        self.assertEqual(
            cur.execute("SELECT from_id FROM messages").fetchone()[0],
            '!5139b29b',
        )
        self.assertEqual(
            cur.execute("SELECT from_id FROM packets").fetchone()[0],
            '!5139b29b',
        )
        self.assertEqual(
            cur.execute("SELECT node_id FROM positions").fetchone()[0],
            '!5139b29b',
        )
        self.assertEqual(
            cur.execute("SELECT node_id FROM certificates").fetchone()[0],
            '!5139b29b',
        )
        self.assertEqual(
            cur.execute("SELECT node_id FROM last_read").fetchone()[0],
            '!5139b29b',
        )
        row = cur.execute(
            "SELECT first_seen, last_seen FROM nodes WHERE node_id='!5139b29b'"
        ).fetchone()
        self.assertEqual(row, ('2026-12-07T09:59:32', '2026-12-10T08:25:28'))
        conn.close()

    def test_merge_refuses_different_public_keys(self):
        conn = self._make_db()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!aaaaaaaa', 'A', 'A', '2026-01-01', '2026-01-01',
             'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=', None, 0, 0, 0),
        )
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!bbbbbbbb', 'B', 'B', '2026-01-02', '2026-01-02',
             'BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=', None, 0, 0, 0),
        )
        result = node_utils.merge_node_identity(cur, '!aaaaaaaa', '!bbbbbbbb')
        self.assertFalse(result['success'])
        self.assertEqual(result['error'], 'public key mismatch')
        self.assertEqual(
            cur.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 2
        )
        conn.close()

    def test_merge_falls_back_to_most_recent_when_key_id_absent(self):
        conn = self._make_db()
        cur = conn.cursor()
        key = 'CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC='
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!cccccccc', 'C', 'C', '2026-01-01', '2026-01-05', key, None, 0, 0, 0),
        )
        cur.execute(
            "INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?)",
            ('!dddddddd', 'C', 'C', '2026-01-01', '2026-01-03', key, None, 0, 0, 0),
        )
        merged = node_utils.merge_duplicate_identities(cur)
        self.assertEqual(merged, [('!dddddddd', '!cccccccc')])
        conn.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
