// ==================== МОДУЛЬ ТАБЛИЦЫ УЗЛОВ ====================
// Все функции, связанные с отображением таблицы узлов, сортировкой и удалением
// Зависит от глобальных переменных/функций, определённых в app.js и telemetry.js
//
// Версия 2.2 - добавлена функция обновления одной строки таблицы (точечное обновление)

// ==================== УПРАВЛЕНИЕ ВЫДЕЛЕНИЕМ УЗЛОВ ====================

function clearNodeSelection() {
    selectedNodes.clear();
    lastClickedNodeId = null;
    document.querySelectorAll('#nodes-table tr').forEach(row => {
        row.classList.remove('selected-row');
    });
    updateBatchActions();
}

function updateBatchActions() {
    const selectedCount = selectedNodes.size;
    const actionsDiv = document.getElementById('batch-actions-top');
    const selectedCountSpan = document.getElementById('selected-count-top');
    
    if (selectedCount > 0) {
        if (actionsDiv) {
            selectedCountSpan.innerHTML = `📌 Выбрано: ${selectedCount} узлов`;
            actionsDiv.style.display = 'flex';
            actionsDiv.style.alignItems = 'center';
        }
        addBatchActionButtons();
    } else {
        if (actionsDiv) actionsDiv.style.display = 'none';
    }
}

function toggleNodeSelection(nodeId, event) {
    const row = document.querySelector(`#nodes-table tr[data-node-id="${nodeId}"]`);
    if (!row) return;
    
    const selected = !selectedNodes.has(nodeId);
    if (selected) {
        selectedNodes.add(nodeId);
    } else {
        selectedNodes.delete(nodeId);
    }
    row.classList.toggle('selected-row', selected);
    lastClickedNodeId = nodeId;
    updateBatchActions();
}

function handleNodeRowClick(event, nodeId) {
    if (!event.ctrlKey) return;
    if (event.target.closest('button, a, input, label')) return;
    event.stopPropagation();
    toggleNodeSelection(nodeId, event);
}

// ==================== УДАЛЕНИЕ УЗЛОВ ====================
// Задачи удаления всех нод: их завершение уже показано в окне результата
// удаления, поэтому повторное окно со списком узлов не открываем.
const suppressedDeviceRemovalTasks = new Set();
// Пока идёт удаление всех нод, любые окна «Удаление с устройства» из WebSocket
// не показываем: результат уже показан в окне удаления.
let suppressAllDeviceRemovalDialogs = false;

function handleDeviceRemovalComplete(data) {
    console.log('Device removal completed:', data);

    const taskId = data && data.task_id;
    if (suppressAllDeviceRemovalDialogs || (taskId && suppressedDeviceRemovalTasks.has(taskId))) {
        if (taskId) suppressedDeviceRemovalTasks.delete(taskId);
        if (typeof loadNodes === 'function') {
            setTimeout(() => loadNodes(), 1000);
        }
        return;
    }
    
    const successCount = Object.values(data.results || {}).filter(r => r.success === true).length;
    const failCount = Object.values(data.results || {}).filter(r => r.success === false).length;
    const totalCount = Object.keys(data.results || {}).length;
    
    let detailsText = `✅ Успешно: ${successCount}\n❌ Ошибок: ${failCount}\n`;
    if (totalCount > 0) {
        detailsText += '\nРезультаты удаления с устройства:\n';
        for (const [nodeId, result] of Object.entries(data.results)) {
            const nodeName = getShortDisplayName(nodeId);
            if (result.success) {
                detailsText += `  ✅ ${nodeName} (${nodeId}) - ${result.message || 'успешно'}\n`;
            } else {
                detailsText += `  ❌ ${nodeName} (${nodeId}) - ${result.error || result.message || 'ошибка'}\n`;
            }
        }
    }
    
    if (data.reset_node_db) {
        detailsText = `♻️ NodeDB устройства сброшен одним вызовом.\n`;
        detailsText += data.reconnected ? '✅ Устройство переподключилось.\n' : '⚠️ Устройство ещё не переподключилось.\n';
    }

    showConfirmDialog({
        type: successCount > 0 && failCount === 0 ? 'success' : (successCount > 0 ? 'warning' : 'danger'),
        title: data.reset_node_db ? 'NodeDB сброшен' : 'Удаление с устройства',
        message: data.reset_node_db ? 'Устройство перезагружается' : `Завершено удаление узлов с устройства Meshtastic`,
        details: detailsText,
        confirmText: 'OK',
        cancelText: ''
    });
    
    if (typeof loadNodes === 'function') {
        setTimeout(() => loadNodes(), 1000);
    }
}

