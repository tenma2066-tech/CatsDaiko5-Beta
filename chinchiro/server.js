'use strict';
/*
 * チンチロ オンライン対戦サーバー（依存ゼロ・Node 標準モジュールだけ）
 * - 合言葉（4けた）の部屋に 2〜4人。部屋を作った人が始める。親を順番に回す本格ルール。
 * - サイの結果はサーバーが物理演算（src/physics.js。画面と同じもの）で決める。
 *   種（seed）は投げた「あと」に決めるので、先に計算して良い目を狙うことはできない。
 *   画面は届いた種・強さ・向き・出目で同じ転がりを再生する。
 * - 画面（index.html）はお店のアプリが /chinchiro/ で返す。ここは WebSocket（/chinchiro/ws）だけ。
 */
const http = require('http');
const crypto = require('crypto');
const PHYS = require('./src/physics.js');

const PORT = +process.env.PORT || 8080;
const HOST = process.env.HOST || '0.0.0.0';
const MAX_MSG = 4 * 1024, RATE = 10, BURST = 20, MAX_PER_IP = 8, MAX_ROOMS = 300, MAX_PLAYERS = 4;
const BET_MS = +process.env.CHIN_BET_MS || 30000;       // 賭け金を決める時間
const THROW_MS = +process.env.CHIN_THROW_MS || 30000;   // 自分の番で振るまでの時間
const AWAY_MS = +process.env.CHIN_AWAY_MS || 2500;      // 切断中の人は、これだけ待って自動で振る／最小額で賭ける
const ANIM_PAD = +process.env.CHIN_ANIM_PAD || 1;       // 演出の待ち時間の倍率（テストで小さくする）
const IDLE_MS = 15 * 60 * 1000;
const FACES = [3, 4, 1, 6, 2, 5];                       // 物理の面 → 出目（gfx.js の FACES_N と同じ）
const CHIP_CHOICES = [5000, 10000, 30000], LAP_CHOICES = [1, 2, 3];

/* ---------- 役と配当（game.js と同じ。ピンゾロ5倍・ヒフミ2倍払い・ションベン即負け） ---------- */
function judge(v) {
  const [a, b, c] = v.slice().sort((x, y) => x - y);
  if (a === 1 && b === 1 && c === 1) return { k: 'pin', name: 'ピンゾロ', rank: 100 };
  if (a === b && b === c) return { k: 'zoro', name: a + 'のゾロ目', rank: 90 + a };
  if (a === 4 && b === 5 && c === 6) return { k: '456', name: 'シゴロ', rank: 80 };
  if (a === 1 && b === 2 && c === 3) return { k: '123', name: 'ヒフミ', rank: -10 };
  if (a === b) return { k: 'me', name: c + 'の目', rank: c };
  if (b === c) return { k: 'me', name: a + 'の目', rank: a };
  return { k: 'none', name: '目なし', rank: 0 };
}
const SHON = { k: 'shon', name: 'ションベン', rank: -5 };
function childMult(pr, cr) {   // 子から見た倍率（＋なら子の勝ち）
  if (pr.k === 'pin') return -5; if (pr.k === 'zoro') return -3; if (pr.k === '456') return -2;
  if (pr.k === '123') return 2; if (pr.k === 'none' || pr.k === 'shon') return 1;
  if (cr.k === 'pin') return 5; if (cr.k === 'zoro') return 3; if (cr.k === '456') return 2;
  if (cr.k === '123') return -2; if (cr.k === 'none' || cr.k === 'shon') return -1;
  return Math.sign(cr.rank - pr.rank);
}

