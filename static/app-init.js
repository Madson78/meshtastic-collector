// ==================== Инициализация, интервалы и экспорт в window ====================
// Делаем функции и переменные глобальными для доступа из модулей
window.getShortDisplayName = getShortDisplayName;
window.getFullDisplayName = getFullDisplayName;
window.isOnline = isOnline;
window.escapeHtml = escapeHtml;
window.showConfirmDialog = showConfirmDialog;
window.allNodes = allNodes;
window.nodeDetails = nodeDetails;
window.nodeChanges = nodeChanges;
window.myId = myId;
window.currentSort = currentSort;
window.selectedNodes = selectedNodes;
window.channelsList = channelsList;
window.currentActiveChatId = currentActiveChatId;
// ==================== ИНИЦИАЛИЗАЦИЯ ====================
document.addEventListener('visibilitychange', function() {
    if (!document.hidden) {
        stopTitleBlink();
        // Вернулись к окну с открытой вкладкой «Чат» — сообщения этого
        // чата уже видны, поэтому снимаем с них метку непрочитанных.
        if (typeof isChatPanelVisible === 'function' && isChatPanelVisible() &&
            typeof markAsReadImmediate === 'function') {
            const chatId = (typeof currentActiveChatId !== 'undefined' && currentActiveChatId)
                ? currentActiveChatId
                : 'broadcast';
            markAsReadImmediate(chatId);
        }
    }
});

async function init() {
    if (typeof initLogLevelFilter === 'function') {
        initLogLevelFilter();
    }
    await getMyId();
    await loadNodes();
    if (typeof loadStats === 'function') {
        await loadStats();
    }
    await loadMessages();
    if (typeof loadTraceroutes === 'function') {
        await loadTraceroutes();
    }
    await loadUnreadCounts();
    await loadChatNotifications();
    await loadBotConfig();
    await loadLastPrivateTimes();
    
    if (typeof window.loadChannels === 'function') {
        await window.loadChannels();
    }
    if (typeof window.initDiscovery === 'function') {
        window.initDiscovery();
    }
    
    if (typeof window.connectWebSocket === 'function') {
        window.connectWebSocket();
    } else {
        console.warn('WebSocket client not loaded');
    }
    
    initMessageLengthCounter();
    
    const broadcastContainer = document.getElementById('broadcast-container');
    if (broadcastContainer && !broadcastContainer.querySelector('.broadcast')) {
        const broadcastItem = document.createElement('div');
        broadcastItem.className = 'node-item broadcast';
        broadcastItem.dataset.id = '';
        broadcastItem.onclick = () => selectDest(broadcastItem);
        broadcastItem.innerHTML = `
            <div class="node-dot online"></div>
            <div class="node-info">
                <div class="node-name">📢 Broadcast (все)</div>
                <div class="node-id">всем узлам</div>
            </div>
        `;
        broadcastContainer.appendChild(broadcastItem);
    }
    syncNotificationToggles();
    
    restoreActiveChatOnLoad();
    
    updateGlobals();
}

init();

// ==================== ИНТЕРВАЛЫ ОБНОВЛЕНИЯ ====================
const pollInFlight = new Set();

function guardedPoll(name, fn) {
    if (pollInFlight.has(name) || typeof fn !== 'function') return;
    pollInFlight.add(name);
    try {
        const result = fn();
        if (result && typeof result.then === 'function') {
            Promise.resolve(result)
                .catch(e => console.warn(`[POLL] ${name}:`, e))
                .finally(() => pollInFlight.delete(name));
        } else {
            pollInFlight.delete(name);
        }
    } catch (e) {
        pollInFlight.delete(name);
        console.warn(`[POLL] ${name}:`, e);
    }
}

setInterval(() => guardedPoll('nodes', loadNodes), 10000);
if (typeof loadStats === 'function') {
    setInterval(() => guardedPoll('stats', loadStats), 15000);
}
setInterval(() => guardedPoll('messages', loadMessages), 5000);
if (typeof loadTraceroutes === 'function') {
    setInterval(() => guardedPoll('traceroutes', loadTraceroutes), 10000);
}
setInterval(() => guardedPoll('unread', loadUnreadCounts), 10000);
setInterval(() => guardedPoll('bot', loadBotConfig), 5000);
setInterval(() => guardedPoll('private-times', loadLastPrivateTimes), 10000);
if (typeof window.loadChannels === 'function') {
    setInterval(() => guardedPoll('channels', window.loadChannels), 60000);
}
setInterval(() => guardedPoll('node-changes', loadNodeChanges), 30000);
setInterval(updateClearButton, 1000);
if (typeof updateMessageCount === 'function') {
    setInterval(() => guardedPoll('message-count', updateMessageCount), 5000);
}
setInterval(() => {
    if (typeof window.sendWebSocketPing === 'function') {
        window.sendWebSocketPing();
    }
}, 30000);

// Экспорт функций
window.showNodeDetails = showNodeDetails;
window.refreshNodeInfo = refreshNodeInfo;
window.handleDeviceRemovalComplete = handleDeviceRemovalComplete;
window.saveActiveChat = saveActiveChat;
window.restoreActiveChatIfNeeded = restoreActiveChatIfNeeded;
window.restoreActiveChatImmediate = restoreActiveChatImmediate;
window.restoreActiveChatOnLoad = restoreActiveChatOnLoad;
window.updateUnreadBadge = updateUnreadBadge;
window.markAsReadImmediate = markAsReadImmediate;
window.updateChatTime = updateChatTime;
window.addLogEntry = addLogEntry;
window.clearLogs = clearLogs;
window.toggleAutoScroll = toggleAutoScroll;
window.refreshLogScroll = refreshLogScroll;
window.setLogLevelFilter = setLogLevelFilter;
window.initLogLevelFilter = initLogLevelFilter;
window.detectLogLevel = detectLogLevel;
window.showMessageDetails = showMessageDetails;

window.forceRefreshNodesTable = function() {
    console.log('🔄 forceRefreshNodesTable: принудительное обновление');
    if (typeof updateNodesTable === 'function') {
        updateNodesTable();
    }
    if (typeof updatePrivateChatsList === 'function') {
        updatePrivateChatsList();
    }
    if (typeof updateNodeListDisplay === 'function') {
        updateNodeListDisplay();
    }
    if (typeof updateTraceSelect === 'function') {
        updateTraceSelect();
    }
    if (typeof updateNodeCount === 'function') {
        updateNodeCount();
    }
    
    const nodeCountSpan = document.getElementById('node-count');
    if (nodeCountSpan) {
        nodeCountSpan.textContent = allNodes.length;
    }
};
