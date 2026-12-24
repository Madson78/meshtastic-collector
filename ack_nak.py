#!/usr/bin/env python3
"""
Модуль обработки ACK/NAK для Meshtastic коллектора
Отслеживает подтверждения доставки сообщений и обновляет статус в БД

Версия 1.2 - добавлена очистка pending для узлов
- Добавлена функция clear_pending_for_node(node_id) для очистки записей при удалении узла
"""

import time
import threading
from datetime import datetime
from typing import Dict, Any, Optional
from collections import defaultdict

# Глобальные переменные (устанавливаются при инициализации)
db = None
db_lock = None
iface_ref = None
interface_lock = None
ws_module = None
get_my_id_func = None
debug_packets = False
debug_outgoing = False

# Хранилище ожидающих ACK
# requestId -> {packet_id, dest, channel_id, message_id, sent_at, retry_count, registered_at}
_pending_acks: Dict[str, Dict[str, Any]] = {}
_pending_lock = threading.RLock()

# Статистика ACK/NAK
_ack_stats = {
    'total_sent': 0,
    'acks_received': 0,
    'naks_received': 0,
    'implicit_acks': 0,
    'timeouts': 0,
    'stale_cleaned': 0,      # Новая статистика: очищено устаревших записей
    'rejected_full': 0,      # Новая статистика: отклонено из-за переполнения
    'unmatched_acks': 0,     # ACK на пакеты, отправленные не через интерфейс
    'pending': 0
}
_stats_lock = threading.Lock()

# Настройки
ACK_TIMEOUT_SECONDS = 30      # Таймаут ожидания ACK
MAX_PENDING_LIFETIME = 120    # Максимальное время жизни записи в секундах (страховка)
MAX_TOTAL_PENDING = 500       # Максимальное количество ожидающих ACK записей
RETRY_ON_NAK = False          # Повторять отправку при NAK
MAX_RETRIES = 3               # Максимальное количество повторов
_retry_callback = None


def set_retry_callback(func):
    """Регистрирует функцию повторной отправки: func(ack_data, retry_count)."""
    global _retry_callback
    _retry_callback = func

# Флаг для остановки фоновых задач
_cleaner_running = True
_cleaner_thread = None


def init_ack_nak(deps: Dict[str, Any]) -> None:
    """
    Инициализация модуля ACK/NAK с зависимостями
    
    deps: {
        'db': ссылка на БД,
        'db_lock': блокировка БД,
        'iface_ref': ссылка на интерфейс,
        'interface_lock': блокировка интерфейса,
        'websocket': модуль WebSocket,
        'get_my_id': функция получения ID своей ноды,
        'debug_packets': флаг отладки пакетов,
        'debug_outgoing': флаг отладки исходящих
    }
    """
    global db, db_lock, iface_ref, interface_lock, ws_module
    global get_my_id_func, debug_packets, debug_outgoing
    
    db = deps.get('db')
    db_lock = deps.get('db_lock')
    iface_ref = deps.get('iface_ref')
    interface_lock = deps.get('interface_lock')
    ws_module = deps.get('websocket')
    get_my_id_func = deps.get('get_my_id')
    debug_packets = deps.get('debug_packets', False)
    debug_outgoing = deps.get('debug_outgoing', False)
    
    # Запускаем фоновый очиститель
    start_pending_cleaner()
    
    print("✅ ACK/NAK модуль инициализирован (v1.2 - добавлена очистка pending для узлов)")
    print(f"   - Таймаут ожидания: {ACK_TIMEOUT_SECONDS}с")
    print(f"   - Макс. время жизни: {MAX_PENDING_LIFETIME}с (страховка)")
    print(f"   - Макс. pending: {MAX_TOTAL_PENDING}")
    print(f"   - Повтор при NAK: {'вкл' if RETRY_ON_NAK else 'выкл'}")
    print(f"   - Макс. повторов: {MAX_RETRIES}")


def now() -> str:
    """Возвращает текущее время в ISO формате"""
    return datetime.now().isoformat(timespec='seconds')


