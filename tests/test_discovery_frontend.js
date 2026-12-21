// Проверка вкладки «Сканирование MESH» во фронтенде.
// Запуск: node tests/test_discovery_frontend.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const root = path.resolve(__dirname, '..', 'static');
const source = fs.readFileSync(path.join(root, 'discovery.js'), 'utf8');

const noop = () => {};
function makeElement(id) {
  return {
    id,
    textContent: '',
    innerHTML: '',
    value: '',
    checked: false,
    disabled: false,
    className: '',
    style: {},
    classList: { add: noop, remove: noop, contains: () => false },
  };
}

const ids = [
  'panel-discovery', 'discovery-state-label', 'discovery-status-text',
  'discovery-current-preset', 'discovery-timer-remaining',
  'discovery-live-packets', 'discovery-live-nodes', 'discovery-live-direct',
  'discovery-live-relayed', 'discovery-live-dup', 'discovery-live-bad',
  'discovery-live-snr', 'discovery-live-rssi', 'discovery-progress-bar',
  'discovery-timer-progress-bar', 'discovery-timer-progress-text',
  'discovery-start-btn', 'discovery-stop-btn', 'discovery-next-btn',
  'discovery-timer-enabled', 'discovery-timer-enabled-label',
  'discovery-timer-minutes', 'discovery-timer-hint',
  'discovery-presets', 'discovery-presets-count',
  'discovery-results-body', 'discovery-result-detail',
  'discovery-result-detail-title', 'discovery-nodes-body',
  'discovery-recommendation', 'discovery-session-select',
  'discovery-neighbors-section', 'discovery-neighbors-body',
  'discovery-beacons-section', 'discovery-beacons-body',
  'discovery-map-preset', 'discovery-map-topology',
  'discovery-map-canvas', 'discovery-map-empty', 'discovery-map-status',
];
const elements = {};
for (const id of ids) elements[id] = makeElement(id);
elements['discovery-timer-minutes'].value = '5';
elements['discovery-timer-enabled'].checked = true;

const sandbox = {
  console: { log: noop, error: noop, warn: noop },
  window: null,
  document: {
    getElementById: id => elements[id] || null,
    querySelectorAll: () => [],
  },
  formatDateTime: s => s,
  escapeHtml: s => String(s),
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, results: [], presets: [] }) }),
  setInterval: () => 0,
  clearInterval: noop,
  setTimeout: () => 0,
  clearTimeout: noop,
  encodeURIComponent,
  Math, JSON, Object, Array, String, Number, Boolean, RegExp, Error, Promise, Set, Date,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'discovery.js' });

assert.strictEqual(sandbox.formatDiscoveryDuration(0), '0с');
assert.strictEqual(sandbox.formatDiscoveryDuration(65), '1м 5с');
assert.strictEqual(sandbox.formatDiscoveryDuration(3661), '1ч 1м 1с');

sandbox.onDiscoveryTimerToggle();
assert.strictEqual(elements['discovery-timer-enabled-label'].textContent, 'Таймер включён');
assert.ok(elements['discovery-timer-hint'].textContent.includes('автоматически'));
elements['discovery-timer-enabled'].checked = false;
sandbox.onDiscoveryTimerToggle();
assert.strictEqual(elements['discovery-timer-enabled-label'].textContent, 'Таймер выключен');
assert.ok(elements['discovery-timer-hint'].textContent.includes('Следующий пресет'));
assert.strictEqual(elements['discovery-timer-minutes'].disabled, true);
elements['discovery-timer-enabled'].checked = true;

sandbox.handleDiscoveryUpdate({
  state: 'DWELL',
  message: 'Прослушивание Long Fast',
  preset: 'LONG_FAST',
  preset_label: 'Long Fast',
  timer_enabled: true,
  dwell_seconds: 60,
  remaining_seconds: 30,
  elapsed_seconds: 30,
  presets_total: 2,
  preset_index: 0,
  live: { packets: 7, nodes: 3, direct: 2, relayed: 1, dup: 1, bad: 0, avg_snr: 4.5, avg_rssi: -88 },
});
assert.strictEqual(elements['discovery-state-label'].textContent, 'Идёт прослушивание');
assert.strictEqual(elements['discovery-current-preset'].textContent, 'Long Fast');
assert.strictEqual(elements['discovery-timer-remaining'].textContent, '30с');
assert.strictEqual(elements['discovery-live-packets'].textContent, '7');
assert.strictEqual(elements['discovery-live-nodes'].textContent, '3');
assert.strictEqual(elements['discovery-live-snr'].textContent, '4.5 дБ');
assert.strictEqual(elements['discovery-start-btn'].disabled, true);
assert.strictEqual(elements['discovery-stop-btn'].disabled, false);
assert.strictEqual(elements['discovery-next-btn'].disabled, false);
assert.strictEqual(elements['discovery-progress-bar'].style.width, '25.0%');
assert.strictEqual(elements['discovery-timer-progress-bar'].style.width, '50.0%');
assert.strictEqual(elements['discovery-timer-progress-text'].textContent, '30с / 1м');

