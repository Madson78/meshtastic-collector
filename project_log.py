"""Логи проекта: локальные файлы с ротацией по дням и хранением 7 дней.

Ротацию и очистку делает сам проект (без logrotate): файл меняется в полночь,
старые файлы удаляются при обращении к логам (не реже раза в час).
"""

import os
import threading
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = Path(os.environ.get('MESH_LOG_DIR', str(BASE_DIR / 'logs')))
RETENTION_DAYS = 7
FILE_PREFIX = 'mesh3-'
FILE_SUFFIX = '.log'
MAX_HISTORY = 500

_lock = threading.RLock()
_current_day: Optional[str] = None
_handle = None
_last_cleanup = 0.0
_history: deque = deque(maxlen=MAX_HISTORY)


def _today() -> str:
    return date.today().isoformat()


def _path_for(day: str) -> Path:
    return LOG_DIR / f'{FILE_PREFIX}{day}{FILE_SUFFIX}'


def _close_handle():
    global _handle
    if _handle is not None:
        try:
            _handle.flush()
            _handle.close()
        except Exception:
            pass
        _handle = None


def _open_handle(day: str):
    global _handle, _current_day
    if _handle is not None and _current_day == day:
        return _handle
    _close_handle()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _handle = open(_path_for(day), 'a', encoding='utf-8', buffering=1)
    _current_day = day
    return _handle


def cleanup(retention_days: int = RETENTION_DAYS):
    """Удаляет файлы старше срока хранения (по дате в имени)."""
    try:
        if not LOG_DIR.exists():
            return 0
        cutoff = date.today() - timedelta(days=max(1, int(retention_days)) - 1)
        removed = 0
        with _lock:
            for path in LOG_DIR.glob(f'{FILE_PREFIX}*{FILE_SUFFIX}'):
                try:
                    day = date.fromisoformat(path.stem[len(FILE_PREFIX):])
                except (ValueError, IndexError):
                    continue
                if day < cutoff:
                    if _handle is not None and path == _path_for(_current_day or ''):
                        continue
                    path.unlink(missing_ok=True)
                    removed += 1
        return removed
    except Exception:
        return 0


def _maybe_rotate_and_cleanup():
    import time

    global _last_cleanup
    day = _today()
    with _lock:
        if _current_day != day:
            _open_handle(day)
        if time.monotonic() - _last_cleanup >= 3600:
            _last_cleanup = time.monotonic()
            cleanup()


def append(line: str):
    """Пишет готовую строку в лог текущего дня."""
    if not line:
        return
    text = str(line).rstrip('\n')
    if not text.strip():
        return
    try:
        _maybe_rotate_and_cleanup()
        with _lock:
            handle = _open_handle(_today())
            handle.write(text + '\n')
            handle.flush()
    except Exception:
        # Логирование не должно ронять коллектор.
        pass


def log(level: str, message: str):
    """Пишет структурированную строку с таймштампом и уровнем."""
    ts = datetime.now().strftime('%H.%M.%S %d.%m.%Y')
    append(f'[{ts}] [{str(level).upper()}] {message}')


def remember(entry: Dict[str, str]):
    """Кладёт запись в кольцевой буфер для отправки новым WS-клиентам."""
    if not entry:
        return
    with _lock:
        _history.append({
            'level': entry.get('level') or 'INFO',
            'message': entry.get('message') or '',
            'timestamp': entry.get('timestamp') or datetime.now().isoformat(timespec='seconds'),
        })


def recent(limit: int = 200) -> List[Dict[str, str]]:
    """Последние записи (сначала из памяти, затем из файлов)."""
    limit = max(0, int(limit))
    with _lock:
        result = list(_history)[-limit:]
    if len(result) >= limit:
        return result[-limit:]

    # Догружаем из файлов текущего и предыдущего дней.
    need = limit - len(result)
    lines: List[str] = []
    try:
        for delta in (0, 1, 2):
            path = _path_for((date.today() - timedelta(days=delta)).isoformat())
            if path.exists():
                with open(path, 'r', encoding='utf-8', errors='replace') as handle:
                    lines.extend(handle.readlines())
                if len(lines) >= need:
                    break
    except Exception:
        pass

    parsed = [_parse_line(line) for line in lines[-need:]]
    return parsed + result


def _parse_line(line: str) -> Dict[str, str]:
    text = line.rstrip('\n')
    level = 'INFO'
    timestamp = ''
    if text.startswith('['):
        end = text.find(']')
        if end > 0:
            timestamp = text[1:end]
            rest = text[end + 1:].lstrip()
            if rest.startswith('['):
                end2 = rest.find(']')
                if end2 > 0:
                    level = rest[1:end2]
                    rest = rest[end2 + 1:].lstrip()
            text = rest
    return {'level': level, 'message': text, 'timestamp': timestamp}


def install_stdout_capture():
    """Перенаправляет print в файл, оставляя вывод в терминале."""
    import sys

    class Capture:
        def __init__(self, original):
            self.original = original
            self._buffer = ''
            self._lock = threading.Lock()

        def write(self, text):
            with self._lock:
                if self.original:
                    self.original.write(text)
                    self.original.flush()
                if not text:
                    return
                self._buffer += text
                while '\n' in self._buffer:
                    line, self._buffer = self._buffer.split('\n', 1)
                    if line.strip():
                        append(line)

        def flush(self):
            if self.original:
                self.original.flush()

        def isatty(self):
            return False

    if not isinstance(sys.stdout, Capture):
        sys.stdout = Capture(sys.stdout)


def status() -> Dict[str, object]:
    return {
        'dir': str(LOG_DIR),
        'current': str(_path_for(_current_day or _today())),
        'retention_days': RETENTION_DAYS,
        'history': len(_history),
    }
