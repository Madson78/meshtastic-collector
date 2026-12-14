#!/usr/bin/env python3
"""Подготовка БД к смене node ID при обновлении до firmware 2.8.

2.8 выводит node ID из публичного ключа, поэтому старые записи остаются
в nodes и мешают аналитике. Скрипт показывает давних «призраков» и,
с явным флагом --apply, удаляет их после сохранения копии БД.
"""

import argparse
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import app_config

TABLES_BY_NODE = {
    'messages': ('(from_id=? OR to_id=?)', lambda n: (n, n)),
    'packets': ('(from_id=? OR to_id=?)', lambda n: (n, n)),
    'traceroutes': ('(from_id=? OR to_id=?)', lambda n: (n, n)),
    'positions': ('node_id=?', lambda n: (n,)),
    'telemetry': ('node_id=?', lambda n: (n,)),
    'certificates': ('node_id=?', lambda n: (n,)),
    'network_stats': ('node_id=?', lambda n: (n,)),
    'node_name_changes': ('node_id=?', lambda n: (n,)),
    'last_read': ('node_id=?', lambda n: (n,)),
    'message_acks': ('node_id=?', lambda n: (n,)),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=app_config.get_db_path())
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup-dir', default='backups')
    args = parser.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f'БД не найдена: {db}', file=sys.stderr)
        return 1

    cutoff = (datetime.now() - timedelta(days=args.days)).isoformat(timespec='seconds')
    conn = sqlite3.connect(db, timeout=30)
    rows = conn.execute(
        "SELECT node_id, long_name, short_name, last_seen FROM nodes "
        "WHERE last_seen IS NOT NULL AND last_seen < ? ORDER BY last_seen",
        (cutoff,),
    ).fetchall()

    if not rows:
        print(f'Узлов старше {args.days} дней нет')
        conn.close()
        return 0

    print(f'Кандидаты на удаление (не слышны с {cutoff}):')
    for node_id, long_name, short_name, last_seen in rows:
        print(f'  {node_id:12} {long_name or short_name or "?"}  last_seen={last_seen}')

    if not args.apply:
        print('\nДействие не выполнено. Повторите с --apply для удаления.')
        conn.close()
        return 0

    backup_dir = Path(args.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f'{db.name}.{datetime.now():%Y%m%d-%H%M%S}.db'
    target = sqlite3.connect(backup_path)
    conn.backup(target)
    target.close()
    print(f'\nКопия БД: {backup_path}')

    with conn:
        for node_id, _, _, _ in rows:
            for table, (where, params) in TABLES_BY_NODE.items():
                try:
                    conn.execute(f'DELETE FROM {table} WHERE {where}', params(node_id))
                except sqlite3.Error as e:
                    print(f'  ⚠️ {table}: {e}')
            conn.execute('DELETE FROM nodes WHERE node_id=?', (node_id,))

    print(f'Удалено узлов: {len(rows)}')
    conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
