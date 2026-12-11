// 対戦の部屋。ホストが正（ホストが判定・配る）。中継は relay.js、CPU 対戦は同じ形をローカルで動かす。
//
// やりとり（仮想接続の上の JSON 文字列。どれも 2KB 以下）
//  ゲスト→ホスト: hello{v,pin,name,grade,av} / ready{on} / prog{p,w} / fin{keys,miss,ms} / emote{s} / bye
//  ホスト→ゲスト: welcome{you} / reject{why} / lobby{ps,cfg,phase} / start{words,delay} / state{ps} / result{rows} / emote{id,s}
import { Relay, rnd } from './relay.js';

export const MAX_PLAYERS = 6;
// スタンプ（自由なチャットはなし）。表示は固定の文と顔だけ
export const EMOTES = [
  { text: 'よろしく！', face: 'happy' }, { text: 'がんばれ！', face: 'wink' }, { text: 'はやい！', face: 'wow' }, { text: 'ナイス！', face: 'happy' },
  { text: 'まけないぞ', face: 'wink' }, { text: 'あせる〜', face: 'sad' }, { text: 'ありがとう', face: 'happy' }, { text: 'またね！', face: 'idle' },
];
const PROTO = 1;
const MAX_MSG = 2048;

/* ---------- 検査 ---------- */
const isStr = (v, max) => typeof v === 'string' && v.length <= max;
const isInt = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;
const isNum = (v, lo, hi) => typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi;
const isBool = (v) => typeof v === 'boolean';
// きせかえ（looks.js の encodeLook）。なくてもよい・古い相手は無視する。中身は受けた側が一覧と照らして使う
const isLk = (v) => v === undefined || (typeof v === 'string' && v.length <= 60 && /^[a-z0-9-]{1,10}(\.[a-z0-9-]{1,10}){4}$/.test(v));

/** 子どもに見せる名前：文字・数字だけ、12 文字まで、長い数字（電話番号など）は伏せる */
export function cleanName(s) {
  let x = String(s || '').normalize('NFKC').replace(/[^\p{L}\p{N}ー・ 　]/gu, '').trim().slice(0, 12);
  x = x.replace(/\d{4,}/g, (m) => '＊'.repeat(m.length));
  return x || 'プレイヤー';
}

const GUEST_SCHEMA = {
  hello: (m) => isInt(m.v, 1, 9) && isStr(m.pin, 4) && isStr(m.name, 40) && isInt(m.grade, 1, 7) && isInt(m.av, 0, 5) && isLk(m.lk),
  ready: (m) => isBool(m.on),
  prog: (m) => isNum(m.p, 0, 1) && isInt(m.w, 0, 100),
  fin: (m) => isInt(m.keys, 0, 20000) && isInt(m.miss, 0, 20000) && isInt(m.ms, 500, 900000),
  emote: (m) => isInt(m.s, 0, EMOTES.length - 1),
  bye: () => true,
};
const word = (w) => w && isStr(w.t, 80) && isStr(w.k, 80) && (w.m === undefined || isStr(w.m, 60));
const player = (p) => p && isStr(p.id, 12) && isStr(p.name, 40) && isInt(p.grade, 1, 7) && isInt(p.av, 0, 5) && isLk(p.lk) && isBool(p.ready) && isBool(p.host) && isBool(p.cpu);
const HOST_SCHEMA = {
  welcome: (m) => isStr(m.you, 12),
  reject: (m) => isStr(m.why, 24),
  lobby: (m) => Array.isArray(m.ps) && m.ps.length <= MAX_PLAYERS && m.ps.every(player) && m.cfg && isInt(m.cfg.n, 3, 20) && isBool(m.cfg.hc) && isStr(m.phase, 10),
  start: (m) => Array.isArray(m.words) && m.words.length >= 1 && m.words.length <= 20 && m.words.every(word) && isInt(m.delay, 0, 10000) && (m.lang === 'ja' || m.lang === 'en'),
  state: (m) => Array.isArray(m.ps) && m.ps.length <= MAX_PLAYERS && m.ps.every(x => Array.isArray(x) && isStr(x[0], 12) && isNum(x[1], 0, 1) && isInt(x[2], 0, 2)),
  result: (m) => Array.isArray(m.rows) && m.rows.length <= MAX_PLAYERS && m.rows.every(r => r && isStr(r.id, 12) && isInt(r.place, 0, 6) && isInt(r.ms, 0, 900000) && isNum(r.acc, 0, 1) && isNum(r.cpm, 0, 2000)),
  emote: (m) => isStr(m.id, 12) && isInt(m.s, 0, EMOTES.length - 1),
};

