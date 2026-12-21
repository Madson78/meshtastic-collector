// Тест: на других вкладках входящие сообщения не должны помечаться прочитанными.
// Запуск: node tests/test_unread_tabs.js

const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const root = path.resolve(__dirname, '..');
const staticDir = path.join(root, 'static');

function makeClassList(active = false) {
    const classes = new Set(active ? ['active'] : []);
    return {
        add: c => classes.add(c),
        remove: c => classes.delete(c),
        contains: c => classes.has(c),
    };
}

function createSandbox(overrides = {}) {
    const sandbox = {
        console: { log() {}, error() {}, warn() {} },
        window: {},
        document: {
            visibilityState: 'visible',
            hasFocus: () => true,
            getElementById: () => null,
            querySelector: () => null,
            querySelectorAll: () => [],
            createElement: () => ({ classList: makeClassList(), appendChild() {} }),
        },
        ...overrides,
    };
    vm.createContext(sandbox);
    for (const file of ['app-messages.js', 'app-tabs.js']) {
        vm.runInContext(fs.readFileSync(path.join(staticDir, file), 'utf8'), sandbox, {
            filename: file,
        });
    }
    return sandbox;
}

function newMessage(overrides = {}) {
    return {
        channel: 0,
        from_id: '!deadbeef',
        to_id: 'broadcast',
        text: 'привет',
        ts: '2026-12-14T10:00:00',
        from_name: 'Тест',
        ...overrides,
    };
}

function runMessage({ panelActive, hidden = false, selected = 'broadcast', message }) {
    const calls = { mark: [], append: [], toast: [] };
    const unreadCounts = {};
    const chatPanel = { classList: makeClassList(panelActive) };
    const sandbox = createSandbox({
        unreadCounts,
        lastPrivateTimes: {},
        nodeDetails: {},
        myId: '!5139b29b',
        currentActiveChatId: selected,
        document: {
            visibilityState: hidden ? 'hidden' : 'visible',
            hasFocus: () => true,
            getElementById: id => (id === 'panel-chat' ? chatPanel : null),
            querySelector: () => null,
            querySelectorAll: () => [],
            createElement: () => ({ classList: makeClassList(), appendChild() {} }),
        },
        getCurrentDestination: () => 'broadcast',
        updateChatTime() {},
        updateUnreadBadge() {},
        showToast: toast => calls.toast.push(toast),
        isChatNotificationEnabled: () => false,
        startTitleBlink() {},
        markAsReadImmediate: id => calls.mark.push(id),
        appendMessageToChat: () => calls.append.push(1),
        updateNodeInTable() {},
        updateMessageCount() {},
        getShortDisplayName: () => 'Тест',
    });

    // appendMessageToChat есть в самом app-messages.js, поэтому подменяем
    // заглушку после загрузки скриптов.
    sandbox.appendMessageToChat = () => calls.append.push(1);
    sandbox.handleNewMessage(message || newMessage());
    return { calls, unreadCounts };
}

function testNotReadOnOtherTab() {
    const { calls, unreadCounts } = runMessage({ panelActive: false });
    assert.deepStrictEqual(calls.mark, [], 'на другой вкладке нельзя помечать прочитанным');
    assert.strictEqual(unreadCounts.broadcast, 1, 'должен появиться счётчик непрочитанных');
    assert.strictEqual(calls.append.length, 1, 'сообщение всё равно добавляется в выбранный чат');
}

function testReadOnChatTab() {
    const { calls, unreadCounts } = runMessage({ panelActive: true });
    assert.deepStrictEqual(calls.mark, ['broadcast'], 'на вкладке «Чат» сообщение читается');
    assert.strictEqual(unreadCounts.broadcast, undefined);
}

function testNotReadWhenWindowHidden() {
    const { calls, unreadCounts } = runMessage({ panelActive: true, hidden: true });
    assert.deepStrictEqual(calls.mark, [], 'при скрытом окне сообщение остаётся непрочитанным');
    assert.strictEqual(unreadCounts.broadcast, 1);
}

function testOtherChatStaysUnread() {
    const { calls, unreadCounts } = runMessage({ panelActive: true, selected: '!12345678' });
    assert.deepStrictEqual(calls.mark, []);
    assert.strictEqual(unreadCounts.broadcast, 1, 'чужой чат не должен читаться');
    assert.strictEqual(calls.append.length, 0, 'в другой чат сообщение не добавляется');
}

function testShowTabRemovesActiveMark() {
    const chatItem = { classList: makeClassList(true) };
    const calls = { mark: [], restore: 0 };
    const sandbox = createSandbox({
        stopTitleBlink() {},
        restoreActiveChatIfNeeded() { calls.restore++; },
        markAsReadImmediate: id => calls.mark.push(id),
        currentActiveChatId: 'broadcast',
        document: {
            getElementById: () => ({ classList: makeClassList() }),
            querySelector: () => null,
            querySelectorAll: selector => (selector.includes('.node-item.active') ? [chatItem] : []),
            createElement: () => ({ classList: makeClassList(), appendChild() {} }),
        },
    });

    sandbox.showTab('nodes');
    assert.strictEqual(chatItem.classList.contains('active'), false,
        'при уходе с вкладки «Чат» метка активного чата снимается');
    assert.deepStrictEqual(calls.mark, [], 'на другой вкладке ничего не помечается прочитанным');

    sandbox.showTab('chat');
    assert.strictEqual(calls.restore, 1, 'при возврате метка выбранного чата восстанавливается');
    assert.deepStrictEqual(calls.mark, ['broadcast'], 'при возврате чат помечается прочитанным');
}

const tests = [
    testNotReadOnOtherTab,
    testReadOnChatTab,
    testNotReadWhenWindowHidden,
    testOtherChatStaysUnread,
    testShowTabRemovesActiveMark,
];

let failed = 0;
for (const test of tests) {
    try {
        test();
        console.log(`ok - ${test.name}`);
    } catch (e) {
        failed++;
        console.error(`FAIL - ${test.name}: ${e.message}`);
    }
}
if (failed) {
    console.error(`${failed} тест(ов) не пройдено`);
    process.exit(1);
}
console.log('UNREAD TABS OK');
