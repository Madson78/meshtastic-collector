"""Тесты зеркала экрана ноды: сборка кадров и admin-команды."""
import base64
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import display_mirror


def make_frame(**kwargs):
    defaults = dict(
        width=128,
        height=64,
        format=display_mirror.MONO_VLSB,
        frame_id=1,
        offset=0,
        total_size=1024,
        data=b'',
        rect_x=0,
        rect_y=0,
        rect_width=0,
        rect_height=0,
        palette_signature=0,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class FakeLocalNode:
    def __init__(self):
        self.messages = []

    def _sendAdmin(self, message, wantResponse=False):
        self.messages.append(message)
        return True


class FakeInterface:
    def __init__(self):
        self.localNode = FakeLocalNode()


class DisplayFrameTests(unittest.TestCase):
    def setUp(self):
        display_mirror._assemblies.clear()
        display_mirror._latest_payload = None
        display_mirror._last_payload_hash = None
        display_mirror._force_broadcast = False
        display_mirror._frames_received = 0
        display_mirror._mirror_enabled = False
        display_mirror._state.update({
            'width': 0, 'height': 0, 'format': 0, 'frame_id': 0,
            'updated': '', 'updated_ts': 0.0, 'mirroring': False,
            'supported': False, 'frames_received': 0,
        })
        self.notified = []
        display_mirror._notifier = self.notified.append

    def tearDown(self):
        display_mirror._notifier = None

    def test_mono_frame_is_assembled_from_chunks(self):
        # Кадр 128x64, байтовая раскладка SSD1306: каждый байт = 8 пикселей.
        full = bytearray(1024)
        full[0] = 0b00000001
        full[128] = 0b10000000
        for offset in (0, 384, 768):
            chunk = bytes(full[offset:offset + 384])
            display_mirror.on_display_frame(
                make_frame(offset=offset, total_size=1024, data=chunk)
            )

        self.assertEqual(len(self.notified), 1)
        payload = self.notified[0]
        self.assertEqual(payload['width'], 128)
        self.assertEqual(payload['height'], 64)
        self.assertEqual(payload['format'], 'MONO_VLSB')
        self.assertEqual(payload['frame_id'], 1)
        decoded = base64.b64decode(payload['pixels'])
        self.assertEqual(len(decoded), 1024)
        self.assertEqual(decoded[0], 0b00000001)
        self.assertEqual(decoded[128], 0b10000000)

        state = display_mirror.get_state()
        self.assertTrue(state['supported'])
        self.assertEqual(state['width'], 128)
        self.assertEqual(state['height'], 64)
        self.assertIsNotNone(state['frame'])

    def test_identical_frame_is_not_broadcast_twice(self):
        full = bytes(1024)
        for _ in range(2):
            for offset in (0, 512):
                display_mirror.on_display_frame(
                    make_frame(offset=offset, total_size=1024, data=full[offset:offset + 512])
                )

        self.assertEqual(len(self.notified), 1, 'одинаковый кадр не должен дублироваться')

    def test_partial_rgb565_rectangle(self):
        width = 320
        height = 240
        rect = (10, 20, 16, 8)
        pixels = bytearray()
        for _ in range(rect[2] * rect[3]):
            # Чистый красный в RGB565: 0xF800 (little-endian 00 F8)
            pixels.extend(b'\x00\xf8')

        display_mirror.on_display_frame(make_frame(
            width=width,
            height=height,
            format=display_mirror.RGB565,
            frame_id=7,
            offset=0,
            total_size=len(pixels),
            data=bytes(pixels),
            rect_x=rect[0],
            rect_y=rect[1],
            rect_width=rect[2],
            rect_height=rect[3],
        ))

        self.assertEqual(len(self.notified), 1)
        payload = self.notified[0]
        self.assertEqual(payload['format'], 'RGB565')
        self.assertEqual(payload['rect'], [10, 20, 16, 8])
        decoded = base64.b64decode(payload['data'])
        self.assertEqual(len(decoded), rect[2] * rect[3] * 2)
        self.assertEqual(decoded[:2], b'\x00\xf8')

    def test_request_frame_sends_admin_message(self):
        iface = FakeInterface()
        self.assertTrue(display_mirror.request_frame(iface))
        self.assertEqual(len(iface.localNode.messages), 1)
        self.assertTrue(iface.localNode.messages[0].get_display_frame_request)

    def test_mirror_toggle_sends_admin_messages(self):
        iface = FakeInterface()
        self.assertTrue(display_mirror.set_mirror_enabled(True, iface))
        self.assertTrue(display_mirror.is_mirroring())
        self.assertTrue(iface.localNode.messages[0].set_display_mirror)
        # Включение сразу запрашивает текущий кадр.
        self.assertTrue(iface.localNode.messages[1].get_display_frame_request)

        self.assertTrue(display_mirror.set_mirror_enabled(False, iface))
        self.assertFalse(display_mirror.is_mirroring())
        self.assertFalse(iface.localNode.messages[-1].set_display_mirror)


if __name__ == '__main__':
    unittest.main(verbosity=2)
