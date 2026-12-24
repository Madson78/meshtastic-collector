// ==================== Статусы доставки ACK и удаление с устройства ====================

// ==================== ОБРАБОТКА СТАТУСА ДОСТАВКИ СООБЩЕНИЙ (ACK) ====================
function handleMessageStatus(statusData) {
    console.log('Message status update:', statusData);
    
    const packetId = statusData.packet_id;
    const status = statusData.status;
    const error = statusData.error_reason || statusData.error;
    
    const msgElement = document.querySelector(`.msg[data-packet-id="${packetId}"]`);
    if (msgElement) {
        const statusSpan = msgElement.querySelector('.msg-status');
        if (statusSpan) {
            const view = typeof deliveryStatusView === 'function'
                ? deliveryStatusView(status, error)
                : { icon: '📤', title: 'Отправлено', className: '' };
            statusSpan.textContent = view.icon;
            statusSpan.title = view.title;
            msgElement.classList.remove('msg-failed', 'msg-delivered');
            if (view.className) msgElement.classList.add(view.className);
        }
    }
}

// ==================== ДЕТАЛИ СООБЩЕНИЯ (РЕТРАНСЛЯТОР) ====================
function showMessageDetails(messageId) {
    const store = window.messageDetailsById || {};
    const m = store[messageId];
    if (!m) return;

    const out = m.outgoing === 1 || m.from_id === window.myId;
    const nameOf = id => (typeof getFullDisplayName === 'function'
        ? getFullDisplayName(id) : (id || '—'));
    const nodes = (window.allNodes && window.allNodes.length)
        ? window.allNodes : (window.nodeDetails || {});
    const relayLabel = typeof relayNodeLabel === 'function'
        ? relayNodeLabel(m.relay_node, nodes, window.myId) : null;
    const statusView = out && typeof deliveryStatusView === 'function'
        ? deliveryStatusView(m.delivery_status || 'SENT', m.error_reason) : null;

    const rows = [
        ['Время', formatDateTime(m.ts) || '—'],
        ['От', nameOf(m.from_id)],
        ['Кому', m.to_id && m.to_id !== 'broadcast' ? nameOf(m.to_id) : 'Broadcast (все)'],
        ['Хопы', (m.hops_away !== null && m.hops_away !== undefined) ? m.hops_away : '—']
    ];
    if (statusView) {
        rows.push(['Статус', `${statusView.icon} ${statusView.title}`]);
    }
    rows.push([out ? 'ACK ретранслирован' : 'Ретранслятор', relayLabel || 'Нет данных']);

    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    const container = document.createElement('div');
    container.className = 'modal-container';
    container.style.maxWidth = '480px';
    container.innerHTML = `
        <div class="modal-header"><h3>ℹ️ Детали сообщения</h3></div>
        <div class="modal-body">
            <div class="message-details-list">
                ${rows.map(([label, value]) => `<div class="message-details-row"><span class="message-details-label">${escapeHtml(label)}</span><span class="message-details-value">${escapeHtml(String(value))}</span></div>`).join('')}
            </div>
        </div>
        <div class="modal-footer">
            <button class="modal-btn modal-btn-secondary" id="message-details-close">Закрыть</button>
        </div>
    `;
    overlay.appendChild(container);
    document.body.appendChild(overlay);
    const close = () => {
        document.removeEventListener('keydown', onEsc);
        overlay.remove();
    };
    container.querySelector('#message-details-close').onclick = close;
    overlay.onclick = e => { if (e.target === overlay) close(); };
    const onEsc = e => { if (e.key === 'Escape') close(); };
    document.addEventListener('keydown', onEsc);
}
// ==================== ОБРАБОТКА ЗАВЕРШЕНИЯ УДАЛЕНИЯ С УСТРОЙСТВА ====================
// handleDeviceRemovalComplete определён в nodes_table.js (там же подавление
// повторного окна после удаления всех нод). Дубликат здесь перезаписывал
// исправленную версию, поэтому удалён.