async function deleteSelectedNodes(removeFromDevice = true, skipConfirm = false, suppressCompletionDialog = false, clearStats = false, forceResetNodeDb = false, preserveFavorites = false) {
    const count = selectedNodes.size;
    if (count === 0) return;

    // Удаление всех нод подавляет лишнее окно завершения; обычное удаление
    // снова разрешает показ результата фоновой задачи.
    suppressAllDeviceRemovalDialogs = !!suppressCompletionDialog;
    
    if (!skipConfirm) {
        const nodeNames = [];
        for (const nodeId of selectedNodes) {
            const details = nodeDetails[nodeId];
            const shortName = details ? (details.shortName || nodeId.slice(-4)) : nodeId.slice(-4);
            const longName = details ? details.longName : nodeId;
            nodeNames.push(`${longName} (${shortName})`);
        }
        
        const nodeListText = nodeNames.slice(0, 10).join('\n  • ') + (nodeNames.length > 10 ? `\n  • ... и еще ${nodeNames.length - 10} узлов` : '');
        
        let title, warning, message, details;
        
        if (removeFromDevice) {
            title = 'Удаление узлов из БД и с устройства';
            warning = '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!';
            message = `Вы действительно хотите удалить ${count} узел(ов) из базы данных и с устройства Meshtastic?`;
            details = 'Будут удалены:\n- Информация об узлах из БД\n- Все сообщения от/к этим узлам\n- Позиции и телеметрия\n- Traceroute данные\n\n⚠️ Узлы будут также удалены из памяти устройства (в фоне).\nУдаление с устройства может занять некоторое время.';
        } else {
            title = 'Удаление узлов из БД (без удаления с устройства)';
            warning = '⚠️ ВНИМАНИЕ! Узлы останутся в памяти устройства!';
            message = `Вы действительно хотите удалить ${count} узел(ов) ТОЛЬКО из базы данных?`;
            details = 'Будут удалены:\n- Информация об узлах из БД\n- Все сообщения от/к этим узлам\n- Позиции и телеметрия\n- Traceroute данные\n\n⚠️ Узлы НЕ будут удалены с устройства. Они могут появиться снова при следующем сканировании.';
        }
        
        const confirmed = await showConfirmDialog({
            type: 'danger',
            title: title,
            warning: warning,
            message: message,
            chatName: nodeListText,
            details: details,
            confirmText: '🗑️ Да, удалить',
            cancelText: 'Отмена'
        });
        
        if (!confirmed) return;
    }
    
    const nodesToDelete = Array.from(selectedNodes);
    
    try {
        const response = await fetch('/api/nodes/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ 
                node_ids: nodesToDelete,
                remove_from_device: removeFromDevice,
                clear_stats: clearStats,
                force_reset_nodedb: forceResetNodeDb,
                preserve_favorites: preserveFavorites
            })
        });
        
        const result = await response.json();
        
        if (result.ok) {
            if (suppressCompletionDialog) {
                const taskId = result.task_id || (Array.isArray(result.task_ids) && result.task_ids[0]);
                if (taskId) suppressedDeviceRemovalTasks.add(String(taskId));
                (result.task_ids || []).forEach(id => suppressedDeviceRemovalTasks.add(String(id)));
            }
            const detailsResult = result.details || {};
            
            let messageText = `Удалено ${result.deleted_count || nodesToDelete.length} узлов из БД`;
            if (result.reset_node_db) {
                messageText += '\n\n♻️ Выбраны все узлы устройства: NodeDB сбрасывается одним вызовом.';
                messageText += '\nУстройство перезагрузится и переподключится автоматически.';
                if (result.local_node_kept) {
                    messageText += '\nЛокальный узел сохранён в БД.';
                }
            }
            if (removeFromDevice && result.device_removal_started) {
                if (result.async) {
                    messageText += `\n\n🔄 Удаление ${nodesToDelete.length} узлов с устройства запущено в фоне.`;
                    messageText += `\nTask ID: ${result.task_id || '?'}`;
                } else {
                    messageText += `\n\n🔄 Удаление с устройства выполнено.`;
                }
            } else if (removeFromDevice && !result.device_removal_started) {
                messageText += `\n\n⚠️ Удаление с устройства не было запущено (возможно, устройство не подключено).`;
            }
            if (result.stats_cleared) {
                messageText += `\n\n🧹 Статистика очищена.`;
            }
            if (result.preserved_favorites) {
                messageText += `\n\n⭐ Сохранено избранных узлов: ${result.preserved_favorites}.`;
            }
            
            await showConfirmDialog({
                type: 'success',
                title: 'Готово!',
                warning: '',
                message: messageText,
                details: `Узлов: ${detailsResult.nodes || nodesToDelete.length}\nСообщений: ${detailsResult.messages || 0}\nПакетов: ${detailsResult.packets || 0}\nПозиций: ${detailsResult.positions || 0}\nТелеметрии: ${detailsResult.telemetry || 0}\nTraceroute: ${detailsResult.traceroutes || 0}`,
                confirmText: 'OK',
                cancelText: ''
            });
            
            clearNodeSelection();
            if (typeof loadNodes === 'function') await loadNodes();
            if (typeof updateMessageCount === 'function') updateMessageCount();
            if (typeof loadMessages === 'function') await loadMessages();
            if (typeof loadTraceroutes === 'function') loadTraceroutes();
            if (typeof updateNodeCount === 'function') updateNodeCount();
            if (typeof loadUnreadCounts === 'function') loadUnreadCounts();
            if (clearStats) {
                if (typeof loadStats === 'function') loadStats();
                if (typeof loadNetworkStats === 'function') loadNetworkStats();
            }
            
            const currentDestId = typeof getCurrentDestination === 'function' ? getCurrentDestination() : null;
            if (selectedNodes.has(currentDestId) || nodesToDelete.includes(currentDestId)) {
                const broadcastItem = document.querySelector('#broadcast-container .broadcast');
                if (broadcastItem && typeof selectDest === 'function') {
                    selectDest(broadcastItem);
                }
            }
        } else {
            await showConfirmDialog({
                type: 'danger',
                title: 'Ошибка',
                warning: 'Не удалось удалить узлы',
                message: result.error || 'Неизвестная ошибка',
                confirmText: 'OK',
                cancelText: ''
            });
        }
    } catch(e) {
        console.error('Delete nodes error:', e);
        await showConfirmDialog({
            type: 'danger',
            title: 'Ошибка',
            warning: 'Не удалось удалить узлы',
            message: e.message,
            confirmText: 'OK',
            cancelText: ''
        });
    }
}

