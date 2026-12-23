"""Тесты локальных логов проекта: ротация и глубина хранения 7 дней."""

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import project_log


class ProjectLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_dir = project_log.LOG_DIR
        self._old_handle = project_log._handle
        self._old_day = project_log._current_day
        self._old_history = list(project_log._history)
        project_log.LOG_DIR = Path(self.tmp.name)
        project_log._handle = None
        project_log._current_day = None
        project_log._history.clear()

    def tearDown(self):
        project_log._close_handle()
        project_log.LOG_DIR = self._old_dir
        project_log._handle = self._old_handle
        project_log._current_day = self._old_day
        project_log._history.extend(self._old_history)
        self.tmp.cleanup()

    def test_append_writes_daily_file(self):
        project_log.append('первая строка')
        project_log.append('вторая строка')
        path = project_log.LOG_DIR / f'mesh3-{date.today().isoformat()}.log'
        self.assertTrue(path.exists())
        self.assertEqual(path.read_text(encoding='utf-8').splitlines(),
                         ['первая строка', 'вторая строка'])

    def test_cleanup_removes_files_older_than_7_days(self):
        old = date.today() - timedelta(days=8)
        fresh = date.today() - timedelta(days=2)
        for day in (old, fresh):
            (project_log.LOG_DIR / f'mesh3-{day.isoformat()}.log').write_text('x', encoding='utf-8')
        removed = project_log.cleanup()
        self.assertEqual(removed, 1)
        self.assertFalse((project_log.LOG_DIR / f'mesh3-{old.isoformat()}.log').exists())
        self.assertTrue((project_log.LOG_DIR / f'mesh3-{fresh.isoformat()}.log').exists())

    def test_remember_and_recent_keep_order(self):
        for i in range(5):
            project_log.remember({'level': 'INFO', 'message': f'msg{i}', 'timestamp': f't{i}'})
        recent = project_log.recent(3)
        self.assertEqual([e['message'] for e in recent], ['msg2', 'msg3', 'msg4'])

    def test_recent_reads_file_when_memory_is_empty(self):
        path = project_log.LOG_DIR / f'mesh3-{date.today().isoformat()}.log'
        path.write_text('[t1] [INFO] файл 1\n[t2] [WARNING] файл 2\n', encoding='utf-8')
        recent = project_log.recent(2)
        self.assertEqual([e['message'] for e in recent], ['файл 1', 'файл 2'])
        self.assertEqual(recent[1]['level'], 'WARNING')

    def test_parse_line_preserves_unknown_tag_and_infers_level(self):
        parsed = project_log._parse_line('[t1] [ROUTING_DEBUG] from=!abc\n')
        self.assertEqual(parsed['level'], 'DEBUG')
        self.assertIn('[ROUTING_DEBUG]', parsed['message'])

    def test_neutral_timestamp_infers_level(self):
        parsed = project_log._parse_line('[15.08.53 21.12.2026] ❌ NAK: TEST\n')
        self.assertEqual(parsed['level'], 'ERROR')
        self.assertEqual(parsed['timestamp'], '15.08.53 21.12.2026')
        self.assertEqual(parsed['message'], '❌ NAK: TEST')
        self.assertEqual(project_log.infer_level('⚠️ Таймаут'), 'WARNING')
        self.assertEqual(project_log.infer_level('[BOT DEBUG] ping'), 'DEBUG')
        self.assertEqual(project_log.infer_level('обычное сообщение'), 'INFO')

    def test_log_uses_human_readable_timestamp(self):
        project_log.log('INFO', 'привет')
        project_log._close_handle()
        path = project_log.LOG_DIR / f'mesh3-{date.today().isoformat()}.log'
        text = path.read_text(encoding='utf-8')
        self.assertRegex(text, r'^\[\d{2}\.\d{2}\.\d{2} \d{2}\.\d{2}\.\d{4}\] \[INFO\] привет$')


if __name__ == '__main__':
    unittest.main(verbosity=2)