function parse(raw, schema) {
  if (typeof raw !== 'string' || raw.length > MAX_MSG) return null;
  let m; try { m = JSON.parse(raw); } catch { return null; }
  if (!m || typeof m !== 'object' || Array.isArray(m) || typeof m.t !== 'string') return null;
  const ok = schema[m.t];
  return ok && ok(m) ? m : null;
}

/** 1 秒に rate 個まで（ためられるのは burst 個） */
class Bucket {
  constructor(rate, burst) { this.rate = rate; this.burst = burst; this.tokens = burst; this.at = performance.now(); }
  take() {
    const now = performance.now();
    this.tokens = Math.min(this.burst, this.tokens + (now - this.at) / 1000 * this.rate); this.at = now;
    if (this.tokens < 1) return false;
    this.tokens -= 1; return true;
  }
}

class Emitter {
  constructor() { this.h = {}; }
  on(ev, fn) { (this.h[ev] ||= new Set()).add(fn); return () => this.h[ev].delete(fn); }
  emit(ev, ...a) { this.h[ev]?.forEach(f => { try { f(...a); } catch (e) { console.error(e); } }); }
}

/* =========================================================
   ホスト（ネット対戦の部屋主 と CPU 対戦 の両方）
   ========================================================= */
export class HostRoom extends Emitter {
  /**
   * @param {object} o
   * @param {object} o.me { name, grade, av }
   * @param {(cfg, players) => Promise<{words, lang, perPlayer?}>} o.makeWords 出題を作る
   * @param {boolean} o.online 中継を使うか（false で CPU 対戦）
   */
  constructor({ me, makeWords, online = true }) {
    super();
    this.isHost = true; this.online = online; this.makeWords = makeWords;
    this.you = 'h';
    this.players = [{ id: 'h', name: cleanName(me.name), grade: me.grade, av: me.av, lk: isLk(me.lk) ? me.lk : undefined, ready: true, host: true, cpu: false }];
    this.cfg = { n: 8, hc: true };
    this.phase = 'lobby';
    this.conns = new Map(); // id → { conn, bucket, strikes }
    this.prog = new Map();  // id → { p, done(0/1/2=left), ms, keys, miss }
    this.code = ''; this.relay = null; this.seq = 0;
    this.timers = [];
  }

  /** 中継に部屋を開く。コード（4けた-2けた）を返す */
  async openRoom() {
    this.relay = new Relay();
    await this.relay.connect();
    this.relay.onDown = () => { this.emit('closed', 'down'); };
    for (let i = 0; i < 8; i++) {
      const room = String(1000 + Math.floor(Math.random() * 9000));
      try {
        await this.relay.open('kp-tg' + room);
        this.pin = String(Math.floor(Math.random() * 100)).padStart(2, '0');
        this.code = `${room}-${this.pin}`;
        this.relay.onConn = (c) => this._incoming(c);
        return this.code;
      } catch (e) {
        if (e.message !== 'unavailable-id') throw e;
      }
    }
    throw new Error('busy');
  }

  /** ランダム対戦：サーバーが組んだ部屋（relay はもう部屋の id で登録ずみ）をそのまま使う */
  adopt(relay, { pin, n, nick }) {
    this.relay = relay;
    this.random = true; this.expect = n;
    this.pin = pin; this.code = '';
    if (nick) this.players[0].name = cleanName(nick);
    relay.onDown = () => { this.emit('closed', 'down'); };
    relay.onConn = (c) => this._incoming(c);
  }

