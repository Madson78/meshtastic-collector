// ==================== КОНФИГУРАЦИЯ И КАНАЛЫ (config-ui.js) ====================
// Модуль для работы с конфигурацией устройства и каналами
// Версия 2.2 - исправлено отображение ID ноды (используется config.my_id из API)

// ==================== КОНФИГУРАЦИЯ МОЕЙ НОДЫ ====================
async function loadMyConfig() {
    try {
        const r = await fetch('/api/myconfig');
        const config = await r.json();
        const container = document.getElementById('config-container');
        
        if (config.error) {
            const errText = config.error === 'radio not ready'
                ? 'Нода не подключена или переподключается'
                : config.error;
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${escapeHtml(errText)}</div>`;
            return;
        }
        
        let loraConfig = {};
        try {
            const loraR = await fetch('/api/lora_config');
            loraConfig = await loraR.json();
            if (loraConfig.error) loraConfig = {};
        } catch(e) {
            console.error('LoRa config error:', e);
        }
        
        let deviceConfig = null;
        try {
            const devR = await fetch('/api/device_config');
            const devData = await devR.json();
            if (devData && !devData.error && !devData.detail) deviceConfig = devData;
        } catch(e) {
            console.error('Device config error:', e);
        }
        
        let html = '';
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📺 ЭКРАН НОДЫ</div>
                <div class="display-mirror-body">
                    <div class="display-mirror-toolbar">
                        <button class="btn-primary" id="display-mirror-toggle" onclick="toggleDisplayMirror()">📺 Показать экран</button>
                        <button class="btn-secondary" id="display-mirror-next-screen" onclick="displayNextScreen()" disabled title="Доступно только при включённом зеркале">⏭ След. экран</button>
                        <button class="btn-secondary" onclick="refreshDisplayFrame()">🔄 Обновить</button>
                        <span class="display-mirror-status" id="display-mirror-status">Проверка…</span>
                    </div>
                    <div class="display-mirror-wrap" id="display-mirror-wrap">
                        <canvas id="display-mirror-canvas" width="128" height="64" style="display:none;"></canvas>
                        <div class="display-mirror-placeholder" id="display-mirror-placeholder">Нажмите «Показать экран», чтобы увидеть экран ноды</div>
                    </div>
                    <div class="display-mirror-hint">Кадры идут напрямую с ноды по admin-каналу. Экран обновляется, когда меняется картинка на устройстве.</div>
                </div>
            </div>
        `;

        html += renderDeviceConfigSection(config, deviceConfig);

        const lat = config.location?.latitude;
        const lon = config.location?.longitude;
        const locationStr = (lat && lon) ? `${lat.toFixed(5)}°, ${lon.toFixed(5)}°` : '—';
        html += `
            <div class="config-section">
                <div class="config-section-title">📍 МЕСТОПОЛОЖЕНИЕ</div>
                <table class="config-table">
                    <tr><td class="config-label">Координаты:</td><td class="config-value">${escapeHtml(locationStr)}</td></tr>
                    <tr><td class="config-label">Высота:</td><td class="config-value">${hasNodeValue(config.location?.altitude) ? config.location.altitude + ' м' : '—'}</td></tr>
                </table>
            </div>
        `;
        
        let batteryHtml = '—';
        if (config.power?.battery_level !== null && config.power?.battery_level !== undefined) {
            const level = Math.min(100, Math.max(0, config.power.battery_level));
            let color = '#4ade80';
            if (level < 20) color = '#f87171';
            else if (level < 50) color = '#fbbf24';
            batteryHtml = `
                <div style="display:flex;align-items:center;gap:8px;">
                    <span>${level}%</span>
                    <div class="battery-level"><div class="battery-level-fill" style="width:${level}%;background:${color}"></div></div>
                </div>
            `;
        } else if (config.power?.voltage) {
            batteryHtml = `${config.power.voltage.toFixed(2)}V`;
        }
        
        html += `
            <div class="config-section">
                <div class="config-section-title">🔋 ПИТАНИЕ</div>
                <table class="config-table">
                    <tr><td class="config-label">Батарея:</td><td class="config-value">${batteryHtml}</td></tr>
                    <tr><td class="config-label">Напряжение:</td><td class="config-value">${config.power?.voltage ? config.power.voltage.toFixed(2) + 'V' : '—'}</td></tr>
                </table>
            </div>
        `;
        
        if (loraConfig && !loraConfig.error && Object.keys(loraConfig).length > 0) {
            html += renderLoraConfigSection(loraConfig);
        } else {
            html += `
                <div class="config-section">
                    <div class="config-section-title">📡 LORA НАСТРОЙКИ</div>
                    <div style="padding:16px;color:#6b7280;">Настройки LoRa недоступны</div>
                </div>
            `;
        }
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📊 СТАТИСТИКА</div>
                <table class="config-table">
                    <tr><td class="config-label">Последнее обновление:<\/td><td class="config-value">${formatDateTime(new Date())}<\/td>
                 <\/tr>
             <\/table>
            <\/div>
        `;
        
        container.innerHTML = html;
        window.currentMyConfig = config;
        window.currentDeviceConfig = deviceConfig;
        deviceEditingField = null;
        window.currentLoraConfig = (loraConfig && !loraConfig.error) ? loraConfig : null;
        loraEditingField = null;
        if (typeof loadDisplayMirrorState === 'function') {
            loadDisplayMirrorState();
        }
        
    } catch(e) {
        console.error('loadMyConfig error:', e);
        document.getElementById('config-container').innerHTML = '<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка загрузки конфигурации</div>';
    }
}

// ==================== УСТРОЙСТВО (РЕДАКТИРОВАНИЕ) ====================
let deviceEditingField = null;

function getDeviceFieldMeta(field) {
    const dev = window.currentDeviceConfig || {};
    const fields = (dev._meta && Array.isArray(dev._meta.fields)) ? dev._meta.fields : [];
    return fields.find(f => f.name === field) || null;
}

function getDeviceRoleName(roleValue, devConfig) {
    if (devConfig && devConfig.role_name) return devConfig.role_name;
    const meta = getDeviceFieldMeta('role');
    if (meta && Array.isArray(meta.options)) {
        const match = meta.options.find(o => Number(o.value) === Number(roleValue));
        if (match) return match.name;
    }
    return String(roleValue !== undefined && roleValue !== null ? roleValue : 'CLIENT');
}

function buildDeviceInput(field, meta, config, devConfig) {
    const inputId = `device-input-${field}`;
    const dev = devConfig || {};
    if (field === 'role') {
        const currentRole = dev.role !== undefined ? dev.role : 0;
        const options = (meta.options || []).map(o => {
            const selected = Number(o.value) === Number(currentRole) ? 'selected' : '';
            const suffix = o.deprecated ? ' (устаревшая)' : '';
            const title = o.description || o.deprecation_note || '';
            return `<option value="${Number(o.value)}" ${selected} title="${escapeHtmlAttr(title)}">${escapeHtml(o.name + suffix)}</option>`;
        }).join('');
        const hint = 'Официальные роли Meshtastic. ROUTER/ROUTER_LATE/CLIENT_BASE — для стационарных нод; ROUTER_CLIENT и REPEATER устарели.';
        return `<select id="${inputId}" class="lora-input">${options}</select>
            <div class="lora-input-hint">${escapeHtml(hint)}</div>`;
    }
    if (field === 'long_name' || field === 'short_name') {
        const value = field === 'long_name'
            ? (dev.long_name !== undefined ? dev.long_name : (config.owner?.long_name || ''))
            : (dev.short_name !== undefined ? dev.short_name : (config.owner?.short_name || ''));
        const maxBytes = meta.max_bytes || (field === 'long_name' ? 24 : 4);
        return `<input id="${inputId}" class="lora-input" type="text"
            value="${escapeHtmlAttr(String(value))}" placeholder="до ${maxBytes} байт UTF-8">
            <div class="lora-input-hint">Максимум ${maxBytes} байт UTF-8; запрещены символы &lt; &gt; : &quot; / \\ | ? *</div>`;
    }
    return '';
}

function renderDeviceTableRows(config, devConfig) {
    const dev = devConfig || null;
    const fieldsMeta = (dev && dev._meta && Array.isArray(dev._meta.fields)) ? dev._meta.fields : [];
    const metaFor = (field) => fieldsMeta.find(f => f.name === field) || null;
    const editing = (field) => deviceEditingField === field;
    const editable = (field) => !!(dev && metaFor(field));
    const actionView = (field) => editable(field)
        ? `<td class="config-actions"><button class="lora-btn lora-edit-btn" id="device-edit-${field}" onclick="startEditDeviceField('${field}')" title="Редактировать">✏️</button></td>`
        : `<td class="config-actions"></td>`;
    const actionEdit = (field) => `<td class="config-actions">
        <button class="lora-btn lora-save-btn" id="device-save-${field}" onclick="saveDeviceField('${field}')" title="Подтвердить изменение">✅</button>
        <button class="lora-btn lora-cancel-btn" onclick="cancelEditDeviceField()" title="Отмена">✖</button>
    </td>`;

    const rows = [];

    // Название
    const longName = dev && dev.long_name !== undefined ? dev.long_name : (config.owner?.long_name || '—');
    if (editing('long_name')) {
        rows.push(`<tr data-device-field="long_name" class="lora-row-editing">
            <td class="config-label">Название:</td>
            <td class="config-value">${buildDeviceInput('long_name', metaFor('long_name'), config, dev)}</td>
            ${actionEdit('long_name')}
        </tr>`);
    } else {
        rows.push(`<tr data-device-field="long_name">
            <td class="config-label">Название:</td>
            <td class="config-value">${escapeHtml(longName)}</td>
            ${actionView('long_name')}
        </tr>`);
    }

    // Короткое имя
    const shortName = dev && dev.short_name !== undefined ? dev.short_name : (config.owner?.short_name || '—');
    if (editing('short_name')) {
        rows.push(`<tr data-device-field="short_name" class="lora-row-editing">
            <td class="config-label">Короткое имя:</td>
            <td class="config-value">${buildDeviceInput('short_name', metaFor('short_name'), config, dev)}</td>
            ${actionEdit('short_name')}
        </tr>`);
    } else {
        rows.push(`<tr data-device-field="short_name">
            <td class="config-label">Короткое имя:</td>
            <td class="config-value">${escapeHtml(shortName)}</td>
            ${actionView('short_name')}
        </tr>`);
    }

    // Модель (только для чтения)
    rows.push(`<tr data-device-field="model">
        <td class="config-label">Модель:</td>
        <td class="config-value">${escapeHtml(config.device?.model || '—')}</td>
        <td class="config-actions"></td>
    </tr>`);

    // Моя прошивка (только для чтения)
    rows.push(`<tr data-device-field="firmware">
        <td class="config-label">Моя прошивка:</td>
        <td class="config-value mono">${escapeHtml(config.device?.firmware_version || '—')}</td>
        <td class="config-actions"></td>
    </tr>`);

    // Роль
    const roleLabel = getDeviceRoleName(dev ? dev.role : undefined, dev) || config.device?.role || 'CLIENT';
    if (editing('role')) {
        rows.push(`<tr data-device-field="role" class="lora-row-editing">
            <td class="config-label">Роль:</td>
            <td class="config-value">${buildDeviceInput('role', metaFor('role'), config, dev)}</td>
            ${actionEdit('role')}
        </tr>`);
    } else {
        rows.push(`<tr data-device-field="role">
            <td class="config-label">Роль:</td>
            <td class="config-value">${escapeHtml(roleLabel)}</td>
            ${actionView('role')}
        </tr>`);
    }

    // ID ноды (только для чтения)
    const nodeId = (dev && dev.my_id) || config.my_id || window.myId || '—';
    rows.push(`<tr data-device-field="id">
        <td class="config-label">ID ноды:</td>
        <td class="config-value mono">${escapeHtml(nodeId)}</td>
        <td class="config-actions"></td>
    </tr>`);

    return rows.join('');
}

function renderDeviceConfigSection(config, devConfig) {
    return `
        <div class="config-section" id="device-config-section">
            <div class="config-section-title">📱 УСТРОЙСТВО</div>
            <table class="config-table" id="device-config-table">
                <tbody id="device-config-rows">${renderDeviceTableRows(config, devConfig)}</tbody>
            </table>
            <div id="device-config-message" class="lora-config-message"></div>
            <div class="lora-config-hint">Имя — до 24 байт UTF-8, короткое имя — до 4 байт UTF-8. Список ролей соответствует официальной Meshtastic DeviceConfig; часть изменений применяется после перезапуска ноды.</div>
        </div>
    `;
}

function updateDeviceTable() {
    const config = window.currentMyConfig;
    const rows = document.getElementById('device-config-rows');
    if (!config || !rows) return;
    rows.innerHTML = renderDeviceTableRows(config, window.currentDeviceConfig);
}

function setDeviceMessage(text, kind) {
    const el = document.getElementById('device-config-message');
    if (!el) return;
    el.textContent = text || '';
    el.className = 'lora-config-message' + (kind ? ' ' + kind : '');
}

function startEditDeviceField(field) {
    if (!window.currentDeviceConfig || !getDeviceFieldMeta(field)) return;
    deviceEditingField = field;
    setDeviceMessage('', '');
    updateDeviceTable();
}

function cancelEditDeviceField() {
    deviceEditingField = null;
    setDeviceMessage('', '');
    updateDeviceTable();
}

function readDeviceInputValue(field, meta) {
    const el = document.getElementById('device-input-' + field);
    if (!el) return undefined;
    if (field === 'role') return Number(el.value);
    return el.value;
}

async function saveDeviceField(field) {
    const meta = getDeviceFieldMeta(field);
    if (!meta) return;
    const saveBtn = document.getElementById('device-save-' + field);
    if (saveBtn) saveBtn.disabled = true;
    const value = readDeviceInputValue(field, meta);
    try {
        const response = await fetch('/api/device_config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ field: field, value: value })
        });
        const text = await response.text();
        let data = {};
        try {
            data = text ? JSON.parse(text) : {};
        } catch (e) {
            throw new Error(`Некорректный ответ сервера (HTTP ${response.status})`);
        }
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        delete data.ok;
        window.currentDeviceConfig = data;
        const cfg = window.currentMyConfig;
        if (cfg) {
            if (!cfg.owner) cfg.owner = {};
            if (!cfg.device) cfg.device = {};
            cfg.owner.long_name = data.long_name;
            cfg.owner.short_name = data.short_name;
            cfg.device.role = data.role_name;
        }
        deviceEditingField = null;
        updateDeviceTable();
        setDeviceMessage('✅ Настройка сохранена. Нода применит изменения автоматически.', 'ok');
        if (typeof showToast === 'function') {
            showToast(`Устройство: ${meta.label} — сохранено`, 'success');
        }
    } catch (e) {
        console.error('saveDeviceField error:', e);
        setDeviceMessage(`❌ ${e.message}`, 'error');
    } finally {
        const btn = document.getElementById('device-save-' + field);
        if (btn) btn.disabled = false;
    }
}

window.startEditDeviceField = startEditDeviceField;
window.cancelEditDeviceField = cancelEditDeviceField;
window.saveDeviceField = saveDeviceField;

// ==================== LORA НАСТРОЙКИ (РЕДАКТИРОВАНИЕ) ====================
let loraEditingField = null;

function getLoraFieldMeta(field) {
    const lora = window.currentLoraConfig || {};
    const fields = (lora._meta && Array.isArray(lora._meta.fields)) ? lora._meta.fields : [];
    return fields.find(f => f.name === field) || null;
}

function formatLoraNodeId(number) {
    return '!' + Number(number).toString(16).padStart(8, '0');
}

function formatLoraValue(field, meta, lora) {
    const value = lora[field];
    if (!meta) return escapeHtml(String(value !== undefined ? value : '—'));
    if (meta.type === 'bool') return value ? '✅ Да' : '❌ Нет';
    if (meta.type === 'enum') {
        const options = meta.options || [];
        const match = options.find(o => Number(o.value) === Number(value));
        return escapeHtml(match ? match.name : String(value));
    }
    if (meta.type === 'list_int') {
        const list = Array.isArray(value) ? value : [];
        return list.length ? escapeHtml(list.map(formatLoraNodeId).join(', ')) : '—';
    }
    return escapeHtml(String(value !== undefined && value !== null ? value : '—'));
}

function buildLoraInput(field, meta, lora) {
    const value = lora[field];
    const inputId = `lora-input-${field}`;
    if (meta.type === 'bool') {
        const selectedTrue = value ? 'selected' : '';
        const selectedFalse = value ? '' : 'selected';
        return `<select id="${inputId}" class="lora-input">
            <option value="true" ${selectedTrue}>✅ Да</option>
            <option value="false" ${selectedFalse}>❌ Нет</option>
        </select>`;
    }
    if (meta.type === 'enum') {
        const options = (meta.options || []).map(o => {
            const selected = Number(o.value) === Number(value) ? 'selected' : '';
            return `<option value="${Number(o.value)}" ${selected}>${escapeHtml(o.name)}</option>`;
        }).join('');
        return `<select id="${inputId}" class="lora-input">${options}</select>`;
    }
    if (meta.type === 'list_int') {
        const list = Array.isArray(value) ? value : [];
        const text = list.map(formatLoraNodeId).join(', ');
        return `<input id="${inputId}" class="lora-input" type="text"
            placeholder="!1234abcd, !deadbeef" value="${escapeHtmlAttr(text)}">`;
    }
    if (meta.type === 'float') {
        return `<input id="${inputId}" class="lora-input" type="number" step="any"
            value="${escapeHtmlAttr(String(value !== undefined ? value : 0))}">`;
    }
    const minAttr = meta.min !== undefined ? `min="${meta.min}"` : '';
    const maxAttr = meta.max !== undefined ? `max="${meta.max}"` : '';
    return `<input id="${inputId}" class="lora-input" type="number" step="1"
        ${minAttr} ${maxAttr} value="${escapeHtmlAttr(String(value !== undefined ? value : 0))}">`;
}

function renderLoraTableRows(lora) {
    const meta = lora._meta || {};
    const fields = Array.isArray(meta.fields) ? meta.fields : [];
    return fields.map(fd => {
        const editing = loraEditingField === fd.name;
        if (editing) {
            const hint = fd.hint ? `<div class="lora-input-hint">${escapeHtml(fd.hint)}</div>` : '';
            return `<tr data-lora-field="${fd.name}" class="lora-row-editing">
                <td class="config-label">${escapeHtml(fd.label)}:</td>
                <td class="config-value">${buildLoraInput(fd.name, fd, lora)}${hint}</td>
                <td class="config-actions">
                    <button class="lora-btn lora-save-btn" id="lora-save-${fd.name}" onclick="saveLoraField('${fd.name}')" title="Подтвердить изменение">✅</button>
                    <button class="lora-btn lora-cancel-btn" onclick="cancelEditLoraField()" title="Отмена">✖</button>
                </td>
            </tr>`;
        }
        return `<tr data-lora-field="${fd.name}">
            <td class="config-label">${escapeHtml(fd.label)}:</td>
            <td class="config-value">${formatLoraValue(fd.name, fd, lora)}</td>
            <td class="config-actions">
                <button class="lora-btn lora-edit-btn" id="lora-edit-${fd.name}" onclick="startEditLoraField('${fd.name}')" title="Редактировать">✏️</button>
            </td>
        </tr>`;
    }).join('');
}

function renderLoraConfigSection(lora) {
    return `
        <div class="config-section" id="lora-config-section">
            <div class="config-section-title">📡 LORA НАСТРОЙКИ</div>
            <table class="config-table" id="lora-config-table">
                <tbody id="lora-config-rows">${renderLoraTableRows(lora)}</tbody>
            </table>
            <div id="lora-config-message" class="lora-config-message"></div>
            <div class="lora-config-hint">Параметры соответствуют официальной Meshtastic LoRaConfig. Изменения записываются в ноду; часть настроек применяется после её перезапуска.</div>
        </div>
    `;
}

function updateLoraTable() {
    const lora = window.currentLoraConfig;
    const tbody = document.getElementById('lora-config-rows');
    if (!lora || !tbody) return;
    tbody.innerHTML = renderLoraTableRows(lora);
}

function setLoraMessage(text, kind) {
    const el = document.getElementById('lora-config-message');
    if (!el) return;
    el.textContent = text || '';
    el.className = 'lora-config-message' + (kind ? ' ' + kind : '');
}

function startEditLoraField(field) {
    if (!getLoraFieldMeta(field)) return;
    loraEditingField = field;
    setLoraMessage('', '');
    updateLoraTable();
}

function cancelEditLoraField() {
    loraEditingField = null;
    setLoraMessage('', '');
    updateLoraTable();
}

function readLoraInputValue(field, meta) {
    const el = document.getElementById('lora-input-' + field);
    if (!el) return undefined;
    const raw = el.value;
    if (meta.type === 'bool') return raw === 'true';
    if (meta.type === 'enum') return Number(raw);
    if (meta.type === 'int') {
        if (String(raw).trim() === '') return raw;
        const num = Number(raw);
        return Number.isFinite(num) ? num : raw;
    }
    if (meta.type === 'float') {
        if (String(raw).trim() === '') return raw;
        const num = Number(raw);
        return Number.isFinite(num) ? num : raw;
    }
    return raw;
}

async function saveLoraField(field) {
    const lora = window.currentLoraConfig;
    const meta = getLoraFieldMeta(field);
    if (!lora || !meta) return;
    const saveBtn = document.getElementById('lora-save-' + field);
    if (saveBtn) saveBtn.disabled = true;
    const value = readLoraInputValue(field, meta);
    try {
        const response = await fetch('/api/lora_config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ field: field, value: value })
        });
        const text = await response.text();
        let data = {};
        try {
            data = text ? JSON.parse(text) : {};
        } catch (e) {
            throw new Error(`Некорректный ответ сервера (HTTP ${response.status})`);
        }
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        delete data.ok;
        window.currentLoraConfig = data;
        loraEditingField = null;
        updateLoraTable();
        setLoraMessage('✅ Настройка сохранена. Нода применит изменения автоматически.', 'ok');
        if (typeof showToast === 'function') {
            showToast(`LoRa: ${meta.label} — сохранено`, 'success');
        }
    } catch (e) {
        console.error('saveLoraField error:', e);
        setLoraMessage(`❌ ${e.message}`, 'error');
    } finally {
        const btn = document.getElementById('lora-save-' + field);
        if (btn) btn.disabled = false;
    }
}

window.startEditLoraField = startEditLoraField;
window.cancelEditLoraField = cancelEditLoraField;
window.saveLoraField = saveLoraField;

// ==================== ПРОШИВКИ (OTA) ====================
let firmwareOtaPollTimer = null;

function formatFirmwareBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return value + ' Б';
    if (value < 1024 * 1024) return (value / 1024).toFixed(1) + ' КБ';
    return (value / (1024 * 1024)).toFixed(2) + ' МБ';
}

function renderFirmwareOtaPanel(ota) {
    const task = ota || {};
    const visible = task.running || task.status === 'done' || task.status === 'error';
    const percent = Math.max(0, Math.min(100, Number(task.progress) || 0));
    const meta = task.bytes_total
        ? `${formatFirmwareBytes(task.bytes_sent || 0)} / ${formatFirmwareBytes(task.bytes_total)} — ${percent}%`
        : `${percent}%`;
    return `
        <div id="fw-ota-panel" class="fw-ota-panel" style="display:${visible ? 'block' : 'none'};">
            <div class="fw-ota-status" id="fw-ota-status">${escapeHtml(task.message || '')}</div>
            <div class="fw-progress"><div class="fw-progress-fill" id="fw-ota-bar" style="width:${percent}%"></div></div>
            <div class="fw-ota-meta" id="fw-ota-meta">${escapeHtml(meta)}</div>
        </div>
    `;
}

function renderFirmwareBackups(backups) {
    const items = backups || [];
    const rows = items.length ? items.map(item => `
        <tr>
            <td>${escapeHtml(item.created_at || '')}</td>
            <td class="mono">${escapeHtml(item.node_id || '—')}</td>
            <td>${escapeHtml(item.firmware_version || '—')}</td>
            <td>${item.reason === 'ota' ? '🔁 перед OTA' : '🖐️ вручную'}${item.fallback ? ' <span class="chip">аварийный</span>' : ''}</td>
            <td class="mono" title="${escapeHtmlAttr(item.yaml_name || '')}">${escapeHtml(item.yaml_name || '')}</td>
            <td>${item.has_private_key ? '<span class="chip">🔑 ключи</span>' : '—'}</td>
            <td style="white-space:nowrap;">
                <button class="btn-danger fw-btn" onclick="deleteConfigBackup('${escapeJsString(item.id)}')">🗑️ Удалить</button>
            </td>
        </tr>
    `).join('') : `
        <tr><td colspan="7" style="text-align:center;padding:18px;color:#6b7280;">Резервных копий пока нет</td></tr>
    `;

    return `
        <div class="fw-backups">
            <div class="fw-backups-header">
                <span>🛡️ Резервные копии конфигурации и ключей</span>
                <button class="btn-secondary fw-btn" id="fw-backup-btn" onclick="createConfigBackup()">💾 Создать копию</button>
            </div>
            <div class="fw-hint">Копия сохраняется автоматически перед каждой прошивкой в <code>firmware/backups/</code> (YAML + JSON-снимок).</div>
            <div class="fw-table-wrap">
                <table>
                    <thead>
                        <tr><th>Дата</th><th>Нода</th><th>Прошивка</th><th>Источник</th><th>Файл</th><th>Ключи</th><th>Действия</th></tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </div>
    `;
}

function renderFirmwareBody(data) {
    const firmware = data?.firmware || [];
    const backups = data?.backups || [];
    const ota = data?.ota || {};
    const running = !!ota.running;

    const rows = firmware.length ? firmware.map(item => `
        <tr>
            <td><span class="chip">${escapeHtml(item.version || '?')}</span></td>
            <td class="mono" title="${escapeHtmlAttr(item.original_name || '')}">${escapeHtml(item.original_name || '')}</td>
            <td>${formatFirmwareBytes(item.size)}</td>
            <td class="mono" title="${escapeHtmlAttr(item.sha256 || '')}">${escapeHtml((item.sha256 || '').slice(0, 12))}…</td>
            <td>${escapeHtml(item.uploaded_at || '')}</td>
            <td style="white-space:nowrap;">
                <button class="btn-primary fw-btn" ${running ? 'disabled' : ''} onclick="startFirmwareOta('${escapeJsString(item.id)}')">⬆️ Прошить</button>
                <button class="btn-danger fw-btn" ${running ? 'disabled' : ''} onclick="deleteFirmware('${escapeJsString(item.id)}')">🗑️ Удалить</button>
            </td>
        </tr>
    `).join('') : `
        <tr><td colspan="6" style="text-align:center;padding:24px;color:#6b7280;">Прошивок пока нет. Загрузите .bin файл.</td></tr>
    `;

    return `
        <div class="fw-upload">
            <div class="fw-upload-row">
                <input type="file" id="fw-file-input" accept=".bin" onchange="onFirmwareFileSelected()">
                <input type="text" id="fw-version-input" class="fw-version-input" placeholder="Версия (например 2.8.4)">
                <button class="btn-primary" id="fw-upload-btn" onclick="uploadFirmware()" ${running ? 'disabled' : ''}>⬆️ Загрузить прошивку</button>
                <button class="btn-primary" id="fw-update-btn" onclick="updateDeviceFirmware()" ${running || !firmware.length ? 'disabled' : ''} title="Прошить ноду последней загруженной прошивкой">🔄 Обновить устройство</button>
            </div>
            <div class="fw-hint">«Загрузить прошивку» только сохраняет <code>.bin</code> в проект. Кнопка «Обновить устройство» прошивает ноду последней загруженной прошивкой; конкретную версию можно прошить кнопкой «Прошить» в списке ниже.</div>
        </div>
        ${renderFirmwareBackups(backups)}
        ${renderFirmwareOtaPanel(ota)}
        <div class="fw-table-wrap">
            <table>
                <thead>
                    <tr><th>Версия</th><th>Файл</th><th>Размер</th><th>SHA-256</th><th>Загружено</th><th>Действия</th></tr>
                </thead>
                <tbody>${rows}</tbody>
            </table>
        </div>
    `;
}

async function loadFirmwareSection() {
    const body = document.getElementById('firmware-section-body');
    if (!body) return;
    try {
        const response = await fetch('/api/firmware');
        const data = await response.json();
        if (data.ok === false) throw new Error(data.error || 'Ошибка API');
        body.innerHTML = renderFirmwareBody(data);
        if (data.ota && data.ota.running) startFirmwarePolling();
    } catch(e) {
        console.error('loadFirmwareSection error:', e);
        body.innerHTML = `<div style="color:#f87171;">❌ Не удалось загрузить список прошивок: ${escapeHtml(e.message)}</div>`;
    }
}

function startFirmwarePolling() {
    if (firmwareOtaPollTimer) return;
    firmwareOtaPollTimer = setInterval(pollFirmwareOta, 1000);
}

function updateFirmwareProgress(task) {
    const panel = document.getElementById('fw-ota-panel');
    if (panel) panel.style.display = 'block';
    const statusEl = document.getElementById('fw-ota-status');
    if (statusEl) statusEl.textContent = task.message || (task.running ? 'Выполняется...' : '');
    const percent = Math.max(0, Math.min(100, Number(task.progress) || 0));
    const bar = document.getElementById('fw-ota-bar');
    if (bar) bar.style.width = percent + '%';
    const meta = document.getElementById('fw-ota-meta');
    if (meta) {
        meta.textContent = task.bytes_total
            ? `${formatFirmwareBytes(task.bytes_sent || 0)} / ${formatFirmwareBytes(task.bytes_total)} — ${percent}%`
            : `${percent}%`;
    }
}

async function pollFirmwareOta() {
    try {
        const response = await fetch('/api/firmware/ota/status');
        const data = await response.json();
        const task = data.task || {};
        updateFirmwareProgress(task);
        if (!task.running) {
            clearInterval(firmwareOtaPollTimer);
            firmwareOtaPollTimer = null;
            document.querySelectorAll('.fw-btn, #fw-upload-btn, #fw-update-btn').forEach(btn => { btn.disabled = false; });
            await loadFirmwareSection();
        }
    } catch(e) {
        console.error('pollFirmwareOta error:', e);
    }
}

function onFirmwareFileSelected() {
    const fileInput = document.getElementById('fw-file-input');
    const versionInput = document.getElementById('fw-version-input');
    if (fileInput && fileInput.files && fileInput.files.length && versionInput && !versionInput.value.trim()) {
        versionInput.value = fileInput.files[0].name.replace(/\.bin$/i, '');
    }
}

async function createConfigBackup() {
    const button = document.getElementById('fw-backup-btn');
    if (button) {
        button.disabled = true;
        button.textContent = '⏳ Сохранение...';
    }
    try {
        const response = await fetch('/api/firmware/backup', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: '{}'
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
            throw new Error(result.error || ('HTTP ' + response.status));
        }
        await loadFirmwareSection();
        const backup = result.backup || {};
        showConfirmDialog({
            type: 'success',
            title: 'Резервная копия создана',
            message: `${backup.yaml_name || 'config.yaml'}\nНода: ${backup.node_id || '—'}, прошивка: ${backup.firmware_version || '—'}`,
            confirmText: 'OK',
            cancelText: ''
        });
    } catch(e) {
        showConfirmDialog({type: 'danger', title: 'Не удалось создать копию', message: e.message, confirmText: 'OK', cancelText: ''});
    } finally {
        if (button) {
            button.disabled = false;
            button.textContent = '💾 Создать копию';
        }
    }
}

async function deleteConfigBackup(id) {
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Удалить резервную копию?',
        message: 'Файлы YAML и JSON будут удалены с диска. Это не затрагивает настройки ноды.',
        confirmText: 'Удалить',
        cancelText: 'Отмена'
    });
    if (!confirmed) return;
    try {
        const response = await fetch('/api/firmware/backup/delete', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id})
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
            throw new Error(result.error || ('HTTP ' + response.status));
        }
        await loadFirmwareSection();
    } catch(e) {
        showConfirmDialog({type: 'danger', title: 'Не удалось удалить копию', message: e.message, confirmText: 'OK', cancelText: ''});
    }
}

async function uploadFirmware() {
    const fileInput = document.getElementById('fw-file-input');
    const versionInput = document.getElementById('fw-version-input');
    const button = document.getElementById('fw-upload-btn');
    const file = fileInput && fileInput.files ? fileInput.files[0] : null;

    if (!file) {
        return showConfirmDialog({type: 'warning', title: 'Файл не выбран', message: 'Выберите .bin файл прошивки.', confirmText: 'OK', cancelText: ''});
    }
    if (!/\.bin$/i.test(file.name)) {
        return showConfirmDialog({type: 'warning', title: 'Неверный файл', message: 'Прошивка должна быть .bin файлом.', confirmText: 'OK', cancelText: ''});
    }
    if (file.size > 16 * 1024 * 1024) {
        return showConfirmDialog({type: 'warning', title: 'Файл слишком большой', message: 'Максимальный размер прошивки — 16 МБ.', confirmText: 'OK', cancelText: ''});
    }

    const version = versionInput ? versionInput.value.trim() : '';
    if (button) {
        button.disabled = true;
        button.textContent = '⏳ Загрузка...';
    }
    try {
        const query = '?name=' + encodeURIComponent(file.name) + '&version=' + encodeURIComponent(version);
        const response = await fetch('/api/firmware/upload' + query, {
            method: 'POST',
            headers: {'Content-Type': 'application/octet-stream'},
            body: file,
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
            throw new Error(result.error || ('HTTP ' + response.status));
        }
        if (fileInput) fileInput.value = '';
        if (versionInput) versionInput.value = '';
        await loadFirmwareSection();
        showConfirmDialog({
            type: 'success',
            title: 'Прошивка загружена',
            message: `${result.firmware.original_name} (${result.firmware.version})`,
            confirmText: 'OK',
            cancelText: ''
        });
    } catch(e) {
        showConfirmDialog({type: 'danger', title: 'Ошибка загрузки', message: e.message, confirmText: 'OK', cancelText: ''});
    } finally {
        if (button) {
            button.disabled = false;
            button.textContent = '⬆️ Загрузить прошивку';
        }
    }
}

async function deleteFirmware(id) {
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Удалить прошивку?',
        message: 'Файл будет удалён с диска. Это действие не затрагивает прошивку самой ноды.',
        confirmText: 'Удалить',
        cancelText: 'Отмена'
    });
    if (!confirmed) return;
    try {
        const response = await fetch('/api/firmware/delete', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id})
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
            throw new Error(result.error || ('HTTP ' + response.status));
        }
        await loadFirmwareSection();
    } catch(e) {
        showConfirmDialog({type: 'danger', title: 'Не удалось удалить', message: e.message, confirmText: 'OK', cancelText: ''});
    }
}

async function startFirmwareOta(id) {
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Прошить ноду?',
        warning: 'Не отключайте питание ноды во время прошивки.',
        message: 'Перед прошивкой автоматически сохранится резервная копия конфигурации и ключей. Нода перезагрузится в OTA-режим, связь с коллектором временно прервётся. После прошивки нода перезагрузится, а коллектор переподключится автоматически.',
        details: 'Обновление идёт по WiFi (TCP). Неверный файл может сделать ноду неработоспособной.',
        confirmText: 'Прошить',
        cancelText: 'Отмена'
    });
    if (!confirmed) return;
    await runFirmwareOta(id);
}

async function updateDeviceFirmware() {
    let latest = null;
    try {
        const response = await fetch('/api/firmware');
        const data = await response.json();
        if (data.ok === false) throw new Error(data.error || 'Ошибка API');
        const firmware = data.firmware || [];
        latest = firmware[0] || null;
    } catch(e) {
        return showConfirmDialog({type: 'danger', title: 'Не удалось обновить устройство', message: e.message, confirmText: 'OK', cancelText: ''});
    }
    if (!latest) {
        return showConfirmDialog({type: 'warning', title: 'Нет прошивки', message: 'Сначала загрузите .bin файл прошивки.', confirmText: 'OK', cancelText: ''});
    }
    const confirmed = await showConfirmDialog({
        type: 'danger',
        title: 'Обновить устройство?',
        warning: 'Не отключайте питание ноды во время прошивки.',
        message: `Нода будет прошита последней загруженной прошивкой:\n${latest.original_name || latest.id} (${latest.version || 'версия не указана'}).\n\nПеред прошивкой автоматически сохранится резервная копия конфигурации и ключей. Нода перезагрузится в OTA-режим, связь с коллектором временно прервётся.`,
        details: 'Обновление идёт по WiFi (TCP). Неверный файл может сделать ноду неработоспособной.',
        confirmText: 'Обновить',
        cancelText: 'Отмена'
    });
    if (!confirmed) return;
    await runFirmwareOta(latest.id);
}

async function runFirmwareOta(id) {
    try {
        const response = await fetch('/api/firmware/ota', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id})
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
            throw new Error(result.error || ('HTTP ' + response.status));
        }
        updateFirmwareProgress(result.task || {});
        document.querySelectorAll('.fw-btn, #fw-upload-btn, #fw-update-btn').forEach(btn => { btn.disabled = true; });
        startFirmwarePolling();
    } catch(e) {
        showConfirmDialog({type: 'danger', title: 'Не удалось начать прошивку', message: e.message, confirmText: 'OK', cancelText: ''});
    }
}

// ==================== КАНАЛЫ ====================
async function loadChannels() {
    const container = document.getElementById('channels-container');
    if (!container) return;
    
    container.innerHTML = '<div style="text-align:center;padding:40px;">🔄 Загрузка информации о каналах...</div>';
    
    try {
        const r = await fetch('/api/channels');
        const data = await r.json();
        
        if (data.error) {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${escapeHtml(data.error)}</div>`;
            return;
        }
        
        // Обновляем глобальный список каналов для боковой панели
        if (data.channels && data.channels.length > 0) {
            const newChannelsList = data.channels.filter(ch => 
                ch.index !== 0 && ch.name && ch.name.trim() !== '' && ch.has_psk === true
            );
            
            window.channelsList = newChannelsList;
            
            if (typeof window.updateChannelsList === 'function') {
                window.updateChannelsList(newChannelsList);
            } else if (typeof updateChannelsList === 'function') {
                updateChannelsList(newChannelsList);
            }
        }
        
        // Обновляем боковую панель
        if (typeof window.updateChannelsInSidebar === 'function') {
            window.updateChannelsInSidebar();
        } else if (typeof updateChannelsInSidebar === 'function') {
            updateChannelsInSidebar();
        }
        
        if (!data.channels || data.channels.length === 0) {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#6b7280;">
                📻 Нет данных о каналах<br><br>
                <button class="btn-primary" onclick="refreshChannels()">🔄 Обновить</button>
            </div>`;
            return;
        }
        
        let html = `
            <div class="config-section">
                <div class="config-section-title">📡 ИНФОРМАЦИЯ О КАНАЛАХ</div>
                <table class="config-table">
        `;
        
        html += `<tr><td class="config-label">Всего каналов:<\/td><td class="config-value">${data.count || data.channels.length}<\/td><\/tr>`;
        if (data.primary_channel) {
            html += `<tr><td class="config-label">Первичный канал:<\/td><td class="config-value">${escapeHtml(data.primary_channel.name || 'Канал ' + data.primary_channel.index)} (индекс ${data.primary_channel.index})<\/td><\/tr>`;
        }
        if (data.cached_at) {
            const cacheStr = formatDateTime(data.cached_at);
            html += `<tr><td class="config-label">Загружено:<\/td><td class="config-value muted">${cacheStr} <span style="font-size:10px;">(при старте коллектора)</span><\/td><\/tr>`;
        }
        html += `<\/table><\/div>`;
        
        html += `
            <div class="config-section">
                <div class="config-section-title">📻 СПИСОК КАНАЛОВ</div>
                <div class="table-wrap">
                    <table class="config-table">
                        <thead>
                            <tr>
                                <th>Индекс</th>
                                <th>Имя</th>
                                <th>Роль (LoRa)</th>
                                <th>PSK</th>
                                <th>MQTT</th>
                                <th>Uplink</th>
                                <th>Downlink</th>
                            </tr>
                        </thead>
                        <tbody>
        `;
        
        for (const ch of data.channels) {
            let roleClass = 'channel-disabled';
            let roleName = '⚫ DISABLED';
            
            if (ch.role === 'PRIMARY') {
                roleClass = 'channel-primary';
                roleName = '🔷 PRIMARY';
            } else if (ch.role === 'SECONDARY') {
                roleClass = 'channel-secondary';
                roleName = '🔹 SECONDARY';
            }
            
            let pskHtml = '';
            if (ch.has_psk) {
                pskHtml = `<span class="psk-present" title="${escapeHtmlAttr(ch.psk_preview)}">🔐 Есть (${escapeHtml(ch.psk_preview) || '...'})</span>`;
            } else {
                pskHtml = '<span class="psk-missing">❌ Нет</span>';
            }
            
            // MQTT отображение на основе данных из API
            let mqttHtml = '';
            if (ch.mqtt_display) {
                // Используем данные из API
                mqttHtml = `<span class="mqtt-badge ${ch.mqtt_icon === '🔄' ? 'mqtt-both' : (ch.mqtt_icon === '📤' ? 'mqtt-uplink' : (ch.mqtt_icon === '📥' ? 'mqtt-downlink' : 'mqtt-off'))}" title="${escapeHtmlAttr(ch.mqtt_display)}">${escapeHtml(ch.mqtt_display)}</span>`;
            } else {
                // Fallback: вычисляем сами
                const uplink = ch.uplink_enabled;
                const downlink = ch.downlink_enabled;
                if (uplink && downlink) {
                    mqttHtml = '<span class="mqtt-badge mqtt-both" title="Uplink и Downlink включены">📡 UPLOAD/DOWNLOAD</span>';
                } else if (uplink) {
                    mqttHtml = '<span class="mqtt-badge mqtt-uplink" title="Только отправка в MQTT">📤 UPLOAD</span>';
                } else if (downlink) {
                    mqttHtml = '<span class="mqtt-badge mqtt-downlink" title="Только приём из MQTT">📥 DOWNLOAD</span>';
                } else {
                    mqttHtml = '<span class="mqtt-badge mqtt-off" title="MQTT отключён">⛔ OFF</span>';
                }
            }
            
            html += `<tr>
                <td class="mono">${ch.index}</td>
                <td><strong>${escapeHtml(ch.name || '—')}</strong></td>
                <td><span class="channel-badge ${roleClass}">${roleName}</span></td>
                <td>${pskHtml}</td>
                <td>${mqttHtml}</td>
                <td>${ch.uplink_enabled ? '✅ Да' : '❌ Нет'}</td>
                <td>${ch.downlink_enabled ? '✅ Да' : '❌ Нет'}</td>
            </tr>`;
        }
        
        html += `</tbody>
                    </table>
                </div>
            </div>`;
        container.innerHTML = html;
        
    } catch(e) {
        console.error('loadChannels error:', e);
        container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">
            ❌ Ошибка загрузки информации о каналах<br><br>
            <button class="btn-primary" onclick="loadChannels()">🔄 Повторить</button>
        </div>`;
    }
}

async function refreshChannels() {
    const container = document.getElementById('channels-container');
    if (!container) return;
    
    container.innerHTML = '<div style="text-align:center;padding:40px;">🔄 Запрос информации о каналах с устройства...<br><small>Это может занять несколько секунд</small></div>';
    
    try {
        const r = await fetch('/api/channels/refresh');
        const data = await r.json();
        
        if (data.ok) {
            await loadChannels();
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: `Каналы обновлены! Загружено ${data.count} каналов.`,
                confirmText: 'OK',
                cancelText: ''
            });
        } else {
            container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка: ${escapeHtml(data.error || 'Не удалось обновить каналы')}<br><br><button class="btn-primary" onclick="refreshChannels()">🔄 Повторить</button></div>`;
        }
    } catch(e) {
        console.error('refreshChannels error:', e);
        container.innerHTML = `<div style="text-align:center;padding:40px;color:#f87171;">❌ Ошибка при обновлении каналов: ${escapeHtml(e.message)}<br><br><button class="btn-primary" onclick="refreshChannels()">🔄 Повторить</button></div>`;
    }
}

// Принудительная перезагрузка устройства через AdminMessage(reboot_seconds)
async function rebootDevice() {
    const btn = document.getElementById('device-reboot-btn');
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try {
        const r = await fetch('/api/device/reboot', { method: 'POST' });
        const data = await r.json().catch(() => ({}));
        const ok = r.ok && data.ok;
        if (typeof showToast === 'function') {
            showToast({
                title: ok ? 'Перезагрузка устройства' : 'Ошибка перезагрузки',
                message: ok ? (data.message || 'Команда перезагрузки отправлена')
                            : (data.error || `Ошибка HTTP ${r.status}`),
                type: ok ? 'success' : 'error',
            });
        }
    } catch (e) {
        console.error('rebootDevice error:', e);
        if (typeof showToast === 'function') {
            showToast({ title: 'Ошибка перезагрузки', message: e.message, type: 'error' });
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}
// Делаем функции глобальными для доступа из HTML
window.rebootDevice = rebootDevice;
window.loadMyConfig = loadMyConfig;
window.loadChannels = loadChannels;
window.refreshChannels = refreshChannels;
window.loadFirmwareSection = loadFirmwareSection;
window.uploadFirmware = uploadFirmware;
window.deleteFirmware = deleteFirmware;
window.startFirmwareOta = startFirmwareOta;
window.onFirmwareFileSelected = onFirmwareFileSelected;
window.createConfigBackup = createConfigBackup;
window.deleteConfigBackup = deleteConfigBackup;
