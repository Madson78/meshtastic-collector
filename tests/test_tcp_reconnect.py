"""Тесты устойчивости TCP-интерфейса при обрыве/реконнекте."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

from meshtastic.tcp_interface import TCPInterface


class FakeSocket:
    def __init__(self, data=b'', error=None):
        self.data = data
        self.error = error

    def recv(self, length):
        if self.error:
            raise self.error
        return self.data


class TcpReconnectTests(unittest.TestCase):
    def make_iface(self, sock=None):
        iface = object.__new__(TCPInterface)
        iface.socket = sock
        iface._wantExit = False
        iface.reconnects = 0
        iface._reconnect = lambda: setattr(iface, 'reconnects', iface.reconnects + 1)
        return iface

    def test_transient_none_socket_does_not_kill_reader(self):
        iface = self.make_iface(sock=None)
        result = iface._readBytes(1)
        self.assertIsNone(result)
        self.assertFalse(iface._wantExit, 'reader не должен завершаться на время реконнекта')
        self.assertEqual(iface.reconnects, 0)

    def test_closed_socket_triggers_reconnect(self):
        iface = self.make_iface(sock=FakeSocket(data=b''))
        self.assertIsNone(iface._readBytes(1))
        self.assertEqual(iface.reconnects, 1)
        self.assertFalse(iface._wantExit)

    def test_socket_error_triggers_reconnect(self):
        iface = self.make_iface(sock=FakeSocket(error=OSError('reset by peer')))
        self.assertIsNone(iface._readBytes(1))
        self.assertEqual(iface.reconnects, 1)
        self.assertFalse(iface._wantExit)

    def test_data_is_returned(self):
        iface = self.make_iface(sock=FakeSocket(data=b'x'))
        self.assertEqual(iface._readBytes(1), b'x')
        self.assertEqual(iface.reconnects, 0)

    def test_want_exit_stops_without_reconnect(self):
        iface = self.make_iface(sock=None)
        iface._wantExit = True
        self.assertIsNone(iface._readBytes(1))
        self.assertTrue(iface._wantExit)
        self.assertEqual(iface.reconnects, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
