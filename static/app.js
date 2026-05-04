// ==================== ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ ====================
let currentDest = '';
let currentDestName = 'Broadcast (все)';
let currentChannelIndex = null;
let currentChannelName = '';
let myId = '';
let nodeMap = {};
let nodeDetails = {};
let nodePositions = {};
let nodeTelemetry = {};
let nodeChanges = {};
let replyTo = null;
let allNodes = [];
let hideOffline = false;
let unreadCounts = {};
let lastPrivateTimes = {};
let currentSort = { field: 'lastseen', direction: 'desc' };
let botConfig = { enabled: true, rules: {}, enabled_in_broadcast: true, enabled_in_channels: true, enabled_in_private: false };
let channelsList = [];

let lastMessageCount = 0;
let blinkInterval = null;
let originalTitle = '';

// Выделение узлов для удаления
let selectedNodes = new Set();
let lastClickedNodeId = null;

// Максимальная длина сообщения
const MAX_MESSAGE_LENGTH = 200;

// ==================== WEBSOCKET ПЕРЕМЕННЫЕ ====================
let ws = null;
let wsReconnectTimer = null;
let wsReconnectAttempts = 0;
let wsConnected = false;

// Делаем функции и переменные глобальными для доступа из модулей
window.getShortDisplayName = getShortDisplayName;
window.getFullDisplayName = getFullDisplayName;
window.isOnline = isOnline;
window.escapeHtml = escapeHtml;
window.showConfirmDialog = showConfirmDialog;
window.allNodes = allNodes;
window.nodeDetails = nodeDetails;
window.myId = myId;

// ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================
function escapeHtml(s) {
    if (!s) return '';
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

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

function isOnline(timestamp) {
    if (!timestamp) return false;
    const now = new Date();
    const ts = new Date(timestamp);
    const diff = (now - ts) / 1000;
    return diff < 3600;
}

function getFullDisplayName(nodeId) {
    if (!nodeId) return '?';
    const details = nodeDetails[nodeId];
    if (!details) return nodeId;
    if (details.shortName && details.longName && details.longName !== details.shortName) {
        return `${details.longName} (${details.shortName})`;
    }
    return details.longName || nodeId;
}

function getShortDisplayName(nodeId) {
    if (!nodeId) return '?';
    const details = nodeDetails[nodeId];
    if (!details) return nodeId.slice(-4);
    if (details.shortName) return details.shortName;
    return details.longName || nodeId.slice(-4);
}

function getRoleBadge(role) {
    if (!role) role = 'CLIENT';
    const roleClass = `role-${role.toLowerCase().replace('_', '-')}`;
    let roleName = role;
    if (role === 'CLIENT_MUTE') roleName = 'CLIENT🔇';
    return `<span class="role-badge ${roleClass}">${roleName}</span>`;
}

function getHopsBadge(hops) {
    if (hops === 0) {
        return '<span class="hops-badge direct">📡 прямое</span>';
    } else if (hops === 1) {
        return '<span class="hops-badge one">📡 1 хоп</span>';
    } else {
        return '<span class="hops-badge multi">📡 ' + hops + ' хопов</span>';
    }
}

function updateWsStatus(connected) {
    wsConnected = connected;
    window.wsConnected = connected;
    const wsStatus = document.getElementById('ws-status');
    if (wsStatus) {
        if (connected) {
            wsStatus.textContent = '🟢';
            wsStatus.style.color = '#4ade80';
            wsStatus.title = 'WebSocket подключен';
        } else {
            wsStatus.textContent = '🔴';
            wsStatus.style.color = '#f87171';
            wsStatus.title = 'WebSocket отключен';
        }
    }
}

function startTitleBlink() {
    if (blinkInterval) return;
    originalTitle = document.title;
    let isBlink = false;
    blinkInterval = setInterval(() => {
        document.title = isBlink ? '🔔 ' + originalTitle : originalTitle;
        isBlink = !isBlink;
    }, 800);
}

function stopTitleBlink() {
    if (blinkInterval) {
        clearInterval(blinkInterval);
        blinkInterval = null;
        document.title = originalTitle;
    }
}

function getCurrentDestination() {
    const activeNode = document.querySelector('.node-item.active');
    if (activeNode && activeNode.dataset.id !== undefined) {
        const id = activeNode.dataset.id;
        if (id === '') return 'broadcast';
        return id;
    }
    return 'broadcast';
}

function getChannelName(channelIndex) {
    const channel = channelsList.find(ch => ch.index == channelIndex);
    return channel ? channel.name : `канал ${channelIndex}`;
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

// ==================== СИНХРОНИЗАЦИЯ ГЛОБАЛЬНЫХ ПЕРЕМЕННЫХ ====================
function syncGlobals() {
    window.allNodes = allNodes;
    window.nodeDetails = nodeDetails;
    window.myId = myId;
    window.getShortDisplayName = getShortDisplayName;
    window.getFullDisplayName = getFullDisplayName;
    window.isOnline = isOnline;
}

function updateGlobals() {
    window.myId = myId;
    window.allNodes = allNodes;
    syncGlobals();
}

// ==================== МОДАЛЬНОЕ ОКНО ====================
function showConfirmDialog(options) {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        
        const container = document.createElement('div');
        container.className = 'modal-container';
        
        let iconHtml = '';
        let buttonClass = 'modal-btn-danger';
        let buttonText = options.confirmText || 'Да, очистить';
        
        if (options.type === 'danger') {
            iconHtml = '⚠️';
            buttonClass = 'modal-btn-danger';
        } else if (options.type === 'success') {
            iconHtml = '✅';
            buttonClass = 'modal-btn-primary';
            buttonText = options.confirmText || 'OK';
        } else if (options.type === 'warning') {
            iconHtml = '⚡';
            buttonClass = 'modal-btn-warning';
            buttonText = options.confirmText || 'Продолжить';
        } else {
            iconHtml = '❓';
            buttonClass = 'modal-btn-primary';
        }
        
        container.innerHTML = `
            <div class="modal-header">
                <h3>
                    <span class="modal-icon">${iconHtml}</span>
                    <span>${escapeHtml(options.title || 'Подтверждение')}</span>
                </h3>
            </div>
            <div class="modal-body">
                ${options.warning ? `<div class="modal-warning">${escapeHtml(options.warning)}</div>` : ''}
                <div class="modal-message">${escapeHtml(options.message || 'Вы уверены?')}</div>
                ${options.chatName ? `<div class="modal-chat-name">${escapeHtml(options.chatName)}</div>` : ''}
                ${options.details ? `<div class="modal-details">${escapeHtml(options.details)}</div>` : ''}
            </div>
            <div class="modal-footer">
                ${options.cancelText !== undefined && options.cancelText !== '' ? `<button class="modal-btn modal-btn-cancel" id="modal-cancel">${escapeHtml(options.cancelText)}</button>` : ''}
                <button class="modal-btn ${buttonClass}" id="modal-confirm">${escapeHtml(buttonText)}</button>
            </div>
        `;
        
        overlay.appendChild(container);
        document.body.appendChild(overlay);
        
        const confirmBtn = container.querySelector('#modal-confirm');
        const cancelBtn = container.querySelector('#modal-cancel');
        
        const close = (result) => {
            overlay.remove();
            resolve(result);
        };
        
        confirmBtn.onclick = () => close(true);
        if (cancelBtn) cancelBtn.onclick = () => close(false);
        
        overlay.onclick = (e) => {
            if (e.target === overlay) close(false);
        };
        
        const onEsc = (e) => {
            if (e.key === 'Escape') {
                close(false);
                document.removeEventListener('keydown', onEsc);
            }
        };
        document.addEventListener('keydown', onEsc);
    });
}

// ==================== КОНТРОЛЬ ДЛИНЫ СООБЩЕНИЯ ====================
function initMessageLengthCounter() {
    const input = document.getElementById('msg-input');
    if (!input) return;
    
    let counterDiv = document.querySelector('.message-length-counter');
    if (!counterDiv) {
        counterDiv = document.createElement('div');
        counterDiv.className = 'message-length-counter';
        counterDiv.style.cssText = 'font-size: 11px; text-align: right; margin-top: 4px; padding: 0 4px;';
        
        const inputRow = document.querySelector('.input-row');
        if (inputRow && inputRow.parentNode) {
            inputRow.parentNode.insertBefore(counterDiv, inputRow.nextSibling);
        }
    }
    
    const updateCounter = () => {
        let len = input.value.length;
        let color = '#6b7280';
        if (len > MAX_MESSAGE_LENGTH) {
            color = '#f87171';
            input.style.borderColor = '#f87171';
            input.style.background = 'rgba(248, 113, 113, 0.05)';
        } else if (len > MAX_MESSAGE_LENGTH * 0.8) {
            color = '#fbbf24';
            input.style.borderColor = '#fbbf24';
            input.style.background = 'rgba(251, 191, 36, 0.05)';
        } else {
            color = '#4ade80';
            input.style.borderColor = '#262d3a';
            input.style.background = '#1a2030';
        }
        
        counterDiv.innerHTML = `<span style="color: ${color}">${len}</span> / ${MAX_MESSAGE_LENGTH} символов`;
        
        if (len > MAX_MESSAGE_LENGTH) {
            counterDiv.innerHTML += ' <span style="color: #f87171;">⚠️ превышен лимит</span>';
        }
    };
    
    input.addEventListener('input', updateCounter);
    updateCounter();
}

