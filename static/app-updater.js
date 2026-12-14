// ==================== Вкладка управления обновлениями ====================

let updaterPollTimer = null;

const UPDATER_LABELS = {
    'idle': '—',
    'up_to_date': 'Актуальная версия',
    'update_available': 'Доступно обновление',
    'declined': 'Обновление отклонено',
    'updated': 'Обновлено (нужен перезапуск)',
    'rolled_back': 'Выполнен откат',
    'running': 'Выполняется...',
    'done': 'Готово',
    'error': 'Ошибка'
};

function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value || '—';
}

function renderUpdaterBackups(backups) {
    const tbody = document.getElementById('updater-backups');
    if (!tbody) return;
    if (!backups || backups.length === 0) {
        tbody.innerHTML = '<tr><td colspan="3" style="text-align:center;padding:24px;color:#6b7280;">Резервных копий пока нет</td></tr>';
        return;
    }
    tbody.innerHTML = backups.map(b => `
        <tr>
            <td><span class="chip">${escapeHtml(b.version || '?')}</span></td>
            <td>${escapeHtml(b.created_at || '')}</td>
            <td class="mono">${escapeHtml(b.name || '')}</td>
        </tr>
    `).join('');
}

function renderUpdaterStatus(data) {
    if (!data) return;
    setText('updater-current', data.current_version);
    setText('updater-latest', data.latest_version);
    setText('updater-checked', data.checked_at);
    setText('updater-auto', data.auto_update ? 'включено' : 'выключено');

    const statusEl = document.getElementById('updater-status');
    if (statusEl) {
        const status = data.status || 'idle';
        statusEl.textContent = UPDATER_LABELS[status] || status;
        statusEl.className = 'updater-badge badge-' + status;
    }

    const errorEl = document.getElementById('updater-error');
    if (errorEl) {
        if (data.error) {
            errorEl.textContent = '⚠️ ' + data.error;
            errorEl.style.display = 'block';
        } else {
            errorEl.style.display = 'none';
        }
    }

    const taskEl = document.getElementById('updater-task');
    const task = data.task || {};
    if (taskEl) {
        if (task.action) {
            taskEl.style.display = 'block';
            taskEl.textContent = `${task.running ? '⏳' : (task.status === 'error' ? '❌' : '✅')} ` +
                `${task.action}: ${task.status} — ${task.message || ''}`;
        } else {
            taskEl.style.display = 'none';
        }
    }

    const installBtn = document.getElementById('updater-install-btn');
    if (installBtn) installBtn.disabled = !data.update_available || task.running;

    const declineBtn = document.getElementById('updater-decline-btn');
    if (declineBtn) declineBtn.disabled = !data.update_available || task.running;

    renderUpdaterBackups(data.backups);
    return task.running;
}

async function loadUpdaterStatus() {
    try {
        const response = await fetch('/api/updater/status');
        const data = await response.json();
        return renderUpdaterStatus(data);
    } catch (e) {
        console.error('loadUpdaterStatus error:', e);
        const errorEl = document.getElementById('updater-error');
        if (errorEl) {
            errorEl.textContent = '⚠️ ' + e.message;
            errorEl.style.display = 'block';
        }
        return false;
    }
}

async function updaterAction(action) {
    try {
        const response = await fetch(`/api/updater/${action}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: '{}'
        });
        const result = await response.json();
        if (result.ok === false && result.error) {
            const errorEl = document.getElementById('updater-error');
            if (errorEl) {
                errorEl.textContent = '⚠️ ' + result.error;
                errorEl.style.display = 'block';
            }
            return;
        }
        await loadUpdaterStatus();
        if (result.task && result.task.running) {
            if (updaterPollTimer) clearInterval(updaterPollTimer);
            updaterPollTimer = setInterval(async () => {
                const running = await loadUpdaterStatus();
                if (!running && updaterPollTimer) {
                    clearInterval(updaterPollTimer);
                    updaterPollTimer = null;
                }
            }, 1500);
        }
    } catch (e) {
        console.error('updaterAction error:', e);
    }
}

window.loadUpdaterStatus = loadUpdaterStatus;
window.updaterAction = updaterAction;
