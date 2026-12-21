// ==================== Карта найденных нод при сканировании MESH ====================

let discoveryMapResults = [];
let discoveryMapCanvas = null;
let discoveryMapCtx = null;
let discoveryMapTransform = null;
let discoveryMapNodes = [];
let discoveryMapEdges = [];
let discoveryMapPresetFilter = 'all';
let discoveryMapBound = false;
let discoveryMapTiles = new Map();
let discoveryMapTileState = null;

const DISCOVERY_MAP_PADDING = 1.25;
const DISCOVERY_MAP_MIN_SIDE = 0.02 / 360;
const DISCOVERY_MAP_MAX_TILES = 16;

function discoveryMapEl(id) {
    return document.getElementById(id);
}

function discoveryMapWorld(lat, lon) {
    const clamped = Math.max(-85.05112878, Math.min(85.05112878, Number(lat)));
    const sinLat = Math.sin(clamped * Math.PI / 180);
    return {
        x: (Number(lon) + 180) / 360,
        y: 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI),
    };
}

function discoveryMapProject(lat, lon) {
    const t = discoveryMapTransform || { cx: 0.5, cy: 0.5, scale: 1 };
    const p = discoveryMapWorld(lat, lon);
    const w = discoveryMapCanvas ? (discoveryMapCanvas.clientWidth || 800) : 800;
    const h = discoveryMapCanvas ? (discoveryMapCanvas.clientHeight || 360) : 360;
    return {
        x: (p.x - t.cx) * t.scale + w / 2,
        y: (p.y - t.cy) * t.scale + h / 2,
    };
}

function discoveryMapColor(preset) {
    const palette = ['#22c55e', '#3b82f6', '#f59e0b', '#a78bfa', '#f472b6', '#14b8a6', '#ef4444', '#eab308'];
    const text = String(preset || '');
    let hash = 0;
    for (let i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) >>> 0;
    return palette[hash % palette.length];
}

function discoveryMapSetStatus(text) {
    const el = discoveryMapEl('discovery-map-status');
    if (el) el.textContent = text || '';
}

function discoveryMapUpdatePresetOptions() {
    const select = discoveryMapEl('discovery-map-preset');
    if (!select) return;
    const previous = select.value || discoveryMapPresetFilter || 'all';
    const map = new Map();
    for (const result of discoveryMapResults) {
        const key = result.preset;
        if (!key) continue;
        map.set(key, result.preset_label || key);
    }
    select.innerHTML = '<option value="all">Все пресеты</option>' + Array.from(map.entries())
        .map(([key, label]) => `<option value="${String(key).replace(/"/g, '&quot;')}">${String(label).replace(/</g, '&lt;')}</option>`)
        .join('');
    if (previous === 'all' || map.has(previous)) {
        select.value = previous;
    } else {
        select.value = 'all';
    }
    discoveryMapPresetFilter = select.value || 'all';
}

function setDiscoveryMapData(results) {
    discoveryMapResults = Array.isArray(results) ? results : [];
    discoveryMapTransform = null;
    discoveryMapTiles = new Map();
    discoveryMapTileState = null;
    discoveryMapUpdatePresetOptions();
    renderDiscoveryMap();
}

function onDiscoveryMapPresetChange() {
    const select = discoveryMapEl('discovery-map-preset');
    discoveryMapPresetFilter = select ? (select.value || 'all') : 'all';
    renderDiscoveryMap();
}

function discoveryMapCollectData() {
    const nodeMap = new Map();
    const results = discoveryMapResults.filter(r =>
        discoveryMapPresetFilter === 'all' || r.preset === discoveryMapPresetFilter
    );
    for (const result of results) {
        const nodes = Array.isArray(result.nodes) ? result.nodes : [];
        for (const node of nodes) {
            const lat = Number(node.latitude);
            const lon = Number(node.longitude);
            if (!Number.isFinite(lat) || !Number.isFinite(lon) || (lat === 0 && lon === 0)) continue;
            const id = node.node_id || '';
            if (!id) continue;
            const existing = nodeMap.get(id);
            if (existing) {
                if (!existing.presets.includes(result.preset)) existing.presets.push(result.preset);
                if (!existing.source || existing.source === 'neighbor') {
                    if (node.source === 'direct') existing.source = 'direct';
                }
                if (node.long_name) existing.name = node.long_name;
                continue;
            }
            nodeMap.set(id, {
                id,
                name: node.long_name || node.short_name || id,
                lat,
                lon,
                preset: result.preset,
                presetLabel: result.preset_label || result.preset || '',
                presets: [result.preset],
                source: node.source || 'direct',
            });
        }
    }
    const edges = [];
    const seenEdges = new Set();
    for (const result of results) {
        const links = Array.isArray(result.neighbors) ? result.neighbors : [];
        for (const link of links) {
            const a = link.reporter_id;
            const b = link.neighbor_id;
            if (!nodeMap.has(a) || !nodeMap.has(b) || a === b) continue;
            const key = a < b ? `${a}|${b}` : `${b}|${a}`;
            if (seenEdges.has(key)) continue;
            seenEdges.add(key);
            edges.push({ a, b, snr: link.snr });
        }
    }
    return { nodes: Array.from(nodeMap.values()), edges };
}