def debug_print(msg: str, level: int = 1) -> None:
    """Отладочный вывод"""
    if debug_packets or debug_outgoing:
        print(f"[ACK/NAK] {msg}")


def get_db_connection():
    """Возвращает соединение с БД"""
    if db:
        return db
    return None


def register_pending_ack(request_id: str, packet_id: int, dest: str,
                         channel_id: str, message_id: int, retry_count: int = 0) -> bool:
    """
    Регистрирует отправленное сообщение для ожидания ACK
    
    Args:
        request_id: ID запроса от интерфейса
        packet_id: ID пакета в БД
        dest: получатель
        channel_id: ID канала
        message_id: ID сообщения в БД
    
    Returns:
        bool: True если зарегистрировано, False если превышен лимит
    """
    with _pending_lock:
        # Проверяем лимит
        if len(_pending_acks) >= MAX_TOTAL_PENDING:
            with _stats_lock:
                _ack_stats['rejected_full'] += 1
            
            print(f"[ACK/NAK] ⚠️ Предупреждение: слишком много pending записей ({len(_pending_acks)}), "
                  f"отклонена регистрация request_id={request_id}")
            return False
        
        _pending_acks[request_id] = {
            'packet_id': packet_id,
            'dest': dest,
            'channel_id': channel_id,
            'message_id': message_id,
            'sent_at': now(),
            'retry_count': retry_count,
            'registered_at': time.time()
        }
        
        with _stats_lock:
            _ack_stats['total_sent'] += 1
            _ack_stats['pending'] = len(_pending_acks)
    
    debug_print(f"📝 Зарегистрирован pending ACK: requestId={request_id}, packet_id={packet_id}, dest={dest}")
    return True


def unregister_pending_ack(request_id: str) -> Optional[Dict[str, Any]]:
    """Удаляет запись из ожидающих ACK"""
    with _pending_lock:
        return _pending_acks.pop(request_id, None)


def get_pending_ack(request_id: str) -> Optional[Dict[str, Any]]:
    """Возвращает информацию о pending ACK"""
    with _pending_lock:
        return _pending_acks.get(request_id)


def get_all_pending_acks() -> Dict[str, Dict[str, Any]]:
    """Возвращает копию всех pending ACK"""
    with _pending_lock:
        return _pending_acks.copy()


def get_pending_count() -> int:
    """Возвращает количество ожидающих ACK сообщений"""
    with _pending_lock:
        return len(_pending_acks)


def clear_pending_for_node(node_id: str) -> int:
    """
    Очищает все pending записи для указанного узла.
    Используется при удалении узла.
    
    Args:
        node_id: ID узла (получатель сообщений)
    
    Returns:
        int: количество очищенных записей
    """
    removed = 0
    with _pending_lock:
        to_remove = [
            rid for rid, data in _pending_acks.items()
            if data.get('dest') == node_id
        ]
        for rid in to_remove:
            _pending_acks.pop(rid, None)
            removed += 1
        
        if removed > 0:
            with _stats_lock:
                _ack_stats['pending'] = len(_pending_acks)
    
    if removed > 0:
        debug_print(f"🧹 Очищено {removed} pending записей для узла {node_id}")
        
        # Пытаемся обновить статус сообщений в БД
        for rid in to_remove:
            # Здесь можно обновить статус сообщений на 'NODE_DELETED'
            pass
    
    return removed


def clear_pending_for_nodes(node_ids: list) -> int:
    """
    Очищает все pending записи для списка узлов
    
    Args:
        node_ids: список ID узлов
    
    Returns:
        int: количество очищенных записей
    """
    total_removed = 0
    for node_id in node_ids:
        total_removed += clear_pending_for_node(node_id)
    return total_removed


