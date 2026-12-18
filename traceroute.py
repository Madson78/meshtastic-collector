#!/usr/bin/env python3
"""
Модуль обработки traceroute для Meshtastic коллектора
Правильное определение "нашего" запроса:
- НАШ = мы инициировали (есть запись в БД с from_id = my_id)
- ЧУЖОЙ = кто-то отправил запрос к нам или транзит

Версия 2.1 - форматирование traceroute в одну строку для логов
"""

import json
import threading
import time
from datetime import datetime, timedelta

# Глобальные переменные для связи с коллектором
db = None
db_lock = None
iface_ref = None
interface_lock = None
get_name_func = None
websocket_module = None
DEBUG_PACKETS = False

# Прошивка (PhoneAPI.cpp) отклоняет запросы TRACEROUTE_APP, отправленные
# с телефона чаще, чем раз в 30 секунд, и возвращает RATE_LIMIT_EXCEEDED.
# Поэтому ограничение повторяем на своей стороне, чтобы не тратить эфир.
TRACEROUTE_MIN_INTERVAL = 30.0
_last_traceroute_sent = 0.0
_traceroute_send_lock = threading.Lock()

def init_traceroute(db_instance, db_lock_instance, iface_ref_instance, interface_lock_instance, 
                    get_name_function, websocket_instance=None, debug_packets=False):
    """Инициализация модуля traceroute с передачей зависимостей"""
    global db, db_lock, iface_ref, interface_lock, get_name_func, websocket_module, DEBUG_PACKETS
    db = db_instance
    db_lock = db_lock_instance
    iface_ref = iface_ref_instance
    interface_lock = interface_lock_instance
    get_name_func = get_name_function
    websocket_module = websocket_instance
    DEBUG_PACKETS = debug_packets
    print("✅ Traceroute модуль инициализирован (v2.1)")

def now():
    """Возвращает текущее время в ISO формате"""
    return datetime.now().isoformat(timespec='seconds')

def get_name(node_id):
    """Получение имени узла"""
    if get_name_func:
        return get_name_func(node_id)
    return node_id

def notify_traceroute(trace_data):
    """Отправка уведомления через WebSocket"""
    if websocket_module:
        websocket_module.notify_traceroute(trace_data)

def debug_print_traceroute(level, msg):
    """Отладочный вывод для traceroute"""
    if DEBUG_PACKETS:
        print(f"[TRACE DEBUG] {msg}")

def get_my_id():
    """Получение ID нашей ноды"""
    with interface_lock:
        iface = iface_ref[0]
    
    if iface and iface.myInfo:
        return '!' + format(iface.myInfo.my_node_num, 'x')
    return None

def find_existing_traceroute(cur, from_id, to_id, timeout_seconds=60):
    """
    Ищет существующую запись traceroute, которая ожидает ответа.
    Возвращает ID записи или None.
    """
    cutoff_time = (datetime.now() - timedelta(seconds=timeout_seconds)).isoformat(timespec='seconds')
    
    existing = cur.execute("""
        SELECT id FROM traceroutes 
        WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
          AND (success = 0 OR hops = -1 OR route = '[]' OR route = '{}')
          AND ts > ?
        ORDER BY ts DESC LIMIT 1
    """, (from_id, to_id, to_id, from_id, cutoff_time)).fetchone()
    
    return existing[0] if existing else None

def format_traceroute_message(from_name, to_name, route_info, hops, snr_to=None, snr_from=None):
    """Форматирует сообщение traceroute в одну строку"""
    parts = []
    
    if route_info:
        parts.append(f"📡 {from_name} → {to_name}: {route_info}")
    else:
        parts.append(f"📡 {from_name} → {to_name}: {hops} хопов")
    
    if snr_to:
        parts.append(f"SNR ДО: {snr_to}")
    if snr_from:
        parts.append(f"SNR ОТ: {snr_from}")
    
    return " | ".join(parts)

