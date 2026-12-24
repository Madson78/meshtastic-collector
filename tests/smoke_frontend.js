// Smoke-тест загрузки всех скриптов страницы в браузероподобной среде.
// Запуск: node tests/smoke_frontend.js

const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const root = path.resolve(__dirname, '..', 'static');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const scripts = [...html.matchAll(/<script src="\/static\/([^"]+\.js)"><\/script>/g)].map(m => m[1]);
for (const name of scripts) {
  assert.ok(fs.existsSync(path.join(root, name)), 'missing script: ' + name);
}

const noop = () => {};
const element = () => ({
  style: {}, dataset: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
  children: [], appendChild: noop, removeChild: noop, insertBefore: noop,
  addEventListener: noop, removeEventListener: noop, setAttribute: noop,
  querySelector: () => null, querySelectorAll: () => [], remove: noop, focus: noop,
  innerHTML: '', textContent: '', value: '', options: [],
});
const filterValues = {
  'node-filter-search': '', 'node-filter-favorite': 'all', 'node-filter-ignored': 'all',
  'node-filter-seen': 'all', 'node-filter-hops': 'all', 'node-filter-snr': 'all',
};
const packetsTbody = element();
const sandbox = {
  console: { log: noop, error: noop, warn: noop },
  window: null,
  document: {
    ...element(), body: element(), title: '',
    getElementById: id => (id === 'packets-table'
      ? packetsTbody
      : (id in filterValues ? { value: filterValues[id] } : null)),
    querySelector: () => null, querySelectorAll: () => [], createElement: element,
    addEventListener: noop, removeEventListener: noop, hasFocus: () => true,
  },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop },
  addEventListener: noop, removeEventListener: noop,
  location: { href: '', search: '', reload: noop }, navigator: { userAgent: 'node' },
  fetch: () => Promise.reject(new Error('offline')),
  setInterval: () => 0, clearInterval: noop, setTimeout: () => 0, clearTimeout: noop,
  Image: function () {}, WebSocket: function () {}, alert: noop, confirm: () => true,
  encodeURIComponent, decodeURIComponent, Date, Math, JSON, Set, Map, Promise,
  Object, Array, String, Number, Boolean, RegExp, Error, parseInt, parseFloat, isNaN, URL,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;

const context = vm.createContext(sandbox);
for (const name of scripts) {
  const file = path.join(root, name);
  try {
    vm.runInContext(fs.readFileSync(file, 'utf8'), context, { filename: name });
  } catch (e) {
    console.error(`LOAD ERROR in ${name}: ${e.message}`);
    process.exit(1);
  }
}

for (const fn of [
  'init', 'sendMsg', 'loadMessages', 'showNodeDetails', 'updateNodesTable',
  'showConfirmDialog', 'handleNewMessage', 'toggleBot', 'getMyId', 'selectDest',
  'showToast', 'applyNodeFilters', 'showPacketDetails', 'toggleNodeFlag',
  'loadUpdaterStatus', 'updaterAction', 'getReplyQuoteHtml', 'renderMap', 'fitMap',
  'showNodeContextMenu', 'openChatWithNode', 'sendTracerouteTo',
  'onPrivateChatSearch', 'privateChatMatchesSearch',
]) {
  assert.strictEqual(typeof sandbox[fn], 'function', 'отсутствует функция: ' + fn);
}

assert.strictEqual(sandbox.hexToAscii('48656c6c6f'), 'Hello');
assert.strictEqual(sandbox.utf8ByteLength('abc'), 3);
assert.strictEqual(sandbox.utf8ByteLength('яя'), 4);
assert.strictEqual(sandbox.utf8ByteLength('😀'), 4);
assert.strictEqual(sandbox.truncateToUtf8Bytes('яяя', 4), 'яя');
assert.strictEqual(sandbox.utf8ByteLength(sandbox.truncateToUtf8Bytes('😀😀😀', 7)), 4);
assert.ok(fs.readFileSync(path.join(root, 'app-input.js'), 'utf8').includes('байт'),
  'message length counter must show bytes');
assert.ok(fs.readFileSync(path.join(root, 'app-chat.js'), 'utf8').includes('utf8ByteLength'),
  'sendMsg must check UTF-8 byte length');
assert.strictEqual(sandbox.hasNodeValue(0), true);
assert.strictEqual(sandbox.hasNodeValue(null), false);
assert.strictEqual(sandbox.formatNodeMetric(0, 1, '%'), '0.0%');
assert.strictEqual(sandbox.formatNodeMetric(null, 1, '%'), '—');
assert.ok(!fs.readFileSync(path.join(root, 'app-node-details.js'), 'utf8').includes('telemetry.humidity ?'),
  'zero telemetry values must not be treated as missing');