def update_message_status_in_db(packet_id: int, status: str, error_reason: str = None) -> bool:
    """Обновляет статус сообщения в БД"""
    if not packet_id:
        return False
    
    conn = get_db_connection()
    if not conn:
        return False
    
    try:
        with db_lock if db_lock else threading.RLock():
            cursor = conn.cursor()
            if status == 'TIMEOUT':
                # Подтверждённое сообщение не должно понижаться до TIMEOUT,
                # если ретраи/таймаут сработали уже после доставки.
                cursor.execute("""
                    UPDATE messages 
                    SET delivery_status = ?, error_reason = ?
                    WHERE packet_id = ? AND delivery_status NOT IN ('ACK', 'DELIVERED')
                """, (status, error_reason, packet_id))
            else:
                cursor.execute("""
                    UPDATE messages 
                    SET delivery_status = ?, error_reason = ?
                    WHERE packet_id = ?
                """, (status, error_reason, packet_id))
            conn.commit()
            
            if debug_packets and cursor.rowcount > 0:
                debug_print(f"📊 Обновлён статус message {packet_id}: {status}")
            
            return cursor.rowcount > 0
    except Exception as e:
        print(f"[ACK/NAK ERROR] update_message_status_in_db: {e}")
        return False


def save_ack_to_db(packet_id: int, node_id: str, channel_id: str, 
                   status: str, error_reason: str = None, 
                   sent_at: str = None, acked_at: str = None) -> bool:
    """Сохраняет запись ACK/NAK в БД"""
    if not packet_id:
        return False
    
    conn = get_db_connection()
    if not conn:
        return False
    
    try:
        with db_lock if db_lock else threading.RLock():
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO message_acks (packet_id, node_id, channel_id, status, error_reason, sent_at, acked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                packet_id,
                node_id,
                channel_id,
                status,
                error_reason,
                sent_at or now(),
                acked_at or now()
            ))
            conn.commit()
            
            debug_print(f"💾 Сохранён {status} для packet_id={packet_id}")
            return True
    except Exception as e:
        print(f"[ACK/NAK ERROR] save_ack_to_db: {e}")
        return False


def _safe_json_for_log(value, max_len=1200):
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    if len(text) > max_len:
        return text[:max_len] + '…'
    return text


def _format_node_ref(raw, numeric=None):
    if raw is None or raw == '':
        if numeric is None:
            return None
        try:
            return f"!{int(numeric):08x}"
        except Exception:
            return str(numeric)
    if isinstance(raw, str):
        if raw.startswith('!'):
            return raw
        try:
            return f"!{int(raw, 16):08x}"
        except Exception:
            return raw
    try:
        return f"!{int(raw):08x}"
    except Exception:
        return str(raw)


