// ==================== Глобальное состояние и синхронизация с window ====================
// ==================== ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ ====================
let currentDest = '';
let currentDestName = 'Broadcast (все)';
let currentChannelIndex = null;
let currentChannelName = '';
let myId = '';
let nodeMap = {};
let nodeDetails = {};
let nodePositions = {};
let nodeChanges = {};
let replyTo = null;
let allNodes = [];
let hideOffline = false;
let privateChatSearch = '';
let unreadCounts = {};
let lastPrivateTimes = {};
let currentSort = { field: 'lastseen', direction: 'desc' };
let botConfig = { enabled: true, rules: {}, enabled_in_broadcast: true, enabled_in_channels: true, enabled_in_private: false };
let channelsList = [];

let lastMessageCount = 0;
let blinkInterval = null;
let originalTitle = '';

// Выделение узлов для удаления (используется в nodes_table.js)
let selectedNodes = new Set();
let lastClickedNodeId = null;

// Максимальная длина сообщения (в байтах UTF-8, лимит Meshtastic)
const MAX_MESSAGE_LENGTH = 200;

// Глобальная переменная для хранения данных телеметрии для графика
let nodeTelemetryHistory = {};

// Переменная для хранения ID активного чата (с сохранением в localStorage)
let currentActiveChatId = localStorage.getItem('activeChatId') || 'broadcast';
let restoreScheduled = false;
let messageById = {};
let messageDetailsById = {};

function getReplyQuoteHtml(replyId) {
    if (!replyId) return '';
    const original = messageById[replyId];
    if (!original) return '';
    const sender = original.fromName || (typeof getFullDisplayName === 'function'
        ? getFullDisplayName(original.from_id) : original.from_id) || '?';
    const text = (original.text || '').replace(/\s+/g, ' ').trim().slice(0, 120);
    return `<div class="msg-quote"><div class="msg-quote-sender">${escapeHtml(sender)}</div><div class="msg-quote-text">${escapeHtml(text)}</div></div>`;
}


// ==================== СИНХРОНИЗАЦИЯ ГЛОБАЛЬНЫХ ПЕРЕМЕННЫХ ====================
function syncGlobals() {
    window.allNodes = allNodes;
    window.nodeDetails = nodeDetails;
    window.nodeChanges = nodeChanges;
    window.myId = myId;
    window.currentSort = currentSort;
    window.selectedNodes = selectedNodes;
    window.getShortDisplayName = getShortDisplayName;
    window.getFullDisplayName = getFullDisplayName;
    window.isOnline = isOnline;
    window.channelsList = channelsList;
    window.currentActiveChatId = currentActiveChatId;
    window.unreadCounts = unreadCounts;
    window.hideOffline = hideOffline;
    window.lastPrivateTimes = lastPrivateTimes;
    window.messageDetailsById = messageDetailsById;
}

function updateGlobals() {
    window.myId = myId;
    window.allNodes = allNodes;
    window.currentSort = currentSort;
    window.selectedNodes = selectedNodes;
    window.channelsList = channelsList;
    window.currentActiveChatId = currentActiveChatId;
    syncGlobals();
}

// Синхронизация списка каналов из config-ui.js
window.updateChannelsList = function(newChannelsList) {
    channelsList = newChannelsList || [];
    window.channelsList = channelsList;
    if (typeof updateChannelsInSidebar === 'function') {
        updateChannelsInSidebar();
    }
    updateGlobals();
    console.log('✅ Список каналов обновлен:', channelsList.length);
};