def process_routing_app(packet, ts, from_id, to_id, decoded, cur):
    """
    Обработка ROUTING_APP пакетов (traceRouteResponse)
    """
    routing = decoded.get('routing', {})
    
    if 'traceRouteResponse' not in routing:
        return False
    
    trace = routing['traceRouteResponse']
    route = []
    for hop in trace.get('route', []):
        route.append('!' + format(hop, 'x'))
    
    full_route = []
    if from_id:
        full_route.append(from_id)
    full_route.extend(route)
    if to_id and to_id != from_id:
        full_route.append(to_id)
    
    hops_count = len(route)
    success = 1 if len(full_route) > 0 else 0
    
    my_id = get_my_id()
    
    is_our_request = False
    if my_id:
        if from_id == my_id:
            is_our_request = True
            debug_print_traceroute(2, f"Наш исходящий запрос к {to_id}")
        elif to_id == my_id:
            existing = find_existing_traceroute(cur, my_id, from_id)
            if existing:
                is_our_request = True
                debug_print_traceroute(2, f"Ответ на наш запрос от {from_id}")
    
    if is_our_request:
        existing = find_existing_traceroute(cur, from_id, to_id)
        if existing:
            cur.execute("""
                UPDATE traceroutes 
                SET route=?, hops=?, success=?, ts=?
                WHERE id=?
            """, (json.dumps(full_route), hops_count, success, ts, existing))
            debug_print_traceroute(2, f"Обновлен существующий traceroute (id={existing})")
        else:
            cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ts, from_id, to_id, json.dumps(full_route), hops_count, success))
            debug_print_traceroute(2, f"Создан новый traceroute (не нашли существующий)")
    else:
        cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, from_id, to_id, json.dumps(full_route), hops_count, success))
        debug_print_traceroute(2, f"Создан новый traceroute (чужой/входящий)")
    
    # Форматируем вывод в одну строку
    route_str = ' → '.join(full_route) if full_route else 'неудачно'
    print(f"[{ts}] 🔍 Traceroute: {get_name(from_id)} → {get_name(to_id)} | Маршрут: {route_str} | Хопов: {hops_count}")
    
    notify_traceroute({
        'ts': ts,
        'from_id': from_id,
        'to_id': to_id,
        'route': full_route,
        'hops': hops_count,
        'success': success
    })
    
    return True

def _hop_id(hop):
    """Нормализует номер узла из protobuf в формат '!xxxxxxxx'."""
    if isinstance(hop, str):
        return hop if hop.startswith('!') else f'!{hop}'
    return f'!{int(hop):x}'


def _build_route(start_id, hops, end_id):
    """Собирает путь start → промежуточные узлы → end."""
    route = []
    if start_id:
        route.append(start_id)
    for hop in hops:
        if hop and hop != start_id and hop != end_id:
            route.append(hop)
    if end_id and (not route or route[-1] != end_id):
        route.append(end_id)
    return route


