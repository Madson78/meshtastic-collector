"""Тесты ручного запроса NeighborInfo (POST /api/nodes/neighbor_info)."""

import io
import json
import sys
import threading
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import api


class NeighborInfoApiTests(unittest.TestCase):
    def setUp(self):
        self._old = (
            api.iface_ref, api.interface_lock, api.node_utils,
            api.discovery_module, api._neighbor_request_times,
        )
        self.iface = types.SimpleNamespace(myInfo=types.SimpleNamespace(my_node_num=1))
        api.iface_ref = [self.iface]
        api.interface_lock = threading.RLock()
        self.sent = []
        self.fake_node_utils = types.SimpleNamespace(
            send_neighbor_info_request=lambda iface, node_id: (
                self.sent.append((iface, node_id)) or {'success': True, 'packet_id': 123}
            )
        )
        api.node_utils = self.fake_node_utils
        api.discovery_module = None
        api._neighbor_request_times = {}

    def tearDown(self):
        (api.iface_ref, api.interface_lock, api.node_utils,
         api.discovery_module, api._neighbor_request_times) = self._old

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

    def _call(self, body):
        h = self.Handler('/api/nodes/neighbor_info', body)
        h._handle_node_neighbor_info()
        return h.result

    def test_sends_request_and_enforces_cooldown(self):
        data, code = self._call({'node_id': '!acaa6d84'})
        self.assertEqual(code, 200)
        self.assertTrue(data['ok'])
        self.assertEqual(data['node_id'], '!acaa6d84')
        self.assertEqual(data['packet_id'], 123)
        self.assertEqual(self.sent, [(self.iface, '!acaa6d84')])

        data2, code2 = self._call({'node_id': '!acaa6d84'})
        self.assertEqual(code2, 429)
        self.assertFalse(data2['ok'])
        self.assertGreater(data2['retry_after'], 0)
        self.assertEqual(len(self.sent), 1)
        # Другой узел можно запросить сразу.
        data3, code3 = self._call({'node_id': '!11112222'})
        self.assertEqual(code3, 200)
        self.assertEqual(len(self.sent), 2)

    def test_validation_and_offline(self):
        data, code = self._call({'node_id': ''})
        self.assertEqual(code, 400)
        data, code = self._call({'node_id': '!zzzz'})
        self.assertEqual(code, 400)
        api.iface_ref = [None]
        data, code = self._call({'node_id': '!acaa6d84'})
        self.assertEqual(code, 503)
        self.assertFalse(data['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
