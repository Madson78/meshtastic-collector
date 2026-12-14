// ==================== Бейджи непрочитанных и время последнего сообщения ====================
// ==================== ТОЧЕЧНОЕ ОБНОВЛЕНИЕ UI ====================

// Обновление бейджа непрочитанных для конкретного чата
function updateUnreadBadge(chatId, count) {
    let selector = '';
    if (chatId === 'broadcast') {
        selector = '#broadcast-container .broadcast';
    } else if (chatId.startsWith('channel_')) {
        selector = `.channel-item[data-id="${chatId}"]`;
    } else {
        selector = `.node-item[data-id="${chatId}"]`;
    }
    
    const element = document.querySelector(selector);
    if (!element) return;
    
    let badge = element.querySelector('.unread-badge');
    if (count > 0) {
        if (!badge) {
            badge = document.createElement('span');
            badge.className = 'unread-badge';
            const nodeInfo = element.querySelector('.node-info');
            if (nodeInfo) nodeInfo.appendChild(badge);
        }
        badge.textContent = count;
        // НЕ добавляем класс 'unread' - он даёт красную подсветку
    } else {
        if (badge) badge.remove();
    }
}

// Функция немедленной отметки прочитанных
function markAsReadImmediate(chatId) {
    updateUnreadBadge(chatId, 0);
    
    if (unreadCounts[chatId]) {
        delete unreadCounts[chatId];
    }
    
    fetch('/api/mark_read', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({node_id: chatId})
    }).catch(e => console.error('markAsRead error:', e));
}

// Обновление времени последнего сообщения в списке чатов
function updateChatTime(chatId, timestamp) {
    let selector = '';
    if (chatId === 'broadcast') {
        selector = '#broadcast-container .broadcast';
    } else if (chatId.startsWith('channel_')) {
        selector = `.channel-item[data-id="${chatId}"]`;
    } else {
        selector = `.node-item[data-id="${chatId}"]`;
    }
    
    const element = document.querySelector(selector);
    if (!element) return;
    
    const timeSpan = element.querySelector('.node-time span:last-child');
    if (timeSpan) {
        const formattedTime = formatDateTime(timestamp).slice(0, 5);
        timeSpan.textContent = formattedTime;
    }
}

