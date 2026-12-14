// ==================== Логи: вывод, очистка, автоскролл ====================
// ==================== ЛОГИ ====================
let autoScrollLogs = true;
let isUserScrolling = false;
let scrollTimeout = null;

function addLogEntry(logData, silent = false) {
    const container = document.getElementById('log-container');
    if (!container) return;
    
    // Убираем плейсхолдер если есть
    const placeholder = container.querySelector('.log-placeholder');
    if (placeholder) placeholder.remove();
    
    const level = logData.level || 'INFO';
    let message = logData.message || '';
    let timestampSource = logData.timestamp;

    // Некоторые модули печатают время прямо в тексте: «[2026-12-13T12:10:19] …»
    // или уже «[12.10.19 13.12.2026] …». Убираем дубль, а время берём из него,
    // если отдельного поля нет.
    const inlineTs = message.match(/^\[(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}|\d{2}\.\d{2}\.\d{2} \d{2}\.\d{2}\.\d{4})\]\s*/);
    if (inlineTs) {
        if (!timestampSource) timestampSource = inlineTs[1];
        message = message.slice(inlineTs[0].length);
    }

    const timestamp = formatDateTime(timestampSource || new Date());
    
    // Создаём элемент лога
    const logEntry = document.createElement('div');
    logEntry.className = 'log-entry';
    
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