function fitDiscoveryMap() {
    if (!discoveryMapCanvas) discoveryMapCanvas = discoveryMapEl('discovery-map-canvas');
    if (!discoveryMapCanvas) return;
    discoveryMapCtx = discoveryMapCanvas.getContext('2d');
    const data = discoveryMapCollectData();
    discoveryMapNodes = data.nodes;
    discoveryMapEdges = data.edges;
    const w = discoveryMapCanvas.clientWidth || 800;
    const h = discoveryMapCanvas.clientHeight || 360;
    if (!discoveryMapNodes.length) {
        discoveryMapTransform = { cx: 0.5, cy: 0.5, scale: 1 };
        renderDiscoveryMap();
        return;
    }
    const world = discoveryMapNodes.map(n => discoveryMapWorld(n.lat, n.lon));
    const xs = world.map(p => p.x);
    const ys = world.map(p => p.y);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    const minY = Math.min(...ys), maxY = Math.max(...ys);
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const side = Math.max(Math.max(maxX - minX, maxY - minY) * DISCOVERY_MAP_PADDING, DISCOVERY_MAP_MIN_SIDE);
    const available = Math.max(40, Math.min(w, h) - 80);
    discoveryMapTransform = { cx, cy, scale: available / side };
    renderDiscoveryMap();
}

function discoveryMapBoundsForTiles() {
    if (!discoveryMapNodes.length) return null;
    const world = discoveryMapNodes.map(n => discoveryMapWorld(n.lat, n.lon));
    return {
        minX: Math.min(...world.map(p => p.x)),
        maxX: Math.max(...world.map(p => p.x)),
        minY: Math.min(...world.map(p => p.y)),
        maxY: Math.max(...world.map(p => p.y)),
    };
}

function chooseDiscoveryMapZoom(bounds) {
    for (let z = 17; z >= 0; z--) {
        const n = Math.pow(2, z);
        const minTX = Math.floor(bounds.minX * n);
        const maxTX = Math.floor(bounds.maxX * n);
        const minTY = Math.floor(bounds.minY * n);
        const maxTY = Math.floor(bounds.maxY * n);
        const count = (maxTX - minTX + 1) * (maxTY - minTY + 1);
        if (count <= DISCOVERY_MAP_MAX_TILES) {
            return { z, minX: minTX, maxX: maxTX, minY: minTY, maxY: maxTY, total: count };
        }
    }
    return { z: 0, minX: 0, maxX: 0, minY: 0, maxY: 0, total: 1 };
}

function loadDiscoveryMapTiles() {
    if (!discoveryMapCanvas) discoveryMapCanvas = discoveryMapEl('discovery-map-canvas');
    if (!discoveryMapCanvas) return;
    const data = discoveryMapCollectData();
    discoveryMapNodes = data.nodes;
    discoveryMapEdges = data.edges;
    if (!discoveryMapNodes.length) {
        discoveryMapSetStatus('Нет нод с координатами');
        return;
    }
    if (typeof Image === 'undefined') return;
    const bounds = discoveryMapBoundsForTiles();
    if (!bounds) return;
    const range = chooseDiscoveryMapZoom(bounds);
    discoveryMapTiles = new Map();
    discoveryMapTileState = { z: range.z, minX: range.minX, maxX: range.maxX, minY: range.minY, maxY: range.maxY, loaded: 0, failed: 0, total: range.total };
    discoveryMapSetStatus(`Загрузка карты (${range.total} плиток)…`);
    const n = Math.pow(2, range.z);
    for (let ty = range.minY; ty <= range.maxY; ty++) {
        for (let tx = range.minX; tx <= range.maxX; tx++) {
            const key = `${range.z}/${tx}/${ty}`;
            const img = new Image();
            const entry = { z: range.z, x: tx, y: ty, img, ready: false, error: false };
            discoveryMapTiles.set(key, entry);
            img.onload = () => {
                entry.ready = true;
                discoveryMapTileState.loaded++;
                if (discoveryMapTileState.loaded + discoveryMapTileState.failed >= discoveryMapTileState.total) {
                    discoveryMapSetStatus(`Карта загружена (${discoveryMapTileState.loaded}/${discoveryMapTileState.total})`);
                }
                renderDiscoveryMap();
            };
            img.onerror = () => {
                entry.error = true;
                discoveryMapTileState.failed++;
                if (discoveryMapTileState.loaded + discoveryMapTileState.failed >= discoveryMapTileState.total) {
                    discoveryMapSetStatus(`Карта: загружено ${discoveryMapTileState.loaded}, ошибок ${discoveryMapTileState.failed}`);
                }
            };
            img.src = `/api/map/tile/${range.z}/${tx}/${ty}.png`;
        }
    }
    renderDiscoveryMap();
}