/* ---------- WebSocket（RFC 6455・テキストだけ） ---------- */
const server = http.createServer((req, res) => {
  const u = (req.url || '').split('?')[0];
  if (u === '/healthz') { res.writeHead(200, { 'Content-Type': 'text/plain' }); return res.end('ok'); }
  // 手元で試すときだけ（CHIN_SERVE_PAGE=1）画面も返す。本番はお店のアプリが返す
  if (process.env.CHIN_SERVE_PAGE === '1' && (u === '/chinchiro/' || u === '/')) { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(require('fs').readFileSync(require('path').join(__dirname, 'index.html'))); }
  res.writeHead(404, { 'Content-Type': 'text/plain' }); res.end('not found');
});
const ipConns = new Map();
class Conn {
  constructor(sock, ip) {
    this.sock = sock; this.ip = ip; this.buf = Buffer.alloc(0); this.player = null; this.tokens = BURST; this.last = Date.now(); this.strikes = 0;
    sock.on('data', (d) => this.onData(d));
    sock.on('close', () => { const n = (ipConns.get(ip) || 1) - 1; if (n > 0) ipConns.set(ip, n); else ipConns.delete(ip); onClose(this); });
    sock.on('error', () => {});
  }
  allow() { const now = Date.now(); this.tokens = Math.min(BURST, this.tokens + ((now - this.last) / 1000) * RATE); this.last = now; if (this.tokens < 1) return false; this.tokens -= 1; return true; }
  onData(d) {
    this.buf = Buffer.concat([this.buf, d]);
    if (this.buf.length > 1 << 16) return this.sock.destroy();
    for (;;) {
      const b = this.buf; if (b.length < 2) return;
      const op = b[0] & 15, masked = b[1] & 128; let len = b[1] & 127, off = 2;
      if (len === 126) { if (b.length < 4) return; len = b.readUInt16BE(2); off = 4; } else if (len === 127) return this.sock.destroy();
      if (len > MAX_MSG || !masked) return this.sock.destroy();
      if (b.length < off + 4 + len) return;
      const mask = b.subarray(off, off + 4); off += 4;
      const pl = Buffer.from(b.subarray(off, off + len)); for (let i = 0; i < len; i++) pl[i] ^= mask[i & 3];
      this.buf = b.subarray(off + len);
      if (op === 8) { this.frame(8, Buffer.alloc(0)); this.sock.end(); return; }
      if (op === 9) { this.frame(10, pl); continue; }
      if (op === 1) {
        if (!this.allow()) { if (++this.strikes > 60) return this.sock.destroy(); continue; }
        let m; try { m = JSON.parse(pl.toString('utf8')); } catch (e) { continue; }
        try { handle(this, m); } catch (e) { console.error(e); }
      }
    }
  }
  frame(op, payload) {
    if (this.sock.destroyed) return;
    const len = payload.length; let head;
    if (len < 126) head = Buffer.from([128 | op, len]);
    else if (len < 65536) { head = Buffer.alloc(4); head[0] = 128 | op; head[1] = 126; head.writeUInt16BE(len, 2); }
    else { head = Buffer.alloc(10); head[0] = 128 | op; head[1] = 127; head.writeBigUInt64BE(BigInt(len), 2); }
    this.sock.write(Buffer.concat([head, payload]));
  }
  send(o) { this.frame(1, Buffer.from(JSON.stringify(o))); }
}
server.on('upgrade', (req, sock) => {
  const key = req.headers['sec-websocket-key'], url = (req.url || '').split('?')[0];
  if ((url !== '/ws' && url !== '/chinchiro/ws') || (req.headers.upgrade || '').toLowerCase() !== 'websocket' || !key) { sock.destroy(); return; }
  const ip = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim() || req.socket.remoteAddress || '?';
  const n = ipConns.get(ip) || 0;
  if (n >= MAX_PER_IP) { sock.write('HTTP/1.1 429 Too Many Requests\r\nConnection: close\r\n\r\n'); sock.destroy(); return; }
  ipConns.set(ip, n + 1);
  const accept = crypto.createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  sock.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
  sock.setNoDelay(true);
  new Conn(sock, ip);
});

