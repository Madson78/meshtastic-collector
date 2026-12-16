// ==================== ЗЕРКАЛО ЭКРАНА НОДЫ ====================
// Показывает кадры DisplayFrame, которые приходят с локальной ноды
// (AdminMessage.get_display_frame_request / set_display_mirror).

const displayMirrorState = {
    width: 0,
    height: 0,
    format: '',
    pixels: null,
    rect: null,
    data: null,
    mirroring: false,
    updated: '',
    supported: false,
};

function displayMirrorEl(id) {
    return document.getElementById(id);
}

async function readDisplayJson(response) {
    const text = await response.text();
    if (!text) {
        throw new Error(`Пустой ответ сервера (HTTP ${response.status})`);
    }
    try {
        return JSON.parse(text);
    } catch (e) {
        throw new Error(`Некорректный JSON от сервера (HTTP ${response.status})`);
    }
}

function setDisplayMirrorStatus(text, color) {
    const el = displayMirrorEl('display-mirror-status');
    if (!el) return;
    el.textContent = text;
    el.style.color = color || '#9ca3af';
}

function updateDisplayMirrorButton() {
    const btn = displayMirrorEl('display-mirror-toggle');
    if (btn) {
        if (displayMirrorState.mirroring) {
            btn.textContent = '⏹ Остановить зеркало';
            btn.classList.remove('btn-primary');
            btn.classList.add('btn-secondary');
        } else {
            btn.textContent = '📺 Показать экран';
            btn.classList.remove('btn-secondary');
            btn.classList.add('btn-primary');
        }
    }
    const nextBtn = displayMirrorEl('display-mirror-next-screen');
    if (nextBtn) {
        nextBtn.disabled = !displayMirrorState.mirroring;
        nextBtn.title = displayMirrorState.mirroring
            ? 'Переключить экран на устройстве'
            : 'Доступно только при включённом зеркале';
    }
}

function clearDisplayMirrorCanvas() {
    const canvas = displayMirrorEl('display-mirror-canvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
}

function showDisplayMirrorCanvas(show) {
    const canvas = displayMirrorEl('display-mirror-canvas');
    const placeholder = displayMirrorEl('display-mirror-placeholder');
    if (canvas) canvas.style.display = show ? 'block' : 'none';
    if (placeholder) placeholder.style.display = show ? 'none' : 'block';
}

function ensureDisplayCanvasSize(width, height) {
    const canvas = displayMirrorEl('display-mirror-canvas');
    if (!canvas) return null;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    const maxW = 480;
    const maxH = 360;
    let scale = Math.min(3, maxW / width, maxH / height);
    if (scale >= 1) scale = Math.floor(scale);
    if (scale < 1) scale = Math.min(maxW / width, maxH / height);
    canvas.style.width = Math.max(1, Math.round(width * scale)) + 'px';
    canvas.style.height = Math.max(1, Math.round(height * scale)) + 'px';
    return canvas;
}

function renderMonoDisplayFrame(payload) {
    const canvas = ensureDisplayCanvasSize(payload.width, payload.height);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    let bytes;
    try {
        const raw = atob(payload.pixels || '');
        bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    } catch (e) {
        console.error('Display mirror: bad mono frame', e);
        return;
    }
    const w = payload.width;
    const h = payload.height;
    const img = ctx.createImageData(w, h);
    for (let y = 0; y < h; y++) {
        const pageBase = (y >> 3) * w;
        for (let x = 0; x < w; x++) {
            const on = bytes[pageBase + x] & (1 << (y & 7));
            const p = (y * w + x) * 4;
            if (on) {
                img.data[p] = 139;     // R
                img.data[p + 1] = 233; // G
                img.data[p + 2] = 253; // B
            } else {
                img.data[p] = 7;
                img.data[p + 1] = 11;
                img.data[p + 2] = 18;
            }
            img.data[p + 3] = 255;
        }
    }
    ctx.putImageData(img, 0, 0);
    showDisplayMirrorCanvas(true);
}

function renderColorDisplayFrame(payload) {
    const canvas = ensureDisplayCanvasSize(payload.width, payload.height);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const rect = payload.rect || [0, 0, payload.width, payload.height];
    const rx = rect[0], ry = rect[1], rw = rect[2], rh = rect[3];
    if (rw <= 0 || rh <= 0) return;
    let bytes;
    try {
        const raw = atob(payload.data || '');
        bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    } catch (e) {
        console.error('Display mirror: bad RGB565 frame', e);
        return;
    }
    const img = ctx.createImageData(rw, rh);
    let i = 0;
    for (let y = 0; y < rh; y++) {
        for (let x = 0; x < rw; x++) {
            if (i + 1 >= bytes.length) break;
            const value = bytes[i] | (bytes[i + 1] << 8);
            i += 2;
            const r = (value >> 11) & 0x1f;
            const g = (value >> 5) & 0x3f;
            const b = value & 0x1f;
            const p = (y * rw + x) * 4;
            img.data[p] = Math.round((r * 255) / 31);
            img.data[p + 1] = Math.round((g * 255) / 63);
            img.data[p + 2] = Math.round((b * 255) / 31);
            img.data[p + 3] = 255;
        }
    }
    ctx.putImageData(img, rx, ry);
    showDisplayMirrorCanvas(true);
}

function renderDisplayFrame(payload) {
    if (!payload || !payload.width || !payload.height) return;
    displayMirrorState.width = payload.width;
    displayMirrorState.height = payload.height;
    displayMirrorState.format = payload.format || '';
    displayMirrorState.updated = payload.updated || '';
    displayMirrorState.rect = payload.rect || null;
    displayMirrorState.pixels = payload.pixels || null;
    displayMirrorState.data = payload.data || null;
    if (payload.format === 'RGB565') {
        renderColorDisplayFrame(payload);
    } else {
        renderMonoDisplayFrame(payload);
    }
    const size = `${payload.width}×${payload.height}`;
    const time = payload.updated && typeof formatDateTime === 'function'
        ? formatDateTime(payload.updated)
        : '';
    setDisplayMirrorStatus(`🖥 ${size}${time ? ' • ' + time : ''}`, '#4ade80');
}

function handleDisplayFrame(payload) {
    if (!payload) return;
    // Кадр мог прийти, пока вкладка «Моя нода» ещё не отрисована.
    displayMirrorState.supported = true;
    renderDisplayFrame(payload);
    if (displayMirrorState.mirroring) updateDisplayMirrorButton();
}

async function loadDisplayMirrorState() {
    if (!displayMirrorEl('display-mirror-canvas')) return;
    try {
        const response = await fetch('/api/display/state', { cache: 'no-store' });
        const data = await readDisplayJson(response);
        if (!data || data.ok === false) {
            setDisplayMirrorStatus(data && data.error ? `❌ ${data.error}` : '❌ Недоступно', '#f87171');
            return;
        }
        displayMirrorState.mirroring = !!data.mirroring;
        displayMirrorState.supported = !!data.supported;
        updateDisplayMirrorButton();
        if (data.frame) {
            renderDisplayFrame(data.frame);
        } else {
            // После перезапуска коллектора старый кадр в браузере больше не актуален.
            displayMirrorState.pixels = null;
            displayMirrorState.data = null;
            displayMirrorState.updated = '';
            displayMirrorState.rect = null;
            showDisplayMirrorCanvas(false);
            setDisplayMirrorStatus(
                displayMirrorState.mirroring ? '⏳ Ожидание кадра…' : 'Зеркало выключено',
                '#9ca3af'
            );
        }
    } catch (e) {
        console.error('Display mirror state error:', e);
        setDisplayMirrorStatus('❌ Не удалось получить состояние', '#f87171');
    }
}

async function refreshDisplayFrame() {
    if (!displayMirrorEl('display-mirror-canvas')) return;
    setDisplayMirrorStatus('⏳ Запрос кадра…', '#fbbf24');
    try {
        const response = await fetch('/api/display/request', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: '{}'
        });
        const data = await readDisplayJson(response);
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        // Даже если WebSocket временно недоступен, заберём кадр через HTTP.
        setTimeout(() => {
            if (typeof loadDisplayMirrorState === 'function') loadDisplayMirrorState();
        }, 1200);
        setTimeout(() => {
            if (typeof loadDisplayMirrorState === 'function') loadDisplayMirrorState();
        }, 3500);
    } catch (e) {
        console.error('Display mirror request error:', e);
        setDisplayMirrorStatus(`❌ ${e.message}`, '#f87171');
    }
}

