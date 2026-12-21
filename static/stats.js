// ==================== МОДУЛЬ СТАТИСТИКИ ====================
// Все функции, связанные со статистикой, вынесены в отдельный файл

// Глобальная переменная для графика (доступна извне)
let statsChart = null;

function setStatsNote(text) {
    const el = document.getElementById('stats-source-note');
    if (el) el.textContent = text ? `· ${text}` : '';
}

function clearStatsChart() {
    if (statsChart) {
        statsChart.destroy();
        statsChart = null;
    }
    const canvas = document.getElementById('packets-chart');
    if (canvas && canvas.getContext) {
        const ctx = canvas.getContext('2d');
        if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
}

// Статистика по пакетам — работает и в CLIENT, когда LOCAL_STATS не приходят
async function loadComputedLocalStats() {
    try {
        const r = await fetch('/api/local_stats?hours=24');
        const d = await r.json();
        const t = d.totals || {};
        setStatsNote('расчёт по пакетам (без LOCAL_STATS / ROUTER)');

        const set = (id, value) => {
            const el = document.getElementById(id);
            if (el) el.textContent = value;
        };
        set('stats-tx-total', (t.num_packets_tx || 0).toLocaleString());
        set('stats-rx-total', (t.num_packets_rx || 0).toLocaleString());
        set('stats-bad-total', (t.num_packets_rx_bad || 0).toLocaleString());
        set('stats-relay-total', t.num_tx_relay == null ? '—' : t.num_tx_relay.toLocaleString());

        const tbody = document.getElementById('stats-table');
        const series = d.series || [];
        if (!tbody) return;
        if (!series.length) {
            clearStatsChart();
            tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:40px;">📊 За последние 24 часа пакетов не было.</td></tr>';
            return;
        }
        tbody.innerHTML = series.slice().reverse().map(s => `
            <tr>
                <td class="mono muted">${escapeHtml(s.hour ? formatDateTime(s.hour + ':00:00') : '—')}</td>
                <td class="blue mono">${escapeHtml(getShortDisplayName(d.node_id))}</td>
                <td class="green">${(s.num_packets_tx || 0).toLocaleString()}</td>
                <td class="blue">${(s.num_packets_rx || 0).toLocaleString()}</td>
                <td class="red">${(s.num_packets_rx_bad || 0).toLocaleString()}</td>
                <td class="purple">—</td>
                <td class="yellow">${t.num_online_nodes || 0}</td>
                <td class="muted">${t.num_total_nodes || 0}</td>
            </tr>
        `).join('');

        updateStatsChart(series.map(s => ({
            ts: `${s.hour}:00:00`,
            num_packets_tx: s.num_packets_tx,
            num_packets_rx: s.num_packets_rx,
            num_packets_rx_bad: s.num_packets_rx_bad
        })));
    } catch (e) {
        console.error('loadComputedLocalStats error:', e);
        const tbody = document.getElementById('stats-table');
        if (tbody) tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка загрузки статистики</td></tr>';
    }
}

// Функция загрузки статистики сети
async function loadNetworkStats() {
    if (!window.myId) {
        await loadComputedLocalStats();
        return;
    }
    
    const url = `/api/network_stats?node_id=${encodeURIComponent(window.myId)}&limit=200`;
    
    try {
        const r = await fetch(url);
        const stats = await r.json();
        
        if (!stats || stats.length === 0) {
            await loadComputedLocalStats();
            return;
        }
        setStatsNote('источник: LOCAL_STATS');
        
        const totals = stats.reduce((acc, s) => {
            acc.tx += s.num_packets_tx || 0;
            acc.rx += s.num_packets_rx || 0;
            acc.bad += s.num_packets_rx_bad || 0;
            acc.relay += s.num_tx_relay || 0;
            return acc;
        }, { tx: 0, rx: 0, bad: 0, relay: 0 });
        
        const txTotal = document.getElementById('stats-tx-total');
        const rxTotal = document.getElementById('stats-rx-total');
        const badTotal = document.getElementById('stats-bad-total');
        const relayTotal = document.getElementById('stats-relay-total');
        
        if (txTotal) txTotal.textContent = totals.tx.toLocaleString();
        if (rxTotal) rxTotal.textContent = totals.rx.toLocaleString();
        if (badTotal) badTotal.textContent = totals.bad.toLocaleString();
        if (relayTotal) relayTotal.textContent = totals.relay.toLocaleString();
        
        const tbody = document.getElementById('stats-table');
        if (tbody) {
            tbody.innerHTML = stats.reverse().map(s => `
                <tr>
                    <td class="mono muted">${formatDateTime(s.ts)}</td>
                    <td class="blue mono">${getShortDisplayName(s.node_id)}</td>
                    <td class="green">${(s.num_packets_tx || 0).toLocaleString()}</td>
                    <td class="blue">${(s.num_packets_rx || 0).toLocaleString()}</td>
                    <td class="red">${(s.num_packets_rx_bad || 0).toLocaleString()}</td>
                    <td class="purple">${(s.num_tx_relay || 0).toLocaleString()}</td>
                    <td class="yellow">${s.num_online_nodes || 0}</td>
                    <td class="muted">${s.num_total_nodes || 0}</td>
                </tr>
            `).join('');
        }
        
        updateStatsChart(stats);
        
    } catch(e) {
        console.error('loadNetworkStats error:', e);
        const tbody = document.getElementById('stats-table');
        if (tbody) {
            tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка загрузки статистики</td></tr>';
        }
    }
}

// Функция обновления графика
function updateStatsChart(stats) {
    const canvas = document.getElementById('packets-chart');
    if (!canvas) return;
    
    if (typeof Chart === 'undefined') {
        console.log('Chart.js not loaded yet');
        return;
    }
    
    const ctx = canvas.getContext('2d');
    
    const lastStats = stats.slice(-50);
    const labels = lastStats.map(s => formatDateTime(s.ts).slice(0, 8));
    
    const txData = lastStats.map(s => s.num_packets_tx || 0);
    const rxData = lastStats.map(s => s.num_packets_rx || 0);
    const badData = lastStats.map(s => s.num_packets_rx_bad || 0);
    
    if (statsChart) {
        statsChart.destroy();
    }
    
    statsChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: labels,
            datasets: [
                {
                    label: '📤 Отправлено',
                    data: txData,
                    borderColor: '#4ade80',
                    backgroundColor: 'rgba(74, 222, 128, 0.1)',
                    tension: 0.3,
                    fill: true
                },
                {
                    label: '📥 Получено',
                    data: rxData,
                    borderColor: '#60a5fa',
                    backgroundColor: 'rgba(96, 165, 250, 0.1)',
                    tension: 0.3,
                    fill: true
                },
                {
                    label: '⚠️ Битые',
                    data: badData,
                    borderColor: '#f87171',
                    backgroundColor: 'rgba(248, 113, 113, 0.1)',
                    tension: 0.3,
                    fill: true
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'top',
                    labels: { color: '#e2e8f0' }
                },
                tooltip: {
                    mode: 'index',
                    intersect: false
                }
            },
            scales: {
                y: {
                    display: false,
                    beginAtZero: true
                },
                x: {
                    grid: { color: '#262d3a' },
                    ticks: { maxRotation: 45, minRotation: 45, color: '#9ca3af' }
                }
            }
        }
    });
}

