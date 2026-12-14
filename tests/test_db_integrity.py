"""Тесты проверки целостности SQLite-базы."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db_integrity import check_db_integrity


class DbIntegrityTests(unittest.TestCase):
    def test_missing_database_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, detail = check_db_integrity(os.path.join(tmp, "new.db"))
        self.assertTrue(ok)
        self.assertIn("not found", detail)

    def test_valid_database_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ok.db")
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO t (value) VALUES ('x')")
            conn.commit()
            conn.close()
            ok, detail = check_db_integrity(path)
        self.assertTrue(ok)
        self.assertEqual(detail, "ok")

    def test_corrupt_database_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "broken.db")
            with open(path, "wb") as f:
                f.write(b"this is definitely not a sqlite database")
            ok, detail = check_db_integrity(path)
        self.assertFalse(ok)
        self.assertTrue(detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
