'use strict';
// 実行: node --test typinggame/server/test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { createApp } = require('./server.js');
const WA = require('./webauthn.js');
const { checkNick } = require('./ngwords.js');

const HOST = 'typing.test';
const ORIGIN = 'https://' + HOST;

/* ---------- 準備 ---------- */
function startApp(extra = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'typing-test-'));
  const app = createApp({ dataDir: dir, host: HOST, ...extra });
  return new Promise((res) => app.server.listen(0, '127.0.0.1', () => res({ app, dir, port: app.server.address().port })));
}
function stopApp(ctx) {
  return new Promise((res) => { ctx.app.closeAll(); ctx.app.server.close(() => { fs.rmSync(ctx.dir, { recursive: true, force: true }); res(); }); });
}

class Client {
  constructor(port) { this.port = port; this.jar = {}; }
  req(method, p, body, { origin = ORIGIN, raw } = {}) {
    return new Promise((resolve, reject) => {
      const data = raw !== undefined ? raw : body !== undefined ? JSON.stringify(body) : '';
      const headers = {};
      if (data) { headers['Content-Type'] = 'application/json'; headers['Content-Length'] = Buffer.byteLength(data); }
      if (origin) headers.Origin = origin;
      const ck = Object.entries(this.jar).map(([k, v]) => `${k}=${v}`).join('; ');
      if (ck) headers.Cookie = ck;
      const r = http.request({ host: '127.0.0.1', port: this.port, method, path: p, headers }, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          for (const sc of res.headers['set-cookie'] || []) {
            const [kv, ...attrs] = sc.split(';');
            const i = kv.indexOf('='), k = kv.slice(0, i).trim(), v = kv.slice(i + 1).trim();
            if (attrs.some((a) => /max-age=0\b/i.test(a.trim()))) delete this.jar[k]; else this.jar[k] = v;
          }
          let json = null; try { json = JSON.parse(Buffer.concat(chunks).toString()); } catch (e) { /* なし */ }
          resolve({ status: res.statusCode, json, headers: res.headers });
        });
      });
      r.on('error', reject);
      if (data) r.write(data);
      r.end();
    });
  }
  get(p) { return this.req('GET', p); }
  post(p, b, o) { return this.req('POST', p, b, o); }
}

/* ---------- テスト用の CBOR 書き出し（サーバーには無い） ---------- */
function cborEnc(v) {
  const head = (major, n) => {
    if (n < 24) return Buffer.from([(major << 5) | n]);
    if (n < 256) return Buffer.from([(major << 5) | 24, n]);
    if (n < 65536) { const b = Buffer.alloc(3); b[0] = (major << 5) | 25; b.writeUInt16BE(n, 1); return b; }
    const b = Buffer.alloc(5); b[0] = (major << 5) | 26; b.writeUInt32BE(n, 1); return b;
  };
  if (typeof v === 'number') return v >= 0 ? head(0, v) : head(1, -1 - v);
  if (Buffer.isBuffer(v)) return Buffer.concat([head(2, v.length), v]);
  if (typeof v === 'string') { const b = Buffer.from(v); return Buffer.concat([head(3, b.length), b]); }
  if (Array.isArray(v)) return Buffer.concat([head(4, v.length), ...v.map(cborEnc)]);
  const entries = v instanceof Map ? [...v] : Object.entries(v);
  return Buffer.concat([head(5, entries.length), ...entries.flatMap(([k, x]) => [cborEnc(k), cborEnc(x)])]);
}

/* ---------- テスト用の「認証器」 ---------- */
class FakeAuthenticator {
  constructor(alg = -7) {
    this.alg = alg;
    if (alg === -7) this.keys = crypto.generateKeyPairSync('ec', { namedCurve: 'P-256' });
    else this.keys = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
    this.credId = crypto.randomBytes(32);
    this.count = 0;
  }
  cose() {
    const j = this.keys.publicKey.export({ format: 'jwk' });
    if (this.alg === -7) return new Map([[1, 2], [3, -7], [-1, 1], [-2, WA.fromB64u(j.x)], [-3, WA.fromB64u(j.y)]]);
    return new Map([[1, 3], [3, -257], [-1, WA.fromB64u(j.n)], [-2, WA.fromB64u(j.e)]]);
  }
  authData({ rpId = HOST, flags = 0x05, attested = false, count = this.count }) {
    const cnt = Buffer.alloc(4); cnt.writeUInt32BE(count);
    const parts = [WA.sha256(Buffer.from(rpId)), Buffer.from([flags | (attested ? 0x40 : 0)]), cnt];
    if (attested) {
      const len = Buffer.alloc(2); len.writeUInt16BE(this.credId.length);
      parts.push(Buffer.alloc(16), len, this.credId, cborEnc(this.cose()));
    }
    return Buffer.concat(parts);
  }
  clientData(type, challenge, origin = ORIGIN) {
    return Buffer.from(JSON.stringify({ type, challenge, origin, crossOrigin: false }));
  }
  create(challenge, o = {}) {
    const authData = this.authData({ rpId: o.rpId, flags: o.flags !== undefined ? o.flags : 0x05, attested: true });
    const att = cborEnc(new Map([['fmt', 'none'], ['attStmt', new Map()], ['authData', authData]]));
    const id = WA.b64u(this.credId);
    return { id, rawId: id, type: 'public-key', response: {
      clientDataJSON: WA.b64u(this.clientData(o.type || 'webauthn.create', challenge, o.origin)),
      attestationObject: WA.b64u(att), transports: ['internal'],
    } };
  }
  get(challenge, uid, o = {}) {
    this.count += o.countStep !== undefined ? o.countStep : 1;
    const authData = this.authData({ rpId: o.rpId, flags: o.flags !== undefined ? o.flags : 0x05 });
    const cd = this.clientData(o.type || 'webauthn.get', challenge, o.origin);
    let sig = crypto.sign('sha256', Buffer.concat([authData, WA.sha256(cd)]), this.keys.privateKey);
    if (o.tamper) { sig = Buffer.from(sig); sig[sig.length - 1] ^= 1; }
    const id = WA.b64u(this.credId);
    return { id, rawId: id, type: 'public-key', response: {
      clientDataJSON: WA.b64u(cd), authenticatorData: WA.b64u(authData), signature: WA.b64u(sig),
      userHandle: uid ? WA.b64u(Buffer.from(uid)) : null,
    } };
  }
}

