#!/usr/bin/env python3
"""Управление версией локальной библиотеки meshtastic.

Команды:
  --check              проверить PyPI, записать update_status.json
  --update             скачать, проверить и заменить библиотеку
  --version X          обновиться до конкретной версии
  --force              обновить даже если версия не новее
  --rollback           вернуть последнюю резервную копию
  --status             показать update_status.json
  --enable-auto        разрешить обновление при старте коллектора
  --disable-auto       запретить обновление при старте (по умолчанию)
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
VENDOR = BASE / 'vendor'
PACKAGE = VENDOR / 'meshtastic'
VERSION_FILE = VENDOR / 'VERSION'
BACKUPS = VENDOR / 'backups'
STATUS_FILE = BASE / 'update_status.json'
CONFIG_FILE = BASE / 'updater_config.json'
PYPI_URL = 'https://pypi.org/pypi/meshtastic/json'
MAX_WHEEL_SIZE = 32 * 1024 * 1024  # 32 МБ, защита от неожиданно большого скачивания

DEFAULT_CONFIG = {
    'auto_update': False,
    'check_on_start': True,
    'check_interval_hours': 24,
    'backup_keep': 3,
}

_updater_task = {
    'running': False, 'action': None, 'status': 'idle', 'message': '',
    'started_at': None, 'finished_at': None,
}
_task_lock = threading.Lock()

VALIDATE_CODE = (
    "import os, sys;"
    "sys.path.insert(0, os.environ['VENDOR_DIR']);"
    "import meshtastic;"
    "from meshtastic.protobuf import mesh_pb2;"
    "assert mesh_pb2.MeshPacket() is not None;"
    "print('OK')"
)


def now():
    return datetime.now().isoformat(timespec='seconds')


def load_config():
    config = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, encoding='utf-8') as f:
                config.update(json.load(f) or {})
    except (OSError, ValueError) as e:
        print(f'⚠️ updater config: {e}')
    return config


def save_config(config):
    tmp = CONFIG_FILE.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2)
    os.replace(tmp, CONFIG_FILE)


def current_version():
    try:
        if VERSION_FILE.exists():
            return VERSION_FILE.read_text(encoding='utf-8').strip()
    except OSError:
        pass
    try:
        sys.path.insert(0, str(VENDOR))
        from importlib.metadata import version
        return version('meshtastic')
    except Exception:
        return None


def write_status(status, **extra):
    data = {'status': status, 'current_version': current_version(), 'checked_at': now()}
    data.update(extra)
    tmp = STATUS_FILE.with_suffix('.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATUS_FILE)
    return data


def read_status():
    try:
        with open(STATUS_FILE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _pypi(timeout=5):
    with urllib.request.urlopen(PYPI_URL, timeout=timeout) as response:
        return json.load(response)


def latest_version(timeout=5):
    try:
        return _pypi(timeout)['info']['version']
    except Exception as e:
        print(f'⚠️ Не удалось проверить PyPI: {e}')
        return None


def wheel_info(version):
    data = _pypi(timeout=15)
    if data.get('info', {}).get('version') != version:
        raise RuntimeError(f'манифест PyPI не соответствует версии {version}')
    for item in data.get('urls', []):
        if item.get('packagetype') != 'bdist_wheel':
            continue
        filename = item.get('filename', '')
        # Имя wheel обязано содержать запрашиваемую версию (см. PEP 427).
        if f'-{version}-' not in filename:
            continue
        size = item.get('size') or 0
        if size > MAX_WHEEL_SIZE:
            raise RuntimeError(f'wheel слишком большой ({size} байт)')
        digest = (item.get('digests') or {}).get('sha256')
        if not digest:
            raise RuntimeError('в манифесте PyPI нет SHA-256 для wheel')
        return item['url'], filename, digest
    raise RuntimeError(f'wheel для версии {version} не найден')


def is_newer(candidate, base):
    if not candidate:
        return False
    if not base:
        return True
    try:
        from packaging.version import Version
        return Version(candidate) > Version(base)
    except Exception:
        return candidate != base


def check(write=True, timeout=5):
    current = current_version()
    latest = latest_version(timeout)
    declined = load_config().get('declined_version')
    available = bool(latest and is_newer(latest, current))
    result = {
        'current_version': current,
        'latest_version': latest,
        'update_available': available and latest != declined,
        'declined': bool(latest and latest == declined),
        'checked_at': now(),
        'error': None if latest else 'PyPI недоступен',
    }
    if write:
        status = 'declined' if result['declined'] else (
            'update_available' if result['update_available'] else 'up_to_date'
        )
        write_status(status, latest_version=latest,
                     update_available=result['update_available'],
                     declined=result['declined'], error=result['error'])
    return result


def validate(package_dir, expected_version=None):
    env = dict(os.environ, VENDOR_DIR=str(package_dir.parent))
    completed = subprocess.run(
        [sys.executable, '-c', VALIDATE_CODE],
        env=env, capture_output=True, text=True, timeout=60,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip()[:1000] or 'import validation failed')
    if expected_version:
        version_file = package_dir.parent / 'VERSION'
        if version_file.exists() and version_file.read_text(encoding='utf-8').strip() != expected_version:
            raise RuntimeError('VERSION file mismatch')
    return True


def backup_current(version, keep=3):
    if not PACKAGE.exists():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    target = BACKUPS / f'meshtastic-{version or "unknown"}-{stamp}'
    shutil.copytree(PACKAGE, target)
    backups = sorted(BACKUPS.glob('meshtastic-*'), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[keep:]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def swap(new_dir, target_version, keep=3):
    backup = backup_current(current_version(), keep)
    old = PACKAGE.with_name('meshtastic.old')
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    if PACKAGE.exists():
        PACKAGE.rename(old)
    try:
        shutil.move(str(new_dir), str(PACKAGE))
        VERSION_FILE.write_text(target_version, encoding='utf-8')
        validate(PACKAGE, target_version)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        return backup
    except Exception:
        if PACKAGE.exists():
            shutil.rmtree(PACKAGE, ignore_errors=True)
        if old.exists():
            old.rename(PACKAGE)
        raise


def update(version=None, force=False, keep=3):
    config = load_config()
    target = version or latest_version(15)
    if not target:
        raise RuntimeError('не удалось определить версию')
    current = current_version()
    if not force and not is_newer(target, current):
        write_status('up_to_date', latest_version=target, update_available=False)
        return False

    with tempfile.TemporaryDirectory(prefix='meshtastic-update-') as tmp:
        tmp = Path(tmp)
        url, filename, expected_sha256 = wheel_info(target)
        wheel = tmp / filename
        with urllib.request.urlopen(url, timeout=60) as response, open(wheel, 'wb') as out:
            downloaded = 0
            hasher = hashlib.sha256()
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > MAX_WHEEL_SIZE:
                    raise RuntimeError('скачанный wheel превышает допустимый размер')
                hasher.update(chunk)
                out.write(chunk)
        if hasher.hexdigest() != expected_sha256:
            raise RuntimeError('SHA-256 скачанного wheel не совпадает с манифестом PyPI')
        if not zipfile.is_zipfile(wheel):
            raise RuntimeError('скачанный файл не является wheel-архивом')

        extracted = tmp / 'payload'
        extracted.mkdir()
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(extracted)
        package = extracted / 'meshtastic'
        if not package.is_dir():
            raise RuntimeError('в архиве нет пакета meshtastic')

        (extracted / 'VERSION').write_text(target, encoding='utf-8')
        validate(package, target)
        backup = swap(package, target, keep)

    write_status('updated', previous_version=current, latest_version=target,
                 update_available=False, backup=str(backup) if backup else None)
    print(f'✅ Обновлено {current or "?"} → {target}')
    if backup:
        print(f'   Резервная копия: {backup}')
    print('   Перезапустите коллектор для применения новой версии')
    return True


def rollback():
    BACKUPS.mkdir(parents=True, exist_ok=True)
    candidates = sorted(BACKUPS.glob('meshtastic-*'), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError('нет резервных копий для отката')
    source = candidates[0]
    version = source.name.split('-')[1] if '-' in source.name else current_version()
    old = PACKAGE.with_name('meshtastic.rollback-old')
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    if PACKAGE.exists():
        PACKAGE.rename(old)
    try:
        shutil.move(str(source), str(PACKAGE))
        VERSION_FILE.write_text(version, encoding='utf-8')
        validate(PACKAGE, version)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    except Exception:
        if PACKAGE.exists():
            shutil.rmtree(PACKAGE, ignore_errors=True)
        if old.exists():
            old.rename(PACKAGE)
        raise
    write_status('rolled_back', latest_version=version, update_available=False)
    print(f'↩️ Откат выполнен до версии {version}')
    return True


def list_backups():
    if not BACKUPS.exists():
        return []
    result = []
    for path in sorted(BACKUPS.glob('meshtastic-*'),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        parts = path.name.split('-')
        result.append({
            'name': path.name,
            'version': parts[1] if len(parts) > 1 else None,
            'created_at': datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec='seconds'),
        })
    return result


def decline(version=None):
    """Отклонить конкретную версию — она больше не будет предлагаться."""
    version = version or latest_version(5)
    config = load_config()
    config['declined_version'] = version
    save_config(config)
    write_status('declined', latest_version=version,
                 update_available=False, declined=True)
    return version


def get_task():
    with _task_lock:
        return dict(_updater_task)


def _run_task(action, func):
    with _task_lock:
        if _updater_task['running']:
            raise RuntimeError('Другая задача обновления уже выполняется')
        _updater_task.update({
            'running': True, 'action': action, 'status': 'running',
            'message': '', 'started_at': now(), 'finished_at': None,
        })

    def worker():
        try:
            message = func() or ''
            with _task_lock:
                _updater_task.update({'status': 'done', 'message': str(message)})
        except Exception as e:
            with _task_lock:
                _updater_task.update({'status': 'error', 'message': str(e)})
            write_status('error', error=str(e))
        finally:
            with _task_lock:
                _updater_task['running'] = False
                _updater_task['finished_at'] = now()

    threading.Thread(target=worker, daemon=True, name='updater-task').start()
    return get_task()


def start_check():
    def run():
        check()
        return 'проверка завершена'
    return _run_task('check', run)


def start_update(version=None, force=False):
    def run():
        updated = update(version, force)
        return 'обновлено' if updated else 'версия уже актуальна'
    return _run_task('update', run)


def start_rollback():
    def run():
        rollback()
        return 'откат выполнен'
    return _run_task('rollback', run)


def status_payload():
    saved = read_status()
    config = load_config()
    payload = {
        'current_version': current_version(),
        'latest_version': saved.get('latest_version'),
        'status': saved.get('status', 'idle'),
        'update_available': bool(saved.get('update_available')),
        'declined': bool(saved.get('declined')),
        'declined_version': config.get('declined_version'),
        'checked_at': saved.get('checked_at'),
        'error': saved.get('error'),
        'auto_update': bool(config.get('auto_update')),
        'backups': list_backups(),
        'task': get_task(),
    }
    return payload


def start_background_check():
    """Неблокирующая проверка при старте коллектора."""
    config = load_config()
    if not config.get('check_on_start', True):
        return None

    def worker():
        interval_hours = max(1, int(config.get('check_interval_hours', 24) or 24))
        while True:
            try:
                result = check()
                if result['update_available'] and config.get('auto_update'):
                    print(f'🔄 Доступна версия {result["latest_version"]}, автообновление включено')
                    try:
                        update()
                    except Exception as e:
                        print(f'❌ Автообновление не удалось: {e}')
                elif result['update_available']:
                    print(f'🔔 Доступно обновление meshtastic: {result["latest_version"]} '
                          f'(текущая {result["current_version"]}). Команда: python3 updater.py --update')
            except Exception as e:
                print(f'⚠️ updater background check: {e}')
            time.sleep(interval_hours * 3600)

    thread = threading.Thread(target=worker, daemon=True, name='updater-check')
    thread.start()
    return thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--update', action='store_true')
    parser.add_argument('--version', help='целевая версия')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--rollback', action='store_true')
    parser.add_argument('--decline', action='store_true')
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--enable-auto', action='store_true')
    parser.add_argument('--disable-auto', action='store_true')
    args = parser.parse_args()

    try:
        if args.enable_auto or args.disable_auto:
            config = load_config()
            config['auto_update'] = bool(args.enable_auto)
            save_config(config)
            print(f'auto_update = {str(config["auto_update"]).lower()}')
        elif args.rollback:
            rollback()
        elif args.decline:
            print(f'Отклонена версия: {decline(args.version)}')
        elif args.update:
            update(args.version, args.force)
        elif args.status:
            print(json.dumps(status_payload(), indent=2, ensure_ascii=False))
        else:
            result = check()
            print(json.dumps(result, indent=2, ensure_ascii=False))
    except Exception as e:
        write_status('error', error=str(e))
        print(f'❌ {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