// ==================== WEBSOCKET ФУНКЦИИ ====================
function connectWebSocket() {
    const wsUrl = `ws://${window.location.hostname}:8766`;
    
    console.log(`🔌 Подключение к WebSocket: ${wsUrl}`);
    
    try {
        if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
            console.log('WebSocket уже подключен или подключается');
            return;
        }
        
        if (ws) {
            ws.close();
        }
        
        ws = new WebSocket(wsUrl);
        
        ws.onopen = () => {
            console.log('✅ WebSocket подключен');
            updateWsStatus(true);
            wsReconnectAttempts = 0;
            if (wsReconnectTimer) {
                clearTimeout(wsReconnectTimer);
                wsReconnectTimer = null;
            }
        };
        
        ws.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);
                handleWebSocketMessage(data);
            } catch(e) {
                console.error('WebSocket parse error:', e);
            }
        };
        
        ws.onclose = (event) => {
            console.log(`⚠️ WebSocket отключен: code=${event.code}`);
            updateWsStatus(false);
            
            const delay = Math.min(30000, 1000 * Math.pow(2, wsReconnectAttempts));
            wsReconnectAttempts++;
            console.log(`🔄 Переподключение через ${delay/1000} сек... (попытка ${wsReconnectAttempts})`);
            
            wsReconnectTimer = setTimeout(() => {
                connectWebSocket();
            }, delay);
        };
        
        ws.onerror = (error) => {
            console.error('WebSocket error:', error);
            updateWsStatus(false);
        };
        
    } catch(e) {
        console.error('WebSocket connection error:', e);
        updateWsStatus(false);
        
        wsReconnectTimer = setTimeout(() => {
            connectWebSocket();
        }, 5000);
    }
}

function handleWebSocketMessage(data) {
    console.log('WebSocket message:', data.type);
    
    switch(data.type) {
        case 'new_message':
            updateWsStatus(true);
            handleNewMessage(data.data);
            break;
        case 'node_update':
            updateWsStatus(true);
            handleNodeUpdate(data.data);
            break;
        case 'traceroute_update':
            updateWsStatus(true);
            if (document.getElementById('panel-traceroute') && 
                document.getElementById('panel-traceroute').classList.contains('active')) {
                if (typeof loadTraceroutes === 'function') {
                    loadTraceroutes();
                }
            }
            break;
        case 'chat_cleared':
            updateWsStatus(true);
            if (data.dest === 'all' || data.dest === getCurrentDestination()) {
                loadMessages();
            }
            if (typeof updateMessageCount === 'function') {
                updateMessageCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                loadUnreadCounts();
            }
            break;
        case 'pong':
            updateWsStatus(true);
            break;
        default:
            console.log('Unknown message type:', data.type);
    }
}

function handleNewMessage(message) {
    const currentDestId = getCurrentDestination();
    let isCurrentChat = false;
    
    if (currentDestId === 'broadcast') {
        isCurrentChat = (!message.channel || message.channel === 0) && 
                        (!message.to_id || message.to_id === 'broadcast' || message.to_id === '^all');
    } else if (currentDestId && currentDestId.startsWith('channel_')) {
        const channelIndex = parseInt(currentDestId.split('_')[1]);
        isCurrentChat = message.channel === channelIndex;
    } else {
        isCurrentChat = message.from_id === currentDestId || message.to_id === currentDestId;
    }
    
    if (!isCurrentChat) {
        let dest = '';
        
        if (message.channel > 0) {
            dest = `channel_${message.channel}`;
            if (unreadCounts[dest]) {
                unreadCounts[dest]++;
            } else {
                unreadCounts[dest] = 1;
            }
        } 
        else if (message.to_id === 'broadcast' || !message.to_id || message.to_id === '^all') {
            dest = 'broadcast';
            if (unreadCounts['broadcast']) {
                unreadCounts['broadcast']++;
            } else {
                unreadCounts['broadcast'] = 1;
            }
        } 
        else {
            if (message.outgoing === 1 || message.from_id === myId) {
                dest = message.to_id;
            } else {
                dest = message.from_id;
            }
            
            if (dest && dest !== 'broadcast' && dest !== '^all') {
                if (unreadCounts[dest]) {
                    unreadCounts[dest]++;
                } else {
                    unreadCounts[dest] = 1;
                }
            }
        }
        
        updateNodeListDisplay();
        
        if (!document.hasFocus()) startTitleBlink();
    } else {
        appendMessageToChat(message);
        if (!message.channel && message.to_id !== 'broadcast' && message.to_id !== '^all') {
            const otherParty = (message.from_id === myId) ? message.to_id : message.from_id;
            lastPrivateTimes[otherParty] = message.ts;
        }
    }
    
    if (nodeDetails[message.from_id]) {
        nodeDetails[message.from_id].lastSeen = message.ts;
        updateNodesTable();
    }
    
    if (typeof updateMessageCount === 'function') {
        updateMessageCount();
    }
}

function handleNodeUpdate(node) {
    console.log('Node update:', node);
    
    if (node.deleted) {
        delete nodeDetails[node.node_id];
        delete nodeMap[node.node_id];
        allNodes = allNodes.filter(n => n.id !== node.node_id);
        updateNodesTable();
        updatePrivateChatsList();
        updateNodeListDisplay();
        if (typeof updateTraceSelect === 'function') {
            updateTraceSelect();
        }
        if (typeof loadUnreadCounts === 'function') {
            loadUnreadCounts();
        }
    } else {
        const existingNode = allNodes.find(n => n.id === node.node_id);
        
        if (existingNode) {
            existingNode.longName = node.long_name || existingNode.longName;
            existingNode.shortName = node.short_name || existingNode.shortName;
            existingNode.lastSeen = node.last_seen || existingNode.lastSeen;
            existingNode.role = node.role || existingNode.role;
            existingNode.hwModel = node.hw_model || existingNode.hwModel;
            
            if (nodeDetails[node.node_id]) {
                nodeDetails[node.node_id].longName = node.long_name || nodeDetails[node.node_id].longName;
                nodeDetails[node.node_id].shortName = node.short_name || nodeDetails[node.node_id].shortName;
                nodeDetails[node.node_id].lastSeen = node.last_seen || nodeDetails[node.node_id].lastSeen;
                nodeDetails[node.node_id].role = node.role || nodeDetails[node.node_id].role;
                nodeDetails[node.node_id].hwModel = node.hw_model || nodeDetails[node.node_id].hwModel;
            }
        } else {
            const newNode = {
                id: node.node_id,
                longName: node.long_name || node.node_id,
                shortName: node.short_name || node.node_id.slice(-4),
                lastSeen: node.last_seen,
                role: node.role || 'CLIENT',
                hwModel: node.hw_model || '—'
            };
            allNodes.push(newNode);
            nodeDetails[node.node_id] = {
                longName: newNode.longName,
                shortName: newNode.shortName,
                lastSeen: newNode.lastSeen,
                role: newNode.role,
                hwModel: newNode.hwModel
            };
        }
        
        updateNodesTable();
        updatePrivateChatsList();
        updateNodeListDisplay();
        if (typeof updateTraceSelect === 'function') {
            updateTraceSelect();
        }
    }
    updateGlobals();
}

function appendMessageToChat(message) {
    const messagesDiv = document.getElementById('messages');
    if (!messagesDiv) return;
    
    if (messagesDiv.children.length === 1 && 
        messagesDiv.children[0].textContent.includes('Нет сообщений')) {
        messagesDiv.innerHTML = '';
    }
    
    const isOutgoing = message.from_id === myId;
    const senderName = isOutgoing ? 'Я' : (message.from_name || getFullDisplayName(message.from_id));
    const hopsBadge = !isOutgoing && message.hops_away !== undefined ? getHopsBadge(message.hops_away) : '';
    
    let quoteHtml = '';
    let displayText = escapeHtml(message.text);
    if (message.text && message.text.startsWith('> [')) {
        const lines = message.text.split('\n');
        const quoteLine = lines[0];
        const restText = lines.slice(1).join('\n').trim();
        quoteHtml = `<div class="msg-quote"><div class="msg-quote-sender">${escapeHtml(quoteLine.substring(2, quoteLine.indexOf(']:') + 1))}</div><div class="msg-quote-text">${escapeHtml(quoteLine.substring(quoteLine.indexOf(']:') + 2))}</div></div>`;
        displayText = escapeHtml(restText) || '<i>Ответ без текста</i>';
    }
    
    const msgDiv = document.createElement('div');
    msgDiv.className = `msg ${isOutgoing ? 'outgoing' : 'incoming'}`;
    if (!isOutgoing) {
        msgDiv.onclick = () => setReply({
            from_id: message.from_id,
            fromName: senderName,
            text: message.text,
            toId: currentDest
        });
    }
    
    msgDiv.innerHTML = `
        ${!isOutgoing ? `<div class="msg-sender">${escapeHtml(senderName)}</div>` : ''}
        ${quoteHtml}
        <div class="msg-text">${displayText}</div>
        <div class="msg-time">
            <span>${message.ts.replace('T', ' ')}</span>
            ${hopsBadge}
        </div>
    `;
    
    messagesDiv.appendChild(msgDiv);
    messagesDiv.scrollTop = messagesDiv.scrollHeight;
}