/* ---------- WebSocket の生クライアント ---------- */
function wsConnect(port, { origin = ORIGIN } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: '/ws', headers: {
      Connection: 'Upgrade', Upgrade: 'websocket', 'Sec-WebSocket-Version': '13',
      'Sec-WebSocket-Key': crypto.randomBytes(16).toString('base64'), Origin: origin,
    } });
    req.on('upgrade', (res, sock, head) => {
      const ws = { sock, buf: head || Buffer.alloc(0), queue: [], waiters: [], closed: false };
      const push = (m) => { const w = ws.waiters.shift(); if (w) w(m); else ws.queue.push(m); };
      const parse = () => {
        for (;;) {
          const b = ws.buf;
          if (b.length < 2) return;
          const op = b[0] & 15; let len = b[1] & 127, off = 2;
          if (len === 126) { if (b.length < 4) return; len = b.readUInt16BE(2); off = 4; }
          else if (len === 127) { if (b.length < 10) return; len = Number(b.readBigUInt64BE(2)); off = 10; }
          if (b.length < off + len) return;
          const payload = b.subarray(off, off + len);
          ws.buf = b.subarray(off + len);
          if (op === 1) push(JSON.parse(payload.toString()));
          else if (op === 9) ws.frame(10, payload);
          else if (op === 8) push({ k: '__closed' });
        }
      };
      sock.on('data', (d) => { ws.buf = Buffer.concat([ws.buf, d]); parse(); });
      sock.on('close', () => { ws.closed = true; push({ k: '__closed' }); });
      ws.frame = (op, payload) => {
        const mask = crypto.randomBytes(4), len = payload.length;
        let head;
        if (len < 126) head = Buffer.from([128 | op, 128 | len]);
        else if (len < 65536) { head = Buffer.alloc(4); head[0] = 128 | op; head[1] = 128 | 126; head.writeUInt16BE(len, 2); }
        else { head = Buffer.alloc(10); head[0] = 128 | op; head[1] = 128 | 127; head.writeBigUInt64BE(BigInt(len), 2); }
        const body = Buffer.from(payload); for (let i = 0; i < len; i++) body[i] ^= mask[i & 3];
        if (!sock.destroyed) sock.write(Buffer.concat([head, mask, body]));
      };
      ws.send = (o) => ws.frame(1, Buffer.from(JSON.stringify(o)));
      ws.next = (ms = 2000) => new Promise((res, rej) => {
        if (ws.queue.length) return res(ws.queue.shift());
        const t = setTimeout(() => rej(new Error('ws timeout')), ms);
        ws.waiters.push((m) => { clearTimeout(t); res(m); });
      });
      ws.close = () => sock.destroy();
      parse();
      resolve(ws);
    });
    req.on('response', (res) => resolve({ rejected: res.statusCode }));
    req.on('error', reject);
    req.end();
  });
}

/* ---------- ここからテスト ---------- */
let idSeq = 0;
async function signup(c, nick = 'たろう', pass = 'ねこねこ1234', grade = 3, loginId = 'user_' + (++idSeq)) {
  const r = await c.post('/api/signup', { loginId, nick, grade, pass });
  assert.equal(r.status, 200, JSON.stringify(r.json));
  return r.json;
}

test('ニックネームの確かめ', () => {
  assert.equal(checkNick('たろう').ok, true);
  assert.equal(checkNick(' ｻｸﾗ ').nick, 'サクラ');
  assert.equal(checkNick('しね').ok, false);
  assert.equal(checkNick('シ ー ネ').ok, false);
  assert.equal(checkNick('fuuuck').ok, false);
  assert.equal(checkNick('F.U.C.K').ok, false);
  assert.equal(checkNick('09012345678').reason, 'private');
  assert.equal(checkNick('<b>').reason, 'chars');
  assert.equal(checkNick('あいうえおかきくけこさしす').reason, 'long');
  assert.equal(checkNick('').reason, 'empty');
  assert.equal(checkNick('skill').ok, true);
  assert.equal(checkNick('かすみ').ok, true);
});

