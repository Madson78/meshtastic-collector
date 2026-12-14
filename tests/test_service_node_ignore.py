"""Тесты игнорирования служебных узлов (например !00000001 / 0001)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app_config
import api


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *args, **kwargs):
        return self

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, rows):
        self.cursor_obj = FakeCursor(rows)

    def cursor(self):
        return self.cursor_obj


class ServiceNodeIgnoreTests(unittest.TestCase):
    def test_service_node_id_is_detected(self):
        self.assertTrue(app_config.is_ignored_service_node('!00000001'))
        self.assertTrue(app_config.is_ignored_service_node('!00000001'.upper()))
        self.assertTrue(app_config.is_ignored_service_node(' !00000001 '))
        self.assertFalse(app_config.is_ignored_service_node('!5139b29b'))
        self.assertFalse(app_config.is_ignored_service_node(''))
        self.assertFalse(app_config.is_ignored_service_node(None))

    def test_nodes_api_skips_service_node(self):
        def row(node_id, long_name, short_name):
            data = [None] * 26
            data[0] = node_id
            data[1] = long_name
            data[2] = short_name
            data[3] = 'HELTEC_V4'
            data[4] = 'CLIENT'
            data[5] = '2026-12-14T12:00:00'
            data[6] = None
            data[23] = '2026-12-14T11:00:00'
            data[24] = 0
            data[25] = 0
            return data

        old_get_db = api.get_db_connection
        old_ensure = api.ensure_extra_columns
        api.get_db_connection = lambda: FakeConn([
            row('!00000001', '!00000001', '0001'),
            row('!5139b29b', 'Mesh_v4(SCH3)', 'SCH3'),
        ])
        api.ensure_extra_columns = lambda conn: None
        try:
            handler = api.ApiHandler.__new__(api.ApiHandler)
            handler.result = None
            handler._json = lambda data, code=200: setattr(handler, 'result', (data, code))
            handler._handle_nodes()
            data, code = handler.result
        finally:
            api.get_db_connection = old_get_db
            api.ensure_extra_columns = old_ensure

        self.assertEqual(code, 200)
        ids = [n['id'] for n in data]
        self.assertNotIn('!00000001', ids)
        self.assertIn('!5139b29b', ids)


if __name__ == '__main__':
    unittest.main(verbosity=2)