function sendWebSocketPing() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'ping' }));
    }
}

// ==================== УПРАВЛЕНИЕ ЧАТОМ ====================
function setReply(msg) {
    replyTo = msg;
    const previewDiv = document.getElementById('reply-preview');
    const replyInfo = document.getElementById('reply-info');
    const previewSender = document.getElementById('preview-sender');
    const previewText = document.getElementById('preview-text');
    const replySenderSpan = document.getElementById('reply-sender');
    
    if (previewDiv) {
        previewSender.textContent = msg.fromName + ': ';
        previewText.textContent = msg.text.length > 80 ? msg.text.substring(0, 80) + '...' : msg.text;
        previewDiv.style.display = 'flex';
    }
    if (replyInfo) {
        replySenderSpan.textContent = msg.fromName;
        replyInfo.style.display = 'inline-flex';
    }
    document.getElementById('msg-input').focus();
}

function cancelReply() {
    replyTo = null;
    const previewDiv = document.getElementById('reply-preview');
    const replyInfo = document.getElementById('reply-info');
    if (previewDiv) previewDiv.style.display = 'none';
    if (replyInfo) replyInfo.style.display = 'none';
}

function formatReplyText(originalMsg) {
    return `> [${originalMsg.fromName}]: ${originalMsg.text}\n\n`;
}

async function sendMsg() {
    const input = document.getElementById('msg-input');
    let text = input.value.trim();
    if (!text) return;
    
    if (text.length > MAX_MESSAGE_LENGTH) {
        const confirmed = await showConfirmDialog({
            type: 'warning',
            title: 'Сообщение слишком длинное',
            warning: '⚠️ Превышен лимит длины сообщения',
            message: `Ваше сообщение содержит ${text.length} символов.\nМаксимальная длина: ${MAX_MESSAGE_LENGTH} символов.\n\nСообщение будет обрезано до ${MAX_MESSAGE_LENGTH} символов.`,
            details: text.substring(0, 150) + (text.length > 150 ? '...' : ''),
            confirmText: '✂️ Обрезать и отправить',
            cancelText: 'Отмена'
        });
        
        if (confirmed) {
            text = text.substring(0, MAX_MESSAGE_LENGTH);
        } else {
            return;
        }
    }
    
    if (replyTo) {
        text = formatReplyText(replyTo) + text;
        if (text.length > MAX_MESSAGE_LENGTH) {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: '⚠️ Сообщение слишком длинное',
                message: `Сообщение с ответом содержит ${text.length} символов.\nМаксимальная длина: ${MAX_MESSAGE_LENGTH}.\n\nПопробуйте сократить ответ.`,
                confirmText: 'OK',
                cancelText: ''
            });
            return;
        }
    }
    
    let dest = '';
    const isChannel = currentDest && currentDest.startsWith('channel_');
    const isPrivate = currentDest && !isChannel && currentDest !== 'broadcast' && currentDest !== '';
    
    if (isChannel && currentChannelIndex !== undefined && currentChannelIndex !== null) {
        dest = `#${currentChannelIndex}`;
        console.log(`Sending to channel: ${dest}, channel index: ${currentChannelIndex}, channel name: ${currentChannelName}`);
    } else if (isPrivate) {
        dest = currentDest;
        console.log(`Sending private message to: ${dest}`);
    } else {
        dest = '';
        console.log('Sending broadcast');
    }
    
    try {
        const r = await fetch('/send', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({text, dest})
        });
        const d = await r.json();
        if (d.ok) {
            input.value = '';
            cancelReply();
            setTimeout(() => {
                loadMessages();
                if (typeof loadUnreadCounts === 'function') {
                    loadUnreadCounts();
                }
                if (typeof loadLastPrivateTimes === 'function') {
                    loadLastPrivateTimes();
                }
                if (typeof updateMessageCount === 'function') {
                    updateMessageCount();
                }
            }, 500);
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка отправки',
                warning: '',
                message: d.error || 'Не удалось отправить сообщение',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Send error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка связи',
            warning: '',
            message: 'Нет связи с коллектором',
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function loadMessages() {
    try {
        let url;
        const isChannel = currentDest && currentDest.startsWith('channel_');
        
        if (isChannel && currentChannelIndex !== undefined && currentChannelIndex !== null) {
            url = `/api/messages/channel?channel=${currentChannelIndex}&limit=100`;
        } else if (currentDest && currentDest !== 'broadcast') {
            url = `/api/messages/private?dest=${encodeURIComponent(currentDest)}&limit=100`;
        } else {
            url = '/api/messages/broadcast?limit=100';
        }
        
        const r = await fetch(url);
        const msgs = await r.json();
        const box = document.getElementById('messages');
        if (!box) return;
        
        if (msgs.length === 0) {
            box.innerHTML = '<div style="text-align:center;padding:40px;color:#6b7280;">💬 Нет сообщений</div>';
            return;
        }
        
        const showSender = isChannel || !currentDest;
        
        box.innerHTML = msgs.map(m => {
            const out = m.outgoing === 1 || m.from_id === myId;
            const senderName = out ? 'Я' : getFullDisplayName(m.from_id);
            const hops = m.hops_away !== undefined ? m.hops_away : 0;
            const hopsBadge = !out ? getHopsBadge(hops) : '';
            
            let quoteHtml = '';
            let displayText = escapeHtml(m.text);
            if (m.text && m.text.startsWith('> [')) {
                const lines = m.text.split('\n');
                const quoteLine = lines[0];
                const restText = lines.slice(1).join('\n').trim();
                quoteHtml = `<div class="msg-quote"><div class="msg-quote-sender">${escapeHtml(quoteLine.substring(2, quoteLine.indexOf(']:') + 1))}</div><div class="msg-quote-text">${escapeHtml(quoteLine.substring(quoteLine.indexOf(']:') + 2))}</div></div>`;
                displayText = escapeHtml(restText) || '<i>Ответ без текста</i>';
            }
            
            const onclickAttr = !out ? `onclick="setReply({from_id:'${m.from_id}', fromName:'${escapeHtml(senderName)}', text:'${escapeHtml(m.text).replace(/'/g, "\\'")}', toId:currentDest})"` : '';
            
            return `<div class="msg ${out ? 'outgoing' : 'incoming'}" ${onclickAttr}>
                ${showSender && !out ? `<div class="msg-sender">${escapeHtml(senderName)}</div>` : ''}
                ${quoteHtml}
                <div class="msg-text">${displayText}</div>
                <div class="msg-time">
                    <span>${m.ts.replace('T', ' ')}</span>
                    ${hopsBadge}
                </div>
            </div>`;
        }).join('');
        box.scrollTop = box.scrollHeight;
        
        setTimeout(() => {
            if (typeof loadLastPrivateTimes === 'function') {
                loadLastPrivateTimes();
            }
        }, 500);
    } catch(e) {
        console.error(e);
    }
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
            
            if (getCurrentDestination() === dest) {
                await loadMessages();
            }
            
            if (typeof updateMessageCount === 'function') {
                updateMessageCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                loadUnreadCounts();
            }
            clearUnreadCount(dest);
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
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: 'База данных очищена!',
                details: `Удалено сообщений: ${result.deleted_messages}\nУдалено пакетов: ${result.deleted_packets}\nСостояние бота: ${result.bot_state_reset ? 'сброшено' : 'без изменений'}`,
                confirmText: 'OK',
                cancelText: ''
            });
            
            await loadMessages();
            if (typeof updateMessageCount === 'function') {
                updateMessageCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                loadUnreadCounts();
            }
            
            unreadCounts = {};
            updateNodeListDisplay();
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

// ==================== УПРАВЛЕНИЕ ЧАТАМИ В БОКОВОЙ ПАНЕЛИ ====================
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
    
    updateClearButton();
    cancelReply();
    loadMessages();
}

