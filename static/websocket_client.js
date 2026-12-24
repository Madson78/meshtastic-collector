// ==================== WEBSOCKET КЛИЕНТ ====================
// Версия 2.5 - добавлена поддержка логов (log_message)

// Приватные переменные модуля
let ws = null;
let wsReconnectTimer = null;
let wsReconnectAttempts = 0;

// Дополнительная страховка: если событие message_status потеряно при
// переподключении (или сервер отправил его в момент смены соединения),
// периодически перечитываем статусы из БД, пока в чате есть ожидающие иконки.
function syncPendingDeliveryStatuses() {
    if (typeof isChatPanelVisible === 'function' && !isChatPanelVisible()) return;
    const icons = document.querySelectorAll('.msg-status');
    let hasPending = false;
    icons.forEach(el => {
        const icon = (el.textContent || '').trim();
        if (icon === '📤' || icon === '⏳' || icon === '📡') hasPending = true;
    });
    if (hasPending && typeof loadMessages === 'function') {
        loadMessages();
    }
}

function updateStatus(connected) {
    if (typeof window.updateWsStatus === 'function') {
        window.updateWsStatus(connected);
    } else {
        console.warn('WebSocket: window.updateWsStatus не определена');
        window.wsConnected = connected;
    }
}

function connectWebSocket() {
    const wsUrl = `ws://${window.location.hostname}:8766`;
    console.log(`🔌 WebSocket: попытка подключения к ${wsUrl}`);

    if (ws) {
        if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
            console.log('WebSocket: уже подключен или подключается');
            return;
        }
        ws.close();
    }

    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        console.log('✅ WebSocket: соединение установлено');
        updateStatus(true);
        wsReconnectAttempts = 0;
        if (wsReconnectTimer) {
            clearTimeout(wsReconnectTimer);
            wsReconnectTimer = null;
        }
        // ACK/статусы доставки могли прийти, пока WS был отключён
        // (рефреш страницы, переподключение, краткий обрыв). Событие
        // message_status в этот момент теряется, поэтому после каждого
        // (ре)подключения перечитываем сообщения из БД — она источник истины.
        setTimeout(() => {
            if (typeof isChatPanelVisible === 'function' && !isChatPanelVisible()) return;
            if (typeof loadMessages === 'function') {
                console.log('🔄 WebSocket: ресинхронизация статусов доставки из БД');
                loadMessages();
            }
        }, 300);
    };

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            handleWebSocketMessage(data);
        } catch (e) {
            console.error('WebSocket: ошибка парсинга сообщения', e);
        }
    };

    ws.onclose = (event) => {
        console.log(`⚠️ WebSocket: отключен (code=${event.code})`);
        updateStatus(false);

        if (!wsReconnectTimer) {
            const delay = Math.min(30000, 1000 * Math.pow(2, wsReconnectAttempts));
            wsReconnectAttempts++;
            console.log(`🔄 WebSocket: переподключение через ${delay / 1000} сек... (попытка ${wsReconnectAttempts})`);
            wsReconnectTimer = setTimeout(() => {
                wsReconnectTimer = null;
                connectWebSocket();
            }, delay);
        }
    };

    ws.onerror = (error) => {
        console.error('❌ WebSocket: ошибка', error);
        updateStatus(false);
    };
}

function sendWebSocketPing() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'ping' }));
    }
}

