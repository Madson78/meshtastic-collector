# 📡 Meshtastic Collector + Dashboard

[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Полноценная система сбора, хранения и визуализации данных для сети **Meshtastic**.

## ✨ Возможности

- 🔌 Подключение через USB или TCP/IP
- 💾 Сохранение сообщений, узлов, позиций, телеметрии в SQLite
- 🌐 Веб-дашборд с чатом и списком узлов
- 🤖 Автоответчик-бот (отвечает на `ping` с traceroute)
- 🔒 Поддержка приватных каналов
- 📊 Сбор статистики LOCAL_STATS
- 🔍 Traceroute с визуализацией
- 🔌 WebSocket для real-time обновлений

## 🚀 Быстрый старт

```bash
# Клонирование
git clone https://github.com/YOUR_USERNAME/meshtastic-collector.git
cd meshtastic-collector

# Установка
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Настройка
cp collector.conf.example collector.conf
nano collector.conf

# Запуск
python3 collector.py      # в одном терминале
python3 dashboard.py      # в другом
