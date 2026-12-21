// ==================== Карта узлов на canvas ====================
// Без внешних JS-библиотек: проекция Web Mercator (как у OSM-плиток),
// зум/пан и загрузка квадрата карты по координатам узлов.
const MAP_MIN_SQUARE_SIDE = 0.02 / 360; // минимум ~0.02° по долготе для одного/близких узлов
const MAP_SQUARE_PADDING = 1.2;         // запас 20% вокруг крайних узлов
const MAP_MAX_TILES = 25;               // максимум плиток в загружаемом квадрате
const MAP_MAX_ZOOM = 17;

let mapCanvas = null;
let mapCtx = null;
let mapTransform = null;   // {cx, cy, scale} в мировых координатах Web Mercator
let mapSquareBounds = null; // {cx, cy, side} — квадрат по координатам узлов
let mapZoom = 1;
let mapPanX = 0;
let mapPanY = 0;
let mapDrag = null;
let mapNodes = [];
let mapBound = false;

const mapTiles = new Map(); // "z/x/y" -> {z, x, y, img, ready, error}
let mapTileState = {
    z: 0, minX: 0, maxX: 0, minY: 0, maxY: 0,
    total: 0, loaded: 0, failed: 0, loading: false
};

function mapIsOnline(node) {
    if (typeof window.isOnline === 'function') {
        try { return window.isOnline(node.lastSeen); } catch (e) { /* ignore */ }
    }
    if (!node.lastSeen) return false;
    const ts = new Date(node.lastSeen).getTime();
    return Number.isFinite(ts) && (Date.now() - ts) < 3600 * 1000;
}

function latLonToWorld(lat, lon) {
    const clampedLat = Math.max(-85.05112878, Math.min(85.05112878, lat));
    const sinLat = Math.sin(clampedLat * Math.PI / 180);
    return {
        x: (lon + 180) / 360,
        y: 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)
    };
}

function mapProject(lat, lon) {
    const t = mapTransform || { cx: 0.5, cy: 0.5, scale: 1 };
    const p = latLonToWorld(lat, lon);
    const w = mapCanvas ? (mapCanvas.clientWidth || 800) : 800;
    const h = mapCanvas ? (mapCanvas.clientHeight || 400) : 400;
    const scale = t.scale * mapZoom;
    return {
        x: (p.x - t.cx) * scale + w / 2 + mapPanX,
        y: (p.y - t.cy) * scale + h / 2 + mapPanY
    };
}

function mapCollectNodes() {
    const src = (typeof allNodes !== 'undefined' && allNodes) ? allNodes : (window.allNodes || []);
    return src.filter(n => Number.isFinite(n.latitude) && Number.isFinite(n.longitude)
        && !(n.latitude === 0 && n.longitude === 0));
}

