// ==================== Инспектор пакетов LoRa ====================

let currentPackets = [];
let packetFilterTimer = null;
let packetDetailPacket = null;

function getPacketFilterParams() {
    const search = document.getElementById('packet-search');
    const direction = document.getElementById('packet-direction');
    const port = document.getElementById('packet-port');
    const node = document.getElementById('packet-node');
    const limit = document.getElementById('packet-limit');
    const params = new URLSearchParams();
    params.set('limit', limit ? limit.value : '100');
    params.set('direction', direction ? direction.value : 'all');
    if (search && search.value.trim()) params.set('search', search.value.trim());
    if (port && port.value) params.set('portnum', port.value);
    if (node && node.value.trim()) params.set('node', node.value.trim());
    return params;
}

async function loadPackets() {
    try {
        const params = getPacketFilterParams();
        const response = await fetch(`/api/packets?${params.toString()}`);
        const data = await response.json();
        currentPackets = data.packets || [];
        renderPacketsTable(currentPackets);
        const countEl = document.getElementById('packet-count');
        if (countEl) {
            countEl.textContent = `Загружено: ${currentPackets.length}`;
        }
    } catch (e) {
        console.error('loadPackets error:', e);
    }
}

function packetDisplayName(rawId) {
    if (!rawId) return '';
    const id = String(rawId);
    if (id === '^all' || id === '!ffffffff' || id === '4294967295' || id.toLowerCase() === 'broadcast') {
        return 'Broadcast';
    }
    if (id.startsWith('#')) return `Канал ${id.slice(1)}`;
    const my = window.myId || (typeof myId !== 'undefined' ? myId : '');
    if (my && id === my) {
        const myName = typeof window.getFullDisplayName === 'function'
            ? window.getFullDisplayName(id) : '';
        if (myName && myName !== id) return myName;
        return id;
    }
    if (!id.startsWith('!')) return id;
    const name = typeof window.getFullDisplayName === 'function'
        ? window.getFullDisplayName(id) : id;
    return name || id;
}

function formatPacketPeer(rawId) {
    if (!rawId) return '<span class="mono">—</span>';
    const id = String(rawId);
    const label = packetDisplayName(id);
    const idHtml = `<div class="mono" style="font-size:10px;color:#6b7280;">${escapeHtml(id)}</div>`;
    if (!label || label === id) return `<div class="mono">${escapeHtml(id)}</div>`;
    return `<div>${escapeHtml(label)}</div>${idHtml}`;
}

function packetPeerText(rawId) {
    if (!rawId) return '—';
    const id = String(rawId);
    const label = packetDisplayName(id);
    if (!label || label === id) return id;
    return `${label} (${id})`;
}

function shortValue(value, max = 16) {
    if (!value) return '';
    const str = String(value);
    return str.length > max ? str.slice(0, max) + '…' : str;
}

function packetSecurityBadges(packet) {
    const badges = [];
    if (packet.signed) {
        badges.push(`<span class="chip" style="background:#064e3b;color:#a7f3d0;" title="XEdDSA-подпись: ${escapeHtmlAttr(shortValue(packet.signature, 32))}">🔏 XEdDSA</span>`);
    }
    if (packet.pki_encrypted) {
        badges.push('<span class="chip" style="background:#1e3a8a;color:#bfdbfe;" title="Пакет зашифрован PKI (X25519)">🔐 PKI</span>');
    }
    if (packet.ack_proof) {
        badges.push(`<span class="chip" style="background:#3b0764;color:#e9d5ff;" title="ACK proof (HMAC): ${escapeHtmlAttr(shortValue(packet.ack_proof, 32))}">🧾 ACK</span>`);
    }
    return badges.join(' ') || '<span class="mono" style="color:#6b7280;">—</span>';
}

