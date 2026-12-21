"""Тесты редактирования блока «Устройство» по официальным правилам."""
import io
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

from meshtastic.protobuf import config_pb2
import device_config
import api

MY_NUM = 0x5139B29B
MY_ID = '!5139b29b'


def make_iface(role=0):
    device_cfg = config_pb2.Config.DeviceConfig()
    device_cfg.role = role
    local_config = SimpleNamespace(device=device_cfg)

    class FakeLocalNode:
        def __init__(self):
            self.nodeNum = MY_NUM
            self.localConfig = local_config
            self.owner_calls = []
            self.writes = []
            self.fail_write = False

        def setOwner(self, **kwargs):
            self.owner_calls.append(kwargs)

        def writeConfig(self, name):
            if self.fail_write:
                raise RuntimeError('write failed')
            self.writes.append(name)

    local_node = FakeLocalNode()
    iface = SimpleNamespace(
        myInfo=SimpleNamespace(my_node_num=MY_NUM),
        localNode=local_node,
        nodes={MY_ID: {'user': {
            'longName': 'Mesh_v4(SCH3)',
            'shortName': 'SCH3',
            'role': device_config._role_name(role),
            'isLicensed': False,
        }}},
    )
    return iface


class DeviceConfigTests(unittest.TestCase):
    def test_name_limits_are_official_utf8_bytes(self):
        self.assertEqual(device_config.validate_name('long_name', '  Mesh_v4  '), 'Mesh_v4')
        self.assertEqual(device_config.validate_name('long_name', 'Я' * 12), 'Я' * 12)  # 24 байта
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.validate_name('long_name', 'Я' * 13)  # 26 байт
        self.assertEqual(device_config.validate_name('short_name', 'SCH3'), 'SCH3')
        self.assertEqual(device_config.validate_name('short_name', 'АБ'), 'АБ')  # 4 байта
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.validate_name('short_name', 'SCH33')
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.validate_name('short_name', 'АБВ')
        for bad in ('', '   ', 'Bad<Name', 'a/b', 'x?y'):
            with self.subTest(bad=bad):
                with self.assertRaises(device_config.DeviceConfigError):
                    device_config.validate_name('long_name', bad)

    def test_roles_correspond_to_official_enum(self):
        meta = device_config.get_meta()
        role_meta = next(f for f in meta['fields'] if f['name'] == 'role')
        official = [(v.name, v.number) for v in config_pb2.Config.DeviceConfig.Role.DESCRIPTOR.values]
        self.assertEqual([(o['name'], o['value']) for o in role_meta['options']], official)
        by_name = {o['name']: o for o in role_meta['options']}
        self.assertTrue(by_name['ROUTER_CLIENT']['deprecated'])
        self.assertTrue(by_name['REPEATER']['deprecated'])
        self.assertFalse(by_name['CLIENT']['deprecated'])
        self.assertFalse(by_name['ROUTER']['deprecated'])
        self.assertEqual(device_config.resolve_role('ROUTER'), config_pb2.Config.DeviceConfig.ROUTER)
        self.assertEqual(device_config.resolve_role(0), config_pb2.Config.DeviceConfig.CLIENT)
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.resolve_role('NO_SUCH_ROLE')
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.resolve_role(99)

    def test_snapshot_has_meta_and_current_values(self):
        iface = make_iface(config_pb2.Config.DeviceConfig.ROUTER)
        data = device_config.snapshot(iface)
        self.assertEqual(data['long_name'], 'Mesh_v4(SCH3)')
        self.assertEqual(data['short_name'], 'SCH3')
        self.assertEqual(data['role'], config_pb2.Config.DeviceConfig.ROUTER)
        self.assertEqual(data['role_name'], 'ROUTER')
        self.assertEqual(data['my_id'], MY_ID)
        self.assertEqual(len(data['_meta']['fields']), 3)
        self.assertEqual(data['_meta']['name_limits'], {'long_name': 24, 'short_name': 4})

    def test_apply_name_uses_official_set_owner(self):
        iface = make_iface()
        device_config.apply_field(iface, 'long_name', 'Новая нода')
        self.assertEqual(len(iface.localNode.owner_calls), 1)
        call = iface.localNode.owner_calls[0]
        self.assertEqual(call['long_name'], 'Новая нода')
        self.assertEqual(call['short_name'], 'SCH3')
        self.assertFalse(call['is_licensed'])
        self.assertEqual(iface.nodes[MY_ID]['user']['longName'], 'Новая нода')

        device_config.apply_field(iface, 'short_name', 'NEW1')
        call = iface.localNode.owner_calls[-1]
        self.assertEqual(call['long_name'], 'Новая нода')
        self.assertEqual(call['short_name'], 'NEW1')
        self.assertEqual(iface.nodes[MY_ID]['user']['shortName'], 'NEW1')

    def test_apply_long_name_too_long_is_rejected(self):
        iface = make_iface()
        with self.assertRaises(device_config.DeviceConfigError):
            device_config.apply_field(iface, 'long_name', 'Я' * 13)
        self.assertEqual(iface.localNode.owner_calls, [])

    def test_apply_role_writes_device_config(self):
        iface = make_iface()
        device_config.apply_field(iface, 'role', 'CLIENT_MUTE')
        self.assertEqual(iface.localNode.writes, ['device'])
        self.assertEqual(iface.localNode.localConfig.device.role,
                         config_pb2.Config.DeviceConfig.CLIENT_MUTE)
        self.assertEqual(iface.nodes[MY_ID]['user']['role'], 'CLIENT_MUTE')

    def test_apply_role_rolls_back_on_write_error(self):
        iface = make_iface()
        iface.localNode.fail_write = True
        with self.assertRaises(RuntimeError):
            device_config.apply_field(iface, 'role', 'ROUTER')
        self.assertEqual(iface.localNode.localConfig.device.role,
                         config_pb2.Config.DeviceConfig.CLIENT)

    def test_read_only_fields_rejected(self):
        iface = make_iface()
        for field in ('model', 'firmware_version', 'my_id'):
            with self.subTest(field=field):
                with self.assertRaises(device_config.DeviceConfigError):
                    device_config.apply_field(iface, field, 'x')

    def test_api_get_and_save(self):
        iface = make_iface()
        old_iface_ref = api.iface_ref
        old_lock = api.interface_lock
        api.iface_ref = [iface]
        api.interface_lock = threading.Lock()
        try:
            class Handler(api.ApiHandler):
                def __init__(self, path, body=None):
                    self.path = path
                    raw = json.dumps(body or {}).encode()
                    self.headers = {'Content-Length': str(len(raw))}
                    self.rfile = io.BytesIO(raw)
                    self.result = None

                def _json(self, data, code=200):
                    self.result = (data, code)
                    return data

            got = Handler('/device_config')._handle_device_config()
            self.assertEqual(got['short_name'], 'SCH3')
            self.assertIn('_meta', got)

            h = Handler('/device_config', {'field': 'short_name', 'value': 'NEW1'})
            h._handle_device_config_save()
            data, code = h.result
            self.assertEqual(code, 200)
            self.assertTrue(data['ok'])
            self.assertEqual(data['short_name'], 'NEW1')

            h = Handler('/device_config', {'field': 'role', 'value': 'ROUTER'})
            h._handle_device_config_save()
            data, code = h.result
            self.assertEqual(code, 200)
            self.assertEqual(data['role_name'], 'ROUTER')

            h = Handler('/device_config', {'field': 'long_name', 'value': 'Я' * 13})
            h._handle_device_config_save()
            data, code = h.result
            self.assertEqual(code, 400)
            self.assertFalse(data['ok'])
            self.assertIn('24 байт', data['error'])
        finally:
            api.iface_ref = old_iface_ref
            api.interface_lock = old_lock


if __name__ == '__main__':
    unittest.main(verbosity=2)
