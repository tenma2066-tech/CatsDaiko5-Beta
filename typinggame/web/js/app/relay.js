// /ws 中継の窓口。1 本の WebSocket の上に「仮想接続（cid）」を何本も張る。
// サーバーは中身を見ないので、ここでは文字列 d を運ぶだけ。中身の検査は room.js。

const rnd = (n) => {
  const a = new Uint8Array(n); crypto.getRandomValues(a);
  return [...a].map(x => 'abcdefghijklmnopqrstuvwxyz0123456789'[x % 36]).join('');
};

export class VConn {
  constructor(relay, cid, peer) {
    this.relay = relay; this.cid = cid; this.peer = peer; this.open = true;
    this.onData = null; this.onClose = null;
  }
  send(obj) {
    if (!this.open) return false;
    const d = typeof obj === 'string' ? obj : JSON.stringify(obj);
    if (d.length > 4096) return false;
    return this.relay._send({ k: 'data', cid: this.cid, d });
  }
  close() {
    if (!this.open) return;
    this.open = false;
    this.relay._send({ k: 'close', cid: this.cid });
    this.relay.vc.delete(this.cid);
  }
  _closed() { if (!this.open) return; this.open = false; this.onClose?.(); }
}

export class Relay {
  constructor() {
    this.ws = null; this.id = null; this.vc = new Map(); this.pending = new Map();
    this.onConn = null; this.onDown = null; this.waitOpen = null;
    this.onQueue = null;   // ランダム対戦の知らせ { k:'queued'|'unqueued'|'match', … }
  }

  url() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${location.host}/ws`;
  }

  connect(timeoutMs = 8000) {
    return new Promise((resolve, reject) => {
      let ws;
      try { ws = new WebSocket(this.url()); } catch (e) { reject(e); return; }
      this.ws = ws;
      const to = setTimeout(() => { reject(new Error('timeout')); try { ws.close(); } catch { /* noop */ } }, timeoutMs);
      ws.onopen = () => { clearTimeout(to); resolve(); };
      ws.onerror = () => { clearTimeout(to); reject(new Error('ws')); };
      ws.onclose = () => { clearTimeout(to); this._down(); };
      ws.onmessage = (ev) => this._msg(ev.data);
    });
  }

  _send(o) {
    if (!this.ws || this.ws.readyState !== 1) return false;
    this.ws.send(JSON.stringify(o));
    return true;
  }

  _msg(raw) {
    if (typeof raw !== 'string' || raw.length > 8192) return;
    let m; try { m = JSON.parse(raw); } catch { return; }
    if (!m || typeof m !== 'object') return;
    switch (m.k) {
      case 'opened': this.id = m.id; this.waitOpen?.resolve(m.id); this.waitOpen = null; break;
      case 'queued': case 'unqueued': this.onQueue?.(m); break;
      case 'match': {
        if (typeof m.room !== 'string' || !/^kp-[A-Za-z0-9_-]{3,37}$/.test(m.room) || typeof m.pin !== 'string') break;
        if (m.host === true) this.id = m.room;   // サーバーがこの接続を部屋の id にしてくれている
        this.onQueue?.(m);
        break;
      }
      case 'err': {
        if (m.e === 'queue') { this.onQueue?.({ k: 'err' }); break; }
        if (m.cid && this.pending.has(m.cid)) { this.pending.get(m.cid).reject(new Error(m.e || 'err')); this.pending.delete(m.cid); }
        else if (this.waitOpen) { this.waitOpen.reject(new Error(m.e || 'err')); this.waitOpen = null; }
        break;
      }
      case 'ack': {
        const p = this.pending.get(m.cid); if (!p) break;
        this.pending.delete(m.cid);
        const c = new VConn(this, m.cid, p.to); this.vc.set(m.cid, c); p.resolve(c);
        break;
      }
      case 'conn': {
        if (typeof m.cid !== 'string' || this.vc.has(m.cid)) break;
        const c = new VConn(this, m.cid, String(m.from || ''));
        this.vc.set(m.cid, c);
        this.onConn ? this.onConn(c) : c.close();
        break;
      }
      case 'data': {
        const c = this.vc.get(m.cid);
        if (c && typeof m.d === 'string') c.onData?.(m.d);
        break;
      }
      case 'close': {
        const c = this.vc.get(m.cid);
        if (c) { this.vc.delete(m.cid); c._closed(); }
        break;
      }
      default:
    }
  }

  /** この接続に名前（id）をつける */
  open(id, timeoutMs = 6000) {
    return new Promise((resolve, reject) => {
      this.waitOpen = { resolve, reject };
      if (!this._send({ k: 'open', id })) { this.waitOpen = null; reject(new Error('down')); return; }
      setTimeout(() => { if (this.waitOpen) { this.waitOpen = null; reject(new Error('timeout')); } }, timeoutMs);
    });
  }

  /** ランダム対戦の待ち行列に並ぶ（サーバーが ことば・学年帯で 2〜4 人を組む） */
  queue({ lang, band, nick }) { return this._send({ k: 'queue', lang, band, nick: String(nick || '').slice(0, 12) }); }
  unqueue() { return this._send({ k: 'unqueue' }); }

  /** 相手 id へ仮想接続を開く */
  dial(to, timeoutMs = 6000) {
    const cid = 'c' + rnd(12);
    return new Promise((resolve, reject) => {
      this.pending.set(cid, { resolve, reject, to });
      if (!this._send({ k: 'connect', to, cid })) { this.pending.delete(cid); reject(new Error('down')); return; }
      setTimeout(() => { if (this.pending.has(cid)) { this.pending.delete(cid); reject(new Error('timeout')); } }, timeoutMs);
    });
  }

  _down() {
    for (const c of this.vc.values()) c._closed();
    this.vc.clear();
    for (const p of this.pending.values()) p.reject(new Error('down'));
    this.pending.clear();
    const was = this.ws; this.ws = null;
    if (was) this.onDown?.();
  }

  close() {
    const ws = this.ws; this.ws = null; this.onDown = null;
    for (const c of this.vc.values()) { c.open = false; }
    this.vc.clear();
    try { ws?.close(); } catch { /* noop */ }
  }
}

export { rnd };