function renderPacketsTable(packets) {
    const tbody = document.getElementById('packets-table');
    if (!tbody) return;

    if (!packets.length) {
        tbody.innerHTML = '<tr><td colspan="11" style="text-align:center;padding:30px;color:#6b7280;">📭 Пакеты не найдены</td></tr>';
        return;
    }

    tbody.innerHTML = packets.map(p => {
        const directionIcon = p.direction === 'out' ? '📤' : '📥';
        const time = formatDateTime(p.ts);
        const from = p.from_id || '—';
        const to = p.to_id || '—';
        const packetId = p.packetId !== undefined && p.packetId !== null ? p.packetId : '—';
        const snr = p.snr !== null && p.snr !== undefined ? p.snr : '—';
        const rssi = p.rssi !== null && p.rssi !== undefined ? p.rssi : '—';
        return `
            <tr>
                <td class="mono">${escapeHtml(time)}</td>
                <td>${directionIcon}</td>
                <td>${formatPacketPeer(from)}</td>
                <td>${formatPacketPeer(to)}</td>
                <td><span class="chip">${escapeHtml(p.portnum)}</span></td>
                <td>${packetSecurityBadges(p)}</td>
                <td>${p.hops_away !== null && p.hops_away !== undefined ? p.hops_away : '—'}</td>
                <td>${escapeHtml(String(snr))}</td>
                <td>${escapeHtml(String(rssi))}</td>
                <td class="mono">${escapeHtml(String(packetId))}</td>
                <td><button class="btn-details" onclick="showPacketDetails(${p.id})" title="Детали пакета">📋</button></td>
            </tr>
        `;
    }).join('');
}

function onPacketFilterChange() {
    if (packetFilterTimer) clearTimeout(packetFilterTimer);
    packetFilterTimer = setTimeout(() => loadPackets(), 250);
}

async function refreshPackets() {
    await refreshPacketPorts();
    await loadPackets();
}

async function refreshPacketPorts() {
    const select = document.getElementById('packet-port');
    if (!select) return;
    try {
        const response = await fetch('/api/packets/ports');
        const ports = await response.json();
        const previous = select.value;
        select.innerHTML = '<option value="">Все порты</option>' + ports.map(p =>
            `<option value="${escapeHtmlAttr(p.portnum)}">${escapeHtml(p.portnum)} (${p.count})</option>`
        ).join('');
        if ([...select.options].some(o => o.value === previous)) select.value = previous;
    } catch (e) {
        console.error('refreshPacketPorts error:', e);
    }
}

function hexToAscii(hex) {
    if (!hex) return '';
    let result = '';
    for (let i = 0; i + 1 < hex.length; i += 2) {
        const code = parseInt(hex.slice(i, i + 2), 16);
        result += (code >= 32 && code <= 126) ? String.fromCharCode(code) : '.';
    }
    return result;
}

function formatHex(hex) {
    if (!hex) return '(нет payload)';
    const normalized = hex.replace(/[^0-9a-fA-F]/g, '').toLowerCase();
    const lines = [];
    for (let i = 0; i < normalized.length; i += 16) {
        const chunk = normalized.slice(i, i + 16);
        const bytes = chunk.match(/.{2}/g).join(' ');
        const offset = i.toString(16).padStart(4, '0');
        lines.push(`${offset}  ${bytes}`);
    }
    return lines.join('\n');
}

function packetViews(packet) {
    const decoded = packet.decoded || {};
    const payload = packet.payloadHex || '';
    return {
        'HEX': formatHex(payload),
        'ASCII': hexToAscii(payload),
        'PROTO': decoded.raw || packet.raw || '(нет данных)',
        'JSON': JSON.stringify(decoded, null, 2)
    };
}

