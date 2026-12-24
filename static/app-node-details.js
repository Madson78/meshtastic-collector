// ==================== Детальная карточка узла ====================
// ==================== ДЕТАЛЬНАЯ КАРТОЧКА УЗЛА ====================
// Нулевые значения телеметрии, SNR и координат валидны — проверяем наличие,
// а не truthiness (аналогично исправлениям Meshtastic 2.8.5).
function formatNodeMetric(value, digits, suffix = '') {
    if (!hasNodeValue(value)) return '—';
    const num = Number(value);
    return (digits === undefined ? String(num) : num.toFixed(digits)) + suffix;
}

function renderNodeChanges(nodeId) {
    const changes = nodeChanges[nodeId]?.changes || [];
    if (changes.length === 0) {
        return '<div style="color: #6b7280;">Нет записей об изменениях</div>';
    }
    
    return changes.map(c => {
        if (c.type === 'name') {
            return `<div style="margin-bottom: 8px; font-size: 12px;">
                <span style="color: #fbbf24;">📝 Переименован</span>
                <span style="color: #6b7280;">: ${escapeHtml(c.old_name)} → ${escapeHtml(c.new_name)}</span>
                <span style="color: #4ade80; font-size: 10px; margin-left: 8px;">${escapeHtml(formatDateTime(c.change_time) || '?')}</span>
            </div>`;
        } else if (c.type === 'pki') {
            return `<div style="margin-bottom: 8px; font-size: 12px;">
                <span style="color: #f87171;">🔐 PKI изменён (${escapeHtml(c.count)} раз)</span>
                <span style="color: #6b7280;">, статус: ${escapeHtml(c.status)}</span>
                <span style="color: #4ade80; font-size: 10px; margin-left: 8px;">${escapeHtml(formatDateTime(c.last_seen) || '?')}</span>
            </div>`;
        }
        return '';
    }).join('');
}

async function loadNodeTelemetryHistory(nodeId) {
    try {
        const response = await fetch(`/api/telemetry_history?node_id=${encodeURIComponent(nodeId)}&limit=50`);
        const data = await response.json();
        nodeTelemetryHistory[nodeId] = data;
        return data;
    } catch(e) {
        console.error('loadNodeTelemetryHistory error:', e);
        return [];
    }
}

function drawNodeTelemetryChart(nodeId) {
    const canvas = document.getElementById('node-telemetry-chart');
    if (!canvas) return;
    
    const history = nodeTelemetryHistory[nodeId] || [];
    if (history.length === 0 || typeof Chart === 'undefined') {
        canvas.style.display = 'none';
        const container = canvas.parentElement;
        let noDataMsg = container.querySelector('.no-data-message');
        if (!noDataMsg) {
            noDataMsg = document.createElement('div');
            noDataMsg.className = 'no-data-message';
            noDataMsg.textContent = '📊 Нет данных телеметрии для отображения';
            noDataMsg.style.padding = '40px';
            noDataMsg.style.textAlign = 'center';
            noDataMsg.style.color = '#6b7280';
            container.appendChild(noDataMsg);
        }
        return;
    }
    
    canvas.style.display = 'block';
    const noDataMsg = canvas.parentElement.querySelector('.no-data-message');
    if (noDataMsg) noDataMsg.remove();
    
    const ctx = canvas.getContext('2d');
    
    const labels = history.map(h => formatDateTime(h.ts).slice(0, 8));
    
    const tempData = history.map(h => h.temperature);
    const humidityData = history.map(h => h.humidity);
    const voltageData = history.map(h => h.voltage);
    
    if (window.nodeTelemetryChart) {
        window.nodeTelemetryChart.destroy();
    }
    
    window.nodeTelemetryChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: labels,
            datasets: [
                {
                    label: '🌡️ Температура (°C)',
                    data: tempData,
                    borderColor: '#f87171',
                    backgroundColor: 'rgba(248, 113, 113, 0.1)',
                    tension: 0.3,
                    fill: true,
                    yAxisID: 'y'
                },
                {
                    label: '💧 Влажность (%)',
                    data: humidityData,
                    borderColor: '#60a5fa',
                    backgroundColor: 'rgba(96, 165, 250, 0.1)',
                    tension: 0.3,
                    fill: true,
                    yAxisID: 'y'
                },
                {
                    label: '🔋 Напряжение (V)',
                    data: voltageData,
                    borderColor: '#4ade80',
                    backgroundColor: 'rgba(74, 222, 128, 0.1)',
                    tension: 0.3,
                    fill: true,
                    yAxisID: 'y1'
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: true,
            plugins: {
                legend: {
                    position: 'top',
                    labels: { color: '#e2e8f0', font: { size: 10 } }
                },
                tooltip: { mode: 'index', intersect: false }
            },
            scales: {
                y: {
                    title: { display: true, text: 'Температура/Влажность', color: '#9ca3af', font: { size: 10 } },
                    grid: { color: '#262d3a' },
                    ticks: { color: '#9ca3af' }
                },
                y1: {
                    position: 'right',
                    title: { display: true, text: 'Напряжение (V)', color: '#9ca3af', font: { size: 10 } },
                    grid: { drawOnChartArea: false },
                    ticks: { color: '#9ca3af' }
                },
                x: {
                    ticks: { maxRotation: 45, minRotation: 45, color: '#9ca3af', font: { size: 9 } },
                    grid: { color: '#262d3a' }
                }
            }
        }
    });
}

