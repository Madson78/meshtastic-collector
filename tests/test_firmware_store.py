"""Тесты локального хранилища прошивок (firmware_store)."""

import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import firmware_store


ORIGINAL_DIR = firmware_store.FIRMWARE_DIR
ORIGINAL_INDEX = firmware_store.INDEX_FILE
ORIGINAL_BACKUP_DIR = firmware_store.BACKUP_DIR
ORIGINAL_BACKUP_INDEX = firmware_store.BACKUP_INDEX_FILE
ORIGINAL_MAX_SIZE = firmware_store.MAX_FIRMWARE_SIZE

IDLE_TASK = {
    'running': False,
    'status': 'idle',
    'phase': 'idle',
    'progress': 0,
    'bytes_sent': 0,
    'bytes_total': 0,
    'firmware_id': None,
    'version': None,
    'filename': None,
    'message': '',
    'started_at': None,
    'finished_at': None,
}


class FirmwareStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        firmware_store.FIRMWARE_DIR = Path(self.tmp.name) / 'firmware'
        firmware_store.INDEX_FILE = firmware_store.FIRMWARE_DIR / 'index.json'
        firmware_store.BACKUP_DIR = firmware_store.FIRMWARE_DIR / 'backups'
        firmware_store.BACKUP_INDEX_FILE = firmware_store.BACKUP_DIR / 'index.json'
        firmware_store.MAX_FIRMWARE_SIZE = ORIGINAL_MAX_SIZE
        with firmware_store._ota_lock:
            firmware_store._ota_task.update(IDLE_TASK)
            firmware_store._ota_events.clear()

    def tearDown(self):
        firmware_store.FIRMWARE_DIR = ORIGINAL_DIR
        firmware_store.INDEX_FILE = ORIGINAL_INDEX
        firmware_store.BACKUP_DIR = ORIGINAL_BACKUP_DIR
        firmware_store.BACKUP_INDEX_FILE = ORIGINAL_BACKUP_INDEX
        firmware_store.MAX_FIRMWARE_SIZE = ORIGINAL_MAX_SIZE
        with firmware_store._ota_lock:
            firmware_store._ota_task.update(IDLE_TASK)
            firmware_store._ota_events.clear()

    def test_save_list_and_delete(self):
        entry = firmware_store.save_firmware('heltec-v4.bin', '2.8.4', b'firmware-bytes')
        self.assertEqual(entry['version'], '2.8.4')
        self.assertEqual(entry['size'], len(b'firmware-bytes'))
        self.assertTrue((firmware_store.FIRMWARE_DIR / entry['stored_name']).is_file())

        listed = firmware_store.list_firmware()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['id'], entry['id'])

        firmware_store.delete_firmware(entry['id'])
        self.assertEqual(firmware_store.list_firmware(), [])
        self.assertFalse((firmware_store.FIRMWARE_DIR / entry['stored_name']).exists())

    def test_version_defaults_to_filename(self):
        entry = firmware_store.save_firmware('Heltec_V4_2.8.4.bin', '', b'x')
        self.assertEqual(entry['version'], 'Heltec_V4_2.8.4')

    def test_sha256_is_stored(self):
        entry = firmware_store.save_firmware('a.bin', '1.0', b'abc')
        self.assertEqual(
            entry['sha256'],
            'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
        )

    def test_rejects_non_bin(self):
        with self.assertRaises(ValueError):
            firmware_store.save_firmware('firmware.zip', '1.0', b'x')

    def test_rejects_empty(self):
        with self.assertRaises(ValueError):
            firmware_store.save_firmware('firmware.bin', '1.0', b'')

    def test_rejects_oversized(self):
        firmware_store.MAX_FIRMWARE_SIZE = 4
        with self.assertRaises(ValueError):
            firmware_store.save_firmware('firmware.bin', '1.0', b'12345')

    def test_delete_missing_raises(self):
        with self.assertRaises(ValueError):
            firmware_store.delete_firmware('nope')

    def test_list_drops_missing_file(self):
        entry = firmware_store.save_firmware('a.bin', '1.0', b'abc')
        (firmware_store.FIRMWARE_DIR / entry['stored_name']).unlink()
        self.assertEqual(firmware_store.list_firmware(), [])

    def test_start_ota_requires_existing_firmware(self):
        with self.assertRaises(ValueError):
            firmware_store.start_ota('missing', [None], threading.RLock())

    def test_start_ota_without_radio_reports_error(self):
        entry = firmware_store.save_firmware('a.bin', '1.0', b'abc')
        firmware_store.start_ota(entry['id'], [None], threading.RLock())

        deadline = time.time() + 5
        task = firmware_store.get_ota_task()
        while task['running'] and time.time() < deadline:
            time.sleep(0.01)
            task = firmware_store.get_ota_task()

        self.assertFalse(task['running'])
        self.assertEqual(task['status'], 'error')
        self.assertIn('Радио не подключено', task['message'])

    def test_delete_is_blocked_during_ota(self):
        entry = firmware_store.save_firmware('a.bin', '1.0', b'abc')
        with firmware_store._ota_lock:
            firmware_store._ota_task.update(running=True, firmware_id=entry['id'])
        with self.assertRaises(RuntimeError):
            firmware_store.delete_firmware(entry['id'])

    def test_ota_aborts_on_ota_loader_invalid_notification(self):
        entry = firmware_store.save_firmware('a.bin', '2.8.4', b'firmware')
        calls = []

        class FakeLocalNode:
            def startOTA(self, **kwargs):
                calls.append(kwargs)
                firmware_store.handle_client_notification(
                    'OTA_LOADER_INVALID',
                    'Cannot start OTA: Device does have a valid OTA Loader.',
                )

        iface = types.SimpleNamespace(
            hostname='192.168.88.34',
            localNode=FakeLocalNode(),
            metadata=types.SimpleNamespace(firmware_version='2.8.4.54c4bfa'),
        )
        backup = {'id': 'b1', 'yaml_name': 'config.yaml'}
        with mock.patch.object(
            firmware_store, 'create_config_backup', return_value=backup,
        ):
            firmware_store.start_ota(entry['id'], [iface], threading.RLock())
            deadline = time.time() + 5
            task = firmware_store.get_ota_task()
            while task['running'] and time.time() < deadline:
                time.sleep(0.01)
                task = firmware_store.get_ota_task()

        self.assertEqual(len(calls), 1)
        self.assertFalse(task['running'])
        self.assertEqual(task['status'], 'error')
        self.assertIn('OTA_LOADER_INVALID', task['message'])
        self.assertIn('OTA Loader', task['message'])
        self.assertIn('USB', task['message'])
        self.assertIn('Cannot start OTA', task['message'])
        self.assertNotIn('Connection refused', task['message'])

    def test_ota_aborts_when_backup_fails(self):
        entry = firmware_store.save_firmware('a.bin', '1.0', b'abc')
        iface = types.SimpleNamespace(
            hostname='192.168.88.34',
            localNode=object(),
            metadata=types.SimpleNamespace(firmware_version='2.8.4.54c4bfa'),
        )
        with mock.patch.object(
            firmware_store, 'create_config_backup',
            side_effect=RuntimeError('disk full'),
        ):
            firmware_store.start_ota(entry['id'], [iface], threading.RLock())
            deadline = time.time() + 5
            task = firmware_store.get_ota_task()
            while task['running'] and time.time() < deadline:
                time.sleep(0.01)
                task = firmware_store.get_ota_task()

        self.assertFalse(task['running'])
        self.assertEqual(task['status'], 'error')
        self.assertIn('Прошивка отменена', task['message'])
        self.assertIn('disk full', task['message'])


