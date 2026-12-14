"""Тесты модуля traceroute: cooldown прошивки и статус входящих запросов."""

import json
import sqlite3
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import traceroute


MY_ID = '!5139b29b'
REMOTE_ID = '!00a0f5f7'


class FakeInterface:
    """Минимальная заглушка meshtastic-интерфейса для отправки."""

    def __init__(self, hop_limit=7):
        self.sent = []
        self.send_event = threading.Event()
        self.localNode = type('LocalNode', (), {
            'localConfig': type('Config', (), {
                'lora': type('Lora', (), {'hop_limit': hop_limit})()
            })()
        })()

    def sendData(self, data, **kwargs):
        self.sent.append(kwargs)
        self.send_event.set()
        packet = type('Packet', (), {
            'to': kwargs['destinationId'],
            'id': 12345,
            'channel': kwargs.get('channelIndex', 0),
            'hop_limit': kwargs.get('hopLimit'),
            'pki_encrypted': False,
            'decoded': type('Decoded', (), {
                'want_response': kwargs.get('wantResponse'),
                'portnum': kwargs.get('portNum'),
            })(),
        })()
        return packet


class CooldownTests(unittest.TestCase):
    def setUp(self):
        traceroute._last_traceroute_sent = 0.0
        traceroute.DEBUG_PACKETS = False
        self.iface = FakeInterface()

    def tearDown(self):
        traceroute._last_traceroute_sent = 0.0

    def test_first_request_is_sent(self):
        ok = traceroute.send_traceroute_request(self.iface, REMOTE_ID, channel_index=1)
        self.assertTrue(ok)
        self.assertTrue(self.iface.send_event.wait(2), 'sendData не был вызван')
        self.assertEqual(len(self.iface.sent), 1)
        self.assertEqual(self.iface.sent[0]['channelIndex'], 1)
        self.assertEqual(self.iface.sent[0]['hopLimit'], 7)

    def test_second_request_within_30s_is_blocked(self):
        self.assertTrue(traceroute.send_traceroute_request(self.iface, REMOTE_ID))
        self.assertTrue(self.iface.send_event.wait(2))
        self.assertFalse(traceroute.send_traceroute_request(self.iface, REMOTE_ID))
        time.sleep(0.1)
        self.assertEqual(len(self.iface.sent), 1, 'повторный запрос не должен уходить')

    def test_cooldown_remaining_is_positive_after_send(self):
        traceroute.send_traceroute_request(self.iface, REMOTE_ID)
        remaining = traceroute.traceroute_cooldown_remaining()
        self.assertGreater(remaining, 0)
        self.assertLessEqual(remaining, traceroute.TRACEROUTE_MIN_INTERVAL)

    def test_invalid_destination_returns_false(self):
        self.assertFalse(traceroute.send_traceroute_request(self.iface, 'not-a-node'))
        self.assertEqual(traceroute.traceroute_cooldown_remaining(), 0)


class PacketStatusTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute("""
            CREATE TABLE traceroutes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                route TEXT, hops INTEGER, success INTEGER DEFAULT 1)
        """)
        self.cur = self.conn.cursor()
        self._orig_get_my_id = traceroute.get_my_id
        traceroute.get_my_id = lambda: MY_ID

    def tearDown(self):
        traceroute.get_my_id = self._orig_get_my_id
        self.conn.close()

    def _inserted(self):
        return self.conn.execute(
            "SELECT from_id, to_id, route, hops, success FROM traceroutes ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def test_incoming_request_is_not_success(self):
        decoded = {
            'portnum': 'TRACEROUTE_APP',
            'traceroute': {'snrTowards': [-71]},
        }
        handled = traceroute.process_traceroute_app(
            {}, '2026-12-11T10:00:00', REMOTE_ID, MY_ID, decoded, self.cur
        )
        self.assertTrue(handled)
        row = self._inserted()
        self.assertEqual(row[0], REMOTE_ID)
        self.assertEqual(row[1], MY_ID)
        self.assertEqual(row[4], 0, 'входящий запрос не может считаться успешным ответом')

    def test_response_is_success(self):
        decoded = {
            'portnum': 'TRACEROUTE_APP',
            'requestId': 668229437,
            'traceroute': {
                'route': [],
                'snrTowards': [18],
                'routeBack': [],
                'snrBack': [-18],
            },
        }
        handled = traceroute.process_traceroute_app(
            {}, '2026-12-11T10:00:01', REMOTE_ID, MY_ID, decoded, self.cur
        )
        self.assertTrue(handled)
        row = self._inserted()
        self.assertEqual(row[0], MY_ID)
        self.assertEqual(row[1], REMOTE_ID)
        self.assertEqual(row[4], 1, 'ответ с request_id должен быть успешным')

    def test_response_uses_separate_forward_and_back_routes(self):
        """Route и routeBack — разные пути, а не зеркало одного и того же."""
        target = '!acaa6d84'
        decoded = {
            'portnum': 'TRACEROUTE_APP',
            'requestId': 1361535385,
            'traceroute': {
                'route': [0xacaa8efc],
                'snrTowards': [23, -70],
                'routeBack': [0xa35a66a4],
                'snrBack': [-76, 4],
            },
        }
        handled = traceroute.process_traceroute_app(
            {}, '2026-12-13T12:34:05', target, MY_ID, decoded, self.cur
        )
        self.assertTrue(handled)
        row = self._inserted()
        self.assertEqual(row[0], MY_ID)
        self.assertEqual(row[1], target)
        route = json.loads(row[2])
        self.assertEqual(route['to'], [MY_ID, '!acaa8efc', target])
        self.assertEqual(route['from'], [target, '!a35a66a4', MY_ID])
        self.assertEqual(route['snr_to'], [23, -70])
        self.assertEqual(route['snr_from'], [-76, 4])

    def test_response_without_route_back_mirrors_forward(self):
        target = '!acaa6d84'
        decoded = {
            'portnum': 'TRACEROUTE_APP',
            'requestId': 1361535386,
            'traceroute': {
                'route': [0xacaa8efc],
                'snrTowards': [23, -70],
            },
        }
        traceroute.process_traceroute_app(
            {}, '2026-12-13T12:34:06', target, MY_ID, decoded, self.cur
        )
        route = json.loads(self._inserted()[2])
        self.assertEqual(route['to'], [MY_ID, '!acaa8efc', target])
        self.assertEqual(route['from'], [target, '!acaa8efc', MY_ID])

    def test_response_with_error_is_failure(self):
        decoded = {
            'portnum': 'TRACEROUTE_APP',
            'requestId': 668229438,
            'routing': {'errorReason': 'NO_RESPONSE'},
            'traceroute': {'snrTowards': [-64]},
        }
        traceroute.process_traceroute_app(
            {}, '2026-12-11T10:00:02', REMOTE_ID, MY_ID, decoded, self.cur
        )
        row = self._inserted()
        self.assertEqual(row[4], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
