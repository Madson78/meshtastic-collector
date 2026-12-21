// Тест: после «Удалить все ноды» не показывается повторное окно со списком.
// Запуск: node tests/test_delete_all_dialog.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const source = fs.readFileSync(path.resolve(__dirname, '..', 'static', 'nodes_table.js'), 'utf8');

function makeSandbox() {
    const dialogs = [];
    const reloads = [];
    const sandbox = {
        console: { log() {}, error() {}, warn() {} },
        window: {},
        document: {
            getElementById: () => null,
            querySelector: () => null,
            querySelectorAll: () => [],
            createElement: () => ({ classList: { add() {}, remove() {}, toggle() {} }, style: {} }),
        },
        setTimeout: (fn) => { fn(); return 0; },
        showConfirmDialog: (opts) => { dialogs.push(opts); return Promise.resolve(true); },
        getShortDisplayName: id => id,
        loadNodes: () => reloads.push(1),
        selectedNodes: new Set(),
        nodeDetails: {},
        allNodes: [],
        myId: '!me',
        updateBatchActions: () => {},
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox, { filename: 'nodes_table.js' });
    return { sandbox, dialogs, reloads };
}

// 1. Завершение задачи удаления всех нод не показывает окно со списком.
{
    const { sandbox, dialogs, reloads } = makeSandbox();
    vm.runInContext("suppressedDeviceRemovalTasks.add('task-1')", sandbox);
    sandbox.handleDeviceRemovalComplete({
        task_id: 'task-1',
        reset_node_db: true,
        reconnected: true,
        results: { '!aaa': { success: true, message: 'ok' }, '!bbb': { success: true, message: 'ok' } },
    });
    assert.strictEqual(dialogs.length, 0, 'лишнее окно после удаления всех нод не должно открываться');
    assert.strictEqual(reloads.length, 1, 'список узлов должен обновиться');
}

// 2. Обычное асинхронное удаление выбранных узлов по-прежнему показывает результат.
{
    const { sandbox, dialogs } = makeSandbox();
    sandbox.handleDeviceRemovalComplete({
        task_id: 'task-2',
        results: { '!aaa': { success: true, message: 'ok' } },
    });
    assert.strictEqual(dialogs.length, 1, 'для обычного удаления окно результата остаётся');
    assert.ok(dialogs[0].details.includes('!aaa'));
}

// 2b. После удаления всех нод окно завершения не показывается даже без task_id.
{
    const { sandbox, dialogs } = makeSandbox();
    vm.runInContext('suppressAllDeviceRemovalDialogs = true', sandbox);
    sandbox.handleDeviceRemovalComplete({
        results: { '!aaa': { success: true, message: 'ok' }, '!bbb': { success: true } },
    });
    assert.strictEqual(dialogs.length, 0, 'второе окно после удаления всех нод не должно открываться');
}

// 3. Удаление всех нод помечает task_id для подавления окна.
{
    const { sandbox, dialogs } = makeSandbox();
    sandbox.selectedNodes = new Set(['!aaa', '!bbb']);
    let capturedBody = null;
    sandbox.fetch = (url, opts) => {
        capturedBody = JSON.parse(opts.body);
        return Promise.resolve({
            json: () => Promise.resolve({
                ok: true, deleted_count: 2, reset_node_db: true, device_removal_started: true,
                async: true, task_id: 'task-reset', local_node_kept: true, stats_cleared: true,
                details: { nodes: 2, messages: 0, packets: 5, positions: 0, telemetry: 5, traceroutes: 0 },
            }),
        });
    };
    sandbox.loadMessages = () => Promise.resolve();
    sandbox.updateMessageCount = () => {};
    sandbox.loadTraceroutes = () => {};
    sandbox.updateNodeCount = () => {};
    sandbox.loadUnreadCounts = () => {};

    sandbox.deleteSelectedNodes(true, true, true, true, true).then(() => {
        assert.strictEqual(capturedBody.clear_stats, true, 'запрос удаления всех нод должен очищать статистику');
        assert.strictEqual(capturedBody.force_reset_nodedb, true, 'удаление всех нод должно использовать --reset-nodedb');
        assert.strictEqual(dialogs.length, 1, 'окно о завершении удаления из БД остаётся');
        assert.ok(dialogs[0].message.includes('Удалено 2 узлов'));
        assert.ok(dialogs[0].message.includes('Статистика очищена'));
        const suppressed = vm.runInContext("suppressedDeviceRemovalTasks.has('task-reset')", sandbox);
        assert.ok(suppressed, 'task_id удаления всех нод должен быть помечен');
        sandbox.handleDeviceRemovalComplete({
            task_id: 'task-reset', reset_node_db: true, reconnected: true,
            results: { '!aaa': { success: true }, '!bbb': { success: true } },
        });
        assert.strictEqual(dialogs.length, 1, 'после завершения задачи лишнее окно не появляется');
        console.log('DELETE ALL DIALOG OK');
    }).catch(e => { console.error(e); process.exit(1); });
}

// 4. При наличии избранных узлов спрашиваем: сохранить или удалить избранные.
{
    const { sandbox } = makeSandbox();
    let choiceOptions = null;
    let deleteArgs = null;
    let deleteSelection = null;
    sandbox.allNodes = [
        { id: '!me' },
        { id: '!fav', favorite: true, longName: 'Fav Node', shortName: 'FV' },
        { id: '!other', favorite: false, longName: 'Other Node', shortName: 'OT' },
    ];
    sandbox.showChoiceDialog = (opts) => { choiceOptions = opts; return Promise.resolve('save'); };
    sandbox.deleteSelectedNodes = (...args) => {
        deleteArgs = args;
        deleteSelection = Array.from(sandbox.selectedNodes);
        return Promise.resolve();
    };
    sandbox.confirmDeleteAllNodes().then(() => {
        assert.ok(choiceOptions, 'должен показаться выбор сохранения/удаления избранных');
        assert.ok(choiceOptions.choices.some(c => c.value === 'save'));
        assert.ok(choiceOptions.choices.some(c => c.value === 'delete'));
        assert.ok(choiceOptions.details.includes('Fav Node'));
        assert.deepStrictEqual(deleteSelection, ['!fav', '!other'], 'при сохранении избранных отправляем все удаляемые узлы, API сам исключит избранные');
        assert.strictEqual(deleteArgs[4], true, 'force_reset_nodedb должен быть включён при сохранении избранных');
        assert.strictEqual(deleteArgs[5], true, 'preserve_favorites должен быть включён');
        console.log('DELETE ALL FAVORITES DIALOG OK');
    }).catch(e => { console.error(e); process.exit(1); });
}