def process_traceroute_app(packet, ts, from_id, to_id, decoded, cur):
    """
    Обработка TRACEROUTE_APP с правильным определением НАШЕГО запроса.

    route в ответе — путь инициатор → цель, routeBack — путь цель → инициатор.
    Раньше брался только один из них и второй получался зеркалом, из-за чего
    «ДО» и «ОТ» показывали один и тот же маршрут в разных направлениях.
    """
    my_id = get_my_id()
    
    is_our_request = False
    if my_id:
        if from_id == my_id:
            is_our_request = True
        elif to_id == my_id:
            existing = find_existing_traceroute(cur, my_id, from_id)
            if existing:
                is_our_request = True
    
    if 'traceroute' not in decoded:
        debug_print_traceroute(2, "Нет данных traceroute в decoded")
        return False
    
    traceroute_data = decoded['traceroute']
    # Ответ на запрос всегда содержит request_id (прошивка копирует его в
    # setReplyTo), а входящий запрос — нет. Без этой проверки любой входящий
    # запрос с прямым маршрутом помечался как успешный traceroute.
    is_response = bool(decoded.get('requestId'))
    
    raw_route = [_hop_id(hop) for hop in traceroute_data.get('route', [])]
    raw_route_back = [_hop_id(hop) for hop in traceroute_data.get('routeBack', [])]
    snr_to = traceroute_data.get('snrTowards', [])
    snr_from = traceroute_data.get('snrBack', [])
    
    # В ответе пакет идёт от цели к инициатору, поэтому исходные
    # «откуда → куда» — это to_id → from_id.
    if is_response:
        source_id, dest_id = to_id, from_id
    else:
        source_id, dest_id = from_id, to_id
    
    from_name = get_name(source_id)
    to_name = get_name(dest_id)
    
    if raw_route or raw_route_back:
        full_route_to = _build_route(source_id, raw_route, dest_id)
        if raw_route_back:
            full_route_from = _build_route(dest_id, raw_route_back, source_id)
        else:
            # Обратный путь не пришёл: показываем зеркало прямого.
            full_route_from = list(reversed(full_route_to))
        hops_count = max(0, len(full_route_to) - 2)
        route_to_str = ' → '.join(full_route_to) if full_route_to else 'неизвестно'
        route_from_str = ' → '.join(full_route_from) if full_route_from else 'неизвестно'
    else:
        full_route_to = [source_id, dest_id] if source_id and dest_id else []
        full_route_from = [dest_id, source_id] if source_id and dest_id else []
        hops_count = 0
        route_to_str = f"{from_name} → {to_name} (прямой)"
        route_from_str = f"{to_name} → {from_name} (прямой)"
    
    success = 1 if (is_response and len(full_route_to) > 0) else 0
    
    routing = decoded.get('routing') or {}
    error_reason = routing.get('errorReason') or decoded.get('errorReason')
    if error_reason and str(error_reason).upper() not in ('NONE', 'OK'):
        success = 0
        debug_print_traceroute(1, f"Traceroute с ошибкой: {error_reason}")
    
    if not full_route_to:
        print(f"[{ts}] 🔍 Traceroute: {from_name} → {to_name} | Маршрут не найден")
        return False
    
    route_obj = {
        'to': full_route_to,
        'from': full_route_from,
        'snr_to': snr_to,
        'snr_from': snr_from
    }
    
    if is_our_request:
        existing = find_existing_traceroute(cur, source_id, dest_id)
        
        if existing:
            cur.execute("""
                UPDATE traceroutes 
                SET from_id=?, to_id=?, route=?, hops=?, success=?, ts=?
                WHERE id=?
            """, (source_id, dest_id, json.dumps(route_obj), hops_count, success, ts, existing))
            debug_print_traceroute(2, f"✅ Обновлен существующий traceroute (id={existing})")
        else:
            cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ts, source_id, dest_id, json.dumps(route_obj), hops_count, success))
            debug_print_traceroute(2, "✅ Создан новый traceroute (не нашли существующий)")
    else:
        cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, source_id, dest_id, json.dumps(route_obj), hops_count, success))
        debug_print_traceroute(2, f"✅ СОЗДАНА НОВАЯ запись (чужой/входящий traceroute)")
    
    # Форматируем вывод в ОДНУ строку
    snr_to_str = f" | SNR ДО: {snr_to}" if snr_to else ""
    snr_from_str = f" | SNR ОТ: {snr_from}" if snr_from else ""
    hops_text = "прямой" if hops_count == 0 else f"{hops_count} хопов"
    kind_text = "ответ" if is_response else "запрос"
    
    print(f"[{ts}] 🔍 Traceroute ({kind_text}): {from_name} → {to_name} | "
          f"Маршрут ДО: {route_to_str} | Маршрут ОТ: {route_from_str} | "
          f"{hops_text}{snr_to_str}{snr_from_str}")
    
    notify_traceroute({
        'ts': ts,
        'from_id': source_id,
        'to_id': dest_id,
        'route': route_obj,
        'hops': hops_count,
        'success': success
    })
    
    return True


def process_packet(packet, ts, from_id, to_id, decoded, cur):
    """
    Основная функция обработки пакетов, связанных с traceroute.
    Вызывается из onReceive коллектора.
    """
    portnum = decoded.get('portnum', 'UNKNOWN')
    
    if portnum == 'ROUTING_APP':
        return process_routing_app(packet, ts, from_id, to_id, decoded, cur)
    elif portnum == 'TRACEROUTE_APP':
        return process_traceroute_app(packet, ts, from_id, to_id, decoded, cur)
    
    return False

def local_hop_limit(interface, fallback=7):
    """
    Возвращает настроенный hop limit ноды.
    Прошивка хранит hop_limit в 3 битах (0..7), поэтому значения больше 7
    недопустимы и на воздухе обрезаются до 0 — пакет фактически теряет TTL.
    """
    hop_limit = fallback
    try:
        lora = interface.localNode.localConfig.lora
        value = getattr(lora, 'hop_limit', None)
        if value is not None:
            hop_limit = int(value)
    except Exception:
        pass
    if hop_limit < 1:
        hop_limit = fallback
    return max(1, min(7, hop_limit))


def traceroute_cooldown_remaining():
    """Сколько секунд осталось до следующего разрешённого traceroute (0 — можно)."""
    with _traceroute_send_lock:
        elapsed = time.monotonic() - _last_traceroute_sent
    remaining = TRACEROUTE_MIN_INTERVAL - elapsed
    return remaining if remaining > 0 else 0.0