// Функция обновления статистики
async function refreshStats() {
    await loadNetworkStats();
}

// Функция загрузки общей статистики (количество узлов и сообщений)
async function loadStats() {
    try {
        const r = await fetch('/api/data', { cache: 'no-store' });
        const d = await r.json();
        const statsDiv = document.getElementById('stats');
        if (statsDiv) {
            statsDiv.innerHTML = `
                <div class="stat"><div class="stat-value">${d.stats.nodes}</div><div class="stat-label">Узлов</div></div>
                <div class="stat"><div class="stat-value">${d.stats.messages}</div><div class="stat-label">Сообщений</div></div>
                <div class="stat"><div class="stat-value" id="ws-status" style="font-size: 14px;">🔴</div><div class="stat-label">WebSocket</div></div>
            `;
        }
        updateWsStatus(window.wsConnected);
    } catch(e) {
        console.error('loadStats error:', e);
    }
}

// Функция обновления счетчика сообщений
function applyMessageCountDelta(delta) {
    const d = Number(delta) || 0;
    if (d === 0) return;
    const msgCountSpan = document.getElementById('msg-count');
    if (!msgCountSpan) return;
    const current = parseInt(msgCountSpan.textContent, 10) || 0;
    msgCountSpan.textContent = Math.max(0, current + d);
}

async function updateMessageCount() {
    try {
        // cache-busting на случай старых прокси/браузерных кэшей
        const r = await fetch('/api/data?_=' + Date.now(), { cache: 'no-store' });
        const d = await r.json();
        const msgCountSpan = document.getElementById('msg-count');
        if (msgCountSpan) msgCountSpan.textContent = d.stats.messages || 0;
        const nodeCountSpan = document.getElementById('node-count');
        if (nodeCountSpan) nodeCountSpan.textContent = d.stats.nodes || 0;
    } catch(e) {
        console.error('updateMessageCount error:', e);
    }
}

// Функция обновления счетчика узлов
function updateNodeCount() {
    const nodeCountSpan = document.getElementById('node-count');
    if (nodeCountSpan) nodeCountSpan.textContent = window.allNodes ? window.allNodes.length : 0;
}