assert.strictEqual(sandbox.formatDateTime('2026-12-09T18:00:00'), '18.00.00 09.12.2026');
assert.strictEqual(sandbox.formatDateTime('2026-12-09 18:00:05'), '18.00.05 09.12.2026');
assert.strictEqual(sandbox.formatDateTime('18.00.00 09.12.2026'), '18.00.00 09.12.2026');
assert.strictEqual(sandbox.formatDateTime(''), '');
assert.strictEqual(sandbox.isChatNotificationEnabled('unknown'), true);

assert.strictEqual(typeof sandbox.packetSecurityBadges, 'function');
const sec = sandbox.packetSecurityBadges({
  signed: true, signature: 'c2lnbmF0dXJl', ack_proof: 'cHJvb2Y=', pki_encrypted: true,
});
assert.ok(sec.includes('XEdDSA'), 'XEdDSA badge missing');
assert.ok(sec.includes('PKI'), 'PKI badge missing');
assert.ok(sec.includes('ACK'), 'ACK proof badge missing');
assert.ok(sandbox.packetSecurityBadges({}).includes('—'), 'empty security badge');
const configUiSource = fs.readFileSync(path.join(root, 'config-ui.js'), 'utf8');
assert.ok(configUiSource.includes('Моя прошивка'), 'config UI misses firmware row');
assert.ok(configUiSource.includes('firmware_version'), 'config UI misses firmware field');
const nodesTableSource = fs.readFileSync(path.join(root, 'nodes_table.js'), 'utf8');
assert.ok(nodesTableSource.includes('btn-refresh-node'), 'nodes table misses refresh button');
assert.ok(nodesTableSource.includes('Обновить'), 'nodes table refresh button has no label');
assert.ok(nodesTableSource.includes('oncontextmenu="showNodeContextMenu'),
  'nodes table misses ID context menu handler');
const contextMenuSource = fs.readFileSync(path.join(root, 'context-menu.js'), 'utf8');
assert.ok(contextMenuSource.includes('Написать'), 'context menu misses message action');
assert.ok(contextMenuSource.includes('Отправить трейс'), 'context menu misses traceroute action');
assert.ok(contextMenuSource.includes('Запросить соседей'), 'context menu misses NeighborInfo action');
assert.ok(contextMenuSource.includes('/api/nodes/neighbor_info'), 'context menu misses NeighborInfo API');
assert.ok(html.includes('id="private-chat-search"'), 'sidebar misses private chat search input');
assert.ok(html.includes('onPrivateChatSearch'), 'sidebar search input has no handler');
const sidebarSource = fs.readFileSync(path.join(root, 'app-sidebar.js'), 'utf8');
assert.ok(sidebarSource.includes('privateChatSearch'), 'sidebar search state is not used');
assert.ok(html.includes('/static/context-menu.js'), 'page does not load context menu script');
const chatNode = { id: '!acaa6d84', longName: 'Volna Sobol', shortName: 'VS', role: 'CLIENT' };
assert.strictEqual(sandbox.privateChatMatchesSearch(chatNode, ''), true);
assert.strictEqual(sandbox.privateChatMatchesSearch(chatNode, 'volna'), true);
assert.strictEqual(sandbox.isIgnoredServiceNode('!00000001'), true, 'служебный узел 0001 должен игнорироваться');
assert.strictEqual(sandbox.isIgnoredServiceNode('!5139b29b'), false, 'обычный узел не должен игнорироваться');
assert.ok(fs.readFileSync(path.join(root, 'app-data.js'), 'utf8').includes('isIgnoredServiceNode'),
  'loadNodes не фильтрует служебные узлы');
assert.strictEqual(sandbox.privateChatMatchesSearch(chatNode, 'ACAA'), true);
assert.strictEqual(sandbox.privateChatMatchesSearch(chatNode, 'VS'), true);
assert.strictEqual(sandbox.privateChatMatchesSearch(chatNode, 'нет-такого'), false);
assert.ok(configUiSource.includes('firmware-section'), 'config UI misses firmware section');
assert.ok(configUiSource.includes('/api/firmware'), 'config UI misses firmware API calls');
assert.ok(configUiSource.includes('startFirmwareOta'), 'config UI misses OTA action');
assert.ok(configUiSource.includes('updateDeviceFirmware'), 'config UI misses device update action');
assert.ok(configUiSource.includes('fw-update-btn'), 'config UI misses device update button');
assert.ok(!html.includes('Обновить список'), 'firmware section should not have list refresh button');
assert.ok(configUiSource.includes('createConfigBackup'), 'config UI misses config backup action');
assert.ok(configUiSource.includes('backups'), 'config UI misses backups list');
assert.ok(configUiSource.indexOf('ЭКРАН НОДЫ') < configUiSource.indexOf('УСТРОЙСТВО'),
  'экран ноды должен быть выше блока Устройство');
