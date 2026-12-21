// ==================== Очистка чатов ====================

// Мгновенно уменьшаем видимый счётчик, не дожидаясь ответа /api/data.
// Затем updateMessageCount() всё равно сверит точное значение с сервером.
function applyDeletedMessagesToCounter(deletedCount) {
    const delta = Number(deletedCount) || 0;
    if (delta <= 0) return;
    const msgCountSpan = document.getElementById('msg-count');
    if (!msgCountSpan) return;
    const current = parseInt(msgCountSpan.textContent, 10) || 0;
    msgCountSpan.textContent = Math.max(0, current - delta);
}

// ==================== ОЧИСТКА ЧАТА ====================
async function clearChatByDest(dest) {
    console.log('Clearing:', dest);
    
    let chatDisplay = '';
    let chatName = '';
    
    if (dest === 'broadcast') {
        chatDisplay = 'Broadcast чат';
        chatName = '📢 Broadcast — все узлы';
    } else if (dest && dest.startsWith('channel_')) {
        const channelIndex = dest.split('_')[1];
        const channelName = getChannelName(channelIndex);
        chatDisplay = `канал "${channelName}"`;
        chatName = `🔒 Приватный канал: ${channelName} (индекс ${channelIndex})`;
    } else {
        const nodeName = getFullDisplayName(dest);
        chatDisplay = `личный чат с ${nodeName}`;
        chatName = `${getFullDisplayName(dest)}\nID: ${dest}`;
    }
    
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Удаление чата',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: `Вы действительно хотите удалить ВСЕ сообщения в ${chatDisplay}?`,
        chatName: chatName,
        details: 'Будут удалены все сообщения. Данные об узлах останутся.',
        confirmText: '🗑️ Да, очистить',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    try {
        const response = await fetch('/api/clear_chat_by_dest', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ dest: dest, keep_days: 0 })
        });
        
        const result = await response.json();
        
        if (result.ok) {
            // Сначала обновляем чат и счётчики, затем показываем итоговое окно.
            applyDeletedMessagesToCounter(result.deleted_messages);
            if (getCurrentDestination() === dest) {
                await loadMessages();
            }
            clearUnreadCount(dest);
            if (typeof updateMessageCount === 'function') {
                await updateMessageCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                await loadUnreadCounts();
            }
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: 'Чат успешно очищен!',
                chatName: chatDisplay,
                details: `Удалено сообщений: ${result.deleted_messages}\nСостояние бота: ${result.bot_state_reset ? 'сброшено' : 'без изменений'}`,
                confirmText: 'OK',
                cancelText: ''
            });
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: 'Не удалось очистить чат',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Clear chat error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: 'Не удалось очистить чат',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function clearCurrentChat() {
    const currentDest = getCurrentDestination();
    console.log('Clear current chat:', currentDest);
    
    if (!currentDest || currentDest === 'broadcast') {
        await clearChatByDest('broadcast');
    } else if (currentDest.startsWith('channel_')) {
        await clearChatByDest(currentDest);
    } else {
        await clearChatByDest(currentDest);
    }
}

async function confirmClearChat() {
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Полная очистка',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: 'Вы действительно хотите УДАЛИТЬ ВСЕ сообщения из базы данных?',
        details: 'Будут удалены:\n- Все текстовые сообщения\n- Все пакеты данных\n\nДанные об узлах, позициях и телеметрии останутся.',
        confirmText: '🗑️ Да, очистить всё',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    try {
        const response = await fetch('/api/clear_chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keep_days: 0 })
        });
        
        const result = await response.json();
        
        if (result.ok) {
            // Сначала обновляем чат и счётчики, затем показываем итоговое окно.
            applyDeletedMessagesToCounter(result.deleted_messages);
            unreadCounts = {};
            await loadMessages();
            updateNodeListDisplay();
            if (typeof updateMessageCount === 'function') {
                await updateMessageCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                await loadUnreadCounts();
            }
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: 'База данных очищена!',
                details: `Удалено сообщений: ${result.deleted_messages}\nУдалено пакетов: ${result.deleted_packets}\nСостояние бота: ${result.bot_state_reset ? 'сброшено' : 'без изменений'}`,
                confirmText: 'OK',
                cancelText: ''
            });
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: 'Не удалось очистить базу данных',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Clear chat error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: 'Не удалось очистить базу данных',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

