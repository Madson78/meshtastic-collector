"""Тесты сканирования MESH (discovery.py)."""

import base64
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import discovery
from meshtastic.protobuf import channel_pb2, config_pb2, mesh_beacon_pb2


class LockedCursor:
    def __init__(self, cur, lock):
        self._cur = cur
        self._lock = lock

    def execute(self, *args, **kwargs):
        with self._lock:
            return self._cur.execute(*args, **kwargs)

    def fetchone(self):
        with self._lock:
            return self._cur.fetchone()

    def fetchall(self):
        with self._lock:
            return self._cur.fetchall()

    def close(self):
        with self._lock:
            return self._cur.close()

    @property
    def lastrowid(self):
        return self._cur.lastrowid


class LockedConn:
    def __init__(self, conn):
        self._conn = conn
        self._lock = threading.RLock()

    def cursor(self):
        return LockedCursor(self._conn.cursor(), self._lock)

    def commit(self):
        with self._lock:
            return self._conn.commit()


class FakeLocalNode:
    def __init__(self):
        self.localConfig = config_pb2.Config()
        self.localConfig.lora.use_preset = True
        self.localConfig.lora.modem_preset = config_pb2.Config.LoRaConfig.LONG_FAST
        home_channel = channel_pb2.Channel()
        home_channel.index = 0
        home_channel.role = channel_pb2.Channel.PRIMARY
        home_channel.settings.name = 'MyMesh'
        home_channel.settings.psk = b'\x02\x03\x04'
        self.channels = [home_channel]
        self.lora_writes = []
        self.channel_writes = []
        self.channel_objects = []

    def writeConfig(self, name):
        if name == 'lora':
            copy = config_pb2.Config.LoRaConfig()
            copy.CopyFrom(self.localConfig.lora)
            self.lora_writes.append(copy)

    def writeChannel(self, index, adminIndex=0):
        ch = channel_pb2.Channel()
        ch.CopyFrom(self.channels[index])
        self.channel_writes.append(ch)


