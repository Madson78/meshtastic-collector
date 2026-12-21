#!/usr/bin/env python3
"""Сканирование эфира MESH по LoRa-пресетам.

Модуль временно переключает подключённую ноду по выбранным modem-пресетам
(Long Fast, Long Moderate, Long Turbo и т.д.), слушает каждый пресет заданное
время (или до ручного переключения/остановки), собирает статистику по пакетам и
узлам и сохраняет результаты в БД по пресетам и времени.

Перед сканированием сохраняются исходные LoRa-конфигурация и основной канал;
они восстанавливаются после завершения, остановки, ошибки, а также при
перезапуске коллектора (после следующего подключения к ноде).
"""
from __future__ import annotations

import base64
import os
import sys
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_VENDOR_DIR = os.path.join(_BASE_DIR, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

from meshtastic.protobuf import (  # noqa: E402
    channel_pb2,
    config_pb2,
    mesh_beacon_pb2,
    mesh_pb2,
    portnums_pb2,
)

import lora_config as lora_config_module  # noqa: E402

LoRaConfigMsg = config_pb2.Config.LoRaConfig
ChannelMsg = channel_pb2.Channel
ChannelSettingsMsg = channel_pb2.ChannelSettings

# Пресеты модема (порядок как в protobuf ModemPreset).
PRESET_DEFINITIONS = [
    ("LONG_FAST", "Long Fast"),
    ("LONG_SLOW", "Long Slow"),
    ("VERY_LONG_SLOW", "Very Long Slow"),
    ("MEDIUM_SLOW", "Medium Slow"),
    ("MEDIUM_FAST", "Medium Fast"),
    ("SHORT_SLOW", "Short Slow"),
    ("SHORT_FAST", "Short Fast"),
    ("LONG_MODERATE", "Long Moderate"),
    ("SHORT_TURBO", "Short Turbo"),
    ("LONG_TURBO", "Long Turbo"),
    ("LITE_FAST", "Lite Fast"),
    ("LITE_SLOW", "Lite Slow"),
    ("NARROW_FAST", "Narrow Fast"),
    ("NARROW_SLOW", "Narrow Slow"),
    ("TINY_FAST", "Tiny Fast"),
    ("TINY_SLOW", "Tiny Slow"),
    ("MEDIUM_TURBO", "Medium Turbo"),
]
PRESET_LABELS = dict(PRESET_DEFINITIONS)
PRESET_NAMES = [name for name, _ in PRESET_DEFINITIONS]

MIN_DWELL_SECONDS = 5.0
MAX_DWELL_SECONDS = 24 * 60 * 60
DEFAULT_DWELL_SECONDS = 300.0
SETTLE_SECONDS = 3.0
RECONNECT_TIMEOUT = 60.0
TICK_SECONDS = 0.5
PERSIST_INTERVAL = 10.0
RESTORE_RETRY_LIMIT = 3

# Состояния активного скана.
ACTIVE_STATES = {
    "PREPARING",
    "SHIFTING",
    "WAITING_RECONNECT",
    "DWELL",
    "RESTORING",
}

# ---------------------------------------------------------------------------
# Инициализация / зависимости
# ---------------------------------------------------------------------------

_deps: Dict[str, Any] = {}
_lock = threading.RLock()
_worker: Optional[threading.Thread] = None
_recovery_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()
_advance_event = threading.Event()
_scanning_flag = False

def _empty_live() -> Dict[str, Any]:
    return {
        "packets": 0,
        "bad": 0,
        "dup": 0,
        "nodes": 0,
        "direct": 0,
        "relayed": 0,
        "avg_snr": None,
        "avg_rssi": None,
        "neighbor_links": 0,
        "beacons": 0,
    }


_state: Dict[str, Any] = {
    "state": "IDLE",
    "session_id": None,
    "preset": None,
    "preset_label": None,
    "presets": [],
    "preset_index": None,
    "presets_total": 0,
    "dwell_seconds": DEFAULT_DWELL_SECONDS,
    "timer_enabled": True,
    "remaining_seconds": None,
    "elapsed_seconds": 0,
    "error": None,
    "message": "",
    "restore_pending": False,
    "live": _empty_live(),
    "started_at": None,
    "finished_at": None,
}

# live-аккумулятор текущего dwell (не сериализуется напрямую в API).
_dwell: Dict[str, Any] = {
    "active": False,
    "session_id": None,
    "preset": None,
    "started_at": None,
    "started_mono": None,
    "dwell_seconds": None,
    "packets": 0,
    "bad": 0,
    "dup": 0,
    "packet_ids": set(),
    "nodes": {},
    "snr_sum": 0.0,
    "snr_count": 0,
    "rssi_sum": 0.0,
    "rssi_count": 0,
    "chan_util_sum": 0.0,
    "chan_util_count": 0,
    "air_tx_sum": 0.0,
    "air_tx_count": 0,
    "neighbors": {},
    "beacons": {},
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _log(message: str) -> None:
    try:
        print(f"[{now()}] [Discovery] {message}")
    except Exception:
        pass


def init_discovery(deps: Dict[str, Any]) -> None:
    """Инициализировать модуль (вызывается из collector.main)."""
    global _deps
    _deps = dict(deps or {})
    try:
        ensure_tables()
    except Exception as exc:  # noqa: BLE001
        _log(f"Не удалось создать таблицы сканирования: {exc}")
    _log("Модуль сканирования MESH инициализирован")


def _get_db():
    getter = _deps.get("get_db")
    if not callable(getter):
        raise RuntimeError("БД недоступна")
    conn = getter()
    if conn is None:
        raise RuntimeError("БД недоступна")
    return conn


def ensure_tables() -> None:
    """Создать таблицы результатов сканирования (идемпотентно)."""
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("""CREATE TABLE IF NOT EXISTS discovery_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            dwell_seconds REAL NOT NULL,
            timer_enabled INTEGER NOT NULL DEFAULT 1,
            presets_json TEXT,
            home_lora_b64 TEXT,
            home_channel_b64 TEXT,
            home_preset TEXT,
            current_preset TEXT,
            error TEXT,
            restore_pending INTEGER NOT NULL DEFAULT 0
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS discovery_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            preset_label TEXT,
            started_at TEXT,
            finished_at TEXT,
            duration_seconds REAL DEFAULT 0,
            packets_rx INTEGER DEFAULT 0,
            packets_bad INTEGER DEFAULT 0,
            packets_dup INTEGER DEFAULT 0,
            nodes_total INTEGER DEFAULT 0,
            nodes_direct INTEGER DEFAULT 0,
            nodes_relayed INTEGER DEFAULT 0,
            avg_snr REAL,
            avg_rssi REAL,
            channel_util REAL,
            air_util_tx REAL,
            live INTEGER DEFAULT 0,
            UNIQUE(session_id, preset)
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS discovery_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            node_id TEXT NOT NULL,
            long_name TEXT,
            short_name TEXT,
            hw_model TEXT,
            role TEXT,
            hops INTEGER,
            direct INTEGER DEFAULT 0,
            packets INTEGER DEFAULT 0,
            snr REAL,
            rssi REAL,
            latitude REAL,
            longitude REAL,
            altitude REAL,
            battery_level INTEGER,
            last_heard TEXT,
            source TEXT DEFAULT 'direct',
            UNIQUE(session_id, preset, node_id)
        )""")
        try:
            cur.execute("ALTER TABLE discovery_nodes ADD COLUMN source TEXT DEFAULT 'direct'")
        except Exception:
            pass
        cur.execute("""CREATE TABLE IF NOT EXISTS discovery_neighbors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            reporter_id TEXT NOT NULL,
            neighbor_id TEXT NOT NULL,
            snr REAL,
            last_rx_time INTEGER,
            last_heard TEXT,
            UNIQUE(session_id, preset, reporter_id, neighbor_id)
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS discovery_beacons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            preset TEXT NOT NULL,
            from_id TEXT,
            message TEXT,
            offer_channel_name TEXT NOT NULL DEFAULT '',
            offer_channel_psk_b64 TEXT NOT NULL DEFAULT '',
            offer_use_aead INTEGER DEFAULT 0,
            offer_region INTEGER DEFAULT 0,
            offer_preset TEXT NOT NULL DEFAULT '',
            offer_frequency_slot INTEGER DEFAULT 0,
            seen_at TEXT,
            UNIQUE(session_id, preset, from_id, offer_channel_name, offer_preset, offer_region, offer_frequency_slot)
        )""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_discovery_results_session ON discovery_results(session_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_discovery_results_started ON discovery_results(started_at DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_discovery_nodes_session ON discovery_nodes(session_id, preset)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_discovery_neighbors_session ON discovery_neighbors(session_id, preset)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_discovery_beacons_session ON discovery_beacons(session_id, preset)")
        # Пассивный приём Mesh Beacon (вкладка «Маяк») — без передачи.
        cur.execute("""CREATE TABLE IF NOT EXISTS beacon_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            from_id TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            channel INTEGER NOT NULL DEFAULT 0,
            snr REAL,
            rssi INTEGER,
            offer_channel_name TEXT NOT NULL DEFAULT '',
            offer_channel_psk_b64 TEXT NOT NULL DEFAULT '',
            offer_use_aead INTEGER DEFAULT 0,
            offer_region INTEGER DEFAULT 0,
            offer_preset TEXT NOT NULL DEFAULT '',
            offer_frequency_slot INTEGER DEFAULT 0,
            sightings INTEGER DEFAULT 1,
            UNIQUE(from_id, message, channel, offer_channel_name,
                   offer_channel_psk_b64, offer_region, offer_preset,
                   offer_frequency_slot)
        )""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_beacon_observations_ts ON beacon_observations(ts DESC, id DESC)")
        conn.commit()
    finally:
        try:
            cur.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Вспомогательные функции работы с protobuf/нодой
# ---------------------------------------------------------------------------

def get_presets() -> List[Dict[str, Any]]:
    """Список доступных пресетов с человекочитаемыми названиями."""
    result = []
    for name, label in PRESET_DEFINITIONS:
        try:
            number = LoRaConfigMsg.ModemPreset.Value(name)
        except Exception:
            continue
        result.append({"name": name, "label": label, "value": int(number)})
    return result


def _current_iface():
    ref = _deps.get("iface_ref")
    if not ref:
        return None
    try:
        return ref[0]
    except Exception:
        return None


def _interface_ready() -> bool:
    iface = _current_iface()
    if iface is None:
        return False
    event = _deps.get("interface_ready")
    if event is not None and not event.is_set():
        return False
    return True


def _get_home_snapshot() -> Dict[str, Any]:
    """Снять копию LoRa-конфига и основного канала с подключённой ноды."""
    iface = _current_iface()
    if iface is None:
        raise RuntimeError("Нода не подключена")
    local_node = getattr(iface, "localNode", None)
    if local_node is None:
        raise RuntimeError("Локальная нода недоступна")
    local_config = getattr(local_node, "localConfig", None)
    if local_config is None or not hasattr(local_config, "lora"):
        raise RuntimeError("LoRa-конфигурация ноды недоступна")

    home_lora = LoRaConfigMsg()
    home_lora.CopyFrom(local_config.lora)

    home_channel = ChannelMsg()
    channels = getattr(local_node, "channels", None)
    if isinstance(channels, dict):
        ch = channels.get(0)
    elif isinstance(channels, (list, tuple)) and len(channels) > 0:
        ch = channels[0]
    else:
        ch = None
    if ch is not None:
        home_channel.CopyFrom(ch)
    else:
        # Если канал не загружен — считаем основным стандартный публичный.
        home_channel.index = 0
        home_channel.role = ChannelMsg.PRIMARY
        home_channel.settings.name = ""
        home_channel.settings.psk = b"\x01"
        home_channel.settings.use_aead = False

    try:
        home_preset = LoRaConfigMsg.ModemPreset.Name(home_lora.modem_preset)
    except Exception:
        home_preset = str(home_lora.modem_preset)

    return {
        "lora": home_lora,
        "channel": home_channel,
        "preset": home_preset,
    }


def _is_default_public_channel(channel: ChannelMsg) -> bool:
    settings = channel.settings
    return (
        not settings.name
        and not settings.use_aead
        and bytes(settings.psk) == b"\x01"
    )


def _apply_channel(iface, channel_bytes: bytes) -> None:
    local_node = getattr(iface, "localNode", None)
    if local_node is None:
        raise RuntimeError("Локальная нода недоступна")
    target = ChannelMsg()
    target.ParseFromString(channel_bytes)
    channels = getattr(local_node, "channels", None)
    if isinstance(channels, dict):
        if channels.get(0) is not None:
            channels[0].CopyFrom(target)
        else:
            channels[0] = target
            local_node.channels = channels
    elif isinstance(channels, list):
        if len(channels) > 0:
            channels[0].CopyFrom(target)
        else:
            channels.append(target)
            local_node.channels = channels
    else:
        local_node.channels = [target]
    local_node.writeChannel(0)


def _apply_lora(iface, lora_msg: LoRaConfigMsg) -> None:
    lora_config_module.apply_config(iface, lora_msg)


def _public_scan_channel(home_channel: ChannelMsg) -> ChannelMsg:
    scan_channel = ChannelMsg()
    scan_channel.CopyFrom(home_channel)
    scan_channel.index = 0
    scan_channel.role = ChannelMsg.PRIMARY
    scan_channel.settings.name = ""
    scan_channel.settings.psk = b"\x01"
    scan_channel.settings.use_aead = False
    scan_channel.settings.channel_num = 0
    return scan_channel


def _custom_scan_channel(target: Dict[str, Any]) -> ChannelMsg:
    channel = ChannelMsg()
    channel.index = 0
    channel.role = ChannelMsg.PRIMARY
    channel.settings.name = str(target.get("channel_name") or "")
    psk_b64 = target.get("channel_psk_b64") or ""
    try:
        psk = base64.b64decode(psk_b64) if psk_b64 else b"\x01"
    except Exception:
        psk = b"\x01"
    channel.settings.psk = psk or b"\x01"
    channel.settings.use_aead = bool(target.get("use_aead"))
    channel.settings.channel_num = 0
    return channel


def _target_channel_bytes(target: Dict[str, Any], home_channel: ChannelMsg) -> bytes:
    if target.get("type") == "channel":
        return _custom_scan_channel(target).SerializeToString()
    return _public_scan_channel(home_channel).SerializeToString()


def _apply_scan_channel(iface, home_channel: ChannelMsg) -> bool:
    """Переключить основной канал на стандартный публичный.

    Возвращает True, если канал был изменён.
    """
    if _is_default_public_channel(home_channel):
        return False
    _apply_channel(iface, _public_scan_channel(home_channel).SerializeToString())
    return True


def _apply_preset(iface, home_lora: LoRaConfigMsg, target: Dict[str, Any]) -> None:
    preset_name = target["preset"] if isinstance(target, dict) else str(target)
    preset_number = LoRaConfigMsg.ModemPreset.Value(preset_name)
    scan_lora = LoRaConfigMsg()
    scan_lora.CopyFrom(home_lora)
    scan_lora.use_preset = True
    scan_lora.modem_preset = preset_number
    scan_lora.channel_num = 0
    if isinstance(target, dict) and target.get("type") == "channel":
        region = target.get("region")
        if region not in (None, ""):
            try:
                scan_lora.region = int(region)
            except Exception:
                pass
        slot = target.get("frequency_slot")
        if slot not in (None, "", 0):
            try:
                scan_lora.channel_num = int(slot)
            except Exception:
                pass
    _apply_lora(iface, scan_lora)


def _request_neighbor_info() -> None:
    """Попросить локальную ноду прислать свой NeighborInfo (best effort)."""
    iface = _current_iface()
    if iface is None or not hasattr(iface, 'sendData'):
        return
    my_info = getattr(iface, 'myInfo', None)
    my_num = getattr(my_info, 'my_node_num', None) if my_info is not None else None
    if not my_num:
        return
    try:
        iface.sendData(
            mesh_pb2.NeighborInfo(),
            destinationId=int(my_num),
            portNum=portnums_pb2.PortNum.NEIGHBORINFO_APP,
            wantResponse=True,
            wantAck=False,
        )
        _log("Запрошен NeighborInfo у локальной ноды")
    except Exception as exc:  # noqa: BLE001
        _log(f"Не удалось запросить NeighborInfo: {exc}")


def _wait_connected(timeout: float, abort_on_stop: bool = False) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if abort_on_stop and _stop_event.is_set():
            return False
        if _interface_ready():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


# ---------------------------------------------------------------------------
# Сбор пакетов и метрик
# ---------------------------------------------------------------------------

def _parse_node_from_packet(packet: Dict[str, Any], node: Dict[str, Any]) -> None:
    decoded = packet.get("decoded") or {}
    portnum = decoded.get("portnum")
    if portnum == "NODEINFO_APP":
        user = decoded.get("user") or {}
        if user.get("longName"):
            node["long_name"] = user.get("longName")
        if user.get("shortName"):
            node["short_name"] = user.get("shortName")
        if user.get("hwModel"):
            node["hw_model"] = user.get("hwModel")
        if user.get("role"):
            node["role"] = str(user.get("role"))
    elif portnum == "POSITION_APP":
        pos = decoded.get("position") or {}
        lat, lon = pos.get("latitude"), pos.get("longitude")
        if lat is not None and lon is not None and not (lat == 0 and lon == 0):
            node["latitude"] = lat
            node["longitude"] = lon
            node["altitude"] = pos.get("altitude", node.get("altitude"))
    elif portnum == "TELEMETRY_APP":
        telemetry = decoded.get("telemetry") or {}
        dm = telemetry.get("deviceMetrics") or {}
        if dm.get("batteryLevel") is not None:
            node["battery_level"] = dm.get("batteryLevel")
        chan_util = dm.get("channelUtilization")
        air_tx = dm.get("airUtilTx")
        if chan_util is not None:
            _dwell["chan_util_sum"] += float(chan_util)
            _dwell["chan_util_count"] += 1
        if air_tx is not None:
            _dwell["air_tx_sum"] += float(air_tx)
            _dwell["air_tx_count"] += 1


def _node_num_to_id(value: Any) -> str:
    if value is None or value == '':
        return ''
    if isinstance(value, str):
        text = value.strip()
        if text.startswith('!'):
            return text
        try:
            return f"!{int(text, 16):08x}"
        except Exception:
            return text
    try:
        return f"!{int(value) & 0xFFFFFFFF:08x}"
    except Exception:
        return ''


def _parse_neighbor_info(from_id: str, decoded: Dict[str, Any]) -> None:
    info = decoded.get('neighborinfo') or decoded.get('neighborInfo') or {}
    if not isinstance(info, dict):
        return
    reporter_id = from_id or _node_num_to_id(info.get('nodeId'))
    if not reporter_id:
        return
    neighbors = info.get('neighbors') or []
    if not isinstance(neighbors, list):
        return
    neighbor_nodes = _dwell.setdefault('neighbor_nodes', {})
    for item in neighbors:
        if not isinstance(item, dict):
            continue
        nid = _node_num_to_id(item.get('nodeId'))
        if not nid or nid == reporter_id or nid == '!00000001':
            continue
        try:
            snr = float(item.get('snr')) if item.get('snr') is not None else None
        except Exception:
            snr = None
        try:
            last_rx = int(item.get('lastRxTime')) if item.get('lastRxTime') is not None else None
        except Exception:
            last_rx = None
        _dwell['neighbors'][(reporter_id, nid)] = {
            'reporter_id': reporter_id,
            'neighbor_id': nid,
            'snr': snr,
            'last_rx_time': last_rx,
            'last_heard': now(),
        }
        neighbor_nodes.setdefault(reporter_id, {'node_id': reporter_id})
        neighbor_nodes.setdefault(nid, {'node_id': nid})


def _decode_mesh_beacon(from_id: str, decoded: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Разбирает Mesh Beacon из decoded payload. Только чтение, без передачи."""
    payload = decoded.get('payload')
    if isinstance(payload, str):
        try:
            payload = base64.b64decode(payload)
        except Exception:
            return None
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        return None
    try:
        beacon = mesh_beacon_pb2.MeshBeacon()
        beacon.ParseFromString(bytes(payload))
    except Exception:
        return None
    offer = None
    try:
        if beacon.HasField('offer_channel'):
            offer = beacon.offer_channel
    except Exception:
        offer = getattr(beacon, 'offer_channel', None)
    channel_name = str(getattr(offer, 'name', '') or '') if offer is not None else ''
    psk = bytes(getattr(offer, 'psk', b'') or b'') if offer is not None else b''
    psk_b64 = base64.b64encode(psk).decode('ascii') if psk else ''
    use_aead = bool(getattr(offer, 'use_aead', False)) if offer is not None else False
    try:
        offer_region = int(beacon.offer_region)
    except Exception:
        offer_region = 0
    offer_preset = ''
    try:
        offer_preset = LoRaConfigMsg.ModemPreset.Name(beacon.offer_preset)
    except Exception:
        offer_preset = str(getattr(beacon, 'offer_preset', '') or '')
    try:
        frequency_slot = int(beacon.offer_frequency_slot)
    except Exception:
        frequency_slot = 0
    return {
        'from_id': from_id or '',
        'message': str(getattr(beacon, 'message', '') or ''),
        'offer_channel_name': channel_name,
        'offer_channel_psk_b64': psk_b64,
        'offer_use_aead': 1 if use_aead else 0,
        'offer_region': offer_region,
        'offer_preset': offer_preset,
        'offer_frequency_slot': frequency_slot,
    }


def _parse_mesh_beacon(from_id: str, decoded: Dict[str, Any]) -> None:
    data = _decode_mesh_beacon(from_id, decoded)
    if not data:
        return
    key = (data['from_id'], data['offer_channel_name'], data['offer_preset'],
           data['offer_region'], data['offer_frequency_slot'],
           data['offer_channel_psk_b64'])
    entry = dict(data)
    entry['seen_at'] = now()
    _dwell.setdefault('beacons', {})[key] = entry


def record_beacon_packet(packet: Dict[str, Any]) -> bool:
    """Пассивно сохранить полученный Mesh Beacon (вкладка «Маяк»).

    Ничего не отправляет в эфир: только разбирает уже принятый пакет.
    """
    if not isinstance(packet, dict):
        return False
    decoded = packet.get('decoded') or {}
    if decoded.get('portnum') != 'MESH_BEACON_APP':
        return False
    from_id = packet.get('fromId')
    if not from_id:
        try:
            from_num = packet.get('from')
            if from_num is not None:
                from_id = f"!{int(from_num):08x}"
        except Exception:
            from_id = None
    if not from_id or from_id == '!00000001':
        return False
    data = _decode_mesh_beacon(from_id, decoded)
    if not data:
        return False
    try:
        channel = int(packet.get('channel') or 0)
    except Exception:
        channel = 0
    try:
        snr = float(packet.get('rxSnr')) if packet.get('rxSnr') is not None else None
    except Exception:
        snr = None
    try:
        rssi = int(packet.get('rxRssi')) if packet.get('rxRssi') is not None else None
    except Exception:
        rssi = None

    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO beacon_observations
                (ts, from_id, message, channel, snr, rssi,
                 offer_channel_name, offer_channel_psk_b64, offer_use_aead,
                 offer_region, offer_preset, offer_frequency_slot, sightings)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)
            ON CONFLICT(from_id, message, channel, offer_channel_name,
                        offer_channel_psk_b64, offer_region, offer_preset,
                        offer_frequency_slot)
            DO UPDATE SET
                ts=excluded.ts, snr=excluded.snr, rssi=excluded.rssi,
                sightings=beacon_observations.sightings + 1
        """, (
            now(), data['from_id'], data['message'], channel, snr, rssi,
            data['offer_channel_name'], data['offer_channel_psk_b64'],
            data['offer_use_aead'], data['offer_region'], data['offer_preset'],
            data['offer_frequency_slot'],
        ))
        conn.commit()
        return True
    finally:
        try:
            cur.close()
        except Exception:
            pass


def get_beacon_observations(limit: int = 200) -> Dict[str, Any]:
    """Получить сохранённые маяки для вкладки «Маяк»."""
    limit = max(1, min(int(limit or 200), 500))
    conn = _get_db()
    cur = conn.cursor()
    columns = [
        'id', 'ts', 'from_id', 'message', 'channel', 'snr', 'rssi',
        'offer_channel_name', 'offer_channel_psk_b64', 'offer_use_aead',
        'offer_region', 'offer_preset', 'offer_frequency_slot', 'sightings',
        'long_name', 'short_name',
    ]
    try:
        cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nodes'")
        has_nodes = cur.fetchone() is not None
        if has_nodes:
            cur.execute("""
                SELECT b.id, b.ts, b.from_id, b.message, b.channel, b.snr, b.rssi,
                       b.offer_channel_name, b.offer_channel_psk_b64,
                       b.offer_use_aead, b.offer_region, b.offer_preset,
                       b.offer_frequency_slot, b.sightings,
                       n.long_name, n.short_name
                FROM beacon_observations b
                LEFT JOIN nodes n ON n.node_id = b.from_id
                ORDER BY b.ts DESC, b.id DESC
                LIMIT ?
            """, (limit,))
        else:
            cur.execute("""
                SELECT b.id, b.ts, b.from_id, b.message, b.channel, b.snr, b.rssi,
                       b.offer_channel_name, b.offer_channel_psk_b64,
                       b.offer_use_aead, b.offer_region, b.offer_preset,
                       b.offer_frequency_slot, b.sightings,
                       NULL, NULL
                FROM beacon_observations b
                ORDER BY b.ts DESC, b.id DESC
                LIMIT ?
            """, (limit,))
        items = [dict(zip(columns, row)) for row in cur.fetchall()]
        return {'ok': True, 'beacons': items, 'count': len(items)}
    finally:
        try:
            cur.close()
        except Exception:
            pass


def clear_beacon_observations() -> Dict[str, Any]:
    """Очистить сохранённые маяки (только локальная БД, без передачи)."""
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute('SELECT COUNT(*) FROM beacon_observations')
        row = cur.fetchone()
        count = int(row[0]) if row else 0
        cur.execute('DELETE FROM beacon_observations')
        conn.commit()
        return {'ok': True, 'deleted': count}
    finally:
        try:
            cur.close()
        except Exception:
            pass


def on_packet(packet: Dict[str, Any]) -> None:
    """Принять пакет во время dwell-прослушивания (вызывается из onReceive)."""
    if not isinstance(packet, dict):
        return
    with _lock:
        if not _dwell.get("active"):
            return
        from_id = packet.get("fromId")
        if not from_id:
            try:
                from_num = packet.get("from")
                if from_num is not None:
                    from_id = f"!{int(from_num):08x}"
            except Exception:
                from_id = None

        # Дубликаты и служебные/свои узлы не учитываем как новые пакеты.
        packet_id = packet.get("id")
        if packet_id is not None:
            if packet_id in _dwell["packet_ids"]:
                _dwell["dup"] += 1
                _sync_live_locked()
                return
            _dwell["packet_ids"].add(packet_id)

        decoded = packet.get("decoded") or {}
        portnum = decoded.get("portnum")
        if not decoded or not portnum:
            _dwell["packets"] += 1
            _dwell["bad"] += 1
            _sync_live_locked()
            return

        if not from_id:
            _dwell["packets"] += 1
            _dwell["bad"] += 1
            _sync_live_locked()
            return

        get_my_id = _deps.get("get_my_id")
        my_id = None
        if callable(get_my_id):
            try:
                my_id = get_my_id()
            except Exception:
                my_id = None
        if from_id == my_id or from_id == "!00000001":
            return

        hop_start = packet.get("hopStart")
        hop_limit = packet.get("hopLimit")
        if hop_start is not None and hop_limit is not None:
            try:
                hops = max(0, int(hop_start) - int(hop_limit))
            except Exception:
                hops = 0
        else:
            hops = packet.get("hopsAway")
            hops = int(hops) if hops is not None else 0

        _dwell["packets"] += 1
        node = _dwell["nodes"].get(from_id)
        if node is None:
            node = {
                "node_id": from_id,
                "long_name": "",
                "short_name": "",
                "hw_model": "",
                "role": "",
                "hops": hops,
                "direct": 1 if hops == 0 else 0,
                "packets": 0,
                "snr": None,
                "rssi": None,
                "latitude": None,
                "longitude": None,
                "altitude": None,
                "battery_level": None,
                "last_heard": now(),
                "source": "direct",
            }
            _dwell["nodes"][from_id] = node
        node["packets"] += 1
        node["hops"] = hops
        if hops == 0:
            node["direct"] = 1

        snr = packet.get("rxSnr")
        rssi = packet.get("rxRssi")
        if snr is not None:
            try:
                snr_f = float(snr)
                node["snr"] = snr_f
                _dwell["snr_sum"] += snr_f
                _dwell["snr_count"] += 1
            except Exception:
                pass
        if rssi is not None:
            try:
                rssi_f = float(rssi)
                node["rssi"] = rssi_f
                _dwell["rssi_sum"] += rssi_f
                _dwell["rssi_count"] += 1
            except Exception:
                pass

        node["last_heard"] = now()
        try:
            _parse_node_from_packet(packet, node)
        except Exception:
            pass
        try:
            if portnum == 'NEIGHBORINFO_APP':
                _parse_neighbor_info(from_id, decoded)
            elif portnum == 'MESH_BEACON_APP':
                _parse_mesh_beacon(from_id, decoded)
        except Exception:
            pass
        _sync_live_locked()


def _sync_live_locked() -> None:
    nodes = list(_dwell["nodes"].values())
    direct = sum(1 for n in nodes if n.get("direct"))
    relayed = max(0, len(nodes) - direct)
    avg_snr = (_dwell["snr_sum"] / _dwell["snr_count"]) if _dwell["snr_count"] else None
    avg_rssi = (_dwell["rssi_sum"] / _dwell["rssi_count"]) if _dwell["rssi_count"] else None
    live = {
        "packets": int(_dwell["packets"]),
        "bad": int(_dwell["bad"]),
        "dup": int(_dwell["dup"]),
        "nodes": len(nodes),
        "direct": direct,
        "relayed": relayed,
        "avg_snr": round(avg_snr, 2) if avg_snr is not None else None,
        "avg_rssi": round(avg_rssi, 2) if avg_rssi is not None else None,
        "neighbor_links": len(_dwell.get("neighbors") or {}),
        "beacons": len(_dwell.get("beacons") or {}),
    }
    _state["live"] = live
    _dwell["live"] = live


def _reset_dwell(session_id: int, preset: str, dwell_seconds: float,
                 preset_label: Optional[str] = None) -> None:
    with _lock:
        _dwell.clear()
        _dwell.update({
            "active": True,
            "session_id": session_id,
            "preset": preset,
            "preset_label": preset_label or PRESET_LABELS.get(preset, preset),
            "started_at": now(),
            "started_mono": time.monotonic(),
            "dwell_seconds": dwell_seconds,
            "packets": 0,
            "bad": 0,
            "dup": 0,
            "packet_ids": set(),
            "nodes": {},
            "snr_sum": 0.0,
            "snr_count": 0,
            "rssi_sum": 0.0,
            "rssi_count": 0,
            "chan_util_sum": 0.0,
            "chan_util_count": 0,
            "air_tx_sum": 0.0,
            "air_tx_count": 0,
            "neighbors": {},
            "beacons": {},
            "live": _empty_live(),
        })
        _state["live"] = _empty_live()


def _stop_dwell() -> None:
    with _lock:
        _dwell["active"] = False


# ---------------------------------------------------------------------------
# Сохранение в БД
# ---------------------------------------------------------------------------

def _insert_session(
    status: str,
    started_at: str,
    dwell_seconds: float,
    timer_enabled: bool,
    presets: List[str],
    home_lora_b64: str,
    home_channel_b64: str,
    home_preset: str,
) -> int:
    import json

    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("""INSERT INTO discovery_sessions
            (status, started_at, dwell_seconds, timer_enabled, presets_json,
             home_lora_b64, home_channel_b64, home_preset, restore_pending)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)""", (
            status,
            started_at,
            float(dwell_seconds),
            1 if timer_enabled else 0,
            json.dumps(presets),
            home_lora_b64,
            home_channel_b64,
            home_preset,
        ))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _update_session(session_id: int, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "status", "finished_at", "current_preset", "error", "restore_pending"
    }
    updates = []
    values = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key}=?")
        values.append(value)
    if not updates:
        return
    values.append(int(session_id))
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute(f"UPDATE discovery_sessions SET {', '.join(updates)} WHERE id=?", values)
        conn.commit()
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _lookup_known_nodes(cur, node_ids) -> Dict[str, Dict[str, Any]]:
    """Подтянуть имена/координаты/батарею известных узлов из основной таблицы nodes."""
    ids = [nid for nid in set(node_ids) if nid]
    if not ids:
        return {}
    try:
        placeholders = ','.join('?' for _ in ids)
        rows = cur.execute(
            f"""SELECT node_id, long_name, short_name, hw_model, role,
                       latitude, longitude, altitude, battery_level
                FROM nodes WHERE node_id IN ({placeholders})""",
            tuple(ids),
        ).fetchall()
    except Exception:
        return {}
    result = {}
    for row in rows:
        if not row or not row[0]:
            continue
        result[row[0]] = {
            'long_name': row[1] or '',
            'short_name': row[2] or '',
            'hw_model': row[3] or '',
            'role': row[4] or '',
            'latitude': row[5],
            'longitude': row[6],
            'altitude': row[7],
            'battery_level': row[8],
        }
    return result


def _persist_dwell_snapshot(session_id: int, finalize: bool = False) -> None:
    """Сохранить/обновить результат текущего пресета и найденные узлы."""
    with _lock:
        if not _dwell.get("active") and not _dwell.get("preset"):
            return
        preset = _dwell.get("preset")
        if not preset:
            return
        preset_label = _dwell.get("preset_label") or PRESET_LABELS.get(preset, preset)
        started_at = _dwell.get("started_at")
        started_mono = _dwell.get("started_mono")
        nodes = [dict(n) for n in _dwell["nodes"].values()]
        neighbor_nodes = [dict(n) for n in (_dwell.get("neighbor_nodes") or {}).values()]
        neighbors = [dict(n) for n in (_dwell.get("neighbors") or {}).values()]
        beacons = [dict(b) for b in (_dwell.get("beacons") or {}).values()]
        live = dict(_state.get("live") or _empty_live())
        if finalize:
            finished_at = now()
            if started_mono is not None:
                duration = max(0.0, time.monotonic() - started_mono)
            else:
                duration = 0.0
        else:
            finished_at = None
            duration = max(0.0, time.monotonic() - started_mono) if started_mono else 0.0
        chan_util = (
            _dwell["chan_util_sum"] / _dwell["chan_util_count"]
            if _dwell["chan_util_count"] else None
        )
        air_tx = (
            _dwell["air_tx_sum"] / _dwell["air_tx_count"]
            if _dwell["air_tx_count"] else None
        )

    conn = _get_db()
    cur = conn.cursor()
    try:
        all_ids = [n.get("node_id") for n in nodes] + [n.get("node_id") for n in neighbor_nodes]
        all_ids += [link.get("reporter_id") for link in neighbors]
        all_ids += [link.get("neighbor_id") for link in neighbors]
        known_nodes = _lookup_known_nodes(cur, all_ids)
        for node in nodes + neighbor_nodes:
            info = known_nodes.get(node.get("node_id")) or {}
            if not info:
                continue
            for key in ("long_name", "short_name", "hw_model", "role",
                        "latitude", "longitude", "altitude", "battery_level"):
                if node.get(key) in (None, ""):
                    node[key] = info.get(key)
        cur.execute("""INSERT INTO discovery_results
            (session_id, preset, preset_label, started_at, finished_at, duration_seconds,
             packets_rx, packets_bad, packets_dup, nodes_total, nodes_direct, nodes_relayed,
             avg_snr, avg_rssi, channel_util, air_util_tx, live)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, preset) DO UPDATE SET
                preset_label=excluded.preset_label,
                started_at=excluded.started_at,
                finished_at=excluded.finished_at,
                duration_seconds=excluded.duration_seconds,
                packets_rx=excluded.packets_rx,
                packets_bad=excluded.packets_bad,
                packets_dup=excluded.packets_dup,
                nodes_total=excluded.nodes_total,
                nodes_direct=excluded.nodes_direct,
                nodes_relayed=excluded.nodes_relayed,
                avg_snr=excluded.avg_snr,
                avg_rssi=excluded.avg_rssi,
                channel_util=excluded.channel_util,
                air_util_tx=excluded.air_util_tx,
                live=excluded.live""", (
            int(session_id), preset, preset_label, started_at, finished_at, float(duration),
            int(live.get("packets", 0)), int(live.get("bad", 0)), int(live.get("dup", 0)),
            int(live.get("nodes", 0)), int(live.get("direct", 0)), int(live.get("relayed", 0)),
            live.get("avg_snr"), live.get("avg_rssi"), chan_util, air_tx,
            0 if finalize else 1,
        ))
        for node in nodes:
            cur.execute("""INSERT INTO discovery_nodes
                (session_id, preset, node_id, long_name, short_name, hw_model, role,
                 hops, direct, packets, snr, rssi, latitude, longitude, altitude,
                 battery_level, last_heard, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, preset, node_id) DO UPDATE SET
                    long_name=CASE WHEN excluded.long_name != '' THEN excluded.long_name ELSE discovery_nodes.long_name END,
                    short_name=CASE WHEN excluded.short_name != '' THEN excluded.short_name ELSE discovery_nodes.short_name END,
                    hw_model=CASE WHEN excluded.hw_model != '' THEN excluded.hw_model ELSE discovery_nodes.hw_model END,
                    role=CASE WHEN excluded.role != '' THEN excluded.role ELSE discovery_nodes.role END,
                    hops=excluded.hops,
                    direct=excluded.direct,
                    packets=excluded.packets,
                    snr=CASE WHEN excluded.snr IS NOT NULL THEN excluded.snr ELSE discovery_nodes.snr END,
                    rssi=CASE WHEN excluded.rssi IS NOT NULL THEN excluded.rssi ELSE discovery_nodes.rssi END,
                    latitude=CASE WHEN excluded.latitude IS NOT NULL THEN excluded.latitude ELSE discovery_nodes.latitude END,
                    longitude=CASE WHEN excluded.longitude IS NOT NULL THEN excluded.longitude ELSE discovery_nodes.longitude END,
                    altitude=CASE WHEN excluded.altitude IS NOT NULL THEN excluded.altitude ELSE discovery_nodes.altitude END,
                    battery_level=CASE WHEN excluded.battery_level IS NOT NULL THEN excluded.battery_level ELSE discovery_nodes.battery_level END,
                    last_heard=excluded.last_heard,
                    source=CASE WHEN discovery_nodes.source = 'direct' THEN 'direct' ELSE excluded.source END""", (
                int(session_id), preset, node.get("node_id"),
                node.get("long_name") or "", node.get("short_name") or "",
                node.get("hw_model") or "", node.get("role") or "",
                node.get("hops", 0), int(node.get("direct") or 0),
                int(node.get("packets") or 0), node.get("snr"), node.get("rssi"),
                node.get("latitude"), node.get("longitude"), node.get("altitude"),
                node.get("battery_level"), node.get("last_heard"),
                node.get("source") or "direct",
            ))
        for node in neighbor_nodes:
            cur.execute("""INSERT INTO discovery_nodes
                (session_id, preset, node_id, long_name, short_name, hw_model, role,
                 hops, direct, packets, snr, rssi, latitude, longitude, altitude,
                 battery_level, last_heard, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 0, NULL, NULL, ?, ?, ?,
                        ?, ?, 'neighbor')
                ON CONFLICT(session_id, preset, node_id) DO UPDATE SET
                    long_name=CASE WHEN COALESCE(discovery_nodes.long_name,'')=''
                                   THEN excluded.long_name ELSE discovery_nodes.long_name END,
                    short_name=CASE WHEN COALESCE(discovery_nodes.short_name,'')=''
                                    THEN excluded.short_name ELSE discovery_nodes.short_name END,
                    hw_model=CASE WHEN COALESCE(discovery_nodes.hw_model,'')=''
                                  THEN excluded.hw_model ELSE discovery_nodes.hw_model END,
                    role=CASE WHEN COALESCE(discovery_nodes.role,'')=''
                              THEN excluded.role ELSE discovery_nodes.role END,
                    latitude=CASE WHEN discovery_nodes.latitude IS NULL
                                  THEN excluded.latitude ELSE discovery_nodes.latitude END,
                    longitude=CASE WHEN discovery_nodes.longitude IS NULL
                                   THEN excluded.longitude ELSE discovery_nodes.longitude END,
                    altitude=CASE WHEN discovery_nodes.altitude IS NULL
                                  THEN excluded.altitude ELSE discovery_nodes.altitude END,
                    battery_level=CASE WHEN discovery_nodes.battery_level IS NULL
                                       THEN excluded.battery_level ELSE discovery_nodes.battery_level END""", (
                int(session_id), preset, node.get("node_id"),
                node.get("long_name") or "", node.get("short_name") or "",
                node.get("hw_model") or "", node.get("role") or "",
                node.get("latitude"), node.get("longitude"), node.get("altitude"),
                node.get("battery_level"), node.get("last_heard") or now(),
            ))
        for link in neighbors:
            cur.execute("""INSERT INTO discovery_neighbors
                (session_id, preset, reporter_id, neighbor_id, snr, last_rx_time, last_heard)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, preset, reporter_id, neighbor_id) DO UPDATE SET
                    snr=excluded.snr,
                    last_rx_time=excluded.last_rx_time,
                    last_heard=excluded.last_heard""", (
                int(session_id), preset, link.get("reporter_id"), link.get("neighbor_id"),
                link.get("snr"), link.get("last_rx_time"), link.get("last_heard") or now(),
            ))
        for beacon in beacons:
            cur.execute("""INSERT INTO discovery_beacons
                (session_id, preset, from_id, message, offer_channel_name,
                 offer_channel_psk_b64, offer_use_aead, offer_region, offer_preset,
                 offer_frequency_slot, seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, preset, from_id, offer_channel_name,
                            offer_preset, offer_region, offer_frequency_slot)
                DO UPDATE SET
                    message=excluded.message,
                    offer_channel_psk_b64=excluded.offer_channel_psk_b64,
                    offer_use_aead=excluded.offer_use_aead,
                    seen_at=excluded.seen_at""", (
                int(session_id), preset, beacon.get("from_id") or '',
                beacon.get("message") or '', beacon.get("offer_channel_name") or '',
                beacon.get("offer_channel_psk_b64") or '',
                int(beacon.get("offer_use_aead") or 0),
                int(beacon.get("offer_region") or 0),
                beacon.get("offer_preset") or '',
                int(beacon.get("offer_frequency_slot") or 0),
                beacon.get("seen_at") or now(),
            ))
        conn.commit()
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _get_session_row(session_id: int):
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("SELECT * FROM discovery_sessions WHERE id=?", (int(session_id),))
        return cur.fetchone()
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _decode_home(row) -> (Optional[LoRaConfigMsg], Optional[bytes]):
    lora_b64 = row[7] if len(row) > 7 else None
    channel_b64 = row[8] if len(row) > 8 else None
    lora = None
    channel_bytes = None
    if lora_b64:
        lora = LoRaConfigMsg()
        lora.ParseFromString(base64.b64decode(lora_b64))
    if channel_b64:
        channel_bytes = base64.b64decode(channel_b64)
    return lora, channel_bytes


# ---------------------------------------------------------------------------
# Восстановление настроек
# ---------------------------------------------------------------------------

def _restore_home(
    home_lora: Optional[LoRaConfigMsg],
    home_channel_bytes: Optional[bytes],
    channel_changed: bool,
    session_id: Optional[int],
) -> None:
    """Вернуть исходный канал и LoRa-конфигурацию (с повторными попытками)."""
    last_error = None
    for attempt in range(1, RESTORE_RETRY_LIMIT + 1):
        try:
            if not _wait_connected(15.0):
                raise RuntimeError("Нода не подключена для восстановления настроек")
            iface = _current_iface()
            if iface is None:
                raise RuntimeError("Нода не подключена для восстановления настроек")
            if channel_changed and home_channel_bytes:
                _apply_channel(iface, home_channel_bytes)
            if home_lora is not None:
                current_iface = _current_iface() or iface
                _apply_lora(current_iface, home_lora)
            time.sleep(min(SETTLE_SECONDS, 3.0) if SETTLE_SECONDS else 0)
            if not _wait_connected(RECONNECT_TIMEOUT):
                raise RuntimeError("Нода не вернулась после восстановления настроек")
            if session_id is not None:
                _update_session(session_id, restore_pending=0)
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            _log(f"Ошибка восстановления настроек (попытка {attempt}/{RESTORE_RETRY_LIMIT}): {exc}")
            time.sleep(min(2.0, max(0.1, TICK_SECONDS)))
    raise RuntimeError(f"Не удалось восстановить настройки ноды: {last_error}")


# ---------------------------------------------------------------------------
# Движок сканирования
# ---------------------------------------------------------------------------

def _notify(force: bool = False) -> None:
    notify = _deps.get("notify")
    if not callable(notify):
        return
    try:
        status = get_status()
        if force:
            status["event"] = "status"
        notify(status)
    except Exception:
        pass


def _set_state(state: str, **fields: Any) -> None:
    with _lock:
        _state["state"] = state
        for key, value in fields.items():
            if key in _state:
                _state[key] = value
    _notify(force=True)


def _async_sleep(seconds: float) -> None:
    if seconds <= 0:
        return
    # Прерываем ожидание при остановке, чтобы Stop реагировал быстро.
    _stop_event.wait(seconds)


def _run_dwell(session_id: int, preset: str, dwell_seconds: float,
               timer_enabled: bool, preset_label: Optional[str] = None) -> str:
    """Слушать пресет. Возвращает причину завершения dwell."""
    label = preset_label or PRESET_LABELS.get(preset, preset)
    _reset_dwell(session_id, preset, dwell_seconds, preset_label=label)
    start_mono = time.monotonic()
    last_persist = start_mono
    mid_neighbor_requested = False
    _set_state(
        "DWELL",
        preset=preset,
        preset_label=label,
        remaining_seconds=float(dwell_seconds) if timer_enabled else None,
        elapsed_seconds=0.0,
        message=(
            f"Прослушивание {label}"
            + (" (таймер)" if timer_enabled else " (без таймера)")
        ),
    )
    reason = "timer"
    while True:
        if _stop_event.is_set():
            reason = "stopped"
            break
        if _advance_event.is_set():
            reason = "next"
            break
        elapsed = time.monotonic() - start_mono
        remaining = max(0.0, float(dwell_seconds) - elapsed) if timer_enabled else None
        if (timer_enabled and not mid_neighbor_requested
                and float(dwell_seconds) >= 60.0 and elapsed >= float(dwell_seconds) / 2.0):
            mid_neighbor_requested = True
            _request_neighbor_info()
        with _lock:
            _state["elapsed_seconds"] = round(elapsed, 1)
            _state["remaining_seconds"] = round(remaining, 1) if remaining is not None else None
            _sync_live_locked()
        if timer_enabled and remaining is not None and remaining <= 0:
            reason = "timer"
            break
        if not _interface_ready():
            _set_state(
                "WAITING_RECONNECT",
                preset=preset,
                preset_label=label,
                message=f"Ожидание подключения после смены пресета {label}",
            )
            if not _wait_connected(RECONNECT_TIMEOUT, abort_on_stop=True):
                if _stop_event.is_set():
                    reason = "stopped"
                    break
                raise RuntimeError(
                    f"Нода не переподключилась на пресете {label}"
                )
            _set_state(
                "DWELL",
                preset=preset,
                preset_label=label,
                message=f"Прослушивание {label}",
            )
        now_mono = time.monotonic()
        if now_mono - last_persist >= PERSIST_INTERVAL:
            try:
                _persist_dwell_snapshot(session_id, finalize=False)
            except Exception as exc:  # noqa: BLE001
                _log(f"Не удалось сохранить промежуточный снимок: {exc}")
            last_persist = now_mono
            _notify(force=False)
        # Просыпаемся по Stop/Next или по тику.
        sleep_for = TICK_SECONDS
        if timer_enabled and remaining is not None:
            sleep_for = max(0.01, min(sleep_for, remaining))
        _async_sleep(sleep_for)
    return reason


def _run_scan_worker(
    session_id: int,
    targets: List[Dict[str, Any]],
    dwell_seconds: float,
    timer_enabled: bool,
    home_lora: LoRaConfigMsg,
    home_channel: ChannelMsg,
) -> None:
    global _scanning_flag, _worker
    final_status = "failed"
    error_text = None
    channel_changed = False
    restore_pending = True
    try:
        # 1. Подготовка.
        preset_names = [str(t.get("preset") or "") for t in targets]
        _set_state(
            "PREPARING",
            session_id=session_id,
            presets=preset_names,
            preset_index=None,
            presets_total=len(targets),
            dwell_seconds=float(dwell_seconds),
            timer_enabled=bool(timer_enabled),
            error=None,
            message="Подготовка сканирования...",
            restore_pending=True,
        )
        current_channel_bytes = home_channel.SerializeToString()

        # 2. Цикл по целям (публичные пресеты / каналы из Mesh Beacon).
        for index, target in enumerate(targets):
            if _stop_event.is_set():
                final_status = "cancelled"
                break
            _advance_event.clear()
            config_preset = str(target.get("preset") or "")
            preset = target.get("result_key") or config_preset
            label = target.get("label") or PRESET_LABELS.get(config_preset, config_preset)
            _set_state(
                "SHIFTING",
                preset=preset,
                preset_label=label,
                preset_index=index,
                message=f"Переключение на {label}...",
                elapsed_seconds=0.0,
                remaining_seconds=None,
                live=_empty_live(),
            )
            _update_session(session_id, status="shifting", current_preset=preset)
            iface = _current_iface()
            if iface is None:
                raise RuntimeError("Нода не подключена во время переключения пресета")
            desired_channel = _target_channel_bytes(target, home_channel)
            if desired_channel != current_channel_bytes:
                _apply_channel(iface, desired_channel)
                current_channel_bytes = desired_channel
                channel_changed = True
                if target.get("type") == "channel":
                    _log(f"Основной канал переключён на канал из Mesh Beacon: {target.get('channel_name') or '(без имени)'}")
                else:
                    _log("Основной канал переключён на стандартный публичный")
            iface = _current_iface() or iface
            _apply_preset(iface, home_lora, target)
            if SETTLE_SECONDS:
                _async_sleep(SETTLE_SECONDS)
            if _stop_event.is_set():
                final_status = "cancelled"
                break
            _set_state(
                "WAITING_RECONNECT",
                preset=preset,
                preset_label=label,
                message=f"Ожидание подключения на {label}...",
            )
            if not _wait_connected(RECONNECT_TIMEOUT, abort_on_stop=True):
                if _stop_event.is_set():
                    final_status = "cancelled"
                    break
                raise RuntimeError(f"Нода не переподключилась на пресете {label}")
            _update_session(session_id, status="dwell")
            _request_neighbor_info()

            reason = _run_dwell(session_id, preset, dwell_seconds, timer_enabled, preset_label=label)
            _stop_dwell()
            try:
                _persist_dwell_snapshot(session_id, finalize=True)
            except Exception as exc:  # noqa: BLE001
                _log(f"Не удалось сохранить результат {preset}: {exc}")
            if reason == "stopped":
                final_status = "cancelled"
                break
            if reason == "next":
                _log(f"Ручное переключение с {label}")
            # reason == 'timer' или 'next' — идём на следующую цель.
        else:
            final_status = "completed"

        if _stop_event.is_set() and final_status == "failed":
            final_status = "cancelled"
    except Exception as exc:  # noqa: BLE001
        error_text = str(exc)
        final_status = "failed"
        _log(f"Ошибка сканирования: {error_text}")
        _set_state("FAILED", error=error_text, message=f"Ошибка: {error_text}")
    finally:
        # 3. Всегда пытаемся вернуть домашние настройки.
        try:
            if _dwell.get("active"):
                _stop_dwell()
                try:
                    _persist_dwell_snapshot(session_id, finalize=True)
                except Exception:
                    pass
            _set_state(
                "RESTORING",
                message="Восстановление исходных настроек ноды...",
                remaining_seconds=None,
            )
            _update_session(session_id, status="restoring")
            _restore_home(home_lora, home_channel.SerializeToString(), channel_changed, session_id)
        except Exception as restore_exc:  # noqa: BLE001
            restore_error = str(restore_exc)
            _log(restore_error)
            if error_text:
                error_text = f"{error_text}; {restore_error}"
            else:
                error_text = restore_error
            if final_status == "completed":
                final_status = "failed"
            restore_pending = True
            try:
                _update_session(session_id, restore_pending=1, error=error_text)
            except Exception:
                pass
        else:
            restore_pending = False
            try:
                _update_session(session_id, restore_pending=0)
            except Exception:
                pass

        finished_at = now()
        try:
            _update_session(
                session_id,
                status=final_status,
                finished_at=finished_at,
                error=error_text,
                current_preset=None,
            )
        except Exception:
            pass
        final_state = {
            "completed": "COMPLETED",
            "cancelled": "CANCELLED",
            "failed": "FAILED",
        }.get(final_status, "COMPLETED")
        with _lock:
            _state["state"] = final_state
            _state["active"] = False
            _state["finished_at"] = finished_at
            _state["error"] = error_text
            _state["remaining_seconds"] = None
            if error_text:
                _state["message"] = f"Ошибка: {error_text}"
            elif final_status == "cancelled":
                _state["message"] = "Сканирование остановлено"
            else:
                _state["message"] = "Сканирование завершено"
            _state["restore_pending"] = bool(restore_pending)
            _state["live"] = _empty_live()
        _scanning_flag = False
        _worker = None
        try:
            _notify(force=True)
        except Exception:
            pass
        if final_status == "completed":
            _log("Сканирование завершено")


# ---------------------------------------------------------------------------
# Публичный API модуля
# ---------------------------------------------------------------------------

def is_scanning() -> bool:
    """True, пока выполняется скан (включая восстановление настроек)."""
    return bool(_scanning_flag)


def is_active() -> bool:
    """Скан или восстановление выполняется / ожидает восстановления."""
    if _scanning_flag:
        return True
    worker = _worker
    if worker is not None and worker.is_alive():
        return True
    recovery = _recovery_thread
    return bool(recovery is not None and recovery.is_alive())


def _validate_presets(presets: Any) -> List[str]:
    if isinstance(presets, str):
        presets = [presets]
    if not isinstance(presets, (list, tuple)):
        raise ValueError("presets должен быть списком")
    result = []
    seen = set()
    for item in presets:
        name = str(item or "").strip().upper()
        if not name:
            continue
        if name not in PRESET_LABELS:
            raise ValueError(f"Неизвестный пресет: {item}")
        try:
            LoRaConfigMsg.ModemPreset.Value(name)
        except Exception:
            raise ValueError(f"Пресет не поддерживается прошивкой: {item}")
        if name in seen:
            continue
        seen.add(name)
        result.append(name)
    if not result:
        raise ValueError("Выберите хотя бы один пресет")
    return result


def _normalize_preset_name(item: Any) -> str:
    name = str(item or "").strip().upper()
    if not name:
        return ""
    if name not in PRESET_LABELS:
        raise ValueError(f"Неизвестный пресет: {item}")
    try:
        LoRaConfigMsg.ModemPreset.Value(name)
    except Exception:
        raise ValueError(f"Пресет не поддерживается прошивкой: {item}")
    return name


def _normalize_targets(presets: Any, custom_channels: Any = None) -> List[Dict[str, Any]]:
    targets: List[Dict[str, Any]] = []
    if isinstance(presets, str):
        presets = [presets]
    if presets is None:
        presets = []
    if not isinstance(presets, (list, tuple)):
        raise ValueError("presets должен быть списком")
    seen_presets = set()
    for item in presets:
        name = _normalize_preset_name(item)
        if not name or name in seen_presets:
            continue
        seen_presets.add(name)
        targets.append({
            "type": "preset",
            "preset": name,
            "label": PRESET_LABELS.get(name, name),
        })
    if custom_channels:
        if isinstance(custom_channels, dict):
            custom_channels = [custom_channels]
        if not isinstance(custom_channels, (list, tuple)):
            raise ValueError("custom_channels должен быть списком")
        used_keys = {t.get("result_key") for t in targets if t.get("result_key")}
        for item in custom_channels:
            if not isinstance(item, dict):
                raise ValueError("Некорректный канал из Mesh Beacon")
            preset_name = _normalize_preset_name(item.get("preset") or "LONG_FAST")
            channel_name = str(item.get("channel_name") or item.get("name") or "").strip()
            psk_b64 = str(item.get("channel_psk_b64") or item.get("psk_b64") or "").strip()
            psk = b"\x01"
            if psk_b64:
                try:
                    psk = base64.b64decode(psk_b64)
                except Exception:
                    raise ValueError("Некорректный PSK канала")
            region = item.get("region")
            if region in (None, ""):
                region = None
            else:
                try:
                    region = int(region)
                except Exception:
                    region = None
            try:
                slot = int(item.get("frequency_slot") or 0)
            except Exception:
                slot = 0
            base_key = f"{preset_name}@{channel_name or 'custom'}"
            result_key = base_key
            counter = 2
            while result_key in used_keys:
                result_key = f"{base_key}#{counter}"
                counter += 1
            used_keys.add(result_key)
            label = item.get("label") or f"{PRESET_LABELS.get(preset_name, preset_name)} · {channel_name or 'канал'}"
            targets.append({
                "type": "channel",
                "preset": preset_name,
                "result_key": result_key,
                "label": str(label),
                "channel_name": channel_name,
                "channel_psk_b64": base64.b64encode(psk or b"\x01").decode("ascii"),
                "use_aead": bool(item.get("use_aead", False)),
                "region": region,
                "frequency_slot": slot,
            })
    if not targets:
        raise ValueError("Выберите хотя бы один пресет")
    return targets


def start_scan(presets: Any, dwell_seconds: Any, timer_enabled: bool = True,
               custom_channels: Any = None) -> Dict[str, Any]:
    """Запустить сканирование в фоновом потоке."""
    global _worker, _scanning_flag
    targets = _normalize_targets(presets, custom_channels)
    try:
        dwell = float(dwell_seconds)
    except (TypeError, ValueError):
        raise ValueError("Некорректное время таймера")
    if dwell < MIN_DWELL_SECONDS or dwell > MAX_DWELL_SECONDS:
        raise ValueError(
            f"Время на пресет должно быть от {int(MIN_DWELL_SECONDS)} до {int(MAX_DWELL_SECONDS)} секунд"
        )

    with _lock:
        if _worker is not None and _worker.is_alive():
            raise RuntimeError("Сканирование уже выполняется")
        if is_active():
            raise RuntimeError("Сканирование уже выполняется")

    busy_check = _deps.get("is_config_busy")
    if callable(busy_check):
        try:
            if busy_check():
                raise RuntimeError("Идёт обновление прошивки или сброс NodeDB — повторите позже")
        except RuntimeError:
            raise
        except Exception:
            pass

    if not _interface_ready():
        raise RuntimeError("Нода не подключена")

    interface_lock = _deps.get("interface_lock")
    if interface_lock is not None:
        interface_lock.acquire()
    try:
        snapshot = _get_home_snapshot()
    finally:
        if interface_lock is not None:
            interface_lock.release()

    home_lora = snapshot["lora"]
    home_channel = snapshot["channel"]
    home_lora_b64 = base64.b64encode(home_lora.SerializeToString()).decode("ascii")
    home_channel_b64 = base64.b64encode(home_channel.SerializeToString()).decode("ascii")
    started_at = now()
    session_id = _insert_session(
        "preparing",
        started_at,
        dwell,
        bool(timer_enabled),
        targets,
        home_lora_b64,
        home_channel_b64,
        snapshot["preset"],
    )

    _stop_event.clear()
    _advance_event.clear()
    with _lock:
        _state.update({
            "state": "PREPARING",
            "session_id": session_id,
            "preset": None,
            "preset_label": None,
            "presets": [t.get("preset") for t in targets],
            "preset_index": None,
            "presets_total": len(targets),
            "dwell_seconds": float(dwell),
            "timer_enabled": bool(timer_enabled),
            "remaining_seconds": float(dwell) if timer_enabled else None,
            "elapsed_seconds": 0.0,
            "error": None,
            "message": "Подготовка сканирования...",
            "restore_pending": True,
            "live": _empty_live(),
            "started_at": started_at,
            "finished_at": None,
        })
        _scanning_flag = True
        worker = threading.Thread(
            target=_run_scan_worker,
            args=(session_id, targets, dwell, bool(timer_enabled), home_lora, home_channel),
            daemon=True,
            name="mesh-discovery",
        )
        _worker = worker
    worker.start()
    target_labels = [t.get("label") for t in targets]
    _log(f"Старт сканирования #{session_id}: цели={target_labels}, dwell={dwell}с, таймер={bool(timer_enabled)}")
    _notify(force=True)
    return get_status()


def stop_scan() -> Dict[str, Any]:
    """Остановить скан; worker сохранит частичные результаты и вернёт настройки."""
    if not is_active():
        # Если worker уже завершился, просто сообщаем текущий статус.
        return get_status()
    _stop_event.set()
    _advance_event.clear()
    with _lock:
        if _state.get("state") not in ("RESTORING", "COMPLETED", "CANCELLED", "FAILED"):
            _state["message"] = "Остановка сканирования..."
    _notify(force=True)
    return get_status()


def next_preset() -> Dict[str, Any]:
    """Перейти к следующему пресету вручную (полезно при выключенном таймере)."""
    if not is_active():
        raise RuntimeError("Сканирование не запущено")
    with _lock:
        if _state.get("state") != "DWELL":
            raise RuntimeError("Сейчас нет активного прослушивания пресета")
    _advance_event.set()
    _notify(force=True)
    return get_status()


def get_status() -> Dict[str, Any]:
    with _lock:
        st = dict(_state)
        st["live"] = dict(_state.get("live") or _empty_live())
        st["active"] = is_active()
        st["ok"] = True
        st["presets_available"] = get_presets()
        return st


def _row_to_dict(row, columns) -> Dict[str, Any]:
    return {col: row[i] for i, col in enumerate(columns)}


_RESULT_COLUMNS = [
    "id", "session_id", "preset", "preset_label", "started_at", "finished_at",
    "duration_seconds", "packets_rx", "packets_bad", "packets_dup",
    "nodes_total", "nodes_direct", "nodes_relayed", "avg_snr", "avg_rssi",
    "channel_util", "air_util_tx", "live",
]
_NODE_COLUMNS = [
    "id", "session_id", "preset", "node_id", "long_name", "short_name",
    "hw_model", "role", "hops", "direct", "packets", "snr", "rssi",
    "latitude", "longitude", "altitude", "battery_level", "last_heard", "source",
]
_NEIGHBOR_COLUMNS = [
    "id", "session_id", "preset", "reporter_id", "neighbor_id", "snr",
    "last_rx_time", "last_heard",
]
_BEACON_COLUMNS = [
    "id", "session_id", "preset", "from_id", "message", "offer_channel_name",
    "offer_channel_psk_b64", "offer_use_aead", "offer_region", "offer_preset",
    "offer_frequency_slot", "seen_at",
]


def build_recommendation(results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Текстовая рекомендация по результатам последней сессии."""
    if not results:
        return None
    finished = [r for r in results if not int(r.get("live") or 0)]
    if not finished:
        return None
    try:
        latest_session = max(int(r.get("session_id") or 0) for r in finished)
    except Exception:
        return None
    rows = [r for r in finished if int(r.get("session_id") or 0) == latest_session]
    if not rows:
        return None

    def score(row):
        snr = row.get("avg_snr")
        rssi = row.get("avg_rssi")
        return (
            int(row.get("nodes_total") or 0),
            int(row.get("nodes_direct") or 0),
            int(row.get("packets_rx") or 0),
            float(snr) if snr is not None else -9999.0,
            float(rssi) if rssi is not None else -9999.0,
        )

    best = max(rows, key=score)
    label = best.get("preset_label") or best.get("preset") or "—"
    snr = best.get("avg_snr")
    rssi = best.get("avg_rssi")
    snr_text = f"{float(snr):.1f} дБ" if snr is not None else "н/д"
    rssi_text = f"{float(rssi):.1f} дБм" if rssi is not None else "н/д"
    text = (
        f"Лучший пресет: {label} — узлов: {int(best.get('nodes_total') or 0)} "
        f"(напрямую: {int(best.get('nodes_direct') or 0)}, "
        f"через ретрансляцию: {int(best.get('nodes_relayed') or 0)}), "
        f"пакетов: {int(best.get('packets_rx') or 0)}, "
        f"средний SNR: {snr_text}, RSSI: {rssi_text}."
    )
    return {
        "session_id": latest_session,
        "preset": best.get("preset"),
        "preset_label": label,
        "nodes_total": int(best.get("nodes_total") or 0),
        "nodes_direct": int(best.get("nodes_direct") or 0),
        "packets_rx": int(best.get("packets_rx") or 0),
        "avg_snr": snr,
        "avg_rssi": rssi,
        "text": text,
    }


def get_results(session_id: Optional[int] = None, limit: int = 100,
                include_nodes: bool = False) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 100), 500))
    conn = _get_db()
    cur = conn.cursor()
    try:
        if session_id is not None:
            cur.execute(f"""SELECT {', '.join(_RESULT_COLUMNS)} FROM discovery_results
                WHERE session_id=? ORDER BY id DESC LIMIT ?""", (int(session_id), limit))
        else:
            cur.execute(f"""SELECT {', '.join(_RESULT_COLUMNS)} FROM discovery_results
                ORDER BY started_at DESC, id DESC LIMIT ?""", (limit,))
        rows = cur.fetchall()
        results = [_row_to_dict(r, _RESULT_COLUMNS) for r in rows]
        if include_nodes:
            for item in results:
                cur.execute(f"""SELECT {', '.join(_NODE_COLUMNS)} FROM discovery_nodes
                    WHERE session_id=? AND preset=?
                    ORDER BY CASE WHEN source='direct' THEN 0 ELSE 1 END,
                             packets DESC, node_id""",
                    (item["session_id"], item["preset"]))
                node_rows = [
                    _row_to_dict(r, _NODE_COLUMNS) for r in cur.fetchall()
                ]
                known = _lookup_known_nodes(cur, [n.get("node_id") for n in node_rows])
                for node in node_rows:
                    info = known.get(node.get("node_id")) or {}
                    for key in ("long_name", "short_name", "hw_model", "role",
                                "latitude", "longitude", "altitude", "battery_level"):
                        if node.get(key) in (None, "") and info.get(key) not in (None, ""):
                            node[key] = info.get(key)
                item["nodes"] = node_rows
                cur.execute(f"""SELECT {', '.join(_NEIGHBOR_COLUMNS)} FROM discovery_neighbors
                    WHERE session_id=? AND preset=? ORDER BY reporter_id, neighbor_id""",
                    (item["session_id"], item["preset"]))
                item["neighbors"] = [
                    _row_to_dict(r, _NEIGHBOR_COLUMNS) for r in cur.fetchall()
                ]
                cur.execute(f"""SELECT {', '.join(_BEACON_COLUMNS)} FROM discovery_beacons
                    WHERE session_id=? AND preset=? ORDER BY seen_at DESC, id DESC""",
                    (item["session_id"], item["preset"]))
                item["beacons"] = [
                    _row_to_dict(r, _BEACON_COLUMNS) for r in cur.fetchall()
                ]
        return {
            "ok": True,
            "results": results,
            "recommendation": build_recommendation(results),
        }
    finally:
        try:
            cur.close()
        except Exception:
            pass


def get_history(limit: int = 30) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 30), 200))
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("""SELECT id, status, started_at, finished_at, dwell_seconds,
                       timer_enabled, presets_json, current_preset, error, restore_pending
                       FROM discovery_sessions ORDER BY id DESC LIMIT ?""", (limit,))
        cols = ["id", "status", "started_at", "finished_at", "dwell_seconds",
                "timer_enabled", "presets_json", "current_preset", "error", "restore_pending"]
        sessions = [_row_to_dict(r, cols) for r in cur.fetchall()]
        return {"ok": True, "sessions": sessions}
    finally:
        try:
            cur.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Восстановление прерванных сессий после перезапуска коллектора
# ---------------------------------------------------------------------------

def _find_pending_restore():
    conn = _get_db()
    cur = conn.cursor()
    try:
        cur.execute("""SELECT * FROM discovery_sessions
            WHERE restore_pending=1 OR status IN
            ('preparing','shifting','waiting_reconnect','dwell','restoring')
            ORDER BY id DESC LIMIT 1""")
        return cur.fetchone()
    except Exception:
        return None
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _recover_worker(row) -> None:
    global _recovery_thread
    try:
        session_id = row[0]
        home_lora, home_channel_bytes = _decode_home(row)
        status = row[1]
        _log(f"Восстановление прерванного сканирования #{session_id} (статус {status})")
        channel_changed = home_channel_bytes is not None
        _restore_home(home_lora, home_channel_bytes, channel_changed, session_id)
        _update_session(
            session_id,
            status="interrupted_restored",
            finished_at=now(),
            current_preset=None,
            error=None,
            restore_pending=0,
        )
        _log(f"Настройки ноды восстановлены после прерванного сканирования #{session_id}")
        _notify(force=True)
    except Exception as exc:  # noqa: BLE001
        _log(f"Не удалось восстановить прерванное сканирование: {exc}")
        try:
            _update_session(row[0], restore_pending=1, error=str(exc))
        except Exception:
            pass
    finally:
        _recovery_thread = None


def on_connection(interface=None) -> None:
    """Вызывать в collector.onConnection: восстановить прерванный скан, если нужно."""
    global _recovery_thread
    if is_active():
        return
    try:
        row = _find_pending_restore()
    except Exception:
        row = None
    if not row:
        return
    if _recovery_thread is not None and _recovery_thread.is_alive():
        return
    # Если сессия только что штатно завершилась без restore_pending — не трогаем.
    try:
        if len(row) > 12 and not row[12] and row[1] not in (
            "preparing", "shifting", "waiting_reconnect", "dwell", "restoring"
        ):
            return
    except Exception:
        pass
    thread = threading.Thread(
        target=_recover_worker,
        args=(row,),
        daemon=True,
        name="discovery-recovery",
    )
    _recovery_thread = thread
    thread.start()


def get_pending_restore() -> bool:
    try:
        row = _find_pending_restore()
        return bool(row)
    except Exception:
        return False
