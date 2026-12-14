// ==================== Статусы доставки ACK и удаление с устройства ====================

// ==================== ОБРАБОТКА СТАТУСА ДОСТАВКИ СООБЩЕНИЙ (ACK) ====================
function handleMessageStatus(statusData) {
    console.log('Message status update:', statusData);
    
    const packetId = statusData.packet_id;
    const status = statusData.status;
    const error = statusData.error;
    
    const msgElement = document.querySelector(`.msg[data-packet-id="${packetId}"]`);
    if (msgElement) {
        const statusSpan = msgElement.querySelector('.msg-status');
        if (statusSpan) {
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
                    statusTitle = error || 'Ошибка доставки';
                    break;
                default:
                    statusIcon = '📤';
                    statusTitle = 'Отправлено';
            }
            statusSpan.textContent = statusIcon;
            statusSpan.title = statusTitle;
            
            if (status === 'FAILED') {
                msgElement.classList.add('msg-failed');
            } else if (status === 'DELIVERED') {
                msgElement.classList.add('msg-delivered');
            }
        }
    }
}

// ==================== ОБРАБОТКА ЗАВЕРШЕНИЯ УДАЛЕНИЯ С УСТРОЙСТВА ====================
// handleDeviceRemovalComplete определён в nodes_table.js (там же подавление
// повторного окна после удаления всех нод). Дубликат здесь перезаписывал
// исправленную версию, поэтому удалён.
