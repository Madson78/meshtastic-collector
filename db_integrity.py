"""Проверка целостности SQLite-базы при запуске."""

import os
import sqlite3
from typing import Tuple


def check_db_integrity(path: str) -> Tuple[bool, str]:
    """Быстро проверяет БД через PRAGMA quick_check.

    Возвращает (True, "ok") для новой/исправной базы и
    (False, описание ошибки) для повреждённой.
    """
    if not os.path.exists(path):
        return True, "database not found (will be created)"

    try:
        conn = sqlite3.connect(path, timeout=5.0)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        return False, str(e)

    problems = [str(row[0]) for row in rows if row and str(row[0]) != "ok"]
    if problems:
        return False, "; ".join(problems[:10])
    if not rows:
        return False, "empty quick_check result"
    return True, "ok"
