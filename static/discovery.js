// ==================== Сканирование MESH (Local Mesh Discovery) ====================

let discoveryState = null;
let discoveryPresets = [];
let discoverySelectedPresets = new Set(['LONG_FAST']);
let discoveryPollTimer = null;
let discoveryPollInFlight = false;
let discoveryResults = [];
let discoveryLastActive = false;
let discoveryRecommendation = null;
let discoveryHistory = [];
let discoverySelectedSessionId = null;
let discoveryLastDetail = null;

function discoveryEl(id) {
    return document.getElementById(id);
}

function isDiscoveryPanelActive() {
    const panel = discoveryEl('panel-discovery');
    return !!(panel && panel.classList.contains('active'));
}

function formatDiscoveryDuration(seconds) {
    const value = Math.max(0, Math.round(Number(seconds) || 0));
    const h = Math.floor(value / 3600);
    const m = Math.floor((value % 3600) / 60);
    const s = value % 60;
    const parts = [];
    if (h) parts.push(`${h}ч`);
    if (m || h) parts.push(`${m}м`);
    if (s || !parts.length) parts.push(`${s}с`);
    return parts.join(' ');
}

function discoveryFormatTime(value) {
    if (!value) return '—';
    try {
        if (typeof formatDateTime === 'function') {
            const formatted = formatDateTime(value);
            if (formatted) return formatted;
        }
    } catch (e) {}
    return String(value);
}