// Функция обновления только одного узла в таблице и списке чатов
function updateSingleNode(nodeData) {
    const nodeId = nodeData.node_id;
    
    if (!nodeId) return;
    if (typeof isIgnoredServiceNode === 'function' && isIgnoredServiceNode(nodeId)) return;
    
    // Обновляем в allNodes
    const existingIndex = window.allNodes ? window.allNodes.findIndex(n => n.id === nodeId) : -1;
    if (existingIndex !== -1) {
        // Обновляем существующий узел
        const existingNode = window.allNodes[existingIndex];
        if (nodeData.long_name !== undefined) existingNode.longName = nodeData.long_name;
        if (nodeData.short_name !== undefined) existingNode.shortName = nodeData.short_name;
        if (nodeData.last_seen !== undefined) existingNode.lastSeen = nodeData.last_seen;
        if (nodeData.role !== undefined) existingNode.role = nodeData.role;
        if (nodeData.hw_model !== undefined) existingNode.hwModel = nodeData.hw_model;
        if (nodeData.battery_level !== undefined) existingNode.batteryLevel = nodeData.battery_level;
        if (nodeData.voltage !== undefined) existingNode.voltage = nodeData.voltage;
        if (nodeData.temperature !== undefined) existingNode.temperature = nodeData.temperature;
        if (nodeData.humidity !== undefined) existingNode.humidity = nodeData.humidity;
        if (nodeData.snr !== undefined) existingNode.snr = nodeData.snr;
        if (nodeData.latitude !== undefined) existingNode.latitude = nodeData.latitude;
        if (nodeData.longitude !== undefined) existingNode.longitude = nodeData.longitude;
        if (nodeData.altitude !== undefined) existingNode.altitude = nodeData.altitude;
        if (nodeData.hops_away !== undefined) existingNode.hopsAway = nodeData.hops_away;
    } else {
        // Добавляем новый узел
        if (window.allNodes) {
            window.allNodes.push({
                id: nodeId,
                longName: nodeData.long_name || nodeId,
                shortName: nodeData.short_name || nodeId.slice(-4),
                lastSeen: nodeData.last_seen,
                role: nodeData.role || 'CLIENT',
                hwModel: nodeData.hw_model || '—',
                batteryLevel: nodeData.battery_level,
                voltage: nodeData.voltage,
                temperature: nodeData.temperature,
                humidity: nodeData.humidity,
                snr: nodeData.snr,
                latitude: nodeData.latitude,
                longitude: nodeData.longitude,
                altitude: nodeData.altitude,
                hopsAway: nodeData.hops_away
            });
        }
    }
    
    // Обновляем nodeDetails
    if (!window.nodeDetails) window.nodeDetails = {};
    if (!window.nodeDetails[nodeId]) window.nodeDetails[nodeId] = {};
    
    if (nodeData.long_name !== undefined) window.nodeDetails[nodeId].longName = nodeData.long_name;
    if (nodeData.short_name !== undefined) window.nodeDetails[nodeId].shortName = nodeData.short_name;
    if (nodeData.last_seen !== undefined) window.nodeDetails[nodeId].lastSeen = nodeData.last_seen;
    if (nodeData.role !== undefined) window.nodeDetails[nodeId].role = nodeData.role;
    if (nodeData.hw_model !== undefined) window.nodeDetails[nodeId].hwModel = nodeData.hw_model;
    if (nodeData.latitude !== undefined) window.nodeDetails[nodeId].latitude = nodeData.latitude;
    if (nodeData.longitude !== undefined) window.nodeDetails[nodeId].longitude = nodeData.longitude;
    if (nodeData.altitude !== undefined) window.nodeDetails[nodeId].altitude = nodeData.altitude;
    if (nodeData.hops_away !== undefined) window.nodeDetails[nodeId].hopsAway = nodeData.hops_away;
    if (nodeData.via_mqtt !== undefined) window.nodeDetails[nodeId].viaMqtt = !!nodeData.via_mqtt;
    
    // Обновляем телеметрию
    if (typeof window.updateNodeTelemetry === 'function') {
        window.updateNodeTelemetry(nodeId, {
            batteryLevel: nodeData.battery_level,
            voltage: nodeData.voltage,
            temperature: nodeData.temperature,
            humidity: nodeData.humidity,
            pressure: nodeData.pressure,
            channelUtilization: nodeData.channel_utilization,
            airUtilTx: nodeData.air_util_tx,
            snr: nodeData.snr,
            hopsAway: nodeData.hops_away
        });
    }
    
    // Обновляем только строку в таблице (без перерисовки всей таблицы)
    if (typeof updateNodeInTable === 'function') {
        updateNodeInTable(nodeId);
    }
    
    // Обновляем элемент в списке чатов (без перерисовки всего списка)
    updateNodeInChatList(nodeId);
}

