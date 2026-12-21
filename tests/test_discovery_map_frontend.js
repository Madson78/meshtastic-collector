// Проверка карты найденных нод сканирования MESH.
// Запуск: node tests/test_discovery_map_frontend.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const root = path.resolve(__dirname, '..', 'static');
const source = fs.readFileSync(path.join(root, 'discovery-map.js'), 'utf8');
const noop = () => {};

const calls = { arcs: 0, lines: 0, labels: 0, clears: 0 };
const ctx = {
  setTransform: noop,
  clearRect() { calls.clears++; },
  fillRect: noop,
  beginPath: noop,
  moveTo: noop,
  lineTo() { calls.lines++; },
  stroke: noop,
  arc() { calls.arcs++; },
  fill: noop,
  drawImage: noop,
  fillText() { calls.labels++; },
  set strokeStyle(v) {}, set fillStyle(v) {}, set lineWidth(v) {}, set font(v) {},
};
const canvas = {
  clientWidth: 800,
  clientHeight: 360,
  width: 0,
  height: 0,
  getContext: () => ctx,
  addEventListener: noop,
  style: {},
};
function makeElement(id) {
  return {
    id, innerHTML: '', textContent: '', value: 'all', checked: true,
    style: {}, classList: { add: noop, remove: noop, contains: () => false },
  };
}
const elements = {
  'discovery-map-canvas': canvas,
  'discovery-map-empty': makeElement('discovery-map-empty'),
  'discovery-map-status': makeElement('discovery-map-status'),
  'discovery-map-preset': makeElement('discovery-map-preset'),
  'discovery-map-topology': makeElement('discovery-map-topology'),
};
const sandbox = {
  console: { log: noop, error: noop, warn: noop },
  window: null,
  document: {
    getElementById: id => elements[id] || null,
    querySelectorAll: () => [],
  },
  Math, JSON, Object, Array, String, Number, Boolean, RegExp, Error, Promise, Set, Map, Date,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'discovery-map.js' });

const results = [
  {
    session_id: 1, preset: 'LONG_FAST', preset_label: 'Long Fast',
    nodes: [
      { node_id: '!0000aaaa', long_name: 'Node A', latitude: 43.0, longitude: 39.0, source: 'direct' },
      { node_id: '!0000bbbb', long_name: 'Node B', latitude: 43.1, longitude: 39.1, source: 'neighbor' },
    ],
    neighbors: [{ reporter_id: '!0000aaaa', neighbor_id: '!0000bbbb', snr: 4.0 }],
  },
  {
    session_id: 1, preset: 'LONG_TURBO', preset_label: 'Long Turbo',
    nodes: [{ node_id: '!0000cccc', long_name: 'Node C', latitude: 43.05, longitude: 39.05, source: 'direct' }],
    neighbors: [],
  },
];

calls.arcs = 0;
sandbox.setDiscoveryMapData(results);
assert.strictEqual(calls.arcs, 3, 'должны быть отрисованы 3 ноды');
assert.ok(elements['discovery-map-preset'].innerHTML.includes('LONG_FAST'));
assert.ok(elements['discovery-map-preset'].innerHTML.includes('LONG_TURBO'));
assert.strictEqual(elements['discovery-map-empty'].style.display, 'none');

// Фильтр по пресету оставляет только 2 ноды Long Fast + одну связь.
elements['discovery-map-preset'].value = 'LONG_FAST';
calls.arcs = 0;
calls.lines = 0;
sandbox.onDiscoveryMapPresetChange();
assert.strictEqual(calls.arcs, 2, 'для Long Fast должно быть 2 ноды');
assert.ok(calls.lines >= 1, 'связь NeighborInfo должна рисоваться');
assert.strictEqual(typeof sandbox.renderDiscoveryMap, 'function');
assert.strictEqual(typeof sandbox.loadDiscoveryMapTiles, 'function');

// Без координат — показывается пустая заглушка.
sandbox.setDiscoveryMapData([{ session_id: 1, preset: 'LONG_FAST', nodes: [], neighbors: [] }]);
assert.strictEqual(elements['discovery-map-empty'].style.display, 'flex');

console.log('DISCOVERY MAP FRONTEND OK');