// Таймер выключен: прогресс таймера показывает «без таймера» и прошедшее время.
sandbox.handleDiscoveryUpdate({
  state: 'DWELL',
  message: 'Прослушивание Long Fast (без таймера)',
  preset: 'LONG_FAST',
  preset_label: 'Long Fast',
  timer_enabled: false,
  dwell_seconds: 60,
  remaining_seconds: null,
  elapsed_seconds: 75,
  presets_total: 1,
  preset_index: 0,
  live: {},
});
assert.ok(elements['discovery-timer-progress-text'].textContent.includes('Без таймера'));
assert.ok(elements['discovery-timer-progress-text'].textContent.includes('1м 15с'));

sandbox.handleDiscoveryUpdate({
  state: 'COMPLETED',
  message: 'Сканирование завершено',
  preset: null,
  preset_label: null,
  timer_enabled: true,
  dwell_seconds: 60,
  remaining_seconds: null,
  live: {},
});
assert.strictEqual(elements['discovery-state-label'].textContent, 'Завершено');
assert.strictEqual(elements['discovery-start-btn'].disabled, false);
assert.strictEqual(elements['discovery-stop-btn'].disabled, true);
assert.strictEqual(elements['discovery-next-btn'].disabled, true);
assert.strictEqual(elements['discovery-progress-bar'].style.width, '100.0%');
assert.strictEqual(elements['discovery-timer-progress-bar'].style.width, '100%');
assert.strictEqual(elements['discovery-timer-progress-text'].textContent, 'Таймер завершён');

// Отчёты CSV/TXT с пресетами, узлами, NeighborInfo и Mesh Beacon.
const sampleResults = [{
  session_id: 7,
  started_at: '2026-12-16T10:00:00',
  finished_at: '2026-12-16T10:05:00',
  preset: 'LONG_FAST',
  preset_label: 'Long Fast',
  duration_seconds: 300,
  packets_rx: 42,
  packets_bad: 1,
  packets_dup: 2,
  nodes_total: 5,
  nodes_direct: 3,
  nodes_relayed: 2,
  avg_snr: 4.2,
  avg_rssi: -91.5,
  channel_util: 12.5,
  air_util_tx: 2.5,
  nodes: [{
    node_id: '!0000aaaa', long_name: 'Node A', short_name: 'NA', source: 'direct',
    packets: 10, hops: 0, snr: 5.1, rssi: -88, latitude: 43.1, longitude: 39.2,
  }],
  neighbors: [{ reporter_id: '!0000aaaa', neighbor_id: '!0000bbbb', snr: 4.0 }],
  beacons: [{
    from_id: '!0000cccc', message: 'join', offer_channel_name: 'TestChan',
    offer_preset: 'LONG_TURBO', offer_region: 3, offer_frequency_slot: 2,
    offer_channel_psk_b64: 'AQID', seen_at: '2026-12-16T10:01:00',
  }],
}];
const sampleRecommendation = { text: 'Лучший пресет: Long Fast — узлов: 5' };
const csv = sandbox.buildDiscoveryCsv(sampleResults, sampleRecommendation);
assert.ok(csv.includes('session_id,started_at,finished_at,preset,preset_label'));
assert.ok(csv.includes('LONG_FAST'));
assert.ok(csv.includes('recommendation'));
assert.ok(csv.includes('Long Fast'));
const txt = sandbox.buildDiscoveryTxt(sampleResults, sampleRecommendation);
assert.ok(txt.includes('ОТЧЁТ СКАНИРОВАНИЯ MESH'));
assert.ok(txt.includes('РЕКОМЕНДАЦИЯ: Лучший пресет: Long Fast'));
assert.ok(txt.includes('NeighborInfo'));
assert.ok(txt.includes('Mesh Beacon'));
assert.ok(txt.includes('Node A'));
assert.ok(txt.includes('TestChan'));

console.log('DISCOVERY FRONTEND OK');