function discoveryEscape(value) {
    if (typeof escapeHtml === 'function') return escapeHtml(String(value == null ? '' : value));
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function onDiscoveryPresetChange() {
    const boxes = document.querySelectorAll('.discovery-preset-checkbox');
    discoverySelectedPresets = new Set();
    boxes.forEach(box => {
        if (box.checked) discoverySelectedPresets.add(box.value);
    });
    const countEl = discoveryEl('discovery-presets-count');
    if (countEl) countEl.textContent = String(discoverySelectedPresets.size);
}

function renderDiscoveryPresets() {
    const container = discoveryEl('discovery-presets');
    if (!container) return;
    if (!Array.isArray(discoveryPresets) || !discoveryPresets.length) {
        container.innerHTML = '<span style="color:#94a3b8;font-size:12px;">Пресеты пока не загружены</span>';
        return;
    }
    if (!discoverySelectedPresets.size) discoverySelectedPresets.add('LONG_FAST');
    container.innerHTML = discoveryPresets.map(p => {
        const checked = discoverySelectedPresets.has(p.name) ? 'checked' : '';
        return `<label class="discovery-preset-item">
            <input type="checkbox" class="discovery-preset-checkbox" value="${discoveryEscape(p.name)}" ${checked} onchange="onDiscoveryPresetChange()">
            <span>${discoveryEscape(p.label || p.name)}</span>
            <small>${discoveryEscape(p.name)}</small>
        </label>`;
    }).join('');
    const countEl = discoveryEl('discovery-presets-count');
    if (countEl) countEl.textContent = String(discoverySelectedPresets.size);
}

async function loadDiscoveryPresets() {
    try {
        const response = await fetch('/api/discovery/presets', { cache: 'no-store' });
        const data = await response.json();
        if (data && Array.isArray(data.presets)) {
            discoveryPresets = data.presets;
            const names = new Set(discoveryPresets.map(p => p.name));
            if (![...discoverySelectedPresets].some(n => names.has(n))) {
                discoverySelectedPresets = new Set(names.has('LONG_FAST') ? ['LONG_FAST'] : (discoveryPresets[0] ? [discoveryPresets[0].name] : []));
            }
            renderDiscoveryPresets();
        }
    } catch (e) {
        console.warn('Discovery presets load error:', e);
        const container = discoveryEl('discovery-presets');
        if (container) container.innerHTML = '<span style="color:#f87171;font-size:12px;">Не удалось загрузить пресеты</span>';
    }
}

function onDiscoveryTimerToggle() {
    const cb = discoveryEl('discovery-timer-enabled');
    const label = discoveryEl('discovery-timer-enabled-label');
    const hint = discoveryEl('discovery-timer-hint');
    const enabled = !!(cb && cb.checked);
    if (label) label.textContent = enabled ? 'Таймер включён' : 'Таймер выключен';
    if (hint) {
        hint.textContent = enabled
            ? 'Пресеты переключаются автоматически по истечении заданного времени.'
            : 'Таймер выключен: пресет слушается до кнопки «Следующий пресет» или «Остановить».';
    }
    const minutesInput = discoveryEl('discovery-timer-minutes');
    if (minutesInput) minutesInput.disabled = !enabled || isDiscoveryActiveState(discoveryState && discoveryState.state);
}

function isDiscoveryActiveState(state) {
    return ['PREPARING', 'SHIFTING', 'WAITING_RECONNECT', 'DWELL', 'RESTORING'].includes(String(state || ''));
}

function updateDiscoveryTimerProgress(data, active, state) {
    const bar = discoveryEl('discovery-timer-progress-bar');
    const textEl = discoveryEl('discovery-timer-progress-text');
    if (!bar && !textEl) return;
    if (bar) {
        bar.classList.remove('indeterminate');
        bar.style.width = '0%';
    }
    if (active && state === 'DWELL') {
        if (data.timer_enabled) {
            const dwell = Number(data.dwell_seconds) || 0;
            const remaining = Math.max(0, Number(data.remaining_seconds) || 0);
            const elapsed = Math.max(0, dwell - remaining);
            const percent = dwell > 0 ? Math.max(0, Math.min(100, (elapsed / dwell) * 100)) : 0;
            if (bar) bar.style.width = `${percent.toFixed(1)}%`;
            if (textEl) {
                textEl.textContent = dwell > 0
                    ? `${formatDiscoveryDuration(elapsed)} / ${formatDiscoveryDuration(dwell)}`
                    : 'Ожидание таймера…';
            }
        } else {
            if (bar) {
                bar.classList.add('indeterminate');
                bar.style.width = '100%';
            }
            if (textEl) {
                textEl.textContent = `Без таймера · прошло ${formatDiscoveryDuration(data.elapsed_seconds)}`;
            }
        }
    } else if (active) {
        if (textEl) {
            textEl.textContent = state === 'RESTORING'
                ? 'Восстановление настроек…'
                : 'Ожидание таймера…';
        }
    } else if (state === 'COMPLETED') {
        if (bar) bar.style.width = '100%';
        if (textEl) textEl.textContent = 'Таймер завершён';
    } else if (textEl) {
        textEl.textContent = 'Таймер не активен';
    }
}

function setDiscoveryControlsState(active) {
    const startBtn = discoveryEl('discovery-start-btn');
    const stopBtn = discoveryEl('discovery-stop-btn');
    const nextBtn = discoveryEl('discovery-next-btn');
    const timerCb = discoveryEl('discovery-timer-enabled');
    const minutesInput = discoveryEl('discovery-timer-minutes');
    if (startBtn) startBtn.disabled = !!active;
    if (stopBtn) stopBtn.disabled = !active;
    const state = discoveryState && discoveryState.state;
    if (nextBtn) nextBtn.disabled = !(active && state === 'DWELL');
    if (timerCb) timerCb.disabled = !!active;
    if (minutesInput) minutesInput.disabled = !!active || !(timerCb ? timerCb.checked : true);
    document.querySelectorAll('.discovery-preset-checkbox').forEach(box => {
        box.disabled = !!active;
    });
}

function applyDiscoveryStatus(data) {
    if (!data || typeof data !== 'object') return;
    discoveryState = data;
    const state = String(data.state || 'IDLE');
    const active = isDiscoveryActiveState(state);
    window.discoveryState = data;

    const badge = discoveryEl('discovery-state-label');
    if (badge) {
        const labels = {
            IDLE: 'Ожидание',
            PREPARING: 'Подготовка…',
            SHIFTING: 'Переключение…',
            WAITING_RECONNECT: 'Ожидание связи…',
            DWELL: 'Идёт прослушивание',
            RESTORING: 'Восстановление настроек…',
            COMPLETED: 'Завершено',
            CANCELLED: 'Остановлено',
            FAILED: 'Ошибка',
        };
        badge.textContent = labels[state] || state;
        badge.className = 'discovery-state-badge' + (active ? ' active' : (state === 'FAILED' ? ' error' : ''));
    }

    const statusText = discoveryEl('discovery-status-text');
    if (statusText) {
        const fallbackLabels = {
            IDLE: 'Ожидание запуска',
            COMPLETED: 'Сканирование завершено',
            CANCELLED: 'Сканирование остановлено',
            FAILED: 'Ошибка сканирования',
        };
        let text = data.message || fallbackLabels[state] || state;
        if (data.error && !String(text).includes(String(data.error))) {
            text = `${text} — ${data.error}`;
        }
        statusText.textContent = text;
    }

    const currentPreset = discoveryEl('discovery-current-preset');
    if (currentPreset) {
        currentPreset.textContent = data.preset_label || data.preset || '—';
    }

    const timerEl = discoveryEl('discovery-timer-remaining');
    if (timerEl) {
        if (active && state === 'DWELL') {
            if (data.timer_enabled && data.remaining_seconds != null) {
                timerEl.textContent = formatDiscoveryDuration(data.remaining_seconds);
            } else if (!data.timer_enabled) {
                timerEl.textContent = `прошло ${formatDiscoveryDuration(data.elapsed_seconds)} (без таймера)`;
            } else {
                timerEl.textContent = '—';
            }
        } else if (active && data.remaining_seconds != null) {
            timerEl.textContent = formatDiscoveryDuration(data.remaining_seconds);
        } else {
            timerEl.textContent = '—';
        }
    }
    updateDiscoveryTimerProgress(data, active, state);

    const live = data.live || {};
    const setText = (id, value) => {
        const el = discoveryEl(id);
        if (el) el.textContent = (value === null || value === undefined || value === '') ? '—' : String(value);
    };
    setText('discovery-live-packets', live.packets != null ? live.packets : 0);
    setText('discovery-live-nodes', live.nodes != null ? live.nodes : 0);
    setText('discovery-live-direct', live.direct != null ? live.direct : 0);
    setText('discovery-live-relayed', live.relayed != null ? live.relayed : 0);
    setText('discovery-live-dup', live.dup != null ? live.dup : 0);
    setText('discovery-live-bad', live.bad != null ? live.bad : 0);
    setText('discovery-live-snr', live.avg_snr != null ? `${live.avg_snr} дБ` : '—');
    setText('discovery-live-rssi', live.avg_rssi != null ? `${live.avg_rssi} дБм` : '—');

    const bar = discoveryEl('discovery-progress-bar');
    if (bar) {
        let percent = 0;
        if (active) {
            const total = Math.max(1, Number(data.presets_total) || (Array.isArray(data.presets) ? data.presets.length : 1));
            const idx = Number(data.preset_index) || 0;
            if (state === 'DWELL') {
                let frac = 0.5;
                if (data.timer_enabled && Number(data.dwell_seconds) > 0) {
                    const rem = Number(data.remaining_seconds || 0);
                    frac = Math.max(0, Math.min(1, 1 - rem / Number(data.dwell_seconds)));
                }
                percent = ((idx + frac) / total) * 100;
            } else if (state === 'RESTORING') {
                percent = 100;
            } else if (state === 'PREPARING') {
                percent = 2;
            } else {
                percent = (idx / total) * 100;
            }
        } else if (state === 'COMPLETED') {
            percent = 100;
        }
        bar.style.width = `${Math.max(0, Math.min(100, percent)).toFixed(1)}%`;
    }

    setDiscoveryControlsState(active);

    if (discoveryLastActive && !active) {
        loadDiscoveryHistory();
        loadDiscoveryResults();
    }
    discoveryLastActive = active;
}

async function loadDiscoveryStatus() {
    if (discoveryPollInFlight) return;
    discoveryPollInFlight = true;
    try {
        const response = await fetch('/api/discovery/status', { cache: 'no-store' });
        const data = await response.json();
        applyDiscoveryStatus(data);
    } catch (e) {
        console.warn('Discovery status load error:', e);
    } finally {
        discoveryPollInFlight = false;
    }
}

function discoveryStatusLabel(result) {
    if (!result) return '';
    if (Number(result.live)) return 'идёт';
    return 'сохранено';
}

function renderDiscoveryResults() {
    const tbody = discoveryEl('discovery-results-body');
    if (!tbody) return;
    if (!Array.isArray(discoveryResults) || !discoveryResults.length) {
        tbody.innerHTML = '<tr><td colspan="13" style="text-align:center;color:#94a3b8;padding:20px;">Сохранённых результатов пока нет</td></tr>';
        return;
    }
    tbody.innerHTML = discoveryResults.map(r => {
        const snr = r.avg_snr != null ? `${Number(r.avg_snr).toFixed(1)} дБ` : '—';
        const rssi = r.avg_rssi != null ? `${Number(r.avg_rssi).toFixed(1)} дБм` : '—';
        const dur = formatDiscoveryDuration(r.duration_seconds || 0);
        const label = r.preset_label || r.preset || '—';
        const canShowNodes = !Number(r.live);
        const sessionId = Number(r.session_id) || 0;
        const exportCell = canShowNodes
            ? `<div class="discovery-row-actions" onclick="event.stopPropagation()">
                   <button class="btn-secondary discovery-row-export" title="Экспорт этого сканирования в CSV" onclick="exportDiscoverySession(${sessionId}, 'csv')">CSV</button>
                   <button class="btn-secondary discovery-row-export" title="Экспорт этого сканирования в TXT" onclick="exportDiscoverySession(${sessionId}, 'txt')">TXT</button>
               </div>`
            : '—';
        return `<tr ${canShowNodes ? `onclick="showDiscoveryResultNodes(${Number(r.session_id)}, '${discoveryEscape(r.preset)}')" style="cursor:pointer"` : ''}>
            <td>${discoveryEscape(discoveryFormatTime(r.started_at))}</td>
            <td><b>${discoveryEscape(label)}</b></td>
            <td>${dur}</td>
            <td>${Number(r.packets_rx) || 0}</td>
            <td>${Number(r.nodes_total) || 0}</td>
            <td>${Number(r.nodes_direct) || 0}</td>
            <td>${Number(r.nodes_relayed) || 0}</td>
            <td>${Number(r.packets_dup) || 0}</td>
            <td>${Number(r.packets_bad) || 0}</td>
            <td>${snr}</td>
            <td>${rssi}</td>
            <td>${discoveryEscape(discoveryStatusLabel(r))}</td>
            <td>${exportCell}</td>
        </tr>`;
    }).join('');
}

function renderDiscoveryRecommendation() {
    const el = discoveryEl('discovery-recommendation');
    if (!el) return;
    if (discoveryRecommendation && discoveryRecommendation.text) {
        el.textContent = `🏆 ${discoveryRecommendation.text}`;
        el.style.display = 'block';
    } else {
        el.textContent = '';
        el.style.display = 'none';
    }
}

function discoverySessionStatusLabel(status) {
    const labels = {
        preparing: 'подготовка',
        shifting: 'переключение',
        waiting_reconnect: 'ожидание связи',
        dwell: 'прослушивание',
        restoring: 'восстановление',
        completed: 'завершена',
        cancelled: 'остановлена',
        failed: 'ошибка',
        interrupted_restored: 'восстановлена после сбоя',
    };
    return labels[String(status || '')] || String(status || '');
}

async function loadDiscoveryHistory() {
    try {
        const response = await fetch('/api/discovery/history?limit=50', { cache: 'no-store' });
        const data = await response.json();
        if (!data || !Array.isArray(data.sessions)) return;
        discoveryHistory = data.sessions;
        const select = discoveryEl('discovery-session-select');
        if (select) {
            const previous = discoverySelectedSessionId != null ? String(discoverySelectedSessionId) : (select.value || '');
            select.innerHTML = '<option value="">Все сессии</option>' + discoveryHistory.map(s => {
                const label = `#${s.id} · ${discoveryFormatTime(s.started_at)} · ${discoverySessionStatusLabel(s.status)}`;
                return `<option value="${Number(s.id)}">${discoveryEscape(label)}</option>`;
            }).join('');
            if (previous && discoveryHistory.some(s => String(s.id) === previous)) {
                select.value = previous;
                discoverySelectedSessionId = Number(previous);
            } else if (previous === '') {
                select.value = '';
                discoverySelectedSessionId = null;
            } else {
                select.value = '';
                discoverySelectedSessionId = null;
            }
        }
    } catch (e) {
        console.warn('Discovery history load error:', e);
    }
}

function onDiscoverySessionChange() {
    const select = discoveryEl('discovery-session-select');
    const value = select ? select.value : '';
    discoverySelectedSessionId = value ? Number(value) : null;
    loadDiscoveryResults();
}

async function loadDiscoveryResults() {
    try {
        let url = '/api/discovery/results?limit=200&nodes=1';
        if (discoverySelectedSessionId != null) {
            url += `&session_id=${encodeURIComponent(discoverySelectedSessionId)}`;
        }
        const response = await fetch(url, { cache: 'no-store' });
        const data = await response.json();
        if (data && Array.isArray(data.results)) {
            discoveryResults = data.results;
            window.discoveryResults = discoveryResults;
            discoveryRecommendation = data.recommendation || null;
            renderDiscoveryRecommendation();
            renderDiscoveryResults();
            if (typeof setDiscoveryMapData === 'function') {
                setDiscoveryMapData(discoveryResults);
            } else if (typeof renderDiscoveryMap === 'function') {
                renderDiscoveryMap();
            }
        }
    } catch (e) {
        console.warn('Discovery results load error:', e);
    }
}

function renderDiscoveryNeighborsAndBeacons(result, nodes) {
    const neighborSection = discoveryEl('discovery-neighbors-section');
    const neighborBody = discoveryEl('discovery-neighbors-body');
    const beaconSection = discoveryEl('discovery-beacons-section');
    const beaconBody = discoveryEl('discovery-beacons-body');
    const nodeNames = new Map();
    for (const n of (nodes || [])) {
        if (n.node_id) nodeNames.set(n.node_id, n.long_name || n.short_name || n.node_id);
    }
    const nameOf = id => nodeNames.get(id) || id || '—';

    if (neighborSection && neighborBody) {
        const links = Array.isArray(result.neighbors) ? result.neighbors : [];
        if (links.length) {
            neighborBody.innerHTML = links.map(link => `<tr>
                <td>${discoveryEscape(nameOf(link.reporter_id))}</td>
                <td>${discoveryEscape(nameOf(link.neighbor_id))}</td>
                <td>${link.snr != null ? Number(link.snr).toFixed(1) + ' дБ' : '—'}</td>
                <td>${discoveryEscape(discoveryFormatTime(link.last_heard))}</td>
            </tr>`).join('');
            neighborSection.style.display = 'block';
        } else {
            neighborBody.innerHTML = '';
            neighborSection.style.display = 'none';
        }
    }

    if (beaconSection && beaconBody) {
        const beacons = Array.isArray(result.beacons) ? result.beacons : [];
        if (beacons.length) {
            beaconBody.innerHTML = beacons.map((b, index) => {
                const hasChannel = !!(b.offer_channel_name || b.offer_channel_psk_b64);
                return `<tr>
                    <td title="${discoveryEscape(b.from_id)}">${discoveryEscape(nameOf(b.from_id))}</td>
                    <td>${discoveryEscape(b.message || '—')}</td>
                    <td>${discoveryEscape(b.offer_channel_name || '(без имени)')}</td>
                    <td>${discoveryEscape(b.offer_preset || '—')}</td>
                    <td>${b.offer_region != null ? b.offer_region : '—'}</td>
                    <td>${b.offer_frequency_slot != null ? b.offer_frequency_slot : '—'}</td>
                    <td>${b.offer_channel_psk_b64 ? '🔒 есть' : '🔓 нет'}</td>
                    <td>${hasChannel
                        ? `<button class="btn-primary" style="font-size:11px;padding:4px 8px;" onclick="scanDiscoveryBeacon(${index})">▶️ Сканировать канал</button>`
                        : '—'}</td>
                </tr>`;
            }).join('');
            beaconSection.style.display = 'block';
        } else {
            beaconBody.innerHTML = '';
            beaconSection.style.display = 'none';
        }
    }
}

async function showDiscoveryResultNodes(sessionId, preset) {
    try {
        const response = await fetch(`/api/discovery/results?session_id=${encodeURIComponent(sessionId)}&nodes=1&limit=500`, { cache: 'no-store' });
        const data = await response.json();
        const results = (data && Array.isArray(data.results)) ? data.results : [];
        const result = results.find(r => r.session_id === sessionId && r.preset === preset) || results[0];
        const detail = discoveryEl('discovery-result-detail');
        const title = discoveryEl('discovery-result-detail-title');
        const tbody = discoveryEl('discovery-nodes-body');
        if (!detail || !tbody || !result) return;
        discoveryLastDetail = result;
        window.discoveryLastDetail = result;
        if (title) {
            title.textContent = `УЗЛЫ ПРЕСЕТА ${result.preset_label || result.preset} (${discoveryFormatTime(result.started_at)})`;
        }
        const nodes = Array.isArray(result.nodes) ? result.nodes : [];
        if (!nodes.length) {
            tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:#94a3b8;padding:16px;">Узлы не зафиксированы</td></tr>';
        } else {
            tbody.innerHTML = nodes.map(n => {
                const name = n.long_name || n.short_name || n.node_id || '—';
                const coords = (n.latitude != null && n.longitude != null)
                    ? `${Number(n.latitude).toFixed(5)}, ${Number(n.longitude).toFixed(5)}` : '—';
                return `<tr>
                    <td title="${discoveryEscape(n.node_id)}">${discoveryEscape(name)}${n.source === 'neighbor' ? ' <small style="color:#94a3b8;">(NeighborInfo)</small>' : ''}</td>
                    <td>${discoveryEscape(n.node_id || '—')}</td>
                    <td>${discoveryEscape(n.hw_model || '—')}</td>
                    <td>${n.hops != null ? n.hops : '—'}${Number(n.direct) ? ' (прямой)' : ''}</td>
                    <td>${Number(n.packets) || 0}</td>
                    <td>${n.snr != null ? Number(n.snr).toFixed(1) + ' дБ' : '—'}</td>
                    <td>${n.rssi != null ? Number(n.rssi).toFixed(1) + ' дБм' : '—'}</td>
                    <td>${discoveryEscape(coords)}</td>
                </tr>`;
            }).join('');
        }
        renderDiscoveryNeighborsAndBeacons(result, nodes);
        detail.style.display = 'block';
    } catch (e) {
        console.warn('Discovery nodes load error:', e);
        if (typeof showToast === 'function') showToast('Не удалось загрузить узлы пресета', 'error');
    }
}

async function scanDiscoveryBeacon(index) {
    const result = discoveryLastDetail || window.discoveryLastDetail;
    const beacons = result && Array.isArray(result.beacons) ? result.beacons : [];
    const beacon = beacons[Number(index)];
    if (!beacon) return;
    const timerCb = discoveryEl('discovery-timer-enabled');
    const timerEnabled = timerCb ? !!timerCb.checked : true;
    const minutesInput = discoveryEl('discovery-timer-minutes');
    const minutes = Math.max(1, Math.min(1440, Number(minutesInput && minutesInput.value) || 5));
    const preset = beacon.offer_preset || 'LONG_FAST';
    const channelName = beacon.offer_channel_name || '';
    try {
        const response = await fetch('/api/discovery/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: JSON.stringify({
                presets: [],
                custom_channels: [{
                    preset,
                    channel_name: channelName,
                    channel_psk_b64: beacon.offer_channel_psk_b64 || '',
                    use_aead: !!beacon.offer_use_aead,
                    region: beacon.offer_region || null,
                    frequency_slot: beacon.offer_frequency_slot || 0,
                    label: `${preset} · ${channelName || 'канал'}`,
                }],
                dwell_seconds: minutes * 60,
                timer_enabled: timerEnabled,
            }),
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        discoveryLastActive = false;
        applyDiscoveryStatus(data);
        if (typeof showToast === 'function') showToast('Запущено сканирование канала из Mesh Beacon', 'success');
    } catch (e) {
        console.error('Discovery beacon scan error:', e);
        if (typeof showToast === 'function') showToast(`Сканирование канала: ${e.message}`, 'error');
    }
}