async function toggleDisplayMirror() {
    const btn = displayMirrorEl('display-mirror-toggle');
    if (!btn) return;
    const target = !displayMirrorState.mirroring;
    btn.disabled = true;
    setDisplayMirrorStatus(target ? '⏳ Включение…' : '⏳ Остановка…', '#fbbf24');
    try {
        const response = await fetch('/api/display/mirror', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: target })
        });
        const data = await readDisplayJson(response);
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        displayMirrorState.mirroring = !!data.enabled;
        updateDisplayMirrorButton();
        if (displayMirrorState.mirroring) {
            showDisplayMirrorCanvas(!!displayMirrorState.pixels || !!displayMirrorState.data);
            setDisplayMirrorStatus('⏳ Ожидание кадра…', '#fbbf24');
            if (!displayMirrorState.pixels && !displayMirrorState.data) {
                refreshDisplayFrame();
            }
        } else {
            setDisplayMirrorStatus('Зеркало выключено', '#9ca3af');
        }
    } catch (e) {
        console.error('Display mirror toggle error:', e);
        setDisplayMirrorStatus(`❌ ${e.message}`, '#f87171');
        if (typeof showToast === 'function') showToast(`Зеркало экрана: ${e.message}`, 'error');
    } finally {
        btn.disabled = false;
        updateDisplayMirrorButton();
    }
}

async function displayNextScreen() {
    const btn = displayMirrorEl('display-mirror-next-screen');
    if (!btn) return;
    if (!displayMirrorState.mirroring) {
        setDisplayMirrorStatus('Сначала включите «Показать экран»', '#fbbf24');
        return;
    }
    btn.disabled = true;
    setDisplayMirrorStatus('⏳ Переключение экрана…', '#fbbf24');
    try {
        const response = await fetch('/api/display/input', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: JSON.stringify({ event_code: 20 })
        });
        const data = await readDisplayJson(response);
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        setDisplayMirrorStatus('⏳ Экран переключается…', '#fbbf24');
        setTimeout(() => {
            if (typeof loadDisplayMirrorState === 'function') loadDisplayMirrorState();
        }, 1200);
        setTimeout(() => {
            if (typeof loadDisplayMirrorState === 'function') loadDisplayMirrorState();
        }, 3000);
    } catch (e) {
        console.error('Display next screen error:', e);
        setDisplayMirrorStatus(`❌ ${e.message}`, '#f87171');
        if (typeof showToast === 'function') showToast(`Переключение экрана: ${e.message}`, 'error');
    } finally {
        btn.disabled = !displayMirrorState.mirroring;
    }
}

window.displayMirrorState = displayMirrorState;
window.loadDisplayMirrorState = loadDisplayMirrorState;
window.refreshDisplayFrame = refreshDisplayFrame;
window.toggleDisplayMirror = toggleDisplayMirror;
window.displayNextScreen = displayNextScreen;
window.handleDisplayFrame = handleDisplayFrame;
