/* ==========================================================================
 * Net — P2P オンライン（PeerJS / WebRTC DataChannel）
 *  構成: ホスト中心のスター型（ホストが状態の正）。最大6人（ホスト含む）。
 *  依存: PeerJS（バージョン固定）とそのシグナリングサーバー、STUN（必要に応じTURN）。
 *  安全: 招待制（高エントロピーのコード）、厳密なスキーマ検証、サイズ・頻度制限、
 *        連番によるリプレイ/重複防止、状態遷移の検証、ホスト側でのスコア再計算と異常速度検出。
 *  ※ クライアントだけの構成では、チートの完全防止やスコアの真正性保証はできない。
 * ========================================================================== */
const NET_CONFIG = Object.freeze({
  // 同一オリジンに置いた PeerJS を優先し、無ければ固定バージョンのCDNを使う（CSPで許可が必要）
  peerjsLocal: './vendor/peerjs.min.js',
  peerjsCdn: 'https://unpkg.com/peerjs@1.5.4/dist/peerjs.min.js',
  peerjsSri: 'sha384-nlUQ8ZqCbvStErob+biJNzSgltf6urV3VGqhfIfzhmg9RXmpeRm76ELw0pYnKlTR', // vendor/peerjs.min.js（npm peerjs@1.5.4）と同じもの。空のときは integrity 属性を付けない
  server: { host: '0.peerjs.com', port: 443, path: '/', secure: true }, // 自前の PeerServer に変更可
  ice: [{ urls: 'stun:stun.l.google.com:19302' }],                     // TURN を使う場合はここに追加
  relayOnly: false,                                                    // true で TURN 経由のみ（IP露出を減らす）
  maxPlayers: 6, maxMsg: 4096, heartbeatMs: 2000, timeoutMs: 9000, reconnectGraceMs: 30000, connectTimeoutMs: 12000,
});