function discoveryCsvEscape(value) {
    const text = value == null ? '' : String(value);
    if (/[",\r\n]/.test(text)) return '"' + text.replace(/"/g, '""') + '"';
    return text;
}

function buildDiscoveryCsv(results, recommendation) {
    const columns = [
        'session_id', 'started_at', 'finished_at', 'preset', 'preset_label',
        'duration_seconds', 'packets_rx', 'packets_bad', 'packets_dup',
        'nodes_total', 'nodes_direct', 'nodes_relayed', 'avg_snr', 'avg_rssi',
        'channel_util', 'air_util_tx',
    ];
    const lines = [columns.join(',')];
    for (const row of (results || [])) {
        lines.push(columns.map(col => discoveryCsvEscape(row[col])).join(','));
    }
    if (recommendation && recommendation.text) {
        lines.push('');
        lines.push(['recommendation', recommendation.text].map(discoveryCsvEscape).join(','));
    }
    return lines.join('\r\n');
}

function buildDiscoveryTxt(results, recommendation) {
    const lines = [];
    lines.push('ОТЧЁТ СКАНИРОВАНИЯ MESH');
    lines.push(`Сформирован: ${discoveryFormatTime(new Date().toISOString())}`);
    lines.push(`Записей: ${(results || []).length}`);
    if (recommendation && recommendation.text) {
        lines.push('');
        lines.push(`РЕКОМЕНДАЦИЯ: ${recommendation.text}`);
    }
    for (const row of (results || [])) {
        lines.push('');
        lines.push(`=== ${row.preset_label || row.preset} (сессия #${row.session_id}) ===`);
        lines.push(`Время: ${discoveryFormatTime(row.started_at)} — ${row.finished_at ? discoveryFormatTime(row.finished_at) : '—'}`);
        lines.push(`Длительность: ${formatDiscoveryDuration(row.duration_seconds || 0)}`);
        lines.push(`Пакеты: ${Number(row.packets_rx) || 0}, дубли: ${Number(row.packets_dup) || 0}, битые: ${Number(row.packets_bad) || 0}`);
        lines.push(`Узлы: ${Number(row.nodes_total) || 0} (напрямую: ${Number(row.nodes_direct) || 0}, ретрансляция: ${Number(row.nodes_relayed) || 0})`);
        lines.push(`SNR: ${row.avg_snr != null ? Number(row.avg_snr).toFixed(2) + ' дБ' : 'н/д'}, RSSI: ${row.avg_rssi != null ? Number(row.avg_rssi).toFixed(2) + ' дБм' : 'н/д'}`);
        const nodes = Array.isArray(row.nodes) ? row.nodes : [];
        if (nodes.length) {
            lines.push('  Узлы:');
            for (const n of nodes) {
                const coords = (n.latitude != null && n.longitude != null)
                    ? ` [${Number(n.latitude).toFixed(5)}, ${Number(n.longitude).toFixed(5)}]` : '';
                lines.push(`  - ${n.long_name || n.short_name || n.node_id} (${n.node_id})${n.source === 'neighbor' ? ' [NeighborInfo]' : ''}: пакетов=${Number(n.packets) || 0}, hops=${n.hops != null ? n.hops : '—'}, SNR=${n.snr != null ? Number(n.snr).toFixed(1) : '—'}, RSSI=${n.rssi != null ? Number(n.rssi).toFixed(1) : '—'}${coords}`);
            }
        }
        const links = Array.isArray(row.neighbors) ? row.neighbors : [];
        if (links.length) {
            lines.push('  NeighborInfo:');
            for (const link of links) {
                lines.push(`  - ${link.reporter_id} → ${link.neighbor_id}: SNR=${link.snr != null ? Number(link.snr).toFixed(1) : '—'}`);
            }
        }
        const beacons = Array.isArray(row.beacons) ? row.beacons : [];
        if (beacons.length) {
            lines.push('  Mesh Beacon:');
            for (const b of beacons) {
                lines.push(`  - от ${b.from_id || '—'}: канал="${b.offer_channel_name || ''}", preset=${b.offer_preset || '—'}, region=${b.offer_region || 0}, slot=${b.offer_frequency_slot || 0}; ${b.message || ''}`);
            }
        }
    }
    return lines.join('\n');
}

function downloadDiscoveryFile(filename, text, mime) {
    try {
        if (typeof Blob === 'undefined' || typeof URL === 'undefined' || !URL.createObjectURL) return false;
        const blob = new Blob([text], { type: mime });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => { try { URL.revokeObjectURL(url); } catch (e) {} }, 1000);
        return true;
    } catch (e) {
        console.warn('Discovery export error:', e);
        return false;
    }
}

async function exportDiscoverySession(sessionId, format) {
    const sid = Number(sessionId);
    if (!sid) {
        if (typeof showToast === 'function') showToast('Не указана сессия сканирования', 'error');
        return '';
    }
    const isCsv = String(format).toLowerCase() === 'csv';
    let results = [];
    let recommendation = null;
    try {
        const response = await fetch(`/api/discovery/results?session_id=${encodeURIComponent(sid)}&nodes=1&limit=500`, { cache: 'no-store' });
        const data = await response.json();
        if (data && Array.isArray(data.results)) {
            results = data.results;
            recommendation = data.recommendation || null;
        }
    } catch (e) {
        console.warn('Discovery session export load error:', e);
        if (typeof showToast === 'function') showToast('Не удалось загрузить данные сканирования', 'error');
        return '';
    }
    if (!results.length) {
        if (typeof showToast === 'function') showToast('Нет результатов для экспорта', 'error');
        return '';
    }
    const text = isCsv
        ? buildDiscoveryCsv(results, recommendation)
        : buildDiscoveryTxt(results, recommendation);
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '');
    const filename = `mesh_discovery_scan_${sid}_${stamp}.${isCsv ? 'csv' : 'txt'}`;
    downloadDiscoveryFile(filename, text, isCsv ? 'text/csv;charset=utf-8' : 'text/plain;charset=utf-8');
    if (typeof showToast === 'function') {
        showToast(`Отчёт сканирования #${sid} (${isCsv ? 'CSV' : 'TXT'}) сформирован`, 'success');
    }
    return text;
}