async function markAsRead(nodeId) {
    try {
        const response = await fetch('/api/mark_read', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({node_id: nodeId})
        });
        
        const result = await response.json();
        
        if (result.had_unread) {
            if (unreadCounts[nodeId]) delete unreadCounts[nodeId];
            
            if (nodeId === 'broadcast') {
                const broadcastItem = document.querySelector('#broadcast-container .broadcast');
                if (broadcastItem) {
                    const badge = broadcastItem.querySelector('.unread-badge');
                    if (badge) badge.remove();
                    broadcastItem.classList.remove('unread');
                }
            } else if (nodeId.startsWith('channel_')) {
                const channelItem = document.querySelector(`#channels-container-sidebar .channel-item[data-id="${nodeId}"]`);
                if (channelItem) {
                    const badge = channelItem.querySelector('.unread-badge');
                    if (badge) badge.remove();
                    channelItem.classList.remove('unread');
                }
            } else {
                const nodeItem = document.querySelector(`#private-chats-container .node-item[data-id="${nodeId}"]`);
                if (nodeItem) {
                    const badge = nodeItem.querySelector('.unread-badge');
                    if (badge) badge.remove();
                    nodeItem.classList.remove('unread');
                }
            }
            
            updateNodeListDisplay();
            console.log(`✅ Marked as read: ${nodeId} (had unread messages)`);
        } else {
            console.log(`⏭️ Mark as read skipped for ${nodeId}: no unread messages`);
        }
    } catch(e) {
        console.error('markAsRead error:', e);
    }
}

function toggleHideOffline() {
    hideOffline = document.getElementById('hide-offline-toggle').checked;
    updatePrivateChatsList();
    updateNodeListDisplay();
}

// ==================== ОБНОВЛЕНИЕ СПИСКОВ В БОКОВОЙ ПАНЕЛИ ====================
function updatePrivateChatsList() {
    const container = document.getElementById('private-chats-container');
    if (!container) return;
    
    const sortedNodes = [...allNodes].sort((a, b) => {
        const aOnline = isOnline(a.lastSeen);
        const bOnline = isOnline(b.lastSeen);
        if (aOnline && !bOnline) return -1;
        if (!aOnline && bOnline) return 1;
        
        const aLastTime = lastPrivateTimes[a.id] ? new Date(lastPrivateTimes[a.id]).getTime() : 0;
        const bLastTime = lastPrivateTimes[b.id] ? new Date(lastPrivateTimes[b.id]).getTime() : 0;
        if (aLastTime > bLastTime) return -1;
        if (aLastTime < bLastTime) return 1;
        
        return (a.longName || a.id).localeCompare(b.longName || b.id);
    });
    
    container.innerHTML = '';
    
    let visibleCount = 0;
    
    sortedNodes.forEach(n => {
        if (!n.id) return;
        
        const online = isOnline(n.lastSeen);
        
        if (hideOffline && !online) return;
        
        const div = document.createElement('div');
        div.className = 'node-item';
        div.dataset.id = n.id;
        div.onclick = () => selectDest(div);
        
        const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
        const timeAgo = ago(n.lastSeen);
        const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
        const role = n.role || 'CLIENT';
        const roleClass = role === 'CLIENT_MUTE' ? 'client-mute' : (role === 'ROUTER' || role === 'REPEATER' ? 'router' : '');
        
        const unreadCount = unreadCounts[n.id] || 0;
        if (unreadCount > 0) div.classList.add('unread');
        if (!online) div.classList.add('offline');
        
        div.innerHTML = `
            <div class="node-dot ${online ? 'online' : 'offline'}"></div>
            <div class="node-info">
                <div class="node-name">
                    ${escapeHtml(displayName)}
                    <span class="node-role ${roleClass}">${role}</span>
                </div>
                <div class="node-id">${n.id}</div>
                <div class="node-time"><span class="node-time-icon">🕐</span><span>${timeAgo}</span></div>
            </div>
            ${unreadCount > 0 ? `<span class="unread-badge">${unreadCount}</span>` : ''}
        `;
        container.appendChild(div);
        visibleCount++;
    });
    
    const totalNodes = allNodes.length;
    const statsDiv = document.getElementById('filter-stats');
    if (statsDiv) {
        const channelCount = channelsList.length;
        if (hideOffline) {
            statsDiv.innerHTML = `📊 Показано ${visibleCount} из ${totalNodes} узлов | 🔒 Каналов: ${channelCount}`;
        } else {
            statsDiv.innerHTML = `📊 Всего узлов: ${totalNodes} | 🔒 Каналов: ${channelCount}`;
        }
    }
}

function updateChannelsInSidebar() {
    const container = document.getElementById('channels-container-sidebar');
    const group = document.getElementById('channels-group');
    
    if (!container || !group) return;
    
    container.innerHTML = '';
    
    if (channelsList.length === 0) {
        group.style.display = 'none';
        return;
    }
    
    group.style.display = 'block';
    
    for (const ch of channelsList) {
        const channelId = `channel_${ch.index}`;
        const div = document.createElement('div');
        div.className = 'node-item channel-item';
        div.dataset.id = channelId;
        div.dataset.channelIndex = ch.index;
        div.dataset.channelName = ch.name;
        div.onclick = () => selectDest(div);
        
        const unreadCount = unreadCounts[channelId] || 0;
        if (unreadCount > 0) div.classList.add('unread');
        
        div.innerHTML = `
            <div class="node-dot channel"></div>
            <div class="node-info">
                <div class="node-name">🔒 ${escapeHtml(ch.name)}</div>
                <div class="node-id">канал #${ch.index}</div>
                <div class="node-time"><span class="node-time-icon">🔐</span><span>PSK: ${ch.psk_preview || 'есть'}</span></div>
            </div>
            ${unreadCount > 0 ? `<span class="unread-badge">${unreadCount}</span>` : ''}
        `;
        
        container.appendChild(div);
    }
}

function updateNodeListDisplay() {
    const privateItems = document.querySelectorAll('#private-chats-container .node-item');
    privateItems.forEach(item => {
        const nodeId = item.dataset.id;
        const unreadCount = unreadCounts[nodeId] || 0;
        const details = nodeDetails[nodeId];
        const online = details ? isOnline(details.lastSeen) : false;
        
        const dot = item.querySelector('.node-dot');
        if (dot) {
            dot.className = `node-dot ${online ? 'online' : 'offline'}`;
        }
        
        const timeSpan = item.querySelector('.node-time span:last-child');
        if (timeSpan && details) {
            timeSpan.textContent = ago(details.lastSeen);
        }
        
        let badge = item.querySelector('.unread-badge');
        if (unreadCount > 0) {
            if (!badge) {
                badge = document.createElement('span');
                badge.className = 'unread-badge';
                item.querySelector('.node-info').appendChild(badge);
            }
            badge.textContent = unreadCount;
            item.classList.add('unread');
        } else {
            if (badge) badge.remove();
            item.classList.remove('unread');
        }
        
        if (hideOffline && !online) {
            item.classList.add('offline-hidden');
        } else {
            item.classList.remove('offline-hidden');
        }
    });
    
    const channelItems = document.querySelectorAll('#channels-container-sidebar .channel-item');
    channelItems.forEach(item => {
        const channelId = item.dataset.id;
        const unreadCount = unreadCounts[channelId] || 0;
        
        let badge = item.querySelector('.unread-badge');
        if (unreadCount > 0) {
            if (!badge) {
                badge = document.createElement('span');
                badge.className = 'unread-badge';
                item.querySelector('.node-info').appendChild(badge);
            }
            badge.textContent = unreadCount;
            item.classList.add('unread');
        } else {
            if (badge) badge.remove();
            item.classList.remove('unread');
        }
    });
    
    const broadcastItem = document.querySelector('#broadcast-container .broadcast');
    if (broadcastItem) {
        const unreadCount = unreadCounts['broadcast'] || 0;
        let badge = broadcastItem.querySelector('.unread-badge');
        if (unreadCount > 0) {
            if (!badge) {
                badge = document.createElement('span');
                badge.className = 'unread-badge';
                broadcastItem.querySelector('.node-info').appendChild(badge);
            }
            badge.textContent = unreadCount;
            broadcastItem.classList.add('unread');
        } else {
            if (badge) badge.remove();
            broadcastItem.classList.remove('unread');
        }
    }
}

// ==================== ТАБЛИЦА УЗЛОВ ====================
function clearNodeSelection() {
    selectedNodes.clear();
    lastClickedNodeId = null;
    document.querySelectorAll('#nodes-table tr').forEach(row => {
        row.classList.remove('selected-row');
    });
    updateBatchActions();
}

function updateBatchActions() {
    const selectedCount = selectedNodes.size;
    const actionsDiv = document.getElementById('batch-actions-top');
    const selectedCountSpan = document.getElementById('selected-count-top');
    
    if (selectedCount > 0) {
        if (actionsDiv) {
            selectedCountSpan.innerHTML = `📌 Выбрано: ${selectedCount} узлов`;
            actionsDiv.style.display = 'flex';
            actionsDiv.style.alignItems = 'center';
        }
    } else {
        if (actionsDiv) actionsDiv.style.display = 'none';
    }
}