async function removeSelectedFromDevice() {
    const count = selectedNodes.size;
    if (count === 0) return;
    suppressAllDeviceRemovalDialogs = false;
    
    const nodeNames = [];
    for (const nodeId of selectedNodes) {
        const details = nodeDetails[nodeId];
        const shortName = details ? (details.shortName || nodeId.slice(-4)) : nodeId.slice(-4);
        const longName = details ? details.longName : nodeId;
        nodeNames.push(`${longName} (${shortName})`);
    }
    
    const nodeListText = nodeNames.slice(0, 10).join('\n  • ') + (nodeNames.length > 10 ? `\n  • ... и еще ${nodeNames.length - 10} узлов` : '');
    
    const confirmed = await showConfirmDialog({
        type: 'warning',
        title: 'Удаление узлов с устройства',
        warning: '⚠️ ВНИМАНИЕ!',
        message: `Вы действительно хотите удалить ${count} узел(ов) из памяти устройства Meshtastic?`,
        chatName: nodeListText,
        details: 'Узлы будут удалены из NodeDB устройства.\nПосле этого устройство перестанет пытаться с ними связываться.\n\n⚠️ Данные из базы данных коллектора НЕ будут удалены.\n⚠️ Это действие НЕЛЬЗЯ отменить!',
        confirmText: '🗑️ Да, удалить с устройства',
        cancelText: 'Отмена'
    });
    
    if (!confirmed) return;
    
    const nodesToDelete = Array.from(selectedNodes);
    let successCount = 0;
    let failCount = 0;
    const results = [];
    
    for (const nodeId of nodesToDelete) {
        try {
            const response = await fetch('/api/nodes/remove_from_device', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ node_id: nodeId })
            });
            
            const result = await response.json();
            
            if (result.success) {
                successCount++;
                results.push(`✅ ${getShortDisplayName(nodeId)} - ${result.message || 'успешно'}`);
            } else {
                failCount++;
                results.push(`❌ ${getShortDisplayName(nodeId)} - ${result.error || result.message || 'ошибка'}`);
            }
        } catch(e) {
            failCount++;
            results.push(`❌ ${getShortDisplayName(nodeId)} - ${e.message}`);
        }
    }
    
    await showConfirmDialog({
        type: successCount > 0 && failCount === 0 ? 'success' : (successCount > 0 ? 'warning' : 'danger'),
        title: 'Удаление с устройства',
        message: `Завершено удаление узлов с устройства`,
        details: `✅ Успешно: ${successCount}\n❌ Ошибок: ${failCount}\n\n${results.join('\n')}`,
        confirmText: 'OK',
        cancelText: ''
    });
    
    clearNodeSelection();
    if (typeof loadNodes === 'function') {
        setTimeout(() => loadNodes(), 1000);
    }
}

