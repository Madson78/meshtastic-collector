// ==================== ТЕЛЕМЕТРИЯ (telemetry.js) ====================
// Модуль для работы с телеметрией узлов
// Редко изменяемый модуль

// Глобальная переменная для хранения телеметрии
window.nodeTelemetry = window.nodeTelemetry || {};

/**
 * Обновляет телеметрию узла
 * @param {string} nodeId - ID узла
 * @param {object} telemetry - данные телеметрии
 */
function updateNodeTelemetry(nodeId, telemetry) {
    if (!nodeId) return;
    
    if (!window.nodeTelemetry[nodeId]) {
        window.nodeTelemetry[nodeId] = {};
    }
    
    Object.assign(window.nodeTelemetry[nodeId], telemetry);
    
    // Обновляем также nodeDetails для отображения
    if (window.nodeDetails && window.nodeDetails[nodeId]) {
        if (telemetry.batteryLevel !== undefined) window.nodeDetails[nodeId].batteryLevel = telemetry.batteryLevel;
        if (telemetry.voltage !== undefined) window.nodeDetails[nodeId].voltage = telemetry.voltage;
        if (telemetry.temperature !== undefined) window.nodeDetails[nodeId].temperature = telemetry.temperature;
        if (telemetry.humidity !== undefined) window.nodeDetails[nodeId].humidity = telemetry.humidity;
        if (telemetry.pressure !== undefined) window.nodeDetails[nodeId].pressure = telemetry.pressure;
        if (telemetry.channelUtilization !== undefined) window.nodeDetails[nodeId].channelUtilization = telemetry.channelUtilization;
        if (telemetry.airUtilTx !== undefined) window.nodeDetails[nodeId].airUtilTx = telemetry.airUtilTx;
        if (telemetry.snr !== undefined) window.nodeDetails[nodeId].snr = telemetry.snr;
    }
    
    // Уведомляем об обновлении телеметрии
    if (typeof window.notifyTelemetryUpdate === 'function') {
        window.notifyTelemetryUpdate(nodeId, telemetry);
    }
}

/**
 * Получает телеметрию узла
 * @param {string} nodeId - ID узла
 * @returns {object} данные телеметрии
 */
function getNodeTelemetry(nodeId) {
    return window.nodeTelemetry[nodeId] || {};
}

/**
 * Получает значение батареи в процентах с цветом
 * @param {object} node - данные узла
 * @returns {string} HTML батареи
 */
function getBatteryHtml(node) {
    if (node.batteryLevel !== null && node.batteryLevel !== undefined) {
        const level = Math.min(100, Math.max(0, node.batteryLevel));
        let color = '#4ade80';
        if (level < 20) color = '#f87171';
        else if (level < 50) color = '#fbbf24';
        return `<div style="display:flex;align-items:center;gap:4px">
            <div class="battery-bar" style="width:40px">
                <div class="battery-fill" style="width:${level}%;background:${color}"></div>
            </div>
            <span style="color:${color}">${level}%</span>
        </div>`;
    } else if (node.voltage !== null && node.voltage !== undefined) {
        return `${node.voltage.toFixed(2)}V`;
    }
    return '—';
}

/**
 * Получает HTML для отображения температуры
 * @param {object} node - данные узла
 * @returns {string} HTML температуры
 */
function getTemperatureHtml(node) {
    if (node.temperature !== null && node.temperature !== undefined) {
        const temp = node.temperature;
        let color = '#60a5fa';
        if (temp > 35) color = '#f87171';
        else if (temp < 0) color = '#60a5fa';
        else color = '#4ade80';
        return `<span style="color:${color}" title="Температура">${temp.toFixed(1)}°C</span>`;
    }
    return '—';
}

/**
 * Получает HTML для отображения влажности
 * @param {object} node - данные узла
 * @returns {string} HTML влажности
 */
function getHumidityHtml(node) {
    if (node.humidity !== null && node.humidity !== undefined) {
        const humidity = node.humidity;
        let color = '#60a5fa';
        if (humidity > 70) color = '#fbbf24';
        return `<span style="color:${color}" title="Влажность">${humidity.toFixed(0)}%</span>`;
    }
    return '—';
}

/**
 * Получает HTML для отображения utilization канала
 * @param {object} node - данные узла
 * @returns {string} HTML utilization
 */
function getUtilizationHtml(node) {
    if (node.channelUtilization !== null && node.channelUtilization !== undefined) {
        const util = node.channelUtilization;
        let color = '#6b7280';
        if (util > 50) color = '#f87171';
        else if (util > 20) color = '#fbbf24';
        else color = '#4ade80';
        return `<span style="color:${color}" title="Использование канала">${util.toFixed(1)}%</span>`;
    }
    return '—';
}

/**
 * Получает HTML для отображения SNR
 * @param {object} node - данные узла
 * @returns {string} HTML SNR
 */
function getSnrHtml(node) {
    if (node.snr !== null && node.snr !== undefined) {
        const snr = node.snr;
        let color = '#6b7280';
        if (snr > 10) color = '#4ade80';
        else if (snr > 0) color = '#fbbf24';
        else color = '#f87171';
        return `<span style="color:${color}" title="Signal-to-Noise Ratio">${snr.toFixed(1)} dB</span>`;
    }
    return '—';
}

/**
 * Получает цвет для температуры
 * @param {number} temp - температура
 * @returns {string} цвет
 */
function getTemperatureColor(temp) {
    if (temp > 35) return '#f87171';
    if (temp < 0) return '#60a5fa';
    return '#4ade80';
}

/**
 * Получает цвет для влажности
 * @param {number} humidity - влажность
 * @returns {string} цвет
 */
function getHumidityColor(humidity) {
    if (humidity > 70) return '#fbbf24';
    return '#60a5fa';
}

/**
 * Получает цвет для utilization
 * @param {number} util - utilization
 * @returns {string} цвет
 */
function getUtilizationColor(util) {
    if (util > 50) return '#f87171';
    if (util > 20) return '#fbbf24';
    return '#4ade80';
}

/**
 * Получает цвет для SNR
 * @param {number} snr - SNR
 * @returns {string} цвет
 */
function getSnrColor(snr) {
    if (snr > 10) return '#4ade80';
    if (snr > 0) return '#fbbf24';
    return '#f87171';
}

/**
 * Форматирует uptime в человекочитаемый вид
 * @param {number} seconds - секунды
 * @returns {string} отформатированная строка
 */
function formatUptime(seconds) {
    if (!seconds || seconds <= 0) return '—';
    
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    
    if (days > 0) return `${days}д ${hours}ч`;
    if (hours > 0) return `${hours}ч ${minutes}м`;
    if (minutes > 0) return `${minutes}м`;
    return `${seconds}с`;
}

// Делаем функции глобальными для доступа из других модулей
window.updateNodeTelemetry = updateNodeTelemetry;
window.getNodeTelemetry = getNodeTelemetry;
window.getBatteryHtml = getBatteryHtml;
window.getTemperatureHtml = getTemperatureHtml;
window.getHumidityHtml = getHumidityHtml;
window.getUtilizationHtml = getUtilizationHtml;
window.getSnrHtml = getSnrHtml;
window.getTemperatureColor = getTemperatureColor;
window.getHumidityColor = getHumidityColor;
window.getUtilizationColor = getUtilizationColor;
window.getSnrColor = getSnrColor;
window.formatUptime = formatUptime;