async function refreshNodeInfo(nodeId, showDetails = true, triggerBtn = null) {
    const refreshBtn = triggerBtn || document.getElementById('refresh-node-btn');
    if (refreshBtn) {
        refreshBtn.disabled = true;
        refreshBtn.innerHTML = showDetails ? '⏳ Обновление...' : '⏳';
    }
    
    try {
        console.log('🔄 Refreshing node info for:', nodeId);
        
        const response = await fetch('/api/nodes/refresh', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ node_id: nodeId })
        });
        
        console.log('📡 Response status:', response.status);
        
        if (!response.ok) {
            if (response.status === 503) {
                throw new Error('Коллектор временно недоступен. Проверьте, запущен ли коллектор.');
            }
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const result = await response.json();
        console.log('📦 Response data:', result);
        
        if (result) {
            if (result.success === true || result.ok === true) {
                await loadNodes();
                
                if (showDetails) {
                    const modal = document.querySelector('.modal-overlay');
                    if (modal) modal.remove();
                }
                
                showConfirmDialog({
                    type: 'success',
                    title: 'Готово!',
                    message: `Данные узла обновлены!\n${result.message || 'Информация обновлена'}`,
                    confirmText: 'OK',
                    cancelText: ''
                }).then(() => {
                    if (showDetails) showNodeDetails(nodeId);
                });
            } else {
                console.warn('⚠️ Node refresh failed:', result.message);
                
                if (showDetails) {
                    const modal = document.querySelector('.modal-overlay');
                    if (modal) modal.remove();
                }
                
                showConfirmDialog({
                    type: 'warning',
                    title: 'Не удалось обновить',
                    message: result.message || 'Узел не ответил на запрос. Возможно, он сейчас не в сети.',
                    confirmText: 'OK',
                    cancelText: ''
                }).then(() => {
                    if (showDetails) showNodeDetails(nodeId);
                });
            }
        } else {
            throw new Error('Сервер вернул пустой ответ');
        }
    } catch(e) {
        console.error('❌ refreshNodeInfo error:', e);
        
        if (showDetails) {
            const modal = document.querySelector('.modal-overlay');
            if (modal) modal.remove();
        }
        
        showConfirmDialog({
            type: 'danger',
            title: 'Ошибка связи',
            message: 'Не удалось связаться с коллектором: ' + e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    } finally {
        if (refreshBtn) {
            refreshBtn.disabled = false;
            refreshBtn.innerHTML = '🔄 Обновить';
        }
    }
}

async function showNodeDetails(nodeId, event) {
    if (event) event.stopPropagation();
    
    const node = allNodes.find(n => n.id === nodeId);
    const details = nodeDetails[nodeId];
    const telemetry = window.nodeTelemetry ? window.nodeTelemetry[nodeId] : {};
    
    if (!node) {
        console.error('Node not found:', nodeId);
        return;
    }
    
    await loadNodeTelemetryHistory(nodeId);
    
    const modal = document.createElement('div');
    modal.className = 'modal-overlay';
    modal.onclick = (e) => { if (e.target === modal) modal.remove(); };
    
    const online = isOnline(node.lastSeen);
    const lastSeenStr = node.lastSeen ? formatDateTime(node.lastSeen) : 'никогда';
    
    modal.innerHTML = `
        <div class="modal-container node-details-modal">
            <div class="modal-header">
                <h3>
                    <span class="modal-icon">📡</span>
                    <span>Детальная информация об узле</span>
                </h3>
            </div>
            <div class="modal-body">
                <div class="node-details-header">
                    <div class="node-details-avatar">
                        ${details?.shortName?.substring(0, 2).toUpperCase() || '??'}
                    </div>
                    <div class="node-details-title">
                        <h2>${escapeHtml(details?.longName || nodeId)}</h2>
                        <div class="node-id">${escapeHtml(nodeId)}</div>
                        <div class="node-time">
                            <span class="${online ? 'green' : 'muted'}">● ${online ? 'Онлайн' : 'Оффлайн'}</span>
                            <span>Последний раз: ${lastSeenStr}</span>
                        </div>
                    </div>
                    <button class="refresh-btn" onclick="refreshNodeInfo('${nodeId}')" id="refresh-node-btn">
                        🔄 Обновить
                    </button>
                </div>
                
                <div class="node-details-grid">
                    <div class="node-details-card">
                        <div class="node-details-card-title">📱 УСТРОЙСТВО</div>
                        <div class="node-details-card-content">
                            <div><span class="label">Модель:</span> <span class="value">${escapeHtml(details?.hwModel || '—')}</span></div>
                            <div><span class="label">Роль:</span> <span class="value">${getRoleBadge(node.role)}</span></div>
                            <div><span class="label">Прошивка:</span> <span class="value">${escapeHtml(node.firmwareVersion || '—')}</span></div>
                            <div><span class="label">PKI статус:</span> <span class="value">${escapeHtml(pkiStatusLabel(nodeChanges[nodeId]?.changes?.find(c => c.type === 'pki')?.status, Boolean(node.publicKey)))}</span></div>
                        </div>
                    </div>
                    
                    <div class="node-details-card">
                        <div class="node-details-card-title">📍 ПОЗИЦИЯ</div>
                        <div class="node-details-card-content">
                            <div><span class="label">Широта:</span> <span class="value">${formatNodeMetric(node.latitude, 6, '°')}</span></div>
                            <div><span class="label">Долгота:</span> <span class="value">${formatNodeMetric(node.longitude, 6, '°')}</span></div>
                            <div><span class="label">Высота:</span> <span class="value">${formatNodeMetric(node.altitude, undefined, ' м')}</span></div>
                            <div><span class="label">Хопов до узла:</span> <span class="value">${node.hopsAway !== undefined ? (node.hopsAway === 0 ? 'прямое' : node.hopsAway + ' хопов') : '—'}</span></div>
                        </div>
                    </div>
                    
                    <div class="node-details-card">
                        <div class="node-details-card-title">🔋 ТЕЛЕМЕТРИЯ</div>
                        <div class="node-details-card-content">
                            <div><span class="label">Батарея:</span> <span class="value">${hasNodeValue(telemetry.batteryLevel) ? formatNodeMetric(telemetry.batteryLevel, undefined, '%') : formatNodeMetric(telemetry.voltage, 2, 'V')}</span></div>
                            <div><span class="label">Напряжение:</span> <span class="value">${formatNodeMetric(telemetry.voltage, 2, 'V')}</span></div>
                            <div><span class="label">Channel Util:</span> <span class="value">${formatNodeMetric(telemetry.channelUtilization, 1, '%')}</span></div>
                            <div><span class="label">Air Util TX:</span> <span class="value">${formatNodeMetric(telemetry.airUtilTx, 1, '%')}</span></div>
                            <div><span class="label">Uptime:</span> <span class="value">${typeof window.formatUptime === 'function' && hasNodeValue(telemetry.uptimeSeconds) ? window.formatUptime(telemetry.uptimeSeconds) : '—'}</span></div>
                        </div>
                    </div>
                    
                    <div class="node-details-card">
                        <div class="node-details-card-title">📶 КАЧЕСТВО СВЯЗИ</div>
                        <div class="node-details-card-content">
                            <div><span class="label">SNR:</span> <span class="value">${formatNodeMetric(telemetry.snr, 1, ' dB')}</span></div>
                            <div><span class="label">RSSI:</span> <span class="value">${formatNodeMetric(telemetry.rssi, undefined, ' dBm')}</span></div>
                            <div><span class="label">Hop Start/Limit:</span> <span class="value">${hasNodeValue(telemetry.hopStart) ? telemetry.hopStart : '?'}/${hasNodeValue(telemetry.hopLimit) ? telemetry.hopLimit : '?'}</span></div>
                        </div>
                    </div>
                </div>
                
                <div class="node-details-card">
                    <div class="node-details-card-title">🌡️ ОКРУЖЕНИЕ</div>
                    <div class="node-details-card-content">
                        <div><span class="label">Температура:</span> <span class="value">${formatNodeMetric(telemetry.temperature, 1, '°C')}</span></div>
                        <div><span class="label">Влажность:</span> <span class="value">${formatNodeMetric(telemetry.humidity, 0, '%')}</span></div>
                        <div><span class="label">Давление:</span> <span class="value">${formatNodeMetric(telemetry.pressure, 0, ' hPa')}</span></div>
                    </div>
                </div>
                
                <div class="telemetry-chart-container">
                    <h4>📈 История телеметрии</h4>
                    <canvas id="node-telemetry-chart" style="width: 100%; height: 200px;"></canvas>
                </div>
                
                <div class="node-details-card" style="margin-top: 16px;">
                    <div class="node-details-card-title">📝 ИСТОРИЯ ИЗМЕНЕНИЙ</div>
                    <div class="node-details-card-content" id="node-changes-list">
                        ${renderNodeChanges(nodeId)}
                    </div>
                </div>
            </div>
            <div class="modal-footer">
                <button class="modal-btn modal-btn-cancel" onclick="this.closest('.modal-overlay').remove()">Закрыть</button>
            </div>
        </div>
    `;
    
    document.body.appendChild(modal);
    
    setTimeout(() => {
        drawNodeTelemetryChart(nodeId);
    }, 100);
}