async function confirmDeleteSelected() {
    const count = selectedNodes.size;
    if (count === 0) return;
    
    const choice = await showConfirmDialog({
        type: 'warning',
        title: 'Удаление узлов',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: `Вы действительно хотите удалить ${count} выбранный(ых) узел(ов)?`,
        details: 'Выберите действие:\n\n✅ Удалить из БД и с устройства - полное удаление\n📌 Удалить только из БД - данные из БД будут удалены, но узлы останутся в памяти устройства\n🗑️ Удалить только с устройства - узлы будут удалены из памяти устройства, но данные в БД останутся',
        confirmText: '🗑️ Из БД и с устройства',
        cancelText: 'Отмена'
    });
    
    if (!choice) return;
    
    await deleteSelectedNodes(true);
}

async function confirmDeleteAllNodes() {
    const nodesToDelete = allNodes.filter(n => n.id !== myId);
    
    if (nodesToDelete.length === 0) {
        await showConfirmDialog({
            type: 'warning',
            title: 'Нет узлов для удаления',
            warning: '',
            message: 'Нет других узлов для удаления, кроме вашей ноды.',
            confirmText: 'OK',
            cancelText: ''
        });
        return;
    }
    
    const previousSelection = new Set(selectedNodes);
    selectedNodes.clear();
    for (const node of nodesToDelete) {
        selectedNodes.add(node.id);
    }

    const restoreSelection = () => {
        selectedNodes.clear();
        for (const id of previousSelection) {
            selectedNodes.add(id);
        }
        updateBatchActions();
    };

    const favorites = nodesToDelete.filter(n => !!n.favorite);
    if (favorites.length && typeof showChoiceDialog === 'function') {
        const favoriteNames = favorites.slice(0, 10).map(n => {
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            return `${n.longName || n.id} (${shortName})`;
        });
        if (favorites.length > 10) favoriteNames.push(`... и ещё ${favorites.length - 10}`);
        const favChoice = await showChoiceDialog({
            type: 'warning',
            title: 'Удаление всех узлов — избранные',
            warning: `⭐ Найдены избранные узлы: ${favorites.length}`,
            message: `Удалить все узлы (${nodesToDelete.length} шт.), кроме вашей ноды? Выберите, что сделать с избранными узлами:`,
            details: `Избранные узлы:\n  • ${favoriteNames.join('\n  • ')}\n\n` +
                '⭐ Сохранить избранные — избранные узлы останутся в базе и на устройстве, остальные будут удалены.\n' +
                '🗑️ Удалить избранные — будут удалены все узлы, включая избранные (сброс NodeDB).',
            choices: [
                { value: 'save', label: '⭐ Сохранить избранные', className: 'modal-btn-primary' },
                { value: 'delete', label: '🗑️ Удалить избранные', className: 'modal-btn-danger' },
                { value: 'cancel', label: 'Отмена', className: 'modal-btn-cancel' },
            ],
            cancelValue: 'cancel',
        });
        if (!favChoice || favChoice === 'cancel') {
            restoreSelection();
            return;
        }
        if (favChoice === 'save') {
            const favoriteIds = new Set(favorites.map(n => n.id));
            const nodesToDeleteWithoutFavorites = nodesToDelete.filter(n => !favoriteIds.has(n.id));
            if (nodesToDeleteWithoutFavorites.length === 0) {
                selectedNodes.clear();
                updateBatchActions();
                await showConfirmDialog({
                    type: 'warning',
                    title: 'Удаление всех узлов',
                    warning: '',
                    message: 'Кроме избранных узлов, других узлов для удаления нет. Избранные узлы сохранены.',
                    confirmText: 'OK',
                    cancelText: ''
                });
                return;
            }
            selectedNodes.clear();
            for (const node of nodesToDeleteWithoutFavorites) {
                selectedNodes.add(node.id);
            }
            await deleteSelectedNodes(true, true, true, true, false, true);
            return;
        }
        // Удалить все, включая избранные (с прежним сбросом NodeDB).
        await deleteSelectedNodes(true, true, true, true, true, false);
        return;
    }
    
    const choice = await showConfirmDialog({
        type: 'danger',
        title: 'Удаление всех узлов',
        warning: '⚠️ ВНИМАНИЕ! Это действие НЕЛЬЗЯ отменить!',
        message: `Вы действительно хотите удалить ВСЕ узлы (${nodesToDelete.length} шт.), кроме вашей ноды?`,
        details: 'Будут удалены из БД и с устройства:\n- Информация об узлах\n- Сообщения\n- Позиции и телеметрия\n- Traceroute данные\n\nУдаление с устройства выполняется в фоне и может занять время.',
        confirmText: '🗑️ Да, удалить все',
        cancelText: 'Отмена'
    });
    
    if (!choice) {
        restoreSelection();
        return;
    }
    
    await deleteSelectedNodes(true, true, true, true, true, false);
}

