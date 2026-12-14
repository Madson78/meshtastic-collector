// ==================== Toast-уведомления и настройки по чатам ====================

let chatNotifications = {};
let toastContainer = null;

function isChatNotificationEnabled(chatId) {
    return chatNotifications[chatId] !== false;
}

function ensureToastContainer() {
    if (toastContainer && toastContainer.isConnected) return toastContainer;
    toastContainer = document.getElementById('toast-container');
    if (!toastContainer) {
        toastContainer = document.createElement('div');
        toastContainer.id = 'toast-container';
        toastContainer.className = 'toast-container';
        document.body.appendChild(toastContainer);
    }
    return toastContainer;
}

function dismissToast(toast) {
    if (!toast || !toast.parentNode) return;
    toast.classList.add('toast-hiding');
    setTimeout(() => toast.remove(), 250);
}

function showToast(options) {
    const container = ensureToastContainer();
    if (!container) return null;

    const title = options.title || 'Уведомление';
    const message = options.message || '';
    const chatId = options.chatId;
    const type = options.type || 'info';
    const duration = options.duration || 5000;

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    if (chatId !== undefined) {
        toast.style.cursor = 'pointer';
    }

    const icon = document.createElement('div');
    icon.className = 'toast-icon';
    icon.textContent = type === 'warning' ? '⚠️' : (type === 'danger' ? '❌' : '💬');

    const body = document.createElement('div');
    body.className = 'toast-body';

    const titleEl = document.createElement('div');
    titleEl.className = 'toast-title';
    titleEl.textContent = title;

    const messageEl = document.createElement('div');
    messageEl.className = 'toast-message';
    messageEl.textContent = message;

    body.appendChild(titleEl);
    if (message) body.appendChild(messageEl);

    const close = document.createElement('div');
    close.className = 'toast-close';
    close.textContent = '✖';
    close.onclick = (event) => {
        event.stopPropagation();
        dismissToast(toast);
    };

    const progress = document.createElement('div');
    progress.className = 'toast-progress';
    progress.style.animationDuration = `${duration}ms`;

    toast.appendChild(icon);
    toast.appendChild(body);
    toast.appendChild(close);
    toast.appendChild(progress);

    if (chatId !== undefined) {
        toast.onclick = () => {
            if (typeof showTab === 'function') showTab('chat');
            setTimeout(() => {
                const selector = chatId === 'broadcast'
                    ? '#broadcast-container .broadcast'
                    : `.node-item[data-id="${chatId}"]`;
                const element = document.querySelector(selector);
                if (element && typeof selectDest === 'function') selectDest(element);
            }, 50);
            dismissToast(toast);
        };
    }

    container.appendChild(toast);
    while (container.children.length > 5) {
        container.removeChild(container.firstChild);
    }

    setTimeout(() => dismissToast(toast), duration);
    return toast;
}

async function loadChatNotifications() {
    try {
        const response = await fetch('/api/chat_notifications');
        const data = await response.json();
        chatNotifications = data || {};
        syncNotificationToggles();
        console.log(`🔔 Загружено настроек уведомлений: ${Object.keys(chatNotifications).length}`);
    } catch (e) {
        console.error('loadChatNotifications error:', e);
    }
}

async function setChatNotification(chatId, enabled) {
    chatNotifications[chatId] = enabled;
    syncNotificationToggles();
    try {
        const response = await fetch('/api/chat_notifications', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({chat_id: chatId, enabled: enabled})
        });
        const result = await response.json();
        if (!result.ok) {
            chatNotifications[chatId] = !enabled;
            syncNotificationToggles();
        }
    } catch (e) {
        console.error('setChatNotification error:', e);
        chatNotifications[chatId] = !enabled;
        syncNotificationToggles();
    }
}

function toggleChatNotification(chatId, event) {
    if (event) {
        event.stopPropagation();
        event.preventDefault();
    }
    const enabled = !isChatNotificationEnabled(chatId);
    setChatNotification(chatId, enabled);
    showToast({
        title: 'Уведомления',
        message: enabled ? `Включены для «${chatId}»` : `Выключены для «${chatId}»`,
        type: 'info',
        duration: 2500
    });
}

function syncNotificationToggles() {
    const containers = [
        '#broadcast-container .broadcast',
        '#channels-container-sidebar .channel-item',
        '#private-chats-container .node-item'
    ];
    containers.forEach(selector => {
        document.querySelectorAll(selector).forEach(item => {
            const chatId = item.dataset.id === '' || item.dataset.id === undefined
                ? 'broadcast'
                : item.dataset.id;
            if (!chatId) return;

            const info = item.querySelector('.node-info');
            if (!info) return;

            let toggle = item.querySelector('.chat-notify-toggle');
            if (!toggle) {
                toggle = document.createElement('span');
                toggle.className = 'chat-notify-toggle';
                toggle.onclick = (event) => toggleChatNotification(chatId, event);
                info.appendChild(toggle);
            }
            const enabled = isChatNotificationEnabled(chatId);
            toggle.textContent = enabled ? '🔔' : '🔕';
            toggle.title = enabled ? 'Уведомления включены — нажмите, чтобы выключить' : 'Уведомления выключены — нажмите, чтобы включить';
            toggle.classList.toggle('notify-off', !enabled);
        });
    });
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ensureToastContainer);
} else {
    ensureToastContainer();
}

window.showToast = showToast;
window.loadChatNotifications = loadChatNotifications;
window.syncNotificationToggles = syncNotificationToggles;
window.toggleChatNotification = toggleChatNotification;
window.chatNotifications = chatNotifications;
