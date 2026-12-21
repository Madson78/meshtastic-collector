// Тест: чат не прокручивается вниз, если пользователь читает историю.
// Запуск: node tests/test_chat_scroll.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const staticDir = path.resolve(__dirname, '..', 'static');

function makeBox() {
    let html = '';
    return {
        scrollTop: 0,
        scrollHeight: 1000,
        clientHeight: 300,
        children: [],
        style: {},
        get innerHTML() { return html; },
        set innerHTML(v) {
            html = v;
            this.lastHtml = v;
            // Браузер при перерисовке содержимого сбрасывает прокрутку.
            this.scrollTop = 0;
        },
        appendChild(child) {
            this.children.push(child);
            this.scrollHeight += 100;
        },
    };
}

function createSandbox(box, messages) {
    const sandbox = {
        console: { log() {}, error() {}, warn() {} },
        window: {},
        document: {
            getElementById: id => (id === 'messages' ? box : null),
            createElement: () => ({ className: '', innerHTML: '', textContent: '', setAttribute() {}, onclick: null }),
        },
        fetch: () => Promise.resolve({ json: () => Promise.resolve(messages) }),
        setTimeout: () => 0,
        clearTimeout: () => {},
        myId: '!5139b29b',
        currentDest: 'broadcast',
        currentChannelIndex: null,
        messageById: {},
        getReplyQuoteHtml: () => '',
        getFullDisplayName: id => id,
        getHopsBadge: () => '',
        loadLastPrivateTimes: () => {},
        Math, JSON, Object, Array, String, Number, Boolean, Error, Promise,
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    for (const file of ['utils.js', 'app-chat.js', 'app-messages.js']) {
        vm.runInContext(fs.readFileSync(path.join(staticDir, file), 'utf8'), sandbox, { filename: file });
    }
    return sandbox;
}

const msg = {
    from_id: '!aaaaaaaa', to_id: 'broadcast', text: 'привет',
    ts: '2026-12-14T12:00:00', outgoing: 0, hops_away: 1,
    packet_id: 1, delivery_status: 'SENT',
};

async function run() {
    // 1. loadMessages: пользователь пролистал вверх — позиция сохраняется.
    {
        const box = makeBox();
        const sandbox = createSandbox(box, [msg]);
        await sandbox.loadMessages(); // первичная загрузка — вниз
        box.scrollTop = 200;
        const more = [msg, { ...msg, packet_id: 2, text: 'новое' }];
        sandbox.document.getElementById = id => (id === 'messages' ? box : null);
        // Подменяем ответ fetch для повторного опроса того же чата.
        sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve(more) });
        await sandbox.loadMessages();
        assert.strictEqual(box.scrollTop, 200, 'позиция чтения должна сохраниться');
    }

    // 2. loadMessages: пользователь внизу — прокрутка к последнему сообщению.
    {
        const box = makeBox();
        box.scrollTop = 700; // 1000 - 700 - 300 = 0 -> у последнего сообщения
        const sandbox = createSandbox(box, [msg]);
        await sandbox.loadMessages();
        assert.strictEqual(box.scrollTop, box.scrollHeight, 'внизу чат должен следовать за новыми сообщениями');
    }

    // 3. Переключение на другой чат — прокрутка вниз даже из середины истории.
    {
        const box = makeBox();
        const sandbox = createSandbox(box, [msg]);
        await sandbox.loadMessages();
        box.scrollTop = 200;
        await sandbox.loadMessages();
        assert.strictEqual(box.scrollTop, 200);
        sandbox.currentDest = '!bbbbbbbb';
        await sandbox.loadMessages();
        assert.strictEqual(box.scrollTop, box.scrollHeight, 'новый чат должен открываться с последнего сообщения');
    }

    // 4. appendMessageToChat: не внизу — не скроллим; внизу — скроллим.
    {
        const box = makeBox();
        box.scrollTop = 200;
        const sandbox = createSandbox(box, [msg]);
        sandbox.appendMessageToChat({ ...msg, packet_id: 2 });
        assert.strictEqual(box.scrollTop, 200, 'входящее сообщение не должно уводить из истории');

        box.scrollTop = 700;
        box.scrollHeight = 1000;
        sandbox.appendMessageToChat({ ...msg, packet_id: 3 });
        assert.strictEqual(box.scrollTop, box.scrollHeight, 'внизу чат должен прокрутиться к новому сообщению');
    }

    // 5. В общем чате (даже когда currentDest === 'broadcast') имя отправителя видно.
    {
        const box = makeBox();
        const sandbox = createSandbox(box, [msg]);
        sandbox.currentDest = 'broadcast';
        await sandbox.loadMessages();
        assert.ok(box.lastHtml.includes('msg-sender'), 'в Broadcast должна быть строка отправителя');
        assert.ok(box.lastHtml.includes('!aaaaaaaa'), 'в Broadcast должно быть имя отправителя');

        const boxPrivate = makeBox();
        const sandboxPrivate = createSandbox(boxPrivate, [msg]);
        sandboxPrivate.currentDest = '!bbbbbbbb';
        await sandboxPrivate.loadMessages();
        assert.ok(!boxPrivate.lastHtml.includes('msg-sender'), 'в личном чате имя отправителя можно не дублировать');
    }

    console.log('CHAT SCROLL OK');
}

run().catch(e => { console.error(e); process.exit(1); });