function addBatchActionButtons() {
    const actionsDiv = document.getElementById('batch-actions-top');
    if (!actionsDiv) return;
    
    if (actionsDiv.querySelector('.btn-device-remove')) return;
    
    const existingButtons = actionsDiv.querySelectorAll('.btn-device-remove, .btn-db-only');
    if (existingButtons.length === 0) {
        const deviceRemoveBtn = document.createElement('button');
        deviceRemoveBtn.className = 'btn-warning btn-device-remove';
        deviceRemoveBtn.innerHTML = '🗑️ С устройства';
        deviceRemoveBtn.title = 'Удалить выбранные узлы только с устройства (БД останется)';
        deviceRemoveBtn.style.background = '#fbbf24';
        deviceRemoveBtn.style.color = '#0a0e14';
        deviceRemoveBtn.style.padding = '6px 12px';
        deviceRemoveBtn.style.borderRadius = '6px';
        deviceRemoveBtn.style.border = 'none';
        deviceRemoveBtn.style.cursor = 'pointer';
        deviceRemoveBtn.style.fontWeight = '500';
        deviceRemoveBtn.onclick = () => removeSelectedFromDevice();
        
        const dbOnlyBtn = document.createElement('button');
        dbOnlyBtn.className = 'btn-secondary btn-db-only';
        dbOnlyBtn.innerHTML = '💾 Только из БД';
        dbOnlyBtn.title = 'Удалить выбранные узлы только из базы данных (устройство не трогать)';
        dbOnlyBtn.style.padding = '6px 12px';
        dbOnlyBtn.style.borderRadius = '6px';
        dbOnlyBtn.onclick = () => deleteSelectedNodes(false);
        
        const deleteBtn = actionsDiv.querySelector('.btn-danger');
        if (deleteBtn) {
            actionsDiv.insertBefore(dbOnlyBtn, deleteBtn);
            actionsDiv.insertBefore(deviceRemoveBtn, deleteBtn);
        } else {
            actionsDiv.appendChild(deviceRemoveBtn);
            actionsDiv.appendChild(dbOnlyBtn);
        }
    }
}

// ==================== СОРТИРОВКА УЗЛОВ ====================

function sortNodes(nodes, field, direction) {
    return [...nodes].sort((a, b) => {
        let aVal, bVal;
        
        switch(field) {
            case 'id':
                aVal = a.id || '';
                bVal = b.id || '';
                break;
            case 'name':
                aVal = (a.longName || a.id || '').toLowerCase();
                bVal = (b.longName || b.id || '').toLowerCase();
                break;
            case 'short':
                aVal = (a.shortName || '').toLowerCase();
                bVal = (b.shortName || '').toLowerCase();
                break;
            case 'role':
                aVal = (a.role || 'CLIENT').toLowerCase();
                bVal = (b.role || 'CLIENT').toLowerCase();
                break;
            case 'model':
                aVal = (a.hwModel || '').toLowerCase();
                bVal = (b.hwModel || '').toLowerCase();
                break;
            case 'coords':
                aVal = (a.latitude && a.longitude) ? `${a.latitude},${a.longitude}` : '';
                bVal = (b.latitude && b.longitude) ? `${b.latitude},${b.longitude}` : '';
                break;
            case 'battery':
                aVal = a.batteryLevel !== undefined ? a.batteryLevel : (a.voltage !== undefined ? a.voltage : -1);
                bVal = b.batteryLevel !== undefined ? b.batteryLevel : (b.voltage !== undefined ? b.voltage : -1);
                break;
            case 'temp':
                aVal = a.temperature !== undefined && a.temperature !== null ? a.temperature : -100;
                bVal = b.temperature !== undefined && b.temperature !== null ? b.temperature : -100;
                break;
            case 'humidity':
                aVal = a.humidity !== undefined && a.humidity !== null ? a.humidity : -1;
                bVal = b.humidity !== undefined && b.humidity !== null ? b.humidity : -1;
                break;
            case 'utilization':
                aVal = a.channelUtilization !== undefined && a.channelUtilization !== null ? a.channelUtilization : -1;
                bVal = b.channelUtilization !== undefined && b.channelUtilization !== null ? b.channelUtilization : -1;
                break;
            case 'snr':
                aVal = a.snr !== undefined && a.snr !== null ? a.snr : -100;
                bVal = b.snr !== undefined && b.snr !== null ? b.snr : -100;
                break;
            case 'hops':
                aVal = (a.hopsAway !== undefined && a.hopsAway !== null) ? a.hopsAway : 999;
                bVal = (b.hopsAway !== undefined && b.hopsAway !== null) ? b.hopsAway : 999;
                break;
            case 'lastseen':
                aVal = a.lastSeen ? new Date(a.lastSeen).getTime() : 0;
                bVal = b.lastSeen ? new Date(b.lastSeen).getTime() : 0;
                break;
            case 'changed':
                const aChanges = nodeChanges[a.id] ? nodeChanges[a.id].change_count : 0;
                const bChanges = nodeChanges[b.id] ? nodeChanges[b.id].change_count : 0;
                aVal = aChanges;
                bVal = bChanges;
                break;
            default:
                aVal = a.lastSeen ? new Date(a.lastSeen).getTime() : 0;
                bVal = b.lastSeen ? new Date(b.lastSeen).getTime() : 0;
        }
        
        if (direction === 'asc') {
            return aVal > bVal ? 1 : (aVal < bVal ? -1 : 0);
        } else {
            return aVal < bVal ? 1 : (aVal > bVal ? -1 : 0);
        }
    });
}