const Proto = (() => {
  'use strict';
  const { V } = Guard;
  const id = V.str(40, /^[a-z0-9-]{1,40}$/);
  const seq = V.int(0, 1e9);
  const MODES = ['race', 'team', 'coop'];
  const STAMPS = { yoro: '👋 よろしく！', sugoi: '✨ すごい！', gg: '🤝 いい しょうぶ！', ari: '😊 ありがとう', again: '🔁 もういっかい！', don: '🙌 ドンマイ' };
  const NICKS = ['ぼうけんしゃ', 'ゆうしゃ', 'はかせ', 'まほうつかい', 'たんけんか', 'キーマスター', 'ほしのこ', 'もりのこ'];
  const av = V.obj({ color: V.str(16, /^[a-z]{1,16}$/), hat: V.str(16, /^[a-z]{1,16}$/) });
  const player = V.obj({ pid: V.int(1, 99), nick: V.int(0, NICKS.length - 1), num: V.int(1, 99), av, ready: V.bool(), team: V.int(0, 1), cpu: V.bool(), on: V.bool(), host: V.bool() });
  const word = V.arr(V.str(80, /^[^<>&"'`\\]*$/), 2);
  const prog = V.obj({ pid: V.int(1, 99), w: V.int(0, 200), k: V.int(0, 100000), m: V.int(0, 100000), done: V.bool(), flag: V.bool() });

  const SCHEMAS = {
    // クライアント → ホスト
    hello: V.obj({ t: V.str(8), s: seq, r: id, code: V.str(16, /^[a-z0-9]{6,16}$/), tok: V.str(24, /^[a-z0-9]{12,24}$/), nick: V.int(0, NICKS.length - 1), av, ver: V.int(1, 99) }),
    ready: V.obj({ t: V.str(8), s: seq, r: id, v: V.bool() }),
    word: V.obj({ t: V.str(8), s: seq, r: id, i: V.int(0, 199), k: V.int(0, 2000), m: V.int(0, 2000), ms: V.int(0, 600000) }),
    stamp: V.obj({ t: V.str(8), s: seq, r: id, id: V.oneOf(Object.keys(STAMPS)) }),
    ping: V.obj({ t: V.str(8), s: seq, r: id, n: V.int(0, 1e9) }),
    pong: V.obj({ t: V.str(8), s: seq, r: id, n: V.int(0, 1e9) }),
    bye: V.obj({ t: V.str(8), s: seq, r: id }),
    sync: V.obj({ t: V.str(8), s: seq, r: id }),
    // ホスト → クライアント
    welcome: V.obj({ t: V.str(8), s: seq, r: id, pid: V.int(1, 99), ver: V.int(1, 99) }),
    roster: V.obj({ t: V.str(8), s: seq, r: id, players: V.arr(player, 12), mode: V.oneOf(MODES), st: V.oneOf(['lobby', 'count', 'play', 'result']) }),
    start: V.obj({ t: V.str(8), s: seq, r: id, mode: V.oneOf(MODES), words: V.arr(word, 120), at: V.int(0, 10000), limit: V.int(10000, 300000), boss: V.int(0, 100000) }),
    state: V.obj({ t: V.str(8), s: seq, r: id, ps: V.arr(prog, 12), boss: V.int(-100000, 100000), lives: V.int(0, 20), el: V.int(0, 600000) }),
    end: V.obj({ t: V.str(8), s: seq, r: id, ps: V.arr(prog, 12), win: V.int(-1, 99), team: V.int(-1, 1), boss: V.int(-100000, 100000) }),
    stampx: V.obj({ t: V.str(8), s: seq, r: id, from: V.int(1, 99), id: V.oneOf(Object.keys(STAMPS)) }),
    kick: V.obj({ t: V.str(8), s: seq, r: id, why: V.oneOf(['full', 'code', 'ver', 'kick', 'state', 'abuse', 'close']) }),
  };
  const FROM_CLIENT = new Set(['hello', 'ready', 'word', 'stamp', 'ping', 'pong', 'bye', 'sync']);
  const FROM_HOST = new Set(['welcome', 'roster', 'start', 'state', 'end', 'stampx', 'kick', 'ping', 'pong']);

  /** 受信文字列を検証。合格なら正規化済みオブジェクト、不合格は null */
  function decode(raw, allowed) {
    if (typeof raw !== 'string' || raw.length > NET_CONFIG.maxMsg) return null;
    const o = Util.safeParse(raw, NET_CONFIG.maxMsg);
    if (!Guard.isPlainObj(o) || typeof o.t !== 'string' || !allowed.has(o.t)) return null;
    const sc = SCHEMAS[o.t];
    if (!sc) return null;
    const out = Guard.check(sc, o);
    if (!out) return null;
    // 余分なキーがあれば不正
    if (Object.keys(o).some(k => !(k in out))) return null;
    return out;
  }
  function encode(o) { const s = JSON.stringify(o); return s.length <= NET_CONFIG.maxMsg ? s : null; }

  /** 送信者ごとの検査（頻度制限・連番・ルームID） */
  class Gate {
    constructor(room) { this.room = room; this.last = -1; this.rl = new Guard.RateLimiter(25, 40); this.drops = 0; }
    pass(msg) {
      if (!this.rl.take()) { this.drops++; return false; }
      if (msg.r !== this.room) { this.drops++; return false; }
      if (msg.s <= this.last) { this.drops++; return false; } // 重複・リプレイ
      this.last = msg.s;
      return true;
    }
    get abusive() { return this.drops > 200; }
  }

  /** 招待コード: <ホストID部分>-<秘密> を検証 */
  const CODE_RE = /^([a-z0-9]{10})-([a-z0-9]{8})$/;
  function parseCode(code) {
    const c = String(code || '').toLowerCase().replace(/[\s_]/g, '').replace(/^kp-/, '');
    const m = CODE_RE.exec(c);
    return m ? { host: 'kp-' + m[1], secret: m[2], code: m[1] + '-' + m[2] } : null;
  }
  const newRoom = () => ({ hostId: 'kp-' + Util.secureToken(10), secret: Util.secureToken(8) });

  /** ホストによる単語完了報告の妥当性チェック */
  function plausibleWord(item, k, ms, elapsed, totalKeys) {
    if (!item) return 'item';
    const min = Romaji.minKeys(item[1]);
    if (k < min) return 'keys';
    if (ms < min * 35) return 'fast';          // 1キー35ms未満（約1700KPM超）は人間離れ
    if (elapsed > 2000 && (totalKeys + k) / (elapsed / 1000) > 16) return 'rate';
    return '';
  }
  return { SCHEMAS, decode, encode, Gate, parseCode, newRoom, plausibleWord, STAMPS, NICKS, MODES, FROM_CLIENT, FROM_HOST };
})();

const Net = (() => {
  'use strict';
  let loading = null;
  const ERR = {
    'peer-unavailable': 'へやが みつからなかったよ。しょうたいコードを たしかめてね。（ホストが へやを とじたのかも）',
    'network': 'インターネットに つながっていないみたい。',
    'server-error': 'つなぐための サーバーに つながらなかったよ。しばらく してから ためしてね。',
    'socket-error': 'つなぐための サーバーに つながらなかったよ。がっこうの ネットワークで ブロック されているかも。',
    'unavailable-id': 'もういちど へやを つくってね。',
    'browser-incompatible': 'この ブラウザでは オンラインが つかえないよ。',
    'webrtc': 'あいてと ちょくせつ つながらなかったよ。ネットワークの せっていで ブロック されているかも。',
    'load': 'オンライン きのうを よみこめなかったよ。ネットワークが せいげん されているかも。ひとりで あそぶ モードは つかえるよ。',
    'timeout': 'じかんぎれで つながらなかったよ。おなじ Wi-Fi か、ネットワークの せいげんを せんせいに きいてみてね。',
  };
  const message = (type) => ERR[type] || 'うまく つながらなかったよ。もういちど ためしてね。';

  function loadScript(src, sri) {
    return new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = src; s.async = true; s.referrerPolicy = 'no-referrer';
      if (sri) { s.integrity = sri; s.crossOrigin = 'anonymous'; }
      const t = setTimeout(() => { s.remove(); reject(new Error('timeout')); }, 10000);
      s.onload = () => { clearTimeout(t); resolve(); };
      s.onerror = () => { clearTimeout(t); s.remove(); reject(new Error('load')); };
      document.head.appendChild(s);
    });
  }
  /** PeerJS の遅延読み込み（オンラインを使うときだけ外部通信する） */
  function loadPeerJS() {
    if (typeof window.Peer === 'function') return Promise.resolve(true);
    if (!loading) {
      loading = loadScript(NET_CONFIG.peerjsLocal).catch(() => loadScript(NET_CONFIG.peerjsCdn, NET_CONFIG.peerjsSri))
        .then(() => { if (typeof window.Peer !== 'function') throw new Error('load'); return true; })
        .catch((e) => { loading = null; throw e; });
    }
    return loading;
  }

  /* ---- トランスポート: PeerJS ---- */
  class PeerTransport {
    constructor() { this.peer = null; this.onconn = null; this.onerror = null; this.ondisconnect = null; }
    async open(id) {
      if (typeof RTCPeerConnection === 'undefined') throw Object.assign(new Error('webrtc'), { type: 'browser-incompatible' });
      await loadPeerJS().catch(() => { throw Object.assign(new Error('load'), { type: 'load' }); });
      const cfg = { ...NET_CONFIG.server, debug: 0, config: { iceServers: NET_CONFIG.ice, iceTransportPolicy: NET_CONFIG.relayOnly ? 'relay' : 'all' } };
      return new Promise((resolve, reject) => {
        const peer = id ? new window.Peer(id, cfg) : new window.Peer(cfg);
        this.peer = peer;
        const t = setTimeout(() => reject(Object.assign(new Error('timeout'), { type: 'timeout' })), NET_CONFIG.connectTimeoutMs);
        peer.on('open', (pid) => { clearTimeout(t); resolve(pid); });
        peer.on('error', (e) => { clearTimeout(t); if (this.onerror) this.onerror(e); reject(e); });
        peer.on('connection', (c) => { if (this.onconn) this.onconn(wrapPeerConn(c)); });
        peer.on('disconnected', () => { if (this.ondisconnect) this.ondisconnect(); try { peer.reconnect(); } catch (e) { Errors.report(e, 'peer reconnect'); } });
      });
    }
    connect(remote) {
      return new Promise((resolve, reject) => {
        const c = this.peer.connect(remote, { reliable: true, serialization: 'raw' });
        const t = setTimeout(() => { try { c.close(); } catch (_) { /* 既に閉じている */ } reject(Object.assign(new Error('timeout'), { type: 'timeout' })); }, NET_CONFIG.connectTimeoutMs);
        const w = wrapPeerConn(c);
        c.on('open', () => { clearTimeout(t); resolve(w); });
        c.on('error', (e) => { clearTimeout(t); reject(e); });
      });
    }
    close() { try { if (this.peer) this.peer.destroy(); } catch (e) { Errors.report(e, 'peer destroy'); } this.peer = null; }
  }
  function wrapPeerConn(c) {
    const w = { remote: c.peer, onmsg: null, onclose: null, open: false,
      send(s) { try { if (c.open) c.send(s); } catch (e) { Errors.report(e, 'send'); } },
      close() { try { c.close(); } catch (_) { /* 既に閉じている */ } } };
    c.on('open', () => { w.open = true; });
    c.on('data', (d) => { if (w.onmsg) w.onmsg(typeof d === 'string' ? d : ''); });
    c.on('close', () => { w.open = false; if (w.onclose) w.onclose(); });
    c.on('error', (e) => Errors.report(e, 'conn'));
    return w;
  }

  /* ---- トランスポート: 同じ端末内（BroadcastChannel）: 外部通信なしで動作確認・同端末の別タブ対戦 ---- */
  class LocalTransport {
    constructor() { this.id = ''; this.ch = null; this.conns = new Map(); this.onconn = null; }
    async open(id) {
      if (typeof BroadcastChannel === 'undefined') throw Object.assign(new Error('bc'), { type: 'browser-incompatible' });
      this.id = id || 'kp-' + Util.secureToken(10);
      this.ch = new BroadcastChannel('keypon-local');
      this.ch.onmessage = (e) => this.recv(e.data);
      this.onhide = () => this.close();
      window.addEventListener('pagehide', this.onhide);
      return this.id;
    }
    recv(m) {
      if (!Guard.isPlainObj(m) || m.to !== this.id || typeof m.from !== 'string' || typeof m.cid !== 'string') return;
      let w = this.conns.get(m.cid);
      if (m.k === 'open' && !w) {
        w = this.makeConn(m.from, m.cid); w.open = true;
        this.ch.postMessage({ to: m.from, from: this.id, cid: m.cid, k: 'ack' });
        if (this.onconn) this.onconn(w);
        return;
      }
      if (!w) return;
      if (m.k === 'ack') { w.open = true; if (w._resolve) w._resolve(w); }
      else if (m.k === 'data' && typeof m.d === 'string') { if (w.onmsg) w.onmsg(m.d); }
      else if (m.k === 'close') { w.open = false; this.conns.delete(m.cid); if (w.onclose) w.onclose(); }
    }
    makeConn(remote, cid) {
      const w = { remote, open: false, onmsg: null, onclose: null,
        send: (s) => { if (w.open) this.ch.postMessage({ to: remote, from: this.id, cid, k: 'data', d: s }); },
        close: () => { if (!w.open) return; w.open = false; this.ch.postMessage({ to: remote, from: this.id, cid, k: 'close' }); this.conns.delete(cid); } };
      this.conns.set(cid, w);
      return w;
    }
    connect(remote) {
      return new Promise((resolve, reject) => {
        const cid = Util.secureToken(12);
        const w = this.makeConn(remote, cid);
        w._resolve = resolve;
        this.ch.postMessage({ to: remote, from: this.id, cid, k: 'open' });
        setTimeout(() => { if (!w.open) { this.conns.delete(cid); reject(Object.assign(new Error('peer-unavailable'), { type: 'peer-unavailable' })); } }, 3000);
      });
    }
    close() { if (this.onhide) window.removeEventListener('pagehide', this.onhide); for (const w of [...this.conns.values()]) w.close(); if (this.ch) this.ch.close(); this.ch = null; }
  }

  /* =================== ホスト =================== */
  class Host {
    constructor(transport, opts) {
      this.tr = transport; this.room = Proto.newRoom(); this.mode = 'race'; this.st = 'lobby';
      this.players = new Map(); // pid → { pid, nick, num, av, ready, team, cpu, on, host, conn, gate, tok, prog, lastSeen }
      this.byConn = new Map(); this.banned = new Set(); this.seq = 0; this.nextPid = 1; this.em = new Util.Emitter();
      this.words = []; this.startT = 0; this.limit = 90000; this.boss = 0; this.bossMax = 0; this.lives = 5; this.timers = [];
      this.badHello = new Map();
      const me = { pid: this.nextPid++, nick: opts.nick, num: 1, av: opts.av, ready: true, team: 0, cpu: false, on: true, host: true, conn: null, prog: this.blankProg() };
      this.players.set(me.pid, me); this.me = me;
    }
    blankProg() { return { w: 0, k: 0, m: 0, done: false, flag: false, last: 0 }; }
    get code() { return this.room.hostId.slice(3) + '-' + this.room.secret; }
    async open() {
      await this.tr.open(this.room.hostId);
      this.tr.onconn = (c) => this.accept(c);
      this.timers.push(setInterval(() => this.heartbeat(), NET_CONFIG.heartbeatMs));
      return this.code;
    }
    msg(o) { o.s = ++this.seq; o.r = this.room.hostId; return Proto.encode(o); }
    send(p, o) { if (p.conn && p.on) { const s = this.msg(o); if (s) p.conn.send(s); } }
    broadcast(o) { const s = this.msg(o); if (!s) return; for (const p of this.players.values()) if (p.conn && p.on) p.conn.send(s); }
    accept(conn) {
      const gate = new Proto.Gate(this.room.hostId);
      const entry = { conn, gate, pid: 0, t0: Date.now() };
      this.byConn.set(conn, entry);
      // 挨拶がないまま放置する接続は切る
      setTimeout(() => { if (!entry.pid) { conn.close(); this.byConn.delete(conn); } }, 6000);
      conn.onmsg = (raw) => this.onMsg(entry, raw);
      conn.onclose = () => this.onClose(entry);
    }
    deny(conn, why) { const s = this.msg({ t: 'kick', why }); if (s) conn.send(s); setTimeout(() => conn.close(), 200); }
    onMsg(entry, raw) {
      const m = Proto.decode(raw, Proto.FROM_CLIENT);
      if (!m || !entry.gate.pass(m)) { if (entry.gate.abusive) { this.deny(entry.conn, 'abuse'); } this.em.emit('drop', m ? m.t : 'invalid'); return; }
      const p = entry.pid ? this.players.get(entry.pid) : null;
      if (p) p.lastSeen = Date.now();
      if (m.t === 'hello') return this.hello(entry, m);
      if (!p) return; // 挨拶前のメッセージは無視
      switch (m.t) {
        case 'ready': if (this.st === 'lobby') { p.ready = m.v; this.roster(); } break;
        case 'word': if (this.st === 'play') this.onWord(p, m); break;
        case 'stamp': if (!p.stampT || Date.now() - p.stampT > 1500) { p.stampT = Date.now(); this.broadcast({ t: 'stampx', from: p.pid, id: m.id }); this.em.emit('stamp', { from: p.pid, id: m.id }); } break;
        case 'ping': this.send(p, { t: 'pong', n: m.n }); break;
        case 'pong': p.rtt = Date.now() - m.n; break;
        case 'sync': this.roster(); if (this.st === 'play') this.pushState(); break;
        case 'bye': this.drop(p, true); break;
      }
    }
    hello(entry, m) {
      if (entry.pid) return;
      if (m.code !== this.room.secret) {
        const n = (this.badHello.get(entry.conn.remote) || 0) + 1; this.badHello.set(entry.conn.remote, n);
        this.deny(entry.conn, 'code'); return;
      }
      if (m.ver !== 1) { this.deny(entry.conn, 'ver'); return; }
      if (this.banned.has(m.tok)) { this.deny(entry.conn, 'kick'); return; }
      // 再接続: 同じトークンの切断中プレイヤーへ復帰
      const back = [...this.players.values()].find(p => p.tok === m.tok && !p.on);
      if (back) {
        back.conn = entry.conn; back.on = true; back.lastSeen = Date.now(); entry.pid = back.pid;
        this.send(back, { t: 'welcome', pid: back.pid, ver: 1 }); this.roster();
        if (this.st === 'play') { this.send(back, this.startMsg()); this.pushState(); }
        this.em.emit('change'); return;
      }
      if ([...this.players.values()].some(p => p.tok === m.tok)) { this.deny(entry.conn, 'state'); return; }
      if (this.st !== 'lobby') { this.deny(entry.conn, 'state'); return; }
      const humans = [...this.players.values()].filter(p => !p.cpu).length;
      if (this.players.size >= NET_CONFIG.maxPlayers || humans >= NET_CONFIG.maxPlayers) { this.deny(entry.conn, 'full'); return; }
      const sameNick = [...this.players.values()].filter(p => p.nick === m.nick).length;
      const p = { pid: this.nextPid++, nick: m.nick, num: sameNick + 1, av: m.av, ready: false, team: this.players.size % 2, cpu: false, on: true, host: false, conn: entry.conn, tok: m.tok, prog: this.blankProg(), lastSeen: Date.now() };
      entry.pid = p.pid; this.players.set(p.pid, p);
      this.send(p, { t: 'welcome', pid: p.pid, ver: 1 });
      this.roster(); this.em.emit('change');
    }
    onClose(entry) {
      this.byConn.delete(entry.conn);
      const p = entry.pid && this.players.get(entry.pid);
      if (p && p.conn === entry.conn) this.drop(p, false);
    }
    /** 切断: 対戦中は一定時間 席を残して再接続を待つ */
    drop(p, leave) {
      if (!p || p.host) return;
      p.on = false; p.conn = null;
      if (leave || this.st === 'lobby') { this.players.delete(p.pid); }
      else setTimeout(() => { if (!p.on && this.players.get(p.pid) === p && this.st !== 'play') this.players.delete(p.pid); }, NET_CONFIG.reconnectGraceMs);
      this.roster(); this.em.emit('change');
    }
    kick(pid) {
      const p = this.players.get(pid); if (!p || p.host) return;
      if (p.cpu) { this.players.delete(pid); this.roster(); this.em.emit('change'); return; }
      if (p.tok) this.banned.add(p.tok);
      if (p.conn) this.deny(p.conn, 'kick');
      this.players.delete(pid); this.roster(); this.em.emit('change');
    }
    addCpu(level) {
      if (this.players.size >= NET_CONFIG.maxPlayers || this.st !== 'lobby') return false;
      const kpm = [0, 50, 90, 140, 210][level] || 90;
      const p = { pid: this.nextPid++, nick: 0, num: 1, av: { color: 'mint', hat: 'none' }, ready: true, team: this.players.size % 2, cpu: true, kpm, on: true, host: false, conn: null, prog: this.blankProg() };
      this.players.set(p.pid, p); this.roster(); this.em.emit('change'); return true;
    }
    setMode(m) { if (this.st === 'lobby' && Proto.MODES.includes(m)) { this.mode = m; this.roster(); } }
    pub(p) { return { pid: p.pid, nick: p.nick, num: p.num, av: p.av, ready: !!p.ready, team: p.team, cpu: !!p.cpu, on: !!p.on, host: !!p.host }; }
    roster() { this.broadcast({ t: 'roster', players: [...this.players.values()].map(p => this.pub(p)), mode: this.mode, st: this.st }); this.em.emit('change'); }
    heartbeat() {
      const now = Date.now();
      for (const p of this.players.values()) {
        if (p.cpu || p.host || !p.on) continue;
        this.send(p, { t: 'ping', n: now });
        if (p.lastSeen && now - p.lastSeen > NET_CONFIG.timeoutMs) { if (p.conn) p.conn.close(); this.drop(p, false); }
      }
    }
    allReady() { return [...this.players.values()].every(p => p.ready || !p.on); }
    startMsg() { return { t: 'start', mode: this.mode, words: this.words, at: Math.max(0, 3000 - (Date.now() - this.startT)), limit: this.limit, boss: this.bossMax }; }
    start(gradeMax) {
      if (this.st !== 'lobby') return false;
      const pool = Util.shuffle(Vocab.query({ grade: gradeMax || 3, keys: [3, 16], sentence: false }).slice());
      this.words = pool.slice(0, 60).map(it => [it.d, it.r]);
      this.limit = this.mode === 'coop' ? 120000 : 90000;
      const humans = [...this.players.values()].length;
      this.bossMax = this.boss = this.mode === 'coop' ? 220 + humans * 160 : 0;
      this.lives = 5;
      for (const p of this.players.values()) p.prog = this.blankProg();
      this.st = 'count'; this.startT = Date.now();
      this.roster();
      this.broadcast(this.startMsg());
      this.timers.push(setTimeout(() => { this.st = 'play'; this.playT = Date.now(); this.roster(); }, 3000));
      this.loop = setInterval(() => this.tick(), 250); this.timers.push(this.loop);
      this.em.emit('start', this.startMsg());
      return true;
    }
    elapsed() { return this.st === 'play' ? Date.now() - this.playT : 0; }
    /** 完了報告を検証してホスト側で集計（クライアントの自己申告スコアは使わない） */
    onWord(p, m) {
      const pr = p.prog;
      if (pr.done || m.i !== pr.w) return;           // 順番どおりでない報告は捨てる
      const item = this.words[m.i];
      const why = Proto.plausibleWord(item, m.k, m.ms, this.elapsed(), pr.k);
      if (why) { pr.flag = true; this.em.emit('flag', { pid: p.pid, why }); return; }
      pr.w++; pr.k += Romaji.minKeys(item[1]); pr.m += Math.min(m.m, 50);
      if (this.mode === 'coop') this.boss -= Romaji.minKeys(item[1]);
      if (pr.w >= this.words.length) pr.done = true;
      this.pushState();
      this.checkEnd();
    }
    hostWord(i, k, m, ms) { this.onWord(this.me, { i, k, m, ms }); }
    tick() {
      if (this.st !== 'play') return;
      const el = this.elapsed();
      for (const p of this.players.values()) {
        if (!p.cpu || p.prog.done) continue;
        // CPU: 設定KPMで進む（ゆらぎあり）
        p.cpuAcc = (p.cpuAcc || 0) + p.kpm / 60000 * 250 * (0.8 + Math.random() * 0.4);
        const item = this.words[p.prog.w];
        if (item && p.cpuAcc >= Romaji.minKeys(item[1])) { p.cpuAcc -= Romaji.minKeys(item[1]); p.prog.w++; p.prog.k += Romaji.minKeys(item[1]); if (this.mode === 'coop') this.boss -= Romaji.minKeys(item[1]); if (p.prog.w >= this.words.length) p.prog.done = true; }
      }
      if (this.mode === 'coop') { this.bossT = (this.bossT || 0) + 250; if (this.bossT >= 9000) { this.bossT = 0; this.lives--; } }
      if ((this.stT = (this.stT || 0) + 250) >= 500) { this.stT = 0; this.pushState(); }
      if (el >= this.limit) this.finish();
      else this.checkEnd();
    }
    progList() { return [...this.players.values()].map(p => ({ pid: p.pid, w: p.prog.w, k: p.prog.k, m: p.prog.m, done: p.prog.done, flag: p.prog.flag })); }
    pushState() { const s = { t: 'state', ps: this.progList(), boss: this.boss, lives: this.lives, el: this.elapsed() }; this.broadcast(s); this.em.emit('state', s); }
    checkEnd() {
      if (this.st !== 'play') return;
      if (this.mode === 'coop' && (this.boss <= 0 || this.lives <= 0)) return this.finish();
      if (this.mode === 'race' && [...this.players.values()].some(p => p.prog.done)) return this.finish();
      if ([...this.players.values()].every(p => p.prog.done || !p.on)) return this.finish();
    }
    finish() {
      if (this.st !== 'play' && this.st !== 'count') return;
      this.st = 'result';
      clearInterval(this.loop);
      const ps = this.progList();
      let win = -1, team = -1;
      const valid = [...this.players.values()].filter(p => !p.prog.flag);
      if (this.mode === 'race' && valid.length) win = valid.sort((a, b) => (b.prog.done - a.prog.done) || (b.prog.k - a.prog.k))[0].pid;
      if (this.mode === 'team') { const sum = [0, 0]; for (const p of valid) sum[p.team] += p.prog.k; team = sum[0] === sum[1] ? -1 : sum[0] > sum[1] ? 0 : 1; }
      if (this.mode === 'coop') team = this.boss <= 0 ? 1 : 0;
      const e = { t: 'end', ps, win, team, boss: this.boss };
      this.broadcast(e); this.em.emit('end', e);
      for (const p of this.players.values()) if (!p.cpu && !p.host) p.ready = false;
      this.timers.push(setTimeout(() => { this.st = 'lobby'; for (const p of [...this.players.values()]) if (!p.on) this.players.delete(p.pid); this.roster(); }, 1500));
    }
    close() {
      this.broadcast({ t: 'kick', why: 'close' });
      this.timers.forEach(t => { clearInterval(t); clearTimeout(t); });
      setTimeout(() => this.tr.close(), 150);
    }
  }

  /* =================== クライアント =================== */
  class Client {
    constructor(transport, opts) {
      this.tr = transport; this.opts = opts; this.seq = 0; this.em = new Util.Emitter(); this.pid = 0; this.conn = null; this.gate = null;
      this.tok = Util.secureToken(16); this.players = []; this.mode = 'race'; this.st = 'lobby'; this.retries = 0; this.closed = false; this.lastSeen = 0; this.timers = [];
    }
    async join(code) {
      const c = Proto.parseCode(code);
      if (!c) throw Object.assign(new Error('code'), { type: 'code' });
      this.target = c;
      await this.tr.open();
      await this.connect();
      this.timers.push(setInterval(() => this.watch(), NET_CONFIG.heartbeatMs));
    }
    async connect() {
      this.conn = await this.tr.connect(this.target.host);
      this.gate = new Proto.Gate(this.target.host);
      this.conn.onmsg = (raw) => this.onMsg(raw);
      this.conn.onclose = () => this.onClose();
      this.lastSeen = Date.now();
      this.send({ t: 'hello', code: this.target.secret, tok: this.tok, nick: this.opts.nick, av: this.opts.av, ver: 1 });
    }
    send(o) { if (!this.conn) return; o.s = ++this.seq; o.r = this.target.host; const s = Proto.encode(o); if (s) this.conn.send(s); }
    onMsg(raw) {
      const m = Proto.decode(raw, Proto.FROM_HOST);
      if (!m || !this.gate.pass(m)) { this.em.emit('drop', m ? m.t : 'invalid'); return; }
      this.lastSeen = Date.now(); this.retries = 0;
      switch (m.t) {
        case 'welcome': this.pid = m.pid; this.em.emit('joined', m); break;
        case 'roster': this.players = m.players; this.mode = m.mode; this.st = m.st; this.em.emit('roster', m); break;
        case 'start': if (this.pid) { this.words = m.words.filter(w => Romaji.validate(w[1]).ok); this.em.emit('start', m); } break;
        case 'state': this.em.emit('state', m); break;
        case 'end': this.em.emit('end', m); break;
        case 'stampx': this.em.emit('stamp', m); break;
        case 'ping': this.send({ t: 'pong', n: m.n }); break;
        case 'kick': this.closed = true; this.em.emit('kicked', m.why); this.leave(true); break;
      }
    }
    watch() {
      if (this.closed) return;
      if (Date.now() - this.lastSeen > NET_CONFIG.timeoutMs) { this.em.emit('lost'); if (this.conn) this.conn.close(); }
    }
    async onClose() {
      if (this.closed) return;
      this.em.emit('lost');
      // 再接続（最大3回、間隔を広げる）。ホストは同じトークンで席を戻す
      while (!this.closed && this.retries < 3) {
        this.retries++;
        await new Promise(r => setTimeout(r, 1500 * Math.pow(2, this.retries - 1)));
        if (this.closed) return;
        try { this.gate = null; await this.connect(); this.em.emit('back'); return; } catch (e) { Errors.report(e, 'reconnect'); }
      }
      if (!this.closed) { this.closed = true; this.em.emit('gone'); }
    }
    ready(v) { this.send({ t: 'ready', v }); }
    word(i, k, m, ms) { this.send({ t: 'word', i, k, m, ms }); }
    stamp(id) { this.send({ t: 'stamp', id }); }
    leave(silent) {
      this.closed = true;
      if (!silent) this.send({ t: 'bye' });
      this.timers.forEach(t => clearInterval(t));
      setTimeout(() => { if (this.conn) this.conn.close(); this.tr.close(); }, 150);
    }
  }

  return { PeerTransport, LocalTransport, Host, Client, loadPeerJS, message };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = { Proto, Net, NET_CONFIG };
