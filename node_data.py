#!/usr/bin/env python3
"""
Расширенная модель данных узла Meshtastic
Аналог Java-класса NodeData
"""

from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from datetime import datetime


@dataclass
class NodeData:
    """Данные одной ноды Meshtastic-сети"""
    
    # Основные идентификаторы
    node_num: int
    node_id: str = ""
    long_name: str = ""
    short_name: str = ""
    
    # Позиция
    latitude: float = 0.0
    longitude: float = 0.0
    altitude: int = 0
    
    # Метаданные устройства
    role: str = "CLIENT"
    hw_model: str = ""
    firmware_version: str = ""
    public_key: bytes = field(default_factory=bytes)
    
    # Метрики устройства (телеметрия)
    battery_level: int = 0
    voltage: float = 0.0
    channel_utilization: float = 0.0
    air_util_tx: float = 0.0
    uptime_seconds: int = 0
    
    # Метрики окружения
    temperature: float = 0.0      # в градусах Цельсия
    humidity: float = 0.0          # относительная влажность (%)
    pressure: float = 0.0          # барометрическое давление (hPa)
    
    # Качество соединения
    snr: float = 0.0               # Signal-to-Noise Ratio
    rssi: int = 0                  # Received Signal Strength Indicator
    
    # Информация о маршруте
    hops_away: int = 0             # количество хопов до узла
    has_hops_away: bool = False    # флаг, что hops_away достоверен
    channel: int = 0               # канал, через который получен узел
    
    # Временные метки
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    
    # Флаги состояния
    is_online: bool = False
    is_muted: bool = False
    is_unmessagable: bool = False
    
    def __post_init__(self):
        """Генерирует node_id из node_num, если не указан"""
        if not self.node_id and self.node_num > 0:
            self.node_id = f"!{self.node_num:08x}"
    
    @classmethod
    def from_db_row(cls, row: Dict[str, Any]) -> 'NodeData':
        """Создаёт NodeData из строки БД"""
        node = cls(
            node_num=row.get('node_num', 0),
            node_id=row.get('node_id', ''),
            long_name=row.get('long_name', ''),
            short_name=row.get('short_name', ''),
            latitude=row.get('latitude', 0.0),
            longitude=row.get('longitude', 0.0),
            altitude=row.get('altitude', 0),
            role=row.get('role', 'CLIENT'),
            hw_model=row.get('hw_model', ''),
            firmware_version=row.get('firmware_version', ''),
            public_key=bytes.fromhex(row['public_key']) if row.get('public_key') else b'',
            battery_level=row.get('battery_level', 0),
            voltage=row.get('voltage', 0.0),
            channel_utilization=row.get('channel_utilization', 0.0),
            air_util_tx=row.get('air_util_tx', 0.0),
            uptime_seconds=row.get('uptime_seconds', 0),
            temperature=row.get('temperature', 0.0),
            humidity=row.get('humidity', 0.0),
            pressure=row.get('pressure', 0.0),
            snr=row.get('snr', 0.0),
            hops_away=row.get('hops_away', 0),
            has_hops_away=bool(row.get('has_hops_away', 0)),
            channel=row.get('channel', 0)
        )
        
        # Конвертируем строки времени в datetime
        if row.get('first_seen'):
            node.first_seen = datetime.fromisoformat(row['first_seen'].replace(' ', 'T'))
        if row.get('last_seen'):
            node.last_seen = datetime.fromisoformat(row['last_seen'].replace(' ', 'T'))
        
        # Определяем онлайн статус (последний час)
        if node.last_seen:
            diff = (datetime.now() - node.last_seen).total_seconds()
            node.is_online = diff < 3600
        
        return node
    
    def to_dict(self) -> Dict[str, Any]:
        """Преобразует в словарь для API/JSON"""
        return {
            'id': self.node_id,
            'nodeNum': self.node_num,
            'longName': self.long_name or self.node_id,
            'shortName': self.short_name or (self.node_id[-4:] if self.node_id else '????'),
            'latitude': self.latitude if self.latitude != 0 else None,
            'longitude': self.longitude if self.longitude != 0 else None,
            'altitude': self.altitude if self.altitude != 0 else None,
            'role': self.role,
            'hwModel': self.hw_model or '—',
            'firmwareVersion': self.firmware_version,
            'batteryLevel': self.battery_level if self.battery_level > 0 else None,
            'voltage': round(self.voltage, 2) if self.voltage > 0 else None,
            'channelUtilization': round(self.channel_utilization, 2) if self.channel_utilization > 0 else None,
            'airUtilTx': round(self.air_util_tx, 2) if self.air_util_tx > 0 else None,
            'temperature': round(self.temperature, 1) if self.temperature != 0 else None,
            'humidity': round(self.humidity, 1) if self.humidity != 0 else None,
            'pressure': round(self.pressure, 1) if self.pressure != 0 else None,
            'snr': round(self.snr, 1) if self.snr != 0 else None,
            'hopsAway': self.hops_away if self.has_hops_away and self.hops_away > 0 else None,
            'isDirectNeighbor': self.is_direct_neighbor(),
            'isOnline': self.is_online,
            'lastSeen': self.last_seen.isoformat() if self.last_seen else None,
            'firstSeen': self.first_seen.isoformat() if self.first_seen else None
        }
    
    def is_direct_neighbor(self) -> bool:
        """Проверяет, является ли узел прямым соседом (hops_away == 0)"""
        return self.has_hops_away and self.hops_away == 0
    
    def has_name(self) -> bool:
        """Проверяет, есть ли у узла имя"""
        return bool(self.long_name) or bool(self.short_name)
    
    def get_display_name(self) -> str:
        """Возвращает отображаемое имя"""
        if self.long_name:
            if self.short_name and self.short_name != self.long_name:
                return f"{self.long_name} ({self.short_name})"
            return self.long_name
        if self.short_name:
            return self.short_name
        return self.node_id or f"!{self.node_num:08x}"
    
    def get_short_name_display(self) -> str:
        """Возвращает короткое имя для отображения"""
        if self.short_name:
            return self.short_name
        if self.long_name:
            return self.long_name[:8] if len(self.long_name) > 8 else self.long_name
        return self.node_id[-4:] if self.node_id else f"{self.node_num:04x}"
    
    def update_from_telemetry(self, telemetry: Dict[str, Any]):
        """Обновляет поля из телеметрии"""
        if 'battery_level' in telemetry:
            self.battery_level = telemetry['battery_level']
        if 'voltage' in telemetry:
            self.voltage = telemetry['voltage']
        if 'channel_utilization' in telemetry:
            self.channel_utilization = telemetry['channel_utilization']
        if 'air_util_tx' in telemetry:
            self.air_util_tx = telemetry['air_util_tx']
        if 'uptime_seconds' in telemetry:
            self.uptime_seconds = telemetry['uptime_seconds']
    
    def update_from_environment(self, env: Dict[str, Any]):
        """Обновляет поля из метрик окружения"""
        if 'temperature' in env:
            self.temperature = env['temperature']
        if 'relative_humidity' in env:
            self.humidity = env['relative_humidity']
        if 'barometric_pressure' in env:
            self.pressure = env['barometric_pressure']
    
    def update_from_position(self, position: Dict[str, Any]):
        """Обновляет поля из позиции"""
        if 'latitude' in position:
            self.latitude = position['latitude']
        if 'longitude' in position:
            self.longitude = position['longitude']
        if 'altitude' in position:
            self.altitude = position['altitude']
    
    @staticmethod
    def translate_role(role: str) -> str:
        """Переводит роль узла на русский язык"""
        if not role:
            return None
        translations = {
            "CLIENT": "Клиент",
            "CLIENT_MUTE": "Клиент (без звука)",
            "CLIENT_HIDDEN": "Клиент (скрытый)",
            "TRACKER": "Трекер",
            "LOST_AND_FOUND": "Потерянное и найденное",
            "SENSOR": "Датчик",
            "TAK": "TAK",
            "TAK_TRACKER": "TAK-трекер",
            "REPEATER": "Ретранслятор",
            "ROUTER": "Маршрутизатор",
            "ROUTER_CLIENT": "Маршрутизатор-клиент"
        }
        return translations.get(role, role)
    
    @staticmethod
    def format_time(epoch_seconds: int) -> str:
        """Форматирует Unix-время в строку"""
        if epoch_seconds <= 0:
            return ""
        dt = datetime.fromtimestamp(epoch_seconds)
        return dt.strftime("%d.%m.%y %H:%M")
    
    def __str__(self) -> str:
        return f"NodeData{{{self.node_id}, longName='{self.long_name}', shortName='{self.short_name}'}}"


