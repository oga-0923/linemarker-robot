/* LineMarker Robot 操作画面スクリプト
 *  - Pointer Events で指（ポインター）を1本ずつ個別に管理（マルチタッチ）
 *  - 押している間だけ走行。離す・ボタン外に出る・キャンセルで即停止指令
 *  - 複数方向の同時入力は停止
 *  - 約100msごとに現在の走行指令を WebSocket で送信（連番付き）
 *  - 画面を隠す・閉じる・別アプリ・ロック・通信不良 → 停止指令を送り切断
 *  - 再接続しても押しっぱなしの指は無効（押し直しが必要）
 *  外部ライブラリ・CDN は使用しない（Pico W の Wi-Fi はインターネットに出られない）
 */
(function (global) {
  'use strict';

  var DIRS = ['fwd', 'back', 'left', 'right'];
  var DRIVE_LABEL = { stop: '停止', fwd: '前進', back: '後退', left: '左旋回', right: '右旋回' };

  /** 押されているボタン名の一覧から走行指令を決める（純粋関数・テスト対象） */
  function resolveDrive(names) {
    var hasStop = false;
    var dirs = [];
    for (var i = 0; i < names.length; i++) {
      var n = names[i];
      if (n === 'stop') hasStop = true;
      else if (DIRS.indexOf(n) >= 0 && dirs.indexOf(n) < 0) dirs.push(n);
    }
    if (hasStop) return { cmd: 'stop', reason: 'stop' };
    if (dirs.length === 0) return { cmd: 'stop', reason: 'none' };
    if (dirs.length > 1) return { cmd: 'stop', reason: 'multi' };
    return { cmd: dirs[0], reason: 'single' };
  }

  /** pointerId → 押しているボタン名 */
  function PointerTracker() { this.map = {}; }
  PointerTracker.prototype.down = function (id, name) { this.map[id] = name; };
  PointerTracker.prototype.up = function (id) {
    if (Object.prototype.hasOwnProperty.call(this.map, id)) { delete this.map[id]; return true; }
    return false;
  };
  PointerTracker.prototype.get = function (id) { return this.map[id]; };
  PointerTracker.prototype.names = function () {
    var out = [];
    for (var k in this.map) if (Object.prototype.hasOwnProperty.call(this.map, k)) out.push(this.map[k]);
    return out;
  };
  PointerTracker.prototype.count = function () { return this.names().length; };
  PointerTracker.prototype.clear = function () { this.map = {}; };

  var api = { resolveDrive: resolveDrive, PointerTracker: PointerTracker, DRIVE_LABEL: DRIVE_LABEL };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof document === 'undefined') return;   // Node.js のテストではここまで
  global.LineMarker = api;

  // ===================================================================== UI
  var LINK_LOST_MS = 1000;      // 状態が届かなくなったら切断扱い
  var RECONNECT_MS = 800;
  var BUSY_RETRY_MS = 3000;

  var $ = function (id) { return document.getElementById(id); };
  var tracker = new PointerTracker();
  var ws = null;
  var connected = false;
  var busy = false;
  var seq = 0;
  var lastRx = 0;
  var sendMs = 100;
  var sendTimer = null;
  var reconnectTimer = null;
  var rtt = null;
  var sentAt = {};
  var current = { cmd: 'stop', reason: 'none' };
  var linkState = 'connecting';     // connecting / ok / lost / busy / hidden
  var lostReason = '';
  var robot = null;                 // 最後に受け取った状態
  var mode = null;
  var cfgErr = 0;
  var markerError = -Infinity;      // 白線指令が拒否された時刻
  var dirButtons = Array.prototype.slice.call(document.querySelectorAll('[data-drive]'));
  var markerButtons = Array.prototype.slice.call(document.querySelectorAll('[data-marker]'));

  function now() { return (global.performance && performance.now) ? performance.now() : Date.now(); }

  // ------------------------------------------------------------ 送信
  function send(obj) {
    if (!ws || ws.readyState !== 1) return false;
    seq += 1;
    obj.s = seq;
    sentAt[seq] = now();
    try { ws.send(JSON.stringify(obj)); } catch (e) { return false; }
    return true;
  }
  function sendDrive() { send({ t: 'd', c: current.cmd }); }

  function updateDrive() {
    var prev = current.cmd;
    current = resolveDrive(tracker.names());
    paint();
    if (connected) sendDrive();          // 変化はすぐに送る（定期送信も継続）
    if (prev !== current.cmd && current.cmd !== 'stop' && navigator.vibrate) {
      try { navigator.vibrate(12); } catch (e) { /* 非対応 */ }
    }
  }

  function releaseAll() {
    if (tracker.count() === 0) return;
    tracker.clear();
    updateDrive();
  }

  // ------------------------------------------------------------ 接続
  function wsUrl() {
    return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws';
  }

  function scheduleReconnect(ms) {
    if (reconnectTimer) return;
    reconnectTimer = setTimeout(function () { reconnectTimer = null; connect(); }, ms);
  }

  function connect() {
    if (document.hidden || ws) return;
    linkState = busy ? 'busy' : 'connecting';
    render();
    var sock;
    try { sock = new WebSocket(wsUrl()); } catch (e) { scheduleReconnect(RECONNECT_MS); return; }
    ws = sock;
    sock.onopen = function () {
      if (ws !== sock) return;
      tracker.clear();                  // 再接続前から押していた指は無効
      current = { cmd: 'stop', reason: 'none' };
      seq = 0; sentAt = {};
      connected = true;
      lastRx = now();
      sendDrive();                      // 接続直後は必ず停止指令（停止ロック解除の条件）
      clearInterval(sendTimer);
      sendTimer = setInterval(sendDrive, sendMs);
      paint();
    };
    sock.onmessage = function (ev) {
      if (ws !== sock) return;
      var msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      lastRx = now();
      if (msg.t === 'hello') {
        busy = false;
        mode = msg.mode;
        cfgErr = msg.cfg_err || 0;
        if (msg.send_ms && msg.send_ms !== sendMs) {
          sendMs = msg.send_ms;
          clearInterval(sendTimer);
          sendTimer = setInterval(sendDrive, sendMs);
        }
        linkState = 'ok';
      } else if (msg.t === 'busy') {
        busy = true;
        linkState = 'busy';
      } else if (msg.t === 'st') {
        robot = msg;
        if (linkState !== 'busy') linkState = 'ok';
        if (msg.a && sentAt[msg.a]) {
          var r = now() - sentAt[msg.a];
          rtt = rtt === null ? r : rtt * 0.7 + r * 0.3;
          for (var k in sentAt) if (+k <= msg.a) delete sentAt[k];
        }
        if (msg.err === 'marker_unavailable') markerError = now();
      }
      render();
    };
    sock.onclose = function () {
      if (ws !== sock) return;
      teardown(busy ? 'busy' : 'lost', busy ? '' : '接続が切れました');
      if (!document.hidden) scheduleReconnect(busy ? BUSY_RETRY_MS : RECONNECT_MS);
    };
    sock.onerror = function () { /* onclose が続けて呼ばれる */ };
  }

  /** 接続を後始末して、入力をすべて解除する */
  function teardown(state, reason) {
    connected = false;
    clearInterval(sendTimer); sendTimer = null;
    tracker.clear();
    current = { cmd: 'stop', reason: 'none' };
    robot = null;
    rtt = null;
    linkState = state;
    lostReason = reason || '';
    var sock = ws;
    ws = null;
    if (sock) { try { sock.close(); } catch (e) { /* */ } }
    paint();
  }

  /** 停止指令を送ってから切断する（画面を隠す・閉じる・異常時） */
  function stopAndDisconnect(state, reason) {
    if (ws && ws.readyState === 1) {
      tracker.clear();
      current = { cmd: 'stop', reason: 'none' };
      send({ t: 'd', c: 'stop' });
      send({ t: 'bye' });
    }
    teardown(state, reason);
  }

  // 状態が届かない → 通信不良として切断（Pico 側も 350ms で停止済み）
  setInterval(function () {
    if (connected && now() - lastRx > LINK_LOST_MS) {
      stopAndDisconnect('lost', '通信が途絶えました');
      scheduleReconnect(RECONNECT_MS);
    }
    render();
  }, 200);

  // ------------------------------------------------------------ ページの状態
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) stopAndDisconnect('hidden', '画面が非表示になりました');
    else connect();
  });
  global.addEventListener('pagehide', function () { stopAndDisconnect('hidden', '画面を閉じました'); });
  global.addEventListener('pageshow', function () { if (!ws) connect(); });
  global.addEventListener('blur', releaseAll);              // 通知・別アプリ等
  global.addEventListener('error', function () { releaseAll(); });
  global.addEventListener('unhandledrejection', function () { releaseAll(); });

  // 誤スクロール・ズーム・長押しメニューの防止
  ['touchstart', 'touchmove'].forEach(function (t) {
    document.addEventListener(t, function (e) { if (e.cancelable) e.preventDefault(); }, { passive: false });
  });
  ['gesturestart', 'gesturechange', 'contextmenu', 'selectstart', 'dblclick'].forEach(function (t) {
    document.addEventListener(t, function (e) { e.preventDefault(); });
  });

  // ------------------------------------------------------------ 走行ボタン
  function nameAt(x, y) {
    var el = document.elementFromPoint(x, y);
    var b = el && el.closest ? el.closest('[data-drive]') : null;
    return b ? b.getAttribute('data-drive') : null;
  }

  dirButtons.forEach(function (btn) {
    var name = btn.getAttribute('data-drive');
    btn.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      // タッチは押したボタンに自動キャプチャされ、指が外に出ても pointerleave が
      // 来ないため解除する（ボタン外に出たら停止させるため）
      try { if (btn.hasPointerCapture(e.pointerId)) btn.releasePointerCapture(e.pointerId); } catch (x) { /* */ }
      if (name === 'stop' && connected) send({ t: 'e' });   // 停止ボタンは即送信
      if (!connected) { render(); return; }
      tracker.down(e.pointerId, name);
      updateDrive();
    });
    btn.addEventListener('pointerleave', function (e) {
      if (tracker.get(e.pointerId) === name) { tracker.up(e.pointerId); updateDrive(); }
    });
    btn.addEventListener('lostpointercapture', function (e) {
      // キャプチャ解除後も指が同じボタン上なら継続。外なら停止
      if (tracker.get(e.pointerId) === name && nameAt(e.clientX, e.clientY) !== name) {
        tracker.up(e.pointerId); updateDrive();
      }
    });
  });

  function onPointerEnd(e) { if (tracker.up(e.pointerId)) updateDrive(); }
  document.addEventListener('pointerup', onPointerEnd);
  document.addEventListener('pointercancel', onPointerEnd);
  document.addEventListener('pointermove', function (e) {
    var name = tracker.get(e.pointerId);
    if (name === undefined) return;
    // ボタンの外に指が出たら停止（隣のボタンに滑り込んでも反応させない）
    if (nameAt(e.clientX, e.clientY) !== name) { tracker.up(e.pointerId); updateDrive(); }
  });

  // ------------------------------------------------------------ 白線ボタン
  markerButtons.forEach(function (btn) {
    var v = btn.getAttribute('data-marker');
    btn.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      try { if (btn.hasPointerCapture(e.pointerId)) btn.releasePointerCapture(e.pointerId); } catch (x) { /* */ }
      btn.classList.add('press');
      setTimeout(function () { btn.classList.remove('press'); }, 140);
      if (!connected) return;
      send({ t: 'm', v: v });            // ワンタップで指令。指を離しても状態は維持
      if (navigator.vibrate) { try { navigator.vibrate(20); } catch (x) { /* */ } }
    });
  });

  // ------------------------------------------------------------ 表示
  function chip(id, text, cls) {
    var el = $(id);
    el.className = 'chip' + (cls ? ' ' + cls : '');
    el.querySelector('.v').textContent = text;
  }

  function paint() {
    var held = tracker.names();
    dirButtons.forEach(function (b) {
      var n = b.getAttribute('data-drive');
      b.classList.toggle('active', held.indexOf(n) >= 0);
      b.classList.toggle('blocked', current.reason === 'multi' && held.indexOf(n) >= 0 && n !== 'stop');
    });
    document.body.classList.toggle('offline', !connected);
    render();
  }

  function render() {
    // 通信
    if (linkState === 'ok' && connected) {
      chip('chip-link', '接続中' + (rtt !== null ? ' ' + Math.round(rtt) + 'ms' : ''), 'ok');
    } else if (linkState === 'busy') {
      chip('chip-link', '他端末が操縦中', 'bad');
    } else if (linkState === 'connecting') {
      chip('chip-link', '接続中…', 'warn');
    } else if (linkState === 'hidden') {
      chip('chip-link', '切断（非表示）', 'bad');
    } else {
      chip('chip-link', '切断・再接続中', 'bad');
    }

    // 走行指令（ロボットが受け付けた指令）
    var d = robot ? robot.d : 'stop';
    chip('chip-drive', DRIVE_LABEL[d] || '停止', d !== 'stop' ? 'drive' : '');

    // 白線指令（送信・受理された指令。実際の位置ではない）
    if (!robot) chip('chip-marker', '—', '');
    else if (!robot.mr) chip('chip-marker', '未校正（無効）', 'warn');
    else if (robot.m === 'on') chip('chip-marker', 'ON（下ろす）', 'on');
    else chip('chip-marker', 'OFF（上げる）', '');
    markerButtons.forEach(function (b) {
      var v = b.getAttribute('data-marker');
      b.classList.toggle('selected', !!(robot && robot.mr && robot.m === v));
      b.classList.toggle('disabled', !!(robot && !robot.mr));
    });

    // モード
    if (mode === 'real') chip('chip-mode', '実機モード', 'warn');
    else if (mode === 'dry') chip('chip-mode', '模擬モード', 'ok');
    else if (mode === 'sim') chip('chip-mode', '模擬モード(PC)', 'ok');
    else chip('chip-mode', '—', '');

    // お知らせ（優先度の高いものを1つ）
    var n = $('notice');
    var text = '', cls = '';
    if (robot && robot.fault) {
      text = '異常停止：' + robot.fault + '（電源を入れ直してください）'; cls = 'bad';
    } else if (linkState === 'busy') {
      text = '別の端末が操縦中のため操作できません'; cls = 'bad';
    } else if (!connected) {
      text = (lostReason || 'ロボットに接続しています…') + '　走行は停止しています'; cls = 'warn';
    } else if (current.reason === 'multi') {
      text = '複数方向の同時入力のため停止中'; cls = 'warn';
    } else if (robot && !robot.armed && current.cmd !== 'stop') {
      text = '停止ロック中：ボタンから指を離して、押し直してください'; cls = 'warn';
    } else if (now() - markerError < 3000) {
      text = 'サーボ未校正のため白線装置は動きません（README「サーボの校正」）'; cls = 'warn';
    } else if (cfgErr) {
      text = '設定エラーがあるため模擬モードで動作中（Thonnyのシェルを確認）'; cls = 'bad';
    } else if (mode === 'dry' || mode === 'sim') {
      text = '模擬モード：モーター・サーボには出力しません'; cls = 'info';
    }
    if (n.textContent !== text) n.textContent = text;
    n.className = 'notice' + (cls ? ' ' + cls : '');
  }

  paint();
  connect();
})(typeof window !== 'undefined' ? window : this);
