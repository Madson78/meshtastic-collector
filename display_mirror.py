#!/usr/bin/env python3
"""Зеркало экрана локальной Meshtastic-ноды.

Прошивка 2.8+ умеет отдавать содержимое дисплея:

* ``AdminMessage.get_display_frame_request`` — запросить один кадр;
* ``AdminMessage.set_display_mirror`` — включить поток обновлений экрана.

Кадры приходят в ``FromRadio.display_frame`` (см. vendor/meshtastic/
mesh_interface.py, ветка ``meshtastic.displayframe``).  Модуль собирает
чанки, декодирует монохромный кадр (MONO_VLSB) или прямоугольник RGB565
и отдаёт готовый payload в WebSocket/HTTP API.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading
import time
from typing import Any, Callable, Dict, Optional

try:
    from pubsub import pub
except ImportError:  # pragma: no cover - зависит от окружения
    import pubsub.pub as pub

try:
    from meshtastic.protobuf import admin_pb2
except Exception:  # pragma: no cover - протобафы могут быть недоступны в тестах
    admin_pb2 = None

logger = logging.getLogger("display_mirror")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[display] %(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)

MONO_VLSB = 1
RGB565 = 2

MAX_FRAME_BYTES = 4 * 1024 * 1024
ASSEMBLY_TIMEOUT = 15.0
REARM_INTERVAL = 20.0
POLL_INTERVAL = 1.0
NO_CLIENTS_TIMEOUT = 60.0
MAINTAINER_TICK = 0.5

_lock = threading.RLock()
_assemblies: Dict[int, Dict[str, Any]] = {}
_latest_payload: Optional[Dict[str, Any]] = None
_last_payload_hash: Optional[str] = None
_force_broadcast = False
_last_frame_at = 0.0
_frames_received = 0

_mirror_enabled = False
_mirror_supported = True
_last_rearm = 0.0
_last_poll = 0.0
_no_clients_since: Optional[float] = None
_last_error_at = 0.0

_notifier: Optional[Callable[[Dict[str, Any]], None]] = None
_iface_provider: Optional[Callable[[], Any]] = None
_client_count_provider: Optional[Callable[[], int]] = None
_maintainer_thread: Optional[threading.Thread] = None

_state: Dict[str, Any] = {
    "width": 0,
    "height": 0,
    "format": 0,
    "frame_id": 0,
    "updated": "",
    "updated_ts": 0.0,
    "mirroring": False,
    "supported": False,
    "frames_received": 0,
}


def _timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _get_iface() -> Any:
    provider = _iface_provider
    if not provider:
        return None
    try:
        return provider()
    except Exception:
        return None


def _log_error(message: str) -> None:
    """Не спамим одинаковой ошибкой чаще раза в 30 секунд."""
    global _last_error_at
    now = time.time()
    if now - _last_error_at >= 30:
        _last_error_at = now
        logger.warning(message)


def _send_admin(message: Any, iface: Any = None) -> bool:
    if admin_pb2 is None:
        return False
    iface = iface or _get_iface()
    if iface is None:
        return False
    local_node = getattr(iface, "localNode", None)
    if local_node is None:
        return False
    try:
        # Для локальной ноды admin-команда обрабатывается прошивкой сразу;
        # ответ приходит отдельным FromRadio.display_frame, не AdminMessage.
        local_node._sendAdmin(message, wantResponse=False)
        return True
    except Exception as exc:
        _log_error(f"не удалось отправить admin-команду: {exc}")
        return False


def request_frame(iface: Any = None, force: bool = True) -> bool:
    """Запросить один полный кадр экрана.

    ``force=True`` гарантирует WebSocket-рассылку, даже если картинка
    не изменилась (нужно новому клиенту).
    """
    global _force_broadcast
    if admin_pb2 is None:
        return False
    message = admin_pb2.AdminMessage()
    message.get_display_frame_request = True
    ok = _send_admin(message, iface)
    if ok and force:
        with _lock:
            _force_broadcast = True
    return ok


def send_input_event(event_code: int = 20, kb_char: int = 0, touch_x: int = 0, touch_y: int = 0, iface: Any = None) -> bool:
    """Отправить InputEvent на устройство (эмуляция кнопки/экрана).

    Используется для переключения экранов ноды из UI зеркала.
    По умолчанию event_code=20 (RIGHT) — короткое действие переключения экрана;
    SELECT(10) на некоторых устройствах трактуется как долгое нажатие/меню.
    """
    if admin_pb2 is None:
        return False
    try:
        event_code = int(event_code)
    except Exception:
        event_code = 10
    message = admin_pb2.AdminMessage()
    inp = message.send_input_event
    inp.event_code = event_code
    if kb_char:
        inp.kb_char = int(kb_char)
    if touch_x:
        inp.touch_x = int(touch_x)
    if touch_y:
        inp.touch_y = int(touch_y)
    return _send_admin(message, iface)


def _send_mirror(enabled: bool, iface: Any = None) -> bool:
    if admin_pb2 is None:
        return False
    message = admin_pb2.AdminMessage()
    message.set_display_mirror = bool(enabled)
    return _send_admin(message, iface)


def set_mirror_enabled(enabled: bool, iface: Any = None) -> bool:
    """Включить/выключить поток обновлений экрана."""
    global _mirror_enabled, _last_rearm, _last_poll, _no_clients_since
    enabled = bool(enabled)
    iface = iface or _get_iface()
    now = time.time()

    with _lock:
        _mirror_enabled = enabled
        _state["mirroring"] = enabled
        _last_rearm = now if enabled else 0.0
        _last_poll = now if enabled else 0.0
        _no_clients_since = None

    if enabled:
        ok = _send_mirror(True, iface)
        # Сразу показываем текущий экран, не дожидаясь ближайшего redraw.
        request_frame(iface)
        logger.info("зеркало экрана включено")
        return ok

    _send_mirror(False, iface)
    logger.info("зеркало экрана выключено")
    return True


def is_mirroring() -> bool:
    with _lock:
        return _mirror_enabled


def get_state() -> Dict[str, Any]:
    """Снимок состояния для HTTP API / первичной отрисовки страницы."""
    with _lock:
        state = dict(_state)
        state["frame"] = _latest_payload
        state["mirroring"] = _mirror_enabled
        state["supported"] = bool(_state["width"] and _state["height"])
        state["frames_received"] = _frames_received
        return state


def _new_assembly(frame: Any) -> Dict[str, Any]:
    total = int(frame.total_size)
    return {
        "frame_id": int(frame.frame_id),
        "width": int(frame.width),
        "height": int(frame.height),
        "format": int(frame.format),
        "total": total,
        "buffer": bytearray(total),
        "chunks": [],
        "rect": (
            int(frame.rect_x),
            int(frame.rect_y),
            int(frame.rect_width),
            int(frame.rect_height),
        ),
        "palette": int(frame.palette_signature),
        "started": time.time(),
    }


def _is_complete(chunks: list, total: int) -> bool:
    if not chunks:
        return False
    chunks = sorted(chunks)
    end = 0
    for start, stop in chunks:
        if start > end:
            return False
        if stop > end:
            end = stop
        if end >= total:
            return True
    return end >= total


def _format_name(fmt: int) -> str:
    if fmt == MONO_VLSB:
        return "MONO_VLSB"
    if fmt == RGB565:
        return "RGB565"
    return f"FORMAT_{fmt}"


def _finalize(assembly: Dict[str, Any]) -> Dict[str, Any]:
    width = assembly["width"]
    height = assembly["height"]
    fmt = assembly["format"]
    frame_id = assembly["frame_id"]
    buffer = bytes(assembly["buffer"])
    updated = _timestamp()

    payload: Dict[str, Any] = {
        "width": width,
        "height": height,
        "format": _format_name(fmt),
        "format_id": fmt,
        "frame_id": frame_id,
        "updated": updated,
        "palette": assembly["palette"],
        "rect": None,
    }

    if fmt == MONO_VLSB:
        expected = max(1, (width * height + 7) // 8)
        # SSD1306: byte index = x + (y // 8) * width, bit = y % 8.
        if len(buffer) < expected:
            buffer = buffer + bytes(expected - len(buffer))
        elif len(buffer) > expected:
            buffer = buffer[:expected]
        payload["pixels"] = base64.b64encode(buffer).decode("ascii")
    else:
        rect_x, rect_y, rect_w, rect_h = assembly["rect"]
        if rect_w <= 0:
            rect_w = max(0, width - rect_x)
        if rect_h <= 0:
            rect_h = max(0, height - rect_y)
        payload["rect"] = [rect_x, rect_y, rect_w, rect_h]
        payload["data"] = base64.b64encode(buffer).decode("ascii")

    return payload


def _payload_hash(payload: Dict[str, Any]) -> str:
    digest = hashlib.sha1()
    digest.update(str(payload.get("width", 0)).encode())
    digest.update(b",")
    digest.update(str(payload.get("height", 0)).encode())
    digest.update(b",")
    digest.update(str(payload.get("format_id", 0)).encode())
    digest.update(b",")
    if payload.get("pixels"):
        digest.update(payload["pixels"].encode())
    if payload.get("data"):
        digest.update(str(payload.get("rect")).encode())
        digest.update(payload["data"].encode())
    return digest.hexdigest()


def on_display_frame(frame: Any = None, interface: Any = None, **_: Any) -> None:
    """Callback pubsub-топика ``meshtastic.displayframe``."""
    global _latest_payload, _last_payload_hash, _last_frame_at, _frames_received
    global _force_broadcast
    if frame is None:
        return

    try:
        frame_id = int(frame.frame_id)
        total = int(frame.total_size)
        if total <= 0 or total > MAX_FRAME_BYTES:
            return
        if not (0 <= int(frame.offset) <= total):
            return
    except Exception as exc:
        _log_error(f"некорректный кадр экрана: {exc}")
        return

    now = time.time()
    payload: Optional[Dict[str, Any]] = None
    force_broadcast = False

    with _lock:
        # Старые недособранные кадры не нужны.
        stale = [
            key for key, item in _assemblies.items()
            if now - item["started"] > ASSEMBLY_TIMEOUT
        ]
        for key in stale:
            _assemblies.pop(key, None)

        assembly = _assemblies.get(frame_id)
        if (
            assembly is None
            or assembly["total"] != total
            or assembly["width"] != int(frame.width)
            or assembly["height"] != int(frame.height)
            or assembly["format"] != int(frame.format)
        ):
            assembly = _new_assembly(frame)
            _assemblies[frame_id] = assembly

        data = bytes(frame.data)
        offset = int(frame.offset)
        if offset + len(data) > total:
            return
        assembly["buffer"][offset:offset + len(data)] = data
        assembly["chunks"].append((offset, offset + len(data)))

        _last_frame_at = now
        _frames_received += 1

        if _is_complete(assembly["chunks"], total):
            _assemblies.pop(frame_id, None)
            payload = _finalize(assembly)
            force_broadcast = _force_broadcast
            _force_broadcast = False

        if payload is not None:
            _latest_payload = payload
            _state.update({
                "width": payload["width"],
                "height": payload["height"],
                "format": payload["format_id"],
                "frame_id": payload["frame_id"],
                "updated": payload["updated"],
                "updated_ts": now,
                "supported": True,
                "frames_received": _frames_received,
            })

    if payload is None:
        return

    digest = _payload_hash(payload)
    with _lock:
        if digest == _last_payload_hash and not force_broadcast:
            return
        _last_payload_hash = digest

    notifier = _notifier
    if notifier:
        try:
            notifier(payload)
        except Exception as exc:
            _log_error(f"ошибка отправки кадра в WebSocket: {exc}")


def on_interface_ready() -> None:
    """Вызывается после подключения/переподключения к ноде."""
    global _last_rearm, _last_poll
    with _lock:
        enabled = _mirror_enabled
    if not enabled:
        return
    iface = _get_iface()
    if iface is None:
        return
    _send_mirror(True, iface)
    request_frame(iface)
    now = time.time()
    with _lock:
        _last_rearm = now
        _last_poll = now


def on_interface_lost() -> None:
    """Сбрасываем недособранные кадры при потере связи."""
    with _lock:
        _assemblies.clear()


def _maintainer_loop() -> None:
    """Держим поток зеркала включённым и добираем кадр, если экран статичен."""
    global _last_rearm, _last_poll, _no_clients_since
    while True:
        time.sleep(MAINTAINER_TICK)
        try:
            with _lock:
                enabled = _mirror_enabled
            if not enabled:
                _no_clients_since = None
                continue

            now = time.time()
            clients = None
            if _client_count_provider:
                try:
                    clients = int(_client_count_provider())
                except Exception:
                    clients = None

            if clients is not None:
                if clients <= 0:
                    if _no_clients_since is None:
                        _no_clients_since = now
                    elif now - _no_clients_since >= NO_CLIENTS_TIMEOUT:
                        logger.info("нет подключённых клиентов — выключаю зеркало")
                        set_mirror_enabled(False)
                        continue
                else:
                    _no_clients_since = None

            with _lock:
                needs_rearm = now - _last_rearm >= REARM_INTERVAL
                needs_poll = (
                    now - _last_frame_at >= POLL_INTERVAL
                    and now - _last_poll >= POLL_INTERVAL
                )

            if needs_rearm:
                _send_mirror(True)
                _last_rearm = now
            if needs_poll:
                request_frame(force=False)
                _last_poll = now
        except Exception as exc:
            _log_error(f"ошибка фонового зеркала: {exc}")


def init_display_mirror(deps: Dict[str, Any]) -> None:
    """Инициализация модуля и подписка на кадры прошивки."""
    global _notifier, _iface_provider, _client_count_provider, _maintainer_thread
    _notifier = deps.get("notify")
    _iface_provider = deps.get("get_iface")
    _client_count_provider = deps.get("client_count")

    try:
        pub.subscribe(on_display_frame, "meshtastic.displayframe")
    except Exception as exc:
        logger.warning(f"не удалось подписаться на кадры экрана: {exc}")

    if _maintainer_thread is None or not _maintainer_thread.is_alive():
        _maintainer_thread = threading.Thread(
            target=_maintainer_loop,
            name="display-mirror",
            daemon=True,
        )
        _maintainer_thread.start()

    logger.info("модуль зеркала экрана инициализирован")