def on_ack_nak(packet: Dict[str, Any]) -> None:
    """
    Обработчик ACK/NAK ответов от узлов.
    Вызывается при получении подтверждения или ошибки доставки.
    """
    try:
        decoded = packet.get('decoded', {}) or {}
        routing = decoded.get('routing', {}) or {}
        # requestId лежит в Data.requestId; в старых вариантах встречается и в routing.
        request_id = decoded.get('requestId')
        if request_id in (None, ''):
            request_id = routing.get('requestId')
        
        if not request_id:
            return
        
        # Проверяем наличие pending до определения статуса.
        if get_pending_ack(request_id) is None:
            # ACK на пакеты, отправленные не через этот интерфейс (например,
            # ретрансляцию другого клиента) — штатная ситуация, не ошибка.
            # В обычном логе оставляем только короткую метку со счётчиком.
            with _stats_lock:
                _ack_stats['unmatched_acks'] += 1
                unmatched = _ack_stats['unmatched_acks']
            # В обычном логе не шумим: счётчик доступен в статистике ACK,
            # подробности пишутся только при включённой отладке пакетов.
            debug_print(
                f"ACK без pending (всего: {unmatched}): request_id={request_id} "
                f"error_reason={routing.get('errorReason')} "
                f"from={_format_node_ref(packet.get('fromId') or packet.get('from'), packet.get('from'))} "
                f"to={_format_node_ref(packet.get('toId') or packet.get('to'), packet.get('to'))}"
            )
            debug_print(
                "[ACK2.8] "
                + _safe_json_for_log({
                    'event': 'unknown_request_id',
                    'request_id': request_id,
                    'error_reason': routing.get('errorReason'),
                    'from': _format_node_ref(packet.get('fromId') or packet.get('from'), packet.get('from')),
                    'to': _format_node_ref(packet.get('toId') or packet.get('to'), packet.get('to')),
                    'routing': routing,
                    'decoded_portnum': decoded.get('portnum'),
                    'packet_channel': packet.get('channel'),
                })
            )
            return
        
        # Определяем статус
        error_reason = routing.get('errorReason')
        raw_from_node = packet.get('fromId') or packet.get('from') or 0
        try:
            if isinstance(raw_from_node, str):
                from_node = int(raw_from_node.replace('!', ''), 16)
            else:
                from_node = int(raw_from_node or 0)
        except (ValueError, TypeError):
            from_node = 0
        my_id = get_my_id_func() if get_my_id_func else None
        
        # Нормализуем ID для сравнения
        if my_id and isinstance(my_id, str) and my_id.startswith('!'):
            my_num = int(my_id[1:], 16)
        else:
            my_num = my_id if isinstance(my_id, int) else 0
        
        # В protobuf Routing.Error значение NONE (0) может отсутствовать в
        # MessageToDict — это тоже успешный ACK.
        is_ack = error_reason in (None, '', 'NONE')
        if is_ack:
            if from_node == my_num or from_node == 0:
                status = 'IMPLICIT_ACK'
                status_text = '✅ ИМПЛИЦИТНЫЙ ACK'
                with _stats_lock:
                    _ack_stats['implicit_acks'] += 1
            else:
                status = 'ACK'
                status_text = '✅ ACK'
                with _stats_lock:
                    _ack_stats['acks_received'] += 1
        else:
            status = 'NAK'
            status_text = f'❌ NAK: {error_reason}'
            with _stats_lock:
                _ack_stats['naks_received'] += 1

        # IMPLICIT_ACK — только "отправлено в сеть, получателем не подтверждено".
        # Оставляем pending, чтобы поздний реальный ACK мог обновить статус до ACK.
        with _pending_lock:
            if request_id not in _pending_acks:
                print(f"[ACK2.8] request_id={request_id} уже снят с ожидания (таймаут)")
                return
            ack_data = dict(_pending_acks[request_id])
            if status == 'IMPLICIT_ACK':
                _pending_acks[request_id]['implicit_ack'] = True
                _pending_acks[request_id]['implicit_ack_at'] = time.time()
            else:
                _pending_acks.pop(request_id, None)

        # Диагностика 2.8: логируем факты без изменения поведения.
        print(
            "[ACK2.8] "
            + _safe_json_for_log({
                'request_id': request_id,
                'status': status,
                'error_reason': error_reason,
                'from': _format_node_ref(packet.get('fromId') or packet.get('from'), packet.get('from')),
                'to': _format_node_ref(packet.get('toId') or packet.get('to'), packet.get('to')),
                'packet_id': ack_data.get('packet_id'),
                'message_id': ack_data.get('message_id'),
                'pending_dest': ack_data.get('dest'),
                'pending_channel': ack_data.get('channel_id'),
                'pending_sent_at': ack_data.get('sent_at'),
                'routing': routing,
                'decoded_portnum': decoded.get('portnum'),
                'packet_channel': packet.get('channel'),
                'rx_snr': packet.get('rxSnr'),
                'rx_rssi': packet.get('rxRssi'),
                'hop_limit': packet.get('hopLimit'),
                'hop_start': packet.get('hopStart'),
            })
        )
        
        # Обновляем статус в таблице messages
        update_message_status_in_db(
            packet_id=ack_data.get('packet_id'),
            status=status,
            error_reason=error_reason if status == 'NAK' else None
        )
        
        # Сохраняем в таблицу message_acks
        if from_node:
            node_id = f"!{int(from_node) & 0xFFFFFFFF:08x}"
        else:
            raw_node = packet.get('fromId')
            node_id = str(raw_node) if raw_node else None
        
        save_ack_to_db(
            packet_id=ack_data.get('packet_id'),
            node_id=node_id,
            channel_id=ack_data.get('channel_id', ack_data.get('dest')),
            status=status,
            error_reason=error_reason if status == 'NAK' else None,
            sent_at=ack_data.get('sent_at'),
            acked_at=now()
        )
        
        # Запись уже забрана из pending в начале обработчика
        pending_count = get_pending_count()
        with _stats_lock:
            _ack_stats['pending'] = pending_count
        
        print(f"[{now()}] {status_text} для пакета {ack_data.get('packet_id')} -> {ack_data.get('dest')}")
        
        # Уведомляем через WebSocket
        if ws_module:
            try:
                ws_module.notify_message_status({
                    'packet_id': ack_data.get('packet_id'),
                    'message_id': ack_data.get('message_id'),
                    'status': status,
                    'error_reason': error_reason if status == 'NAK' else None,
                    'dest': ack_data.get('dest'),
                    'channel_id': ack_data.get('channel_id'),
                    'acked_at': now(),
                    'request_id': request_id,
                    'from': _format_node_ref(packet.get('fromId') or packet.get('from'), packet.get('from')),
                    'to': _format_node_ref(packet.get('toId') or packet.get('to'), packet.get('to')),
                })
            except Exception as e:
                debug_print(f"WebSocket notify error: {e}")
        
        # Обработка NAK с повтором
        if status == 'NAK' and RETRY_ON_NAK:
            retry_count = ack_data.get('retry_count', 0) + 1
            if retry_count <= MAX_RETRIES and _retry_callback:
                debug_print(f"🔄 Повторная отправка {retry_count}/{MAX_RETRIES} для {ack_data.get('dest')}")
                try:
                    _retry_callback(ack_data, retry_count)
                except Exception as e:
                    debug_print(f"❌ Ошибка повторной отправки: {e}")
            elif retry_count > MAX_RETRIES:
                debug_print(f"⚠️ Превышен лимит повторов ({MAX_RETRIES}) для {ack_data.get('dest')}")
                
    except Exception as e:
        print(f"[ACK/NAK ERROR] on_ack_nak: {e}")
        import traceback
        traceback.print_exc()


