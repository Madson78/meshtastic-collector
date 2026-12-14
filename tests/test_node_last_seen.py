"""Тесты сохранения реального времени последнего приёма узла (lastHeard)."""

import sqlite3
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import collector


NODE = '!00a0f5f7'
OLD = '2026-12-10T07:00:00'
RECENT = '2026-12-10T10:00:00'


def epoch(iso):
    return int(datetime.fromisoformat(iso).timestamp())


class NodeLastSeenTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute("""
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
            )
        """)
        self.conn.execute("""
            CREATE TABLE certificates (
                node_id TEXT PRIMARY KEY, valid INTEGER, status TEXT,
                public_key TEXT, first_seen TEXT, last_seen TEXT, key_changed INTEGER
            )
        """)
        self.conn.execute(
            "INSERT INTO nodes (node_id, long_name, short_name, first_seen, last_seen, last_heard) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (NODE, 'SCH4', 'SCH4', OLD, RECENT, epoch(RECENT)),
        )
        self.conn.commit()
        self._old_db = collector.db
        collector.db = self.conn

    def tearDown(self):
        collector.db = self._old_db
        self.conn.close()

    def _row(self):
        return self.conn.execute(
            "SELECT last_seen, last_heard FROM nodes WHERE node_id=?", (NODE,)
        ).fetchone()

    def test_last_heard_conversion(self):
        self.assertEqual(collector.last_heard_to_iso(epoch(RECENT)), RECENT)
        self.assertIsNone(collector.last_heard_to_iso(None))
        self.assertIsNone(collector.last_heard_to_iso('not-a-number'))
        self.assertIsNone(collector.last_heard_to_iso(0))

    def test_ensure_node_exists_keeps_seen_when_device_heard_is_older(self):
        collector.ensure_node_exists(NODE, last_heard=epoch(OLD))
        seen, heard = self._row()
        self.assertEqual(seen, RECENT)
        self.assertEqual(heard, epoch(RECENT))

    def test_ensure_node_exists_advances_seen_when_device_heard_is_newer(self):
        newer = '2026-12-10T11:00:00'
        collector.ensure_node_exists(NODE, last_heard=epoch(newer))
        seen, heard = self._row()
        self.assertEqual(seen, newer)
        self.assertEqual(heard, epoch(newer))

    def test_upsert_node_does_not_reset_seen_on_reconnect(self):
        collector.upsert_node(
            NODE,
            {'longName': 'SCH4', 'shortName': 'SCH4', 'hwModel': 'HELTEC_V4', 'role': 'CLIENT'},
            last_heard=epoch(OLD),
        )
        seen, heard = self._row()
        self.assertEqual(seen, RECENT)
        self.assertEqual(heard, epoch(RECENT))

    def test_update_node_last_seen_stores_rx_time(self):
        collector.update_node_last_seen(NODE, epoch(OLD))
        seen, heard = self._row()
        self.assertEqual(seen, RECENT)
        self.assertEqual(heard, epoch(RECENT))


if __name__ == '__main__':
    unittest.main(verbosity=2)