function exportDiscoveryReport(format) {
    let sid = discoverySelectedSessionId;
    if (!sid && Array.isArray(discoveryResults) && discoveryResults.length) {
        sid = Number(discoveryResults[0].session_id) || null;
    }
    if (!sid) {
        if (typeof showToast === 'function') showToast('Нет результатов для экспорта', 'error');
        return Promise.resolve('');
    }
    return exportDiscoverySession(sid, format);
}

async function startDiscoveryScan() {
    const boxes = document.querySelectorAll('.discovery-preset-checkbox');
    const presets = [];
    boxes.forEach(box => { if (box.checked) presets.push(box.value); });
    if (!presets.length) {
        if (typeof showToast === 'function') showToast('Выберите хотя бы один пресет', 'error');
        return;
    }
    const timerCb = discoveryEl('discovery-timer-enabled');
    const timerEnabled = timerCb ? !!timerCb.checked : true;
    const minutesInput = discoveryEl('discovery-timer-minutes');
    const minutes = Math.max(1, Math.min(1440, Number(minutesInput && minutesInput.value) || 5));
    if (minutesInput) minutesInput.value = String(minutes);
    const startBtn = discoveryEl('discovery-start-btn');
    if (startBtn) startBtn.disabled = true;
    try {
        const response = await fetch('/api/discovery/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: JSON.stringify({
                presets,
                dwell_seconds: minutes * 60,
                timer_enabled: timerEnabled,
            }),
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        discoveryLastActive = false;
        applyDiscoveryStatus(data);
        if (typeof showToast === 'function') showToast('Сканирование MESH запущено', 'success');
    } catch (e) {
        console.error('Discovery start error:', e);
        if (typeof showToast === 'function') showToast(`Сканирование MESH: ${e.message}`, 'error');
        const statusText = discoveryEl('discovery-status-text');
        if (statusText) statusText.textContent = `Ошибка: ${e.message}`;
        loadDiscoveryStatus();
    }
}

