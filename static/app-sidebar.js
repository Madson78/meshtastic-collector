// ==================== Списки чатов, каналов и узлов ====================
// ==================== ОБНОВЛЕНИЕ СПИСКОВ В БОКОВОЙ ПАНЕЛИ ====================
// Проверяет, подходит ли узел под строку поиска личных чатов.
function privateChatMatchesSearch(node, query) {
    const needle = String(query || '').trim().toLowerCase();
    if (!needle) return true;
    return [node.id, node.longName, node.shortName, node.role]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
        .includes(needle);
}

function updatePrivateChatsList() {
    const container = document.getElementById('private-chats-container');
    if (!container) return;
    
    const activeChatId = currentActiveChatId;
    const scrollTop = container.scrollTop;
    const searchQuery = (typeof privateChatSearch === 'string' ? privateChatSearch : '').trim().toLowerCase();
    const matchesSearch = n => privateChatMatchesSearch(n, searchQuery);
    
    const unreadFor = n => unreadCounts[n.id] || 0;
    const activityTime = n => {
        const seen = n.lastSeen ? new Date(n.lastSeen).getTime() : 0;
        const chat = lastPrivateTimes[n.id] ? new Date(lastPrivateTimes[n.id]).getTime() : 0;
        return Math.max(Number.isNaN(seen) ? 0 : seen, Number.isNaN(chat) ? 0 : chat);
    };

    const sortedNodes = [...allNodes].sort((a, b) => {
        const aFav = !!a.favorite;
        const bFav = !!b.favorite;
        if (aFav !== bFav) return aFav ? -1 : 1;
        const aUnread = unreadFor(a) > 0;
        const bUnread = unreadFor(b) > 0;
        if (aUnread !== bUnread) return aUnread ? -1 : 1;
        if (aUnread && bUnread) {
            const byUnread = unreadFor(b) - unreadFor(a);
            if (byUnread !== 0) return byUnread;
        }
        const aTime = activityTime(a);
        const bTime = activityTime(b);
        if (aTime !== bTime) return bTime - aTime;
        return (a.longName || a.id || '').localeCompare(b.longName || b.id || '');
    });
    
    const oldItems = container.querySelectorAll('.node-item');
    const oldItemsMap = new Map();
    oldItems.forEach(item => {
        const id = item.dataset.id;
        if (id) oldItemsMap.set(id, item);
    });
    
    container.innerHTML = '';
    
    let visibleCount = 0;
    let activeElementRecreated = false;
    
    sortedNodes.forEach(n => {
        if (!n.id) return;
        if (!matchesSearch(n)) return;
        
        const online = isOnline(n.lastSeen);
        const unread = unreadCounts[n.id] || 0;
        if (hideOffline && !online && !unread) return;
        
        let div = oldItemsMap.get(n.id);
        
        if (div) {
            div.classList.remove('offline-hidden');
            if (!online) div.classList.add('offline');
            else div.classList.remove('offline');
            
            const dot = div.querySelector('.node-dot');
            if (dot) dot.className = `node-dot ${online ? 'online' : 'offline'}`;
            
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
            const role = n.role || 'CLIENT';
            const roleClass = role === 'CLIENT_MUTE' ? 'client-mute' : (role === 'ROUTER' || role === 'REPEATER' ? 'router' : '');
            const timeAgo = ago(n.lastSeen);
            const lastTimeDisplay = lastPrivateTimes[n.id] 
                ? formatDateTime(lastPrivateTimes[n.id]).slice(0, 5)
                : timeAgo;
            const unreadCount = unreadCounts[n.id] || 0;
            
            const nameSpan = div.querySelector('.node-name');
            if (nameSpan) {
                const roleSpan = nameSpan.querySelector('.node-role');
                if (roleSpan) {
                    roleSpan.className = `node-role ${roleClass}`;
                    roleSpan.textContent = role;
                }
                const fav = nameSpan.querySelector('.favorite-mark');
                if (n.favorite) {
                    if (!fav) {
                        const mark = document.createElement('span');
                        mark.className = 'favorite-mark';
                        mark.textContent = '⭐ ';
                        nameSpan.insertBefore(mark, nameSpan.firstChild);
                    }
                } else if (fav) {
                    fav.remove();
                }
                let textNode = Array.from(nameSpan.childNodes).find(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
                if (textNode) {
                    textNode.textContent = (n.favorite ? '' : '') + displayName + ' ';
                }
            }
            
            const timeSpan = div.querySelector('.node-time span:last-child');
            if (timeSpan) timeSpan.textContent = lastTimeDisplay;
            
            let badge = div.querySelector('.unread-badge');
            if (unreadCount > 0) {
                if (!badge) {
                    badge = document.createElement('span');
                    badge.className = 'unread-badge';
                    div.querySelector('.node-info').appendChild(badge);
                }
                badge.textContent = unreadCount;
            } else {
                if (badge) badge.remove();
            }
            
            if (hideOffline && !online) {
                div.classList.add('offline-hidden');
            } else {
                div.classList.remove('offline-hidden');
            }
            
            if (activeChatId === n.id) {
                if (!div.classList.contains('active')) {
                    div.classList.add('active');
                    activeElementRecreated = true;
                }
            } else {
                if (div.classList.contains('active') && activeChatId !== n.id) {
                    div.classList.remove('active');
                }
            }
            
            container.appendChild(div);
        } else {
            div = document.createElement('div');
            div.className = 'node-item';
            div.dataset.id = n.id;
            div.onclick = () => selectDest(div);
            
            if (!online) div.classList.add('offline');
            
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
            const role = n.role || 'CLIENT';
            const roleClass = role === 'CLIENT_MUTE' ? 'client-mute' : (role === 'ROUTER' || role === 'REPEATER' ? 'router' : '');
            const timeAgo = ago(n.lastSeen);
            const lastTimeDisplay = lastPrivateTimes[n.id] 
                ? formatDateTime(lastPrivateTimes[n.id]).slice(0, 5)
                : timeAgo;
            const unreadCount = unreadCounts[n.id] || 0;
            
            div.innerHTML = `
                <div class="node-dot ${online ? 'online' : 'offline'}"></div>
                <div class="node-info">
                    <div class="node-name">
                        ${n.favorite ? '<span class="favorite-mark">⭐ </span>' : ''}${escapeHtml(displayName)}
                        <span class="node-role ${roleClass}">${role}</span>
                    </div>
                    <div class="node-id">${n.id}</div>
                    <div class="node-time"><span class="node-time-icon">🕐</span><span>${lastTimeDisplay}</span></div>
                </div>
                ${unreadCount > 0 ? `<span class="unread-badge">${unreadCount}</span>` : ''}
            `;
            
            if (activeChatId === n.id) {
                div.classList.add('active');
                activeElementRecreated = true;
            }
            
            container.appendChild(div);
        }
        visibleCount++;
    });
    
    oldItemsMap.forEach((item, id) => {
        if (!sortedNodes.find(n => n.id === id) && item.parentNode === container) {
            item.remove();
        }
    });
    
    container.scrollTop = scrollTop;
    
    if (activeElementRecreated) {
        const activeElement = document.querySelector(`.node-item.active[data-id="${activeChatId}"]`);
        if (activeElement) {
            currentDest = activeElement.dataset.id || 'broadcast';
            currentDestName = activeElement.querySelector('.node-name')?.textContent || 'Broadcast';
            updateClearButton();
        }
    }
    
    const totalNodes = allNodes.length;
    const statsDiv = document.getElementById('filter-stats');
    if (statsDiv) {
        const channelCount = channelsList.length;
        if (searchQuery) {
            statsDiv.innerHTML = `🔍 Найдено: ${visibleCount} из ${totalNodes} | 🔒 Каналов: ${channelCount}`;
        } else if (hideOffline) {
            statsDiv.innerHTML = `📊 Показано ${visibleCount} из ${totalNodes} узлов | 🔒 Каналов: ${channelCount}`;
        } else {
            statsDiv.innerHTML = `📊 Всего узлов: ${totalNodes} | 🔒 Каналов: ${channelCount}`;
        }
    }
    
    if (typeof syncNotificationToggles === 'function') syncNotificationToggles();
}

// Поиск по личным чатам (по имени, короткому имени или ID)
function onPrivateChatSearch(value) {
    privateChatSearch = value || '';
    updatePrivateChatsList();
}

function updateChannelsInSidebar() {
    const container = document.getElementById('channels-container-sidebar');
    const group = document.getElementById('channels-group');
    
    if (!container || !group) return;
    
    const activeChatId = currentActiveChatId;
    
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
        
        if (activeChatId === channelId) {
            div.classList.add('active');
        }
        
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
    
    if (typeof syncNotificationToggles === 'function') syncNotificationToggles();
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
        } else {
            if (badge) badge.remove();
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
        } else {
            if (badge) badge.remove();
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
        } else {
            if (badge) badge.remove();
        }
    }
    
    if (typeof syncNotificationToggles === 'function') syncNotificationToggles();
}