test('アカウント: 作成・ログイン・復活・プロフィール・パスワード変更', async () => {
  const ctx = await startApp();
  try {
    const c = new Client(ctx.port);
    assert.deepEqual((await c.get('/api/me')).json, { ok: true, user: null });
    const s = await signup(c, 'たろう', 'ねこねこ1234', 3, 'Taro_01');
    assert.equal(s.user.loginId, 'taro_01');   // 大文字は小文字にそろえる
    assert.equal(s.user.code, undefined);       // 6けたのログインコードは もう無い
    assert.deepEqual(Object.keys(s.user).sort(), ['created', 'grade', 'loginId', 'nick', 'uid']);
    assert.match(s.user.uid, /^u_[0-9a-f]{16}$/);
    assert.match(s.recovery, /^[A-Z2-9]{16}$/);
    assert.ok(c.jar.tg_sid);
    assert.equal((await c.get('/api/me')).json.user.nick, 'たろう');
    assert.equal((await c.get('/api/me')).json.user.loginId, 'taro_01');

    // 保存されたファイルにパスワード・復活用コードがそのまま入っていない
    ctx.app.store.flush();
    const file = fs.readFileSync(path.join(ctx.dir, 'typing.json'), 'utf8');
    assert.ok(!file.includes('ねこねこ1234') && !file.includes(s.recovery) && !file.includes(c.jar.tg_sid));

    // 入力の誤り
    const x = new Client(ctx.port);
    const su = (o) => x.post('/api/signup', { loginId: 'jiro_1', nick: 'じろう', grade: 1, pass: 'jiro-secret-9', ...o });
    assert.equal((await su({ nick: 'ばか' })).json.error, 'nick');
    assert.equal((await su({ grade: 9 })).json.error, 'grade');
    assert.equal((await su({ pass: 'abc1234' })).json.error, 'pass');            // 7もじ
    assert.equal((await su({ pass: 'a'.repeat(65) })).json.error, 'pass');
    for (const weak of ['12345678', 'password', 'Qwerty123', 'ｐａｓｓｗｏｒｄ', 'zzzzzzzzz']) assert.equal((await su({ pass: weak })).json.error, 'pass-weak', weak);
    assert.equal((await su({ loginId: 'jiro_long', pass: 'JIRO_LONG' })).json.error, 'pass-id');
    for (const bad of ['ab', 'a'.repeat(17), 'じろう', 'jiro-1', 'jiro 1', '', null]) assert.equal((await su({ loginId: bad })).json.error, 'id-format', String(bad));
    for (const tel of ['09012345678', 'tel_090123456', '123456']) assert.equal((await su({ loginId: tel })).json.error, 'id-private', tel);
    for (const ng of ['fuck_you', 'admin', 'sh1t_x']) assert.equal((await su({ loginId: ng })).json.error, 'id-ng', ng);
    let r = await su({ loginId: 'TARO_01' });
    assert.equal(r.status, 409); assert.equal(r.json.error, 'id-taken');
    assert.equal((await su({})).status, 200);   // 正しければ作れる

    // ログアウト → ログイン
    assert.equal((await c.post('/api/logout')).status, 200);
    assert.equal((await c.get('/api/me')).json.user, null);
    r = await c.post('/api/login', { loginId: 'taro_01', pass: 'まちがいまちがい' });
    assert.equal(r.status, 401); assert.equal(r.json.error, 'bad-login'); assert.ok(r.json.message);
    const noUser = await c.post('/api/login', { loginId: 'nobody_here', pass: 'ねこねこ1234' });
    assert.equal(noUser.status, 401); assert.equal(noUser.json.message, r.json.message);   // ID が無いのか パスワードが違うのか 分からない
    r = await c.post('/api/login', { loginId: ' TARO_01 ', pass: 'ねこねこ1234' });
    assert.equal(r.status, 200); assert.equal(r.json.user.uid, s.user.uid);
    assert.equal((await c.post('/api/login/code', { code: '123456', pass: 'x' })).status, 404);   // 旧 API は無い
    // 全角の数字でも同じパスワード
    const c2 = new Client(ctx.port);
    r = await c2.post('/api/login', { loginId: 'taro_01', pass: 'ねこねこ１２３４' });
    assert.equal(r.status, 200);

    // プロフィール
    r = await c.post('/api/profile', { nick: 'はなこ', grade: 5 });
    assert.equal(r.json.user.nick, 'はなこ'); assert.equal(r.json.user.grade, 5);
    assert.equal((await c.post('/api/profile', { nick: 'うんこ' })).json.error, 'nick');
    assert.equal((await new Client(ctx.port).post('/api/profile', { grade: 1 })).status, 401);

    // パスワードの変更: いまのパスワードが要る。ほかの端末（c2）は切れ、この端末は そのまま
    assert.equal((await new Client(ctx.port).post('/api/password', { pass: 'ねこねこ1234', newPass: 'うさぎうさぎ55' })).status, 401);
    r = await c.post('/api/password', { pass: 'ちがうちがう', newPass: 'うさぎうさぎ55' });
    assert.equal(r.status, 400); assert.equal(r.json.error, 'bad-pass');
    assert.equal((await c.post('/api/password', { pass: 'ねこねこ1234', newPass: 'password1' })).json.error, 'pass-weak');
    assert.equal((await c.post('/api/password', { pass: 'ねこねこ1234', newPass: 'short' })).json.error, 'pass');
    const c4 = new Client(ctx.port);
    assert.equal((await c4.post('/api/login', { loginId: 'taro_01', pass: 'ねこねこ1234' })).status, 200);
    r = await c.post('/api/password', { pass: 'ねこねこ1234', newPass: 'うさぎうさぎ55' });
    assert.equal(r.status, 200, JSON.stringify(r.json)); assert.equal(r.json.user.uid, s.user.uid);
    assert.equal((await c.get('/api/me')).json.user.uid, s.user.uid);
    assert.equal((await c4.get('/api/me')).json.user, null);
    assert.equal((await c2.get('/api/me')).json.user, null);
    assert.equal((await new Client(ctx.port).post('/api/login', { loginId: 'taro_01', pass: 'ねこねこ1234' })).status, 401);
    const c5 = new Client(ctx.port);
    assert.equal((await c5.post('/api/login', { loginId: 'taro_01', pass: 'うさぎうさぎ55' })).status, 200);

    // 復活: パスワードを作り直す。ほかの端末（c5）のログインは切れる
    assert.equal((await c.post('/api/login/recover', { loginId: 'taro_01', recovery: 'AAAAAAAAAAAAAAAA', newPass: 'いぬいぬいぬ12' })).status, 401);
    assert.equal((await c.post('/api/login/recover', { loginId: 'taro_01', recovery: s.recovery, newPass: '12345678' })).json.error, 'pass-weak');
    const fmt = s.recovery.slice(0, 4).toLowerCase() + '-' + s.recovery.slice(4, 8) + ' ' + s.recovery.slice(8);
    r = await c.post('/api/login/recover', { loginId: 'Taro_01', recovery: fmt, newPass: 'いぬいぬいぬ12' });
    assert.equal(r.status, 200, JSON.stringify(r.json));
    assert.notEqual(r.json.recovery, s.recovery);
    assert.equal((await c5.get('/api/me')).json.user, null);
    assert.equal((await c.get('/api/me')).json.user.uid, s.user.uid);
    assert.equal((await new Client(ctx.port).post('/api/login', { loginId: 'taro_01', pass: 'うさぎうさぎ55' })).status, 401);
    assert.equal((await new Client(ctx.port).post('/api/login', { loginId: 'taro_01', pass: 'いぬいぬいぬ12' })).status, 200);
    // 古い復活用コードは使えない
    assert.equal((await new Client(ctx.port).post('/api/login/recover', { loginId: 'taro_01', recovery: s.recovery, newPass: 'abcdefgh9' })).status, 401);

    // 再起動してもアカウントとログインは残る
    ctx.app.store.flush();
    const app2 = createApp({ dataDir: ctx.dir, host: HOST });
    await new Promise((res) => app2.server.listen(0, '127.0.0.1', res));
    const c3 = new Client(app2.server.address().port); c3.jar = { ...c.jar };
    assert.equal((await c3.get('/api/me')).json.user.uid, s.user.uid);
    assert.equal((await c3.get('/api/me')).json.user.loginId, 'taro_01');
    app2.closeAll(); await new Promise((res) => app2.server.close(res));
  } finally { await stopApp(ctx); }
});