/* ---------- 人と部屋 ---------- */
const players = new Map();   // token -> player
const rooms = new Map();     // code -> room
const cleanName = (s) => String(s || '').replace(/[\u0000-\u001f<>&"'`\\]/g, '').trim().slice(0, 10) || 'ゲスト';
const online = (p) => !!(p && p.conn);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms * ANIM_PAD));
function newCode() { for (let i = 0; i < 50; i++) { const c = String(crypto.randomInt(1000, 10000)); if (!rooms.has(c)) return c; } return null; }
function send(p, o) { if (p.conn) p.conn.send(o); }
function broadcast(r, o) { for (const p of r.players) send(p, o); }
function view(r) {
  return { t: 'room', code: r.code, phase: r.phase, host: r.players[0] ? r.players[0].id : null, cfg: r.cfg, round: r.round, maxRounds: r.maxRounds, parent: r.parent, turn: r.turn,
    players: r.players.map((p) => ({ id: p.id, name: p.name, online: online(p), chips: p.chips, bet: p.bet, res: p.res, out: !!p.out, left: !!p.left })) };
}
function sendRoom(r) { for (const p of r.players) if (p.conn) p.conn.send(Object.assign(view(r), { you: p.id })); }

function createRoom(p) {
  if (rooms.size >= MAX_ROOMS) return send(p, { t: 'error', msg: '部屋がいっぱいです。少し待ってからお試しください。' });
  const code = newCode(); if (!code) return send(p, { t: 'error', msg: '部屋を作れませんでした。' });
  leaveRoom(p);
  const r = { code, players: [p], phase: 'lobby', cfg: { chips: 10000, laps: 1 }, round: 0, maxRounds: 0, parent: 0, turn: -1, gen: 0, wait: null, touched: Date.now() };
  rooms.set(code, r); p.room = r; resetSeat(p, r); sendRoom(r);
}
function joinRoom(p, code) {
  const r = rooms.get(String(code || '').trim());
  if (!r) return send(p, { t: 'error', msg: 'その合言葉の部屋は見つかりません。' });
  if (r.players.includes(p)) return sendRoom(r);
  if (r.phase !== 'lobby') return send(p, { t: 'error', msg: 'その部屋はもう始まっています。' });
  if (r.players.length >= MAX_PLAYERS) return send(p, { t: 'error', msg: 'その部屋は満員です（4人まで）。' });
  leaveRoom(p);
  r.players.push(p); p.room = r; resetSeat(p, r); r.touched = Date.now(); sendRoom(r);
}
function resetSeat(p, r) { p.chips = r.cfg.chips; p.bet = 0; p.res = null; p.out = false; p.left = false; }
function leaveRoom(p) {
  const r = p.room; if (!r) return;
  if (r.phase === 'play') {
    // 対戦中は席を残して自動で続ける。抜けた人の接続には新しい「人」をわたす（前の席とは切りはなす）
    p.left = true;
    const c = p.conn; p.conn = null; players.delete(p.token);
    if (c) { const np = { token: crypto.randomBytes(16).toString('hex'), id: crypto.randomBytes(4).toString('hex'), name: p.name, room: null, conn: c, seen: Date.now() }; players.set(np.token, np); c.player = np; c.send({ t: 'welcome', token: np.token, id: np.id, name: np.name }); }
    nudge(r, p);
  } else { p.room = null; r.players = r.players.filter((x) => x !== p); }
  if (!r.players.some((x) => online(x) && !x.left)) { dropRoom(r); return; }
  sendRoom(r);
}
function dropRoom(r) { r.gen++; if (r.wait) { clearTimeout(r.wait.timer); r.wait = null; } rooms.delete(r.code); for (const p of r.players) if (p.room === r) p.room = null; }