  _incoming(conn) {
    const rec = { conn, bucket: new Bucket(15, 30), strikes: 0, id: null };
    const helloTimer = setTimeout(() => { if (!rec.id) conn.close(); }, 6000);
    conn.onData = (raw) => {
      if (!rec.bucket.take()) { if (++rec.strikes > 40) this._kick(rec, 'rate'); return; }
      const m = parse(raw, GUEST_SCHEMA);
      if (!m) { if (++rec.strikes > 20) this._kick(rec, 'bad'); return; }
      if (!rec.id) {
        if (m.t !== 'hello') return;
        clearTimeout(helloTimer);
        if (m.v !== PROTO) return this._reject(conn, 'version');
        if (m.pin !== this.pin) return this._reject(conn, 'pin');
        if (this.phase !== 'lobby') return this._reject(conn, 'playing');
        if (this.players.length >= MAX_PLAYERS) return this._reject(conn, 'full');
        rec.id = 'p' + (++this.seq);
        this.conns.set(rec.id, rec);
        this.players.push({ id: rec.id, name: cleanName(m.name), grade: m.grade, av: m.av, lk: m.lk, ready: false, host: false, cpu: false });
        conn.send({ t: 'welcome', you: rec.id });
        this._lobby();
        this.emit('join', rec.id);
        return;
      }
      this._guestMsg(rec.id, m);
    };
    conn.onClose = () => { clearTimeout(helloTimer); if (rec.id) this._left(rec.id); };
  }

  _reject(conn, why) { conn.send({ t: 'reject', why }); setTimeout(() => conn.close(), 200); }
  _kick(rec, why) { try { rec.conn.send({ t: 'reject', why }); } catch { /* noop */ } rec.conn.close(); if (rec.id) this._left(rec.id); }

  _left(id) {
    this.conns.delete(id);
    if (this.phase === 'lobby') {
      this.players = this.players.filter(p => p.id !== id);
      this._lobby();
    } else {
      const pr = this.prog.get(id);
      if (pr && !pr.done) { pr.done = 2; this._state(true); this._maybeEnd(); }
      const p = this.players.find(x => x.id === id); if (p) p.left = true;
    }
    this.emit('leave', id);
  }

  _guestMsg(id, m) {
    const p = this.players.find(x => x.id === id);
    if (!p) return;
    switch (m.t) {
      case 'ready': if (this.phase === 'lobby') { p.ready = m.on; this._lobby(); } break;
      case 'prog': this._progress(id, m.p, m.w); break;
      case 'fin': this._finish(id, m); break;
      case 'emote': this._emote(id, m.s); break;
      case 'bye': this.conns.get(id)?.conn.close(); this._left(id); break;
      default:
    }
  }

  _bcast(obj, except) {
    for (const [id, rec] of this.conns) if (id !== except) rec.conn.send(obj);
  }

  _lobby() {
    const msg = { t: 'lobby', ps: this.players.map(({ id, name, grade, av, lk, ready, host, cpu }) => ({ id, name, grade, av, lk, ready, host, cpu })), cfg: this.cfg, phase: this.phase };
    this._bcast(msg);
    this.emit('lobby', msg);
  }

  /* ---- 部屋主の操作 ---- */
  setCfg(cfg) { if (this.phase !== 'lobby') return; this.cfg = { n: Math.max(3, Math.min(20, cfg.n | 0 || 8)), hc: !!cfg.hc }; this._lobby(); }
  addCpu(level) {
    if (this.players.length >= MAX_PLAYERS) return;
    const names = { 1: 'ロボのすけ', 2: 'キーボット', 3: 'ハヤウチZ' };
    const id = 'c' + (++this.seq);
    this.players.push({ id, name: names[level] || 'CPU', grade: 4, av: (this.seq + 2) % 6, ready: true, host: false, cpu: true, level });
    this._lobby();
  }
  canStart() { return this.phase === 'lobby' && this.players.length >= 2 && this.players.every(p => p.ready); }
  setReady() { /* ホストはいつも準備OK */ }

  async start() {
    if (!this.canStart()) return false;
    this.phase = 'race';
    const w = await this.makeWords(this.cfg, this.players);
    this.lang = w.lang;
    this.prog.clear();
    const delay = 3200;
    this.startAt = performance.now() + delay;
    for (const p of this.players) {
      this.prog.set(p.id, { p: 0, w: 0, done: 0, ms: 0, keys: 0, miss: 0, at: 0 });
      const words = (w.perPlayer && w.perPlayer[p.id]) || w.words;
      if (p.id === 'h') this.myWords = words;
      else if (!p.cpu) this.conns.get(p.id)?.conn.send({ t: 'start', words, delay, lang: w.lang });
      else p.words = words;
    }
    this._lobby();
    this.emit('start', { words: this.myWords, delay, lang: w.lang });
    // CPU を動かす
    this.players.filter(p => p.cpu).forEach(p => this._runCpu(p));
    this.stateTimer = setInterval(() => this._state(), 200);
    this.timers.push(setTimeout(() => this._end(), delay + 180000)); // 3分で打ち切り
    return true;
  }