test('移行: 前の 6けたコードの人は、コードがユーザーID・合言葉がパスワードになる', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'typing-test-'));
  try {
    // 前の形のデータを作る（短い合言葉・ログインコード）
    const salt = crypto.randomBytes(16).toString('hex');
    const hash = (sec, sl) => crypto.scryptSync(sec, Buffer.from(sl, 'hex'), 32, { N: 16384, r: 8, p: 1, maxmem: 64 * 1024 * 1024 }).toString('hex');
    const rsalt = crypto.randomBytes(16).toString('hex');
    const old = { v: 1, users: { u_00000000000000aa: { uid: 'u_00000000000000aa', nick: 'むかしの人', code: '482913', grade: 2, created: 1, pass: { salt, hash: hash('ねこ', salt) }, rec: { salt: rsalt, hash: hash('ABCDEFGHJKLMNPQR', rsalt) }, sessions: [], keys: [], rev: 0 } }, scores: { all: {}, week: { id: '', data: {} } } };
    fs.writeFileSync(path.join(dir, 'typing.json'), JSON.stringify(old));
    const app = createApp({ dataDir: dir, host: HOST });
    await new Promise((res) => app.server.listen(0, '127.0.0.1', res));
    try {
      // 起動しただけで書き直されている（一度だけ）
      const saved = JSON.parse(fs.readFileSync(path.join(dir, 'typing.json'), 'utf8')).users.u_00000000000000aa;
      assert.equal(saved.loginId, '482913'); assert.equal(saved.code, undefined);
      const c = new Client(app.server.address().port);
      let r = await c.post('/api/login', { loginId: '482913', pass: 'ねこ' });
      assert.equal(r.status, 200, JSON.stringify(r.json));
      assert.deepEqual(Object.keys(r.json.user).sort(), ['created', 'grade', 'loginId', 'nick', 'uid']);
      assert.equal(r.json.user.loginId, '482913');
      // 新しいパスワードには新しいきまり。変えたら古い合言葉は使えない
      assert.equal((await c.post('/api/password', { pass: 'ねこ', newPass: 'ねこ' })).json.error, 'pass');
      assert.equal((await c.post('/api/password', { pass: 'ねこ', newPass: 'ながい ひみつの ことば' })).status, 200);
      assert.equal((await new Client(app.server.address().port).post('/api/login', { loginId: '482913', pass: 'ねこ' })).status, 401);
      // 復活用コードも そのまま使える
      r = await new Client(app.server.address().port).post('/api/login/recover', { loginId: '482913', recovery: 'ABCD-EFGH-JKLM-NPQR', newPass: 'もどってきた2026' });
      assert.equal(r.status, 200, JSON.stringify(r.json));
      // 新しい人は 6けた数字を ID に できない（前の人と重ならない）
      assert.equal((await new Client(app.server.address().port).post('/api/signup', { loginId: '482913', nick: 'まね', grade: 1, pass: 'まねっこ12345' })).json.error, 'id-private');
    } finally { app.closeAll(); await new Promise((res) => app.server.close(res)); }
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('ログイン失敗は ID ごとに 10 回/時まで（パスワード変更はユーザーごと）', async () => {
  const ctx = await startApp();
  try {
    const c = new Client(ctx.port);
    const s = await signup(c);
    const x = new Client(ctx.port);
    for (let i = 0; i < 10; i++) assert.equal((await x.post('/api/login', { loginId: s.user.loginId, pass: 'xxxxxxxx' + i })).status, 401);
    let r = await x.post('/api/login', { loginId: s.user.loginId.toUpperCase(), pass: 'ねこねこ1234' });
    assert.equal(r.status, 429); assert.equal(r.json.error, 'rate');
    // 無い ID でも同じように数える
    for (let i = 0; i < 10; i++) assert.equal((await x.post('/api/login', { loginId: 'ghost_id', pass: 'xxxxxxxx' + i })).status, 401);
    assert.equal((await x.post('/api/login', { loginId: 'ghost_id', pass: 'xxxxxxxx' })).status, 429);
    // パスワード変更の「いまのパスワード」まちがいも 10 回まで
    for (let i = 0; i < 10; i++) assert.equal((await c.post('/api/password', { pass: 'xxxxxxxx' + i, newPass: 'あたらしいパス99' })).status, 400);
    r = await c.post('/api/password', { pass: 'ねこねこ1234', newPass: 'あたらしいパス99' });
    assert.equal(r.status, 429); assert.equal(r.json.error, 'rate');
  } finally { await stopApp(ctx); }
});

test('IP ごとの頻度制限', async () => {
  const ctx = await startApp({ limits: { apiPerMin: 5 } });
  try {
    const c = new Client(ctx.port);
    for (let i = 0; i < 5; i++) assert.equal((await c.get('/api/me')).status, 200);
    const r = await c.get('/api/me');
    assert.equal(r.status, 429); assert.equal(r.json.error, 'rate');
  } finally { await stopApp(ctx); }
});

test('CSRF: Origin がホスト自身でない POST は 403', async () => {
  const ctx = await startApp();
  try {
    const c = new Client(ctx.port);
    await signup(c);
    for (const origin of ['https://evil.example', 'http://' + HOST, null, 'https://' + HOST + '.evil.example']) {
      const r = await c.post('/api/profile', { nick: 'わるもの' }, { origin });
      assert.equal(r.status, 403, String(origin)); assert.equal(r.json.error, 'origin');
    }
    assert.equal((await c.get('/api/me')).json.user.nick, 'たろう');
    // JSON 以外・大きすぎる本文
    assert.equal((await c.req('POST', '/api/profile', undefined, { raw: '' })).status, 200);
    assert.equal((await c.post('/api/profile', { nick: 'x'.repeat(20000) })).status, 413);
    assert.equal((await c.req('POST', '/api/profile', undefined, { raw: '[1]' })).status, 400);
    assert.equal((await c.req('POST', '/api/profile', undefined, { raw: '{bad' })).status, 400);
    assert.equal((await c.get('/api/nothing')).status, 404);
  } finally { await stopApp(ctx); }
});

test('記録: rev と衝突', async () => {
  const ctx = await startApp();
  try {
    const a = new Client(ctx.port);
    const s = await signup(a);
    assert.equal((await new Client(ctx.port).get('/api/save')).status, 401);
    let r = await a.get('/api/save');
    assert.deepEqual(r.json, { ok: true, save: null, rev: 0 });
    r = await a.post('/api/save', { save: { lv: 1 }, rev: 0 });
    assert.equal(r.json.rev, 1);
    // 別の端末
    const b = new Client(ctx.port);
    await b.post('/api/login', { loginId: s.user.loginId, pass: 'ねこねこ1234' });
    r = await b.post('/api/save', { save: { lv: 2 }, rev: 1 });
    assert.equal(r.json.rev, 2);
    r = await a.post('/api/save', { save: { lv: 1.5 }, rev: 1 });
    assert.equal(r.status, 409); assert.equal(r.json.error, 'conflict'); assert.equal(r.json.rev, 2);
    r = await a.get('/api/save');
    assert.deepEqual(r.json.save, { lv: 2 }); assert.equal(r.json.rev, 2);
    assert.equal((await a.post('/api/save', { save: [1], rev: 2 })).status, 400);
    // 256KB を超える記録は断る。ちょうど収まるものは受け付ける
    const big = { s: 'a'.repeat(256 * 1024) };
    assert.equal((await a.post('/api/save', { save: big, rev: 2 })).status, 413);
    const ok = { s: 'a'.repeat(200 * 1024) };
    assert.equal((await a.post('/api/save', { save: ok, rev: 2 })).json.rev, 3);
  } finally { await stopApp(ctx); }
});

test('スコア: 確かめと計算・ランキング', async () => {
  const ctx = await startApp();
  try {
    const a = new Client(ctx.port), b = new Client(ctx.port), d = new Client(ctx.port);
    const sa = await signup(a, 'あきら', 'akira-pass-1', 2);
    await signup(b, 'みどり', 'midori-pass-2', 4);
    const base = { mode: 'time60', grade: 3, lang: 'ja', chars: 100, keys: 200, miss: 0, ms: 60000 };
    assert.equal((await d.post('/api/score', base)).status, 401);
    // ありえない値
    for (const bad of [
      { keys: 1300, chars: 100 },            // cpm > 1200
      { ms: 1000 },                           // 短すぎ
      { chars: 300 },                         // chars > keys
      { keys: 2500, ms: 60000, chars: 10 },   // keys > ms/25
      { mode: 'Bad Mode' }, { grade: 8 }, { lang: 'fr' }, { miss: -1 }, { keys: 1.5 },
    ]) {
      const r = await a.post('/api/score', { ...base, ...bad });
      assert.equal(r.status, 400, JSON.stringify(bad)); assert.equal(r.json.error, 'invalid');
    }
    let r = await a.post('/api/score', { ...base, miss: 50 });   // acc = 0.8 → 100*0.64 = 64
    assert.deepEqual(r.json, { ok: true, best: true, rank: 1 });
    r = await a.post('/api/score', { ...base, miss: 100 });      // 低い → best でない
    assert.equal(r.json.best, false);
    r = await b.post('/api/score', base);                         // 100
    assert.deepEqual(r.json, { ok: true, best: true, rank: 1 });
    r = await a.get('/api/ranking?mode=time60&grade=3&lang=ja&period=all');
    assert.equal(r.json.rows.length, 2);
    assert.deepEqual(r.json.rows.map((x) => [x.nick, x.score, x.grade]), [['みどり', 100, 4], ['あきら', 64, 2]]);
    assert.equal(r.json.rows[1].cpm, 200); assert.equal(r.json.rows[1].acc, 80);
    assert.deepEqual(r.json.me, { rank: 2, score: 64 });
    for (const row of r.json.rows) assert.deepEqual(Object.keys(row).sort(), ['acc', 'at', 'cpm', 'grade', 'nick', 'score']);
    assert.ok(!JSON.stringify(r.json).includes(sa.user.loginId) && !JSON.stringify(r.json).includes(sa.user.uid));
    r = await d.get('/api/ranking?mode=time60&grade=3&lang=ja&period=week');
    assert.equal(r.json.rows.length, 2); assert.equal(r.json.me, null);
    r = await d.get('/api/ranking?mode=time60&grade=3&lang=en&period=all');
    assert.deepEqual(r.json.rows, []);
    assert.equal((await d.get('/api/ranking?mode=time60&grade=3&lang=ja&period=year')).status, 400);
    // ニックネームを変えるとランキングにも反映
    await a.post('/api/profile', { nick: 'あきらくん' });
    r = await d.get('/api/ranking?mode=time60&grade=3&lang=ja');
    assert.equal(r.json.rows[1].nick, 'あきらくん');
    // 上位 50 件まで
    for (let i = 0; i < 52; i++) {
      const c = new Client(ctx.port);
      await signup(c, 'ひと' + i, 'hito-pass-' + i, 1);
      await c.post('/api/score', { ...base, chars: 10 + i, keys: 100 });
    }
    r = await d.get('/api/ranking?mode=time60&grade=3&lang=ja');
    assert.equal(r.json.rows.length, 50);
  } finally { await stopApp(ctx); }
});

test('WebAuthn 検証（単体）: ES256 / RS256 と失敗', () => {
  for (const alg of [-7, -257]) {
    const fa = new FakeAuthenticator(alg);
    const ch = WA.b64u(crypto.randomBytes(32));
    const reg = WA.verifyRegistration(fa.create(ch), { challenge: ch, origin: ORIGIN, rpId: HOST });
    assert.equal(reg.alg, alg); assert.equal(reg.id, WA.b64u(fa.credId));
    const key = { jwk: reg.jwk, alg: reg.alg, signCount: reg.signCount };
    const ch2 = WA.b64u(crypto.randomBytes(32));
    const opts = { challenge: ch2, origin: ORIGIN, rpId: HOST, key };
    assert.equal(WA.verifyAssertion(fa.get(ch2, 'u_x'), opts).signCount, fa.count);
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { tamper: true }), opts), /signature/);
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { origin: 'https://evil.example' }), opts), /origin/);
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { rpId: 'evil.example' }), opts), /rpId/);
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { type: 'webauthn.create' }), opts), /type/);
    assert.throws(() => WA.verifyAssertion(fa.get(WA.b64u(crypto.randomBytes(32)), 'u_x'), opts), /challenge/);
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { flags: 0x04 }), opts), /present/);
    // 回数が戻ったら断る（0 のままの認証器は許す）
    assert.throws(() => WA.verifyAssertion(fa.get(ch2, 'u_x', { countStep: 0 }), { ...opts, key: { ...key, signCount: fa.count } }), /signCount/);
    // 登録の失敗
    assert.throws(() => WA.verifyRegistration(fa.create(ch, { origin: 'https://evil.example' }), { challenge: ch, origin: ORIGIN, rpId: HOST }), /origin/);
    assert.throws(() => WA.verifyRegistration(fa.create(ch, { rpId: 'evil.example' }), { challenge: ch, origin: ORIGIN, rpId: HOST }), /rpId/);
    assert.throws(() => WA.verifyRegistration(fa.create(ch, { type: 'webauthn.get' }), { challenge: ch, origin: ORIGIN, rpId: HOST }), /type/);
    assert.throws(() => WA.verifyRegistration(fa.create(ch, { flags: 0x04 }), { challenge: ch, origin: ORIGIN, rpId: HOST }), /present/);
    assert.throws(() => WA.verifyRegistration(fa.create(ch), { challenge: ch2, origin: ORIGIN, rpId: HOST }), /challenge/);
  }
  // 別の鍵で署名したものは通らない
  const fa = new FakeAuthenticator(-7), other = new FakeAuthenticator(-7);
  const ch = WA.b64u(crypto.randomBytes(32));
  const reg = WA.verifyRegistration(fa.create(ch), { challenge: ch, origin: ORIGIN, rpId: HOST });
  other.credId = fa.credId;
  assert.throws(() => WA.verifyAssertion(other.get(ch, 'u'), { challenge: ch, origin: ORIGIN, rpId: HOST, key: reg }), /signature/);
  // CBOR の壊れた入力
  assert.throws(() => WA.cborDecode(Buffer.from([0xa5])));
  assert.throws(() => WA.cborDecode(Buffer.from([0x5f])));
});