def check_timeout_pending_acks() -> int:
    """
    Проверяет и обрабатывает просроченные pending ACK
    
    Returns:
        Количество обработанных таймаутов
    """
    now_time = time.time()
    timeout_seconds = ACK_TIMEOUT_SECONDS
    timeouts_processed = 0
    
    with _pending_lock:
        # Создаём копию для итерации
        pending_copy = list(_pending_acks.items())
    
    for request_id, ack_data in pending_copy:
        registered_at = ack_data.get('registered_at', 0)
        is_implicit = bool(ack_data.get('implicit_ack'))
        limit = MAX_PENDING_LIFETIME if is_implicit else timeout_seconds
        if now_time - registered_at > limit:
            # Таймаут!
            with _pending_lock:
                # Проверяем ещё раз, не был ли уже удалён
                if request_id not in _pending_acks:
                    continue
                current = _pending_acks.get(request_id) or {}
                is_implicit = bool(current.get('implicit_ack'))
                if is_implicit and now_time - registered_at <= MAX_PENDING_LIFETIME:
                    continue
                removed = _pending_acks.pop(request_id, None)
            if not removed:
                continue
            if is_implicit:
                # Уже есть IMPLICIT_ACK («отправлено в сеть»). Не превращаем
                # в ошибку TIMEOUT — просто снимаем ожидание получателя.
                with _stats_lock:
                    _ack_stats['pending'] = len(_pending_acks)
                print(f"[{now()}] 📡 ACK получателя не пришёл для пакета {removed.get('packet_id')} -> {removed.get('dest')} "
                      f"(оставлен статус IMPLICIT_ACK)")
                continue
            if removed:
                # Обновляем статус в БД (доставленные сообщения не понижаем)
                if not update_message_status_in_db(
                    packet_id=removed.get('packet_id'),
                    status='TIMEOUT',
                    error_reason=f'No ACK received within {timeout_seconds}s'
                ):
                    continue

                with _stats_lock:
                    _ack_stats['timeouts'] += 1
                    _ack_stats['pending'] = len(_pending_acks)
                
                print(f"[{now()}] ⏰ ТАЙМАУТ ACK для пакета {removed.get('packet_id')} -> {removed.get('dest')}")
                
                # Уведомляем через WebSocket о таймауте
                if ws_module:
                    try:
                        ws_module.notify_message_status({
                            'packet_id': removed.get('packet_id'),
                            'message_id': removed.get('message_id'),
                            'status': 'TIMEOUT',
                            'error_reason': f'No ACK within {timeout_seconds}s',
                            'dest': removed.get('dest'),
                            'channel_id': removed.get('channel_id'),
                            'acked_at': now()
                        })
                    except Exception as e:
                        debug_print(f"WebSocket notify error: {e}")
                
                timeouts_processed += 1
    
    if timeouts_processed > 0 and debug_packets:
        debug_print(f"⏰ Обработано таймаутов: {timeouts_processed}")
    
    return timeouts_processed


