"""Тесты очереди отправки сообщений (интервал 2 секунды между отправками)."""

import sqlite3
import sys
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import message_queue
import collector


class SendQueueTests(unittest.TestCase):
    def setUp(self):
        self.q = message_queue.SendQueue(min_interval=0.2, name='TestSendQueue')

    def tearDown(self):
        self.q.stop()

    def test_default_interval_matches_firmware_limit(self):
        self.assertEqual(message_queue.default_queue.min_interval, 2.0)

    def test_first_send_is_immediate_and_order_is_kept(self):
        stamps = []
        lock = threading.Lock()

        def job(number):
            def send():
                with lock:
                    stamps.append((number, time.monotonic()))
                return {'ok': True, 'number': number}
            return send

        results = [self.q.enqueue(job(i)) for i in range(3)]

        with lock:
            ordered = sorted(stamps)
        self.assertEqual([n for n, _ in ordered], [0, 1, 2])
        self.assertEqual([r['number'] for r in results], [0, 1, 2])
        self.assertLess(self.q.status()['since_last_send'], 0.1)

        gaps = [ordered[i + 1][1] - ordered[i][1] for i in range(2)]
        for gap in gaps:
            self.assertGreaterEqual(gap, 0.2 - 0.02)

    def test_no_wait_returns_immediately(self):
        finished = threading.Event()
        started = time.monotonic()

        def job():
            time.sleep(0.25)
            finished.set()
            return {'ok': True}

        result = self.q.enqueue(job, wait=False)
        elapsed = time.monotonic() - started

        self.assertTrue(result['queued'])
        self.assertLess(elapsed, 0.1)
        self.assertTrue(finished.wait(2))

    def test_job_exception_is_returned_as_error(self):
        def job():
            raise RuntimeError('send failed')

        result = self.q.enqueue(job)
        self.assertFalse(result['ok'])
        self.assertIn('send failed', result['error'])

    def test_status_reports_queue_state(self):
        status = self.q.status()
        self.assertFalse(status['running'])
        self.assertEqual(status['queued'], 0)
        self.assertEqual(status['min_interval'], 0.2)


class QueuedMessageTimestampTests(unittest.TestCase):
    """Отправленная через очередь запись должна иметь время самой отправки."""

    def setUp(self):
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                text TEXT, outgoing INTEGER, hops_away INTEGER, channel INTEGER,
                packet_id INTEGER, delivery_status TEXT, reply_id INTEGER)
        """)
        self.conn.commit()
        self._old_db = collector.db
        self._old_iface = collector.iface_ref[0]
        self._old_get_my_id = collector.get_my_id
        self._old_queue = collector.message_queue.default_queue
        collector.db = self.conn
        packet = type('Packet', (), {'id': 12345})()
        collector.iface_ref[0] = type('Iface', (), {
            'sendText': lambda *args, **kwargs: packet,
            'myInfo': type('MyInfo', (), {'my_node_num': 0x5139b29b})(),
        })()
        collector.get_my_id = lambda: '!5139b29b'
        collector.message_queue.default_queue = message_queue.SendQueue(min_interval=0.1)

    def tearDown(self):
        collector.db = self._old_db
        collector.iface_ref[0] = self._old_iface
        collector.get_my_id = self._old_get_my_id
        collector.message_queue.default_queue = self._old_queue
        self.conn.close()

    def test_message_ts_is_time_of_send_not_of_enqueue(self):
        before = datetime.now().isoformat(timespec='seconds')
        result = collector.send_text_with_ack('тест', 'broadcast', want_ack=False)
        self.assertTrue(result['ok'])
        row = self.conn.execute("SELECT ts FROM messages ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.assertGreaterEqual(row[0], before)

    def test_utf8_byte_limit(self):
        # 100 кириллических символов = 200 байт UTF-8: допустимо.
        ok_result = collector._send_text_now('я' * 100, 'broadcast', want_ack=False)
        self.assertTrue(ok_result.get('ok'))
        # 101 символ = 202 байта: должно быть отклонено.
        too_long = collector._send_text_now('я' * 101, 'broadcast', want_ack=False)
        self.assertFalse(too_long.get('ok'))
        self.assertIn('200 bytes', too_long.get('error', ''))


if __name__ == '__main__':
    unittest.main(verbosity=2)
