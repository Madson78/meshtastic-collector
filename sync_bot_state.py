#!/usr/bin/env python3
"""Синхронизация bot_state.json с фактическими ID сообщений в БД.

Офсет каждого чата выставляется в MAX(id) сообщений этого чата:
бот не будет повторно обрабатывать старые сообщения после перезапуска.
"""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import app_config

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def collect_offsets(db_path):
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT from_id FROM messages WHERE outgoing=1 ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        my_id = row[0] if row else None

        broadcast = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM messages "
            "WHERE (to_id IN ('broadcast', '^all', '') OR to_id IS NULL) "
            "AND (channel = 0 OR channel IS NULL)"
        ).fetchone()[0]

        channels = {
            str(r[0]): r[1]
            for r in conn.execute(
                "SELECT channel, MAX(id) FROM messages WHERE channel > 0 GROUP BY channel"
            )
        }

        private = {}
        if my_id:
            for peer, max_id in conn.execute(
                "SELECT CASE WHEN from_id=? THEN to_id ELSE from_id END AS peer, MAX(id) "
                "FROM messages WHERE (from_id=? OR to_id=?) "
                "AND to_id NOT IN ('broadcast', '^all', '') AND to_id IS NOT NULL "
                "AND (channel = 0 OR channel IS NULL) GROUP BY peer",
                (my_id, my_id, my_id),
            ):
                if peer and peer != my_id:
                    private[peer] = max_id

        return {
            'broadcast_last_id': broadcast,
            'channels': channels,
            'private': private,
        }
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=app_config.get_db_path())
    parser.add_argument('--state', default=os.path.join(BASE_DIR, 'bot_state.json'))
    parser.add_argument('--out', default=None, help='куда записать (по умолчанию --state)')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    if not os.path.exists(args.db):
        print(f'БД не найдена: {args.db}', file=sys.stderr)
        return 1

    old = {}
    if os.path.exists(args.state):
        try:
            with open(args.state, encoding='utf-8') as f:
                old = json.load(f) or {}
        except (OSError, ValueError) as e:
            print(f'Не удалось прочитать {args.state}: {e}', file=sys.stderr)
            return 1

    actual = collect_offsets(args.db)

    print(f'БД: {args.db}')
    print(f'  broadcast: {old.get("broadcast_last_id", 0)} -> {actual["broadcast_last_id"]}')
    for group in ('channels', 'private'):
        previous = old.get(group) or {}
        keys = sorted(set(previous) | set(actual[group]))
        for key in keys:
            before, after = previous.get(key, 0), actual[group].get(key, 0)
            if before != after:
                print(f'  {group}[{key}]: {before} -> {after}')

    if args.dry_run:
        print('dry-run: файл не изменён')
        return 0

    out = Path(args.out or args.state)
    tmp = out.with_suffix(out.suffix + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(actual, f, indent=2)
    os.replace(tmp, out)
    print(f'Сохранено: {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
