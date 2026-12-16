// Проверка отрисовки кадров зеркала экрана в браузероподобной среде.
// Запуск: node tests/test_display_mirror_frontend.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

const root = path.resolve(__dirname, '..', 'static');
const source = fs.readFileSync(path.join(root, 'display-mirror.js'), 'utf8');

const noop = () => {};
const canvas = {
  width: 0,
  height: 0,
  style: { display: 'none', width: '', height: '' },
  lastImage: null,
  getContext() {
    const self = this;
    return {
      createImageData(w, h) {
        return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) };
      },
      putImageData(img, x, y) {
        self.lastImage = { img, x, y };
      },
    };
  },
};
const elements = {
  'display-mirror-canvas': canvas,
  'display-mirror-placeholder': { style: { display: 'block' } },
  'display-mirror-status': { textContent: '', style: {} },
  'display-mirror-toggle': {
    textContent: '', disabled: false, style: {},
    classList: { add: noop, remove: noop },
  },
  'display-mirror-next-screen': {
    textContent: '', disabled: true, style: {}, title: '',
    classList: { add: noop, remove: noop },
  },
};
const sandbox = {
  console: { log: noop, error: noop, warn: noop },
  window: null,
  document: {
    getElementById: id => elements[id] || null,
  },
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  formatDateTime: s => s,
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) }),
  setTimeout: () => 0,
  clearTimeout: noop,
  Uint8Array, Uint8ClampedArray, Math, JSON, Object, Array, String, Number, Boolean, Error, Promise,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'display-mirror.js' });

// MONO_VLSB 8x8: пиксель (0,0) и (7,7) включены.
const bytes = Buffer.alloc(8);
bytes[0] = 0b00000001; // x=0, y=0
bytes[7] = 0b10000000; // x=7, y=7
sandbox.handleDisplayFrame({
  width: 8,
  height: 8,
  format: 'MONO_VLSB',
  format_id: 1,
  pixels: bytes.toString('base64'),
  updated: '2026-12-14T12:00:00',
});

assert.strictEqual(canvas.width, 8);
assert.strictEqual(canvas.height, 8);
assert.strictEqual(canvas.style.display, 'block');
assert.ok(canvas.lastImage, 'кадр не отрисован');
const data = canvas.lastImage.img.data;
const px = (x, y) => {
  const p = (y * 8 + x) * 4;
  return [data[p], data[p + 1], data[p + 2], data[p + 3]];
};
assert.deepStrictEqual(px(0, 0), [139, 233, 253, 255], 'пиксель (0,0) должен быть включён');
assert.deepStrictEqual(px(1, 0), [7, 11, 18, 255], 'пиксель (1,0) должен быть выключен');
assert.deepStrictEqual(px(7, 7), [139, 233, 253, 255], 'пиксель (7,7) должен быть включён');
assert.ok(elements['display-mirror-status'].textContent.includes('8×8'));
assert.ok(elements['display-mirror-status'].textContent.includes('12:00:00'));
assert.strictEqual(typeof sandbox.displayNextScreen, 'function');
sandbox.displayMirrorState.mirroring = false;
sandbox.updateDisplayMirrorButton();
assert.strictEqual(elements['display-mirror-next-screen'].disabled, true);
sandbox.displayMirrorState.mirroring = true;
sandbox.updateDisplayMirrorButton();
assert.strictEqual(elements['display-mirror-next-screen'].disabled, false);

// RGB565 прямоугольник 16x8 чистого красного.
const rectBytes = Buffer.alloc(16 * 8 * 2);
for (let i = 0; i < rectBytes.length; i += 2) {
  rectBytes[i] = 0x00;
  rectBytes[i + 1] = 0xf8;
}
sandbox.handleDisplayFrame({
  width: 320,
  height: 240,
  format: 'RGB565',
  frame_id: 2,
  rect: [10, 20, 16, 8],
  data: rectBytes.toString('base64'),
  updated: '2026-12-14T12:00:01',
});
assert.strictEqual(canvas.width, 320);
assert.strictEqual(canvas.height, 240);
assert.strictEqual(canvas.lastImage.x, 10);
assert.strictEqual(canvas.lastImage.y, 20);
const rgbData = canvas.lastImage.img.data;
assert.deepStrictEqual([rgbData[0], rgbData[1], rgbData[2]], [255, 0, 0]);
console.log('DISPLAY MIRROR FRONTEND OK');
