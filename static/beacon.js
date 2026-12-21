// ==================== ВКЛАДКА «МАЯК» ====================
// Только пассивный приём Mesh Beacon. Никакой отправки в эфир.

let beaconRefreshTimer = null;

function formatBeaconTime(ts) {
    if (!ts) return '—';
    if (typeof formatTimestamp === 'function') {
        const formatted = formatTimestamp(ts);
        if (formatted) return formatted;
    }
    const d = new Date(ts);
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleString('ru-RU');
}

function escapeBeacon(value) {
    if (typeof escapeHtml === 'function') return escapeHtml(value);
    return String(value === null || value === undefined ? '' : value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function renderBeacons(items) {
    const list = document.getElementById('beacon-list');
    const count = document.getElementById('beacon-count');
    if (!list) return;

    const beacons = Array.isArray(items) ? items : [];
    if (count) count.textContent = `(${beacons.length})`;
    if (!beacons.length) {
        list.innerHTML = '<div style="color:#94a3b8;font-size:13px;padding:12px;">Принятых маяков пока нет.</div>';
        return;
    }

    list.innerHTML = beacons.map((b) => {
        const id = escapeBeacon(b.from_id || '—');
        const name = escapeBeacon(b.long_name || b.short_name || '');
        const title = name ? `${name} · ${id}` : id;
        const message = escapeBeacon(b.message || 'без сообщения');
        const region = escapeBeacon(b.offer_region || '—');
        const preset = escapeBeacon(b.offer_preset || '—');
        const channel = escapeBeacon(b.offer_channel_name || '—');
        const slot = escapeBeacon(b.offer_frequency_slot ?? '—');
        const sightings = Number(b.sightings || 1);
        const snr = b.snr === null || b.snr === undefined ? '—' : `${Number(b.snr).toFixed(1)} дБ`;
        const rssi = b.rssi === null || b.rssi === undefined ? '—' : `${b.rssi} dBm`;
        return `
            <div class="config-section" style="margin-bottom:12px;">
                <div style="display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap;">
                    <strong style="font-size:14px;">📶 ${title}</strong>
                    <span style="font-size:11px;color:#94a3b8;">${formatBeaconTime(b.ts)} · приёмов: ${sightings}</span>
                </div>
                <div style="margin-top:6px;font-size:13px;">${message}</div>
                <div style="margin-top:6px;font-size:12px;color:#cbd5e1;">
                    Регион: ${region} · Пресет: ${preset} · Канал: ${channel} · Слот: ${slot}
                </div>
                <div style="margin-top:4px;font-size:12px;color:#94a3b8;">SNR: ${snr} · RSSI: ${rssi}</div>
            </div>
        `;
    }).join('');
}

async function refreshBeacons() {
    try {
        const resp = await fetch('/api/discovery/beacons?limit=200', { cache: 'no-store' });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${resp.status}`);
        }
        renderBeacons(data.beacons || []);
    } catch (e) {
        console.error('Beacon load error:', e);
        const list = document.getElementById('beacon-list');
        if (list) {
            list.innerHTML = `<div style="color:#f87171;font-size:13px;padding:12px;">Ошибка загрузки маяков: ${escapeBeacon(e.message || e)}</div>`;
        }
    }
}

async function clearBeacons() {
    if (typeof showConfirmDialog === 'function') {
        const ok = await showConfirmDialog({
            type: 'danger',
            title: 'Очистить маяки?',
            warning: 'Удаляются только сохранённые приёмы в локальной базе. Ничего в эфир не отправляется.',
            message: 'Все записи вкладки «Маяк» будут удалены.',
            confirmText: 'Удалить',
            cancelText: 'Отмена',
        });
        if (!ok) return;
    }
    try {
        const resp = await fetch('/api/discovery/beacons/clear', { method: 'POST' });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.ok) throw new Error(data.error || `HTTP ${resp.status}`);
        await refreshBeacons();
    } catch (e) {
        console.error('Beacon clear error:', e);
    }
}

function onBeaconTabShown() {
    refreshBeacons();
    if (beaconRefreshTimer) clearInterval(beaconRefreshTimer);
    beaconRefreshTimer = setInterval(() => {
        const panel = document.getElementById('panel-beacon');
        if (panel && panel.classList.contains('active')) refreshBeacons();
    }, 15000);
}

window.refreshBeacons = refreshBeacons;
window.clearBeacons = clearBeacons;
window.onBeaconTabShown = onBeaconTabShown;
