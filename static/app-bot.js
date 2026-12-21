// ==================== Управление ботом ====================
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
                const safeName = escapeHtmlAttr(ruleName);
                const isPing = String(ruleName).toLowerCase() === 'ping';
                const targets = [
                    {key: 'broadcast', field: 'reply_in_broadcast', label: '📢 Broadcast'},
                    {key: 'channels', field: 'reply_in_channels', label: '🔒 Каналы'},
                    {key: 'private', field: 'reply_in_private', label: '💬 Личные'},
                ].map(t => `
                    <label class="bot-target">
                        <span class="bot-target-label">${t.label}</span>
                        <span class="toggle-switch">
                            <input type="checkbox" value="${t.key}"
                                data-rule="${safeName}" data-target="${t.key}"
                                ${ruleData[t.field] !== false ? 'checked' : ''}
                                onchange="changeRuleTarget(this)">
                            <span class="toggle-slider"></span>
                        </span>
                    </label>
                `).join('');
                ruleDiv.innerHTML = `
                    <div class="bot-rule-main">
                        <div class="bot-rule-name">${escapeHtml(ruleName)}</div>
                        <div class="bot-rule-desc">${isPing ? 'Ответ с traceroute' : 'Ответ на команду'}</div>
                    </div>
                    <div class="bot-rule-targets">${targets}</div>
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

async function changeRuleTarget(el) {
    const ruleName = el.dataset.rule;
    const target = el.value;
    const enabled = el.checked;
    try {
        const r = await fetch('/api/bot/rule/target', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({rule: ruleName, target, enabled})
        });
        const result = await r.json();
        if (!result.ok) {
            console.error('changeRuleTarget failed:', result?.error);
            el.checked = !enabled;
        } else if (botConfig?.rules?.[ruleName]) {
            const field = target === 'broadcast' ? 'reply_in_broadcast'
                : target === 'channels' ? 'reply_in_channels' : 'reply_in_private';
            botConfig.rules[ruleName][field] = enabled;
        }
    } catch(e) {
        console.error('changeRuleTarget error:', e);
        el.checked = !enabled;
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

