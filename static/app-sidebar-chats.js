// ==================== Управление чатами в боковой панели ====================
// ==================== УПРАВЛЕНИЕ ЧАТАМИ В БОКОВОЙ ПАНЕЛИ ====================
async function markAsRead(nodeId) {
    if (unreadCounts[nodeId]) {
        delete unreadCounts[nodeId];
        
        // Убираем только бейдж
        if (nodeId === 'broadcast') {
            const broadcastItem = document.querySelector('#broadcast-container .broadcast');
            if (broadcastItem) {
                const badge = broadcastItem.querySelector('.unread-badge');
                if (badge) badge.remove();
            }
        } else if (nodeId.startsWith('channel_')) {
            const channelItem = document.querySelector(`#channels-container-sidebar .channel-item[data-id="${nodeId}"]`);
            if (channelItem) {
                const badge = channelItem.querySelector('.unread-badge');
                if (badge) badge.remove();
            }
        } else {
            const nodeItem = document.querySelector(`#private-chats-container .node-item[data-id="${nodeId}"]`);
            if (nodeItem) {
                const badge = nodeItem.querySelector('.unread-badge');
                if (badge) badge.remove();
            }
        }
        
        updateNodeListDisplay();
        console.log(`✅ Мгновенно обновлён UI: ${nodeId}`);
    }
    
    try {
        const response = await fetch('/api/mark_read', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({node_id: nodeId})
        });
        const result = await response.json();
        console.log(`✅ Сервер подтвердил отметку прочитанных: ${nodeId}`, result);
    } catch(e) {
        console.error('markAsRead error:', e);
    }
}

function selectDest(el) {
    stopTitleBlink();
    const nodeId = el.dataset.id;
    
    const chatTab = document.querySelector('.tab');
    const chatPanel = document.getElementById('panel-chat');
    const activePanel = document.querySelector('.panel.active');
    
    if (activePanel !== chatPanel) {
        document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
        document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
        chatTab.classList.add('active');
        chatPanel.classList.add('active');
    }
    
    if (nodeId !== undefined) {
        let readId = nodeId;
        if (nodeId === '') {
            readId = 'broadcast';
        }
        markAsRead(readId);
    }
    
    document.querySelectorAll('#broadcast-container .node-item, #channels-container-sidebar .node-item, #private-chats-container .node-item').forEach(n => n.classList.remove('active'));
    el.classList.add('active');
    
    currentDest = el.dataset.id;
    currentDestName = el.querySelector('.node-name')?.textContent || 'Broadcast';
    currentChannelIndex = el.dataset.channelIndex;
    currentChannelName = el.dataset.channelName;
    
    currentActiveChatId = currentDest || 'broadcast';
    localStorage.setItem('activeChatId', currentActiveChatId);
    
    updateClearButton();
    cancelReply();
    loadMessages();
}

function toggleHideOffline() {
    hideOffline = document.getElementById('hide-offline-toggle').checked;
    updatePrivateChatsList();
    updateNodeListDisplay();
}

function updateClearButton() {
    const currentDest = getCurrentDestination();
    const clearBtn = document.getElementById('clear-chat-btn');
    const chatTitle = document.getElementById('chat-title');
    
    if (!clearBtn) return;
    
    if (!currentDest || currentDest === 'broadcast') {
        clearBtn.textContent = '🗑️ Очистить Broadcast';
        clearBtn.title = 'Удалить все сообщения в Broadcast чате';
        if (chatTitle) chatTitle.textContent = '📢 Broadcast — все узлы';
    } else if (currentDest.startsWith('channel_')) {
        const channelIndex = currentDest.split('_')[1];
        const channelName = getChannelName(channelIndex);
        clearBtn.textContent = `🗑️ Очистить канал ${channelName}`;
        clearBtn.title = `Удалить все сообщения в канале "${channelName}"`;
        if (chatTitle) chatTitle.textContent = `🔒 Приватный канал: ${channelName}`;
    } else {
        const nodeName = getShortDisplayName(currentDest);
        clearBtn.textContent = `🗑️ Очистить чат с ${nodeName}`;
        clearBtn.title = `Удалить все сообщения в личном чате с ${nodeName}`;
        if (chatTitle) chatTitle.textContent = `💬 Личный чат с ${getFullDisplayName(currentDest)}`;
    }
}

function clearUnreadCount(dest) {
    if (unreadCounts[dest]) {
        delete unreadCounts[dest];
        updateNodeListDisplay();
    }
}

