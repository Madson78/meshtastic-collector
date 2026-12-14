// Тест контекстного меню узла (ПКМ по ID во вкладке «Узлы»).
// Запуск: node tests/test_node_context_menu.js

const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const source = fs.readFileSync(
    path.resolve(__dirname, '..', 'static', 'context-menu.js'),
    'utf8'
);

function makeMenuElement() {
    const element = {
        style: {},
        innerHTML: '',
        children: [],
        handlers: {},
        removed: false,
        classList: { add() {}, remove() {}, contains: () => false },
        appendChild(child) { element.children.push(child); },
        addEventListener(type, handler) { element.handlers[type] = handler; },
        remove() { element.removed = true; },
        contains: () => false,
        closest: () => null,
        getBoundingClientRect: () => ({ width: 210, height: 80 }),
    };
    return element;
}

function createSandbox() {
    const menuElement = makeMenuElement();
    const body = {
        children: [],
        appendChild(child) { body.children.push(child); },
    };
    const sandbox = {
        console: { log() {}, error() {}, warn() {} },
        window: {
            innerWidth: 1000,
            innerHeight: 800,
            addEventListener() {},
        },
        document: {
            body,
            createElement: () => menuElement,
            addEventListener() {},
            querySelectorAll: () => [],
        },
        showToast() {},
        selectDest() {},
        updatePrivateChatsList() {},
        privateChatSearch: '',
        hideOffline: false,
    };
    sandbox.window = Object.assign(sandbox.window, sandbox);
    sandbox.globalThis = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(source, sandbox, { filename: 'context-menu.js' });
    return { sandbox, menuElement, body };
}

function makeEvent(x = 100, y = 100) {
    const calls = { prevented: 0, stopped: 0 };
    return {
        clientX: x,
        clientY: y,
        preventDefault() { calls.prevented++; },
        stopPropagation() { calls.stopped++; },
        calls,
    };
}

function testMenuContentAndPosition() {
    const { sandbox, menuElement, body } = createSandbox();
    const event = makeEvent(990, 10);
    sandbox.showNodeContextMenu(event, '!acaa6d84');

    assert.strictEqual(event.calls.prevented, 1, 'нужно отменить системное меню');
    assert.strictEqual(event.calls.stopped, 1, 'событие не должно всплывать');
    assert.ok(body.children.includes(menuElement), 'меню должно добавляться в body');
    assert.ok(menuElement.innerHTML.includes('Написать'), 'нет пункта «Написать»');
    assert.ok(menuElement.innerHTML.includes('Отправить трейс'), 'нет пункта «Отправить трейс»');
    assert.strictEqual(menuElement.style.left, '782px', 'меню должно прижиматься к краю окна');
    assert.strictEqual(menuElement.style.top, '10px');
}

function testTracerouteAction() {
    const { sandbox, menuElement } = createSandbox();
    let traced = null;
    sandbox.sendTracerouteTo = dest => { traced = dest; };
    sandbox.showNodeContextMenu(makeEvent(), '!acaa6d84');

    const item = { dataset: { action: 'traceroute' } };
    menuElement.handlers.click({
        target: { closest: selector => (selector === '.context-menu-item' ? item : null) },
        stopPropagation() {},
    });

    assert.strictEqual(traced, '!acaa6d84', 'должен отправляться трейс выбранному узлу');
    assert.strictEqual(menuElement.removed, true, 'меню должно закрыться после действия');
}

function testMessageAction() {
    const { sandbox, menuElement } = createSandbox();
    let opened = null;
    sandbox.openChatWithNode = id => { opened = id; };
    sandbox.showNodeContextMenu(makeEvent(), '!00a0f5f7');

    const item = { dataset: { action: 'message' } };
    menuElement.handlers.click({
        target: { closest: selector => (selector === '.context-menu-item' ? item : null) },
        stopPropagation() {},
    });

    assert.strictEqual(opened, '!00a0f5f7', 'должен открываться чат с выбранным узлом');
}

const tests = [testMenuContentAndPosition, testTracerouteAction, testMessageAction];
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
console.log('CONTEXT MENU OK');
