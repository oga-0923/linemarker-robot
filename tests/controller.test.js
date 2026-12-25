// 操作画面ロジックのテスト（Node.js）:  node tests/controller.test.js
'use strict';
const assert = require('assert');
const path = require('path');
const { resolveDrive, PointerTracker } = require(path.join(__dirname, '..', 'web', 'controller.js'));

let n = 0;
function test(name, fn) { fn(); n++; console.log('ok -', name); }

test('単一方向', () => {
  assert.strictEqual(resolveDrive(['fwd']).cmd, 'fwd');
  assert.strictEqual(resolveDrive(['back']).cmd, 'back');
  assert.strictEqual(resolveDrive(['left']).cmd, 'left');
  assert.strictEqual(resolveDrive(['right']).cmd, 'right');
});

test('何も押していない → 停止', () => {
  assert.deepStrictEqual(resolveDrive([]), { cmd: 'stop', reason: 'none' });
});

test('複数方向の同時入力 → 停止', () => {
  assert.deepStrictEqual(resolveDrive(['fwd', 'left']), { cmd: 'stop', reason: 'multi' });
  assert.deepStrictEqual(resolveDrive(['fwd', 'back']), { cmd: 'stop', reason: 'multi' });
});

test('同じ方向を2本の指で押しても単一方向', () => {
  assert.strictEqual(resolveDrive(['fwd', 'fwd']).cmd, 'fwd');
});

test('STOPが押されていれば最優先で停止', () => {
  assert.deepStrictEqual(resolveDrive(['fwd', 'stop']), { cmd: 'stop', reason: 'stop' });
});

test('マルチタッチ：指ごとに個別管理', () => {
  const t = new PointerTracker();
  t.down(1, 'fwd');                 // 左手で前進
  assert.strictEqual(resolveDrive(t.names()).cmd, 'fwd');
  t.down(2, 'left');                // 2本目で左
  assert.strictEqual(resolveDrive(t.names()).cmd, 'stop');
  t.up(2);                          // 2本目を離す → 前進に戻る
  assert.strictEqual(resolveDrive(t.names()).cmd, 'fwd');
  assert.strictEqual(t.up(99), false);  // 知らない指の離しは無視
  t.up(1);
  assert.strictEqual(resolveDrive(t.names()).cmd, 'stop');
});

test('再接続時の全解除', () => {
  const t = new PointerTracker();
  t.down(5, 'fwd');
  t.clear();
  assert.strictEqual(t.count(), 0);
  assert.strictEqual(resolveDrive(t.names()).cmd, 'stop');
});

test('不明なボタン名は無視', () => {
  assert.strictEqual(resolveDrive(['jump']).cmd, 'stop');
});

console.log(`\n${n} tests passed`);
