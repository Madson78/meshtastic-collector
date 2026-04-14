#!/usr/bin/env python3
"""
Модуль обработки traceroute для Meshtastic коллектора
Правильное определение "нашего" запроса:
- НАШ = мы инициировали (есть запись в БД с from_id = my_id)
- ЧУЖОЙ = кто-то отправил запрос к нам или транзит
"""

import json
import threading
from datetime import datetime, timedelta

# Глобальные переменные
db = None
db_lock = None
iface_ref = None
interface_lock = None
get_name_func = None
websocket_module = None

def init_traceroute(db_instance, db_lock_instance, iface_ref_instance, interface_lock_instance, get_name_function, websocket_instance=None):
    global db, db_lock, iface_ref, interface_lock, get_name_func, websocket_module
    db = db_instance
    db_lock = db_lock_instance
    iface_ref = iface_ref_instance
    interface_lock = interface_lock_instance
    get_name_func = get_name_function
    websocket_module = websocket_instance
    print("✅ Traceroute модуль инициализирован")

def now():
    return datetime.now().isoformat(timespec='seconds')

def get_name(node_id):
    if get_name_func:
        return get_name_func(node_id)
    return node_id

def notify_traceroute(trace_data):
    if websocket_module:
        websocket_module.notify_traceroute(trace_data)

def process_routing_app(packet, ts, from_id, to_id, decoded, cur):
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
    
    # Определяем ID нашей ноды
    with interface_lock:
        iface = iface_ref[0]
    
    my_id = None
    if iface and iface.myInfo:
        my_id = '!' + format(iface.myInfo.my_node_num, 'x')
    
    # Проверяем, есть ли в БД запись о нашем запросе к этому узлу
    is_our_request = False
    if my_id and to_id == my_id:
        # Это ответ от кого-то к нам - проверяем, отправляли ли мы запрос этому узлу
        existing = cur.execute("""
            SELECT id FROM traceroutes 
            WHERE from_id = ? AND to_id = ?
              AND (success = 0 OR hops = -1 OR route = '[]')
            ORDER BY ts DESC LIMIT 1
        """, (my_id, from_id)).fetchone()
        
        if existing:
            is_our_request = True
            print(f"[{ts}] 🔍 Это ОТВЕТ НА НАШ ЗАПРОС к {get_name(from_id)} (обновляем)")
        else:
            print(f"[{ts}] 🔍 Это ВХОДЯЩИЙ ЗАПРОС от {get_name(from_id)} к НАМ (создаем новую запись)")
    elif my_id and from_id == my_id:
        is_our_request = True
        print(f"[{ts}] 🔍 Это НАШ ИСХОДЯЩИЙ ЗАПРОС к {get_name(to_id)}")
    else:
        print(f"[{ts}] 🔍 Это ЧУЖОЙ/ТРАНЗИТНЫЙ traceroute")
    
    if is_our_request:
        # Ищем существующую запись
        existing = cur.execute("""
            SELECT id FROM traceroutes 
            WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)
            ORDER BY ts DESC LIMIT 1
        """, (from_id, to_id, to_id, from_id)).fetchone()
        
        if existing:
            cur.execute("""
                UPDATE traceroutes 
                SET route=?, hops=?, success=?, ts=?
                WHERE id=?
            """, (json.dumps(full_route), hops_count, success, ts, existing[0]))
            print(f"[{ts}] 🔍 ✅ Обновлен существующий traceroute (id={existing[0]})")
        else:
            cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ts, from_id, to_id, json.dumps(full_route), hops_count, success))
            print(f"[{ts}] 🔍 ✅ Создан новый traceroute")
    else:
        cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, from_id, to_id, json.dumps(full_route), hops_count, success))
        print(f"[{ts}] 🔍 ✅ Создан новый traceroute (чужой/входящий)")
    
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
    """Обработка TRACEROUTE_APP с правильным определением НАШЕГО запроса"""
    print(f"[{ts}] 🔍 Получен TRACEROUTE_APP от {get_name(from_id)} к {get_name(to_id)}")
    
    # Определяем ID нашей ноды
    with interface_lock:
        iface = iface_ref[0]
    
    my_id = None
    if iface and iface.myInfo:
        my_id = '!' + format(iface.myInfo.my_node_num, 'x')
        print(f"[{ts}] 🔍 Моя нода: {my_id}")
    
    # Правильное определение: НАШ = мы отправили запрос
    # Проверяем наличие в БД записи о нашем запросе к этому узлу
    is_our_request = False
    
    if my_id:
        if from_id == my_id:
            # Мы отправили запрос
            is_our_request = True
            print(f"[{ts}] 🔍 📤 НАШ ИСХОДЯЩИЙ ЗАПРОС к {get_name(to_id)}")
        elif to_id == my_id:
            # Кто-то отправил запрос к нам - проверяем, не ответ ли это на наш запрос
            # Ищем в БД запись, где мы отправляли запрос этому узлу (from_id = my_id, to_id = from_id)
            existing = cur.execute("""
                SELECT id FROM traceroutes 
                WHERE from_id = ? AND to_id = ?
                  AND (success = 0 OR hops = -1 OR route = '[]')
                ORDER BY ts DESC LIMIT 1
            """, (my_id, from_id)).fetchone()
            
            if existing:
                is_our_request = True
                print(f"[{ts}] 🔍 📨 ОТВЕТ НА НАШ ЗАПРОС к {get_name(from_id)} (обновляем запись {existing[0]})")
            else:
                print(f"[{ts}] 🔍 📥 ВХОДЯЩИЙ ЗАПРОС от {get_name(from_id)} к НАМ (создаем новую запись)")
        else:
            print(f"[{ts}] 🔍 🔄 ТРАНЗИТНЫЙ/ЧУЖОЙ traceroute")
    
    if 'traceroute' not in decoded:
        print(f"[{ts}] 🔍 Нет данных traceroute в decoded")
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
        # Для ответа: from_id и to_id могут быть перепутаны
        existing = cur.execute("""
            SELECT id FROM traceroutes 
            WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)
            ORDER BY ts DESC LIMIT 1
        """, (from_id, to_id, to_id, from_id)).fetchone()
        
        if existing:
            cur.execute("""
                UPDATE traceroutes 
                SET route=?, hops=?, success=?, ts=?
                WHERE id=?
            """, (json.dumps(route_obj), hops_count, success, ts, existing[0]))
            print(f"[{ts}] 🔍 ✅ Обновлен существующий traceroute (id={existing[0]})")
        else:
            cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (ts, from_id, to_id, json.dumps(route_obj), hops_count, success))
            print(f"[{ts}] 🔍 ✅ Создан новый traceroute (не нашли существующий)")
    else:
        # ЧУЖОЙ/ВХОДЯЩИЙ/ТРАНЗИТНЫЙ запрос - ВСЕГДА создаем новую запись
        cur.execute("""INSERT INTO traceroutes (ts, from_id, to_id, route, hops, success)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ts, from_id, to_id, json.dumps(route_obj), hops_count, success))
        print(f"[{ts}] 🔍 ✅ СОЗДАНА НОВАЯ запись (чужой/входящий traceroute)")
    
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
    portnum = decoded.get('portnum', 'UNKNOWN')
    
    if portnum == 'ROUTING_APP':
        return process_routing_app(packet, ts, from_id, to_id, decoded, cur)
    elif portnum == 'TRACEROUTE_APP':
        return process_traceroute_app(packet, ts, from_id, to_id, decoded, cur)
    
    return False