function showPacketDetails(packetId) {
    const packet = currentPackets.find(p => p.id === packetId);
    if (!packet) return;
    packetDetailPacket = packet;
    const views = packetViews(packet);
    const keys = Object.keys(views);

    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';

    const container = document.createElement('div');
    container.className = 'modal-container';
    container.style.maxWidth = '760px';

    const header = document.createElement('div');
    header.className = 'modal-header';
    header.innerHTML = `<h3>📦 Пакет #${packet.id} — ${escapeHtml(packet.portnum)}</h3>`;

    const body = document.createElement('div');
    body.className = 'modal-body';

    const meta = document.createElement('div');
    meta.className = 'packet-json';
    meta.style.maxHeight = '130px';
    meta.textContent = [
        `Время:      ${formatDateTime(packet.ts) || '—'}`,
        `От:         ${packetPeerText(packet.from_id)}`,
        `Кому:       ${packetPeerText(packet.to_id)}`,
        `Направление:${packet.direction === 'out' ? ' исходящее' : ' входящее'}`,
        `Хопы:       ${packet.hops_away !== null ? packet.hops_away : '—'}`,
        `SNR / RSSI: ${packet.snr !== null ? packet.snr : '—'} / ${packet.rssi !== null ? packet.rssi : '—'}`,
        `Packet ID:  ${packet.packetId !== null ? packet.packetId : '—'}`,
        `Подпись:    ${packet.signed ? '🔏 XEdDSA ' + shortValue(packet.signature, 28) : 'нет'}`,
        `PKI:        ${packet.pki_encrypted ? '🔐 зашифрован' : 'нет'}`,
        `ACK proof:  ${packet.ack_proof ? '🧾 ' + shortValue(packet.ack_proof, 28) : '—'}`
    ].join('\n');

    const tabs = document.createElement('div');
    tabs.className = 'packet-view-tabs';
    keys.forEach((key, index) => {
        const button = document.createElement('button');
        button.textContent = key;
        if (index === 0) button.classList.add('active');
        button.onclick = () => {
            tabs.querySelectorAll('button').forEach(b => b.classList.remove('active'));
            button.classList.add('active');
            content.textContent = views[key];
        };
        tabs.appendChild(button);
    });

    const content = document.createElement('div');
    content.className = 'packet-json';
    content.textContent = views[keys[0]];

    body.appendChild(meta);
    body.appendChild(tabs);
    body.appendChild(content);

    const footer = document.createElement('div');
    footer.className = 'modal-footer';
    const close = document.createElement('button');
    close.className = 'modal-btn modal-btn-primary';
    close.textContent = 'OK';
    close.onclick = () => overlay.remove();
    footer.appendChild(close);

    overlay.appendChild(container);
    container.appendChild(header);
    container.appendChild(body);
    container.appendChild(footer);
    overlay.onclick = (e) => {
        if (e.target === overlay) overlay.remove();
    };
    document.body.appendChild(overlay);
}

function exportPackets(format) {
    if (!currentPackets.length) return;
    let content, type, filename;
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);

    if (format === 'json') {
        content = JSON.stringify(currentPackets, null, 2);
        type = 'application/json';
        filename = `packets-${stamp}.json`;
    } else {
        const columns = ['id', 'ts', 'direction', 'from_id', 'to_id', 'portnum', 'signed', 'signature', 'ack_proof', 'pki_encrypted', 'hops_away', 'snr', 'rssi', 'packetId', 'payloadHex'];
        const escapeCell = value => {
            const str = value === null || value === undefined ? '' : String(value);
            return `"${str.replace(/"/g, '""')}"`;
        };
        content = columns.join(',') + '\n' + currentPackets.map(p =>
            columns.map(c => escapeCell(p[c])).join(',')
        ).join('\n');
        type = 'text/csv';
        filename = `packets-${stamp}.csv`;
    }

    const blob = new Blob([content], {type});
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', refreshPacketPorts);
} else {
    refreshPacketPorts();
}

window.loadPackets = loadPackets;
window.refreshPackets = refreshPackets;
window.onPacketFilterChange = onPacketFilterChange;
window.showPacketDetails = showPacketDetails;
window.exportPackets = exportPackets;