function toggleNodeSelection(nodeId, event) {
    const row = document.querySelector(`#nodes-table tr[data-node-id="${nodeId}"]`);
    if (!row) return;
    
    if (selectedNodes.has(nodeId)) {
        selectedNodes.delete(nodeId);
        row.classList.remove('selected-row');
    } else {
        selectedNodes.add(nodeId);
        row.classList.add('selected-row');
    }
    lastClickedNodeId = nodeId;
    updateBatchActions();
}

function handleNodeRowClick(event, nodeId) {
    if (event.ctrlKey) {
        event.stopPropagation();
        toggleNodeSelection(nodeId, event);
    }
}

async function confirmDeleteSelected() {
    const count = selectedNodes.size;
    if (count === 0) return;
    
    const nodeNames = [];
    for (const nodeId of selectedNodes) {
        const details = nodeDetails[nodeId];
        const shortName = details ? (details.shortName || nodeId.slice(-4)) : nodeId.slice(-4);
        const longName = details ? details.longName : nodeId;
        nodeNames.push(`${longName} (${shortName})`);
    }
    
    const nodeListText = nodeNames.slice(0, 10).join('\n  • ') + (nodeNames.length > 10 ? `\n  • ... и еще ${nodeNames.length - 10} узлов` : '');
    
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Удаление узлов',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: `Вы действительно хотите удалить ${count} узел(ов) из базы данных?`,
        chatName: nodeListText,
        details: 'Будут удалены:\n- Информация об узлах\n- Все сообщения от/к этим узлам\n- Позиции и телеметрия\n- Traceroute данные',
        confirmText: '🗑️ Да, удалить',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    const nodesToDelete = Array.from(selectedNodes);
    
    try {
        const response = await fetch('/api/nodes/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ node_ids: nodesToDelete })
        });
        
        const result = await response.json();
        
        if (result.ok) {
            const details = result.details || {};
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: `Удалено ${result.deleted_count || nodesToDelete.length} узлов`,
                details: `Узлов: ${details.nodes || nodesToDelete.length}\nСообщений: ${details.messages || 0}\nПакетов: ${details.packets || 0}\nПозиций: ${details.positions || 0}\nТелеметрии: ${details.telemetry || 0}\nTraceroute: ${details.traceroutes || 0}\nСостояние бота: ${result.bot_state_updated ? 'обновлено' : 'без изменений'}`,
                confirmText: 'OK',
                cancelText: ''
            });
            
            clearNodeSelection();
            await loadNodes();
            if (typeof updateMessageCount === 'function') {
                updateMessageCount();
            }
            await loadMessages();
            if (typeof loadTraceroutes === 'function') {
                loadTraceroutes();
            }
            if (typeof updateNodeCount === 'function') {
                updateNodeCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                loadUnreadCounts();
            }
            
            const currentDestId = getCurrentDestination();
            if (selectedNodes.has(currentDestId) || nodesToDelete.includes(currentDestId)) {
                const broadcastItem = document.querySelector('#broadcast-container .broadcast');
                if (broadcastItem) {
                    selectDest(broadcastItem);
                }
            }
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: 'Не удалось удалить узлы',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Delete nodes error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: 'Не удалось удалить узлы',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function confirmDeleteAllNodes() {
    const nodesToDelete = allNodes.filter(n => n.id !== myId);
    
    if (nodesToDelete.length === 0) {
        await showConfirmDialog({
            type: 'warning',
            title: 'Нет узлов для удаления',
            warning: '',
            message: 'Нет других узлов для удаления, кроме вашей ноды.',
            confirmText: 'OK',
            cancelText: ''
        });
        return;
    }
    
    const nodeNames = nodesToDelete.slice(0, 10).map(n => {
        const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
        const longName = n.longName || n.id;
        return `${longName} (${shortName})`;
    }).join('\n  • ');
    
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Удаление всех узлов',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: `Вы действительно хотите удалить ВСЕ узлы, кроме вашей ноды (${myId})?`,
        chatName: `Будет удалено ${nodesToDelete.length} узлов:\n  • ${nodeNames}${nodesToDelete.length > 10 ? `\n  • ... и еще ${nodesToDelete.length - 10} узлов` : ''}`,
        details: 'Будут удалены:\n- Информация об узлах\n- Все сообщения от/к этим узлам\n- Позиции и телеметрия\n- Traceroute данные\n\nВаша нода и её сообщения останутся нетронутыми.',
        confirmText: '🗑️ Да, удалить все',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    const nodeIdsToDelete = nodesToDelete.map(n => n.id);
    
    try {
        const response = await fetch('/api/nodes/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ node_ids: nodeIdsToDelete })
        });
        
        const result = await response.json();
        
        if (result.ok) {
            const details = result.details || {};
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: `Удалено ${result.deleted_count || nodesToDelete.length} узлов`,
                details: `Узлов: ${details.nodes || nodesToDelete.length}\nСообщений: ${details.messages || 0}\nПакетов: ${details.packets || 0}\nПозиций: ${details.positions || 0}\nТелеметрии: ${details.telemetry || 0}\nTraceroute: ${details.traceroutes || 0}\nСостояние бота: ${result.bot_state_updated ? 'обновлено' : 'без изменений'}`,
                confirmText: 'OK',
                cancelText: ''
            });
            
            clearNodeSelection();
            await loadNodes();
            if (typeof updateMessageCount === 'function') {
                updateMessageCount();
            }
            await loadMessages();
            if (typeof loadTraceroutes === 'function') {
                loadTraceroutes();
            }
            if (typeof updateNodeCount === 'function') {
                updateNodeCount();
            }
            if (typeof loadUnreadCounts === 'function') {
                loadUnreadCounts();
            }
            
            const broadcastItem = document.querySelector('#broadcast-container .broadcast');
            if (broadcastItem) {
                selectDest(broadcastItem);
            }
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: 'Не удалось удалить узлы',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Delete all nodes error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: 'Не удалось удалить узлы',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

function sortNodes(nodes, field, direction) {
    return [...nodes].sort((a, b) => {
        let aVal, bVal;
        
        switch(field) {
            case 'id':
                aVal = a.id || '';
                bVal = b.id || '';
                break;
            case 'name':
                aVal = (a.longName || a.id || '').toLowerCase();
                bVal = (b.longName || b.id || '').toLowerCase();
                break;
            case 'short':
                aVal = (a.shortName || '').toLowerCase();
                bVal = (b.shortName || '').toLowerCase();
                break;
            case 'role':
                aVal = (a.role || 'CLIENT').toLowerCase();
                bVal = (b.role || 'CLIENT').toLowerCase();
                break;
            case 'model':
                aVal = (a.hwModel || '').toLowerCase();
                bVal = (b.hwModel || '').toLowerCase();
                break;
            case 'coords':
                aVal = (a.latitude && a.longitude) ? `${a.latitude},${a.longitude}` : '';
                bVal = (b.latitude && b.longitude) ? `${b.latitude},${b.longitude}` : '';
                break;
            case 'battery':
                aVal = a.batteryLevel !== undefined ? a.batteryLevel : (a.voltage !== undefined ? a.voltage : -1);
                bVal = b.batteryLevel !== undefined ? b.batteryLevel : (b.voltage !== undefined ? b.voltage : -1);
                break;
            case 'lastseen':
                aVal = a.lastSeen ? new Date(a.lastSeen).getTime() : 0;
                bVal = b.lastSeen ? new Date(b.lastSeen).getTime() : 0;
                break;
            case 'changed':
                const aChanges = nodeChanges[a.id] ? nodeChanges[a.id].change_count : 0;
                const bChanges = nodeChanges[b.id] ? nodeChanges[b.id].change_count : 0;
                aVal = aChanges;
                bVal = bChanges;
                break;
            default:
                aVal = a.lastSeen ? new Date(a.lastSeen).getTime() : 0;
                bVal = b.lastSeen ? new Date(b.lastSeen).getTime() : 0;
        }
        
        if (direction === 'asc') {
            return aVal > bVal ? 1 : (aVal < bVal ? -1 : 0);
        } else {
            return aVal < bVal ? 1 : (aVal > bVal ? -1 : 0);
        }
    });
}

