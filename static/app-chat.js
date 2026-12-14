// ==================== Отправка и загрузка сообщений ====================
// Ключ последнего отрисованного чата: при переключении чата прокручиваем
// вниз, а при фоновом обновлении того же чата сохраняем позицию чтения.
let lastLoadedMessagesKey = null;

// ==================== УПРАВЛЕНИЕ ЧАТОМ ====================
function setReply(msg) {
    msg.packetId = msg.packetId || msg.packet_id || null;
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
    
    const hopInput = document.getElementById('hop-limit');
    const hopLimit = hopInput && hopInput.value !== ''
        ? Math.max(0, Math.min(7, parseInt(hopInput.value, 10) || 0))
        : null;
    const replyId = replyTo && replyTo.packetId ? replyTo.packetId : null;
    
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
            body: JSON.stringify({
                text, dest,
                reply_id: replyId,
                hop_limit: hopLimit
            })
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
        
        const prevScrollTop = box.scrollTop;
        const wasAtBottom = typeof isScrolledToBottom === 'function'
            ? isScrolledToBottom(box)
            : ((box.scrollHeight - box.scrollTop - box.clientHeight) <= 30);
        const chatChanged = lastLoadedMessagesKey !== url;
        lastLoadedMessagesKey = url;
        
        if (msgs.length === 0) {
            box.innerHTML = '<div style="text-align:center;padding:40px;color:#6b7280;">💬 Нет сообщений</div>';
            return;
        }
        
        // В общем чате (Broadcast) и каналах показываем имя отправителя;
        // скрываем его только в личном чате 1-на-1.
        const isPrivateChat = !!(currentDest && currentDest !== 'broadcast' && !isChannel);
        const showSender = !isPrivateChat;
        
        messageById = {};
        box.innerHTML = msgs.map(m => {
            const out = m.outgoing === 1 || m.from_id === myId;
            const senderName = out ? 'Я' : getFullDisplayName(m.from_id);
            if (m.packet_id) {
                messageById[m.packet_id] = { from_id: m.from_id, fromName: senderName, text: m.text };
            }
            const hops = m.hops_away !== undefined ? m.hops_away : 0;
            const hopsBadge = !out ? getHopsBadge(hops) : '';
            
            let statusHtml = '';
            if (out) {
                const status = m.delivery_status || 'SENT';
                let statusIcon = '';
                let statusTitle = '';
                switch (status) {
                    case 'SENDING':
                        statusIcon = '⏳';
                        statusTitle = 'Отправляется...';
                        break;
                    case 'DELIVERED':
                        statusIcon = '✅';
                        statusTitle = 'Доставлено';
                        break;
                    case 'FAILED':
                        statusIcon = '❌';
                        statusTitle = m.error_reason || 'Ошибка доставки';
                        break;
                    default:
                        statusIcon = '📤';
                        statusTitle = 'Отправлено';
                }
                statusHtml = `<span class="msg-status" title="${escapeHtml(statusTitle)}" data-packet-id="${m.packet_id || ''}">${statusIcon}</span>`;
            }
            
            let quoteHtml = getReplyQuoteHtml(m.reply_id);
            let displayText = escapeHtml(m.text);
            if (!quoteHtml && m.text && m.text.startsWith('> [')) {
                const lines = m.text.split('\n');
                const quoteLine = lines[0];
                const restText = lines.slice(1).join('\n').trim();
                quoteHtml = `<div class="msg-quote"><div class="msg-quote-sender">${escapeHtml(quoteLine.substring(2, quoteLine.indexOf(']:') + 1))}</div><div class="msg-quote-text">${escapeHtml(quoteLine.substring(quoteLine.indexOf(']:') + 2))}</div></div>`;
                displayText = escapeHtml(restText) || '<i>Ответ без текста</i>';
            }
            
            const onclickAttr = !out ? `onclick="setReply({from_id:'${escapeJsString(m.from_id)}', fromName:'${escapeJsString(senderName)}', text:'${escapeJsString(m.text)}', packetId:'${escapeJsString(String(m.packet_id || ''))}', toId:currentDest})"` : '';
            const packetIdAttr = m.packet_id ? `data-packet-id="${m.packet_id}"` : '';
            
            return `<div class="msg ${out ? 'outgoing' : 'incoming'}" ${packetIdAttr} ${onclickAttr}>
                ${showSender && !out ? `<div class="msg-sender">${escapeHtml(senderName)}</div>` : ''}
                ${quoteHtml}
                <div class="msg-text">${displayText}</div>
                <div class="msg-time">
                    <span>${formatDateTime(m.ts)}</span>
                    ${hopsBadge}
                    ${statusHtml}
                </div>
            </div>`;
        }).join('');
        if (chatChanged || wasAtBottom) {
            box.scrollTop = box.scrollHeight;
        } else {
            // Пользователь читает историю — не дёргаем чат вниз.
            const maxScroll = Math.max(0, box.scrollHeight - box.clientHeight);
            box.scrollTop = Math.min(prevScrollTop, maxScroll);
        }
        
        setTimeout(() => {
            if (typeof loadLastPrivateTimes === 'function') {
                loadLastPrivateTimes();
            }
        }, 500);
    } catch(e) {
        console.error(e);
    }
}