class FakeLocalNode:
    def getMyNodeInfo(self):
        return {
            'user': {'id': '!5139b29b', 'longName': 'Mesh_v4', 'shortName': 'SCH3'},
            'position': {'latitude': 1.0, 'longitude': 2.0},
        }

    def getLongName(self):
        return 'Mesh_v4'

    def getShortName(self):
        return 'SCH3'


class FakeIface:
    hostname = '192.168.88.34'
    localNode = FakeLocalNode()
    metadata = types.SimpleNamespace(
        firmware_version='2.8.4.54c4bfa',
        hw_model='HELTEC_V4',
    )


class ConfigBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        firmware_store.FIRMWARE_DIR = Path(self.tmp.name) / 'firmware'
        firmware_store.INDEX_FILE = firmware_store.FIRMWARE_DIR / 'index.json'
        firmware_store.BACKUP_DIR = firmware_store.FIRMWARE_DIR / 'backups'
        firmware_store.BACKUP_INDEX_FILE = firmware_store.BACKUP_DIR / 'index.json'
        sys.path.insert(0, str(ROOT / 'vendor'))

    def tearDown(self):
        firmware_store.FIRMWARE_DIR = ORIGINAL_DIR
        firmware_store.INDEX_FILE = ORIGINAL_INDEX
        firmware_store.BACKUP_DIR = ORIGINAL_BACKUP_DIR
        firmware_store.BACKUP_INDEX_FILE = ORIGINAL_BACKUP_INDEX

    def test_create_backup_writes_yaml_and_json(self):
        yaml_text = 'owner: Mesh_v4\nsecurity:\n  privateKey: base64:AAA\n'
        with mock.patch('meshtastic.__main__.export_config', return_value=yaml_text):
            entry = firmware_store.create_config_backup(FakeIface(), reason='ota')

        self.assertEqual(entry['reason'], 'ota')
        self.assertEqual(entry['node_id'], '!5139b29b')
        self.assertEqual(entry['firmware_version'], '2.8.4.54c4bfa')
        self.assertTrue(entry['has_private_key'])
        self.assertFalse(entry['fallback'])

        yaml_path = firmware_store.BACKUP_DIR / entry['yaml_name']
        json_path = firmware_store.BACKUP_DIR / entry['json_name']
        self.assertTrue(yaml_path.is_file())
        self.assertTrue(json_path.is_file())
        self.assertEqual(yaml_path.read_text(encoding='utf-8'), yaml_text)
        self.assertIn('!5139b29b', json_path.read_text(encoding='utf-8'))

        listed = firmware_store.list_backups()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['id'], entry['id'])

    def test_export_failure_uses_fallback_snapshot(self):
        with mock.patch('meshtastic.__main__.export_config', side_effect=RuntimeError('boom')):
            entry = firmware_store.create_config_backup(FakeIface(), reason='ota')

        self.assertTrue(entry['fallback'])
        self.assertIn('boom', entry['export_error'])
        text = (firmware_store.BACKUP_DIR / entry['yaml_name']).read_text(encoding='utf-8')
        self.assertIn('fallback', text)

    def test_list_backups_drops_missing_yaml(self):
        with mock.patch('meshtastic.__main__.export_config', return_value='owner: X\n'):
            entry = firmware_store.create_config_backup(FakeIface())
        (firmware_store.BACKUP_DIR / entry['yaml_name']).unlink()
        self.assertEqual(firmware_store.list_backups(), [])

    def test_keep_limit(self):
        with mock.patch('meshtastic.__main__.export_config', return_value='owner: X\n'):
            for index in range(3):
                firmware_store.create_config_backup(FakeIface(), keep=2)
        self.assertEqual(len(firmware_store.list_backups(limit=50)), 2)

    def test_delete_backup_removes_files(self):
        with mock.patch('meshtastic.__main__.export_config', return_value='owner: X\n'):
            entry = firmware_store.create_config_backup(FakeIface())
        firmware_store.delete_backup(entry['id'])
        self.assertEqual(firmware_store.list_backups(), [])
        self.assertFalse((firmware_store.BACKUP_DIR / entry['yaml_name']).exists())
        self.assertFalse((firmware_store.BACKUP_DIR / entry['json_name']).exists())
        with self.assertRaises(ValueError):
            firmware_store.delete_backup(entry['id'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
