// ==================== Обработка входящих сообщений и узлов ====================
// ==================== ОБРАБОТЧИКИ СООБЩЕНИЙ ====================
// Чат считается действительно открытым, только если активна вкладка «Чат»
// и окно браузера не скрыто. На других вкладках сообщения должны оставаться
// непрочитанными, даже если этот чат был выбран последним.
function isChatPanelVisible() {
    const panel = document.getElementById('panel-chat');
    if (!panel || !panel.classList.contains('active')) return false;
    if (document.visibilityState === 'hidden') return false;
    return true;
}

function handleNewMessage(message) {
    // Счётчик обновляем сразу по WebSocket-событию, не дожидаясь опроса.
    if (typeof applyMessageCountDelta === 'function') applyMessageCountDelta(1);
    if (typeof updateMessageCount === 'function') updateMessageCount();
    // Выбранный чат берём из состояния, а не из DOM: при переходе на другую
    // вкладку визуальная метка снимается, но выбранный чат сохраняется.
    const selectedChatId = (typeof currentActiveChatId !== 'undefined' && currentActiveChatId)
        ? currentActiveChatId
        : getCurrentDestination();
    
    // Определяем тип сообщения
    const isBroadcast = (!message.channel || message.channel === 0) && 
                        (!message.to_id || message.to_id === 'broadcast' || message.to_id === '^all');
    const isPrivateChannel = message.channel > 0;
    const isPrivateMessage = !isBroadcast && !isPrivateChannel;
    
    // Определяем целевой чат
    let targetChat = '';
    if (isPrivateChannel) {
        targetChat = `channel_${message.channel}`;
    } else if (isBroadcast) {
        targetChat = 'broadcast';
    } else {
        targetChat = (message.from_id === myId) ? message.to_id : message.from_id;
    }
    
    // Сообщение относится к выбранному чату, но прочитанным считаем только
    // тогда, когда вкладка «Чат» реально открыта.
    const isSelectedChat = (selectedChatId === targetChat);
    const isCurrentChat = isSelectedChat && isChatPanelVisible();
    
    // Обновляем время последнего сообщения ТОЛЬКО для личных чатов (1-на-1)
    if (isPrivateMessage) {
        const otherParty = (message.from_id === myId) ? message.to_id : message.from_id;
        if (otherParty && otherParty !== 'broadcast' && otherParty !== '^all') {
            lastPrivateTimes[otherParty] = message.ts;
            // Точечное обновление времени в списке чатов
            updateChatTime(otherParty, message.ts);
        }
    }
    
    // Обновляем счётчик непрочитанных
    if (!isCurrentChat) {
        if (unreadCounts[targetChat]) {
            unreadCounts[targetChat]++;
        } else {
            unreadCounts[targetChat] = 1;
        }
        
        // Обновляем только бейдж у конкретного элемента
        updateUnreadBadge(targetChat, unreadCounts[targetChat]);
        
        if (message.from_id !== myId &&
            (typeof isChatNotificationEnabled !== 'function' || isChatNotificationEnabled(targetChat))) {
            const senderName = message.from_name || getShortDisplayName(message.from_id);
            const preview = (message.text || '').replace(/\s+/g, ' ').trim().slice(0, 120);
            showToast({
                title: `💬 ${senderName}`,
                message: preview || 'Новое сообщение',
                chatId: targetChat,
                type: 'info',
                duration: 6000
            });
        }
        
        if (!document.hasFocus()) startTitleBlink();
    } else {
        // Чат активен - сразу отмечаем прочитанным
        markAsReadImmediate(targetChat);
    }
    
    // Добавляем сообщение в чат, если выбран именно он (даже если вкладка
    // сейчас скрыта — при возврате сообщение уже будет на месте)
    if (isSelectedChat) {
        appendMessageToChat(message);
    }
    
    // Обновляем телеметрию и другие данные узла
    if (nodeDetails[message.from_id]) {
        nodeDetails[message.from_id].lastSeen = message.ts;
        if (typeof updateNodeInTable === 'function') {
            updateNodeInTable(message.from_id);
        }
    }
    
    // Обновляем общую статистику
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
        if (typeof updateNodesTable === 'function') updateNodesTable();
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
            
            if (typeof window.updateNodeTelemetry === 'function') {
                window.updateNodeTelemetry(node.node_id, {
                    batteryLevel: node.battery_level,
                    voltage: node.voltage,
                    temperature: node.temperature,
                    humidity: node.humidity,
                    pressure: node.pressure,
                    channelUtilization: node.channel_utilization,
                    airUtilTx: node.air_util_tx,
                    snr: node.snr,
                    hopsAway: node.hops_away
                });
            }
        } else {
            console.log(`🆕 WebSocket: новый узел ${node.node_id} (${node.long_name})`);
            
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
            
            if (typeof window.updateNodeTelemetry === 'function') {
                window.updateNodeTelemetry(node.node_id, {
                    batteryLevel: node.battery_level,
                    voltage: node.voltage,
                    temperature: node.temperature,
                    humidity: node.humidity,
                    pressure: node.pressure,
                    channelUtilization: node.channel_utilization,
                    airUtilTx: node.air_util_tx,
                    snr: node.snr,
                    hopsAway: node.hops_away
                });
            }
            
            console.log(`🆕 Новый узел добавлен в UI: ${newNode.longName} (${newNode.id})`);
        }
        
        if (typeof updateNodeInTable === 'function') {
            updateNodeInTable(node.node_id);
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
    
    let statusHtml = '';
    if (isOutgoing) {
        const status = message.delivery_status || 'SENT';
        const view = typeof deliveryStatusView === 'function'
            ? deliveryStatusView(status, message.error_reason)
            : { icon: '📤', title: 'Отправлено', className: '' };
        statusHtml = `<span class="msg-status" title="${escapeHtml(view.title)}" data-packet-id="${message.packet_id || ''}">${view.icon}</span>`;
    }
    
    if (message.packet_id) {
        messageById[message.packet_id] = {
            from_id: message.from_id, fromName: senderName, text: message.text
        };
    }
    const detailKey = (message.id !== undefined && message.id !== null)
        ? String(message.id)
        : `packet-${message.packet_id || `${Date.now()}-${Math.random()}`}`;
    if (typeof messageDetailsById !== 'undefined') {
        messageDetailsById[detailKey] = message;
    } else if (typeof window !== 'undefined') {
        window.messageDetailsById = window.messageDetailsById || {};
        window.messageDetailsById[detailKey] = message;
    }
    let quoteHtml = getReplyQuoteHtml(message.reply_id);
    let displayText = escapeHtml(message.text);
    if (!quoteHtml && message.text && message.text.startsWith('> [')) {
        const lines = message.text.split('\n');
        const quoteLine = lines[0];
        const restText = lines.slice(1).join('\n').trim();
        quoteHtml = `<div class="msg-quote"><div class="msg-quote-sender">${escapeHtml(quoteLine.substring(2, quoteLine.indexOf(']:') + 1))}</div><div class="msg-quote-text">${escapeHtml(quoteLine.substring(quoteLine.indexOf(']:') + 2))}</div></div>`;
        displayText = escapeHtml(restText) || '<i>Ответ без текста</i>';
    }
    
    const msgDiv = document.createElement('div');
    msgDiv.className = `msg ${isOutgoing ? 'outgoing' : 'incoming'}`;
    if (message.packet_id) {
        msgDiv.setAttribute('data-packet-id', message.packet_id);
    }
    if (!isOutgoing) {
        msgDiv.onclick = () => setReply({
            from_id: message.from_id,
            fromName: senderName,
            text: message.text,
            packetId: message.packet_id || null,
            toId: currentDest
        });
    }
    
    const detailsBtn = `<button type="button" class="msg-details-btn" title="Детали сообщения" onclick="event.stopPropagation(); showMessageDetails('${escapeJsString(detailKey)}')">ℹ️</button>`;

    msgDiv.innerHTML = `
        ${!isOutgoing ? `<div class="msg-sender">${escapeHtml(senderName)}</div>` : ''}
        ${quoteHtml}
        <div class="msg-text">${displayText}</div>
        <div class="msg-time">
            <span>${formatDateTime(message.ts)}</span>
            ${hopsBadge}
            ${statusHtml}
            ${detailsBtn}
        </div>
    `;
    
    const wasAtBottom = typeof isScrolledToBottom === 'function'
        ? isScrolledToBottom(messagesDiv)
        : ((messagesDiv.scrollHeight - messagesDiv.scrollTop - messagesDiv.clientHeight) <= 30);
    const prevScrollTop = messagesDiv.scrollTop;
    messagesDiv.appendChild(msgDiv);
    if (wasAtBottom) {
        messagesDiv.scrollTop = messagesDiv.scrollHeight;
    } else {
        // Не мешаем читать историю: оставляем текущую позицию прокрутки.
        messagesDiv.scrollTop = prevScrollTop;
    }
}
