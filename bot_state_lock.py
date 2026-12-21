"""Блокировка и атомарная запись bot_state.json между процессами."""

import fcntl
import json
import os
from contextlib import contextmanager


@contextmanager
def bot_state_lock(path):
    with open(path + '.lock', 'a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def atomic_write_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
