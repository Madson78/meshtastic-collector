"""Тесты безопасной раздачи статики дашборда (защита от path traversal)."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dashboard


class StaticPathTests(unittest.TestCase):
    def test_normal_file_is_allowed(self):
        path = dashboard.resolve_static_path('app-map.js')
        self.assertIsNotNone(path)
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(path.startswith(os.path.realpath(dashboard.STATIC_DIR) + os.sep))

    def test_query_string_is_ignored(self):
        path = dashboard.resolve_static_path('index.html?cache=1')
        self.assertIsNotNone(path)
        self.assertTrue(path.endswith(os.sep + 'index.html'))

    def test_parent_traversal_is_blocked(self):
        for value in ('../collector.conf', '../README.md', '../../../../etc/passwd'):
            with self.subTest(value=value):
                self.assertIsNone(dashboard.resolve_static_path(value))

    def test_absolute_path_stays_inside_static(self):
        root = os.path.realpath(dashboard.STATIC_DIR)
        # Ведущий '/' срезается: путь либо отклонён, либо остаётся внутри static.
        for value in ('/etc/passwd', '//etc/passwd', '/../etc/passwd'):
            with self.subTest(value=value):
                path = dashboard.resolve_static_path(value)
                if path is not None:
                    self.assertTrue(path == root or path.startswith(root + os.sep))

    def test_url_encoded_traversal_is_blocked(self):
        for value in ('..%2f..%2f..%2fetc/passwd', '%2e%2e/collector.conf',
                      '..%2F..%2Fetc%2Fpasswd'):
            with self.subTest(value=value):
                self.assertIsNone(dashboard.resolve_static_path(value))

    def test_empty_and_null_byte(self):
        self.assertIsNone(dashboard.resolve_static_path(''))
        self.assertIsNone(dashboard.resolve_static_path('index.html\x00.txt'))

    def test_map_tile_path_parsing(self):
        self.assertEqual(
            dashboard.parse_map_tile_path('/api/map/tile/12/345/678.png'),
            (12, 345, 678),
        )
        self.assertEqual(
            dashboard.parse_map_tile_path('/api/map/tile/0/0/0.png?v=1'),
            (0, 0, 0),
        )
        for bad in (
            '/api/map/tile/12/345/678',  # нет .png — всё равно валидный z/x/y
        ):
            self.assertEqual(dashboard.parse_map_tile_path(bad), (12, 345, 678))
        for bad in (
            '/api/map/tile/20/0/0.png',
            '/api/map/tile/-1/0/0.png',
            '/api/map/tile/2/4/0.png',
            '/api/map/tile/2/0/4.png',
            '/api/map/tile/../../etc/passwd',
            '/api/map/tile/1/2/3/4.png',
            '/api/map/tile/a/b/c.png',
            '/other/path',
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(dashboard.parse_map_tile_path(bad))

    def test_map_tile_cache_path_and_read(self):
        import shutil
        import tempfile
        tmp = tempfile.mkdtemp()
        old_dir = dashboard.MAP_TILE_CACHE_DIR
        dashboard.MAP_TILE_CACHE_DIR = tmp
        try:
            path = dashboard.resolve_map_tile_path(5, 10, 20)
            self.assertTrue(path.startswith(os.path.abspath(tmp) + os.sep))
            self.assertTrue(path.endswith(os.sep + '5' + os.sep + '10' + os.sep + '20.png'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            png = b'\x89PNG\r\n\x1a\n' + b'fake'
            with open(path, 'wb') as f:
                f.write(png)
            self.assertEqual(dashboard.fetch_map_tile(5, 10, 20), png)
            with self.assertRaises(ValueError):
                dashboard.fetch_map_tile(5, 99, 0)
        finally:
            dashboard.MAP_TILE_CACHE_DIR = old_dir
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