def clean_stale_pending_acks() -> int:
    """
    Очищает "зависшие" записи, превысившие максимальное время жизни.
    Это страховочный механизм на случай, если обычный таймаут не сработал.
    
    Returns:
        Количество очищенных записей
    """
    now_time = time.time()
    stale_processed = 0
    
    with _pending_lock:
        # Находим записи, которые живут дольше MAX_PENDING_LIFETIME
        stale_ids = [
            request_id for request_id, data in _pending_acks.items()
            if now_time - data.get('registered_at', 0) > MAX_PENDING_LIFETIME
        ]
        
        for request_id in stale_ids:
            removed = _pending_acks.pop(request_id, None)
            if removed:
                stale_processed += 1
                if removed.get('implicit_ack'):
                    # Статус IMPLICIT_ACK уже сохранён; не перетираем его STALE.
                    print(f"[{now()}] 🧹 ОЧИСТКА STALE: IMPLICIT_ACK пакета {removed.get('packet_id')} -> {removed.get('dest')}")
                    continue
                
                # Логируем очистку
                print(f"[{now()}] 🧹 ОЧИСТКА STALE: пакет {removed.get('packet_id')} -> {removed.get('dest')} "
                      f"(жил > {MAX_PENDING_LIFETIME}с)")
                
                # Обновляем статус в БД (если ещё не обновлён)
                update_message_status_in_db(
                    packet_id=removed.get('packet_id'),
                    status='STALE',
                    error_reason=f'Stale pending record cleaned after {MAX_PENDING_LIFETIME}s'
                )
                
                # Уведомляем через WebSocket
                if ws_module:
                    try:
                        ws_module.notify_message_status({
                            'packet_id': removed.get('packet_id'),
                            'message_id': removed.get('message_id'),
                            'status': 'STALE',
                            'error_reason': f'Stale pending record cleaned',
                            'dest': removed.get('dest'),
                            'channel_id': removed.get('channel_id'),
                            'acked_at': now()
                        })
                    except Exception as e:
                        debug_print(f"WebSocket notify error: {e}")
        
        if stale_processed > 0:
            with _stats_lock:
                _ack_stats['stale_cleaned'] += stale_processed
                _ack_stats['pending'] = len(_pending_acks)
    
    if stale_processed > 0:
        print(f"[ACK/NAK] 🧹 Очищено устаревших pending записей: {stale_processed}")
    
    return stale_processed