async function stopDiscoveryScan() {
    const stopBtn = discoveryEl('discovery-stop-btn');
    if (stopBtn) stopBtn.disabled = true;
    try {
        const response = await fetch('/api/discovery/stop', { method: 'POST', cache: 'no-store' });
        const data = await response.json();
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        applyDiscoveryStatus(data);
        if (typeof showToast === 'function') showToast('Остановка сканирования…', 'info');
    } catch (e) {
        console.error('Discovery stop error:', e);
        if (typeof showToast === 'function') showToast(`Остановка сканирования: ${e.message}`, 'error');
        loadDiscoveryStatus();
    }
}

async function nextDiscoveryPreset() {
    try {
        const response = await fetch('/api/discovery/next', { method: 'POST', cache: 'no-store' });
        const data = await response.json();
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        applyDiscoveryStatus(data);
    } catch (e) {
        console.error('Discovery next error:', e);
        if (typeof showToast === 'function') showToast(`Переключение пресета: ${e.message}`, 'error');
    }
}

function handleDiscoveryUpdate(data) {
    applyDiscoveryStatus(data);
}

function onDiscoveryTabShown() {
    loadDiscoveryPresets();
    loadDiscoveryStatus();
    loadDiscoveryHistory();
    loadDiscoveryResults();
    if (typeof initDiscoveryMap === 'function') initDiscoveryMap();
    if (typeof setTimeout === 'function') {
        setTimeout(() => {
            if (typeof renderDiscoveryMap === 'function') renderDiscoveryMap();
        }, 50);
    }
}

