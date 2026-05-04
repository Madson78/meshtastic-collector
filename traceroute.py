#!/usr/bin/env python3
"""
Модуль обработки traceroute для Meshtastic коллектора
Правильное определение "нашего" запроса:
- НАШ = мы инициировали (есть запись в БД с from_id = my_id)
- ЧУЖОЙ = кто-то отправил запрос к нам или транзит

Версия 2.0 - полная интеграция с коллектором
"""

import json
import threading
from datetime import datetime, timedelta

# Глобальные переменные для связи с коллектором
db = None
db_lock = None
iface_ref = None
interface_lock = None
get_name_func = None
websocket_module = None
DEBUG_PACKETS = False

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
    print("✅ Traceroute модуль инициализирован (v2.0)")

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
    # Ищем запись, созданную недавно, где from_id = наша нода, to_id = целевая
    # или наоборот, в зависимости от того, кто инициировал
    cutoff_time = (datetime.now() - timedelta(seconds=timeout_seconds)).isoformat(timespec='seconds')
    
    # Ищем записи, где мы инициировали запрос
    existing = cur.execute("""
        SELECT id FROM traceroutes 
        WHERE ((from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?))
          AND (success = 0 OR hops = -1 OR route = '[]' OR route = '{}')
          AND ts > ?
        ORDER BY ts DESC LIMIT 1
    """, (from_id, to_id, to_id, from_id, cutoff_time)).fetchone()
    
    return existing[0] if existing else None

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
    
    # Определяем, наш ли это запрос
    is_our_request = False
    if my_id:
        if from_id == my_id:
            is_our_request = True
            debug_print_traceroute(2, f"Наш исходящий запрос к {to_id}")
        elif to_id == my_id:
            # Ответ на наш запрос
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
    
    print(f"[{ts}] 🔍 Traceroute от {get_name(from_id)} к {get_name(to_id)}: "
          f"{' → '.join(full_route) if full_route else 'неудачно'} (ходов: {hops_count})")
    
    notify_traceroute({
        'ts': ts,
        'from_id': from_id,
        'to_id': to_id,
        'route': full_route,
        'hops': hops_count,
        'success': success
    })
    
    return True