// Функция обновления одного узла в списке чатов
function updateNodeInChatList(nodeId) {
    const nodeItem = document.querySelector(`#private-chats-container .node-item[data-id="${nodeId}"]`);
    if (!nodeItem) {
        // Новый узел: точечного элемента ещё нет — пересобираем список чатов
        if (typeof updatePrivateChatsList === 'function') updatePrivateChatsList();
        return;
    }
    
    const node = window.allNodes ? window.allNodes.find(n => n.id === nodeId) : null;
    if (!node) return;
    
    const online = typeof isOnline === 'function' ? isOnline(node.lastSeen) : false;
    const timeAgo = typeof ago === 'function' ? ago(node.lastSeen) : (node.lastSeen || 'никогда');
    const shortName = node.shortName || (nodeId ? nodeId.slice(-4) : '????');
    const displayName = node.longName ? `${node.longName} (${shortName})` : nodeId;
    const role = node.role || 'CLIENT';
    const roleClass = role === 'CLIENT_MUTE' ? 'client-mute' : (role === 'ROUTER' || role === 'REPEATER' ? 'router' : '');
    const unreadCount = (window.unreadCounts && window.unreadCounts[nodeId]) || 0;
    
    // Обновляем содержимое без пересоздания элемента
    const dot = nodeItem.querySelector('.node-dot');
    if (dot) dot.className = `node-dot ${online ? 'online' : 'offline'}`;
    
    const nameSpan = nodeItem.querySelector('.node-name');
    if (nameSpan) {
        const roleSpan = nameSpan.querySelector('.node-role');
        if (roleSpan) {
            roleSpan.className = `node-role ${roleClass}`;
            roleSpan.textContent = role;
        }
        // Обновляем текст, сохраняя структуру
        let textNode = nameSpan.childNodes[0];
        if (textNode && textNode.nodeType === Node.TEXT_NODE) {
            textNode.textContent = displayName + ' ';
        } else {
            // Если структура нестандартная, обновляем полностью
            nameSpan.innerHTML = `${escapeHtml(displayName)} <span class="node-role ${roleClass}">${role}</span>`;
        }
    }
    
    const timeSpan = nodeItem.querySelector('.node-time span:last-child');
    if (timeSpan) timeSpan.textContent = timeAgo;
    
    // Обновляем бейдж непрочитанных
    let badge = nodeItem.querySelector('.unread-badge');
    if (unreadCount > 0) {
        if (!badge) {
            badge = document.createElement('span');
            badge.className = 'unread-badge';
            const nodeInfo = nodeItem.querySelector('.node-info');
            if (nodeInfo) nodeInfo.appendChild(badge);
        }
        badge.textContent = unreadCount;
        nodeItem.classList.add('unread');
    } else {
        if (badge) badge.remove();
        nodeItem.classList.remove('unread');
    }
    
    // Обновляем класс оффлайн
    const hideOffline = window.hideOffline || false;
    if (hideOffline && !online) {
        nodeItem.classList.add('offline-hidden');
    } else {
        nodeItem.classList.remove('offline-hidden');
    }
    
    // Обновляем класс активного чата (если этот узел активен)
    const currentActiveChatId = window.currentActiveChatId;
    if (currentActiveChatId === nodeId) {
        // Убеждаемся, что класс active есть
        if (!nodeItem.classList.contains('active')) {
            nodeItem.classList.add('active');
        }
    }
}

// Обновление одного узла в select traceroute
function updateTraceSelectNode(nodeId) {
    const traceSelect = document.getElementById('trace-dest');
    if (!traceSelect) return;
    
    const node = window.allNodes ? window.allNodes.find(n => n.id === nodeId) : null;
    if (!node) return;
    
    const online = typeof isOnline === 'function' ? isOnline(node.lastSeen) : false;
    if (!online) return;
    
    const shortName = node.shortName || nodeId.slice(-4);
    const displayName = node.longName ? `${node.longName} (${shortName})` : nodeId;
    const optionValue = nodeId;
    
    // Проверяем, существует ли уже такой option
    let existingOption = traceSelect.querySelector(`option[value="${optionValue}"]`);
    if (!existingOption) {
        const option = document.createElement('option');
        option.value = optionValue;
        option.textContent = `🟢 ${displayName}`;
        traceSelect.appendChild(option);
    } else {
        existingOption.textContent = `🟢 ${displayName}`;
    }
}

