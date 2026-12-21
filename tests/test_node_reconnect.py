"""Тест ожидания реального переподключения после сброса NodeDB."""

import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import node_utils


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self._old_ref = node_utils.iface_ref
        self._old_lock = node_utils.interface_lock
        self._old_online = node_utils.is_interface_online
        self.lock = threading.Lock()
        self.holder = [object()]
        self.online = [True]
        node_utils.iface_ref = self.holder
        node_utils.interface_lock = self.lock
        node_utils.is_interface_online = lambda: self.online[0]

    def tearDown(self):
        node_utils.iface_ref = self._old_ref
        node_utils.interface_lock = self._old_lock
        node_utils.is_interface_online = self._old_online

    def test_stale_connection_is_not_treated_as_reconnect(self):
        # Старый интерфейс ещё «онлайн» — это ложное срабатывание, которое было
        # сразу после --reset-nodedb, до реальной перезагрузки устройства.
        self.assertFalse(node_utils.wait_for_interface_reconnect(0.4, self.holder[0]))

    def test_waits_for_new_interface_object(self):
        old = self.holder[0]

        def reboot():
            time.sleep(0.15)
            self.online[0] = False
            self.holder[0] = None
            time.sleep(0.15)
            self.holder[0] = object()
            self.online[0] = True

        threading.Thread(target=reboot, daemon=True).start()
        self.assertTrue(node_utils.wait_for_interface_reconnect(2, old))
        self.assertIsNot(self.holder[0], old)

    def test_same_interface_recovers_after_offline(self):
        # Внутренний TCPInterface._reconnect() переподключает тот же объект
        # интерфейса: myInfo временно None (offline), затем восстанавливается.
        old = self.holder[0]

        def reboot():
            time.sleep(0.15)
            self.online[0] = False
            time.sleep(0.35)
            self.online[0] = True

        threading.Thread(target=reboot, daemon=True).start()
        self.assertTrue(node_utils.wait_for_interface_reconnect(2, old))
        self.assertIs(self.holder[0], old)


    def test_min_offline_delay_is_respected(self):
        old = self.holder[0]

        def quick_blip():
            self.online[0] = False
            time.sleep(0.1)
            self.online[0] = True

        threading.Thread(target=quick_blip, daemon=True).start()
        # 0.1с offline при требовании 0.5с не должно считаться перезагрузкой
        self.assertFalse(node_utils.wait_for_interface_reconnect(
            0.5, old, min_offline_sec=0.5
        ))
    def test_online_without_observed_offline_is_not_reconnect(self):
        # reset_started_at в прошлом, но интерфейс всё время online —
        # внутренний TCP-reconnect ещё не значит реальную перезагрузку ноды.
        old = self.holder[0]
        self.online[0] = True
        self.assertFalse(node_utils.wait_for_interface_reconnect(
            0.5, old, min_offline_sec=0.1, reset_started_at=time.time() - 10
        ))

if __name__ == '__main__':
    unittest.main(verbosity=2)