assert.ok(configUiSource.includes('renderLoraConfigSection'), 'config UI misses LoRa editor render');
assert.ok(configUiSource.includes('saveLoraField'), 'config UI misses LoRa save handler');
assert.ok(configUiSource.includes('startEditLoraField'), 'config UI misses LoRa edit handler');
assert.ok(configUiSource.includes('renderDeviceConfigSection'), 'config UI misses device editor render');
assert.ok(configUiSource.includes('saveDeviceField'), 'config UI misses device save handler');
const deviceSample = { long_name: 'Test', short_name: 'TST', role: 0, role_name: 'CLIENT', my_id: '!12345678',
  _meta: { fields: [
    { name: 'long_name', label: 'Название', type: 'text', max_bytes: 24 },
    { name: 'short_name', label: 'Короткое имя', type: 'text', max_bytes: 4 },
    { name: 'role', label: 'Роль', type: 'enum', options: [{ value: 0, name: 'CLIENT' }] },
  ] } };
const deviceSampleHtml = sandbox.renderDeviceConfigSection({ owner: {}, device: { model: 'M', firmware_version: '1' }, my_id: '!12345678' }, deviceSample);
assert.ok(deviceSampleHtml.includes('device-edit-long_name'), 'device name edit button missing');
assert.ok(deviceSampleHtml.includes('device-edit-short_name'), 'device short name edit button missing');
assert.ok(deviceSampleHtml.includes('device-edit-role'), 'device role edit button missing');
assert.ok(!deviceSampleHtml.includes('device-edit-model'), 'model row must be read-only');
assert.ok(!deviceSampleHtml.includes('device-edit-firmware'), 'firmware row must be read-only');
assert.ok(!deviceSampleHtml.includes('device-edit-id'), 'node id row must be read-only');
const loraSample = {
  hop_limit: 7,
  region: 9,
  _meta: { fields: [{ name: 'hop_limit', label: 'Max Hops (hop_limit)', type: 'int', min: 0, max: 7 }], enums: {} },
};
const loraSampleHtml = sandbox.renderLoraConfigSection(loraSample);
assert.ok(loraSampleHtml.includes('lora-edit-hop_limit'), 'LoRa row misses edit button');
assert.ok(loraSampleHtml.includes("startEditLoraField('hop_limit')"), 'LoRa edit button has no handler');
const displayMirrorSource = fs.readFileSync(path.join(root, 'display-mirror.js'), 'utf8');
assert.ok(html.includes('/static/display-mirror.js'), 'page does not load display mirror script');
assert.ok(configUiSource.includes('display-mirror-canvas'), 'config UI misses display mirror canvas');
assert.ok(displayMirrorSource.includes('/api/display/state'), 'display mirror misses state API');
assert.ok(displayMirrorSource.includes('/api/display/mirror'), 'display mirror misses mirror API');
assert.strictEqual(typeof sandbox.handleDisplayFrame, 'function', 'display frame handler missing');
assert.strictEqual(typeof sandbox.toggleDisplayMirror, 'function', 'display mirror toggle missing');
const wsClientSource = fs.readFileSync(path.join(root, 'websocket_client.js'), 'utf8');
assert.ok(wsClientSource.includes('display_frame'), 'websocket client misses display_frame handler');
assert.ok(wsClientSource.includes('log_history'), 'websocket client misses log history handler');
assert.ok(html.includes('id="log-level-filter"'), 'log tab misses log level filter');
assert.ok(html.includes('setLogLevelFilter(this.value)'), 'log level filter has no handler');
assert.strictEqual(typeof sandbox.setLogLevelFilter, 'function', 'setLogLevelFilter missing');
assert.strictEqual(typeof sandbox.detectLogLevel, 'function', 'detectLogLevel missing');
assert.strictEqual(sandbox.detectLogLevel('INFO', '❌ NAK: TEST'), 'ERROR');
assert.strictEqual(sandbox.detectLogLevel('INFO', '[ROUTING_DEBUG] test'), 'DEBUG');
assert.strictEqual(sandbox.detectLogLevel('BOT DEBUG', 'timeout'), 'DEBUG');
assert.strictEqual(sandbox.detectLogLevel('WARNING', 'warn'), 'WARNING');
assert.strictEqual(sandbox.detectLogLevel('INFO', 'обычное сообщение'), 'INFO');
assert.ok(html.includes('id="device-reboot-btn"'), 'config header misses reboot button');
assert.ok(html.includes('rebootDevice()'), 'reboot button has no handler');
assert.ok(html.includes('Перезагрузить'), 'reboot button misses label');
assert.strictEqual(typeof sandbox.rebootDevice, 'function', 'rebootDevice missing');
assert.ok(fs.readFileSync(path.join(root, 'config-ui.js'), 'utf8').includes("'/api/device/reboot'"),
  'rebootDevice must call /api/device/reboot');