// ==================== ОБНОВЛЕНИЕ ОДНОЙ СТРОКИ ТАБЛИЦЫ ====================

// Обновление одной строки в таблице узлов (без перерисовки всей таблицы)
function updateNodeInTable(nodeId) {
    const row = document.querySelector(`#nodes-table tr[data-node-id="${nodeId}"]`);
    if (!row) return;
    
    const node = window.allNodes ? window.allNodes.find(n => n.id === nodeId) : null;
    if (!node) return;
    
    const shortName = node.shortName || (nodeId ? nodeId.slice(-4) : '????');
    const displayName = node.longName ? `${node.longName} (${shortName})` : nodeId;
    const role = node.role || 'CLIENT';
    const coords = (node.latitude && node.longitude) ? `${node.latitude.toFixed(5)}°, ${node.longitude.toFixed(5)}°` : '—';
    
    const batteryHtml = typeof window.getBatteryHtml === 'function' ? window.getBatteryHtml(node) : '—';
    const tempHtml = typeof window.getTemperatureHtml === 'function' ? window.getTemperatureHtml(node) : '—';
    const humidityHtml = typeof window.getHumidityHtml === 'function' ? window.getHumidityHtml(node) : '—';
    const utilHtml = typeof window.getUtilizationHtml === 'function' ? window.getUtilizationHtml(node) : '—';
    const snrHtml = typeof window.getSnrHtml === 'function' ? window.getSnrHtml(node) : '—';
    const hopsHtml = (node.hopsAway !== undefined && node.hopsAway !== null)
        ? (node.hopsAway === 0 ? '<span class="green">прямое</span>' : escapeHtml(String(node.hopsAway)))
        : '—';
    
    const online = typeof isOnline === 'function' ? isOnline(node.lastSeen) : false;
    const lastSeenText = typeof ago === 'function' ? ago(node.lastSeen) : (node.lastSeen || 'никогда');
    
    // Получаем все ячейки
    const cells = row.cells;
    
    // Обновляем ячейки (индексы соответствуют заголовкам таблицы)
    const isSelected = window.selectedNodes ? window.selectedNodes.has(nodeId) : false;
    if (cells[0]) cells[0].innerHTML = `<span class="mono blue">${escapeHtml(nodeId)}</span>`;
    if (cells[1]) cells[1].innerHTML = escapeHtml(displayName);
    if (cells[2]) cells[2].innerHTML = `<span class="chip">${escapeHtml(shortName)}</span>`;
    if (cells[3]) cells[3].innerHTML = getRoleBadge(role);
    if (cells[4]) cells[4].innerHTML = escapeHtml(node.hwModel || '—');
    if (cells[5]) cells[5].innerHTML = coords;
    if (cells[6]) cells[6].innerHTML = batteryHtml;
    if (cells[7]) cells[7].innerHTML = tempHtml;
    if (cells[8]) cells[8].innerHTML = humidityHtml;
    if (cells[9]) cells[9].innerHTML = utilHtml;
    if (cells[10]) cells[10].innerHTML = snrHtml;
    if (cells[11]) cells[11].innerHTML = hopsHtml;
    if (cells[12]) {
        cells[12].className = online ? 'green' : 'muted';
        cells[12].innerHTML = lastSeenText;
    }
    
    // Обновляем ячейку с изменениями
    const changeInfo = window.nodeChanges ? window.nodeChanges[nodeId] : null;
    const changeCount = changeInfo ? changeInfo.change_count : 0;
    if (cells[13]) {
        if (changeCount > 0) {
            const changes = changeInfo?.changes || [];
            const changeDetails = changes.map(c => {
                if (c.type === 'name') {
                    const timeStr = c.change_time ? formatDateTime(c.change_time) : '?';
                    return `📝 Переименован: ${c.old_name} → ${c.new_name} (${timeStr})`;
                } else if (c.type === 'pki') {
                    return `🔐 PKI изменён (${c.count} раз), ${pkiStatusLabel(c.status, true)}`;
                }
                return '';
            }).filter(d => d).join('\n');
            cells[13].className = 'red';
            cells[13].innerHTML = `<span class="change-indicator" style="display:inline-block; margin-left:6px; cursor:help;" title="${escapeHtml(changeDetails)}"></span> 🔴 ${changeCount}`;
        } else {
            cells[13].className = 'muted';
            cells[13].innerHTML = '—';
        }
    }
    
    // Обновляем класс выделения
    if (isSelected) {
        row.classList.add('selected-row');
    } else {
        row.classList.remove('selected-row');
    }
}