  _runCpu(p) {
    const total = p.words.reduce((a, x) => a + x.k.length, 0) * (this.lang === 'en' ? 1 : 2.1);
    const cpm = { 1: 70, 2: 130, 3: 210 }[p.level] || 120;
    const acc = { 1: 0.86, 2: 0.93, 3: 0.97 }[p.level] || 0.92;
    let typed = 0;
    const iv = setInterval(() => {
      if (this.phase !== 'race') { clearInterval(iv); return; }
      if (performance.now() < this.startAt) return;
      typed += (cpm / 60 / 5) * (0.6 + Math.random() * 0.8);
      const p01 = Math.min(1, typed / total);
      this._progress(p.id, p01, Math.floor(p01 * p.words.length));
      if (p01 >= 1) {
        clearInterval(iv);
        const ms = Math.round(performance.now() - this.startAt);
        const keys = Math.round(total);
        this._finish(p.id, { keys, miss: Math.round(keys * (1 - acc) / acc), ms });
      }
    }, 200);
    this.timers.push(iv);
  }

  _progress(id, p, w) {
    const pr = this.prog.get(id);
    if (!pr || pr.done || this.phase !== 'race') return;
    pr.p = Math.max(pr.p, Math.min(0.999, p)); pr.w = w;
  }

  _finish(id, m) {
    const pr = this.prog.get(id);
    if (!pr || pr.done || this.phase !== 'race') return;
    // ホストの時計で決める（ゲストの申告はおかしければ直す）
    const hostMs = Math.max(0, Math.round(performance.now() - this.startAt));
    const local = this.players.find(p => p.id === id)?.cpu || id === 'h';
    const ms = local ? m.ms : Math.max(m.ms, Math.min(hostMs, m.ms + 3000));
    if (!local && m.keys > ms / 25) return; // ありえない速さ（ゲストの申告）
    Object.assign(pr, { p: 1, done: 1, ms, keys: m.keys, miss: m.miss, at: hostMs });
    this._state(true);
    this._maybeEnd();
  }

  _maybeEnd() {
    const all = [...this.prog.values()];
    if (all.every(x => x.done)) { this._end(); return; }
    // 1 人目がゴールしてから 45 秒で終わり
    if (!this.endTimer && all.some(x => x.done === 1)) this.endTimer = setTimeout(() => this._end(), 45000);
  }

  _end() {
    if (this.phase !== 'race') return;
    this.phase = 'result';
    clearInterval(this.stateTimer); clearTimeout(this.endTimer); this.endTimer = null;
    const rows = this.players.map(p => {
      const pr = this.prog.get(p.id) || {};
      const tot = (pr.keys || 0) + (pr.miss || 0);
      return { id: p.id, ms: pr.done === 1 ? pr.ms : 0, acc: tot ? pr.keys / tot : 0, cpm: pr.ms ? pr.keys / (pr.ms / 60000) : 0, p: pr.p || 0, fin: pr.done === 1, at: pr.at || 0 };
    });
    rows.sort((a, b) => (b.fin - a.fin) || (a.fin ? a.at - b.at : b.p - a.p));
    rows.forEach((r, i) => { r.place = i + 1; });
    const msg = { t: 'result', rows: rows.map(({ id, place, ms, acc, cpm }) => ({ id, place, ms, acc: Math.round(acc * 1000) / 1000, cpm: Math.round(cpm) })) };
    this._bcast(msg);
    this.emit('result', msg);
    this._lobby();
  }

  _state(force) {
    if (this.phase !== 'race') return;
    const ps = [...this.prog.entries()].map(([id, x]) => [id, Math.round(x.p * 1000) / 1000, x.done]);
    const sig = JSON.stringify(ps);
    if (!force && sig === this._lastSig) return;
    this._lastSig = sig;
    this._bcast({ t: 'state', ps });
    this.emit('state', { ps });
  }

  _emote(id, s) {
    const now = performance.now();
    const p = this.players.find(x => x.id === id); if (!p) return;
    if (p.lastEmote && now - p.lastEmote < 800) return;
    p.lastEmote = now;
    const msg = { t: 'emote', id, s };
    this._bcast(msg);
    this.emit('emote', msg);
  }

  /* ---- 自分（ホスト）のプレイ ---- */
  progress(p, w) { this._progress('h', p, w); }
  finish(stats) { this._finish('h', stats); }
  emote(s) { this._emote('h', s); }

