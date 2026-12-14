"""Структурированные логи (JSON lines в stderr).

Включаются по умолчанию; отключить: MESH_LOG_JSON=0.
"""

import json
import os
import sys
import threading
from datetime import datetime

import project_log

_JSON = os.environ.get('MESH_LOG_JSON', '1').lower() not in ('0', 'false', 'no', 'off', '')
_LEVELS = {'debug': 10, 'info': 20, 'warning': 30, 'warn': 30, 'error': 40, 'critical': 50}
_MIN_LEVEL = _LEVELS.get(os.environ.get('MESH_LOG_LEVEL', 'warning').lower(), 30)
_lock = threading.Lock()


def _emit(entry):
    line = json.dumps(entry, ensure_ascii=False, default=str)
    with _lock:
        sys.stderr.write(line + '\n')
        sys.stderr.flush()
    project_log.log(entry.get('level', 'info'), line)


def log_event(event, level='info', **fields):
    if not _JSON:
        return
    if _LEVELS.get(str(level).lower(), 20) < _MIN_LEVEL:
        return
    entry = {
        'ts': datetime.now().astimezone().isoformat(timespec='milliseconds'),
        'level': level,
        'event': event,
    }
    entry.update(fields)
    _emit(entry)


def log_access(handler, status=None, size=None):
    if not _JSON:
        return
    try:
        status = int(status)
    except (TypeError, ValueError):
        pass
    fields = {
        'method': getattr(handler, 'command', None),
        'path': getattr(handler, 'path', None),
        'status': status,
        'size': size,
    }
    client = getattr(handler, 'client_address', None)
    if client:
        fields['remote'] = client[0]
    log_event('http_access', **fields)
