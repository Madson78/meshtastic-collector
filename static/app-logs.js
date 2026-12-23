// ==================== Логи: вывод, очистка, автоскролл ====================
// ==================== ЛОГИ ====================
let autoScrollLogs = true;
let isUserScrolling = false;
let scrollTimeout = null;
let logLevelFilter = 'ALL';
const LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'];
const LOG_FILTER_STORAGE_KEY = 'mesh3_log_level_filter';

function detectLogLevel(level, message) {
    let normalized = String(level || '').trim().toUpperCase();
    if (normalized === 'WARN') normalized = 'WARNING';
    if (normalized === 'FATAL') normalized = 'CRITICAL';
    if (normalized.includes('DEBUG')) return 'DEBUG';
    if (normalized.includes('WARN')) return 'WARNING';
    if (normalized.includes('ERR') || normalized.includes('CRIT')) return 'ERROR';
    if (LOG_LEVELS.includes(normalized) && normalized !== 'INFO') return normalized;

    const text = String(message || '');
    const upper = text.toUpperCase();
    if (/\[(ERROR|CRITICAL|FATAL)\]/.test(upper) || text.includes('❌') ||
        upper.includes('TRACEBACK') || upper.includes('EXCEPTION')) return 'ERROR';
    if (/\[(WARN|WARNING)\]/.test(upper) || text.includes('⚠') || upper.includes('ТАЙМАУТ')) return 'WARNING';
    if (/\[(?:[A-Z0-9_ ]*DEBUG|ACK2\.8)\]/.test(upper) || upper.startsWith('DEBUG:')) return 'DEBUG';
    return 'INFO';
}

function isLogLevelVisible(level) {
    return logLevelFilter === 'ALL' || detectLogLevel(level) === logLevelFilter;
}

function applyLogLevelFilter() {
    const container = document.getElementById('log-container');
    if (!container) return;
    const entries = container.querySelectorAll ? container.querySelectorAll('.log-entry') : [];
    entries.forEach(entry => {
        const level = entry.dataset ? (entry.dataset.level || 'INFO') : 'INFO';
        const visible = isLogLevelVisible(level);
        if (entry.style) entry.style.display = visible ? '' : 'none';
        if (entry.classList) entry.classList.toggle('log-filtered-out', !visible);
    });
    if (autoScrollLogs && !isUserScrolling) {
        container.scrollTop = container.scrollHeight;
    }
}

function setLogLevelFilter(value, persist = true) {
    const next = String(value || 'ALL').toUpperCase();
    logLevelFilter = (next === 'ALL' || LOG_LEVELS.includes(next)) ? next : 'ALL';
    const select = document.getElementById('log-level-filter');
    if (select && select.value !== logLevelFilter) select.value = logLevelFilter;
    if (persist) {
        try { localStorage.setItem(LOG_FILTER_STORAGE_KEY, logLevelFilter); } catch (e) {}
    }
    applyLogLevelFilter();
}

function initLogLevelFilter() {
    let saved = 'ALL';
    try { saved = localStorage.getItem(LOG_FILTER_STORAGE_KEY) || 'ALL'; } catch (e) {}
    setLogLevelFilter(saved, false);
}

function addLogEntry(logData, silent = false) {
    const container = document.getElementById('log-container');
    if (!container) return;
    
    // Убираем плейсхолдер если есть
    const placeholder = container.querySelector('.log-placeholder');
    if (placeholder) placeholder.remove();
    
    let message = logData.message || '';
    let timestampSource = logData.timestamp;
    let level = detectLogLevel(logData.level, message);

    // Некоторые модули печатают время прямо в тексте: «[2026-12-13T12:10:19] …»
    // или уже «[12.10.19 13.12.2026] …». Убираем дубль, а время берём из него,
    // если отдельного поля нет.
    const inlineTs = message.match(/^\[(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}|\d{2}\.\d{2}\.\d{2} \d{2}\.\d{2}\.\d{4})\]\s*/);
    if (inlineTs) {
        if (!timestampSource) timestampSource = inlineTs[1];
        message = message.slice(inlineTs[0].length);
        level = detectLogLevel(logData.level, message);
    }

    const timestamp = formatDateTime(timestampSource || new Date());
    
    // Создаём элемент лога
    const logEntry = document.createElement('div');
    logEntry.className = 'log-entry';
    if (logEntry.dataset) logEntry.dataset.level = level;
    const visible = isLogLevelVisible(level);
    if (!visible) {
        if (logEntry.style) logEntry.style.display = 'none';
        if (logEntry.classList) logEntry.classList.add('log-filtered-out');
    }
    
    // Формируем HTML в ОДНУ строку без лишних пробелов и переносов
    logEntry.innerHTML = `<span class="log-time">${timestamp}</span><span class="log-level log-level-${level}">[${level}]</span><span class="log-message">${escapeHtml(message)}</span>`;
    
    container.appendChild(logEntry);
    
    // Отладка - выводим в консоль созданный HTML
    if (!silent) console.log('[LOG] Added entry:', logEntry.outerHTML);
    
    // Ограничиваем количество записей (оставляем последние 2000)
    while (container.children.length > 2000) {
        container.removeChild(container.firstChild);
    }
    
    // Умный автоскролл - только если пользователь внизу и автоскролл включён
    if (autoScrollLogs && !isUserScrolling) {
        container.scrollTop = container.scrollHeight;
    }
}

function clearLogs() {
    const container = document.getElementById('log-container');
    if (container) {
        container.innerHTML = '<div class="log-placeholder">📝 Логи очищены</div>';
        console.log('[LOG] Logs cleared');
    }
}

function toggleAutoScroll() {
    autoScrollLogs = !autoScrollLogs;
    const btn = document.getElementById('auto-scroll-btn');
    if (btn) {
        btn.textContent = autoScrollLogs ? '📌 Автоскролл: Вкл' : '📌 Автоскролл: Выкл';
    }
    console.log('[LOG] AutoScroll:', autoScrollLogs ? 'ON' : 'OFF');
}

function initLogScrollHandler() {
    const container = document.getElementById('log-container');
    if (!container) return;
    
    container.addEventListener('scroll', () => {
        // Пользователь начал скроллить
        isUserScrolling = true;
        
        // Проверяем, находится ли пользователь внизу
        const isAtBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 10;
        
        if (isAtBottom) {
            // Если пользователь доскроллил до низа - возвращаем автоскролл
            isUserScrolling = false;
        }
        
        // Сбрасываем таймаут - через 3 секунды бездействия возвращаем автоскролл
        if (scrollTimeout) clearTimeout(scrollTimeout);
        scrollTimeout = setTimeout(() => {
            if (!isAtBottom && autoScrollLogs) {
                // Если пользователь не двигал скролл 3 секунды и он не внизу - ничего не делаем
                // Автоскролл вернётся только когда пользователь доскроллит вниз
            }
        }, 3000);
    });
}

function refreshLogScroll() {
    const container = document.getElementById('log-container');
    if (container && autoScrollLogs && !isUserScrolling) {
        container.scrollTop = container.scrollHeight;
        console.log('[LOG] Scroll refreshed');
    }
}