function renderDiscoveryMap() {
    const canvas = discoveryMapEl('discovery-map-canvas');
    if (!canvas) return;
    discoveryMapCanvas = canvas;
    discoveryMapCtx = canvas.getContext('2d');
    if (!discoveryMapCtx) return;
    const data = discoveryMapCollectData();
    discoveryMapNodes = data.nodes;
    discoveryMapEdges = data.edges;
    const empty = discoveryMapEl('discovery-map-empty');
    if (empty) empty.style.display = discoveryMapNodes.length ? 'none' : 'flex';
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 800;
    const h = canvas.clientHeight || 360;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
    }
    const ctx = discoveryMapCtx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0f141c';
    ctx.fillRect(0, 0, w, h);
    if (!discoveryMapTransform && discoveryMapNodes.length) {
        fitDiscoveryMap();
        return;
    }
    if (!discoveryMapTransform) discoveryMapTransform = { cx: 0.5, cy: 0.5, scale: 1 };

    // Слой плиток OSM (если загружен).
    let tilesDrawn = 0;
    const layer = discoveryMapTileState;
    if (layer && discoveryMapTiles.size) {
        const n = Math.pow(2, layer.z);
        const size = (1 / n) * discoveryMapTransform.scale;
        for (const entry of discoveryMapTiles.values()) {
            if (!entry.ready || !entry.img) continue;
            const left = (entry.x / n - discoveryMapTransform.cx) * discoveryMapTransform.scale + w / 2;
            const top = (entry.y / n - discoveryMapTransform.cy) * discoveryMapTransform.scale + h / 2;
            ctx.drawImage(entry.img, left, top, size + 0.5, size + 0.5);
            tilesDrawn++;
        }
    }
    if (!tilesDrawn) {
        ctx.strokeStyle = '#1c2532';
        ctx.lineWidth = 1;
        for (let i = 1; i < 5; i++) {
            ctx.beginPath();
            ctx.moveTo((w / 5) * i, 0);
            ctx.lineTo((w / 5) * i, h);
            ctx.moveTo(0, (h / 5) * i);
            ctx.lineTo(w, (h / 5) * i);
            ctx.stroke();
        }
    }

    const showTopology = discoveryMapEl('discovery-map-topology');
    if (showTopology && showTopology.checked) {
        const nodeById = new Map(discoveryMapNodes.map(n => [n.id, n]));
        ctx.strokeStyle = 'rgba(96, 165, 250, 0.55)';
        ctx.lineWidth = 1.5;
        for (const edge of discoveryMapEdges) {
            const a = nodeById.get(edge.a);
            const b = nodeById.get(edge.b);
            if (!a || !b) continue;
            const pa = discoveryMapProject(a.lat, a.lon);
            const pb = discoveryMapProject(b.lat, b.lon);
            ctx.beginPath();
            ctx.moveTo(pa.x, pa.y);
            ctx.lineTo(pb.x, pb.y);
            ctx.stroke();
        }
    }

    for (const node of discoveryMapNodes) {
        const p = discoveryMapProject(node.lat, node.lon);
        ctx.beginPath();
        ctx.arc(p.x, p.y, node.source === 'neighbor' ? 4 : 5.5, 0, Math.PI * 2);
        ctx.fillStyle = node.source === 'neighbor' ? '#94a3b8' : discoveryMapColor(node.preset);
        ctx.fill();
        ctx.strokeStyle = '#0b1018';
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.font = '11px sans-serif';
        ctx.fillStyle = '#e2e8f0';
        ctx.fillText(String(node.name || node.id).slice(0, 24), p.x + 8, p.y + 4);
    }
}

function initDiscoveryMap() {
    const canvas = discoveryMapEl('discovery-map-canvas');
    if (!canvas) return;
    discoveryMapCanvas = canvas;
    discoveryMapCtx = canvas.getContext('2d');
    if (!discoveryMapBound) {
        discoveryMapBound = true;
        canvas.addEventListener('dblclick', fitDiscoveryMap);
        window.addEventListener('resize', () => {
            if (discoveryMapNodes.length) renderDiscoveryMap();
        });
    }
}

window.setDiscoveryMapData = setDiscoveryMapData;
window.renderDiscoveryMap = renderDiscoveryMap;
window.fitDiscoveryMap = fitDiscoveryMap;
window.loadDiscoveryMapTiles = loadDiscoveryMapTiles;
window.onDiscoveryMapPresetChange = onDiscoveryMapPresetChange;
window.initDiscoveryMap = initDiscoveryMap;
