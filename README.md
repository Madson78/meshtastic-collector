# Mesh3

Сбор телеметрии Meshtastic: коллектор подключается к ноде по serial/BLE/TCP,
складывает сообщения, позиции и пакеты в SQLite, веб-дашборд отдаёт их на
порт `8080` (API — `8765`).

## Состав

- `collector.py` — подключение к ноде, приём/отправка, запись в `mesh_data.db`.
- `dashboard.py` — раздача статики и прокси `/api/*` на коллектор.
- `api.py` — HTTP API на `127.0.0.1:8765`.
- `updater.py` — проверка/установка обновлений и откат.
- `bot.py`, `ack_nak.py`, `traceroute.py`, `node_utils.py` — вспомогательная логика.
- `message_queue.py` — очередь отправки сообщений с интервалом 2 с между пакетами
  (прошивка отклоняет более частые TEXT_MESSAGE_APP как RATE_LIMIT_EXCEEDED).
- `vendor/meshtastic` — зафиксированная версия клиента Meshtastic (2.7.11+master.795a0f00, протобафы 2.8.3).
- `static/` — фронтенд (разбит на модули `app-*.js`).

## Запуск

```bash
cp collector.conf.example collector.conf   # укажите адрес/порт своей ноды
./scripts/install_deps.sh             # создать venv проекта и поставить зависимости
./scripts/start-collector.sh          # коллектор
./scripts/start-dashboard.sh          # дашборд → http://<host>:8080
```

`install_deps.sh` создаёт `venv/` рядом с проектом (не в `/root`) и ставит
зависимости из `requirements.txt`. Проверить окружение без изменений можно
командой `./scripts/install_deps.sh --check`. Он также создаёт
`venv/bin/meshtastic` — обёртку для CLI из `vendor/`, поэтому команды
`NodeUtils` больше не запускаются через `python -c` с подменой версии.

Стартовые скрипты ищут Python в таком порядке: `MESH_PYTHON`, `venv`/`.venv`
проекта, `VIRTUAL_ENV`, затем системный `python3` из `PATH`. Интерпретатор
выбирается, только если в нём импортируются все нужные модули (включая
`vendor/meshtastic`). Если такого Python нет — запуск прерывается с подсказкой
запустить `install_deps.sh`. При нестандартном расположении окружения задайте:

```ini
Environment=MESH_PYTHON=/path/to/venv/bin/python
```

Выбранный интерпретатор виден в journal: `[start] Python: ...`.

Либо через systemd:

```bash
sudo cp deploy/meshtastic-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now meshtastic-collector meshtastic-dashboard
```

Перед установкой поправьте `User=` и пути в юнитах.

## Обновление

Распакуйте архив во временный каталог и запустите:

```bash
tar -xzf mesh3_build_*.tar.gz -C /tmp
sudo /tmp/Mesh3_build/scripts/update.sh /home/Mesh3_build --restart
```

Скрипт сохраняет `collector.conf`, БД, `.api_key`, `bot_state.json`,
`bot_config.json`, `updater_config.json` и `venv`, а перед обновлением делает
бэкап в `backups/`. После копирования файлов он запускает
`scripts/install_deps.sh`, поэтому зависимости обновляются вместе с кодом.

## База данных

Путь задаётся в `collector.conf`:

```ini
# абсолютный или относительный (от каталога проекта)
db_path = mesh_data.db
```

`db_path` используют коллектор, дашборд и бот. Если указан относительный путь,
он считается от каталога, где лежит `collector.py`, а не от текущей директории
процесса.

В таблице `nodes` поле `last_heard` хранит реальное время последнего приёма
узла из NodeDB устройства (`lastHeard`, epoch-секунды). Оно не сбрасывается при
перезапуске коллектора; `last_seen` синхронизируется с ним, а API `/nodes`
возвращает оба поля (`lastSeen`, `lastHeard`).

## Обновления

```bash
./scripts/check-updates.sh        # только проверка
python3 updater.py --update       # установить доступную версию
python3 updater.py --rollback     # откатиться на последний бэкап
python3 updater.py --status       # состояние
```

Настройки — `updater_config.json` (`auto_update`, `check_on_start`,
`check_interval_hours`, `backup_keep`). В веб-интерфейсе есть вкладка
«Обновления».

## Логи

Доступ и ошибки пишутся в stderr в формате JSON lines (поле `event`,
например `http_access`). По умолчанию уровень `warning`, поэтому
`http_access` (info) не печатается. Настройки: `MESH_LOG_LEVEL` (default
`warning`), `MESH_LOG_JSON=0` — полностью отключить.

Дубли всех логов пишутся в `logs/mesh3-YYYY-MM-DD.log`. Ротация по дням и
удаление файлов старше 7 дней делает сам проект (`project_log.py`), без
системного logrotate. Каталог можно переопределить через `MESH_LOG_DIR`.
При подключении WebSocket новому клиенту отправляется история последних
200 записей, поэтому после обновления страницы панель логов не начинается
с единственной строки «клиент подключён».

## Тесты

```bash
bash tests/run_tests.sh
```

Прогоняет компиляцию Python, API-тесты на временной БД и smoke-загрузку всех
скриптов фронтенда.

## Firmware 2.8

- Имя узла: до 24 байт UTF-8 (`short_name` — до 4 байт).
- Позиция `0,0` считается отсутствующей и не сохраняется.
- Node ID теперь выводится из публичного ключа, поэтому после обновления
  старые записи в `nodes` могут остаться «призраками». Отчёт и безопасная
  очистка:

```bash
python3 migrate_node_ids.py --days 30            # только показать
python3 migrate_node_ids.py --days 30 --apply    # удалить, сделав бэкап
```