class NodeDatabase:
    """
    Управление базой данных узлов Meshtastic-сети.
    Аналог Java-класса NodeDatabase
    """
    
    def __init__(self, db_connection):
        self.db = db_connection
        self._nodes: Dict[int, NodeData] = {}
        self._listeners = []
    
    def get_node(self, node_num: int) -> Optional[NodeData]:
        """Возвращает узел по номеру"""
        return self._nodes.get(node_num)
    
    def get_node_by_id(self, node_id: str) -> Optional[NodeData]:
        """Возвращает узел по node_id"""
        if not node_id:
            return None
        for node in self._nodes.values():
            if node.node_id == node_id:
                return node
        return None
    
    def get_or_create_node(self, node_num: int) -> NodeData:
        """Возвращает существующий узел или создаёт новый"""
        if node_num not in self._nodes:
            self._nodes[node_num] = NodeData(node_num=node_num)
            self._load_from_db(node_num)
        return self._nodes[node_num]
    
    def _load_from_db(self, node_num: int):
        """Загружает данные узла из БД по номеру."""
        node_id = f"!{node_num:08x}"
        cur = self.db.cursor()
        cur.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,))
        row = cur.fetchone()
        if not row:
            return

        data = dict(row) if not isinstance(row, dict) else row
        node = NodeData.from_db_row({**data, 'node_num': node_num})
        self._nodes[node_num] = node
    
    def update_node(self, node_num: int, **kwargs):
        """Обновляет поля узла и сохраняет в БД"""
        node = self.get_or_create_node(node_num)
        for key, value in kwargs.items():
            if hasattr(node, key):
                setattr(node, key, value)
        node.last_seen = datetime.now()
        self._save_to_db(node)
        self._notify_listeners(node_num)
    
    def _save_to_db(self, node: NodeData):
        """Сохраняет узел в БД (upsert по node_id)."""
        public_key = node.public_key
        if isinstance(public_key, (bytes, bytearray)):
            public_key = public_key.hex()

        values = {
            'node_id': node.node_id or f"!{node.node_num:08x}",
            'long_name': node.long_name,
            'short_name': node.short_name,
            'hw_model': node.hw_model,
            'role': node.role,
            'firmware_version': node.firmware_version,
            'public_key': public_key,
            'latitude': node.latitude,
            'longitude': node.longitude,
            'altitude': node.altitude,
            'battery_level': node.battery_level,
            'voltage': node.voltage,
            'channel_utilization': node.channel_utilization,
            'air_util_tx': node.air_util_tx,
            'uptime_seconds': node.uptime_seconds,
            'temperature': node.temperature,
            'humidity': node.humidity,
            'pressure': node.pressure,
            'snr': node.snr,
            'hops_away': node.hops_away,
            'has_hops_away': int(bool(node.has_hops_away)),
            'first_seen': node.first_seen.isoformat() if node.first_seen else None,
            'last_seen': node.last_seen.isoformat() if node.last_seen else None,
        }
        columns = ', '.join(values)
        placeholders = ', '.join('?' for _ in values)
        updates = ', '.join(f'{col}=excluded.{col}' for col in values if col != 'node_id')
        self.db.execute(
            f"INSERT INTO nodes ({columns}) VALUES ({placeholders}) "
            f"ON CONFLICT(node_id) DO UPDATE SET {updates}",
            tuple(values.values()),
        )
        self.db.commit()
    
    def remove_node(self, node_num: int):
        """Удаляет узел"""
        if node_num in self._nodes:
            del self._nodes[node_num]
            self._notify_listeners(node_num)
    
    def add_listener(self, callback):
        """Добавляет слушатель изменений узлов"""
        self._listeners.append(callback)
    
    def remove_listener(self, callback):
        """Удаляет слушатель"""
        if callback in self._listeners:
            self._listeners.remove(callback)
    
    def _notify_listeners(self, node_num: int):
        """Оповещает всех слушателей об изменении узла"""
        for listener in self._listeners:
            try:
                listener(node_num)
            except Exception as e:
                print(f"Error in node listener: {e}")
    
    def get_all_nodes(self) -> list:
        """Возвращает список всех узлов"""
        return list(self._nodes.values())
    
    def get_node_count(self) -> int:
        """Возвращает количество узлов"""
        return len(self._nodes)
    
    def clear(self):
        """Очищает кэш узлов"""
        self._nodes.clear()