function updateNodesTable() {
    const sortedNodes = sortNodes(allNodes, currentSort.field, currentSort.direction);
    
    const nodesTable = document.getElementById('nodes-table');
    if (nodesTable) {
        nodesTable.innerHTML = sortedNodes.map(n => {
            if (!n.id) return '';
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
            const role = n.role || 'CLIENT';
            const coords = (n.latitude && n.longitude) ? `${n.latitude.toFixed(5)}°, ${n.longitude.toFixed(5)}°` : '—';
            let batteryHtml = '—';
            if (n.batteryLevel !== null && n.batteryLevel !== undefined) {
                const level = Math.min(100, Math.max(0, n.batteryLevel));
                let color = '#4ade80';
                if (level < 20) color = '#f87171';
                else if (level < 50) color = '#fbbf24';
                batteryHtml = `<div style="display:flex;align-items:center;gap:4px"><div class="battery-bar" style="width:40px"><div class="battery-fill" style="width:${level}%;background:${color}"></div></div><span style="color:${color}">${level}%</span></div>`;
            } else if (n.voltage !== null && n.voltage !== undefined) {
                batteryHtml = `${n.voltage.toFixed(2)}V`;
            }
            
            const changeCount = nodeChanges[n.id] ? nodeChanges[n.id].change_count : 0;
            const changeDisplay = changeCount > 0 ? `<span class="change-indicator" style="display:inline-block; margin-left:6px;" title="PKI изменился ${changeCount} раз"></span> 🔴 ${changeCount}` : '—';
            
            const isSelected = selectedNodes.has(n.id);
            
            return `
                <tr data-node-id="${escapeHtml(n.id)}" class="${isSelected ? 'selected-row' : ''}">
                    <td class="mono blue" onclick="handleNodeRowClick(event, '${escapeHtml(n.id)}')">${escapeHtml(n.id)}</td>
                    <td>${escapeHtml(displayName)}</td>
                    <td><span class="chip">${escapeHtml(shortName)}</span></td>
                    <td>${getRoleBadge(role)}</td>
                    <td class="muted">${escapeHtml(n.hwModel || '—')}</td>
                    <td class="coord">${coords}</td>
                    <td>${batteryHtml}</td>
                    <td class="${isOnline(n.lastSeen) ? 'green' : 'muted'}">${ago(n.lastSeen)}</td>
                    <td class="${changeCount > 0 ? 'red' : 'muted'}">${changeDisplay}</td>
                </tr>
            `;
        }).join('');
    }
    
    const headers = document.querySelectorAll('#nodes-table-container th');
    headers.forEach(th => {
        const field = th.dataset.sort;
        th.classList.remove('sort-active', 'sort-asc', 'sort-desc');
        if (field === currentSort.field) {
            th.classList.add('sort-active', currentSort.direction === 'asc' ? 'sort-asc' : 'sort-desc');
        }
    });
    
    updateBatchActions();
}

function setSort(field) {
    if (currentSort.field === field) {
        currentSort.direction = currentSort.direction === 'asc' ? 'desc' : 'asc';
    } else {
        currentSort.field = field;
        currentSort.direction = 'desc';
    }
    updateNodesTable();
}

function initSortHandlers() {
    const headers = document.querySelectorAll('#nodes-table-container th');
    headers.forEach(th => {
        th.removeEventListener('click', initSortHandlers);
        th.addEventListener('click', (e) => {
            if (th.dataset.sort) {
                setSort(th.dataset.sort);
            }
        });
    });
}

// ==================== ЗАГРУЗКА ДАННЫХ ====================
async function loadNodeChanges() {
    try {
        const r = await fetch('/api/nodes_with_changes');
        const data = await r.json();
        nodeChanges = {};
        for (const node of data) {
            if (node.has_changes || node.change_count > 0) {
                nodeChanges[node.node_id] = {
                    change_count: node.change_count,
                    first_seen: node.first_seen,
                    last_seen: node.last_seen
                };
            }
        }
        updateNodeListDisplay();
        updateNodesTable();
    } catch(e) {
        console.error('loadNodeChanges error:', e);
    }
}

async function loadUnreadCounts() {
    try {
        const r = await fetch('/api/unread');
        const data = await r.json();
        unreadCounts = data;
        updateNodeListDisplay();
    } catch(e) {
        console.error('loadUnreadCounts error:', e);
    }
}

async function loadLastPrivateTimes() {
    try {
        const r = await fetch('/api/last_private_time');
        lastPrivateTimes = await r.json();
        updatePrivateChatsList();
        updateNodeListDisplay();
    } catch(e) {
        console.error('loadLastPrivateTimes error:', e);
    }
}

async function loadNodes() {
    try {
        const r = await fetch('/api/nodes');
        const nodes = await r.json();
        
        const validNodes = nodes.filter(n => n.id && n.id !== null && n.id !== 'null');
        
        allNodes = validNodes;
        nodeMap = {};
        nodeDetails = {};
        nodePositions = {};
        nodeTelemetry = {};
        
        validNodes.forEach(n => {
            nodeMap[n.id] = n.longName || n.id;
            nodeDetails[n.id] = {
                longName: n.longName || n.id,
                shortName: n.shortName || (n.id ? n.id.slice(-4) : '????'),
                lastSeen: n.lastSeen,
                role: n.role || 'CLIENT',
                hwModel: n.hwModel || '—'
            };
            if (n.latitude && n.longitude) {
                nodePositions[n.id] = { lat: n.latitude, lon: n.longitude };
            }
            if (n.batteryLevel !== undefined || n.voltage !== undefined) {
                nodeTelemetry[n.id] = {
                    batteryLevel: n.batteryLevel,
                    voltage: n.voltage
                };
            }
        });
        
        updatePrivateChatsList();
        updateNodesTable();
        initSortHandlers();
        if (typeof updateTraceSelect === 'function') {
            updateTraceSelect();
        }
        if (typeof updateNodeCount === 'function') {
            updateNodeCount();
        }
        
        await loadNodeChanges();
        updateGlobals();
    } catch(e) {
        console.error('loadNodes error:', e);
    }
}

// ==================== КАНАЛЫ ====================
async function loadChannels() {
    const container = document.getElementById('channels-container');
    if (!container) return;
    
    container.innerHTML = '<div style="text-align:center;padding:40px;">🔄 Загрузка информации о каналах...</div>';
    
    try {
        const r = await fetch('/api/channels');
        const data = await r.json();
        
        if (data.error) {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${data.error}</div>`;
            return;
        }
        
        channelsList = [];
        if (data.channels && data.channels.length > 0) {
            channelsList = data.channels.filter(ch => 
                ch.index !== 0 && ch.name && ch.name.trim() !== '' && ch.has_psk === true
            );
            
            updateChannelsInSidebar();
        }
        
        if (!data.channels || data.channels.length === 0) {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#6b7280;">
                📻 Нет данных о каналах<br><br>
                <button class="btn-primary" onclick="refreshChannels()">🔄 Обновить</button>
            </div>`;
            return;
        }
        
        let html = `
            <div class="config-section">
                <div class="config-section-title">📡 ИНФОРМАЦИЯ О КАНАЛАХ</div>
                <table class="config-table">
        `;
        
        html += `<tr><td class="config-label">Всего каналов:</td><td class="config-value">${data.count || data.channels.length}</td></tr>`;
        if (data.primary_channel) {
            html += `<tr><td class="config-label">Первичный канал:</td><td class="config-value">${escapeHtml(data.primary_channel.name || 'Канал ' + data.primary_channel.index)} (индекс ${data.primary_channel.index})</td></tr>`;
        }
        if (data.cached_at) {
            const cacheDate = new Date(data.cached_at);
            const cacheStr = cacheDate.toLocaleString();
            html += `<tr><td class="config-label">Загружено:</td><td class="config-value muted">${cacheStr} <span style="font-size:10px;">(при старте коллектора)</span></td></tr>`;
        }
        html += `</table></div>`;
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📻 СПИСОК КАНАЛОВ</div>
                <div class="table-wrap">
                    <table class="config-table">
                        <thead>
                            <tr><th>Индекс</th><th>Имя</th><th>Роль</th><th>PSK</th><th>Uplink</th><th>Downlink</th></tr>
                        </thead>
                        <tbody>
        `;
        
        for (const ch of data.channels) {
            let roleClass = 'channel-disabled';
            let roleName = '⚫ DISABLED';
            
            if (ch.role === 'PRIMARY') {
                roleClass = 'channel-primary';
                roleName = '🔷 PRIMARY';
            } else if (ch.role === 'SECONDARY') {
                roleClass = 'channel-secondary';
                roleName = '🔹 SECONDARY';
            }
            
            let pskHtml = '';
            if (ch.has_psk) {
                pskHtml = `<span class="psk-present" title="${escapeHtml(ch.psk_preview || '')}">🔐 Есть (${ch.psk_preview || '...'})</span>`;
            } else {
                pskHtml = '<span class="psk-missing">❌ Нет</span>';
            }
            
            html += `<tr><td class="mono">${ch.index}</td><td><strong>${escapeHtml(ch.name || '—')}</strong></td><td><span class="channel-badge ${roleClass}">${roleName}</span></td><td>${pskHtml}</td><td>${ch.uplink_enabled ? '✅ Да' : '❌ Нет'}</td><td>${ch.downlink_enabled ? '✅ Да' : '❌ Нет'}</td></tr>`;
        }
        
        html += `</tbody>点心</div></div>`;
        container.innerHTML = html;
        
    } catch(e) {
        console.error('loadChannels error:', e);
        container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">
            ❌ Ошибка загрузки информации о каналах<br><br>
            <button class="btn-primary" onclick="loadChannels()">🔄 Повторить</button>
        </div>`;
    }
}

