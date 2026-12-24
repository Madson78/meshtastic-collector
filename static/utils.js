// ==================== УТИЛИТЫ (utils.js) ====================
// Вспомогательные функции, используемые во всех модулях
// Редко изменяемый модуль

/**
 * Экранирует HTML-спецсимволы для безопасного отображения
 * @param {string} s - строка для экранирования
 * @returns {string} экранированная строка
 */
function escapeHtml(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

/** Экранирование для значений HTML-атрибутов. */
function escapeHtmlAttr(s) {
    if (s === null || s === undefined) return '';
    return String(s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

/** Экранирование данных, вставляемых в JS-строку внутри HTML-атрибута. */
function escapeJsString(s) {
    if (s === null || s === undefined) return '';
    return String(s)
        .replace(/\\/g, '\\\\').replace(/'/g, "\\'")
        .replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/\r/g, '\\r').replace(/\n/g, '\\n');
}

/**
 * Проверка, что числовое значение присутствует (0 — валидное значение).
 * @param {*} value
 * @returns {boolean}
 */
function hasNodeValue(value) {
    return value !== null && value !== undefined && Number.isFinite(Number(value));
}

/**
 * Длина строки в байтах UTF-8 (лимит Meshtastic считается в байтах).
 * @param {string} s - строка
 * @returns {number} количество байт UTF-8
 */
function utf8ByteLength(s) {
    if (s === null || s === undefined) return 0;
    const str = String(s);
    let bytes = 0;
    for (let i = 0; i < str.length; i++) {
        const code = str.charCodeAt(i);
        if (code < 0x80) {
            bytes += 1;
        } else if (code < 0x800) {
            bytes += 2;
        } else if (code >= 0xD800 && code <= 0xDBFF && i + 1 < str.length) {
            const next = str.charCodeAt(i + 1);
            if (next >= 0xDC00 && next <= 0xDFFF) {
                bytes += 4;
                i++;
            } else {
                bytes += 3;
            }
        } else {
            bytes += 3;
        }
    }
    return bytes;
}

/**
 * Обрезает строку до заданного количества байт UTF-8 без разрыва символа.
 * @param {string} s - строка
 * @param {number} maxBytes - максимальное количество байт
 * @returns {string} обрезанная строка
 */
function truncateToUtf8Bytes(s, maxBytes) {
    if (s === null || s === undefined) return '';
    const str = String(s);
    if (utf8ByteLength(str) <= maxBytes) return str;
    let out = '';
    let bytes = 0;
    for (const ch of str) {
        const cp = ch.codePointAt(0);
        const chBytes = cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
        if (bytes + chBytes > maxBytes) break;
        out += ch;
        bytes += chBytes;
    }
    return out;
}

/**
 * Форматирует timestamp в человекочитаемый вид (например, "5м назад")
 * @param {string} timestamp - ISO timestamp
 * @returns {string} отформатированная строка
 */
function ago(timestamp) {
    if (!timestamp) return 'никогда';
    const now = new Date();
    const ts = new Date(timestamp);
    const diff = Math.floor((now - ts) / 1000);
    
    if (diff < 60) return diff + 'с назад';
    if (diff < 3600) return Math.floor(diff / 60) + 'м назад';
    if (diff < 86400) return Math.floor(diff / 3600) + 'ч назад';
    return Math.floor(diff / 86400) + 'д назад';
}

/**
 * Проверяет, онлайн ли узел (активен в течение последнего часа)
 * @param {string} timestamp - ISO timestamp последнего появления
 * @returns {boolean} true если онлайн
 */
function isOnline(timestamp) {
    if (!timestamp) return false;
    const now = new Date();
    const ts = new Date(timestamp);
    const diff = (now - ts) / 1000;
    return diff < 3600;
}

/**
 * Возвращает полное отображаемое имя узла
 * @param {string} nodeId - ID узла
 * @returns {string} полное имя для отображения
 */
function getFullDisplayName(nodeId) {
    if (!nodeId) return '?';
    const details = window.nodeDetails ? window.nodeDetails[nodeId] : null;
    if (!details) return nodeId;
    if (details.shortName && details.longName && details.longName !== details.shortName) {
        return `${details.longName} (${details.shortName})`;
    }
    return details.longName || nodeId;
}

/**
 * Возвращает короткое отображаемое имя узла
 * @param {string} nodeId - ID узла
 * @returns {string} короткое имя для отображения
 */
function getShortDisplayName(nodeId) {
    if (!nodeId) return '?';
    const details = window.nodeDetails ? window.nodeDetails[nodeId] : null;
    if (!details) return nodeId.slice(-4);
    if (details.shortName) return details.shortName;
    return details.longName || nodeId.slice(-4);
}

/**
 * Возвращает HTML-бейдж роли узла
 * @param {string} role - роль узла (CLIENT, ROUTER, REPEATER и т.д.)
 * @returns {string} HTML строку с бейджем
 */
function getRoleBadge(role) {
    if (!role) role = 'CLIENT';
    const roleClass = `role-${role.toLowerCase().replace('_', '-')}`;
    let roleName = role;
    if (role === 'CLIENT_MUTE') roleName = 'CLIENT🔇';
    return `<span class="role-badge ${roleClass}">${roleName}</span>`;
}

/**
 * Возвращает HTML-бейдж количества хопов
 * @param {number} hops - количество хопов
 * @returns {string} HTML строку с бейджем
 */
function getHopsBadge(hops) {
    if (hops === 0) {
        return '<span class="hops-badge direct">📡 прямое</span>';
    } else if (hops === 1) {
        return '<span class="hops-badge one">📡 1 хоп</span>';
    } else {
        return '<span class="hops-badge multi">📡 ' + hops + ' хопов</span>';
    }
}

/**
 * Человекочитаемый PKI-статус узла.
 * @param {string} status - verified | changed | old_firmware | none
 * @param {boolean} hasKey - известен ли публичный ключ узла
 * @returns {string} описание статуса
 */
function pkiStatusLabel(status, hasKey) {
    if (!status || status === 'none') {
        return hasKey ? '🔑 ключ известен' : '— ключ неизвестен';
    }
    if (status === 'verified') return '✅ ключ подтверждён';
    if (status === 'changed') return '⚠️ ключ изменился';
    if (status === 'old_firmware') return '⚠️ прошивка < 2.5';
    return String(status);
}

/**
 * Возвращает ID текущего выбранного чата/канала
 * @returns {string} ID текущего назначения
 */
function getCurrentDestination() {
    const activeNode = document.querySelector('.node-item.active');
    if (activeNode && activeNode.dataset.id !== undefined) {
        const id = activeNode.dataset.id;
        if (id === '') return 'broadcast';
        return id;
    }
    return 'broadcast';
}

/**
 * Возвращает имя канала по индексу
 * @param {number} channelIndex - индекс канала
 * @returns {string} имя канала
 */
function getChannelName(channelIndex) {
    const channelsList = window.channelsList || [];
    const channel = channelsList.find(ch => ch.index == channelIndex);
    return channel ? channel.name : `канал ${channelIndex}`;
}

/**
 * Двузначное число с ведущим нулём.
 * @param {number} n - число
 * @returns {string}
 */
function pad2(n) {
    return String(n).padStart(2, '0');
}

/**
 * Форматирует дату/время в понятный вид «чч.мм.сс дд.мм.гггг».
 * Понимает ISO-строки (с часовым поясом и без), Date и Unix-время в мс.
 * @param {string|number|Date} value - дата/время
 * @returns {string} отформатированная строка
 */
function formatDateTime(value) {
    if (value === null || value === undefined || value === '') return '';

    if (value instanceof Date) {
        if (isNaN(value.getTime())) return '';
        return `${pad2(value.getHours())}.${pad2(value.getMinutes())}.${pad2(value.getSeconds())} `
            + `${pad2(value.getDate())}.${pad2(value.getMonth() + 1)}.${value.getFullYear()}`;
    }

    if (typeof value === 'number') {
        const date = new Date(value);
        return isNaN(date.getTime()) ? String(value) : formatDateTime(date);
    }

    const str = String(value).trim();
    // Уже в нужном формате
    if (/^\d{2}\.\d{2}\.\d{2} \d{2}\.\d{2}\.\d{4}$/.test(str)) {
        return str;
    }

    // ISO без часового пояса: «2026-12-13T12:10:19» — берём как есть,
    // без пересчёта, чтобы не сдвигать локальное время.
    const hasTimezone = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(str);
    const iso = str.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/);
    if (iso && !hasTimezone) {
        return `${iso[4]}.${iso[5]}.${iso[6] || '00'} ${iso[3]}.${iso[2]}.${iso[1]}`;
    }

    // ISO с часовым поясом — пересчитываем в локальное время
    const date = new Date(str);
    if (!isNaN(date.getTime())) return formatDateTime(date);
    return str;
}

/**
 * Форматирует Unix-время в строку
 * @param {number} epochSeconds - время в секундах
 * @returns {string} отформатированная строка
 */
function formatUnixTime(epochSeconds) {
    if (!epochSeconds || epochSeconds <= 0) return '';
    return formatDateTime(Number(epochSeconds) * 1000);
}

/**
 * Обрезает длинный текст до указанной длины
 * @param {string} text - исходный текст
 * @param {number} maxLength - максимальная длина
 * @returns {string} обрезанный текст с многоточием
 */
function truncateText(text, maxLength = 100) {
    if (!text) return '';
    if (text.length <= maxLength) return text;
    return text.substring(0, maxLength - 3) + '...';
}

/**
 * Копирует текст в буфер обмена
 * @param {string} text - текст для копирования
 * @returns {Promise<boolean>} успех операции
 */
async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch (err) {
        console.error('Failed to copy:', err);
        return false;
    }
}

/**
 * Задерживает выполнение (sleep)
 * @param {number} ms - миллисекунды
 * @returns {Promise} Promise, который разрешится через указанное время
 */
function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

/**
 * Проверяет, пролистан ли контейнер до нижнего края (последнего сообщения).
 * @param {HTMLElement} el - прокручиваемый контейнер
 * @param {number} [threshold=30] - допуск в пикселях
 * @returns {boolean}
 */
function isScrolledToBottom(el, threshold) {
    if (!el) return true;
    const tol = (typeof threshold === 'number') ? threshold : 30;
    const scrollHeight = el.scrollHeight || 0;
    const scrollTop = el.scrollTop || 0;
    const clientHeight = el.clientHeight || 0;
    return (scrollHeight - scrollTop - clientHeight) <= tol;
}

// Служебные (технические) узлы, которые не показываем в списке узлов.
const IGNORED_SERVICE_NODE_IDS = new Set(['!00000001']);

function isIgnoredServiceNode(nodeId) {
    if (!nodeId) return false;
    return IGNORED_SERVICE_NODE_IDS.has(String(nodeId).trim().toLowerCase());
}

/**
 * Представление статуса доставки исходящего сообщения (иконка/подпись/класс).
 */
function deliveryStatusView(status, errorReason) {
    const value = String(status || 'SENT').toUpperCase();
    switch (value) {
        case 'SENDING':
            return { icon: '⏳', title: 'Отправляется...', className: '' };
        case 'ACK':
        case 'DELIVERED':
            return { icon: '✅', title: 'Подтверждено получателем', className: 'msg-delivered' };
        case 'IMPLICIT_ACK':
            return { icon: '📡', title: 'Отправлено в сеть, получателем не подтверждено', className: '' };
        case 'NAK':
            return { icon: '❌', title: errorReason ? `Не подтверждено: ${errorReason}` : 'Не подтверждено (NAK)', className: 'msg-failed' };
        case 'TIMEOUT':
            return { icon: '⏰', title: errorReason || 'Нет подтверждения (таймаут)', className: 'msg-failed' };
        case 'FAILED':
            return { icon: '❌', title: errorReason || 'Ошибка доставки', className: 'msg-failed' };
        case 'SENT':
        default:
            return { icon: '📤', title: 'Отправлено (ожидание подтверждения)', className: '' };
    }
}

/**
 * Подпись узла-ретранслятора по младшему байту MeshPacket.relayNode.
 * Точный ID ретранслятора неизвестен, поэтому имя подбирается как лучшая
 * догадка по NodeDB: (node.num & 0xFF) == relay, не своя нода, lastHeard != 0,
 * сортировка по hopsAway (неизвестные — в конце), затем по lastHeard (новее выше).
 */
function relayNodeLabel(relayNode, nodes, myId) {
    if (relayNode === null || relayNode === undefined || relayNode === '') return null;
    const relay = Number(relayNode) & 0xFF;
    if (!relay) return null;
    const hex = '0x' + relay.toString(16).toUpperCase().padStart(2, '0');

    let list;
    if (Array.isArray(nodes)) {
        list = nodes;
    } else if (nodes && typeof nodes === 'object') {
        list = Object.keys(nodes).map(id => Object.assign({ id }, nodes[id]));
    } else {
        list = [];
    }

    const heardTime = n => {
        const raw = n.lastHeard !== undefined ? n.lastHeard
            : (n.lastSeen !== undefined ? n.lastSeen : n.last_seen);
        if (raw === null || raw === undefined || raw === 0 || raw === '') return null;
        if (typeof raw === 'number') return raw;
        const parsed = Date.parse(raw);
        return Number.isNaN(parsed) ? null : parsed;
    };
    const nodeNumber = id => {
        const s = String(id || '').trim().toLowerCase();
        if (/^!?[0-9a-f]+$/.test(s)) {
            return parseInt(s.replace(/^!/, ''), 16) >>> 0;
        }
        return null;
    };

    const candidates = list.filter(n => {
        const id = n.id || n.node_id;
        if (!id || String(id).toLowerCase() === String(myId || '').toLowerCase()) return false;
        const num = nodeNumber(id);
        if (num === null || (num & 0xFF) !== relay) return false;
        return heardTime(n) !== null;
    }).map(n => ({
        id: n.id || n.node_id,
        name: n.longName || n.long_name || n.shortName || n.short_name || (n.id || n.node_id),
        hops: hasNodeValue(n.hopsAway !== undefined ? n.hopsAway : n.hops_away)
            && (n.hopsAway !== undefined ? n.hopsAway : n.hops_away) >= 0
            ? (n.hopsAway !== undefined ? n.hopsAway : n.hops_away)
            : Number.MAX_SAFE_INTEGER,
        heard: heardTime(n) || 0
    }));

    candidates.sort((a, b) => (a.hops - b.hops) || (b.heard - a.heard));
    const best = candidates[0];
    return best ? `${best.name} (${hex})` : hex;
}

/**
 * Делает функции доступными глобально для использования из других скриптов и HTML
 */
window.hasNodeValue = hasNodeValue;
window.escapeHtml = escapeHtml;
window.ago = ago;
window.isOnline = isOnline;
window.isScrolledToBottom = isScrolledToBottom;
window.isIgnoredServiceNode = isIgnoredServiceNode;
window.getFullDisplayName = getFullDisplayName;
window.getShortDisplayName = getShortDisplayName;
window.getRoleBadge = getRoleBadge;
window.getHopsBadge = getHopsBadge;
window.getCurrentDestination = getCurrentDestination;
window.getChannelName = getChannelName;
window.formatDateTime = formatDateTime;
window.deliveryStatusView = deliveryStatusView;
window.relayNodeLabel = relayNodeLabel;
window.formatUnixTime = formatUnixTime;
window.truncateText = truncateText;
window.copyToClipboard = copyToClipboard;
window.sleep = sleep;
