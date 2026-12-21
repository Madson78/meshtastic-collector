// Кнопка «Отправить публичный ключ» в личном чате.
// Повторяет Android sendSharedContact: передаёт локальной прошивке
// SharedContact(nodes public key), чтобы DM снова могли шифроваться PKI.
(function () {
    function currentPrivateNodeId() {
        let dest = '';
        try {
            if (typeof getCurrentDestination === 'function') dest = getCurrentDestination();
        } catch (e) {}
        if (!dest && typeof window.currentDest === 'string') dest = window.currentDest;
        return (typeof dest === 'string' && dest.startsWith('!')) ? dest : '';
    }

    function updateSendPublicKeyButton() {
        const btn = document.getElementById('send-public-key-btn');
        if (!btn) return;
        const nodeId = currentPrivateNodeId();
        btn.style.display = nodeId ? '' : 'none';
        btn.disabled = !nodeId;
    }

    async function sendPublicKeyToDevice() {
        const nodeId = currentPrivateNodeId();
        const btn = document.getElementById('send-public-key-btn');
        if (!nodeId) {
            if (typeof showToast === 'function') showToast('Кнопка доступна только в личном чате', 'error');
            return;
        }
        if (btn) {
            btn.disabled = true;
            btn.dataset.oldText = btn.textContent;
            btn.textContent = '⏳ Отправка...';
        }
        try {
            const resp = await fetch('/api/nodes/shared_contact', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ node_id: nodeId })
            });
            let data = {};
            try { data = await resp.json(); } catch (e) {}
            if (resp.ok && data.ok) {
                if (typeof showToast === 'function') showToast(data.message || 'Публичный ключ отправлен устройству', 'success');
            } else {
                if (typeof showToast === 'function') showToast(data.error || data.message || 'Не удалось отправить публичный ключ', 'error');
            }
        } catch (e) {
            if (typeof showToast === 'function') showToast('Нет связи с коллектором', 'error');
        } finally {
            if (btn) {
                btn.textContent = btn.dataset.oldText || '🔑 Отправить публичный ключ';
                delete btn.dataset.oldText;
            }
            updateSendPublicKeyButton();
        }
    }

    window.updateSendPublicKeyButton = updateSendPublicKeyButton;
    window.sendPublicKeyToDevice = sendPublicKeyToDevice;

    document.addEventListener('DOMContentLoaded', function () {
        const title = document.getElementById('chat-title');
        if (title && window.MutationObserver) {
            new MutationObserver(updateSendPublicKeyButton).observe(title, {
                childList: true, subtree: true, characterData: true
            });
        }
        document.addEventListener('click', function () {
            setTimeout(updateSendPublicKeyButton, 0);
        }, true);
        updateSendPublicKeyButton();
    });
})();
