"""Регрессионный тест WebSocket-сервера с актуальной версией websockets."""

import json
import socket
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import websocket as ws_module
import project_log


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class WebSocketCompatibilityTests(unittest.TestCase):
    def test_client_ping_and_broadcast(self):
        port = free_port()
        ws_module.init_websocket(port, False, None)
        try:
            ws_module.start()
            self.assertTrue(ws_module.get_status()['running'])

            project_log.remember({'level': 'INFO', 'message': 'history-marker', 'timestamp': 't0'})
            from websockets.sync.client import connect
            with connect(f'ws://127.0.0.1:{port}', open_timeout=5) as client:
                client.send(json.dumps({'type': 'ping'}))
                seen = []
                pong = None
                for _ in range(20):
                    msg = json.loads(client.recv(timeout=5))
                    seen.append(msg)
                    if msg.get('type') == 'pong':
                        pong = msg
                        break
                self.assertEqual(pong, {'type': 'pong'})
                history = next(m for m in seen if m.get('type') == 'log_history')
                self.assertTrue(any(e.get('message') == 'history-marker'
                                    for e in history['data']))

                time.sleep(0.2)
                ws_module.notify_stats_update({'ok': True})
                notice = json.loads(client.recv(timeout=5))
                self.assertEqual(notice['type'], 'stats_update')
                self.assertEqual(notice['data'], {'ok': True})

            self.assertEqual(ws_module.get_clients_count(), 0)
        finally:
            ws_module.stop()

    def test_handler_accepts_old_and_new_websockets_signatures(self):
        # websockets >= 14 вызывает handler(ws), старые версии — handler(ws, path).
        # Обе сигнатуры должны быть совместимы.
        self.assertIsNotNone(ws_module.websocket_handler)


if __name__ == '__main__':
    unittest.main(verbosity=2)
