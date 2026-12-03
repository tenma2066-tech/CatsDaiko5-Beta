/* 管理画面の 🖥 ターミナル（templates/admin_term.html・term_link.py・Mac 側 discord_free/webterm.py）。
   出力は long-poll で受け取り xterm.js に描く。打った文字は少しまとめて送る。HTML に onclick を書かない（CSP）。 */
(function () {
  'use strict';
  var el = document.getElementById('term');
  var cfg = document.getElementById('termcfg');
  if (!el || !cfg || typeof Terminal === 'undefined') { return; }
  var base = cfg.getAttribute('data-base');
  var csrf = cfg.getAttribute('data-csrf');
  var statusEl = document.getElementById('tstatus');
  var openForm = document.getElementById('openform');
  var term = new Terminal({ fontSize: 13, cursorBlink: true, scrollback: 5000, convertEol: false,
                            fontFamily: 'Menlo, Monaco, "Courier New", monospace', theme: { background: '#1e1e1e' } });
  var fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(el);
  try { fit.fit(); } catch (e) { /* 画面がまだ無い */ }

  var sid = null, next = 0, ctrl = false, alive = false;
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function status(text, cls) { if (statusEl) { statusEl.textContent = text; statusEl.className = cls || 'sub'; } }
  function post(path, body) {
    return fetch(base + path, { method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf }, body: JSON.stringify(body || {}) });
  }

  // ---- 入力（まとめて送る）
  var q = '', timer = null;
  function flush() { var d = q; q = ''; timer = null; if (d) { post('/api/term/in', { data: d }).catch(function () {}); } }
  function send(d) {
    if (ctrl && d.length === 1) {               // Ctrl ボタンのあとの1文字 → 制御文字
      var c = d.toUpperCase().charCodeAt(0);
      if (c >= 64 && c < 96) { d = String.fromCharCode(c - 64); }
      ctrl = false; markCtrl();
    }
    q += d;
    if (!timer) { timer = setTimeout(flush, 15); }
  }
  term.onData(send);

  // ---- 画面の大きさ
  function sendSize() {
    try { fit.fit(); } catch (e) { return; }
    post('/api/term/resize', { rows: term.rows, cols: term.cols }).catch(function () {});
  }
  var rt = null;
  window.addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(sendSize, 200); });
  if (openForm) {                                 // 開くときに、いまの画面に合う大きさを渡す
    openForm.addEventListener('submit', function () {
      try { fit.fit(); } catch (e) { /* そのまま */ }
      document.getElementById('orows').value = term.rows;
      document.getElementById('ocols').value = term.cols;
    });
  }

  // ---- iPhone 用のキー
  var KEYS = { esc: '\x1b', tab: '\t', up: '\x1b[A', down: '\x1b[B', right: '\x1b[C', left: '\x1b[D',
               cc: '\x03', cd: '\x04', cz: '\x1a' };
  var ctrlBtn = document.getElementById('ctrlkey');
  function markCtrl() { if (ctrlBtn) { ctrlBtn.className = ctrl ? 'on' : ''; } }
  document.getElementById('keys').addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!b) { return; }
    e.preventDefault();
    var k = b.getAttribute('data-k'), t = b.getAttribute('data-t');
    if (k === 'ctrl') { ctrl = !ctrl; markCtrl(); }
    else if (k && KEYS[k]) { send(KEYS[k]); }
    else if (t) { send(t); }
    term.focus();
  });
  document.getElementById('closebtn').addEventListener('click', function () {
    if (confirm('ターミナルを閉じます。よろしいですか？')) { post('/api/term/close').catch(function () {}); }
  });

  // ---- 出力（long-poll）
  function bytes(b64) {
    var bin = atob(b64), u = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) { u[i] = bin.charCodeAt(i); }
    return u;
  }
  function setAlive(a) {
    if (a === alive) { return; }
    alive = a;
    if (openForm) { openForm.className = a ? 'card hide' : 'card'; }
    if (a) { status('🟢 開いています（15分さわらなければ閉じます）', 'sub ok'); sendSize(); term.focus(); }
    else { status('⚪ 閉じています（上で開けます）', 'sub'); }
  }
  async function loop() {
    for (;;) {
      try {
        var r = await fetch(base + '/api/term?since=' + next, { credentials: 'same-origin', cache: 'no-store' });
        if (r.status === 403) { status('ログインが切れました。管理画面に入り直してください。', 'sub ng'); return; }
        var j = await r.json();
        if (j.sid !== sid) { sid = j.sid; term.reset(); next = j.first || 0; if (sid && j.alive) { sendSize(); } continue; }
        for (var i = 0; i < j.chunks.length; i++) { term.write(bytes(j.chunks[i])); }
        next = j.next;
        setAlive(!!j.alive);
        if (!j.alive) { await sleep(1500); }
      } catch (e) {
        status('通信が切れました。やり直しています…', 'sub warn');
        await sleep(2000);
      }
    }
  }
  loop();
})();
