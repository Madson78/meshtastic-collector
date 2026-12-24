// ==================== Загрузка данных из API ====================
// ==================== ЗАГРУЗКА ДАННЫХ ====================
async function loadNodeChanges() {
    try {
        const r1 = await fetch('/api/nodes_with_changes');
        const pkiChanges = await r1.json();
        
        const r2 = await fetch('/api/node_name_changes');
        const nameChanges = await r2.json();
        
        nodeChanges = {};
        
        for (const node of pkiChanges) {
            if (!nodeChanges[node.node_id]) {
                nodeChanges[node.node_id] = {
                    change_count: 0,
                    changes: []
                };
            }
            nodeChanges[node.node_id].change_count += node.change_count || 0;
            nodeChanges[node.node_id].changes.push({
                type: 'pki',
                count: node.change_count || 0,
                status: node.status,
                last_seen: node.last_seen
            });
        }
        
        for (const change of nameChanges) {
            if (!nodeChanges[change.node_id]) {
                nodeChanges[change.node_id] = {
                    change_count: 0,
                    changes: []
                };
            }
            nodeChanges[change.node_id].change_count++;
            nodeChanges[change.node_id].changes.push({
                type: 'name',
                old_name: change.old_name_display,
                new_name: change.new_name_display,
                change_time: change.change_time
            });
            nodeChanges[change.node_id].last_change_time = change.change_time;
            nodeChanges[change.node_id].last_change_detail = `${change.old_name_display} → ${change.new_name_display}`;
        }
        
        allNodes.forEach(node => {
            if (nodeChanges[node.id]) {
                node.change_count = nodeChanges[node.id].change_count;
                node.last_change = nodeChanges[node.id].last_change_time;
                node.last_change_detail = nodeChanges[node.id].last_change_detail;
            } else {
                node.change_count = 0;
            }
        });
        
        updateNodeListDisplay();
        if (typeof updateNodesTable === 'function') updateNodesTable();
    } catch(e) {
        console.error('loadNodeChanges error:', e);
    }
}

async function loadUnreadCounts() {
    try {
        const r = await fetch('/api/unread', { cache: 'no-store' });
        const data = await r.json();
        unreadCounts = data;
        updateNodeListDisplay();
    } catch(e) {
        console.error('loadUnreadCounts error:', e);
    }
}

async function loadLastPrivateTimes() {
    try {
        const r = await fetch('/api/last_private_time', { cache: 'no-store' });
        lastPrivateTimes = await r.json();
        updatePrivateChatsList();
        updateNodeListDisplay();
    } catch(e) {
        console.error('loadLastPrivateTimes error:', e);
    }
}

async function loadNodes() {
    try {
        console.log('🔄 loadNodes: загрузка списка узлов...');
        
        const r = await fetch('/api/nodes');
        const nodes = await r.json();
        
        const validNodes = nodes.filter(n =>
            n.id && n.id !== null && n.id !== 'null' &&
            !(typeof isIgnoredServiceNode === 'function' && isIgnoredServiceNode(n.id))
        );
        
        const oldCount = allNodes.length;
        allNodes = validNodes;
        nodeMap = {};
        nodeDetails = {};
        nodePositions = {};
        
        validNodes.forEach(n => {
            nodeMap[n.id] = n.longName || n.id;
            nodeDetails[n.id] = {
                longName: n.longName || n.id,
                shortName: n.shortName || (n.id ? n.id.slice(-4) : '????'),
                lastSeen: n.lastSeen,
                role: n.role || 'CLIENT',
                hwModel: n.hwModel || '—',
                latitude: n.latitude,
                longitude: n.longitude,
                altitude: n.altitude,
                firmwareVersion: n.firmwareVersion,
                hopsAway: n.hopsAway,
                viaMqtt: !!n.viaMqtt
            };
            if (hasNodeValue(n.latitude) && hasNodeValue(n.longitude)) {
                nodePositions[n.id] = { lat: n.latitude, lon: n.longitude };
            }
            
            if (typeof window.updateNodeTelemetry === 'function') {
                window.updateNodeTelemetry(n.id, {
                    batteryLevel: n.batteryLevel,
                    voltage: n.voltage,
                    temperature: n.temperature,
                    humidity: n.humidity,
                    pressure: n.pressure,
                    channelUtilization: n.channelUtilization,
                    airUtilTx: n.airUtilTx,
                    snr: n.snr,
                    uptimeSeconds: n.uptimeSeconds,
                    hopsAway: n.hopsAway
                });
            }
        });
        
        console.log(`🔄 loadNodes: загружено ${allNodes.length} узлов (было ${oldCount})`);
        
        updatePrivateChatsList();
        if (typeof updateNodesTable === 'function') updateNodesTable();
        if (typeof initSortHandlers === 'function') initSortHandlers();
        if (typeof updateTraceSelect === 'function') {
            updateTraceSelect();
        }
        if (typeof updateNodeCount === 'function') {
            updateNodeCount();
        }
        
        const nodeCountSpan = document.getElementById('node-count');
        if (nodeCountSpan) {
            nodeCountSpan.textContent = allNodes.length;
        }
        
        await loadNodeChanges();
        updateGlobals();
    } catch(e) {
        console.error('loadNodes error:', e);
    }
}