test('パスキー: 登録とログイン（HTTP 通し）', async () => {
  const ctx = await startApp();
  try {
    const c = new Client(ctx.port);
    const s = await signup(c);
    assert.equal((await new Client(ctx.port).post('/api/passkey/register/options')).status, 401);
    for (const alg of [-7, -257]) {
      const fa = new FakeAuthenticator(alg);
      let r = await c.post('/api/passkey/register/options');
      const o = r.json.options;
      assert.equal(o.rp.id, HOST); assert.equal(o.attestation, 'none');
      assert.equal(o.user.name, s.user.loginId); assert.equal(o.user.displayName, 'たろう');
      assert.equal(WA.fromB64u(o.user.id).toString(), s.user.uid);
      assert.deepEqual(o.pubKeyCredParams.map((p) => p.alg), [-7, -257]);
      r = await c.post('/api/passkey/register/verify', fa.create(o.challenge));
      assert.equal(r.status, 200, JSON.stringify(r.json));
      // 同じチャレンジは二度使えない
      assert.equal((await c.post('/api/passkey/register/verify', fa.create(o.challenge))).status, 400);

      // ログイン（別の端末・ログインしていない）
      const x = new Client(ctx.port);
      r = await x.post('/api/passkey/login/options');
      assert.ok(x.jar.tg_pk); assert.deepEqual(r.json.options.allowCredentials, []);
      const ch = r.json.options.challenge;
      r = await x.post('/api/passkey/login/verify', fa.get(ch, s.user.uid));
      assert.equal(r.status, 200, JSON.stringify(r.json));
      assert.equal(r.json.user.uid, s.user.uid);
      assert.equal((await x.get('/api/me')).json.user.uid, s.user.uid);
      assert.equal(x.jar.tg_pk, undefined);

      // 失敗: 書きかえた署名・違う origin・チャレンジの使い回し
      const y = new Client(ctx.port);
      r = await y.post('/api/passkey/login/options');
      assert.equal((await y.post('/api/passkey/login/verify', fa.get(r.json.options.challenge, s.user.uid, { tamper: true }))).status, 400);
      r = await y.post('/api/passkey/login/options');
      const ch3 = r.json.options.challenge;
      assert.equal((await y.post('/api/passkey/login/verify', fa.get(ch3, s.user.uid, { origin: 'https://evil.example' }))).status, 400);
      y.jar.tg_pk = x.jar.tg_pk || 'nothing';
      assert.equal((await y.post('/api/passkey/login/verify', fa.get(ch3, s.user.uid))).status, 400);
      assert.equal((await y.get('/api/me')).json.user, null);
      // userHandle が別の人
      const z = new Client(ctx.port);
      r = await z.post('/api/passkey/login/options');
      assert.equal((await z.post('/api/passkey/login/verify', fa.get(r.json.options.challenge, 'u_0000000000000000'))).status, 400);
    }
    let r = await c.get('/api/passkey/list');
    assert.equal(r.json.keys.length, 2);
    assert.deepEqual(Object.keys(r.json.keys[0]).sort(), ['created', 'id', 'lastUsed']);
    assert.equal((await c.post('/api/passkey/delete', { id: r.json.keys[0].id })).status, 200);
    assert.equal((await c.post('/api/passkey/delete', { id: 'nope' })).status, 404);
    assert.equal((await c.get('/api/passkey/list')).json.keys.length, 1);
  } finally { await stopApp(ctx); }
});

