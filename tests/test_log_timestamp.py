"""Формат времени в логах: «чч.мм.сс дд.мм.гггг»."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import collector


class LogTimestampFormatTests(unittest.TestCase):
    def test_leading_iso_timestamp_is_humanized(self):
        self.assertEqual(
            collector.humanize_log_timestamp('[2026-12-13T12:10:19] 🔋 97%'),
            '[12.10.19 13.12.2026] 🔋 97%',
        )

    def test_already_humanized_line_is_unchanged(self):
        line = '[12.10.19 13.12.2026] 🔋 97%'
        self.assertEqual(collector.humanize_log_timestamp(line), line)

    def test_line_without_timestamp_is_unchanged(self):
        self.assertEqual(collector.humanize_log_timestamp('🔋 97%'), '🔋 97%')


if __name__ == '__main__':
    unittest.main(verbosity=2)