function initDiscovery() {
    if (typeof fetch !== 'function') return;
    if (typeof initDiscoveryMap === 'function') initDiscoveryMap();
    loadDiscoveryPresets();
    loadDiscoveryStatus();
    loadDiscoveryHistory();
    loadDiscoveryResults();
    onDiscoveryTimerToggle();
    if (!discoveryPollTimer && typeof setInterval === 'function') {
        discoveryPollTimer = setInterval(() => {
            if (isDiscoveryPanelActive()) loadDiscoveryStatus();
        }, 2000);
    }
}

window.initDiscovery = initDiscovery;
window.loadDiscoveryPresets = loadDiscoveryPresets;
window.loadDiscoveryStatus = loadDiscoveryStatus;
window.loadDiscoveryHistory = loadDiscoveryHistory;
window.loadDiscoveryResults = loadDiscoveryResults;
window.startDiscoveryScan = startDiscoveryScan;
window.stopDiscoveryScan = stopDiscoveryScan;
window.nextDiscoveryPreset = nextDiscoveryPreset;
window.handleDiscoveryUpdate = handleDiscoveryUpdate;
window.onDiscoveryPresetChange = onDiscoveryPresetChange;
window.onDiscoveryTimerToggle = onDiscoveryTimerToggle;
window.showDiscoveryResultNodes = showDiscoveryResultNodes;
window.onDiscoveryTabShown = onDiscoveryTabShown;
window.onDiscoverySessionChange = onDiscoverySessionChange;
window.scanDiscoveryBeacon = scanDiscoveryBeacon;
window.exportDiscoveryReport = exportDiscoveryReport;
window.exportDiscoverySession = exportDiscoverySession;
window.buildDiscoveryCsv = buildDiscoveryCsv;
window.buildDiscoveryTxt = buildDiscoveryTxt;