// ==================== ПОЛНАЯ ПЕРЕРИСОВКА ТАБЛИЦЫ ====================

function updateNodesTable() {
    const sourceNodes = typeof applyNodeFilters === 'function'
        ? applyNodeFilters(allNodes)
        : allNodes;
    const sortedNodes = sortNodes(sourceNodes, currentSort.field, currentSort.direction);
    
    const nodesTable = document.getElementById('nodes-table');
    if (nodesTable) {
        nodesTable.innerHTML = sortedNodes.map(n => {
            if (!n.id) return '';
            const shortName = n.shortName || (n.id ? n.id.slice(-4) : '????');
            const displayName = n.longName ? `${n.longName} (${shortName})` : n.id;
            const role = n.role || 'CLIENT';
            const coords = (n.latitude && n.longitude) ? `${n.latitude.toFixed(5)}°, ${n.longitude.toFixed(5)}°` : '—';
            
            const batteryHtml = typeof window.getBatteryHtml === 'function' 
                ? window.getBatteryHtml(n) 
                : '—';
            
            const tempHtml = typeof window.getTemperatureHtml === 'function' 
                ? window.getTemperatureHtml(n) 
                : '—';
            
            const humidityHtml = typeof window.getHumidityHtml === 'function' 
                ? window.getHumidityHtml(n) 
                : '—';
            
            const utilHtml = typeof window.getUtilizationHtml === 'function' 
                ? window.getUtilizationHtml(n) 
                : '—';
            
            const snrHtml = typeof window.getSnrHtml === 'function' 
                ? window.getSnrHtml(n) 
                : '—';
            
            const hopsHtml = (n.hopsAway !== undefined && n.hopsAway !== null)
                ? (n.hopsAway === 0 ? '<span class="green">прямое</span>' : escapeHtml(String(n.hopsAway)))
                : '—';
            
            const changeInfo = nodeChanges[n.id];
            const changeCount = changeInfo ? changeInfo.change_count : 0;
            let changeDisplay = '—';
            let changeTooltip = '';
            
            if (changeCount > 0) {
                const changes = changeInfo?.changes || [];
                const changeDetails = changes.map(c => {
                    if (c.type === 'name') {
                        const timeStr = c.change_time ? formatDateTime(c.change_time) : '?';
                        return `📝 Переименован: ${c.old_name} → ${c.new_name} (${timeStr})`;
                    } else if (c.type === 'pki') {
                        return `🔐 PKI изменён (${c.count} раз), ${pkiStatusLabel(c.status, true)}`;
                    }
                    return '';
                }).filter(d => d).join('\n');
                
                changeTooltip = changeDetails || `${changeCount} изменение(ий)`;
                changeDisplay = `<span class="change-indicator" style="display:inline-block; margin-left:6px; cursor:help;" title="${escapeHtml(changeTooltip)}"></span> 🔴 ${changeCount}`;
            }
            
            const isSelected = selectedNodes.has(n.id);
            
            return `
                <tr data-node-id="${escapeHtmlAttr(n.id)}" class="${isSelected ? 'selected-row' : ''}" onclick="handleNodeRowClick(event, '${escapeJsString(n.id)}')">
                    <td class="mono blue node-id-cell" title="ПКМ — действия с узлом" oncontextmenu="showNodeContextMenu(event, '${escapeJsString(n.id)}')">${escapeHtml(n.id)}</td>
                    <td>${escapeHtml(displayName)}</td>
                    <td><span class="chip">${escapeHtml(shortName)}</span></td>
                    <td>${getRoleBadge(role)}</td>
                    <td class="muted">${escapeHtml(n.hwModel || '—')}</td>
                    <td class="coord">${coords}</td>
                    <td>${batteryHtml}</td>
                    <td>${tempHtml}</td>
                    <td>${humidityHtml}</td>
                    <td>${utilHtml}</td>
                    <td>${snrHtml}</td>
                    <td>${hopsHtml}</td>
                    <td class="${isOnline(n.lastSeen) ? 'green' : 'muted'}">${ago(n.lastSeen)}</td>
                    <td class="${changeCount > 0 ? 'red' : 'muted'}">${changeDisplay}</td>
                    <td>
                        <button class="node-flag-btn ${n.favorite ? 'is-active' : ''}" title="Избранное" onclick="toggleNodeFlag('${escapeJsString(n.id)}', 'favorite', event)">⭐</button>
                        <button class="node-flag-btn ${n.ignored ? 'is-active' : ''}" title="Игнорируемый" onclick="toggleNodeFlag('${escapeJsString(n.id)}', 'ignored', event)">🚫</button>
                        <button class="btn-details" onclick="showNodeDetails('${escapeJsString(n.id)}', event)" title="Детальная информация">📋</button>
                        <button class="btn-refresh-node" onclick="event.stopPropagation(); window.refreshNodeInfo('${escapeJsString(n.id)}', false, this)" title="Запросить NodeInfo у узла">🔄 Обновить</button>
                    </td>
                </tr>
            `;
        }).join('');
    }
    
    const headers = document.querySelectorAll('#nodes-table-container th');
    headers.forEach(th => {
        const field = th.dataset.sort;
        th.classList.remove('sort-active', 'sort-asc', 'sort-desc');
        if (field === currentSort.field) {
            th.classList.add('sort-active', currentSort.direction === 'asc' ? 'sort-asc' : 'sort-desc');
        }
    });
    
    updateBatchActions();
}