/* ---------- 入力を待つ（時間切れ・切断中は自動） ---------- */
// kind: 'bet'（子ぜんいん）/ 'throw'（1人）。戻り値 Map(player -> 値)
function waitFor(r, kind, who, ms, auto, extra) {
  return new Promise((resolve) => {
    const id = crypto.randomBytes(4).toString('hex'), got = new Map(), from = new Set(who);
    const w = Object.assign({ id, kind, from, got, auto, resolve, timer: null, deadline: Date.now() + ms }, extra);
    const finish = () => { if (r.wait !== w) return; clearTimeout(w.timer); r.wait = null; for (const p of w.from) if (!got.has(p)) { got.set(p, auto(p)); broadcast(r, { t: 'cancel', id, who: p.id }); } resolve(got); };
    w.done = finish; w.timer = setTimeout(finish, ms);
    r.wait = w;
    for (const p of who) promptOne(r, p);
    for (const p of who) nudge(r, p);
  });
}
function promptOne(r, p) {
  const w = r.wait; if (!w || !w.from.has(p) || w.got.has(p)) return;
  const left = Math.max(0, w.deadline - Date.now());
  if (w.kind === 'bet') send(p, Object.assign({ t: 'askBet', id: w.id, ms: left }, w.opts(p)));
  else send(p, { t: 'askThrow', id: w.id, ms: left, try: w.tryIdx });
}
function nudge(r, p) {   // 切断中・抜けた人は少し待って自動で決める
  const w = r.wait; if (!w || !w.from.has(p) || w.got.has(p) || (online(p) && !p.left)) return;
  setTimeout(() => { if (r.wait === w && !w.got.has(p) && (!online(p) || p.left)) answer(r, p, w.auto(p), true); }, AWAY_MS);
}
function answer(r, p, v, autoDone) {
  const w = r.wait; if (!w || !w.from.has(p) || w.got.has(p)) return;
  w.got.set(p, v); if (autoDone) broadcast(r, { t: 'cancel', id: w.id, who: p.id });
  if (w.kind === 'bet') { p.bet = v; sendRoom(r); }
  if (w.got.size >= w.from.size) w.done();
}