// Обновление одного канала в боковой панели
function updateChannelInSidebar(channelData) {
    const channelId = `channel_${channelData.index}`;
    const channelItem = document.querySelector(`#channels-container-sidebar .channel-item[data-id="${channelId}"]`);
    
    if (!channelItem) {
        // Канал не найден, нужно обновить весь список каналов
        if (typeof updateChannelsInSidebar === 'function') {
            updateChannelsInSidebar();
        }
        return;
    }
    
    const unreadCount = (window.unreadCounts && window.unreadCounts[channelId]) || 0;
    
    // Обновляем бейдж непрочитанных
    let badge = channelItem.querySelector('.unread-badge');
    if (unreadCount > 0) {
        if (!badge) {
            badge = document.createElement('span');
            badge.className = 'unread-badge';
            const nodeInfo = channelItem.querySelector('.node-info');
            if (nodeInfo) nodeInfo.appendChild(badge);
        }
        badge.textContent = unreadCount;
        channelItem.classList.add('unread');
    } else {
        if (badge) badge.remove();
        channelItem.classList.remove('unread');
    }
    
    // Обновляем имя канала если изменилось
    const nodeName = channelItem.querySelector('.node-name');
    if (nodeName && channelData.name) {
        nodeName.innerHTML = `🔒 ${escapeHtml(channelData.name)}`;
    }
}

