"""Тесты фонового получения имён узлов после сброса NodeDB."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import collector


class NodeNameSyncTests(unittest.TestCase):
    def test_placeholder_names_need_sync(self):
        my = '!5139b29b'
        self.assertTrue(collector._node_needs_name_sync('!db579768', '!db579768', None, 1, my))
        self.assertTrue(collector._node_needs_name_sync('!db579768', '!db579768', 'HELTEC_V3', 0, my))
        self.assertTrue(collector._node_needs_name_sync('!db579768', 'Meshtastic 9768', 'UNSET', 0, my))
        self.assertTrue(collector._node_needs_name_sync('!db579768', 'Meshtastic 9768', '', 0, my))

    def test_real_known_node_does_not_need_sync(self):
        my = '!5139b29b'
        self.assertFalse(collector._node_needs_name_sync('!db579768', 'Socnik', 'HELTEC_V3', 0, my))
        self.assertFalse(collector._node_needs_name_sync(my, '!5139b29b', None, 1, my))
        self.assertFalse(collector._node_needs_name_sync('', '', None, 1, my))

    def test_auto_request_marker_is_one_time_and_resets_on_delete(self):
        import node_utils
        node_utils.forget_node_name_auto_requests()
        self.assertFalse(node_utils.node_name_was_auto_requested('!abc'))
        node_utils.mark_node_name_auto_requested('!abc')
        self.assertTrue(node_utils.node_name_was_auto_requested('!abc'))
        node_utils.forget_node_name_auto_requests(['!abc'])
        self.assertFalse(node_utils.node_name_was_auto_requested('!abc'))

    def test_valid_nodeinfo_packet_updates_name_after_auto_request(self):
        import sqlite3
        import node_utils
        conn = sqlite3.connect(':memory:')
        conn.executescript("""
            CREATE TABLE nodes (
                node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
                hw_model TEXT, role TEXT, mac_addr TEXT,
                first_seen TEXT, last_seen TEXT, last_heard INTEGER,
                firmware_version TEXT, public_key TEXT,
                latitude REAL, longitude REAL, altitude INTEGER,
                battery_level INTEGER, voltage REAL,
                channel_utilization REAL, air_util_tx REAL,
                uptime_seconds INTEGER, temperature REAL,
                humidity REAL, pressure REAL, snr REAL,
                hops_away INTEGER, has_hops_away INTEGER,
                temp_name INTEGER DEFAULT 0, favorite INTEGER DEFAULT 0,
                ignored INTEGER DEFAULT 0
            );
            CREATE TABLE certificates (
                node_id TEXT PRIMARY KEY, valid INTEGER, status TEXT,
                public_key TEXT, first_seen TEXT, last_seen TEXT, key_changed INTEGER
            );
            CREATE TABLE node_name_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, node_id TEXT,
                old_name TEXT, new_name TEXT, change_time TEXT
            );
        """)
        conn.execute(
            "INSERT INTO nodes (node_id, long_name, short_name, temp_name, first_seen, last_seen) "
            "VALUES ('!abc12345', '!abc12345', '2345', 1, '2026-12-14T20:00:00', '2026-12-14T20:00:00')"
        )
        conn.commit()
        old_db = collector.db
        old_ws = collector.ws_module
        collector.db = conn
        collector.ws_module = None
        try:
            node_utils.mark_node_name_auto_requested('!abc12345')
            # Пришёл валидный NodeInfo — имя должно обновиться, несмотря на
            # уже выполненный автоматический запрос.
            collector.upsert_node('!abc12345', {
                'longName': 'Socnik', 'shortName': 'Soch',
                'hwModel': 'HELTEC_V3', 'role': 'CLIENT',
            })
            row = conn.execute(
                "SELECT long_name, short_name, hw_model, temp_name FROM nodes WHERE node_id='!abc12345'"
            ).fetchone()
            self.assertEqual(row, ('Socnik', 'Soch', 'HELTEC_V3', 0))

            # Частичный пакет без имени не должен затирать реальное имя.
            collector.upsert_node('!abc12345', {'hwModel': 'UNSET'})
            row = conn.execute(
                "SELECT long_name, short_name, hw_model FROM nodes WHERE node_id='!abc12345'"
            ).fetchone()
            self.assertEqual(row, ('Socnik', 'Soch', 'HELTEC_V3'))
        finally:
            collector.db = old_db
            collector.ws_module = old_ws
            conn.close()

    def test_default_meshtastic_name_is_treated_as_temp(self):
        my = '!5139b29b'
        self.assertTrue(collector.is_default_node_name('!198b75bc', 'Meshtastic 75bc'))
        # Дефолтное "Meshtastic xxxx" — не реальное имя: допустим один автозапрос
        # (повтор блокируется marker-ом в node_utils), но не считаем это реальным именем.
        self.assertTrue(collector._node_needs_name_sync('!198b75bc', 'Meshtastic 75bc', '', 0, my))

    def test_default_name_does_not_overwrite_real_name(self):
        import sqlite3
        conn = sqlite3.connect(':memory:')
        conn.executescript("""
            CREATE TABLE nodes (
                node_id TEXT PRIMARY KEY, long_name TEXT, short_name TEXT,
                hw_model TEXT, role TEXT, mac_addr TEXT,
                first_seen TEXT, last_seen TEXT, last_heard INTEGER,
                firmware_version TEXT, public_key TEXT,
                latitude REAL, longitude REAL, altitude INTEGER,
                battery_level INTEGER, voltage REAL,
                channel_utilization REAL, air_util_tx REAL,
                uptime_seconds INTEGER, temperature REAL,
                humidity REAL, pressure REAL, snr REAL,
                hops_away INTEGER, has_hops_away INTEGER,
                temp_name INTEGER DEFAULT 0, favorite INTEGER DEFAULT 0,
                ignored INTEGER DEFAULT 0
            );
            CREATE TABLE certificates (
                node_id TEXT PRIMARY KEY, valid INTEGER, status TEXT,
                public_key TEXT, first_seen TEXT, last_seen TEXT, key_changed INTEGER
            );
            CREATE TABLE node_name_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, node_id TEXT,
                old_name TEXT, new_name TEXT, change_time TEXT
            );
        """)
        conn.execute(
            "INSERT INTO nodes (node_id, long_name, short_name, hw_model, temp_name, first_seen, last_seen) "
            "VALUES ('!699b8128', 'Волконка-Дольмен', 'VLK', 'HELTEC_V4', 0, '2026-12-14T20:00:00', '2026-12-14T20:00:00')"
        )
        conn.commit()
        old_db = collector.db
        old_ws = collector.ws_module
        collector.db = conn
        collector.ws_module = None
        try:
            collector.upsert_node('!699b8128', {
                'longName': 'Meshtastic 8128', 'shortName': '8128',
                'hwModel': 'HELTEC_V4', 'role': 'CLIENT',
            })
            row = conn.execute(
                "SELECT long_name, short_name, temp_name FROM nodes WHERE node_id='!699b8128'"
            ).fetchone()
            self.assertEqual(row, ('Волконка-Дольмен', 'VLK', 0))
            changes = conn.execute("SELECT COUNT(*) FROM node_name_changes").fetchone()[0]
            self.assertEqual(changes, 0)
        finally:
            collector.db = old_db
            collector.ws_module = old_ws
            conn.close()

if __name__ == '__main__':
    unittest.main(verbosity=2)