/* ---------- 対戦の進行 ---------- */
async function play(r) {
  const gen = ++r.gen, alive = () => r.gen === gen && rooms.get(r.code) === r;
  const P = r.players, n = P.length;
  r.phase = 'play'; r.maxRounds = r.cfg.laps * n; r.parent = crypto.randomInt(0, n);
  for (const p of P) resetSeat(p, r);
  broadcast(r, { t: 'start', n, maxRounds: r.maxRounds });
  for (r.round = 1; r.round <= r.maxRounds; r.round++) {
    if (!alive()) return;
    if (P.filter((p) => !p.out).length < 2) break;
    while (P[r.parent].out) r.parent = (r.parent + 1) % n;
    const par = P[r.parent], kids = P.filter((p) => p !== par && !p.out);
    for (const p of P) { p.bet = 0; p.res = null; } r.turn = -1; sendRoom(r);
    broadcast(r, { t: 'round', round: r.round, maxRounds: r.maxRounds, parent: r.parent });
    await sleep(1400); if (!alive()) return;
    // 1) 子が賭ける（同時に）
    const maxB = (c) => Math.max(100, Math.min(c.chips, Math.floor(par.chips / kids.length / 2 / 100) * 100));
    const bets = await waitFor(r, 'bet', kids, BET_MS, (c) => Math.min(c.chips, Math.min(1000, maxB(c))),
      { opts: (c) => ({ min: 100, max: maxB(c), def: Math.min(1000, maxB(c)), parent: r.parent }) });
    if (!alive()) return;
    for (const c of kids) c.bet = Math.max(100, Math.min(maxB(c), c.chips, Math.round((+bets.get(c) || 100) / 100) * 100));
    sendRoom(r); await sleep(500);
    // 2) 親が振る
    const pr = await rollTurn(r, P.indexOf(par), alive); if (!pr) return;
    if (pr.k !== 'me') {
      await sleep(300);
      const pays = kids.map((c) => settle(r, par, c, pr, null));
      const m = childMult(pr, null);
      broadcast(r, { t: 'pay', pays, head: m > 0 ? '親の総払い' : '親の総取り', sub: pr.name, cls: m > 0 ? 'blue' : 'shu' });
      sendRoom(r); await sleep(1700);
    } else {
      // 3) 子が1人ずつ振って、親の目と比べる
      for (const c of kids) {
        if (!alive()) return; if (c.out || par.out) continue;
        const cr = await rollTurn(r, P.indexOf(c), alive); if (!cr) return;
        const pay = settle(r, par, c, pr, cr), m = childMult(pr, cr);
        broadcast(r, { t: 'pay', pays: [pay], head: m > 0 ? `子の勝ち ×${m}` : m < 0 ? `親の勝ち ×${-m}` : '分け', sub: `${c.name} ${pay.amt ? (pay.to === P.indexOf(c) ? '+' : '−') : '±'}${pay.amt.toLocaleString('ja-JP')}` });
        sendRoom(r); await sleep(1500);
      }
    }
    r.turn = -1; r.parent = (r.parent + 1) % n;
  }
  if (!alive()) return;
  const rank = P.map((p, i) => ({ i, id: p.id, name: p.name, chips: p.chips })).sort((a, b) => b.chips - a.chips);
  r.phase = 'end'; broadcast(r, { t: 'end', rank, start: r.cfg.chips }); sendRoom(r);
}
async function rollTurn(r, pi, alive) {
  const P = r.players, pl = P[pi];
  r.turn = pi; pl.res = null; sendRoom(r);
  for (let i = 0; i < 3; i++) {
    broadcast(r, { t: 'turn', pi, try: i });
    const got = await waitFor(r, 'throw', [pl], THROW_MS, () => ({ power: 0.35 + Math.random() * 0.3, aim: Math.random() * 0.7 - 0.35, auto: true }), { tryIdx: i });
    if (!alive()) return null;
    const t = got.get(pl) || {}, power = clamp(+t.power, 0, 1, 0.5), aim = clamp(+t.aim, -1, 1, 0);
    const seed = crypto.randomInt(0, 2 ** 31 - 1);          // 投げたあとに決める
    const sim = PHYS.simulate(PHYS.setup(seed), power, aim);
    const out = sim.res.some((x) => x.out), vals = sim.res.map((x) => FACES[x.axis]);
    const j = out ? SHON : judge(vals); pl.res = { k: j.k, name: j.name };
    const last = j.k !== 'none' && j.k !== 'shon' ? true : i === 2;
    broadcast(r, { t: 'roll', pi, try: i, seed, power, aim, vals, out, j: { k: j.k, name: j.name }, auto: !!t.auto, last });
    sendRoom(r);
    const big = ['pin', 'zoro', '456'].includes(j.k);
    await sleep(sim.dur * 1000 + (big ? 1900 : 1350) + 500); if (!alive()) return null;
    if (j.k === 'shon') return j;                             // ションベンは即負け
    if (j.k !== 'none') return j;
  }
  return pl.res && pl.res.k === 'none' ? { k: 'none', name: '目なし', rank: 0 } : pl.res;
}
function clamp(v, a, b, d) { return Number.isFinite(v) ? Math.max(a, Math.min(b, v)) : d; }
function settle(r, par, c, pr, cr) {   // 戻り値 { from, to, amt }（席の番号）
  const P = r.players, m = childMult(pr, cr);
  let from = par, to = c, amt = 0;
  if (m > 0) amt = Math.round(m * c.bet); else if (m < 0) { from = c; to = par; amt = Math.round(-m * c.bet); }
  amt = Math.min(amt, from.chips); from.chips -= amt; to.chips += amt;
  for (const p of [from, to]) if (p.chips < 100) p.out = true;
  return { from: P.indexOf(from), to: P.indexOf(to), amt };
}