function computeNodeMapSquare(nodes) {
    if (!nodes || !nodes.length) return null;
    const world = nodes.map(n => latLonToWorld(n.latitude, n.longitude));
    const xs = world.map(p => p.x);
    const ys = world.map(p => p.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const span = Math.max(maxX - minX, maxY - minY);
    const side = Math.max(span * MAP_SQUARE_PADDING, MAP_MIN_SQUARE_SIDE);
    return { cx, cy, side };
}

function fitMap() {
    if (!mapCanvas) return;
    const nodes = mapNodes;
    const w = mapCanvas.clientWidth || 800;
    const h = mapCanvas.clientHeight || 400;
    if (!nodes.length) {
        mapTransform = { cx: 0.5, cy: 0.5, scale: 1 };
        mapSquareBounds = null;
        mapZoom = 1;
        mapPanX = 0;
        mapPanY = 0;
        drawMap();
        return;
    }
    const square = computeNodeMapSquare(nodes);
    mapSquareBounds = square;
    const pad = 40;
    const available = Math.max(40, Math.min(w, h) - pad * 2);
    mapTransform = {
        cx: square.cx,
        cy: square.cy,
        scale: available / square.side
    };
    mapZoom = 1;
    mapPanX = 0;
    mapPanY = 0;
    drawMap();
}

function mapNodeLabel(node) {
    const longName = (node.longName || '').trim();
    const shortName = (node.shortName || '').trim();
    if (longName && shortName && longName !== shortName) {
        return `${longName} (${shortName})`;
    }
    return longName || shortName || node.id || '';
}

function mapNodeColor(node) {
    if (window.myId && node.id === window.myId) return '#22d3ee';
    if (node.favorite) return '#fbbf24';
    if (mapIsOnline(node)) return '#22c55e';
    return '#64748b';
}

function drawMapTileLayer(ctx, w, h) {
    const layer = mapTileState;
    const t = mapTransform;
    if (!layer || !layer.z || !t) return false;
    const n = Math.pow(2, layer.z);
    const scale = t.scale * mapZoom;
    const size = (1 / n) * scale;
    let drawn = 0;
    for (const entry of mapTiles.values()) {
        if (entry.z !== layer.z || !entry.ready || !entry.img) continue;
        if (entry.x < layer.minX || entry.x > layer.maxX
            || entry.y < layer.minY || entry.y > layer.maxY) continue;
        const left = (entry.x / n - t.cx) * scale + w / 2 + mapPanX;
        const top = (entry.y / n - t.cy) * scale + h / 2 + mapPanY;
        if (left > w || top > h || left + size < 0 || top + size < 0) continue;
        ctx.drawImage(entry.img, left, top, size + 0.5, size + 0.5);
        drawn++;
    }
    return drawn > 0;
}

function drawMap() {
    if (!mapCanvas || !mapCtx) return;
    const dpr = window.devicePixelRatio || 1;
    const w = mapCanvas.clientWidth;
    const h = mapCanvas.clientHeight;
    if (w === 0 || h === 0) return;
    if (mapCanvas.width !== Math.round(w * dpr) || mapCanvas.height !== Math.round(h * dpr)) {
        mapCanvas.width = Math.round(w * dpr);
        mapCanvas.height = Math.round(h * dpr);
    }
    const ctx = mapCtx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0f141c';
    ctx.fillRect(0, 0, w, h);

    const tilesDrawn = drawMapTileLayer(ctx, w, h);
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

    if (!mapNodes.length) {
        const empty = document.getElementById('map-empty');
        if (empty) empty.style.display = 'flex';
        return;
    }
    const empty = document.getElementById('map-empty');
    if (empty) empty.style.display = 'none';
    const showLabels = document.getElementById('map-show-labels');
    const withLabels = !showLabels || showLabels.checked;

    for (const node of mapNodes) {
        const p = mapProject(node.latitude, node.longitude);
        if (p.x < -50 || p.y < -50 || p.x > w + 50 || p.y > h + 50) continue;
        const isMe = window.myId && node.id === window.myId;
        ctx.beginPath();
        ctx.arc(p.x, p.y, isMe ? 6 : 4.5, 0, Math.PI * 2);
        ctx.fillStyle = mapNodeColor(node);
        ctx.fill();
        ctx.strokeStyle = '#0f141c';
        ctx.lineWidth = 1.5;
        ctx.stroke();
        if (withLabels) {
            const label = mapNodeLabel(node);
            ctx.font = '11px system-ui, sans-serif';
            // Тёмная обводка, чтобы подписи читались поверх карты.
            ctx.lineWidth = 3;
            ctx.strokeStyle = 'rgba(7, 11, 18, 0.85)';
            ctx.strokeText(label, p.x + 8, p.y + 4);
            ctx.fillStyle = '#e2e8f0';
            ctx.fillText(label, p.x + 8, p.y + 4);
        }
    }

    const legend = 'зелёный — онлайн · серый — офлайн · жёлтый — избранное · голубой — вы';
    ctx.font = '11px system-ui, sans-serif';
    const legendWidth = ctx.measureText(legend).width;
    ctx.fillStyle = 'rgba(7, 11, 18, 0.72)';
    ctx.fillRect(6, h - 25, legendWidth + 12, 19);
    ctx.fillStyle = '#94a3b8';
    ctx.fillText(legend, 12, h - 11);
    if (tilesDrawn) {
        const attribution = '© OpenStreetMap contributors';
        ctx.font = '10px system-ui, sans-serif';
        const attrWidth = ctx.measureText(attribution).width;
        ctx.fillStyle = 'rgba(7, 11, 18, 0.72)';
        ctx.fillRect(w - attrWidth - 12, h - 20, attrWidth + 8, 15);
        ctx.fillStyle = '#cbd5e1';
        ctx.fillText(attribution, w - attrWidth - 8, h - 9);
    }
}

function setMapStatus(text, color) {
    const el = document.getElementById('map-status');
    if (!el) return;
    el.textContent = text || '';
    if (color) el.style.color = color;
}

function mapTileRangeForBounds(bounds, z) {
    const n = Math.pow(2, z);
    const minX = Math.max(0, Math.floor(bounds.minX * n));
    const maxX = Math.min(n - 1, Math.floor((bounds.maxX - 1e-12) * n));
    const minY = Math.max(0, Math.floor(bounds.minY * n));
    const maxY = Math.min(n - 1, Math.floor((bounds.maxY - 1e-12) * n));
    return { minX, maxX, minY, maxY, cols: maxX - minX + 1, rows: maxY - minY + 1 };
}

function chooseMapTileLayer(bounds, maxTiles = MAP_MAX_TILES) {
    let z = MAP_MAX_ZOOM;
    let range = null;
    for (; z >= 1; z--) {
        range = mapTileRangeForBounds(bounds, z);
        if (range.cols <= 0 || range.rows <= 0) continue;
        if (range.cols * range.rows <= maxTiles) break;
    }
    if (z < 1) {
        z = 1;
        range = mapTileRangeForBounds(bounds, z);
    }
    return { z, ...range, count: range.cols * range.rows };
}

function loadMapTileImage(z, x, y) {
    const key = `${z}/${x}/${y}`;
    const existing = mapTiles.get(key);
    if (existing && existing.ready && existing.img) {
        return Promise.resolve(existing);
    }
    const entry = existing || { z, x, y, img: null, ready: false, error: false };
    mapTiles.set(key, entry);
    return new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => {
            entry.img = img;
            entry.ready = true;
            entry.error = false;
            drawMap();
            resolve(entry);
        };
        img.onerror = () => {
            entry.ready = false;
            entry.error = true;
            reject(new Error(`tile ${key}`));
        };
        img.src = `/api/map/tile/${z}/${x}/${y}.png`;
    });
}