test('WebSocket 中継: open / connect / data / close', async () => {
  const ctx = await startApp({ limits: { wsMaxVirtual: 2 } });
  try {
    assert.equal((await wsConnect(ctx.port, { origin: 'https://evil.example' })).rejected, 403);
    const host = await wsConnect(ctx.port), guest = await wsConnect(ctx.port);
    host.send({ k: 'open', id: 'kp-HOST01' });
    assert.deepEqual(await host.next(), { k: 'opened', id: 'kp-HOST01' });
    guest.send({ k: 'open', id: 'kp-HOST01' });
    assert.deepEqual(await guest.next(), { k: 'err', e: 'unavailable-id' });
    guest.send({ k: 'open', id: 'bad' });
    assert.equal((await guest.next()).k, 'err');
    guest.send({ k: 'open', id: 'kp-GUEST1' });
    assert.deepEqual(await guest.next(), { k: 'opened', id: 'kp-GUEST1' });
    guest.send({ k: 'open', id: 'kp-GUEST2' });   // 1 接続 1 つ
    assert.deepEqual(await guest.next(), { k: 'err', e: 'unavailable-id' });

    guest.send({ k: 'connect', to: 'kp-NOBODY', cid: 'c0' });
    assert.deepEqual(await guest.next(), { k: 'err', e: 'peer-unavailable', cid: 'c0' });
    guest.send({ k: 'connect', to: 'kp-HOST01', cid: 'c1' });
    assert.deepEqual(await host.next(), { k: 'conn', from: 'kp-GUEST1', cid: 'c1' });
    assert.deepEqual(await guest.next(), { k: 'ack', cid: 'c1' });

    guest.send({ k: 'data', cid: 'c1', d: 'こんにちは' });
    assert.deepEqual(await host.next(), { k: 'data', cid: 'c1', d: 'こんにちは' });
    host.send({ k: 'data', cid: 'c1', d: JSON.stringify({ t: 'state', x: 1 }) });
    assert.deepEqual(await guest.next(), { k: 'data', cid: 'c1', d: '{"t":"state","x":1}' });
    // 4096 文字を超える d は捨てる
    guest.send({ k: 'data', cid: 'c1', d: 'x'.repeat(4097) });
    guest.send({ k: 'data', cid: 'c1', d: 'x'.repeat(4096) });
    assert.equal((await host.next()).d.length, 4096);

    // 仮想接続の上限（このテストでは 2）
    guest.send({ k: 'connect', to: 'kp-HOST01', cid: 'c2' });
    assert.equal((await host.next()).k, 'conn'); assert.equal((await guest.next()).k, 'ack');
    guest.send({ k: 'connect', to: 'kp-HOST01', cid: 'c3' });
    assert.deepEqual(await guest.next(), { k: 'err', e: 'peer-unavailable', cid: 'c3' });

    // close は相手に届く
    guest.send({ k: 'close', cid: 'c1' });
    assert.deepEqual(await host.next(), { k: 'close', cid: 'c1' });
    guest.send({ k: 'data', cid: 'c1', d: 'もう届かない' });

    // 相手の WebSocket が切れたら、その相手との cid 全部に close
    guest.close();
    assert.deepEqual(await host.next(), { k: 'close', cid: 'c2' });
    // id は空く
    const g2 = await wsConnect(ctx.port);
    g2.send({ k: 'open', id: 'kp-GUEST1' });
    assert.deepEqual(await g2.next(), { k: 'opened', id: 'kp-GUEST1' });

    // 1 接続 40 msg/秒: それを超えた分は捨てる
    g2.send({ k: 'connect', to: 'kp-HOST01', cid: 'r1' });
    assert.equal((await host.next()).k, 'conn'); assert.equal((await g2.next()).k, 'ack');
    for (let i = 0; i < 80; i++) g2.send({ k: 'data', cid: 'r1', d: String(i) });
    let got = 0;
    try { for (;;) { const m = await host.next(300); if (m.k === 'data') got++; } } catch (e) { /* 来なくなった */ }
    assert.ok(got >= 30 && got <= 40, 'relayed ' + got);
    host.close(); g2.close();
  } finally { await stopApp(ctx); }
});