class FakeIface:
    def __init__(self):
        self.localNode = FakeLocalNode()


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.db = LockedConn(self.conn)
        self.db.cursor().execute("CREATE TABLE IF NOT EXISTS dummy (x INTEGER)")
        self.db.commit()

        self.iface = FakeIface()
        self.iface_ref = [self.iface]
        self.interface_lock = threading.RLock()
        self.interface_ready = threading.Event()
        self.interface_ready.set()
        self.my_id = '!5139b29b'
        self.notifications = []
        self._old_consts = (
            discovery.SETTLE_SECONDS,
            discovery.TICK_SECONDS,
            discovery.PERSIST_INTERVAL,
            discovery.MIN_DWELL_SECONDS,
        )
        discovery.SETTLE_SECONDS = 0.0
        discovery.TICK_SECONDS = 0.01
        discovery.PERSIST_INTERVAL = 0.02
        discovery.MIN_DWELL_SECONDS = 0.01
        discovery.RESTORE_RETRY_LIMIT = 1
        self._reset_module()

    def tearDown(self):
        # Дождаться завершения возможного воркера.
        deadline = time.time() + 5
        while discovery.is_active() and time.time() < deadline:
            time.sleep(0.01)
        discovery.SETTLE_SECONDS, discovery.TICK_SECONDS, discovery.PERSIST_INTERVAL, discovery.MIN_DWELL_SECONDS = self._old_consts
        self.conn.close()

    def _reset_module(self):
        discovery._stop_event.clear()
        discovery._advance_event.clear()
        discovery._scanning_flag = False
        discovery._worker = None
        discovery._recovery_thread = None
        discovery._dwell.clear()
        discovery._dwell.update({
            "active": False, "session_id": None, "preset": None,
            "started_at": None, "started_mono": None, "dwell_seconds": None,
            "packets": 0, "bad": 0, "dup": 0, "packet_ids": set(), "nodes": {},
            "snr_sum": 0.0, "snr_count": 0, "rssi_sum": 0.0, "rssi_count": 0,
            "chan_util_sum": 0.0, "chan_util_count": 0,
            "air_tx_sum": 0.0, "air_tx_count": 0,
        })
        discovery._state.update({
            "state": "IDLE", "session_id": None, "preset": None,
            "preset_label": None, "presets": [], "preset_index": None,
            "presets_total": 0, "dwell_seconds": discovery.DEFAULT_DWELL_SECONDS,
            "timer_enabled": True, "remaining_seconds": None, "elapsed_seconds": 0,
            "error": None, "message": "", "restore_pending": False,
            "live": discovery._empty_live(), "started_at": None, "finished_at": None,
        })
        discovery.init_discovery({
            'get_db': lambda: self.db,
            'iface_ref': self.iface_ref,
            'interface_lock': self.interface_lock,
            'interface_ready': self.interface_ready,
            'notify': self.notifications.append,
            'get_my_id': lambda: self.my_id,
            'is_config_busy': lambda: False,
        })

    def _wait_inactive(self, timeout=5.0):
        deadline = time.time() + timeout
        while discovery.is_active() and time.time() < deadline:
            time.sleep(0.01)
        self.assertFalse(discovery.is_active(), 'скан не завершился вовремя')

    def _wait_for(self, predicate, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_presets_list_contains_standard_presets(self):
        presets = discovery.get_presets()
        names = [p['name'] for p in presets]
        for expected in ('LONG_FAST', 'LONG_MODERATE', 'LONG_TURBO'):
            self.assertIn(expected, names)
        labels = {p['name']: p['label'] for p in presets}
        self.assertEqual(labels['LONG_FAST'], 'Long Fast')
        self.assertEqual(labels['LONG_MODERATE'], 'Long Moderate')
        self.assertEqual(labels['LONG_TURBO'], 'Long Turbo')

    def test_collect_packets_metrics(self):
        discovery._reset_dwell(1, 'LONG_FAST', 60)
        # Пакет 1: прямой узел с телеметрией/позицией.
        discovery.on_packet({
            'id': 1, 'fromId': '!0000aaaa', 'from': 0xaaaa,
            'hopStart': 3, 'hopLimit': 3, 'rxSnr': 6.0, 'rxRssi': -80,
            'decoded': {
                'portnum': 'NODEINFO_APP',
                'user': {'longName': 'Node A', 'shortName': 'NA', 'hwModel': 'HELTEC_V3'},
            },
        })
        discovery.on_packet({
            'id': 2, 'fromId': '!0000aaaa', 'from': 0xaaaa,
            'hopStart': 3, 'hopLimit': 2, 'rxSnr': -4.0, 'rxRssi': -100,
            'decoded': {'portnum': 'POSITION_APP', 'position': {'latitude': 43.1, 'longitude': 39.2}},
        })
        # Дубликат того же packet id — не должен увеличивать packets/nodes.
        discovery.on_packet({
            'id': 2, 'fromId': '!0000aaaa', 'from': 0xaaaa,
            'hopStart': 3, 'hopLimit': 2, 'rxSnr': -4.0, 'rxRssi': -100,
            'decoded': {'portnum': 'POSITION_APP'},
        })
        # Пакет 3: ретранслированный узел.
        discovery.on_packet({
            'id': 3, 'fromId': '!0000bbbb', 'from': 0xbbbb,
            'hopStart': 3, 'hopLimit': 1, 'rxSnr': 2.0, 'rxRssi': -90,
            'decoded': {'portnum': 'TELEMETRY_APP',
                        'telemetry': {'deviceMetrics': {'batteryLevel': 77, 'channelUtilization': 12.5}}},
        })
        # Своя нода и служебный узел игнорируются.
        discovery.on_packet({'id': 4, 'fromId': self.my_id, 'from': 0, 'decoded': {'portnum': 'TEXT_MESSAGE_APP'}})
        discovery.on_packet({'id': 5, 'fromId': '!00000001', 'from': 1, 'decoded': {'portnum': 'TEXT_MESSAGE_APP'}})
        # Битый пакет (без decoded).
        discovery.on_packet({'id': 6, 'fromId': '!0000cccc', 'from': 0xcccc, 'decoded': {}})

        live = discovery._state['live']
        self.assertEqual(live['packets'], 4)  # 2 узла + битый + узел? см. ниже
        self.assertEqual(live['dup'], 1)
        self.assertEqual(live['bad'], 1)
        # Учитываются 2 реальных узла (aaaa, bbbb); битый без decoded не создаёт узел.
        self.assertEqual(live['nodes'], 2)
        self.assertEqual(live['direct'], 1)   # узел aaaa: хотя бы один пакет с hops=0
        self.assertEqual(live['relayed'], 1)  # узел bbbb: hops=2
        self.assertAlmostEqual(live['avg_snr'], (6.0 - 4.0 + 2.0) / 3, places=2)
        nodes = discovery._dwell['nodes']
        self.assertEqual(nodes['!0000aaaa']['long_name'], 'Node A')
        self.assertAlmostEqual(nodes['!0000aaaa']['latitude'], 43.1)
        self.assertEqual(nodes['!0000bbbb']['battery_level'], 77)

    def test_scan_with_timer_saves_results_and_restores_config(self):
        home_preset = config_pb2.Config.LoRaConfig.LONG_FAST
        status = discovery.start_scan(['LONG_FAST', 'LONG_MODERATE'], 0.03, timer_enabled=True)
        self.assertTrue(status['active'])
        self._wait_inactive()

        task = discovery.get_status()
        self.assertEqual(task['state'], 'COMPLETED')
        self.assertFalse(task['restore_pending'])

        local = self.iface.localNode
        # Первый канал был кастомный => переключение на публичный + возврат.
        self.assertGreaterEqual(len(local.channel_writes), 2)
        self.assertEqual(local.channel_writes[0].settings.name, '')
        self.assertEqual(local.channel_writes[0].settings.psk, b'\x01')
        self.assertEqual(local.channel_writes[-1].settings.name, 'MyMesh')
        # LoRa: 2 пресета + восстановление домашнего.
        self.assertEqual(len(local.lora_writes), 3)
        self.assertEqual(local.lora_writes[0].modem_preset, config_pb2.Config.LoRaConfig.LONG_FAST)
        self.assertEqual(local.lora_writes[1].modem_preset, config_pb2.Config.LoRaConfig.LONG_MODERATE)
        self.assertEqual(local.lora_writes[-1].modem_preset, home_preset)
        self.assertTrue(local.lora_writes[0].use_preset)

        results = discovery.get_results()['results']
        self.assertEqual(len(results), 2)
        presets = {r['preset'] for r in results}
        self.assertEqual(presets, {'LONG_FAST', 'LONG_MODERATE'})
        for r in results:
            self.assertIsNotNone(r['started_at'])
            self.assertIsNotNone(r['finished_at'])
            self.assertGreaterEqual(r['duration_seconds'], 0.0)
            self.assertEqual(r['live'], 0)

        history = discovery.get_history()['sessions']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['status'], 'completed')
        self.assertEqual(history[0]['restore_pending'], 0)

    def test_timer_disabled_requires_manual_next_and_saves_preset(self):
        fake = self.iface
        discovery.start_scan(['LONG_FAST', 'LONG_MODERATE'], 60, timer_enabled=False)
        # Дожидаемся DWELL на первом пресете.
        self.assertTrue(self._wait_for(lambda: discovery.get_status()['state'] == 'DWELL'))
        discovery.on_packet({
            'id': 10, 'fromId': '!0000aaaa', 'from': 0xaaaa,
            'hopStart': 2, 'hopLimit': 2, 'rxSnr': 5.0, 'rxRssi': -85,
            'decoded': {'portnum': 'TEXT_MESSAGE_APP', 'text': 'hi'},
        })
        discovery.next_preset()
        # Перешли на второй пресет и снова в DWELL.
        self.assertTrue(self._wait_for(
            lambda: discovery.get_status()['state'] == 'DWELL'
            and discovery.get_status()['preset'] == 'LONG_MODERATE'
        ))
        discovery.next_preset()
        self._wait_inactive()

        self.assertEqual(discovery.get_status()['state'], 'COMPLETED')
        results = discovery.get_results()['results']
        self.assertEqual(len(results), 2)
        first = next(r for r in results if r['preset'] == 'LONG_FAST')
        self.assertEqual(first['packets_rx'], 1)
        self.assertEqual(first['nodes_total'], 1)
        self.assertEqual(first['nodes_direct'], 1)
        # Конфиг восстановлен.
        self.assertEqual(fake.localNode.lora_writes[-1].modem_preset,
                         config_pb2.Config.LoRaConfig.LONG_FAST)
        self.assertEqual(fake.localNode.channel_writes[-1].settings.name, 'MyMesh')

    def test_stop_during_manual_dwell_saves_partial_results(self):
        discovery.start_scan(['LONG_FAST'], 60, timer_enabled=False)
        self.assertTrue(self._wait_for(lambda: discovery.get_status()['state'] == 'DWELL'))
        for i in range(2):
            discovery.on_packet({
                'id': 100 + i, 'fromId': '!0000aaaa', 'from': 0xaaaa,
                'hopStart': 3, 'hopLimit': 3, 'rxSnr': 1.0, 'rxRssi': -90,
                'decoded': {'portnum': 'TEXT_MESSAGE_APP', 'text': f'm{i}'},
            })
        discovery.stop_scan()
        self._wait_inactive()
        self.assertEqual(discovery.get_status()['state'], 'CANCELLED')
        results = discovery.get_results()['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['preset'], 'LONG_FAST')
        self.assertEqual(results[0]['packets_rx'], 2)
        self.assertEqual(results[0]['nodes_total'], 1)
        self.assertEqual(results[0]['live'], 0)
        self.assertEqual(self.iface.localNode.lora_writes[-1].modem_preset,
                         config_pb2.Config.LoRaConfig.LONG_FAST)

    def test_scan_start_validation(self):
        with self.assertRaises(ValueError):
            discovery.start_scan([], 60, True)
        with self.assertRaises(ValueError):
            discovery.start_scan(['BAD_PRESET'], 60, True)
        with self.assertRaises(ValueError):
            discovery.start_scan(['LONG_FAST'], 0.001, True)
        old_ready = self.interface_ready.is_set()
        self.interface_ready.clear()
        with self.assertRaises(RuntimeError):
            discovery.start_scan(['LONG_FAST'], 60, True)
        if old_ready:
            self.interface_ready.set()

    def test_recover_interrupted_session_restores_home(self):
        home_lora = config_pb2.Config.LoRaConfig()
        home_lora.use_preset = True
        home_lora.modem_preset = config_pb2.Config.LoRaConfig.LONG_TURBO
        home_channel = channel_pb2.Channel()
        home_channel.index = 0
        home_channel.role = channel_pb2.Channel.PRIMARY
        home_channel.settings.name = 'HomeNet'
        home_channel.settings.psk = b'\x05\x06'
        session_id = discovery._insert_session(
            'dwell', '2026-12-16T10:00:00', 60, True, ['LONG_FAST'],
            base64.b64encode(home_lora.SerializeToString()).decode(),
            base64.b64encode(home_channel.SerializeToString()).decode(),
            'LONG_TURBO',
        )
        # Имитируем рестарт: состояние неактивно, воркера нет, но сессия restore_pending=1.
        discovery._worker = None
        discovery._scanning_flag = False
        discovery.on_connection(self.iface)
        self.assertTrue(self._wait_for(lambda: discovery._recovery_thread is None))
        local = self.iface.localNode
        self.assertEqual(local.lora_writes[-1].modem_preset, config_pb2.Config.LoRaConfig.LONG_TURBO)
        self.assertEqual(local.channel_writes[-1].settings.name, 'HomeNet')
        row = discovery._get_session_row(session_id)
        self.assertEqual(row[1], 'interrupted_restored')
        self.assertEqual(row[12], 0)

    def test_neighbor_info_and_mesh_beacon_are_saved(self):
        from meshtastic.protobuf import channel_pb2, mesh_beacon_pb2
        discovery.start_scan(['LONG_FAST'], 60, timer_enabled=False)
        self.assertTrue(self._wait_for(lambda: discovery.get_status()['state'] == 'DWELL'))
        # NeighborInfo от узла !0000aaaa: сосед !0000bbbb.
        discovery.on_packet({
            'id': 300, 'fromId': '!0000aaaa', 'from': 0xaaaa,
            'hopStart': 2, 'hopLimit': 2, 'rxSnr': 5.0, 'rxRssi': -85,
            'decoded': {
                'portnum': 'NEIGHBORINFO_APP',
                'neighborinfo': {
                    'nodeId': 0xaaaa,
                    'neighbors': [{'nodeId': 0xbbbb, 'snr': 4.25, 'lastRxTime': 1700000000}],
                },
            },
        })
        # Mesh Beacon с предложением канала.
        beacon = mesh_beacon_pb2.MeshBeacon()
        beacon.message = 'join us'
        beacon.offer_channel.name = 'TestChan'
        beacon.offer_channel.psk = b'\x01\x02\x03'
        beacon.offer_channel.use_aead = False
        beacon.offer_preset = config_pb2.Config.LoRaConfig.LONG_TURBO
        beacon.offer_region = 3
        beacon.offer_frequency_slot = 2
        payload = beacon.SerializeToString()
        discovery.on_packet({
            'id': 301, 'fromId': '!0000cccc', 'from': 0xcccc,
            'hopStart': 1, 'hopLimit': 1, 'rxSnr': 2.0, 'rxRssi': -90,
            'decoded': {'portnum': 'MESH_BEACON_APP', 'payload': payload},
        })
        discovery.stop_scan()
        self._wait_inactive()

        session_id = discovery.get_history()['sessions'][0]['id']
        data = discovery.get_results(session_id=session_id, include_nodes=True)
        self.assertIsNotNone(data.get('recommendation'))
        result = data['results'][0]
        self.assertEqual(len(result['neighbors']), 1)
        link = result['neighbors'][0]
        self.assertEqual(link['reporter_id'], '!0000aaaa')
        self.assertEqual(link['neighbor_id'], '!0000bbbb')
        self.assertAlmostEqual(link['snr'], 4.25)
        self.assertEqual(len(result['beacons']), 1)
        b = result['beacons'][0]
        self.assertEqual(b['from_id'], '!0000cccc')
        self.assertEqual(b['offer_channel_name'], 'TestChan')
        self.assertEqual(b['offer_preset'], 'LONG_TURBO')
        self.assertEqual(b['offer_region'], 3)
        self.assertEqual(b['offer_frequency_slot'], 2)
        self.assertEqual(b['message'], 'join us')
        self.assertTrue(b['offer_channel_psk_b64'])
        sources = {n['node_id']: n['source'] for n in result['nodes']}
        self.assertEqual(sources.get('!0000aaaa'), 'direct')
        self.assertEqual(sources.get('!0000bbbb'), 'neighbor')

    def test_custom_channel_scan_from_beacon_restores_home(self):
        import base64
        local = self.iface.localNode
        local.localConfig.lora.region = 1
        local.localConfig.lora.channel_num = 4
        discovery.start_scan([], 0.03, timer_enabled=True, custom_channels=[{
            'preset': 'LONG_FAST',
            'channel_name': 'TestChan',
            'channel_psk_b64': base64.b64encode(b'\x01\x02\x03').decode(),
            'use_aead': False,
            'region': 3,
            'frequency_slot': 2,
            'label': 'Long Fast · TestChan',
        }])
        self._wait_inactive()
        self.assertEqual(discovery.get_status()['state'], 'COMPLETED')
        # Канал из beacon записан, затем возвращён домашний.
        self.assertGreaterEqual(len(local.channel_writes), 2)
        self.assertEqual(local.channel_writes[0].settings.name, 'TestChan')
        self.assertEqual(local.channel_writes[0].settings.psk, b'\x01\x02\x03')
        self.assertEqual(local.channel_writes[-1].settings.name, 'MyMesh')
        # LoRa: применён регион/слот из beacon, затем восстановлен домашний.
        self.assertEqual(local.lora_writes[0].region, 3)
        self.assertEqual(local.lora_writes[0].channel_num, 2)
        self.assertEqual(local.lora_writes[-1].region, 1)
        self.assertEqual(local.lora_writes[-1].channel_num, 4)
        results = discovery.get_results()['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['preset'], 'LONG_FAST@TestChan')
        self.assertIn('TestChan', results[0]['preset_label'])

    def test_results_api_include_nodes(self):
        discovery.start_scan(['LONG_FAST'], 60, timer_enabled=False)
        self.assertTrue(self._wait_for(lambda: discovery.get_status()['state'] == 'DWELL'))
        discovery.on_packet({
            'id': 200, 'fromId': '!0000dddd', 'from': 0xdddd,
            'hopStart': 4, 'hopLimit': 4, 'rxSnr': 3.5, 'rxRssi': -88,
            'decoded': {
                'portnum': 'NODEINFO_APP',
                'user': {'longName': 'Direct Node', 'shortName': 'DN', 'hwModel': 'T_ECHO'},
            },
        })
        discovery.stop_scan()
        self._wait_inactive()
        session_id = discovery.get_history()['sessions'][0]['id']
        data = discovery.get_results(session_id=session_id, include_nodes=True)
        self.assertEqual(len(data['results']), 1)
        result = data['results'][0]
        self.assertEqual(len(result['nodes']), 1)
        node = result['nodes'][0]
        self.assertEqual(node['node_id'], '!0000dddd')
        self.assertEqual(node['long_name'], 'Direct Node')
        self.assertEqual(node['direct'], 1)
        self.assertEqual(node['hops'], 0)

    def test_beacon_observations_are_recorded_passively(self):
        beacon = mesh_beacon_pb2.MeshBeacon()
        beacon.message = 'Join my mesh'
        beacon.offer_region = 1
        beacon.offer_preset = config_pb2.Config.LoRaConfig.LONG_FAST
        beacon.offer_frequency_slot = 0
        beacon.offer_channel.name = 'TEST'
        beacon.offer_channel.psk = b'\x01\x02'
        packet = {
            'fromId': '!aabbccdd',
            'channel': 0,
            'rxSnr': 2.5,
            'rxRssi': -90,
            'decoded': {
                'portnum': 'MESH_BEACON_APP',
                'payload': beacon.SerializeToString(),
            },
        }

        self.assertTrue(discovery.record_beacon_packet(packet))
        data = discovery.get_beacon_observations()
        self.assertEqual(data['count'], 1)
        item = data['beacons'][0]
        self.assertEqual(item['from_id'], '!aabbccdd')
        self.assertEqual(item['message'], 'Join my mesh')
        self.assertEqual(item['offer_channel_name'], 'TEST')
        self.assertEqual(item['sightings'], 1)
        self.assertAlmostEqual(item['snr'], 2.5)
        self.assertEqual(item['rssi'], -90)

        # Повторный приём того же маяка обновляет время/сигнал, без новой строки.
        packet['rxSnr'] = 3.5
        self.assertTrue(discovery.record_beacon_packet(packet))
        data = discovery.get_beacon_observations()
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['beacons'][0]['sightings'], 2)
        self.assertAlmostEqual(data['beacons'][0]['snr'], 3.5)

        cleared = discovery.clear_beacon_observations()
        self.assertEqual(cleared['deleted'], 1)
        self.assertEqual(discovery.get_beacon_observations()['count'], 0)

    def test_beacon_record_ignores_service_node_and_other_ports(self):
        self.assertFalse(discovery.record_beacon_packet({
            'fromId': '!00000001',
            'decoded': {'portnum': 'MESH_BEACON_APP', 'payload': b'x'},
        }))
        self.assertFalse(discovery.record_beacon_packet({
            'fromId': '!aabbccdd',
            'decoded': {'portnum': 'TEXT_MESSAGE_APP', 'payload': b'x'},
        }))
        self.assertEqual(discovery.get_beacon_observations()['count'], 0)


class DiscoveryApiTests(unittest.TestCase):
    def test_routes_registered(self):
        import api
        import api_routes
        get_paths = {r.path for r in api_routes.GET_ROUTES}
        post_paths = {r.path for r in api_routes.POST_ROUTES}
        for path in ('/api/discovery/presets', '/api/discovery/status',
                     '/api/discovery/results', '/api/discovery/history',
                     '/api/discovery/beacons'):
            self.assertIn(path, get_paths)
        for path in ('/api/discovery/start', '/api/discovery/stop', '/api/discovery/next',
                     '/api/discovery/beacons/clear'):
            self.assertIn(path, post_paths)
        for route in api_routes.GET_ROUTES + api_routes.POST_ROUTES:
            if route.path.startswith('/api/discovery'):
                self.assertTrue(hasattr(api.ApiHandler, route.handler))


if __name__ == '__main__':
    unittest.main(verbosity=2)
