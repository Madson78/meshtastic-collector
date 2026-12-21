// ==================== Статус WebSocket и мигание заголовка ====================
// ==================== ОБНОВЛЕНИЕ СТАТУСА WEBSOCKET ====================
window.updateWsStatus = function(connected) {
    const wsStatus = document.getElementById('ws-status');
    if (wsStatus) {
        if (connected) {
            wsStatus.textContent = '🟢';
            wsStatus.style.color = '#4ade80';
            wsStatus.title = 'WebSocket подключен';
        } else {
            wsStatus.textContent = '🔴';
            wsStatus.style.color = '#f87171';
            wsStatus.title = 'WebSocket отключен';
        }
    }
    window.wsConnected = connected;
};

function startTitleBlink() {
    if (blinkInterval) return;
    originalTitle = document.title;
    let isBlink = false;
    blinkInterval = setInterval(() => {
        document.title = isBlink ? '🔔 ' + originalTitle : originalTitle;
        isBlink = !isBlink;
    }, 800);
}

function stopTitleBlink() {
    if (blinkInterval) {
        clearInterval(blinkInterval);
        blinkInterval = null;
        document.title = originalTitle;
    }
}

