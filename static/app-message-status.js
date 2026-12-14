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
function handleDeviceRemovalComplete(data) {
    console.log('Device removal completed:', data);
    
    const successCount = Object.values(data.results || {}).filter(r => r.success === true).length;
    const failCount = Object.values(data.results || {}).filter(r => r.success === false).length;
    
    let detailsText = `✅ Успешно: ${successCount}\n❌ Ошибок: ${failCount}\n`;
    if (Object.keys(data.results || {}).length > 0) {
        detailsText += '\nРезультаты удаления с устройства:\n';
        for (const [nodeId, result] of Object.entries(data.results)) {
            const nodeName = getShortDisplayName(nodeId);
            if (result.success) {
                detailsText += `  ✅ ${nodeName} (${nodeId}) - ${result.message || 'успешно'}\n`;
            } else {
                detailsText += `  ❌ ${nodeName} (${nodeId}) - ${result.error || result.message || 'ошибка'}\n`;
            }
        }
    }
    
    showConfirmDialog({
        type: successCount > 0 && failCount === 0 ? 'success' : (successCount > 0 ? 'warning' : 'danger'),
        title: 'Удаление с устройства',
        message: `Завершено удаление узлов с устройства Meshtastic`,
        details: detailsText,
        confirmText: 'OK',
        cancelText: ''
    });
    
    if (typeof loadNodes === 'function') {
        setTimeout(() => loadNodes(), 1000);
    }
}
