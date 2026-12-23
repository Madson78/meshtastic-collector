// ==================== Вкладки и получение ID ноды ====================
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
            'packets': 'Пакеты',
            'channels': 'Каналы',
            'discovery': 'Сканирование MESH',
            'beacon': 'Маяк',
            'stats': 'Статистика',
            'map': 'Карта',
            'bot': 'БОТ',
            'config': 'Моя нода',
            'log': 'Лог',
            'updater': 'Обновления'
        };
        const targetText = tabMap[name];
        document.querySelectorAll('.tab').forEach(t => {
            if (t.textContent.includes(targetText)) {
                t.classList.add('active');
            }
        });
    }
    
    document.getElementById('panel-' + name).classList.add('active');
    
    if (name === 'chat') {
        // Вернулись в чат: восстанавливаем метку выбранного чата и
        // отмечаем его сообщения прочитанными.
        if (typeof restoreActiveChatIfNeeded === 'function') {
            restoreActiveChatIfNeeded();
        }
        const chatId = (typeof currentActiveChatId !== 'undefined' && currentActiveChatId)
            ? currentActiveChatId
            : 'broadcast';
        if (typeof markAsReadImmediate === 'function') {
            markAsReadImmediate(chatId);
        }
    } else {
        // Уходя с вкладки «Чат», снимаем метку активного чата. Иначе
        // входящие сообщения помечались бы прочитанными с любой вкладки.
        document.querySelectorAll(
            '#broadcast-container .node-item.active, ' +
            '#channels-container-sidebar .node-item.active, ' +
            '#private-chats-container .node-item.active'
        ).forEach(el => el.classList.remove('active'));
    }
    
    if (name === 'traceroute') {
        if (typeof loadTraceroutes === 'function') {
            loadTraceroutes();
        }
    }
    if (name === 'packets') {
        if (typeof refreshPacketPorts === 'function') refreshPacketPorts();
        if (typeof loadPackets === 'function') loadPackets();
    }
    if (name === 'config') {
        if (typeof window.loadMyConfig === 'function') {
            window.loadMyConfig();
        }
    }
    if (name === 'bot') {
        loadBotConfig();
    }
    if (name === 'channels') {
        if (typeof window.loadChannels === 'function') {
            window.loadChannels();
        }
    }
    if (name === 'discovery') {
        if (typeof window.onDiscoveryTabShown === 'function') {
            window.onDiscoveryTabShown();
        }
    }
    if (name === 'beacon') {
        if (typeof window.onBeaconTabShown === 'function') {
            window.onBeaconTabShown();
        }
    }
    if (name === 'stats') {
        if (typeof loadNetworkStats === 'function') {
            loadNetworkStats();
        }
    }
    if (name === 'nodes') {
        console.log('🔄 Переключение на вкладку Узлы - принудительная загрузка');
        if (typeof loadNodes === 'function') {
            loadNodes().then(() => {
                if (typeof window.forceRefreshNodesTable === 'function') {
                    window.forceRefreshNodesTable();
                }
            });
        }
        if (typeof window.forceRefreshNodesTable === 'function') {
            setTimeout(() => window.forceRefreshNodesTable(), 100);
            setTimeout(() => window.forceRefreshNodesTable(), 500);
        }
    }
    if (name === 'map') {
        if (typeof renderMap === 'function') renderMap();
    }
    if (name === 'updater') {
        if (typeof loadUpdaterStatus === 'function') loadUpdaterStatus();
        if (typeof window.loadFirmwareSection === 'function') window.loadFirmwareSection();
    }
    if (name === 'log') {
        if (typeof initLogLevelFilter === 'function') {
            initLogLevelFilter();
        }
        setTimeout(() => {
            refreshLogScroll();
            initLogScrollHandler();
        }, 100);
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