function setSort(field) {
    if (currentSort.field === field) {
        currentSort.direction = currentSort.direction === 'asc' ? 'desc' : 'asc';
    } else {
        currentSort.field = field;
        currentSort.direction = 'desc';
    }
    updateNodesTable();
}

function initSortHandlers() {
    const headers = document.querySelectorAll('#nodes-table-container th');
    headers.forEach(th => {
        if (th._sortHandler) {
            th.removeEventListener('click', th._sortHandler);
        }
        const handler = () => {
            if (th.dataset.sort) setSort(th.dataset.sort);
        };
        th._sortHandler = handler;
        th.addEventListener('click', handler);
    });
}

// ==================== ПРИНУДИТЕЛЬНОЕ ОБНОВЛЕНИЕ ТАБЛИЦЫ ====================

function forceRefreshNodesTable() {
    console.log('🔄 Принудительное обновление таблицы узлов');
    if (typeof updateNodesTable === 'function') {
        updateNodesTable();
    }
    if (typeof updatePrivateChatsList === 'function') {
        updatePrivateChatsList();
    }
    if (typeof updateNodeListDisplay === 'function') {
        updateNodeListDisplay();
    }
    if (typeof updateTraceSelect === 'function') {
        updateTraceSelect();
    }
    if (typeof updateNodeCount === 'function') {
        updateNodeCount();
    }
}

// ==================== ИНИЦИАЛИЗАЦИЯ МОДУЛЯ ====================
window.clearNodeSelection = clearNodeSelection;
window.updateBatchActions = updateBatchActions;
window.toggleNodeSelection = toggleNodeSelection;
window.handleNodeRowClick = handleNodeRowClick;
window.confirmDeleteSelected = confirmDeleteSelected;
window.confirmDeleteAllNodes = confirmDeleteAllNodes;
window.deleteSelectedNodes = deleteSelectedNodes;
window.removeSelectedFromDevice = removeSelectedFromDevice;
window.handleDeviceRemovalComplete = handleDeviceRemovalComplete;
window.sortNodes = sortNodes;
window.updateNodesTable = updateNodesTable;
window.updateNodeInTable = updateNodeInTable;
window.setSort = setSort;
window.initSortHandlers = initSortHandlers;
window.forceRefreshNodesTable = forceRefreshNodesTable;
