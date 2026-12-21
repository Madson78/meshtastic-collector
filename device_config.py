#!/usr/bin/env python3
"""Редактирование блока «Устройство»: имя, короткое имя и роль ноды.

Ограничения и список ролей взяты из официальных protobuf-описаний
Meshtastic (User и Config.DeviceConfig):
* long_name — непустая строка, до 24 байт UTF-8;
* short_name — непустая строка, до 4 байт UTF-8;
* role — enum Config.DeviceConfig.Role.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_VENDOR_DIR = os.path.join(_BASE_DIR, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

from meshtastic.protobuf import config_pb2  # noqa: E402

DeviceConfigMsg = config_pb2.Config.DeviceConfig
DeviceRole = DeviceConfigMsg.Role

NAME_MAX_BYTES = {"long_name": 24, "short_name": 4}
INVALID_NAME_CHARS = '<>:"/\\|?*'

EDITABLE_FIELDS = ("long_name", "short_name", "role")

ROLE_DEPRECATED = {
    "ROUTER_CLIENT": "Устарела с v2.3.15: используйте ROUTER или CLIENT",
    "REPEATER": "Устарела с v2.7.11: создаёт разрывы в ретрансляции",
}

ROLE_DESCRIPTIONS = {
    "CLIENT": "Обычная нода: приложение или автономное устройство",
    "CLIENT_MUTE": "Не ретранслирует пакеты других узлов",
    "ROUTER": "Стационарная инфраструктурная нода для расширения покрытия",
    "ROUTER_CLIENT": "Устаревшая комбинация ROUTER и CLIENT",
    "REPEATER": "Устаревший ретранслятор без собственных пакетов",
    "TRACKER": "Приоритетная отправка GPS-позиции",
    "SENSOR": "Приоритетная отправка телеметрии",
    "TAK": "Оптимизация для ATAK",
    "CLIENT_HIDDEN": "Минимум широковещательных пакетов",
    "LOST_AND_FOUND": "Периодическая отправка координат для поиска ноды",
    "TAK_TRACKER": "Автоматические TAK PLI и позиция",
    "ROUTER_LATE": "Ретрансляция только после других нод",
    "CLIENT_BASE": "Базовая нода для избранных узлов",
}


class DeviceConfigError(ValueError):
    """Ошибка валидации настроек устройства."""


def _enum_values():
    values = []
    for v in DeviceRole.DESCRIPTOR.values:
        name = str(v.name)
        values.append({
            "value": int(v.number),
            "name": name,
            "deprecated": name in ROLE_DEPRECATED,
            "description": ROLE_DESCRIPTIONS.get(name, ""),
            "deprecation_note": ROLE_DEPRECATED.get(name, ""),
        })
    return values


def get_meta() -> Dict[str, Any]:
    roles = _enum_values()
    return {
        "fields": [
            {
                "name": "long_name",
                "label": "Название",
                "type": "text",
                "max_bytes": NAME_MAX_BYTES["long_name"],
            },
            {
                "name": "short_name",
                "label": "Короткое имя",
                "type": "text",
                "max_bytes": NAME_MAX_BYTES["short_name"],
            },
            {
                "name": "role",
                "label": "Роль",
                "type": "enum",
                "enum": "role",
                "options": roles,
            },
        ],
        "roles": roles,
        "name_limits": dict(NAME_MAX_BYTES),
    }


def validate_name(field: str, value: Any) -> str:
    if field not in NAME_MAX_BYTES:
        raise DeviceConfigError(f"Неизвестное поле имени: {field}")
    if not isinstance(value, str):
        raise DeviceConfigError(f"{field}: ожидается строка")
    name = value.strip()
    if not name:
        raise DeviceConfigError(f"{field}: имя не может быть пустым")
    max_bytes = NAME_MAX_BYTES[field]
    encoded = name.encode("utf-8")
    if len(encoded) > max_bytes:
        suggested = encoded[:max_bytes].decode("utf-8", "ignore")
        raise DeviceConfigError(
            f"{field}: максимум {max_bytes} байт UTF-8 "
            f"(сейчас {len(encoded)}). Например: '{suggested}'"
        )
    for char in INVALID_NAME_CHARS:
        if char in name:
            raise DeviceConfigError(f"{field}: недопустимый символ '{char}'")
    return name


def resolve_role(value: Any) -> int:
    by_name = {str(v.name).upper(): int(v.number) for v in DeviceRole.DESCRIPTOR.values}
    by_number = {int(v.number) for v in DeviceRole.DESCRIPTOR.values}
    if isinstance(value, bool):
        raise DeviceConfigError("role: недопустимое значение")
    if isinstance(value, str):
        text = value.strip()
        if text.upper() in by_name:
            return by_name[text.upper()]
        try:
            number = int(text, 10)
        except ValueError:
            raise DeviceConfigError(
                f"role: неизвестная роль '{value}'. Допустимо: {', '.join(by_name)}"
            )
    else:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise DeviceConfigError("role: недопустимое значение")
    if number not in by_number:
        raise DeviceConfigError(f"role: значение {number} отсутствует в официальном enum")
    return number


def _role_name(role_number: int) -> str:
    try:
        return str(DeviceRole.Name(int(role_number)))
    except Exception:
        return str(role_number)


def _get_node_num(iface) -> int:
    try:
        return int(iface.myInfo.my_node_num)
    except Exception:
        try:
            return int(iface.localNode.nodeNum)
        except Exception:
            return 0


def _get_my_id(iface) -> str:
    node_num = _get_node_num(iface)
    return f"!{node_num:08x}" if node_num else ""


def _get_owner_info(iface) -> Dict[str, Any]:
    my_id = _get_my_id(iface)
    user = {}
    try:
        node = iface.nodes.get(my_id) if getattr(iface, "nodes", None) else None
        if isinstance(node, dict) and isinstance(node.get("user"), dict):
            user = node.get("user") or {}
    except Exception:
        user = {}

    long_name = user.get("longName")
    if long_name is None:
        long_name = getattr(getattr(iface, "myInfo", None), "long_name", "") or ""
    short_name = user.get("shortName")
    if short_name is None:
        short_name = getattr(getattr(iface, "myInfo", None), "short_name", "") or ""

    role = None
    local_node = getattr(iface, "localNode", None)
    local_config = getattr(local_node, "localConfig", None) if local_node else None
    device_cfg = getattr(local_config, "device", None) if local_config else None
    if device_cfg is not None:
        try:
            role = int(device_cfg.role)
        except Exception:
            role = None
    if role is None:
        role = resolve_role(user.get("role", "CLIENT"))

    owner = {
        "long_name": str(long_name),
        "short_name": str(short_name),
        "is_licensed": bool(user.get("isLicensed", False)),
        "is_unmessagable": user.get("isUnmessagable"),
    }
    return {
        "my_id": my_id,
        "owner": owner,
        "role": int(role),
        "role_name": _role_name(role),
    }


def snapshot(iface) -> Dict[str, Any]:
    info = _get_owner_info(iface)
    data = {
        "long_name": info["owner"]["long_name"],
        "short_name": info["owner"]["short_name"],
        "role": info["role"],
        "role_name": info["role_name"],
        "owner": info["owner"],
        "my_id": info["my_id"],
        "_meta": get_meta(),
    }
    return data


def apply_field(iface, field: str, value: Any) -> None:
    if field not in EDITABLE_FIELDS:
        raise DeviceConfigError(f"Поле '{field}' недоступно для редактирования")
    if field in NAME_MAX_BYTES:
        info = _get_owner_info(iface)
        owner = info["owner"]
        long_name = owner["long_name"]
        short_name = owner["short_name"]
        cleaned = validate_name(field, value)
        if field == "long_name":
            long_name = cleaned
            # Проверяем и второе имя, чтобы не отправить заведомо невалидный User.
            short_name = validate_name("short_name", short_name)
        else:
            short_name = cleaned
            long_name = validate_name("long_name", long_name)

        local_node = getattr(iface, "localNode", None)
        if local_node is None or not hasattr(local_node, "setOwner"):
            raise RuntimeError("local node unavailable")
        kwargs = {
            "long_name": long_name,
            "short_name": short_name,
            "is_licensed": bool(owner.get("is_licensed", False)),
        }
        if owner.get("is_unmessagable") is not None:
            kwargs["is_unmessagable"] = bool(owner["is_unmessagable"])
        local_node.setOwner(**kwargs)

        # Обновляем локальное представление, чтобы интерфейс сразу видел новые имена.
        try:
            my_id = info.get("my_id")
            node = iface.nodes.get(my_id) if getattr(iface, "nodes", None) else None
            if isinstance(node, dict):
                user = node.get("user")
                if not isinstance(user, dict):
                    user = {}
                    node["user"] = user
                user["longName"] = long_name
                user["shortName"] = short_name
        except Exception:
            pass
        return

    if field == "role":
        role_number = resolve_role(value)
        local_node = getattr(iface, "localNode", None)
        local_config = getattr(local_node, "localConfig", None) if local_node else None
        device_cfg = getattr(local_config, "device", None) if local_config else None
        if local_node is None or device_cfg is None:
            raise RuntimeError("local node config unavailable")
        old_config = DeviceConfigMsg()
        old_config.CopyFrom(device_cfg)
        try:
            device_cfg.role = role_number
            local_node.writeConfig("device")
        except Exception:
            device_cfg.CopyFrom(old_config)
            raise
        # Синхронизируем user.role в локальном словаре iface.nodes.
        try:
            my_id = _get_my_id(iface)
            node = iface.nodes.get(my_id) if getattr(iface, "nodes", None) else None
            if isinstance(node, dict):
                user = node.get("user")
                if isinstance(user, dict):
                    user["role"] = _role_name(role_number)
        except Exception:
            pass
        return

    raise DeviceConfigError(f"Поле '{field}' недоступно для редактирования")
