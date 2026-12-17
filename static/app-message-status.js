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

// ==================== ОБРАБОТКА ЗАВЕРШЕНИЯ УДАЛЕНИЯ С УСТРОЙСТВА ====================
// handleDeviceRemovalComplete определён в nodes_table.js (там же подавление
// повторного окна после удаления всех нод). Дубликат здесь перезаписывал
// исправленную версию, поэтому удалён.