  backToLobby() {
    if (this.phase === 'race') return;
    this.phase = 'lobby';
    this.players = this.players.filter(p => !p.left);
    this.players.forEach(p => { if (!p.host && !p.cpu) p.ready = false; });
    this._lobby();
  }

  leave() {
    this.phase = 'closed';
    this.timers.forEach(x => { clearTimeout(x); clearInterval(x); });
    clearInterval(this.stateTimer); clearTimeout(this.endTimer);
    for (const rec of this.conns.values()) rec.conn.close();
    this.relay?.close();
  }
}

/* =========================================================
   ゲスト
   ========================================================= */
export class GuestRoom extends Emitter {
  constructor({ me }) {
    super();
    this.isHost = false; this.me = me; this.players = []; this.cfg = { n: 8, hc: true }; this.phase = 'lobby';
    this.bucket = new Bucket(25, 60);
    this.lastProg = 0;
  }

  /** コード「1234-56」で入る */
  async join(code) {
    const m = /^(\d{4})-?(\d{2})$/.exec(String(code).replace(/\s/g, ''));
    if (!m) throw new Error('code');
    this.relay = new Relay();
    await this.relay.connect();
    return this._enter('kp-tg' + m[1], m[2]);
  }

  /** ランダム対戦：サーバーが組んだ部屋へ（待ち行列に使った relay のまま） */
  async joinRandom(relay, { room, pin, nick }) {
    this.relay = relay; this.random = true;
    if (nick) this.me = { ...this.me, name: nick };
    return this._enter(room, pin);
  }

  async _enter(roomId, pin) {
    await this.relay.open('kp-tgg' + rnd(10));
    let conn;
    try { conn = await this.relay.dial(roomId); } catch { this.relay.close(); throw new Error('noroom'); }
    this.conn = conn;
    return new Promise((resolve, reject) => {
      const to = setTimeout(() => { reject(new Error('timeout')); this.leave(); }, 7000);
      conn.onData = (raw) => {
        if (!this.bucket.take()) return;
        const x = parse(raw, HOST_SCHEMA);
        if (!x) return;
        if (x.t === 'welcome') { clearTimeout(to); this.you = x.you; resolve(); return; }
        if (x.t === 'reject') { clearTimeout(to); reject(new Error(x.why)); this.emit('closed', x.why); this.leave(); return; }
        this._hostMsg(x);
      };
      conn.onClose = () => { clearTimeout(to); reject(new Error('closed')); if (this.phase !== 'closed') this.emit('closed', 'host'); };
      this.relay.onDown = () => { if (this.phase !== 'closed') this.emit('closed', 'down'); };
      conn.send({ t: 'hello', v: PROTO, pin, name: cleanName(this.me.name), grade: this.me.grade, av: this.me.av, lk: isLk(this.me.lk) ? this.me.lk : undefined });
    });
  }

  _hostMsg(x) {
    switch (x.t) {
      case 'lobby':
        this.players = x.ps.map(p => ({ ...p, name: cleanName(p.name) }));
        this.cfg = x.cfg;
        if (x.phase === 'lobby' && this.phase === 'result') this.phase = 'lobby';
        this.emit('lobby', x);
        break;
      case 'start': this.phase = 'race'; this.emit('start', { words: x.words, delay: x.delay, lang: x.lang }); break;
      case 'state': this.emit('state', x); break;
      case 'result': this.phase = 'result'; this.emit('result', x); break;
      case 'emote': this.emit('emote', x); break;
      default:
    }
  }

  setReady(on) { this.conn?.send({ t: 'ready', on: !!on }); }
  progress(p, w) {
    const now = performance.now();
    if (now - this.lastProg < 150 && p < 1) return;
    this.lastProg = now;
    this.conn?.send({ t: 'prog', p: Math.round(Math.min(1, Math.max(0, p)) * 1000) / 1000, w });
  }
  finish({ keys, miss, ms }) { this.conn?.send({ t: 'fin', keys, miss, ms: Math.max(500, Math.round(ms)) }); }
  emote(s) { this.conn?.send({ t: 'emote', s }); }
  leave() {
    if (this.phase === 'closed') return;
    this.phase = 'closed';
    try { this.conn?.send({ t: 'bye' }); } catch { /* noop */ }
    setTimeout(() => this.relay?.close(), 100);
  }
}
