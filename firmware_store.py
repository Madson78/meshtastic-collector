#!/usr/bin/env python3
"""Локальное хранилище прошивок и OTA-обновление ноды по WiFi.

Файлы прошивок лежат в каталоге ``firmware/`` рядом с проектом, метаданные —
в ``firmware/index.json``. Перед началом OTA автоматически сохраняется
резервная копия конфигурации/ключей в ``firmware/backups/``.

Обновление выполняется через ``meshtastic.ota.ESP32WiFiOTA`` и требует:

* ESP32;
* прошивку ноды >= 2.7.18;
* TCP/WiFi-подключение коллектора к ноде (``mode = tcp``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
FIRMWARE_DIR = BASE_DIR / 'firmware'
INDEX_FILE = FIRMWARE_DIR / 'index.json'
BACKUP_DIR = FIRMWARE_DIR / 'backups'
BACKUP_INDEX_FILE = BACKUP_DIR / 'index.json'

MAX_FIRMWARE_SIZE = 16 * 1024 * 1024  # 16 МБ
MIN_FIRMWARE_VERSION = (2, 7, 18)

_index_lock = threading.RLock()
_ota_lock = threading.RLock()

# Уведомления прошивки (ClientNotification), полученные во время текущей OTA-задачи.
_ota_events: List[Dict[str, str]] = []

# Сколько ждём ответ устройства на запрос перехода в OTA-режим.
OTA_SWITCH_WAIT_SECONDS = 5.0

# Уведомления, означающие отказ устройства начать OTA (прошивка Meshtastic 2.8+).
_OTA_REJECTION_HINTS = {
    'OTA_INVALID_HASH': 'Устройство отклонило OTA: неверный хеш файла прошивки.',
    'OTA_LOADER_PARTITION_MISSING': (
        'Устройство отклонило OTA: не найден раздел OTA Loader.'
    ),
    'OTA_LOADER_INVALID': (
        'Устройство отклонило OTA: OTA Loader отсутствует или повреждён.'
    ),
    'OTA_MODE_UNSUPPORTED': (
        'Устройство отклонило OTA: OTA Loader не поддерживает режим WiFi.'
    ),
    'OTA_PARTITION_SWITCH_FAILED': (
        'Устройство не смогло переключиться на OTA-раздел.'
    ),
}

_OTA_USB_HINT = (
    ' OTA по WiFi на этой ноде сейчас невозможно: прошейте прошивку по USB '
    '(с валидным OTA Loader), после чего повторите OTA по WiFi.'
)

_ota_task: Dict[str, Any] = {
    'running': False,
    'status': 'idle',
    'phase': 'idle',
    'progress': 0,
    'bytes_sent': 0,
    'bytes_total': 0,
    'firmware_id': None,
    'version': None,
    'filename': None,
    'backup_id': None,
    'backup_name': None,
    'message': '',
    'started_at': None,
    'finished_at': None,
}


def now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def parse_version(value: Any) -> Optional[tuple]:
    """Выделить числовую версию из строки вида ``2.8.4.54c4bfa``."""
    if not value:
        return None
    match = re.match(r'\s*v?(\d+)\.(\d+)(?:\.(\d+))?', str(value))
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


def _ensure_dir() -> None:
    FIRMWARE_DIR.mkdir(parents=True, exist_ok=True)


def _ensure_backup_dir() -> None:
    _ensure_dir()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def _read_index() -> List[dict]:
    try:
        with open(INDEX_FILE, encoding='utf-8') as handle:
            data = json.load(handle)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except (OSError, ValueError):
        pass
    return []


def _write_index(entries: List[dict]) -> None:
    _ensure_dir()
    tmp = INDEX_FILE.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(entries, handle, indent=2, ensure_ascii=False)
    os.replace(tmp, INDEX_FILE)


def _read_backup_index() -> List[dict]:
    try:
        with open(BACKUP_INDEX_FILE, encoding='utf-8') as handle:
            data = json.load(handle)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except (OSError, ValueError):
        pass
    return []


def _write_backup_index(entries: List[dict]) -> None:
    _ensure_backup_dir()
    tmp = BACKUP_INDEX_FILE.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(entries, handle, indent=2, ensure_ascii=False)
    os.replace(tmp, BACKUP_INDEX_FILE)


def _safe_json(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _safe_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(v) for v in value]
    return str(value)


def _vendor_sys_path() -> None:
    import sys
    vendor = str(BASE_DIR / 'vendor')
    if os.path.isdir(vendor) and vendor not in sys.path:
        sys.path.insert(0, vendor)


def _local_user_snapshot(iface: Any) -> dict:
    user = {}
    try:
        local = getattr(iface, 'localNode', None)
        if local and hasattr(local, 'getMyNodeInfo'):
            node_info = local.getMyNodeInfo() or {}
            user = dict((node_info.get('user') or {}))
    except Exception:
        user = {}
    if not user:
        try:
            getter = getattr(iface, 'getMyUser', None)
            if getter:
                user = dict(getter() or {})
        except Exception:
            user = {}
    return user


def _fallback_config_text(iface: Any, error: Optional[str] = None) -> str:
    """Аварийный снимок конфига, если ``export_config`` не сработал.

    Конфиг, модули и каналы сериализуются из protobuf-объектов, ключи
    остаются в base64-представлении protobuf.
    """
    from google.protobuf.json_format import MessageToDict

    local = getattr(iface, 'localNode', None)
    data: Dict[str, Any] = {
        'backup_format': 'fallback',
        'created_at': now(),
        'export_error': error,
        'user': _local_user_snapshot(iface),
    }
    for key, attr in (('config', 'localConfig'), ('module_config', 'moduleConfig')):
        try:
            value = getattr(local, attr, None) if local is not None else None
            data[key] = MessageToDict(value) if value is not None else {}
        except Exception as exc:  # noqa: BLE001
            data[key] = {'error': str(exc)}
    try:
        channels = getattr(local, 'channels', None) if local is not None else None
        data['channels'] = [
            MessageToDict(channel) for channel in (channels or [])
            if channel is not None
        ]
    except Exception as exc:  # noqa: BLE001
        data['channels'] = {'error': str(exc)}

    try:
        import yaml
        return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    except Exception:  # noqa: BLE001 - PyYAML может отсутствовать
        return json.dumps(data, indent=2, ensure_ascii=False)


def create_config_backup(iface: Any, reason: str = 'manual', keep: int = 50) -> dict:
    """Сохранить YAML-конфиг и JSON-снимок состояния ноды перед OTA."""
    if iface is None:
        raise RuntimeError('Радио не подключено')

    _vendor_sys_path()
    from meshtastic.__main__ import export_config

    # export_config читает глобальный mt_config.camel_case.
    import meshtastic.__main__ as main_mod
    mt_config = getattr(main_mod, 'mt_config', None)
    old_camel = getattr(mt_config, 'camel_case', None) if mt_config else None
    if mt_config is not None:
        mt_config.camel_case = False
    yaml_error = None
    try:
        yaml_text = export_config(iface)
    except Exception as exc:  # noqa: BLE001 - нужен резервный снимок
        yaml_error = str(exc)
        print(f'[Firmware] export_config failed, fallback snapshot: {exc}')
        yaml_text = _fallback_config_text(iface, yaml_error)
    finally:
        if mt_config is not None and old_camel is not None:
            mt_config.camel_case = old_camel

    metadata = getattr(iface, 'metadata', None)
    node_info = {}
    local_node = getattr(iface, 'localNode', None)
    try:
        if local_node is not None and hasattr(local_node, 'getMyNodeInfo'):
            node_info = _safe_json(local_node.getMyNodeInfo() or {})
    except Exception:
        node_info = {}
    if not node_info:
        try:
            getter = getattr(iface, 'getMyNodeInfo', None)
            if getter:
                node_info = _safe_json(getter() or {})
        except Exception:
            node_info = {}

    def _node_name(method: str) -> Optional[str]:
        for target in (iface, local_node):
            getter = getattr(target, method, None)
            if not callable(getter):
                continue
            try:
                value = getter()
            except Exception:
                continue
            if value:
                return value
        return None

    moment = datetime.now()
    created_at = moment.isoformat(timespec='microseconds')
    snapshot = {
        'created_at': created_at,
        'reason': reason,
        'node': {
            'id': _local_user_snapshot(iface).get('id'),
            'long_name': _node_name('getLongName'),
            'short_name': _node_name('getShortName'),
            'firmware_version': getattr(metadata, 'firmware_version', None),
            'hw_model': getattr(metadata, 'hw_model', None),
            'hostname': getattr(iface, 'hostname', None),
        },
        'my_node_info': node_info,
    }

    stamp = moment.strftime('%Y%m%d-%H%M%S')
    node_id = str(snapshot['node'].get('id') or 'node').replace('!', '')
    backup_id = uuid.uuid4().hex[:12]
    base = f'config_{stamp}_{node_id}_{backup_id[:6]}'
    yaml_name = base + '.yaml'
    json_name = base + '.json'

    with _index_lock:
        _ensure_backup_dir()
        (BACKUP_DIR / yaml_name).write_text(yaml_text, encoding='utf-8')
        (BACKUP_DIR / json_name).write_text(
            json.dumps(snapshot, indent=2, ensure_ascii=False),
            encoding='utf-8',
        )
        entry = {
            'id': backup_id,
            'created_at': snapshot['created_at'],
            'reason': reason,
            'node_id': snapshot['node'].get('id'),
            'firmware_version': snapshot['node'].get('firmware_version'),
            'yaml_name': yaml_name,
            'json_name': json_name,
            'yaml_size': len(yaml_text.encode('utf-8')),
            'has_private_key': ('privateKey:' in yaml_text) or ('private_key:' in yaml_text),
            'fallback': bool(yaml_error),
            'export_error': yaml_error,
        }
        entries = _read_backup_index()
        entries.append(entry)
        entries.sort(key=lambda item: item.get('created_at') or '', reverse=True)
        keep = max(1, int(keep))
        for stale in entries[keep:]:
            for name_key in ('yaml_name', 'json_name'):
                stale_name = stale.get(name_key) or ''
                if stale_name:
                    try:
                        stale_path = BACKUP_DIR / stale_name
                        if stale_path.is_file():
                            stale_path.unlink()
                    except OSError:
                        pass
        entries = entries[:keep]
        _write_backup_index(entries)
    return entry


def list_backups(limit: int = 20) -> List[dict]:
    with _index_lock:
        entries = _read_backup_index()
        alive = []
        changed = False
        for item in entries:
            yaml_name = item.get('yaml_name') or ''
            if yaml_name and (BACKUP_DIR / yaml_name).is_file():
                alive.append(item)
            else:
                changed = True
        if changed:
            _write_backup_index(alive)
        alive.sort(key=lambda item: item.get('created_at') or '', reverse=True)
        return alive[:max(1, int(limit))]


def delete_backup(backup_id: Optional[str]) -> bool:
    if not backup_id:
        raise ValueError('Резервная копия не найдена')
    with _index_lock:
        entries = _read_backup_index()
        target = next((item for item in entries if item.get('id') == backup_id), None)
        if target is None:
            raise ValueError('Резервная копия не найдена')
        for name_key in ('yaml_name', 'json_name'):
            name = target.get(name_key) or ''
            if name:
                try:
                    path = BACKUP_DIR / name
                    if path.is_file():
                        path.unlink()
                except OSError:
                    pass
        _write_backup_index([item for item in entries if item.get('id') != backup_id])
    return True


def list_firmware() -> List[dict]:
    """Список загруженных прошивок (свежие сверху).

    Записи, у которых пропал файл на диске, автоматически вычищаются.
    """
    with _index_lock:
        entries = _read_index()
        alive = []
        changed = False
        for entry in entries:
            stored_name = entry.get('stored_name') or ''
            if stored_name and (FIRMWARE_DIR / stored_name).is_file():
                alive.append(entry)
            else:
                changed = True
        if changed:
            _write_index(alive)
        alive.sort(key=lambda item: item.get('uploaded_at') or '', reverse=True)
        return alive


def get_firmware(firmware_id: Optional[str]) -> Optional[dict]:
    if not firmware_id:
        return None
    for entry in list_firmware():
        if entry.get('id') == firmware_id:
            return entry
    return None


def _sanitize_name(name: Any) -> str:
    name = os.path.basename(str(name or '')).strip()
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', name)
    return name or 'firmware.bin'


def save_firmware(original_name: Any, version: Any, data: bytes) -> dict:
    """Сохранить загруженный ``.bin`` и вернуть его метаданные."""
    name = _sanitize_name(original_name)
    if not name.lower().endswith('.bin'):
        raise ValueError('Прошивка должна быть файлом .bin')
    data = bytes(data or b'')
    if not data:
        raise ValueError('Пустой файл прошивки')
    if len(data) > MAX_FIRMWARE_SIZE:
        raise ValueError(
            'Файл слишком большой (максимум %d МБ)' % (MAX_FIRMWARE_SIZE // (1024 * 1024))
        )

    firmware_id = uuid.uuid4().hex[:12]
    stored_name = f'{firmware_id}.bin'
    version = str(version or '').strip() or Path(name).stem

    entry = {
        'id': firmware_id,
        'version': version,
        'original_name': name,
        'stored_name': stored_name,
        'size': len(data),
        'sha256': hashlib.sha256(data).hexdigest(),
        'uploaded_at': now(),
    }

    with _index_lock:
        _ensure_dir()
        with open(FIRMWARE_DIR / stored_name, 'wb') as handle:
            handle.write(data)
        entries = _read_index()
        entries.append(entry)
        _write_index(entries)
    return entry


def delete_firmware(firmware_id: Optional[str]) -> bool:
    entry = get_firmware(firmware_id)
    if not entry:
        raise ValueError('Прошивка не найдена')

    with _ota_lock:
        if _ota_task.get('running') and _ota_task.get('firmware_id') == firmware_id:
            raise RuntimeError('Нельзя удалить прошивку во время обновления')

    with _index_lock:
        entries = [item for item in _read_index() if item.get('id') != firmware_id]
        _write_index(entries)
        path = FIRMWARE_DIR / (entry.get('stored_name') or '')
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    return True


# ==================== OTA ====================

def _set_task(**values: Any) -> None:
    with _ota_lock:
        _ota_task.update(values)


def get_ota_task() -> dict:
    with _ota_lock:
        return dict(_ota_task)


def handle_client_notification(type_name: str, message: str = '') -> None:
    """Сохранить ClientNotification прошивки для работающей OTA-задачи.

    Вызывается из collector.onClientNotification. Вне активной OTA-задачи
    уведомления игнорируются.
    """
    if not type_name:
        return
    with _ota_lock:
        if not _ota_task.get('running'):
            return
        _ota_events.append({'type': str(type_name), 'message': str(message or '')})


def _ota_error_from_notification(type_name: str, message: str = '') -> str:
    text = _OTA_REJECTION_HINTS.get(type_name) or (
        f'Устройство отклонило OTA ({type_name}).'
    )
    text += f' [{type_name}]'
    if type_name in ('OTA_LOADER_INVALID', 'OTA_LOADER_PARTITION_MISSING'):
        text += _OTA_USB_HINT
    if message:
        text += f' Ответ устройства: {message}'
    return text


def _wait_for_ota_switch(timeout: Optional[float] = None) -> tuple:
    """Дождаться реакции ноды на startOTA.

    Возвращает (ok, error_message). При отказе устройства (OTA_LOADER_INVALID
    и т.п.) сразу возвращает ошибку, чтобы не пытаться подключаться к OTA-порту.
    При OTA_REBOOTING или отсутствии уведомления возвращает (True, None).
    """
    wait = OTA_SWITCH_WAIT_SECONDS if timeout is None else timeout
    deadline = time.monotonic() + wait
    while True:
        with _ota_lock:
            events = list(_ota_events)
        for event in events:
            type_name = event.get('type') or ''
            if type_name == 'OTA_REBOOTING':
                return True, None
            if type_name in _OTA_REJECTION_HINTS:
                return False, _ota_error_from_notification(
                    type_name, event.get('message') or ''
                )
        if time.monotonic() >= deadline:
            return True, None
        time.sleep(0.1)


def _node_firmware_version(iface: Any) -> Optional[str]:
    metadata = getattr(iface, 'metadata', None)
    if metadata is None:
        return None
    return getattr(metadata, 'firmware_version', None)


def start_ota(firmware_id: Optional[str], iface_ref: list, interface_lock) -> dict:
    """Запустить OTA-обновление в фоновом потоке и вернуть состояние задачи."""
    entry = get_firmware(firmware_id)
    if not entry:
        raise ValueError('Прошивка не найдена')

    with _ota_lock:
        if _ota_task.get('running'):
            raise RuntimeError('Обновление уже выполняется')
        _ota_events.clear()
        _ota_task.update({
            'running': True,
            'status': 'running',
            'phase': 'preparing',
            'progress': 0,
            'bytes_sent': 0,
            'bytes_total': entry.get('size', 0),
            'firmware_id': firmware_id,
            'version': entry.get('version'),
            'filename': entry.get('original_name'),
            'backup_id': None,
            'backup_name': None,
            'message': 'Подготовка...',
            'started_at': now(),
            'finished_at': None,
        })

    thread = threading.Thread(
        target=_ota_worker,
        args=(entry, iface_ref, interface_lock),
        daemon=True,
        name='firmware-ota',
    )
    thread.start()
    return get_ota_task()


def _ota_worker(entry: dict, iface_ref: list, interface_lock) -> None:
    try:
        with interface_lock:
            iface = iface_ref[0] if iface_ref else None
        if iface is None:
            raise RuntimeError('Радио не подключено')

        hostname = getattr(iface, 'hostname', None)
        if not hostname:
            raise RuntimeError('OTA по WiFi возможен только при TCP-подключении к ноде')

        local_node = getattr(iface, 'localNode', None)
        if local_node is None:
            raise RuntimeError('Локальная нода недоступна')

        firmware_version = _node_firmware_version(iface)
        parsed = parse_version(firmware_version)
        if parsed and parsed < MIN_FIRMWARE_VERSION:
            raise RuntimeError(
                f'Прошивка ноды {firmware_version} старее 2.7.18 — '
                'OTA по WiFi не поддерживается, обновите по USB'
            )

        path = FIRMWARE_DIR / (entry.get('stored_name') or '')
        if not path.is_file():
            raise RuntimeError('Файл прошивки не найден на диске')

        _set_task(
            phase='backup',
            progress=1,
            message='Сохранение резервной копии конфигурации и ключей...',
        )
        try:
            backup = create_config_backup(iface, reason='ota')
        except Exception as exc:  # noqa: BLE001 - без бэкапа не прошиваем
            raise RuntimeError(
                'Не удалось сохранить резервную копию конфигурации: '
                f'{exc}. Прошивка отменена.'
            ) from exc
        _set_task(
            backup_id=backup.get('id'),
            backup_name=backup.get('yaml_name'),
            message='Резервная копия сохранена. Подготовка OTA...',
        )
        print(f"[Firmware] backup: {backup.get('yaml_name')}")

        # vendor должен быть в sys.path и в тестах, и в коллекторе.
        import sys
        vendor = str(BASE_DIR / 'vendor')
        if os.path.isdir(vendor) and vendor not in sys.path:
            sys.path.insert(0, vendor)
        from meshtastic.ota import ESP32WiFiOTA
        from meshtastic.protobuf import admin_pb2

        _set_task(phase='hashing', progress=2, message='Расчёт SHA-256...')
        ota = ESP32WiFiOTA(str(path), hostname)

        _set_task(
            phase='requesting',
            progress=3,
            message='Запрос перехода ноды в OTA-режим...',
        )
        started_at = time.monotonic()
        local_node.startOTA(
            ota_mode=admin_pb2.OTAMode.OTA_WIFI,
            ota_file_hash=ota.hash_bytes(),
        )

        _set_task(phase='waiting', progress=4, message='Ожидание OTA-режима...')
        ok, switch_error = _wait_for_ota_switch(OTA_SWITCH_WAIT_SECONDS)
        if not ok:
            raise RuntimeError(switch_error)

        # Как и раньше, даём ноде время перезагрузиться в OTA Loader.
        remaining = 5.0 - (time.monotonic() - started_at)
        if remaining > 0:
            time.sleep(remaining)

        def on_progress(sent: int, total: int) -> None:
            percent = int(sent * 100 / total) if total else 0
            _set_task(
                phase='flashing',
                progress=max(4, min(99, percent)),
                bytes_sent=sent,
                bytes_total=total,
                message=f'Передача прошивки: {percent}%',
            )

        for attempt in range(1, 6):
            try:
                _set_task(phase='flashing', message='Передача прошивки...')
                ota.update(progress_callback=on_progress)
                break
            except Exception as exc:  # noqa: BLE001 - нужен текст ошибки устройства
                if attempt >= 5:
                    raise
                _set_task(
                    phase='retrying',
                    message=f'Повтор {attempt}/4 после ошибки: {exc}',
                )
                time.sleep(2)

        backup_name = get_ota_task().get('backup_name')
        _set_task(
            status='done',
            phase='done',
            progress=100,
            message=(
                'Прошивка успешно передана. Нода перезагружается...'
                + (f' Бэкап: {backup_name}' if backup_name else '')
            ),
        )
    except Exception as exc:  # noqa: BLE001 - состояние задачи должно быть видимым
        print(f'[Firmware] OTA failed: {exc}')
        _set_task(status='error', phase='error', message=str(exc))
    finally:
        _set_task(running=False, finished_at=now())