function handleWebSocketMessage(data) {
    console.log('WebSocket: получено сообщение', data.type);

    switch (data.type) {
        case 'new_message':
            updateStatus(true);
            if (typeof handleNewMessage === 'function') {
                handleNewMessage(data.data);
            }
            break;

        case 'node_update':
            updateStatus(true);
            console.log('WebSocket: получено node_update', data.data);
            
            // Точечное обновление узла без перерисовки всего UI
            updateSingleNode(data.data);
            
            // Обновляем select для traceroute
            if (typeof updateTraceSelectNode === 'function') {
                updateTraceSelectNode(data.data.node_id);
            }
            break;

        case 'traceroute_update':
            updateStatus(true);
            const traceroutePanel = document.getElementById('panel-traceroute');
            if (traceroutePanel && traceroutePanel.classList.contains('active')) {
                if (typeof loadTraceroutes === 'function') {
                    loadTraceroutes();
                }
            }
            break;

        case 'chat_cleared':
            updateStatus(true);
            let isCurrent = false;
            if (typeof getCurrentDestination === 'function') {
                const currentDest = getCurrentDestination();
                isCurrent = (data.dest === 'all' || data.dest === currentDest);
            }
            
            if (isCurrent && typeof loadMessages === 'function') {
                loadMessages();
            }
            if (typeof updateMessageCount === 'function') updateMessageCount();
            if (typeof loadUnreadCounts === 'function') loadUnreadCounts();
            break;

        case 'message_status':
            updateStatus(true);
            if (typeof handleMessageStatus === 'function') {
                handleMessageStatus(data.data);
            }
            break;

        case 'device_removal_complete':
            updateStatus(true);
            console.log('WebSocket: device_removal_complete', data.data);
            
            if (typeof handleDeviceRemovalComplete === 'function') {
                handleDeviceRemovalComplete(data.data);
            } else if (typeof window.handleDeviceRemovalComplete === 'function') {
                window.handleDeviceRemovalComplete(data.data);
            }
            
            // Полная перезагрузка узлов (но без мерцания - через 1 секунду)
            setTimeout(() => {
                if (typeof loadNodes === 'function') {
                    loadNodes();
                }
            }, 1000);
            break;

        case 'stats_update':
            updateStatus(true);
            if (typeof loadNetworkStats === 'function') {
                const statsPanel = document.getElementById('panel-stats');
                if (statsPanel && statsPanel.classList.contains('active')) {
                    loadNetworkStats();
                }
            }
            break;

        case 'node_deleted':
            updateStatus(true);
            const deletedNodeId = data.node_id;
            
            // Удаляем узел из allNodes
            if (window.allNodes) {
                const index = window.allNodes.findIndex(n => n.id === deletedNodeId);
                if (index !== -1) {
                    window.allNodes.splice(index, 1);
                }
            }
            
            // Удаляем элемент из списка чатов
            const nodeItem = document.querySelector(`#private-chats-container .node-item[data-id="${deletedNodeId}"]`);
            if (nodeItem) nodeItem.remove();
            
            // Удаляем строку из таблицы
            const tableRow = document.querySelector(`#nodes-table tr[data-node-id="${deletedNodeId}"]`);
            if (tableRow) tableRow.remove();
            
            // Удаляем из select traceroute
            const traceSelect = document.getElementById('trace-dest');
            if (traceSelect) {
                const option = traceSelect.querySelector(`option[value="${deletedNodeId}"]`);
                if (option) option.remove();
            }
            
            // Если удалённый узел был активным чатом, переключаем на Broadcast
            if (window.currentActiveChatId === deletedNodeId) {
                const broadcastItem = document.querySelector('#broadcast-container .broadcast');
                if (broadcastItem && typeof selectDest === 'function') {
                    console.log(`🔄 Удалён активный чат, переключаем на Broadcast`);
                    selectDest(broadcastItem);
                }
            }
            
            // Обновляем счётчики
            if (typeof updateNodeCount === 'function') updateNodeCount();
            break;

        case 'channel_update':
            updateStatus(true);
            if (data.data && data.data.index !== undefined) {
                updateChannelInSidebar(data.data);
            }
            break;

        case 'log_history':
            updateStatus(true);
            if (Array.isArray(data.data) && typeof addLogEntry === 'function') {
                data.data.forEach(entry => addLogEntry(entry, true));
            }
            break;

        case 'log_message':
            updateStatus(true);
            if (typeof addLogEntry === 'function') {
                addLogEntry(data.data);
            }
            break;

        case 'display_frame':
            updateStatus(true);
            if (typeof handleDisplayFrame === 'function') {
                handleDisplayFrame(data.data);
            }
            break;

        case 'discovery_update':
            updateStatus(true);
            if (typeof handleDiscoveryUpdate === 'function') {
                handleDiscoveryUpdate(data.data);
            }
            break;
        case 'pong':
            updateStatus(true);
            break;

        default:
            console.log('WebSocket: неизвестный тип сообщения', data.type);
    }
}

function getWebSocketStatus() {
    return {
        connected: ws && ws.readyState === WebSocket.OPEN,
        readyState: ws ? ws.readyState : -1,
        reconnectAttempts: wsReconnectAttempts
    };
}

function reconnectWebSocket() {
    if (wsReconnectTimer) {
        clearTimeout(wsReconnectTimer);
        wsReconnectTimer = null;
    }
    if (ws) {
        ws.close();
    }
    wsReconnectAttempts = 0;
    connectWebSocket();
}

// Периодическая ресинхронизация статусов доставки из БД (страховка от
// потерянных WS-событий message_status). Интервал 30с — ACK обычно приходит
// в течение 1–2 минут, поэтому задержка незаметна пользователю.
if (!window._deliveryStatusSyncTimer) {
    window._deliveryStatusSyncTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
            syncPendingDeliveryStatuses();
        }
    }, 30000);
}

// Экспортируем функции в глобальную область
window.connectWebSocket = connectWebSocket;
window.syncPendingDeliveryStatuses = syncPendingDeliveryStatuses;
window.sendWebSocketPing = sendWebSocketPing;
window.getWebSocketStatus = getWebSocketStatus;
window.reconnectWebSocket = reconnectWebSocket;
window.updateSingleNode = updateSingleNode;
window.updateNodeInChatList = updateNodeInChatList;
window.updateTraceSelectNode = updateTraceSelectNode;
window.updateChannelInSidebar = updateChannelInSidebar;

console.log('✅ WebSocket клиент v2.5 загружен (поддержка логов)');
