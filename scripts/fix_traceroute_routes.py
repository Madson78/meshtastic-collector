#!/usr/bin/env python3
"""Исправляет направления в уже сохранённых traceroute.

Раньше route.to и route.from строились из одного списка (routeBack или route),
поэтому «ДО» и «ОТ» были зеркалом одного и того же пути, а у ответов «ДО»
начиналось с цели, а не с инициатора запроса.

Скрипт по возможности пересобирает маршруты из сырых пакетов
(packets.raw → decoded.traceroute), а для записей без пакета просто
разворачивает зеркальные to/from.

По умолчанию показывает, что будет изменено. Применить: --apply.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import app_config
import traceroute


def load_packet_trace(conn, row_ts, row_from, row_to):
    """Ищет сырой traceroute-пакет, по которому была создана запись."""
    cursor = conn.execute(
        "SELECT raw FROM packets WHERE portnum='TRACEROUTE_APP' AND ts=?",
        (row_ts,),
    )
    for (raw,) in cursor.fetchall():
        try:
            packet = json.loads(raw)
        except (TypeError, ValueError):
            continue
        decoded = packet.get('decoded') or {}
        if 'traceroute' not in decoded:
            continue
        packet_from = packet.get('fromId') or row_from
        packet_to = packet.get('toId') or row_to
        # Предпочитаем пакет, относящийся к тем же узлам (в любую сторону).
        if {packet_from, packet_to} == {row_from, row_to}:
            return packet
    return None


def rebuild_from_packet(packet):
    """Возвращает (source_id, dest_id, route_obj) по сырому пакету."""
    decoded = packet.get('decoded') or {}
    trace = decoded.get('traceroute') or {}
    route = [traceroute._hop_id(hop) for hop in trace.get('route', [])]
    route_back = [traceroute._hop_id(hop) for hop in trace.get('routeBack', [])]
    snr_to = trace.get('snrTowards', [])
    snr_from = trace.get('snrBack', [])

    is_response = bool(decoded.get('requestId'))
    if is_response:
        source_id, dest_id = packet.get('toId'), packet.get('fromId')
    else:
        source_id, dest_id = packet.get('fromId'), packet.get('toId')

    if not source_id or not dest_id:
        return None

    if route or route_back:
        route_to = traceroute._build_route(source_id, route, dest_id)
        if route_back:
            route_from = traceroute._build_route(dest_id, route_back, source_id)
        else:
            route_from = list(reversed(route_to))
    else:
        route_to = [source_id, dest_id]
        route_from = [dest_id, source_id]

    return source_id, dest_id, {
        'to': route_to,
        'from': route_from,
        'snr_to': snr_to,
        'snr_from': snr_from,
    }


def swap_mirrored(route_obj):
    """Разворачивает to/from у старых зеркальных записей."""
    route = dict(route_obj)
    route['to'], route['from'] = route.get('from', []), route.get('to', [])
    route['snr_to'], route['snr_from'] = route.get('snr_from', []), route.get('snr_to', [])
    return route


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true', help='записать изменения в БД')
    parser.add_argument('--db', default=app_config.get_db_path(), help='путь к БД')
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    rows = conn.execute(
        "SELECT id, ts, from_id, to_id, route, hops, success FROM traceroutes ORDER BY id"
    ).fetchall()

    changed = 0
    for row_id, ts, row_from, row_to, raw_route, hops, success in rows:
        try:
            route = json.loads(raw_route) if isinstance(raw_route, str) else raw_route
        except (TypeError, ValueError):
            continue
        if not isinstance(route, dict):
            continue

        packet = load_packet_trace(conn, ts, row_from, row_to)
        if packet is not None:
            rebuilt = rebuild_from_packet(packet)
            if not rebuilt:
                continue
            new_from, new_to, new_route = rebuilt
        else:
            to_route = route.get('to') or []
            from_route = route.get('from') or []
            if not (to_route and from_route and
                    to_route[0] == row_to and from_route[0] == row_from and
                    row_from != row_to):
                print(f'#{row_id}: без пакета, направление уже верное — пропуск')
                continue
            new_from, new_to = row_from, row_to
            new_route = swap_mirrored(route)

        new_hops = max(0, len(new_route.get('to') or []) - 2)
        new_raw = json.dumps(new_route, ensure_ascii=False)
        if (new_from, new_to, new_raw, new_hops) == (row_from, row_to, raw_route, hops):
            continue

        print(f'#{row_id}: {row_from} → {row_to}  ==>  {new_from} → {new_to}')
        print(f'   ДО:  {" → ".join(new_route.get("to") or [])}')
        print(f'   ОТ:  {" → ".join(new_route.get("from") or [])}')
        if args.apply:
            conn.execute(
                "UPDATE traceroutes SET from_id=?, to_id=?, route=?, hops=? WHERE id=?",
                (new_from, new_to, new_raw, new_hops, row_id),
            )
        changed += 1

    if args.apply:
        conn.commit()
    conn.close()

    action = 'исправлено' if args.apply else 'будет исправлено'
    print(f'\n{action}: {changed}')
    if not args.apply and changed:
        print('Повторите с --apply, чтобы записать изменения.')


if __name__ == '__main__':
    main()
