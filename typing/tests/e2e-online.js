'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
// PeerJS の API を BroadcastChannel で模倣（ネットワークなしで PeerTransport の経路を検証するため）
const MOCK_PEER = () => {
  class Emitter { constructor() { this.h = {}; } on(e, f) { (this.h[e] = this.h[e] || []).push(f); } emit(e, ...a) { (this.h[e] || []).forEach(f => f(...a)); } }
  const bc = new BroadcastChannel('mockpeer');
  const peers = new Map();
  class Conn extends Emitter { constructor(owner, remote, cid) { super(); this.owner = owner; this.peer = remote; this.cid = cid; this.open = false; }
    send(d) { bc.postMessage({ to: this.peer, from: this.owner.id, cid: this.cid, k: 'data', d }); }
    close() { if (!this.open) return; this.open = false; bc.postMessage({ to: this.peer, from: this.owner.id, cid: this.cid, k: 'close' }); this.emit('close'); } }
  class Peer extends Emitter {
    constructor(id) { super(); this.id = typeof id === 'string' ? id : 'mock-' + Math.random().toString(36).slice(2); this.conns = new Map(); peers.set(this.id, this); window.__peerCreated = (window.__peerCreated || 0) + 1; setTimeout(() => this.emit('open', this.id), 30); }
    connect(remote) { const cid = Math.random().toString(36).slice(2); const c = new Conn(this, remote, cid); this.conns.set(cid, c); bc.postMessage({ to: remote, from: this.id, cid, k: 'open' });
      setTimeout(() => { if (!c.open) { const e = new Error('peer-unavailable'); e.type = 'peer-unavailable'; this.emit('error', e); c.emit('error', e); } }, 1500); return c; }
    destroy() { for (const c of this.conns.values()) c.close(); peers.delete(this.id); }
    reconnect() {}
  }
  bc.onmessage = (e) => { const m = e.data; const p = peers.get(m.to); if (!p) return; let c = p.conns.get(m.cid);
    if (m.k === 'open') { c = new Conn(p, m.from, m.cid); p.conns.set(m.cid, c); c.open = true; p.emit('connection', c); setTimeout(() => c.emit('open'), 5); bc.postMessage({ to: m.from, from: p.id, cid: m.cid, k: 'ack' }); return; }
    if (!c) return;
    if (m.k === 'ack') { c.open = true; c.emit('open'); } else if (m.k === 'data') c.emit('data', m.d); else if (m.k === 'close') { c.open = false; c.emit('close'); } };
  window.Peer = Peer;
};
async function joinFlow(browser, local, port, tag) {
  const ctx = await browser.newContext({ viewport: { width: 1100, height: 900 } });
  if (!local) await ctx.addInitScript(MOCK_PEER);
  await ctx.addInitScript(() => { try { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true })); } catch (e) {} });
  const errs = [];
  const A = await ctx.newPage(); watch(A, errs, tag + 'host ');
  const B = await ctx.newPage(); watch(B, errs, tag + 'client ');
  const out = [];
  for (const p of [A, B]) { await p.goto(`http://localhost:${port}/`); await p.waitForTimeout(300); await p.evaluate(() => Online.lobby()); await p.waitForTimeout(150); if (local) await p.click('.chip:has-text("この たんまつだけ")'); }
  await A.click('button:has-text("へやを つくる")');
  await A.waitForSelector('.code-big', { timeout: 15000 });
  const code = (await A.textContent('.code-big')).replace(/\s/g, '');
  out.push('code=' + code + ' valid=' + /^[a-z0-9]{10}-[a-z0-9]{8}$/.test(code));
  await B.fill('.code-in', code);
  await B.click('button:has-text("はいる")');
  await B.waitForSelector('.online-room', { timeout: 15000 });
  await A.waitForTimeout(300);
  out.push('host sees players=' + await A.$$eval('.player', n => n.length));
  // まちがったコード → 拒否
  const C = await ctx.newPage(); watch(C, errs, tag + 'bad ');
  await C.goto(`http://localhost:${port}/`); await C.waitForTimeout(300); await C.evaluate(() => Online.lobby()); await C.waitForTimeout(100);
  if (local) await C.click('.chip:has-text("この たんまつだけ")');
  await C.fill('.code-in', code.slice(0, 11) + 'zzzzzzzz'); await C.click('button:has-text("はいる")');
  await C.waitForTimeout(2500);
  out.push('wrong code msg=' + (await C.textContent('.online .note[role=status]')).slice(0, 30));
  // 攻撃者: 生のトランスポートで不正メッセージを送る
  const atk = await C.evaluate(async ({ code, local }) => {
    const c = Proto.parseCode(code);
    const tr = local ? new Net.LocalTransport() : new Net.PeerTransport();
    await tr.open();
    const conn = await tr.connect(c.host);
    const got = [];
    conn.onmsg = (m) => got.push(m.slice(0, 60));
    const send = (o) => conn.send(typeof o === 'string' ? o : JSON.stringify(o));
    send('not json'); send('{"t":"hello"}'); send('x'.repeat(10000));
    send({ t: 'start', s: 1, r: c.host, mode: 'race', words: [], at: 0, limit: 90000, boss: 0 }); // ホスト専用を詐称
    send({ t: 'word', s: 2, r: c.host, i: 0, k: 99, m: 0, ms: 1 });                           // 挨拶前
    send('{"t":"stamp","s":3,"r":"' + c.host + '","id":"yoro","__proto__":{"p":1}}');
    for (let i = 0; i < 400; i++) send({ t: 'ping', s: 10 + i, r: c.host, n: i });          // 大量送信
    await new Promise(r => setTimeout(r, 1500));
    return { got: got.length, kicked: got.some(g => g.includes('"kick"')), polluted: ({}).p === 1 };
  }, { code, local });
  out.push('attacker: ' + JSON.stringify(atk));
  out.push('host players after attack=' + await A.$$eval('.player', n => n.length));
  // CPU を入れて、クライアント準備→開始
  await A.click('button:has-text("CPU（よわい）を いれる")');
  await B.click('button:has-text("じゅんび OK")');
  await A.waitForTimeout(400);
  await B.evaluate(() => { window.__ev = []; const c = Online.session.client; ['lost', 'back', 'joined', 'gone', 'kicked', 'end'].forEach(e => c.em.on(e, () => window.__ev.push(e + '@' + Math.round(performance.now())))); });
  await A.evaluate(() => { window.__flags = []; const h = Online.session.host; h.em.on('flag', f => window.__flags.push(f)); const o = h.onWord.bind(h); h.onWord = (p, m) => { window.__flags.push({ dbg: m, el: h.elapsed(), k: p.prog.k }); o(p, m); }; });
  await A.click('button:has-text("スタート！")');
  await A.waitForSelector('.play-online', { timeout: 5000 }); await B.waitForSelector('.play-online', { timeout: 5000 });
  await A.waitForTimeout(3300);
  // 両者タイプ（交互に）
  for (let r = 0; r < 12; r++) { await typeVisible(A, 8, { delay: 70 }); await typeVisible(B, 6, { delay: 70 }); }
  const lanes = await A.$$eval('.net-lane', n => n.map(x => x.textContent));
  out.push('lanes=' + lanes.join(' | '));
  out.push('anti-cheat flags=' + (await A.evaluate(() => window.__flags.filter(f => f.why).length)));
  await A.screenshot({ path: `tests/shots/online-${tag}play.png` });
  // ホストが全部うつまで（レースは誰かが完走で終了）
  for (let r = 0; r < 60 && !(await A.$('.results')); r++) await typeVisible(A, 25, { delay: 70 });
  await A.waitForSelector('.results', { timeout: 10000 }); await B.waitForSelector('.results', { timeout: 10000 });
  out.push('host result=' + await A.textContent('.results h1') + ' / client result=' + await B.textContent('.results h1'));
  await B.screenshot({ path: `tests/shots/online-${tag}result.png` });
  // へやに もどる → 再戦できる状態
  out.push('A buttons=' + (await A.$$eval('.res-actions button', n => n.map(x => x.textContent).join(','))) + ' B buttons=' + (await B.$$eval('.res-actions button', n => n.map(x => x.textContent).join(','))));
  await A.screenshot({ path: `tests/shots/dbgA.png` }); await B.screenshot({ path: `tests/shots/dbgB.png` });
  out.push('A modal=' + await A.evaluate(() => !!document.querySelector('.veil')) + ' B modal=' + await B.evaluate(() => !!document.querySelector('.veil')));
  out.push('B conn events=' + JSON.stringify(await B.evaluate(() => window.__ev.map(e => e.split('@')[0]))));
  await A.click('button:has-text("へやに もどる")', { timeout: 5000 }); await B.click('button:has-text("へやに もどる")', { timeout: 5000 });
  await A.waitForTimeout(1800);
  out.push('back to room host=' + !!(await A.$('.online-room')) + ' client=' + !!(await B.$('.online-room')));
  // 切断 → ホスト側で検知
  await B.close();
  await A.waitForTimeout(local ? 600 : 1500);
  out.push('after client close players=' + await A.$$eval('.player', n => n.length));
  out.push('peerjs path used=' + (local ? 'local' : await A.evaluate(() => window.__peerCreated)));
  await ctx.close();
  return { out, errs };
}
(async () => {
  const srv = await serve(8770);
  const browser = await launch();
  for (const local of [true, false]) {
    const { out, errs } = await joinFlow(browser, local, 8770, local ? 'L-' : 'P-');
    console.log(`== ${local ? 'LocalTransport' : 'PeerTransport(mock Peer)'} ==\n` + out.join('\n'));
    console.log('ERRORS: ' + (errs.join('\n') || 'none'));
  }
  await browser.close(); srv.close();
})();
