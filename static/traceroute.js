// ==================== МОДУЛЬ TRACEROUTE ====================
// Все функции, связанные с traceroute, вынесены в отдельный файл

// Функция отправки traceroute
async function sendTraceroute() {
    const dest = document.getElementById('trace-dest').value;
    if (!dest) {
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: '',
            message: 'Выберите узел для traceroute',
            confirmText: 'OK',
            cancelText: ''
        });
        return;
    }
    try {
        const r = await fetch('/traceroute', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({dest})
        });
        const d = await r.json();
        if (d.ok) {
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: 'Traceroute отправлен',
                confirmText: 'OK',
                cancelText: ''
            });
            setTimeout(loadTraceroutes, 3000);
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: '',
                message: d.error || 'Не удалось отправить traceroute',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: '',
            message: 'Нет связи с коллектором',
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

// Функция очистки всех traceroute
async function clearTraceroutes() {
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Очистка traceroute',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: 'Вы действительно хотите очистить все данные traceroute?',
        confirmText: '🗑️ Да, очистить',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    try {
        const response = await fetch('/api/clear_traceroutes', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
        });
        
        const result = await response.json();
        
        if (result.ok) {
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: 'Данные traceroute очищены',
                confirmText: 'OK',
                cancelText: ''
            });
            loadTraceroutes();
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: '',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('clearTraceroutes error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: '',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

// Функция загрузки и отображения traceroute
async function loadTraceroutes() {
    try {
        const r = await fetch('/traceroutes?limit=50');
        const traces = await r.json();
        const tbody = document.getElementById('traceroutes-table');
        if (!tbody) return;
        
        if (!traces || traces.length === 0) {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:40px;">🔍 Нет данных traceroute</td></tr>';
            return;
        }
        
        tbody.innerHTML = traces.map(t => {
            let routeTo = [];
            let routeFrom = [];
            let snrTo = [];
            let snrFrom = [];
            
            let routeData = t.route;
            
            if (typeof routeData === 'string' && routeData.trim() !== '') {
                try {
                    routeData = JSON.parse(routeData);
                } catch(e) {
                    console.error('Ошибка парсинга route:', e);
                    routeData = null;
                }
            }
            
            if (routeData && typeof routeData === 'object') {
                routeTo = routeData.to || [];
                routeFrom = routeData.from || [];
                snrTo = Array.isArray(routeData.snr_to) ? routeData.snr_to : [];
                snrFrom = Array.isArray(routeData.snr_from) ? routeData.snr_from : [];
            } else if (Array.isArray(routeData)) {
                routeTo = routeData;
                routeFrom = [...routeData].reverse();
            }
            
            let hopsTo = -1;
            let hopsFrom = -1;
            
            if (routeTo.length > 0) hopsTo = Math.max(0, routeTo.length - 2);
            if (routeFrom.length > 0) hopsFrom = Math.max(0, routeFrom.length - 2);
            
            let routeToHtml = '—';
            if (routeTo.length > 0) {
                routeToHtml = `<div class="route-hops"><span class="route-direction">→ ДО</span> ${routeTo.map(h => `<span class="route-hop">${getShortDisplayName(h) || h}</span>`).join(' → ')}</div>`;
            }
            
            let routeFromHtml = '';
            if (routeFrom.length > 0) {
                routeFromHtml = `<div class="route-hops" style="margin-top:8px;"><span class="route-direction">← ОТ</span> ${routeFrom.map(h => `<span class="route-hop">${getShortDisplayName(h) || h}</span>`).join(' → ')}</div>`;
            }
            
            let snrHtml = '';
            if (snrTo.length > 0) {
                snrHtml += `<div style="font-size:10px;color:#4ade80;margin-top:4px;">📡 SNR ДО: ${snrTo.map(s => s + 'dB').join(', ')}</div>`;
            }
            if (snrFrom.length > 0) {
                snrHtml += `<div style="font-size:10px;color:#60a5fa;">📡 SNR ОТ: ${snrFrom.map(s => s + 'dB').join(', ')}</div>`;
            }
            
            const timeStr = t.ts ? t.ts.replace('T', ' ') : '';
            
            let hopsToDisplay = '';
            let hopsFromDisplay = '';
            
            if (hopsTo === -1) {
                hopsToDisplay = '<span class="pending-badge">⏳ ожидание</span>';
            } else if (hopsTo === 0) {
                hopsToDisplay = '<span class="direct-badge">📡 прямой</span>';
            } else if (hopsTo === 1) {
                hopsToDisplay = '<span class="hops-badge one">📡 1 хоп</span>';
            } else {
                hopsToDisplay = `<span class="hops-badge multi">📡 ${hopsTo} хопов</span>`;
            }
            
            if (hopsFrom === -1) {
                hopsFromDisplay = '<span class="pending-badge">⏳ ожидание</span>';
            } else if (hopsFrom === 0) {
                hopsFromDisplay = '<span class="direct-badge">📡 прямой</span>';
            } else if (hopsFrom === 1) {
                hopsFromDisplay = '<span class="hops-badge one">📡 1 хоп</span>';
            } else {
                hopsFromDisplay = `<span class="hops-badge multi">📡 ${hopsFrom} хопов</span>`;
            }
            
            return `
                <tr>
                    <td class="mono muted">${timeStr}</td>
                    <td class="blue mono">${escapeHtml(getFullDisplayName(t.from_id))}</td>
                    <td class="green mono">${escapeHtml(getFullDisplayName(t.to_id))}</td>
                    <td class="route-cell">${routeToHtml}${routeFromHtml}${snrHtml}</td>
                    <td class="mono hops-count">${hopsToDisplay}</td>
                    <td class="mono hops-count">${hopsFromDisplay}</td>
                </tr>
            `;
        }).join('');
    } catch(e) {
        console.error('loadTraceroutes error:', e);
        const tbody = document.getElementById('traceroutes-table');
        if (tbody) {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка загрузки данных traceroute</td></tr>';
        }
    }
}

// Функция обновления списка узлов для выбора в traceroute
function updateTraceSelect() {
    const traceSelect = document.getElementById('trace-dest');
    if (!traceSelect) return;
    
    const onlineNodes = (window.allNodes || []).filter(n => {
        if (!n.id) return false;
        return isOnline(n.lastSeen);
    });
    
    const sortedNodes = [...onlineNodes].sort((a, b) => {
        const nameA = (a.longName || a.id || '').toLowerCase();
        const nameB = (b.longName || b.id || '').toLowerCase();
        return nameA.localeCompare(nameB);
    });
    
    const currentValue = traceSelect.value;
    
    traceSelect.innerHTML = '<option value="">🔍 Выберите узел...</option>' + 
        sortedNodes.map(n => {
            if (!n.id) return '';
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
            return `<option value="${n.id}">🟢 ${escapeHtml(displayName)}</option>`;
        }).join('');
    
    if (currentValue && sortedNodes.find(n => n.id === currentValue)) {
        traceSelect.value = currentValue;
    }
    
    if (sortedNodes.length === 0) {
        traceSelect.innerHTML = '<option value="">⚠️ Нет онлайн узлов</option>';
    }
}