assert.ok(wsClientSource.includes('syncPendingDeliveryStatuses'),
  'websocket client misses delivery status re-sync after reconnect');
assert.ok(wsClientSource.includes('loadMessages()'),
  'websocket client misses chat reload on reconnect');
const appMapSource = fs.readFileSync(path.join(root, 'app-map.js'), 'utf8');
assert.ok(html.includes('Загрузить карту'), 'map tab misses load map button');
assert.ok(html.includes('loadMapTiles()'), 'map load button has no handler');
assert.ok(appMapSource.includes('/api/map/tile/'), 'map misses tile loading');
assert.strictEqual(typeof sandbox.loadMapTiles, 'function', 'loadMapTiles missing');
assert.strictEqual(typeof sandbox.computeNodeMapSquare, 'function', 'computeNodeMapSquare missing');
const allScriptsText = scripts.map(name => fs.readFileSync(path.join(root, name), 'utf8')).join('\n');
const removalHandlers = allScriptsText.match(/function handleDeviceRemovalComplete\s*\(/g) || [];
assert.strictEqual(removalHandlers.length, 1,
  'handleDeviceRemovalComplete должен быть определён ровно один раз');
assert.strictEqual(sandbox.deliveryStatusView('ACK').icon, '✅');
assert.ok(sandbox.deliveryStatusView('ACK').title.includes('Подтверждено получателем'));
assert.ok(sandbox.deliveryStatusView('IMPLICIT_ACK').title.includes('не подтверждено'));
assert.strictEqual(sandbox.deliveryStatusView('TIMEOUT').icon, '⏰');
assert.strictEqual(sandbox.deliveryStatusView('NAK', 'MAX_RETRANSMIT').icon, '❌');
assert.ok(fs.readFileSync(path.join(root, 'app-message-status.js'), 'utf8').includes('deliveryStatusView'),
  'message status handler misses deliveryStatusView');
assert.strictEqual(sandbox.pkiStatusLabel('verified'), '✅ ключ подтверждён');
assert.strictEqual(sandbox.pkiStatusLabel('changed'), '⚠️ ключ изменился');
assert.strictEqual(sandbox.pkiStatusLabel('old_firmware'), '⚠️ прошивка < 2.5');
assert.ok(sandbox.pkiStatusLabel(null, true).includes('ключ известен'));
assert.ok(sandbox.pkiStatusLabel('none', false).includes('ключ неизвестен'));

sandbox.renderPacketsTable([{
  id: 1, ts: '2026-12-09T18:00:00', direction: 'in',
  from_id: '!aaaa', to_id: '^all', portnum: 'TEXT_MESSAGE_APP',
  signed: true, signature: 'c2ln', ack_proof: '', pki_encrypted: false,
  hops_away: 1, snr: 5.5, rssi: -90, packetId: 42,
}]);
assert.ok(packetsTbody.innerHTML.includes('XEdDSA'), 'packets table misses signature badge');
assert.ok(packetsTbody.innerHTML.includes('📋'), 'packets table misses details button');
assert.ok(html.includes('/static/discovery.js'), 'page does not load discovery script');
assert.ok(html.includes('panel-discovery'), 'page misses discovery panel');
assert.ok(html.includes('Сканирование MESH'), 'page misses discovery tab');
assert.strictEqual(typeof sandbox.initDiscovery, 'function', 'initDiscovery missing');
assert.strictEqual(typeof sandbox.startDiscoveryScan, 'function', 'startDiscoveryScan missing');
assert.strictEqual(typeof sandbox.stopDiscoveryScan, 'function', 'stopDiscoveryScan missing');
assert.strictEqual(typeof sandbox.handleDiscoveryUpdate, 'function', 'handleDiscoveryUpdate missing');
assert.strictEqual(typeof sandbox.exportDiscoveryReport, 'function', 'exportDiscoveryReport missing');
assert.strictEqual(typeof sandbox.exportDiscoverySession, 'function', 'exportDiscoverySession missing');
assert.ok(html.includes('<th>Экспорт</th>'), 'results table misses export column');
assert.ok(!html.includes("exportDiscoveryReport('csv')") && !html.includes("exportDiscoveryReport('txt')"),
  'global export buttons should be moved to report rows');
assert.ok(html.includes('/static/discovery-map.js'), 'page does not load discovery map script');
assert.ok(html.includes('discovery-map-canvas'), 'page misses discovery map canvas');
assert.strictEqual(typeof sandbox.setDiscoveryMapData, 'function', 'setDiscoveryMapData missing');
assert.strictEqual(typeof sandbox.renderDiscoveryMap, 'function', 'renderDiscoveryMap missing');
assert.strictEqual(typeof sandbox.scanDiscoveryBeacon, 'function', 'scanDiscoveryBeacon missing');
assert.ok(wsClientSource.includes('discovery_update'), 'websocket client misses discovery_update handler');
assert.ok(html.includes('/static/beacon.js'), 'page does not load beacon script');
assert.ok(html.includes('panel-beacon'), 'page misses beacon panel');
assert.ok(html.includes('📶 Маяк'), 'page misses beacon tab');
assert.strictEqual(typeof sandbox.refreshBeacons, 'function', 'refreshBeacons missing');
assert.strictEqual(typeof sandbox.clearBeacons, 'function', 'clearBeacons missing');
assert.strictEqual(typeof sandbox.onBeaconTabShown, 'function', 'onBeaconTabShown missing');
// ---- Ретранслятор, MQTT-хопы и состояния traceroute ----
assert.strictEqual(typeof sandbox.relayNodeLabel, 'function', 'relayNodeLabel missing');
assert.strictEqual(typeof sandbox.showMessageDetails, 'function', 'showMessageDetails missing');
assert.strictEqual(typeof sandbox.formatTracerouteHop, 'function', 'formatTracerouteHop missing');
assert.strictEqual(typeof sandbox.tracerouteStateBadge, 'function', 'tracerouteStateBadge missing');
assert.strictEqual(sandbox.relayNodeLabel(0x5A, [
  { id: '!aabbcc5a', longName: 'Реле', lastHeard: '2026-12-23T10:00:00', hopsAway: 1 },
  { id: '!aabbcc5a', longName: 'Дубликат', lastHeard: '2026-12-23T09:00:00', hopsAway: 2 }
], '!11223344'), 'Реле (0x5A)');
assert.strictEqual(sandbox.relayNodeLabel(0x5A, [], '!11223344'), '0x5A');
assert.strictEqual(sandbox.relayNodeLabel(null, [], '!11223344'), null);
assert.strictEqual(sandbox.formatTracerouteHop('!ffffffff').html.includes('Неизвестный хоп'), true);
assert.strictEqual(sandbox.formatTracerouteHop('!ffffffff').viaMqtt, false);
sandbox.nodeDetails = { '!aabbccdd': { shortName: 'MQTT', viaMqtt: true } };
sandbox.allNodes = [{ id: '!aabbccdd', shortName: 'MQTT', viaMqtt: true }];
const mqttHop = sandbox.formatTracerouteHop('!aabbccdd');
assert.strictEqual(mqttHop.viaMqtt, true);
assert.ok(mqttHop.html.includes('(MQTT)') && mqttHop.html.includes('mqtt-hop'));
assert.strictEqual(sandbox.tracerouteStateBadge({ state: 'waiting' }, -1, -1).state, 'waiting');
assert.strictEqual(sandbox.tracerouteStateBadge({ state: 'no_response' }, -1, -1).state, 'no_response');
assert.ok(html.includes('id="send-traceroute-btn"'), 'traceroute button misses cooldown id');
assert.ok(html.includes('<th>Состояние</th>'), 'traceroute table misses state column');
assert.ok(fs.readFileSync(path.join(root, 'app-chat.js'), 'utf8').includes('msg-details-btn'),
  'chat messages miss details button');
assert.ok(fs.readFileSync(path.join(root, 'app-message-status.js'), 'utf8').includes('ACK ретранслирован'),
  'message details miss outgoing relay label');

console.log(`FRONTEND OK: загружено ${scripts.length} скриптов, функции на месте`);
