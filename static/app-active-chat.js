// ==================== Сохранение и восстановление активного чата ====================
// ==================== СОХРАНЕНИЕ АКТИВНОГО ЧАТА ====================

// Сохраняет текущий активный чат (с записью в localStorage)
function saveActiveChat() {
    const activeElement = document.querySelector('.node-item.active');
    if (activeElement && activeElement.dataset.id !== undefined) {
        let chatId = activeElement.dataset.id;
        if (chatId === '') chatId = 'broadcast';
        currentActiveChatId = chatId;
        localStorage.setItem('activeChatId', currentActiveChatId);
        console.log(`💾 Сохранён активный чат: ${currentActiveChatId}`);
    }
}

// Восстанавливает активный чат (только если нужно)
function restoreActiveChatIfNeeded() {
    if (!currentActiveChatId) return;
    
    const currentActive = document.querySelector('.node-item.active');
    if (currentActive) {
        const currentId = currentActive.dataset.id === '' ? 'broadcast' : currentActive.dataset.id;
        if (currentId === currentActiveChatId) {
            return;
        }
    }
    
    let selector = '';
    if (currentActiveChatId === 'broadcast') {
        selector = '#broadcast-container .broadcast';
    } else if (currentActiveChatId.startsWith('channel_')) {
        selector = `.channel-item[data-id="${currentActiveChatId}"]`;
    } else {
        selector = `.node-item[data-id="${currentActiveChatId}"]`;
    }
    
    const element = document.querySelector(selector);
    if (element && !element.classList.contains('active')) {
        document.querySelectorAll('.node-item.active').forEach(el => {
            el.classList.remove('active');
        });
        element.classList.add('active');
        
        currentDest = element.dataset.id || 'broadcast';
        currentDestName = element.querySelector('.node-name')?.textContent || 'Broadcast';
        if (currentActiveChatId.startsWith('channel_')) {
            currentChannelIndex = element.dataset.channelIndex;
            currentChannelName = element.dataset.channelName;
        } else {
            currentChannelIndex = null;
            currentChannelName = '';
        }
        
        updateClearButton();
        console.log(`🔄 Восстановлен активный чат: ${currentActiveChatId}`);
    }
}

function restoreActiveChatImmediate() {
    if (!currentActiveChatId) return;
    
    let selector = '';
    if (currentActiveChatId === 'broadcast') {
        selector = '#broadcast-container .broadcast';
    } else if (currentActiveChatId.startsWith('channel_')) {
        selector = `.channel-item[data-id="${currentActiveChatId}"]`;
    } else {
        selector = `.node-item[data-id="${currentActiveChatId}"]`;
    }
    
    const element = document.querySelector(selector);
    if (element && !element.classList.contains('active')) {
        document.querySelectorAll('.node-item.active').forEach(el => {
            el.classList.remove('active');
        });
        element.classList.add('active');
        
        currentDest = element.dataset.id || 'broadcast';
        currentDestName = element.querySelector('.node-name')?.textContent || 'Broadcast';
        if (currentActiveChatId.startsWith('channel_')) {
            currentChannelIndex = element.dataset.channelIndex;
            currentChannelName = element.dataset.channelName;
        } else {
            currentChannelIndex = null;
            currentChannelName = '';
        }
        
        updateClearButton();
        console.log(`🔄 Немедленно восстановлен активный чат: ${currentActiveChatId}`);
    }
}

function restoreActiveChatOnLoad() {
    if (!currentActiveChatId || currentActiveChatId === 'broadcast') {
        const broadcastItem = document.querySelector('#broadcast-container .broadcast');
        if (broadcastItem && typeof selectDest === 'function') {
            selectDest(broadcastItem);
        }
        return;
    }
    
    let selector = '';
    if (currentActiveChatId.startsWith('channel_')) {
        selector = `.channel-item[data-id="${currentActiveChatId}"]`;
    } else {
        selector = `.node-item[data-id="${currentActiveChatId}"]`;
    }
    
    const element = document.querySelector(selector);
    if (element && typeof selectDest === 'function') {
        selectDest(element);
    } else {
        const broadcastItem = document.querySelector('#broadcast-container .broadcast');
        if (broadcastItem && typeof selectDest === 'function') {
            selectDest(broadcastItem);
        }
    }
}

