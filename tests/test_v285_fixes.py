"""Проверки исправлений по мотивам Meshtastic-Android v2.8.5."""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import collector
import updater


class V285FixesTests(unittest.TestCase):
    def test_api_key_is_not_printed_to_logs(self):
        buf = io.StringIO()
        original_file = collector.API_KEY_FILE
        original_key = collector.API_KEY
        with mock.patch('collector.API_KEY_FILE', '/tmp/opencode/test-api-key-file'):
            # Файл не существует: генерируем новый ключ и перехватываем stdout.
            import os
            if os.path.exists('/tmp/opencode/test-api-key-file'):
                os.remove('/tmp/opencode/test-api-key-file')
            try:
                with contextlib.redirect_stdout(buf):
                    collector.load_or_generate_api_key()
                output = buf.getvalue()
                self.assertNotIn(collector.API_KEY, output)
                self.assertIn('Authorization: Bearer <ключ из файла>', output)
            finally:
                collector.API_KEY = original_key
                collector.API_KEY_FILE = original_file
                if os.path.exists('/tmp/opencode/test-api-key-file'):
                    os.remove('/tmp/opencode/test-api-key-file')

    def test_wheel_info_checks_version_size_and_sha256(self):
        manifest = {
            'info': {'version': '2.8.5'},
            'urls': [{
                'packagetype': 'bdist_wheel',
                'url': 'https://example.invalid/meshtastic-2.8.5-py3-none-any.whl',
                'filename': 'meshtastic-2.8.5-py3-none-any.whl',
                'size': 1024,
                'digests': {'sha256': 'a' * 64},
            }],
        }
        with mock.patch.object(updater, '_pypi', return_value=manifest):
            url, filename, digest = updater.wheel_info('2.8.5')
            self.assertEqual(filename, 'meshtastic-2.8.5-py3-none-any.whl')
            self.assertEqual(digest, 'a' * 64)
            with self.assertRaises(RuntimeError):
                updater.wheel_info('2.8.4')

        bad_size = {'info': {'version': '2.8.5'}, 'urls': [dict(manifest['urls'][0], size=updater.MAX_WHEEL_SIZE + 1)]}
        with mock.patch.object(updater, '_pypi', return_value=bad_size):
            with self.assertRaises(RuntimeError):
                updater.wheel_info('2.8.5')

        bad_digest = {'info': {'version': '2.8.5'}, 'urls': [dict(manifest['urls'][0], digests={})]}
        with mock.patch.object(updater, '_pypi', return_value=bad_digest):
            with self.assertRaises(RuntimeError):
                updater.wheel_info('2.8.5')


if __name__ == '__main__':
    unittest.main(verbosity=2)
