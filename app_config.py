"""Общие настройки из collector.conf (в первую очередь путь к БД).

Путь `db_path` может быть абсолютным или относительным — относительный
считается от каталога проекта (рядом с collector.py), а не от cwd.
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, 'collector.conf')
DEFAULT_DB = 'mesh_data.db'


def read_config(path=CONFIG_FILE):
    values = {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or line.startswith(';'):
                    continue
                if '=' not in line:
                    continue
                key, value = line.split('=', 1)
                key = key.strip().lower()
                value = value.strip().strip('"').strip("'")
                values[key] = value
    except OSError:
        pass
    return values


def resolve_path(value):
    if not value:
        value = DEFAULT_DB
    value = os.path.expanduser(value)
    if not os.path.isabs(value):
        value = os.path.join(BASE_DIR, value)
    return os.path.normpath(value)


def get_db_path(config=None):
    cfg = config if config is not None else read_config()
    return resolve_path(cfg.get('db_path') or cfg.get('db_name') or DEFAULT_DB)


# Служебные (технические) узлы, которые не показываем в списке узлов.
IGNORED_SERVICE_NODE_IDS = frozenset({'!00000001'})


def is_ignored_service_node(node_id):
    """True для служебных узлов вроде !00000001 (0001)."""
    if not node_id:
        return False
    return str(node_id).strip().lower() in IGNORED_SERVICE_NODE_IDS