async function refreshChannels() {
    const container = document.getElementById('channels-container');
    if (!container) return;
    
    container.innerHTML = '<div style="text-align:center;padding:40px;">🔄 Запрос информации о каналах с устройства...<br><small>Это может занять несколько секунд</small></div>';
    
    try {
        const r = await fetch('/api/channels/refresh');
        const data = await r.json();
        
        if (data.ok) {
            await loadChannels();
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: `Каналы обновлены! Загружено ${data.count} каналов.`,
                confirmText: 'OK',
                cancelText: ''
            });
        } else {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${data.error || 'Не удалось обновить каналы'}<br><br><button class="btn-primary" onclick="refreshChannels()">🔄 Повторить</button></div>`;
        }
    } catch(e) {
        console.error('refreshChannels error:', e);
        container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка при обновлении каналов: ${e.message}<br><br><button class="btn-primary" onclick="refreshChannels()">🔄 Повторить</button></div>`;
    }
}

// ==================== КОНФИГУРАЦИЯ ====================
async function loadMyConfig() {
    try {
        const r = await fetch('/api/myconfig');
        const config = await r.json();
        const container = document.getElementById('config-container');
        
        if (config.error) {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${config.error}</div>`;
            return;
        }
        
        let loraConfig = {};
        try {
            const loraR = await fetch('/api/lora_config');
            loraConfig = await loraR.json();
            if (loraConfig.error) loraConfig = {};
        } catch(e) {
            console.error('LoRa config error:', e);
        }
        
        let html = '';
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📱 УСТРОЙСТВО</div>
                <table class="config-table">
                    <tr><td class="config-label">Название:</td><td class="config-value">${escapeHtml(config.owner?.long_name || '—')}</td></tr>
                    <tr><td class="config-label">Короткое имя:</td><td class="config-value">${escapeHtml(config.owner?.short_name || '—')}</td></tr>
                    <tr><td class="config-label">Модель:</td><td class="config-value">${escapeHtml(config.device?.model || '—')}</td></tr>
                    <tr><td class="config-label">Роль:</td><td class="config-value">${escapeHtml(config.device?.role || 'CLIENT')}</td></tr>
                    <tr><td class="config-label">ID ноды:</td><td class="config-value mono">${escapeHtml(myId || '—')}</td></tr>
                </table>
            </div>
        `;
        
        const lat = config.location?.latitude;
        const lon = config.location?.longitude;
        const locationStr = (lat && lon) ? `${lat.toFixed(5)}°, ${lon.toFixed(5)}°` : '—';
        html += `
            <div class="config-section">
                <div class="config-section-title">📍 МЕСТОПОЛОЖЕНИЕ</div>
                <table class="config-table">
                    <tr><td class="config-label">Координаты:</td><td class="config-value">${escapeHtml(locationStr)}</td></tr>
                    <tr><td class="config-label">Высота:</td><td class="config-value">${config.location?.altitude ? config.location.altitude + ' м' : '—'}<tr></tr>
                </table>
            </div>
        `;
        
        let batteryHtml = '—';
        if (config.power?.battery_level !== null && config.power?.battery_level !== undefined) {
            const level = Math.min(100, Math.max(0, config.power.battery_level));
            let color = '#4ade80';
            if (level < 20) color = '#f87171';
            else if (level < 50) color = '#fbbf24';
            batteryHtml = `
                <div style="display:flex;align-items:center;gap:8px;">
                    <span>${level}%</span>
                    <div class="battery-level"><div class="battery-level-fill" style="width:${level}%;background:${color}"></div></div>
                </div>
            `;
        } else if (config.power?.voltage) {
            batteryHtml = `${config.power.voltage.toFixed(2)}V`;
        }
        
        html += `
            <div class="config-section">
                <div class="config-section-title">🔋 ПИТАНИЕ</div>
                <table class="config-table">
                    <tr><td class="config-label">Батарея:</td><td class="config-value">${batteryHtml}</td></tr>
                    <tr><td class="config-label">Напряжение:</td><td class="config-value">${config.power?.voltage ? config.power.voltage.toFixed(2) + 'V' : '—'}</td></tr>
                </table>
            </div>
        `;
        
        if (Object.keys(loraConfig).length > 0 && !loraConfig.error) {
            const regionMap = {
                0: 'UNSET', 1: 'US', 2: 'EU_433', 3: 'EU_868', 4: 'CN', 
                5: 'JP', 6: 'ANZ', 7: 'KR', 8: 'TW', 9: 'RU', 10: 'IN', 
                11: 'NZ', 12: 'TH', 13: 'UK_868', 14: 'MY_433', 15: 'MY_919'
            };
            
            const modemMap = {
                0: 'LONG_FAST', 1: 'LONG_SLOW', 2: 'MEDIUM_FAST', 
                3: 'MEDIUM_SLOW', 4: 'SHORT_FAST', 5: 'SHORT_SLOW', 
                6: 'VERY_LONG_SLOW', 7: 'VERY_LONG_FAST'
            };
            
            const regionDisplay = regionMap[loraConfig.region] || loraConfig.region || '—';
            const modemDisplay = modemMap[loraConfig.modem_preset] || loraConfig.modem_preset || '—';
            
            html += `
                <div class="config-section">
                    <div class="config-section-title">📡 LORA НАСТРОЙКИ</div>
                    <table class="config-table">
                        <tr><td class="config-label">Регион:</td><td class="config-value">${escapeHtml(regionDisplay)}</td></tr>
                        <tr><td class="config-label">Modem Preset:</td><td class="config-value">${escapeHtml(modemDisplay)}</td></tr>
                        <tr><td class="config-label">Max Hops:</td><td class="config-value">${loraConfig.hop_limit !== undefined ? loraConfig.hop_limit : '—'}</td></tr>
                        <tr><td class="config-label">TX Power:</td><td class="config-value">${loraConfig.tx_power !== undefined ? loraConfig.tx_power + ' dBm' : '—'}</td></tr>
                        <tr><td class="config-label">Bandwidth:</td><td class="config-value">${loraConfig.bandwidth || '—'}</td></tr>
                        <tr><td class="config-label">Spread Factor:</td><td class="config-value">${loraConfig.spread_factor || '—'}</td></tr>
                        <tr><td class="config-label">Coding Rate:</td><td class="config-value">${loraConfig.coding_rate || '—'}</td></tr>
                        <tr><td class="config-label">TX Enabled:</td><td class="config-value">${loraConfig.tx_enabled ? '✅ Да' : '❌ Нет'}</td></tr>
                        <tr><td class="config-label">Частота (override):</td><td class="config-value">${loraConfig.override_frequency || '—'}</td></tr>
                    </table>
                </div>
            `;
        }
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📊 СТАТИСТИКА</div>
                <table class="config-table">
                    <tr><td class="config-label">Последнее обновление:</td><td class="config-value">${new Date().toLocaleString()}</td></tr>
                </table>
            </div>
        `;
        
        container.innerHTML = html;
        
    } catch(e) {
        console.error('loadMyConfig error:', e);
        document.getElementById('config-container').innerHTML = '<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка загрузки конфигурации</div>';
    }
}

// ==================== БОТ ====================
async function loadBotConfig() {
    try {
        const r = await fetch('/api/bot/config');
        botConfig = await r.json();
        
        const enabledToggle = document.getElementById('bot-enabled-toggle');
        const statusLabel = document.getElementById('bot-status-label');
        
        if (enabledToggle) {
            enabledToggle.checked = botConfig.enabled;
            statusLabel.textContent = botConfig.enabled ? 'Включен' : 'Выключен';
            statusLabel.className = `bot-status ${botConfig.enabled ? 'enabled' : 'disabled'}`;
        }
        
        const broadcastToggle = document.getElementById('bot-broadcast-toggle');
        if (broadcastToggle) {
            broadcastToggle.checked = botConfig.enabled_in_broadcast !== false;
        }
        
        const channelsToggle = document.getElementById('bot-channels-toggle');
        if (channelsToggle) {
            channelsToggle.checked = botConfig.enabled_in_channels !== false;
        }
        
        const privateToggle = document.getElementById('bot-private-toggle');
        if (privateToggle) {
            privateToggle.checked = botConfig.enabled_in_private === true;
        }
        
        const rulesList = document.getElementById('bot-rules-list');
        if (rulesList) {
            rulesList.innerHTML = '';
            for (const [ruleName, ruleData] of Object.entries(botConfig.rules || {})) {
                const ruleDiv = document.createElement('div');
                ruleDiv.className = 'bot-rule-item';
                ruleDiv.innerHTML = `
                    <div>
                        <div class="bot-rule-name">${escapeHtml(ruleName)}</div>
                        <div class="bot-rule-desc">${ruleName === 'ping' || ruleName === 'Ping' ? 'Ответ с traceroute маршрутом' : 'Ответ на команду'}</div>
                    </div>
                    <div class="bot-toggle">
                        <label class="toggle-switch">
                            <input type="checkbox" class="rule-toggle" data-rule="${ruleName}" ${ruleData.enabled ? 'checked' : ''} onchange="toggleRule('${ruleName}')">
                            <span class="toggle-slider"></span>
                        </label>
                    </div>
                `;
                rulesList.appendChild(ruleDiv);
            }
        }
        
        if (botConfig.state) {
            const stateInfo = document.getElementById('bot-state-info');
            if (stateInfo) {
                stateInfo.innerHTML = `
                    Broadcast: #${botConfig.state.broadcast_last_id || 0} | 
                    Каналов: ${botConfig.state.channels_count || 0} | 
                    Личных: ${botConfig.state.private_count || 0}
                `;
            }
        }
    } catch(e) {
        console.error('loadBotConfig error:', e);
    }
}

async function toggleBot() {
    const enabled = document.getElementById('bot-enabled-toggle').checked;
    try {
        const response = await fetch('/api/bot/toggle', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled})
        });
        
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        
        const text = await response.text();
        if (!text || text.trim() === '') {
            throw new Error('Пустой ответ');
        }
        
        const result = JSON.parse(text);
        if (result.ok) {
            botConfig.enabled = enabled;
            const statusLabel = document.getElementById('bot-status-label');
            statusLabel.textContent = enabled ? 'Включен' : 'Выключен';
            statusLabel.className = `bot-status ${enabled ? 'enabled' : 'disabled'}`;
        } else {
            document.getElementById('bot-enabled-toggle').checked = !enabled;
        }
    } catch(e) {
        console.error('toggleBot error:', e);
        document.getElementById('bot-enabled-toggle').checked = !enabled;
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            message: 'Не удалось изменить настройку: ' + e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function toggleBroadcast() {
    const enabled = document.getElementById('bot-broadcast-toggle').checked;
    try {
        const response = await fetch('/api/bot/broadcast/toggle', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled})
        });
        
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        
        const text = await response.text();
        if (!text || text.trim() === '') {
            throw new Error('Пустой ответ');
        }
        
        const result = JSON.parse(text);
        if (!result.ok) {
            document.getElementById('bot-broadcast-toggle').checked = !enabled;
        }
    } catch(e) {
        console.error('toggleBroadcast error:', e);
        document.getElementById('bot-broadcast-toggle').checked = !enabled;
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            message: 'Не удалось изменить настройку: ' + e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function toggleChannels() {
    const enabled = document.getElementById('bot-channels-toggle').checked;
    try {
        const response = await fetch('/api/bot/channels/toggle', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled})
        });
        
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        
        const text = await response.text();
        if (!text || text.trim() === '') {
            throw new Error('Пустой ответ');
        }
        
        const result = JSON.parse(text);
        if (!result.ok) {
            document.getElementById('bot-channels-toggle').checked = !enabled;
        }
    } catch(e) {
        console.error('toggleChannels error:', e);
        document.getElementById('bot-channels-toggle').checked = !enabled;
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            message: 'Не удалось изменить настройку: ' + e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function togglePrivate() {
    const enabled = document.getElementById('bot-private-toggle').checked;
    
    if (enabled) {
        const confirmed = await showConfirmDialog({
            type: 'warning',
            title: 'Подтверждение',
            warning: '⚠️ ВНИМАНИЕ!',
            message: 'Включение бота в личных сообщениях может привести к спаму!\n\nВы уверены, что хотите включить?',
            confirmText: 'Да, включить',
            cancelText: 'Отмена'
        });
        if (!confirmed) {
            document.getElementById('bot-private-toggle').checked = false;
            return;
        }
    }
    
    try {
        const response = await fetch('/api/bot/private/toggle', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled: enabled})
        });
        
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const text = await response.text();
        if (!text || text.trim() === '') {
            throw new Error('Сервер вернул пустой ответ');
        }
        
        let result;
        try {
            result = JSON.parse(text);
        } catch (e) {
            console.error('Raw response:', text);
            throw new Error('Неверный формат ответа от сервера: ' + e.message);
        }
        
        if (result && result.ok) {
            console.log('Private bot toggled:', enabled);
            await loadBotConfig();
        } else {
            document.getElementById('bot-private-toggle').checked = !enabled;
            console.error('Failed to toggle private bot:', result?.error);
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                message: result?.error || 'Не удалось изменить настройку',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('togglePrivate error:', e);
        document.getElementById('bot-private-toggle').checked = !enabled;
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка связи',
            message: 'Не удалось связаться с коллектором: ' + e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function toggleRule(ruleName) {
    const checkbox = document.querySelector(`.rule-toggle[data-rule="${ruleName}"]`);
    const enabled = checkbox.checked;
    try {
        const r = await fetch('/api/bot/rule/toggle', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({rule: ruleName, enabled})
        });
        const result = await r.json();
        if (!result.ok) checkbox.checked = !enabled;
    } catch(e) {
        console.error('toggleRule error:', e);
        checkbox.checked = !enabled;
    }
}

async function resetBotState(chatType) {
    let title, message;
    switch(chatType) {
        case 'broadcast':
            title = 'Сброс Broadcast чата';
            message = 'Сбросить состояние бота для Broadcast чата?\nБот начнет обрабатывать все сообщения заново.';
            break;
        case 'channels':
            title = 'Сброс каналов';
            message = 'Сбросить состояние бота для всех приватных каналов?\nБот начнет обрабатывать сообщения в каналах заново.';
            break;
        case 'private':
            title = 'Сброс личных сообщений';
            message = 'Сбросить состояние бота для личных сообщений?\nБот начнет обрабатывать личные сообщения заново.';
            break;
        case 'all':
            title = 'Полный сброс';
            message = '⚠️ ВНИМАНИЕ! Полный сброс состояния бота!\nБот начнет обрабатывать ВСЕ сообщения заново.\n\nВы уверены?';
            break;
        default:
            return;
    }
    
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: title,
        warning: '⚠️ Это действие изменит поведение бота!',
        message: message,
        confirmText: 'Да, сбросить',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    try {
        const r = await fetch('/api/bot/reset', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({chat_type: chatType})
        });
        const result = await r.json();
        if (result.ok) {
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                message: `Состояние бота для ${chatType} сброшено.`,
                confirmText: 'OK',
                cancelText: ''
            });
            loadBotConfig();
        }
    } catch(e) {
        console.error('resetBotState error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            message: 'Не удалось сбросить состояние бота',
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

// ==================== ВКЛАДКИ ====================
function showTab(name, event) {
    stopTitleBlink();
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    
    if (event && event.target) {
        event.target.classList.add('active');
    } else {
        const tabMap = {
            'chat': 'Чат',
            'nodes': 'Узлы',
            'traceroute': 'Traceroute',
            'channels': 'Каналы',
            'stats': 'Статистика',
            'bot': 'БОТ',
            'config': 'Моя нода'
        };
        const targetText = tabMap[name];
        document.querySelectorAll('.tab').forEach(t => {
            if (t.textContent.includes(targetText)) {
                t.classList.add('active');
            }
        });
    }
    
    document.getElementById('panel-' + name).classList.add('active');
    
    if (name === 'traceroute') {
        if (typeof loadTraceroutes === 'function') {
            loadTraceroutes();
        }
    }
    if (name === 'config') loadMyConfig();
    if (name === 'bot') loadBotConfig();
    if (name === 'channels') loadChannels();
    if (name === 'stats') {
        if (typeof loadNetworkStats === 'function') {
            loadNetworkStats();
        }
    }
    if (name === 'nodes') {
        loadNodes();
    }
}

// ==================== GET MY ID ====================
async function getMyId() {
    try {
        const r = await fetch('/api/me');
        const d = await r.json();
        myId = d.id;
        window.myId = myId;
        console.log('My ID:', myId);
    } catch(e) {
        console.error('getMyId error:', e);
    }
}

// ==================== ИНИЦИАЛИЗАЦИЯ ====================
document.addEventListener('visibilitychange', function() {
    if (!document.hidden) stopTitleBlink();
});

async function init() {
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
    await loadBotConfig();
    await loadLastPrivateTimes();
    await loadChannels();
    connectWebSocket();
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
    
    updateGlobals();
}

init();

setInterval(loadNodes, 30000);
if (typeof loadStats === 'function') {
    setInterval(loadStats, 15000);
}
setInterval(loadMessages, 5000);
if (typeof loadTraceroutes === 'function') {
    setInterval(loadTraceroutes, 10000);
}
setInterval(loadUnreadCounts, 10000);
setInterval(loadBotConfig, 5000);
setInterval(loadLastPrivateTimes, 10000);
setInterval(loadChannels, 60000);
setInterval(loadNodeChanges, 30000);
setInterval(updateClearButton, 1000);
if (typeof updateMessageCount === 'function') {
    setInterval(updateMessageCount, 5000);
}
setInterval(sendWebSocketPing, 30000);
