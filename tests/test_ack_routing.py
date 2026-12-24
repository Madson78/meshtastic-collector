"""Тесты обработки ACK/NAK из ROUTING_APP (в т.ч. без errorReason)."""

import sqlite3
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ack_nak


class AckRoutingTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.conn.executescript("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, from_id TEXT, to_id TEXT,
                text TEXT, outgoing INTEGER, hops_away INTEGER, channel INTEGER,
                packet_id INTEGER, delivery_status TEXT DEFAULT 'SENT', error_reason TEXT,
                reply_id INTEGER
            );
            CREATE TABLE message_acks (
                id INTEGER PRIMARY KEY AUTOINCREMENT, packet_id INTEGER, node_id TEXT,
                channel_id TEXT, status TEXT, error_reason TEXT, sent_at TEXT, acked_at TEXT
            );
        """)
        self.conn.execute(
            "INSERT INTO messages (ts, from_id, to_id, text, outgoing, channel, packet_id, delivery_status) "
            "VALUES ('2026-12-17T06:57:00', '!5139b29b', '!00a0f5f7', 'test', 1, 0, 555, 'SENDING')"
        )
        self.conn.commit()
        self.notifications = []
        self.iface = object()
        self.lock = threading.RLock()
        ack_nak.init_ack_nak({
            'db': self.conn,
            'db_lock': self.lock,
            'iface_ref': [self.iface],
            'interface_lock': self.lock,
            'websocket': type('WS', (), {
                'notify_message_status': lambda _self, data: self.notifications.append(data)
            })(),
            'get_my_id': lambda: '!5139b29b',
            'debug_packets': False,
            'debug_outgoing': False,
        })
        ack_nak.configure(timeout_seconds=30)
        self.old_max_lifetime = ack_nak.MAX_PENDING_LIFETIME

    def tearDown(self):
        ack_nak.MAX_PENDING_LIFETIME = self.old_max_lifetime
        ack_nak.clear_all_pending()
        self.conn.close()

    def test_routing_ack_without_error_reason_marks_ack(self):
        ack_nak.register_pending_ack(
            request_id=1156384913, packet_id=555, dest='!00a0f5f7',
            channel_id='!00a0f5f7', message_id=1,
        )
        # В 2.8 errorReason=NONE может быть опущен в MessageToDict — это ACK.
        # requestId лежит в decoded.requestId, а не внутри routing.
        ack_nak.on_ack_nak({
            'fromId': '!00a0f5f7', 'from': 0x00a0f5f7,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 1156384913, 'routing': {}},
        })
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'ACK')
        self.assertEqual(len(self.notifications), 1)
        self.assertEqual(self.notifications[0]['status'], 'ACK')
        self.assertEqual(ack_nak.get_pending_count(), 0)
        saved = self.conn.execute(
            "SELECT status FROM message_acks WHERE packet_id=555"
        ).fetchone()
        self.assertEqual(saved[0], 'ACK')

    def test_implicit_ack_then_recipient_ack_upgrades_status(self):
        ack_nak.register_pending_ack(
            request_id=777, packet_id=555, dest='!00a0f5f7',
            channel_id='!00a0f5f7', message_id=1,
        )
        # Локальный implicit ACK (кто-то ретранслировал наш пакет).
        ack_nak.on_ack_nak({
            'fromId': '!5139b29b', 'from': 0x5139b29b,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 777, 'routing': {'errorReason': 'NONE'}},
        })
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'IMPLICIT_ACK')
        self.assertEqual(self.notifications[0]['status'], 'IMPLICIT_ACK')
        self.assertEqual(ack_nak.get_pending_count(), 1, 'после implicit ACK ждём подтверждение получателя')

        # Реальный ACK от получателя обновляет статус до ACK.
        ack_nak.on_ack_nak({
            'fromId': '!00a0f5f7', 'from': 0x00a0f5f7,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 777, 'routing': {'errorReason': 'NONE'}},
        })
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'ACK')
        self.assertEqual(self.notifications[-1]['status'], 'ACK')
        self.assertEqual(ack_nak.get_pending_count(), 0)

    def test_unmatched_ack_is_counted(self):
        # ACK на пакеты, отправленные не через интерфейс, не должен
        # изменять статусы сообщений, но считается в статистике.
        ack_nak.on_ack_nak({
            'fromId': '!5139b29b', 'from': 0x5139b29b,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 1751755014,
                        'routing': {'errorReason': 'NONE'}},
        })
        stats = ack_nak.get_ack_stats()
        self.assertEqual(stats['unmatched_acks'], 1)
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'SENDING')
        self.assertEqual(self.notifications, [])

    def test_routing_nak(self):
        ack_nak.register_pending_ack(
            request_id=888, packet_id=555, dest='!00a0f5f7',
            channel_id='!00a0f5f7', message_id=1,
        )
        ack_nak.on_ack_nak({
            'fromId': '!00a0f5f7', 'from': 0x00a0f5f7,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 888, 'routing': {'errorReason': 'MAX_RETRANSMIT'}},
        })
        row = self.conn.execute(
            "SELECT delivery_status, error_reason FROM messages WHERE packet_id=555"
        ).fetchone()
        self.assertEqual(row[0], 'NAK')
        self.assertIn('MAX_RETRANSMIT', row[1])


    def test_implicit_ack_is_not_overwritten_by_timeout(self):
        ack_nak.register_pending_ack(
            request_id=999, packet_id=555, dest='!00a0f5f7',
            channel_id='!00a0f5f7', message_id=1,
        )
        ack_nak.on_ack_nak({
            'fromId': '!5139b29b', 'from': 0x5139b29b,
            'toId': '!5139b29b', 'to': 0x5139b29b,
            'decoded': {'portnum': 'ROUTING_APP', 'requestId': 999, 'routing': {'errorReason': 'NONE'}},
        })
        # Прошло больше обычного таймаута, но меньше MAX_PENDING_LIFETIME:
        # статус остаётся IMPLICIT_ACK, ожидание получателя продолжается.
        with ack_nak._pending_lock:
            ack_nak._pending_acks[999]['registered_at'] = time.time() - 40
        ack_nak.check_timeout_pending_acks()
        self.assertEqual(ack_nak.get_pending_count(), 1)
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'IMPLICIT_ACK')
        # После MAX_PENDING_LIFETIME pending очищается, но статус не становится TIMEOUT/STALE.
        ack_nak.MAX_PENDING_LIFETIME = 10
        with ack_nak._pending_lock:
            ack_nak._pending_acks[999]['registered_at'] = time.time() - 20
        ack_nak.check_timeout_pending_acks()
        self.assertEqual(ack_nak.get_pending_count(), 0)
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=555"
        ).fetchone()[0]
        self.assertEqual(status, 'IMPLICIT_ACK')


    def test_timeout_does_not_downgrade_delivered_message(self):
        self.conn.execute(
            "INSERT INTO messages (ts, from_id, to_id, text, outgoing, packet_id, delivery_status) "
            "VALUES ('2026-12-23 10:00:00', '!5139b29b', '!00a0f5f7', 'hi', 1, 777, 'DELIVERED')"
        )
        self.conn.commit()
        changed = ack_nak.update_message_status_in_db(
            packet_id=777, status='TIMEOUT', error_reason='No ACK received'
        )
        self.assertFalse(changed)
        status = self.conn.execute(
            "SELECT delivery_status FROM messages WHERE packet_id=777"
        ).fetchone()[0]
        self.assertEqual(status, 'DELIVERED')

if __name__ == '__main__':
    unittest.main(verbosity=2)