/* ---------- メッセージ ---------- */
function handle(c, m) {
  if (!m || typeof m.t !== 'string') return;
  if (m.t === 'hello') {
    let p = typeof m.token === 'string' ? players.get(m.token) : null;
    if (p && p.conn && p.conn !== c) { p.conn.player = null; p.conn.sock.destroy(); }
    if (!p) { const token = crypto.randomBytes(16).toString('hex'); p = { token, id: crypto.randomBytes(4).toString('hex'), name: cleanName(m.name), room: null, conn: null }; players.set(token, p); }
    if (m.name) p.name = cleanName(m.name);
    p.conn = c; c.player = p; p.seen = Date.now();
    c.send({ t: 'welcome', token: p.token, id: p.id, name: p.name });
    const r = p.room;
    if (r) { r.touched = Date.now(); sendRoom(r); promptOne(r, p); }
    return;
  }
  const p = c.player; if (!p) return;
  p.seen = Date.now();
  const r = p.room;
  switch (m.t) {
    case 'name': p.name = cleanName(m.name); if (r) sendRoom(r); break;
    case 'create': if (m.name) p.name = cleanName(m.name); createRoom(p); break;
    case 'join': if (m.name) p.name = cleanName(m.name); joinRoom(p, m.code); break;
    case 'leave': leaveRoom(p); c.send({ t: 'left' }); break;
    case 'cfg':
      if (r && r.phase !== 'play' && r.players[0] === p) {
        if (CHIP_CHOICES.includes(+m.chips)) r.cfg.chips = +m.chips;
        if (LAP_CHOICES.includes(+m.laps)) r.cfg.laps = +m.laps;
        for (const x of r.players) resetSeat(x, r); sendRoom(r);
      }
      break;
    case 'start':
      if (r && r.phase !== 'play' && r.players[0] === p) {
        if (r.players.length < 2) { send(p, { t: 'error', msg: '2人以上そろってから始めてください。' }); break; }
        r.players = r.players.filter((x) => online(x)); if (r.players.length < 2) { sendRoom(r); break; }
        play(r).catch((e) => console.error(e));
      }
      break;
    case 'again':   // 結果のあと、同じ部屋で待合にもどる
      if (r && r.phase === 'end' && r.players[0] === p) {
        r.players = r.players.filter((x) => online(x) && !x.left); r.phase = 'lobby'; r.round = 0; r.turn = -1;
        for (const x of r.players) resetSeat(x, r); sendRoom(r);
      }
      break;
    case 'bet': if (r && r.wait && r.wait.kind === 'bet' && r.wait.id === m.id) answer(r, p, +m.amt || 0); break;
    case 'throw': if (r && r.wait && r.wait.kind === 'throw' && r.wait.id === m.id) answer(r, p, { power: +m.power, aim: +m.aim }); break;
    case 'ping': c.send({ t: 'pong' }); break;
    default: break;
  }
}
function onClose(c) {
  const p = c.player; if (!p || p.conn !== c) return;
  p.conn = null; p.seen = Date.now();
  const r = p.room; if (!r) return;
  if (r.phase === 'lobby' || r.phase === 'end') { setTimeout(() => { if (!p.conn && p.room === r && r.phase !== 'play') { leaveRoom(p); } }, 60000).unref(); }
  else nudge(r, p);
  sendRoom(r);
}
setInterval(() => {
  const now = Date.now();
  for (const p of players.values()) if (!p.conn && now - p.seen > IDLE_MS) { if (p.room) leaveRoom(p); players.delete(p.token); }
  for (const r of rooms.values()) if (!r.players.some(online) && now - r.touched > IDLE_MS) dropRoom(r);
}, 60000).unref();

if (require.main === module) server.listen(PORT, HOST, () => console.log(`chinchiro server on ${HOST}:${PORT}`));
module.exports = { server, judge, childMult, rooms, players };
