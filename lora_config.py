#!/usr/bin/env python3
"""Работа с официальной LoRaConfig Meshtastic (чтение/валидация/запись).

Поля и enum-значения берутся напрямую из vendored protobuf-описания
``meshtastic.protobuf.config_pb2.Config.LoRaConfig``, чтобы веб-интерфейс
соответствовал официальной прошивке.
"""
from __future__ import annotations

import math
import os
import sys
from typing import Any, Dict, List

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_VENDOR_DIR = os.path.join(_BASE_DIR, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

from meshtastic.protobuf import config_pb2  # noqa: E402

LoraConfigMsg = config_pb2.Config.LoRaConfig

ENUM_FIELDS = {
    "modem_preset": ("ModemPreset", LoraConfigMsg.ModemPreset),
    "region": ("RegionCode", LoraConfigMsg.RegionCode),
    "fem_lna_mode": ("FEM_LNA_Mode", LoraConfigMsg.FEM_LNA_Mode),
}

BOOL_FIELDS = {
    "use_preset",
    "tx_enabled",
    "override_duty_cycle",
    "sx126x_rx_boosted_gain",
    "pa_fan_disabled",
    "ignore_mqtt",
    "config_ok_to_mqtt",
    "serial_hal_only",
    "transparent_mode",
}

FLOAT_FIELDS = {"frequency_offset", "override_frequency"}
INT_FIELDS = {
    "bandwidth",
    "spread_factor",
    "coding_rate",
    "hop_limit",
    "tx_power",
    "channel_num",
}
REPEATED_FIELDS = {"ignore_incoming"}

FIELD_LABELS = {
    "use_preset": "Use Preset (использовать пресет)",
    "modem_preset": "Modem Preset (пресет)",
    "bandwidth": "Bandwidth, kHz",
    "spread_factor": "Spread Factor",
    "coding_rate": "Coding Rate",
    "frequency_offset": "Frequency Offset, МГц",
    "region": "Region (регион)",
    "hop_limit": "Max Hops (hop_limit)",
    "tx_enabled": "TX Enabled",
    "tx_power": "TX Power, dBm",
    "channel_num": "Channel Num",
    "override_duty_cycle": "Override Duty Cycle",
    "sx126x_rx_boosted_gain": "SX126x RX Boosted Gain",
    "override_frequency": "Override Frequency, МГц",
    "pa_fan_disabled": "PA Fan Disabled",
    "ignore_incoming": "Ignore Incoming (ID узлов)",
    "ignore_mqtt": "Ignore MQTT",
    "config_ok_to_mqtt": "Config OK to MQTT",
    "fem_lna_mode": "FEM LNA Mode",
    "serial_hal_only": "Serial HAL Only",
    "transparent_mode": "Transparent Mode",
}

INT_LIMITS = {
    "bandwidth": (0, 1000),
    "spread_factor": (0, 12),
    "coding_rate": (0, 8),
    "hop_limit": (0, 7),
    "tx_power": (0, 30),
    "channel_num": (0, 255),
}


class LoraConfigError(ValueError):
    """Ошибка валидации значения LoRa-настройки."""


def _enum_values(enum_wrapper) -> List[Dict[str, Any]]:
    return [
        {"value": int(v.number), "name": str(v.name)}
        for v in enum_wrapper.DESCRIPTOR.values
    ]


def get_meta() -> Dict[str, Any]:
    enums = {}
    for field_name, (enum_name, enum_wrapper) in ENUM_FIELDS.items():
        enums[field_name] = _enum_values(enum_wrapper)
    fields = []
    for descriptor_field in LoraConfigMsg.DESCRIPTOR.fields:
        name = descriptor_field.name
        if name in ENUM_FIELDS:
            ftype = "enum"
        elif name in BOOL_FIELDS:
            ftype = "bool"
        elif name in FLOAT_FIELDS:
            ftype = "float"
        elif name in REPEATED_FIELDS:
            ftype = "list_int"
        else:
            ftype = "int"
        item = {
            "name": name,
            "label": FIELD_LABELS.get(name, name),
            "type": ftype,
        }
        if name in ENUM_FIELDS:
            item["enum"] = name
            item["options"] = enums[name]
        if name in INT_LIMITS:
            item["min"], item["max"] = INT_LIMITS[name]
        if name == "tx_power":
            item["hint"] = "0 — максимальная допустимая мощность по региону"
        fields.append(item)
    return {"fields": fields, "enums": enums}


def _enum_name(enum_wrapper, number: int) -> str:
    try:
        return str(enum_wrapper.Name(int(number)))
    except Exception:
        return str(number)


def serialize_config(lora) -> Dict[str, Any]:
    """Все поля официальной LoRaConfig + человекочитаемые имена enum."""
    data: Dict[str, Any] = {}
    for descriptor_field in LoraConfigMsg.DESCRIPTOR.fields:
        name = descriptor_field.name
        if name in REPEATED_FIELDS:
            data[name] = list(getattr(lora, name))
        else:
            data[name] = getattr(lora, name)
    data["region_name"] = _enum_name(LoraConfigMsg.RegionCode, data.get("region", 0))
    data["modem_preset_name"] = _enum_name(LoraConfigMsg.ModemPreset, data.get("modem_preset", 0))
    data["fem_lna_mode_name"] = _enum_name(LoraConfigMsg.FEM_LNA_Mode, data.get("fem_lna_mode", 0))
    return data


def snapshot(lora) -> Dict[str, Any]:
    """Ответ для GET /api/lora_config (плоские поля + _meta)."""
    data = serialize_config(lora)
    data["_meta"] = get_meta()
    return data


def _parse_bool(field: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on", "да"):
            return True
        if lowered in ("false", "0", "no", "off", "нет"):
            return False
    raise LoraConfigError(f"{field}: ожидается логическое значение (true/false)")


def _parse_int(field: str, value: Any) -> int:
    if isinstance(value, bool):
        raise LoraConfigError(f"{field}: ожидается целое число")
    try:
        if isinstance(value, float) and not value.is_integer():
            raise ValueError
        number = int(str(value).strip(), 10) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        raise LoraConfigError(f"{field}: ожидается целое число")
    if field in INT_LIMITS:
        low, high = INT_LIMITS[field]
        if not (low <= number <= high):
            raise LoraConfigError(f"{field}: допустимо от {low} до {high}")
    return number


def _parse_float(field: str, value: Any) -> float:
    if isinstance(value, bool):
        raise LoraConfigError(f"{field}: ожидается число")
    try:
        number = float(str(value).strip().replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        raise LoraConfigError(f"{field}: ожидается число")
    if not math.isfinite(number):
        raise LoraConfigError(f"{field}: число должно быть конечным")
    if field == "override_frequency" and not (0 <= number <= 10000):
        raise LoraConfigError("override_frequency: допустимо от 0 до 10000 МГц")
    if field == "frequency_offset" and not (-10000 <= number <= 10000):
        raise LoraConfigError("frequency_offset: допустимо от -10000 до 10000 МГц")
    return number


def _parse_enum(field: str, value: Any) -> int:
    _enum_name_str, enum_wrapper = ENUM_FIELDS[field]
    by_name = {str(v.name).upper(): int(v.number) for v in enum_wrapper.DESCRIPTOR.values}
    by_number = {int(v.number) for v in enum_wrapper.DESCRIPTOR.values}
    if isinstance(value, bool):
        raise LoraConfigError(f"{field}: недопустимое значение")
    if isinstance(value, str):
        text = value.strip()
        if text.upper() in by_name:
            return by_name[text.upper()]
        try:
            number = int(text, 10)
        except ValueError:
            raise LoraConfigError(
                f"{field}: неизвестное значение '{value}'. Допустимо: {', '.join(by_name)}"
            )
    else:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise LoraConfigError(f"{field}: недопустимое значение")
    if number not in by_number:
        raise LoraConfigError(f"{field}: значение {number} отсутствует в официальном enum")
    return number


def _parse_node_number(value: Any) -> int:
    if isinstance(value, bool):
        raise LoraConfigError("ignore_incoming: недопустимый ID узла")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise LoraConfigError("ignore_incoming: пустой ID узла")
        try:
            if text.startswith("!"):
                number = int(text[1:], 16)
            elif text.lower().startswith("0x"):
                number = int(text, 16)
            else:
                number = int(text, 10)
        except ValueError:
            raise LoraConfigError(f"ignore_incoming: неверный ID узла '{value}'")
    else:
        raise LoraConfigError("ignore_incoming: неверный ID узла")
    if not (0 <= number <= 0xFFFFFFFF):
        raise LoraConfigError("ignore_incoming: ID должен быть в диапазоне 0..0xFFFFFFFF")
    return number


def _parse_ignore_incoming(value: Any) -> List[int]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = [value]
    result: List[int] = []
    for item in items:
        number = _parse_node_number(item)
        if number == 0:
            # Официальная конвенция Meshtastic: 0 очищает список.
            return []
        if number not in result:
            result.append(number)
    return result


def parse_value(field: str, value: Any) -> Any:
    valid_fields = {f.name for f in LoraConfigMsg.DESCRIPTOR.fields}
    if field not in valid_fields:
        raise LoraConfigError(f"Неизвестная настройка LoRa: {field}")
    if field in BOOL_FIELDS:
        return _parse_bool(field, value)
    if field in ENUM_FIELDS:
        return _parse_enum(field, value)
    if field in FLOAT_FIELDS:
        return _parse_float(field, value)
    if field in REPEATED_FIELDS:
        return _parse_ignore_incoming(value)
    return _parse_int(field, value)


def validate_config(lora) -> None:
    if not (0 <= int(lora.hop_limit) <= 7):
        raise LoraConfigError("hop_limit: допустимо от 0 до 7")
    if not (0 <= int(lora.tx_power) <= 30):
        raise LoraConfigError("tx_power: допустимо от 0 до 30 dBm")
    if not (0 <= int(lora.channel_num) <= 255):
        raise LoraConfigError("channel_num: допустимо от 0 до 255")
    if not lora.use_preset:
        if not (1 <= int(lora.bandwidth) <= 1000):
            raise LoraConfigError("bandwidth: при use_preset=false допустимо 1..1000 кГц")
        if not (5 <= int(lora.spread_factor) <= 12):
            raise LoraConfigError("spread_factor: допустимо от 5 до 12")
        if not (4 <= int(lora.coding_rate) <= 8):
            raise LoraConfigError("coding_rate: при use_preset=false допустимо от 4 до 8")
    else:
        if int(lora.spread_factor) > 12:
            raise LoraConfigError("spread_factor: допустимо от 0 до 12")
        if not (lora.coding_rate == 0 or 5 <= int(lora.coding_rate) <= 8):
            raise LoraConfigError("coding_rate: при use_preset=true допустимо 0 или 5..8")
    _parse_float("frequency_offset", lora.frequency_offset)
    _parse_float("override_frequency", lora.override_frequency)
    for value in list(lora.ignore_incoming):
        _parse_node_number(int(value))


def build_updated_config(current, field: str, value: Any):
    new_config = LoraConfigMsg()
    new_config.CopyFrom(current)
    parsed = parse_value(field, value)
    if field in REPEATED_FIELDS:
        repeated = getattr(new_config, field)
        del repeated[:]
        repeated.extend(parsed)
    else:
        setattr(new_config, field, parsed)
    validate_config(new_config)
    return new_config


def apply_config(iface, new_config) -> None:
    """Записать LoRaConfig в локальную ноду официальным AdminMessage."""
    local_node = getattr(iface, "localNode", None)
    local_config = getattr(local_node, "localConfig", None) if local_node is not None else None
    if local_node is None or local_config is None:
        raise RuntimeError("local node config unavailable")
    old_config = LoraConfigMsg()
    old_config.CopyFrom(local_config.lora)
    try:
        local_config.lora.CopyFrom(new_config)
        local_node.writeConfig("lora")
    except Exception:
        local_config.lora.CopyFrom(old_config)
        raise
