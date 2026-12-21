"""Тесты официальной LoRaConfig: сериализация, валидация, запись в ноду."""
import io
import json
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

from meshtastic.protobuf import config_pb2
import lora_config
import api


def make_lora(**overrides):
    cfg = config_pb2.Config.LoRaConfig()
    cfg.use_preset = True
    cfg.modem_preset = config_pb2.Config.LoRaConfig.LONG_FAST
    cfg.bandwidth = 250
    cfg.spread_factor = 11
    cfg.coding_rate = 5
    cfg.region = config_pb2.Config.LoRaConfig.RU
    cfg.hop_limit = 7
    cfg.tx_enabled = True
    cfg.tx_power = 25
    cfg.override_frequency = 869.075
    for key, value in overrides.items():
        if key == 'ignore_incoming':
            cfg.ignore_incoming.extend(value)
        else:
            setattr(cfg, key, value)
    return cfg


class FakeLocalNode:
    def __init__(self, lora):
        self.localConfig = type('LocalConfig', (), {'lora': lora})()
        self.writes = []

    def writeConfig(self, name):
        self.writes.append(name)


class FakeInterface:
    def __init__(self, lora):
        self.myInfo = object()
        self.localNode = FakeLocalNode(lora)


class LoRaConfigTests(unittest.TestCase):
    def test_snapshot_contains_all_official_fields(self):
        lora = make_lora(ignore_incoming=[0x1234ABCD])
        data = lora_config.snapshot(lora)
        official = [f.name for f in config_pb2.Config.LoRaConfig.DESCRIPTOR.fields]
        for name in official:
            self.assertIn(name, data, f'нет официального поля {name}')
        self.assertEqual(data['region_name'], 'RU')
        self.assertEqual(data['modem_preset_name'], 'LONG_FAST')
        self.assertEqual(data['fem_lna_mode_name'], 'DISABLED')
        self.assertEqual(data['ignore_incoming'], [0x1234ABCD])
        meta = data['_meta']
        self.assertEqual(len(meta['fields']), len(official))
        region_names = [o['name'] for o in meta['enums']['region']]
        self.assertIn('RU', region_names)
        self.assertIn('NZ_865', region_names)
        self.assertNotIn('UK_868', region_names)
        modem_names = [o['name'] for o in meta['enums']['modem_preset']]
        self.assertIn('LONG_FAST', modem_names)
        self.assertIn('MEDIUM_FAST', modem_names)

    def test_build_update_by_enum_name(self):
        current = make_lora()
        new = lora_config.build_updated_config(current, 'region', 'EU_868')
        self.assertEqual(new.region, config_pb2.Config.LoRaConfig.EU_868)
        self.assertEqual(current.region, config_pb2.Config.LoRaConfig.RU)
        new2 = lora_config.build_updated_config(current, 'hop_limit', '5')
        self.assertEqual(new2.hop_limit, 5)

    def test_ignore_incoming_parsing(self):
        current = make_lora()
        new = lora_config.build_updated_config(current, 'ignore_incoming', '!1234abcd, !0000000a')
        self.assertEqual(list(new.ignore_incoming), [0x1234ABCD, 0x0000000A])
        cleared = lora_config.build_updated_config(current, 'ignore_incoming', '0')
        self.assertEqual(list(cleared.ignore_incoming), [])

    def test_validation_rejects_out_of_range(self):
        current = make_lora()
        bad_cases = [
            ('hop_limit', 8),
            ('tx_power', 31),
            ('region', 'NO_SUCH_REGION'),
            ('modem_preset', 999),
            ('spread_factor', 4, {'use_preset': False}),
            ('override_frequency', -1),
            ('unknown_field', 1),
        ]
        for case in bad_cases:
            field, value = case[0], case[1]
            base = current
            if len(case) > 2:
                base = make_lora(**case[2])
            with self.subTest(field=field, value=value):
                with self.assertRaises(lora_config.LoraConfigError):
                    lora_config.build_updated_config(base, field, value)

    def test_custom_modem_validation(self):
        current = make_lora(use_preset=False, bandwidth=125, spread_factor=9, coding_rate=5)
        lora_config.build_updated_config(current, 'spread_factor', 12)
        with self.assertRaises(lora_config.LoraConfigError):
            lora_config.build_updated_config(current, 'spread_factor', 4)
        with self.assertRaises(lora_config.LoraConfigError):
            lora_config.build_updated_config(current, 'coding_rate', 3)

    def test_apply_config_writes_via_official_api(self):
        lora = make_lora()
        iface = FakeInterface(lora)
        new = lora_config.build_updated_config(lora, 'hop_limit', 4)
        lora_config.apply_config(iface, new)
        self.assertEqual(iface.localNode.writes, ['lora'])
        self.assertEqual(iface.localNode.localConfig.lora.hop_limit, 4)

    def test_api_get_and_save(self):
        lora = make_lora()
        iface = FakeInterface(lora)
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

            got = Handler('/lora_config')._handle_lora_config()
            self.assertEqual(got['region_name'], 'RU')
            self.assertIn('_meta', got)

            h = Handler('/lora_config', {'field': 'tx_power', 'value': 20})
            h._handle_lora_config_save()
            data, code = h.result
            self.assertEqual(code, 200)
            self.assertTrue(data['ok'])
            self.assertEqual(data['tx_power'], 20)
            self.assertEqual(iface.localNode.writes, ['lora'])

            h = Handler('/lora_config', {'field': 'hop_limit', 'value': 99})
            h._handle_lora_config_save()
            data, code = h.result
            self.assertEqual(code, 400)
            self.assertFalse(data['ok'])
            self.assertEqual(iface.localNode.writes, ['lora'])
        finally:
            api.iface_ref = old_iface_ref
            api.interface_lock = old_lock


if __name__ == '__main__':
    unittest.main(verbosity=2)