async function loadMapTiles() {
    if (!mapCanvas || mapTileState.loading) return;
    mapNodes = mapCollectNodes();
    if (!mapNodes.length) {
        setMapStatus('Нет узлов с координатами', '#f87171');
        return;
    }
    fitMap();
    if (!mapSquareBounds) return;
    const half = mapSquareBounds.side / 2;
    const bounds = {
        minX: mapSquareBounds.cx - half,
        maxX: mapSquareBounds.cx + half,
        minY: mapSquareBounds.cy - half,
        maxY: mapSquareBounds.cy + half
    };
    const layer = chooseMapTileLayer(bounds);
    mapTileState = {
        z: layer.z,
        minX: layer.minX,
        maxX: layer.maxX,
        minY: layer.minY,
        maxY: layer.maxY,
        total: layer.count,
        loaded: 0,
        failed: 0,
        loading: true
    };
    const btn = document.getElementById('map-load-btn');
    if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ Загрузка карты…';
    }
    setMapStatus(`Загрузка карты: квадрат ${layer.cols}×${layer.rows}, z${layer.z}…`, '#fbbf24');
    drawMap();

    const tasks = [];
    for (let x = layer.minX; x <= layer.maxX; x++) {
        for (let y = layer.minY; y <= layer.maxY; y++) {
            const task = loadMapTileImage(layer.z, x, y)
                .then(() => {
                    mapTileState.loaded++;
                })
                .catch(() => {
                    mapTileState.failed++;
                })
                .finally(() => {
                    if (mapTileState.loading) {
                        setMapStatus(
                            `Загрузка карты: ${mapTileState.loaded + mapTileState.failed}/${mapTileState.total}…`,
                            '#fbbf24'
                        );
                    }
                });
            tasks.push(task);
        }
    }
    await Promise.all(tasks);
    mapTileState.loading = false;
    if (btn) {
        btn.disabled = false;
        btn.textContent = '🗺️ Загрузить карту';
    }
    if (mapTileState.failed === 0) {
        setMapStatus(`✅ Карта загружена: ${mapTileState.total} плиток (z${layer.z})`, '#4ade80');
    } else if (mapTileState.loaded > 0) {
        setMapStatus(`⚠️ Загружено ${mapTileState.loaded} из ${mapTileState.total} плиток`, '#fbbf24');
    } else {
        setMapStatus('❌ Не удалось загрузить карту', '#f87171');
    }
    drawMap();
}