def send_traceroute_request(interface, dest, hop_limit=None, channel_index=0):
    """
    Отправка запроса traceroute к узлу.
    hop_limit по умолчанию берётся из настроек ноды и ограничивается 1..7.
    Возвращает True при успешной отправке.
    """
    global _last_traceroute_sent
    try:
        clean_dest = dest.replace('!', '')
        node_num = int(clean_dest, 16)
        hop_limit = local_hop_limit(interface) if hop_limit is None else max(1, min(7, int(hop_limit)))

        with _traceroute_send_lock:
            remaining = TRACEROUTE_MIN_INTERVAL - (time.monotonic() - _last_traceroute_sent)
            if remaining > 0:
                debug_print_traceroute(
                    1,
                    f"⏳ Traceroute к {dest} отложен: прошивка разрешает не чаще "
                    f"1 раза в {int(TRACEROUTE_MIN_INTERVAL)} с (осталось {remaining:.0f} с)",
                )
                return False
            _last_traceroute_sent = time.monotonic()

        debug_print_traceroute(1, f"Отправка traceroute к {dest} (nodeId={node_num}, hopLimit={hop_limit})")

        def send_async():
            try:
                from meshtastic import mesh_pb2, portnums_pb2
                r = mesh_pb2.RouteDiscovery()
                pkt = interface.sendData(
                    r,
                    destinationId=node_num,
                    portNum=portnums_pb2.PortNum.TRACEROUTE_APP,
                    wantResponse=True,
                    channelIndex=channel_index,
                    hopLimit=hop_limit,
                )
                if DEBUG_PACKETS:
                    node = (getattr(interface, 'nodes', {}) or {}).get(dest)
                    node_info = {}
                    if node:
                        node_info = {k: node.get(k) for k in ('num', 'channel', 'hopsAway', 'snr', 'lastHeard')}
                    debug_print_traceroute(
                        2,
                        f"[TRACE SEND] to={pkt.to:#x} id={pkt.id} ch={pkt.channel} "
                        f"hop_limit={pkt.hop_limit} want_response={pkt.decoded.want_response} "
                        f"pki_encrypted={pkt.pki_encrypted} port={pkt.decoded.portnum} node={node_info}",
                    )
                    try:
                        chans = getattr(interface.localNode, 'channels', None)
                        debug_print_traceroute(
                            2,
                            f"[TRACE SEND] local node={interface.myInfo.my_node_num:#x} "
                            f"channels={[(c.index, c.role) for c in (chans or [])]}",
                        )
                    except Exception as _e:
                        debug_print_traceroute(2, f"[TRACE SEND] channel dump failed: {_e}")
                debug_print_traceroute(1, f"✅ Traceroute отправлен к {dest}")
            except Exception as e:
                debug_print_traceroute(1, f"❌ Ошибка отправки traceroute: {e}")

        trace_thread = threading.Thread(target=send_async, daemon=True)
        trace_thread.start()
        return True

    except Exception as e:
        debug_print_traceroute(1, f"Ошибка подготовки traceroute: {e}")
        return False

def get_traceroute_history(cur, node_id=None, limit=50):
    """
    Получение истории traceroute из БД.
    """
    if node_id:
        rows = cur.execute("""
            SELECT * FROM traceroutes 
            WHERE to_id=? OR from_id=?
            ORDER BY ts DESC LIMIT ?
        """, (node_id, node_id, limit)).fetchall()
    else:
        rows = cur.execute("""
            SELECT * FROM traceroutes 
            ORDER BY ts DESC LIMIT ?
        """, (limit,)).fetchall()
    
    result = []
    for row in rows:
        route = row[4]
        if isinstance(route, str):
            try:
                route = json.loads(route)
            except Exception:
                pass
        
        result.append({
            'id': row[0],
            'ts': row[1],
            'from_id': row[2],
            'to_id': row[3],
            'route': route,
            'hops': row[5],
            'success': row[6] if len(row) > 6 else 1
        })
    
    return result

def clear_traceroutes(cur):
    """Очистка всех данных traceroute"""
    cur.execute("DELETE FROM traceroutes")
    return cur.rowcount

def format_traceroute_route(route_data):
    """
    Форматирует маршрут traceroute для отображения.
    Поддерживает как старый формат (список), так и новый (словарь с to/from).
    """
    if isinstance(route_data, dict):
        route_to = route_data.get('to', [])
        route_from = route_data.get('from', [])
        
        if route_to:
            return ' → '.join([get_name(node) or node for node in route_to])
        elif route_from:
            return ' → '.join([get_name(node) or node for node in route_from])
    elif isinstance(route_data, list):
        return ' → '.join([get_name(node) or node for node in route_data])
    
    return str(route_data)

def get_route_hops(route_data):
    """
    Возвращает количество хопов в маршруте.
    """
    if isinstance(route_data, dict):
        route_to = route_data.get('to', [])
        if route_to:
            return max(0, len(route_to) - 2)
        route_from = route_data.get('from', [])
        if route_from:
            return max(0, len(route_from) - 2)
    elif isinstance(route_data, list):
        return max(0, len(route_data) - 2)
    
    return -1
