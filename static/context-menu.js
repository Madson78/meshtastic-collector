// ==================== КОНТЕКСТНОЕ МЕНЮ УЗЛА ====================
// ПКМ по ID узла во вкладке «Узлы»: «Написать» и «Отправить трейс».

let nodeContextMenu = null;

function closeNodeContextMenu() {
    if (nodeContextMenu) {
        nodeContextMenu.remove();
        nodeContextMenu = null;
    }
}

function findPrivateChatItem(nodeId) {
    return Array.from(document.querySelectorAll('#private-chats-container .node-item'))
        .find(el => el.dataset.id === nodeId) || null;
}

// Открывает личный чат с узлом, даже если он скрыт поиском или фильтром offline.
function openChatWithNode(nodeId) {
    if (!nodeId) return;
    let element = findPrivateChatItem(nodeId);

    if (!element) {
        const searchInput = document.getElementById('private-chat-search');
        if (searchInput && searchInput.value) searchInput.value = '';
        privateChatSearch = '';

        const hideToggle = document.getElementById('hide-offline-toggle');
        if (hideToggle && hideToggle.checked) {
            hideToggle.checked = false;
            hideOffline = false;
        }

        updatePrivateChatsList();
        element = findPrivateChatItem(nodeId);
    }

    if (element) {
        selectDest(element);
    } else if (typeof showToast === 'function') {
        showToast({
            title: '💬 Личный чат',
            message: 'Не удалось открыть чат: узел не найден',
            type: 'warning',
            duration: 5000
        });
    }
}

async function requestNodeNeighborInfo(nodeId) {
    if (!nodeId) return null;
    try {
        const response = await fetch('/api/nodes/neighbor_info', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
            body: JSON.stringify({ node_id: nodeId }),
        });
        let data = {};
        try { data = await response.json(); } catch (e) {}
        if (!response.ok || !data.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }
        if (typeof showToast === 'function') {
            showToast({
                title: '📡 NeighborInfo',
                message: data.message || `Запрос отправлен узлу ${nodeId}`,
                type: 'success',
                duration: 4000,
            });
        }
        return data;
    } catch (e) {
        if (typeof showToast === 'function') {
            showToast({
                title: '📡 NeighborInfo',
                message: e.message || 'Не удалось отправить запрос',
                type: 'danger',
                duration: 5000,
            });
        }
        return null;
    }
}

function showNodeContextMenu(event, nodeId) {
    event.preventDefault();
    event.stopPropagation();
    closeNodeContextMenu();
    if (!nodeId) return;

    const menu = document.createElement('div');
    menu.className = 'node-context-menu';
    menu.innerHTML = `
        <div class="context-menu-item" data-action="message">✉️ Написать</div>
        <div class="context-menu-item" data-action="traceroute">📡 Отправить трейс</div>
        <div class="context-menu-item" data-action="neighborinfo">📡 Запросить соседей</div>
    `;

    menu.addEventListener('click', e => {
        const item = e.target.closest('.context-menu-item');
        if (!item) return;
        e.stopPropagation();
        closeNodeContextMenu();
        if (item.dataset.action === 'message') {
            openChatWithNode(nodeId);
        } else if (item.dataset.action === 'traceroute') {
            if (typeof sendTracerouteTo === 'function') sendTracerouteTo(nodeId);
        } else if (item.dataset.action === 'neighborinfo') {
            if (typeof requestNodeNeighborInfo === 'function') requestNodeNeighborInfo(nodeId);
        }
    });
    menu.addEventListener('contextmenu', e => e.preventDefault());

    document.body.appendChild(menu);

    // Не даём меню выйти за пределы окна
    const rect = menu.getBoundingClientRect();
    const x = Math.max(8, Math.min(event.clientX, window.innerWidth - rect.width - 8));
    const y = Math.max(8, Math.min(event.clientY, window.innerHeight - rect.height - 8));
    menu.style.left = `${x}px`;
    menu.style.top = `${y}px`;

    nodeContextMenu = menu;
}

// Закрытие меню по клику вне, Escape, скроллу и изменению окна
document.addEventListener('click', function(e) {
    if (nodeContextMenu && !nodeContextMenu.contains(e.target)) {
        closeNodeContextMenu();
    }
}, true);

document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape') closeNodeContextMenu();
});

window.addEventListener('resize', closeNodeContextMenu);
document.addEventListener('scroll', closeNodeContextMenu, true);

window.showNodeContextMenu = showNodeContextMenu;
window.openChatWithNode = openChatWithNode;
window.requestNodeNeighborInfo = requestNodeNeighborInfo;