function renderMap() {
    mapCanvas = document.getElementById('map-canvas');
    if (!mapCanvas) return;
    mapCtx = mapCanvas.getContext('2d');
    mapNodes = mapCollectNodes();
    if (!mapBound) {
        mapBound = true;
        mapCanvas.addEventListener('wheel', onMapWheel, { passive: false });
        mapCanvas.addEventListener('mousedown', onMapDown);
        window.addEventListener('mousemove', onMapMove);
        window.addEventListener('mouseup', onMapUp);
        mapCanvas.addEventListener('mousemove', onMapHover);
        mapCanvas.addEventListener('mouseleave', () => {
            const tip = document.getElementById('map-tooltip');
            if (tip) tip.style.display = 'none';
        });
        mapCanvas.addEventListener('click', onMapClick);
        mapCanvas.addEventListener('dblclick', fitMap);
        window.addEventListener('resize', fitMap);
    }
    fitMap();
}

function onMapWheel(e) {
    e.preventDefault();
    const rect = mapCanvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const w = mapCanvas.clientWidth;
    const h = mapCanvas.clientHeight;
    const factor = e.deltaY < 0 ? 1.2 : 1 / 1.2;
    const newZoom = Math.min(40, Math.max(0.2, mapZoom * factor));
    if (newZoom === mapZoom) return;
    const cx = w / 2 + mapPanX;
    const cy = h / 2 + mapPanY;
    mapPanX = sx - w / 2 - (sx - cx) * (newZoom / mapZoom);
    mapPanY = sy - h / 2 - (sy - cy) * (newZoom / mapZoom);
    mapZoom = newZoom;
    drawMap();
}

function onMapDown(e) {
    mapDrag = { x: e.clientX, y: e.clientY, panX: mapPanX, panY: mapPanY, moved: false };
    mapCanvas.style.cursor = 'grabbing';
}

function onMapMove(e) {
    if (!mapDrag) return;
    const dx = e.clientX - mapDrag.x;
    const dy = e.clientY - mapDrag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) mapDrag.moved = true;
    mapPanX = mapDrag.panX + dx;
    mapPanY = mapDrag.panY + dy;
    drawMap();
}

function onMapUp() {
    if (!mapDrag) return;
    mapDrag = null;
    if (mapCanvas) mapCanvas.style.cursor = 'crosshair';
}

function mapNearest(clientX, clientY) {
    const rect = mapCanvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    let best = null;
    let bestDist = 10;
    for (const node of mapNodes) {
        const p = mapProject(node.latitude, node.longitude);
        const d = Math.hypot(p.x - x, p.y - y);
        if (d < bestDist) {
            bestDist = d;
            best = node;
        }
    }
    return best;
}

function onMapHover(e) {
    const tip = document.getElementById('map-tooltip');
    if (!tip) return;
    const node = mapNearest(e.clientX, e.clientY);
    if (!node) {
        tip.style.display = 'none';
        return;
    }
    const rect = mapCanvas.getBoundingClientRect();
    tip.textContent = `${mapNodeLabel(node)} ${node.latitude.toFixed(5)}, ${node.longitude.toFixed(5)}`;
    tip.style.left = (e.clientX - rect.left + 12) + 'px';
    tip.style.top = (e.clientY - rect.top + 12) + 'px';
    tip.style.display = 'block';
}

function onMapClick(e) {
    if (mapDrag && mapDrag.moved) return;
    const node = mapNearest(e.clientX, e.clientY);
    if (node && typeof window.showNodeDetails === 'function') {
        window.showNodeDetails(node.id);
    }
}

window.renderMap = renderMap;
window.fitMap = fitMap;
window.loadMapTiles = loadMapTiles;
window.computeNodeMapSquare = computeNodeMapSquare;

setInterval(() => {
    const panel = document.getElementById('panel-map');
    if (panel && panel.classList.contains('active')) {
        mapNodes = mapCollectNodes();
        if (mapTransform) drawMap();
    }
}, 5000);
