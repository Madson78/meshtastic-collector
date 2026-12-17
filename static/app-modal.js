// ==================== Модальное окно подтверждения ====================
// ==================== МОДАЛЬНОЕ ОКНО ====================
function showChoiceDialog(options) {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        const container = document.createElement('div');
        container.className = 'modal-container';

        const type = options.type || 'warning';
        const iconHtml = type === 'danger' ? '⚠️' : (type === 'success' ? '✅' : '⚡');
        const choices = Array.isArray(options.choices) ? options.choices : [];
        const buttonsHtml = choices.map((choice, index) => {
            const cls = choice.className || 'modal-btn modal-btn-secondary';
            const value = escapeHtml(choice.value == null ? '' : String(choice.value));
            return `<button class="modal-btn ${cls}" data-choice-index="${index}" data-choice-value="${value}">${escapeHtml(choice.label || '')}</button>`;
        }).join('');

        container.innerHTML = `
            <div class="modal-header">
                <h3>
                    <span class="modal-icon">${iconHtml}</span>
                    <span>${escapeHtml(options.title || 'Подтверждение')}</span>
                </h3>
            </div>
            <div class="modal-body">
                ${options.warning ? `<div class="modal-warning">${escapeHtml(options.warning)}</div>` : ''}
                <div class="modal-message">${escapeHtml(options.message || '')}</div>
                ${options.chatName ? `<div class="modal-chat-name">${escapeHtml(options.chatName)}</div>` : ''}
                ${options.details ? `<div class="modal-details" style="white-space: pre-wrap;">${escapeHtml(options.details)}</div>` : ''}
            </div>
            <div class="modal-footer">
                ${buttonsHtml}
            </div>
        `;
        overlay.appendChild(container);
        document.body.appendChild(overlay);

        const close = (result) => {
            document.removeEventListener('keydown', onEsc);
            overlay.remove();
            resolve(result);
        };
        const buttons = container.querySelectorAll('[data-choice-index]');
        buttons.forEach(btn => {
            btn.onclick = () => {
                const idx = Number(btn.getAttribute('data-choice-index'));
                const choice = choices[idx];
                close(choice ? choice.value : null);
            };
        });
        overlay.onclick = (e) => {
            if (e.target === overlay) close(options.cancelValue != null ? options.cancelValue : null);
        };
        const onEsc = (e) => {
            if (e.key === 'Escape') {
                close(options.cancelValue != null ? options.cancelValue : null);
            }
        };
        document.addEventListener('keydown', onEsc);
    });
}

function showConfirmDialog(options) {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        
        const container = document.createElement('div');
        container.className = 'modal-container';
        
        let iconHtml = '';
        let buttonClass = 'modal-btn-danger';
        let buttonText = options.confirmText || 'Да, очистить';
        
        if (options.type === 'danger') {
            iconHtml = '⚠️';
            buttonClass = 'modal-btn-danger';
        } else if (options.type === 'success') {
            iconHtml = '✅';
            buttonClass = 'modal-btn-primary';
            buttonText = options.confirmText || 'OK';
        } else if (options.type === 'warning') {
            iconHtml = '⚡';
            buttonClass = 'modal-btn-warning';
            buttonText = options.confirmText || 'Продолжить';
        } else {
            iconHtml = '❓';
            buttonClass = 'modal-btn-primary';
        }
        
        container.innerHTML = `
            <div class="modal-header">
                <h3>
                    <span class="modal-icon">${iconHtml}</span>
                    <span>${escapeHtml(options.title || 'Подтверждение')}</span>
                </h3>
            </div>
            <div class="modal-body">
                ${options.warning ? `<div class="modal-warning">${escapeHtml(options.warning)}</div>` : ''}
                <div class="modal-message">${escapeHtml(options.message || 'Вы уверены?')}</div>
                ${options.chatName ? `<div class="modal-chat-name">${escapeHtml(options.chatName)}</div>` : ''}
                ${options.details ? `<div class="modal-details" style="white-space: pre-wrap;">${escapeHtml(options.details)}</div>` : ''}
            </div>
            <div class="modal-footer">
                ${options.cancelText !== undefined && options.cancelText !== '' ? `<button class="modal-btn modal-btn-cancel" id="modal-cancel">${escapeHtml(options.cancelText)}</button>` : ''}
                <button class="modal-btn ${buttonClass}" id="modal-confirm">${escapeHtml(buttonText)}</button>
            </div>
        `;
        
        overlay.appendChild(container);
        document.body.appendChild(overlay);
        
        const confirmBtn = container.querySelector('#modal-confirm');
        const cancelBtn = container.querySelector('#modal-cancel');
        
        const close = (result) => {
            document.removeEventListener('keydown', onEsc);
            overlay.remove();
            resolve(result);
        };
        
        confirmBtn.onclick = () => close(true);
        if (cancelBtn) cancelBtn.onclick = () => close(false);
        
        overlay.onclick = (e) => {
            if (e.target === overlay) close(false);
        };
        
        const onEsc = (e) => {
            if (e.key === 'Escape') {
                close(false);
                document.removeEventListener('keydown', onEsc);
            }
        };
        document.addEventListener('keydown', onEsc);
    });
}

