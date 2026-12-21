"""Регрессия: бот не должен брать устаревший traceroute по локальному времени."""

import json
import os
import sqlite3
import sys
import tempfile
import time as real_time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bot


NODE = '!00a0f5f7'


class FakeTime:
    def time(self):
        return real_time.monotonic()

    def sleep(self, seconds):
        pass


class BotTracerouteTimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'bot.db')
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            CREATE TABLE traceroutes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                route TEXT, hops INTEGER, success INTEGER DEFAULT 1)
        """)
        conn.commit()
        conn.close()

        self._old_db_path = bot.DB_PATH
        self._old_available = bot.is_db_available
        self._old_running = bot._bot_running
        self._old_time = bot.time
        bot.DB_PATH = self.db_path
        bot.is_db_available = lambda: True
        bot._bot_running = True
        bot.time = FakeTime()

    def tearDown(self):
        bot.DB_PATH = self._old_db_path
        bot.is_db_available = self._old_available
        bot._bot_running = self._old_running
        bot.time = self._old_time
        self.tmp.cleanup()

    def test_old_traceroute_is_ignored(self):
        old_ts = (datetime.now() - timedelta(minutes=10)).isoformat(timespec='seconds')
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success) VALUES (?,?,?,?,?,1)",
            (old_ts, NODE, '!5139b29b', json.dumps({'to': [NODE, '!5139b29b'], 'from': []}), 0),
        )
        conn.commit()
        conn.close()

        result = bot.wait_for_traceroute(NODE, timeout=1)
        self.assertIsNone(result, 'старый traceroute не должен считаться ответом на свежий ping')

    def test_fresh_traceroute_is_returned(self):
        fresh_ts = datetime.now().isoformat(timespec='seconds')
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success) VALUES (?,?,?,?,?,1)",
            (fresh_ts, NODE, '!5139b29b', json.dumps({'to': [NODE, '!5139b29b'], 'from': []}), 0),
        )
        conn.commit()
        conn.close()

        result = bot.wait_for_traceroute(NODE, timeout=2)
        self.assertIsNotNone(result)
        self.assertEqual(result['from_id'], NODE)

    def test_format_timestamp_is_human_readable(self):
        self.assertEqual(bot.format_timestamp('2026-12-12T23:21:45'), '23.21.45 12.12.2026')
        self.assertEqual(bot.format_timestamp('2026-12-12 23:21:45'), '23.21.45 12.12.2026')
        self.assertEqual(bot.format_timestamp(''), '')

    def test_info_contains_both_directions(self):
        """Ответ бота: 3 строки — Pong со временем, маршрут ДО и ОТ."""
        old_short = bot.get_short_node_name
        bot.get_short_node_name = lambda node: node[-4:]
        try:
            row = {
                'route': json.dumps({
                    'to': ['!5139b29b', '!acaa8efc', '!acaa6d84'],
                    'from': ['!acaa6d84', '!a35a66a4', '!5139b29b'],
                    'snr_to': [23, -70],
                    'snr_from': [-76, 4],
                }),
                'ts': '2026-12-13T12:34:05',
            }
            info = bot.get_traceroute_info_from_row(row)
        finally:
            bot.get_short_node_name = old_short

        self.assertEqual(len(info.splitlines()), 2, 'маршрут должен быть в две строки')
        self.assertIn('ДО (1): 8efc', info)
        self.assertIn('ОТ (1): 66a4', info)

        template = bot.DEFAULT_BOT_CONFIG['rules']['ping']['response_template']
        response = template.format(
            route_info=info,
            time=bot.format_timestamp(row['ts']),
        )
        lines = response.splitlines()
        self.assertEqual(len(lines), 3, 'сообщение бота должно быть из трёх строк')
        self.assertIn('12.34.05 13.12.2026', lines[0])
        self.assertIn('ДО (1): 8efc', lines[1])
        self.assertIn('ОТ (1): 66a4', lines[2])
        self.assertLessEqual(len(response.encode('utf-8')), 200)

    def test_info_direct_connection_both_directions(self):
        old_short = bot.get_short_node_name
        bot.get_short_node_name = lambda node: node[-4:]
        try:
            row = {
                'route': json.dumps({
                    'to': ['!5139b29b', '!00a0f5f7'],
                    'from': ['!00a0f5f7', '!5139b29b'],
                }),
                'ts': '2026-12-13T12:41:57',
            }
            info = bot.get_traceroute_info_from_row(row)
        finally:
            bot.get_short_node_name = old_short

        self.assertEqual(len(info.splitlines()), 2)
        self.assertIn('ДО (0): прямо', info)
        self.assertIn('ОТ (0): прямо', info)

    def test_info_shows_missing_back_route(self):
        old_short = bot.get_short_node_name
        bot.get_short_node_name = lambda node: node[-4:]
        try:
            row = {
                'route': json.dumps({
                    'to': ['!5139b29b', '!acaa8efc', '!acaa6d84'],
                    'from': [],
                }),
                'ts': '2026-12-13T12:34:05',
            }
            info = bot.get_traceroute_info_from_row(row)
        finally:
            bot.get_short_node_name = old_short

        self.assertEqual(len(info.splitlines()), 2)
        self.assertIn('ДО (1): 8efc', info)
        self.assertIn('ОТ: нет данных', info)

    def test_long_route_keeps_all_nodes(self):
        """Длинный маршрут отправляется несколькими сообщениями без потери узлов."""
        old_short = bot.get_short_node_name
        bot.get_short_node_name = lambda node: node[-6:]
        try:
            long_route = ['!5139b29b'] + [f'!0000000{i}' for i in range(6)] + ['!acaa6d84']
            row = {
                'route': json.dumps({'to': long_route, 'from': list(reversed(long_route))}),
                'ts': '2026-12-13T12:34:05',
            }
            info = bot.get_traceroute_info_from_row(row)
        finally:
            bot.get_short_node_name = old_short

        self.assertIn('ДО (6):', info)
        self.assertIn('ОТ (6):', info)
        self.assertNotIn('…', info, 'маршрут не должен сокращаться многоточием')
        for i in range(6):
            self.assertIn(f'00000{i}', info)

        template = bot.DEFAULT_BOT_CONFIG['rules']['ping']['response_template']
        response = template.format(
            route_info=info,
            time=bot.format_timestamp(row['ts']),
        )
        parts = bot.split_message_utf8(response, 200)
        self.assertGreater(len(parts), 1, 'длинный ответ должен делиться на сообщения')
        for part in parts:
            self.assertLessEqual(len(part.encode('utf-8')), 200)
        joined = ''.join(parts)
        for i in range(6):
            self.assertIn(f'00000{i}', joined)

    def test_split_message_utf8_is_lossless(self):
        text = '🏓 Pong\n' + ' → '.join(f'node{i:02d}' for i in range(30))
        parts = bot.split_message_utf8(text, 80)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part.encode('utf-8')), 80)
            part.encode('utf-8')
        joined = ''.join(parts)
        for i in range(30):
            self.assertIn(f'node{i:02d}', joined)

    def test_truncate_message_utf8_keeps_valid_utf8(self):
        text = '🏓 Pong! ' + 'Привет ' * 40
        truncated = bot.truncate_message_utf8(text, 200)
        self.assertLessEqual(len(truncated.encode('utf-8')), 200)
        truncated.encode('utf-8')  # не должен бросать UnicodeEncodeError
        self.assertTrue(truncated.endswith('…'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