def process_traceroute_app(packet, ts, from_id, to_id, decoded, cur):
    """
    Обработка TRACEROUTE_APP с правильным определением НАШЕГО запроса
    """
    print(f"[{ts}] 🔍 Получен TRACEROUTE_APP от {get_name(from_id)} к {get_name(to_id)}")
    
    my_id = get_my_id()
    if my_id:
        debug_print_traceroute(2, f"Моя нода: {my_id}")
    
    # Правильное определение: НАШ = мы отправили запрос
    is_our_request = False
    
    if my_id:
        if from_id == my_id:
            # Мы отправили запрос
            is_our_request = True
            debug_print_traceroute(2, f"📤 НАШ ИСХОДЯЩИЙ ЗАПРОС к {get_name(to_id)}")
        elif to_id == my_id:
            # Кто-то отправил запрос к нам - проверяем, не ответ ли это на наш запрос
            existing = find_existing_traceroute(cur, my_id, from_id)
            if existing:
                is_our_request = True
                debug_print_traceroute(2, f"📨 ОТВЕТ НА НАШ ЗАПРОС к {get_name(from_id)} (обновляем запись {existing})")
            else:
                debug_print_traceroute(2, f"📥 ВХОДЯЩИЙ ЗАПРОС от {get_name(from_id)} к НАМ (создаем новую запись)")
        else:
            debug_print_traceroute(2, f"🔄 ТРАНЗИТНЫЙ/ЧУЖОЙ traceroute")
    
    if 'traceroute' not in decoded:
        debug_print_traceroute(2, "Нет данных traceroute в decoded")
        return False
    
    traceroute_data = decoded['traceroute']
    route_data = traceroute_data.get('routeBack') or traceroute_data.get('route')
    
    if route_data:
        intermediate = [f"!{hop:x}" for hop in route_data]
        
        full_route_to = []
        if from_id:
            full_route_to.append(from_id)
        full_route_to.extend(intermediate)
        if to_id and to_id != from_id:
            full_route_to.append(to_id)
        
        full_route_from = []
        if to_id:
            full_route_from.append(to_id)
        full_route_from.extend(list(reversed(intermediate)))
        if from_id and from_id != to_id:
            full_route_from.append(from_id)
        
        hops_count = len(intermediate)
        
        print(f"[{ts}] 🔍 📍 Маршрут ДО: {' → '.join(full_route_to)} (ходов: {hops_count})")
        if full_route_from:
            print(f"[{ts}] 🔍 📍 Маршрут ОТ: {' → '.join(full_route_from)}")
    else:
        full_route_to = [from_id, to_id] if from_id and to_id else []
        full_route_from = [to_id, from_id] if from_id and to_id else []
        hops_count = 0
        print(f"[{ts}] 🔍 📍 Прямой маршрут: {from_id} ↔ {to_id} (0 хопов)")
    
    snr_to = traceroute_data.get('snrTowards', [])
    snr_from = traceroute_data.get('snrBack', [])
    
    if snr_to:
        print(f"[{ts}] 🔍 📡 SNR ДО: {snr_to}")
    if snr_from:
        print(f"[{ts}] 🔍 📡 SNR ОТ: {snr_from}")
    
    success = 1 if len(full_route_to) > 0 else 0
    
    if not full_route_to:
        print(f"[{ts}] 🔍 ❌ Маршрут не найден")
        return False
    
    route_obj = {
        'to': full_route_to,
        'from': full_route_from,
        'snr_to': snr_to,
        'snr_from': snr_from
    }
    
    if is_our_request:
        # НАШ запрос (исходящий или ответ) - ищем существующую запись
        existing = find_existing_traceroute(cur, from_id, to_id)
        
        if existing:
            cur.execute("""
                UPDATE traceroutes 
                SET route=?, hops=?, success=?, ts=?
                WHERE id=?
            """, (json.dumps(route_obj), hops_count, success, ts, existing))
            debug_print_traceroute(2, f"✅ Обновлен существующий traceroute (id={existing})")
        else:
            cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ts, from_id, to_id, json.dumps(route_obj), hops_count, success))
            debug_print_traceroute(2, "✅ Создан новый traceroute (не нашли существующий)")
    else:
        # ЧУЖОЙ/ВХОДЯЩИЙ/ТРАНЗИТНЫЙ запрос - ВСЕГДА создаем новую запись
        cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, from_id, to_id, json.dumps(route_obj), hops_count, success))
        debug_print_traceroute(2, f"✅ СОЗДАНА НОВАЯ запись (чужой/входящий traceroute)")
    
    print(f"[{ts}] 🔍 ✅ Traceroute сохранен в БД")
    
    notify_traceroute({
        'ts': ts,
        'from_id': from_id,
        'to_id': to_id,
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

def send_traceroute_request(interface, dest, hop_limit=8):
    """
    Отправка запроса traceroute к узлу.
    Возвращает True при успешной отправке.
    """
    try:
        clean_dest = dest.replace('!', '')
        node_num = int(clean_dest, 16)
        
        debug_print_traceroute(1, f"Отправка traceroute к {dest} (nodeId={node_num}, hopLimit={hop_limit})")
        
        def send_async():
            try:
                interface.sendTraceRoute(node_num, hop_limit)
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
            except:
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
        # Новый формат
        route_to = route_data.get('to', [])
        route_from = route_data.get('from', [])
        
        if route_to:
            return ' → '.join([get_name(node) or node for node in route_to])
        elif route_from:
            return ' → '.join([get_name(node) or node for node in route_from])
    elif isinstance(route_data, list):
        # Старый формат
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
