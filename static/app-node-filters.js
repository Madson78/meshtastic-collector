// ==================== Фильтры таблицы узлов ====================

const NODE_FILTER_DEFAULTS = {
    search: '',
    favorite: 'all',
    ignored: 'all',
    seen: 'all',
    hops: 'all',
    snr: 'all'
};

let nodeFilters = { ...NODE_FILTER_DEFAULTS };

const SEEN_INTERVALS_MS = {
    '1h': 60 * 60 * 1000,
    '24h': 24 * 60 * 60 * 1000,
    '7d': 7 * 24 * 60 * 60 * 1000,
    '30d': 30 * 24 * 60 * 60 * 1000
};

function readNodeFilters() {
    const search = document.getElementById('node-filter-search');
    const favorite = document.getElementById('node-filter-favorite');
    const ignored = document.getElementById('node-filter-ignored');
    const seen = document.getElementById('node-filter-seen');
    const hops = document.getElementById('node-filter-hops');
    const snr = document.getElementById('node-filter-snr');

    nodeFilters = {
        search: (search ? search.value : '').trim().toLowerCase(),
        favorite: favorite ? favorite.value : 'all',
        ignored: ignored ? ignored.value : 'all',
        seen: seen ? seen.value : 'all',
        hops: hops ? hops.value : 'all',
        snr: snr ? snr.value : 'all'
    };
    return nodeFilters;
}

function onNodeFilterChange() {
    readNodeFilters();
    if (typeof updateNodesTable === 'function') updateNodesTable();
}

function resetNodeFilters() {
    const ids = {
        search: 'node-filter-search',
        favorite: 'node-filter-favorite',
        ignored: 'node-filter-ignored',
        seen: 'node-filter-seen',
        hops: 'node-filter-hops',
        snr: 'node-filter-snr'
    };
    Object.keys(ids).forEach(key => {
        const el = document.getElementById(ids[key]);
        if (el) el.value = NODE_FILTER_DEFAULTS[key];
    });
    onNodeFilterChange();
}

function applyNodeFilters(nodes) {
    readNodeFilters();
    const now = Date.now();
    const result = nodes.filter(node => {
        if (!node.id) return false;

        if (nodeFilters.search) {
            const haystack = `${node.longName || ''} ${node.shortName || ''} ${node.id}`.toLowerCase();
            if (!haystack.includes(nodeFilters.search)) return false;
        }

        if (nodeFilters.favorite === 'only' && !node.favorite) return false;
        if (nodeFilters.favorite === 'exclude' && node.favorite) return false;
        if (nodeFilters.ignored === 'only' && !node.ignored) return false;
        if (nodeFilters.ignored === 'exclude' && node.ignored) return false;

        if (nodeFilters.seen !== 'all') {
            const interval = SEEN_INTERVALS_MS[nodeFilters.seen];
            if (!interval || !node.lastSeen) return false;
            const seenAt = new Date(node.lastSeen).getTime();
            if (isNaN(seenAt) || now - seenAt > interval) return false;
        }

        if (nodeFilters.hops !== 'all') {
            if (node.hopsAway === null || node.hopsAway === undefined) return false;
            if (node.hopsAway > Number(nodeFilters.hops)) return false;
        }

        if (nodeFilters.snr !== 'all') {
            if (node.snr === null || node.snr === undefined) return false;
            if (node.snr < Number(nodeFilters.snr)) return false;
        }

        return true;
    });

    const countEl = document.getElementById('node-filter-count');
    if (countEl) {
        countEl.textContent = `Показано ${result.length} из ${nodes.length}`;
    }
    return result;
}

async function toggleNodeFlag(nodeId, flag, event) {
    if (event) {
        event.stopPropagation();
        event.preventDefault();
    }
    const node = allNodes.find(n => n.id === nodeId);
    if (!node || (flag !== 'favorite' && flag !== 'ignored')) return;

    const previous = !!node[flag];
    node[flag] = !previous;
    if (typeof updateNodesTable === 'function') updateNodesTable();
    if (typeof updatePrivateChatsList === 'function') updatePrivateChatsList();

    try {
        const response = await fetch('/api/nodes/flag', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({node_id: nodeId, flag: flag, value: node[flag]})
        });
        const result = await response.json();
        if (!result.ok) throw new Error(result.error || 'save failed');
        if (typeof updatePrivateChatsList === 'function') updatePrivateChatsList();
    } catch (e) {
        console.error('toggleNodeFlag error:', e);
        node[flag] = previous;
        if (typeof updateNodesTable === 'function') updateNodesTable();
        if (typeof updatePrivateChatsList === 'function') updatePrivateChatsList();
    }
}

window.onNodeFilterChange = onNodeFilterChange;
window.resetNodeFilters = resetNodeFilters;
window.applyNodeFilters = applyNodeFilters;
window.toggleNodeFlag = toggleNodeFlag;