def start_timeout_checker(interval_seconds: int = 5) -> threading.Thread:
    """
    Запускает фоновый поток для проверки таймаутов ACK
    
    Args:
        interval_seconds: интервал проверки в секундах
    
    Returns:
        поток-демон
    """
    def timeout_loop():
        while True:
            time.sleep(interval_seconds)
            try:
                if not _cleaner_running:
                    break
                check_timeout_pending_acks()
            except Exception as e:
                print(f"[ACK/NAK] Timeout checker error: {e}")
    
    thread = threading.Thread(target=timeout_loop, daemon=True, name="ACK-Timeout-Checker")
    thread.start()
    debug_print(f"⏰ Запущен проверщик таймаутов ACK (интервал: {interval_seconds}с)")
    return thread


def start_pending_cleaner(interval_seconds: int = 60) -> threading.Thread:
    """
    Запускает фоновый поток для очистки "зависших" pending записей.
    Это дополнительный страховочный механизм.
    
    Args:
        interval_seconds: интервал проверки в секундах (по умолчанию 60)
    
    Returns:
        поток-демон
    """
    global _cleaner_running, _cleaner_thread
    
    _cleaner_running = True
    
    def cleaner_loop():
        global _cleaner_running
        while _cleaner_running:
            time.sleep(interval_seconds)
            try:
                clean_stale_pending_acks()
            except Exception as e:
                print(f"[ACK/NAK] Pending cleaner error: {e}")
        
        debug_print("🧹 Очиститель pending записей остановлен")
    
    _cleaner_thread = threading.Thread(target=cleaner_loop, daemon=True, name="ACK-Pending-Cleaner")
    _cleaner_thread.start()
    debug_print(f"🧹 Запущен очиститель устаревших pending записей (интервал: {interval_seconds}с)")
    return _cleaner_thread


def stop_pending_cleaner():
    """Останавливает фоновый очиститель"""
    global _cleaner_running
    _cleaner_running = False
    debug_print("🧹 Остановка очистителя pending записей...")


def get_ack_stats() -> Dict[str, Any]:
    """Возвращает статистику ACK/NAK"""
    with _stats_lock:
        stats = _ack_stats.copy()
    
    with _pending_lock:
        stats['pending'] = len(_pending_acks)
        stats['pending_limit'] = MAX_TOTAL_PENDING
        stats['pending_usage_percent'] = round(len(_pending_acks) / MAX_TOTAL_PENDING * 100, 1) if MAX_TOTAL_PENDING > 0 else 0
        stats['pending_details'] = [
            {
                'request_id': rid,
                'packet_id': data.get('packet_id'),
                'dest': data.get('dest'),
                'waiting_seconds': int(time.time() - data.get('registered_at', 0)),
                'sent_at': data.get('sent_at')
            }
            for rid, data in _pending_acks.items()
        ]
    
    return stats


def reset_stats() -> None:
    """Сбрасывает статистику ACK/NAK"""
    with _stats_lock:
        _ack_stats.clear()
        _ack_stats.update({
            'total_sent': 0,
            'acks_received': 0,
            'naks_received': 0,
            'implicit_acks': 0,
            'timeouts': 0,
            'stale_cleaned': 0,
            'rejected_full': 0,
            'unmatched_acks': 0,
            'pending': 0
        })
    debug_print("📊 Статистика ACK/NAK сброшена")


def configure(timeout_seconds: int = None, retry_on_nak: bool = None, 
              max_retries: int = None, max_pending_lifetime: int = None,
              max_total_pending: int = None) -> None:
    """
    Изменяет конфигурацию модуля
    
    Args:
        timeout_seconds: таймаут ожидания ACK в секундах
        retry_on_nak: повторять ли отправку при NAK
        max_retries: максимальное количество повторов
        max_pending_lifetime: максимальное время жизни записи в секундах (страховка)
        max_total_pending: максимальное количество ожидающих записей
    """
    global ACK_TIMEOUT_SECONDS, RETRY_ON_NAK, MAX_RETRIES
    global MAX_PENDING_LIFETIME, MAX_TOTAL_PENDING
    
    if timeout_seconds is not None:
        ACK_TIMEOUT_SECONDS = timeout_seconds
        debug_print(f"⚙️ Таймаут ACK изменён на {ACK_TIMEOUT_SECONDS}с")
    
    if retry_on_nak is not None:
        RETRY_ON_NAK = retry_on_nak
        debug_print(f"⚙️ Повтор при NAK: {'вкл' if RETRY_ON_NAK else 'выкл'}")
    
    if max_retries is not None:
        MAX_RETRIES = max_retries
        debug_print(f"⚙️ Макс. повторов: {MAX_RETRIES}")
    
    if max_pending_lifetime is not None:
        MAX_PENDING_LIFETIME = max_pending_lifetime
        debug_print(f"⚙️ Макс. время жизни записи: {MAX_PENDING_LIFETIME}с")
    
    if max_total_pending is not None:
        MAX_TOTAL_PENDING = max_total_pending
        debug_print(f"⚙️ Макс. количество pending: {MAX_TOTAL_PENDING}")


def is_pending(packet_id: int) -> bool:
    """Проверяет, ожидается ли ACK для указанного packet_id"""
    with _pending_lock:
        for data in _pending_acks.values():
            if data.get('packet_id') == packet_id:
                return True
    return False


def clear_all_pending() -> int:
    """Очищает все pending записи (при отключении)"""
    with _pending_lock:
        count = len(_pending_acks)
        _pending_acks.clear()
        with _stats_lock:
            _ack_stats['pending'] = 0
    debug_print(f"🧹 Очищено {count} pending ACK записей")
    return count


# Для совместимости со старым кодом
def register_ack_callback(request_id: str, callback_data: Dict[str, Any]) -> bool:
    """Алиас для register_pending_ack"""
    return register_pending_ack(
        request_id=request_id,
        packet_id=callback_data.get('packet_id'),
        dest=callback_data.get('dest'),
        channel_id=callback_data.get('channel_id'),
        message_id=callback_data.get('message_id')
    )


def get_pending_summary() -> Dict[str, Any]:
    """
    Возвращает краткую сводку о pending записях для мониторинга
    
    Returns:
        dict: {count, oldest_age, newest_age, by_dest}
    """
    with _pending_lock:
        if not _pending_acks:
            return {'count': 0, 'oldest_age': 0, 'newest_age': 0, 'by_dest': {}}
        
        now_time = time.time()
        ages = [now_time - data.get('registered_at', now_time) for data in _pending_acks.values()]
        
        by_dest = defaultdict(int)
        for data in _pending_acks.values():
            dest = data.get('dest', 'unknown')
            by_dest[dest] += 1
        
        return {
            'count': len(_pending_acks),
            'oldest_age': max(ages) if ages else 0,
            'newest_age': min(ages) if ages else 0,
            'by_dest': dict(by_dest)
        }


if __name__ == '__main__':
    print("=" * 50)
    print("📨 ACK/NAK Module for Meshtastic Collector v1.2")
    print("=" * 50)
    print("Функции:")
    print("  - init_ack_nak(deps) - инициализация модуля")
    print("  - on_ack_nak(packet) - обработчик ACK/NAK")
    print("  - register_pending_ack() - регистрация ожидания ACK")
    print("  - get_ack_stats() - статистика ACK/NAK")
    print("  - get_pending_summary() - сводка о pending записях")
    print("  - configure() - настройка параметров")
    print("  - start_timeout_checker() - проверка таймаутов")
    print("  - start_pending_cleaner() - очистка устаревших записей")
    print("  - clear_pending_for_node(node_id) - очистка pending для узла (НОВОЕ!)")
    print("  - clear_pending_for_nodes(node_ids) - очистка для списка узлов (НОВОЕ!)")
    print("=" * 50)
    print("\n🔧 Новые возможности v1.2:")
    print("  ✅ Функция clear_pending_for_node(node_id) для очистки записей при удалении узла")
    print("  ✅ Функция clear_pending_for_nodes(node_ids) для массовой очистки")
    print("  ✅ Интеграция с системой удаления узлов")
