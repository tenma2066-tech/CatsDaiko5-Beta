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
    // 1MB を超える記録は断る。ちょうど収まるものは受け付ける
    const big = { s: "a".repeat(1024 * 1024) };
    assert.equal((await a.post('/api/save', { save: big, rev: 2 })).status, 413);
    const ok = { s: "a".repeat(900 * 1024) };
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

/* =========================================================
   毎日のおだい・れんしゅう・クラス・かだい・クラス対抗・アカウント削除・ランダム対戦（classroom.js）
   ========================================================= */
const { jstDay } = require('./classroom.js');
const play = (o = {}) => ({ chars: 50, keys: 100, miss: 5, ms: 60000, ...o });

test('毎日のおだい: 日付の確かめ・1日3回・いちばん良い回・ランキング', async () => {
  const ctx = await startApp();
  try {
    const a = new Client(ctx.port), b = new Client(ctx.port), guest = new Client(ctx.port);
    await signup(a, 'あさひ'); await signup(b, 'ゆうひ');
    const today = jstDay();
    const base = { date: today, lang: 'ja', band: 2 };
    assert.equal((await guest.post('/api/daily', { ...base, ...play() })).status, 401);
    assert.equal((await a.post('/api/daily', { ...base, date: '2020-01-01', ...play() })).json.error, 'daily-date');
    assert.equal((await a.post('/api/daily', { ...base, band: 5, ...play() })).json.error, 'invalid');
    assert.equal((await a.post('/api/daily', { ...base, ...play({ keys: 100000, ms: 60000 }) })).json.error, 'invalid');
    let r = await a.post('/api/daily', { ...base, ...play() });
    assert.equal(r.status, 200);
    // score = round(chars/分 × acc²)
    const acc = 100 / 105;
    assert.equal(r.json.score, Math.round(50 * acc * acc));
    assert.equal(r.json.tries, 1); assert.equal(r.json.left, 2); assert.equal(r.json.rank, 1);
    r = await a.post('/api/daily', { ...base, ...play({ ms: 120000 }) });   // 遅い回は残らない
    assert.equal(r.json.best, false); assert.equal(r.json.tries, 2);
    r = await a.post('/api/daily', { ...base, ...play({ ms: 30000 }) });
    assert.equal(r.json.best, true); assert.equal(r.json.left, 0);
    r = await a.post('/api/daily', { ...base, ...play() });
    assert.equal(r.status, 400); assert.equal(r.json.error, 'daily-limit');
    await b.post('/api/daily', { ...base, ...play() });
    // ほかの学年帯・ことばは別の表
    await b.post('/api/daily', { ...base, lang: 'en', ...play() });
    r = await guest.get(`/api/daily?lang=ja&band=2`);
    assert.equal(r.json.date, today);
    assert.deepEqual(r.json.rows.map((x) => x.nick), ['あさひ', 'ゆうひ']);
    assert.ok(!('uid' in r.json.rows[0]) && !('loginId' in r.json.rows[0]));
    assert.equal(r.json.me, null);
    r = await a.get(`/api/daily?lang=ja&band=2&date=${today}`);
    assert.deepEqual({ rank: r.json.me.rank, tries: r.json.me.tries, left: r.json.me.left }, { rank: 1, tries: 3, left: 0 });
    assert.equal((await guest.get('/api/daily?lang=ja&band=1')).json.rows.length, 0);
    assert.equal((await guest.get('/api/daily?lang=xx&band=1')).status, 400);
  } finally { await stopApp(ctx); }
});

test('れんしゅうの記録: 確かめ・日ごとの合計・にがてキー', async () => {
  const ctx = await startApp();
  try {
    const c = new Client(ctx.port);
    assert.equal((await c.post('/api/practice', { mode: 'practice', lang: 'ja', ms: 30000, keys: 100, miss: 3, chars: 50 })).status, 401);
    await signup(c);
    const ok = { mode: 'practice', lang: 'ja', ms: 30000, keys: 100, miss: 3, chars: 50, weakKeys: ['k', 'j', 's'] };
    assert.equal((await c.post('/api/practice', ok)).status, 200);
    assert.equal((await c.post('/api/practice', { ...ok, keys: 5000 })).json.error, 'invalid');      // 速すぎ
    assert.equal((await c.post('/api/practice', { ...ok, weakKeys: ['a', 'b', 'c', 'd', 'e', 'f'] })).status, 400);
    assert.equal((await c.post('/api/practice', { ...ok, weakKeys: ['ab'] })).status, 400);
    assert.equal((await c.post('/api/practice', { ...ok, mode: 'BAD MODE' })).status, 400);
    assert.equal((await c.post('/api/practice', { ...ok, chars: 101 })).status, 400);
    await c.post('/api/practice', { ...ok, ms: 60000, keys: 200, weakKeys: ['j'] });
    const u = Object.values(ctx.app._internal.db.users)[0];
    assert.equal(u.prac.plays, 2);
    assert.equal(u.prac.ms, 90000);
    assert.deepEqual(u.prac.d[jstDay()], [90000, 2, 300, 6]);
    assert.equal(u.prac.best, 200);
    assert.equal(Object.entries(u.prac.weak).sort((a, b) => b[1] - a[1])[0][0], 'j');
  } finally { await stopApp(ctx); }
});

test('クラス: 作成・参加・ぬける・はずす・上限・見られる人', async () => {
  const ctx = await startApp();
  try {
    const t = new Client(ctx.port), s1 = new Client(ctx.port), s2 = new Client(ctx.port), other = new Client(ctx.port), guest = new Client(ctx.port);
    await signup(t, 'たんにん'); const sj = await signup(s1, 'いちご'); await signup(s2, 'みかん'); await signup(other, 'よそのこ');
    assert.equal((await guest.post('/api/class/create', { name: '3年2組', grade: 3 })).status, 401);
    assert.equal((await t.post('/api/class/create', { name: '', grade: 3 })).json.error, 'class-name');
    assert.equal((await t.post('/api/class/create', { name: '<b>', grade: 3 })).json.error, 'class-name');
    assert.equal((await t.post('/api/class/create', { name: 'ばかクラス', grade: 3 })).json.error, 'class-name');
    assert.equal((await t.post('/api/class/create', { name: '3年2組', grade: 9 })).json.error, 'grade');
    let r = await t.post('/api/class/create', { name: '3年2組', grade: 3 });
    assert.equal(r.status, 200);
    const cls = r.json.class;
    assert.match(cls.code, /^[A-HJ-NP-Z2-9]{8}$/);
    // 先生は 5 つまで
    for (let i = 0; i < 4; i++) assert.equal((await t.post('/api/class/create', { name: 'クラス' + i, grade: 4 })).status, 200);
    assert.equal((await t.post('/api/class/create', { name: 'むっつめ', grade: 4 })).json.error, 'class-limit');
    // 参加（小文字・区切りでも）
    assert.equal((await s1.post('/api/class/join', { code: 'ZZZZZZZZ' })).json.error, 'bad-code');
    r = await s1.post('/api/class/join', { code: cls.code.toLowerCase().slice(0, 4) + '-' + cls.code.slice(4).toLowerCase() });
    assert.equal(r.status, 200, JSON.stringify(r.json));
    assert.equal(r.json.class.name, '3年2組');
    assert.equal((await s1.post('/api/class/join', { code: cls.code })).status, 200);   // 2 回目も同じ
    assert.equal((await t.post('/api/class/join', { code: cls.code })).json.error, 'own-class');
    await s2.post('/api/class/join', { code: cls.code });
    r = await s1.get('/api/class/mine');
    assert.equal(r.json.joined.length, 1); assert.equal(r.json.teaching.length, 0);
    assert.ok(!('code' in r.json.joined[0]), '生徒にコードは返さない');
    // 生徒は 3 クラスまで
    const mine = (await t.get('/api/class/mine')).json.teaching;
    assert.equal(mine.length, 5); assert.equal(mine.find((c) => c.id === cls.id).count, 2);
    await s1.post('/api/class/join', { code: mine[1].code }); await s1.post('/api/class/join', { code: mine[2].code });
    assert.equal((await s1.post('/api/class/join', { code: mine[3].code })).json.error, 'join-limit');
    // ダッシュボードは先生だけ
    assert.equal((await s1.get('/api/class/dashboard?id=' + cls.id)).status, 403);
    assert.equal((await other.get('/api/class/dashboard?id=' + cls.id)).status, 403);
    assert.equal((await guest.get('/api/class/dashboard?id=' + cls.id)).status, 401);
    assert.equal((await t.get('/api/class/dashboard?id=nope')).status, 404);
    await s1.post('/api/practice', { mode: 'timeattack', lang: 'ja', ms: 60000, keys: 120, miss: 10, chars: 60, weakKeys: ['r', 'n'] });
    r = await t.get('/api/class/dashboard?id=' + cls.id);
    assert.equal(r.status, 200);
    assert.equal(r.json.students.length, 2);
    const st = r.json.students.find((x) => x.nick === 'いちご');
    assert.equal(st.loginId, sj.user.loginId);
    assert.equal(st.plays, 1); assert.equal(st.totalMs, 60000); assert.equal(st.weekMs, 60000); assert.equal(st.bestCpm, 120);
    assert.equal(st.acc, 92.3); assert.deepEqual(st.weak, ['r', 'n']); assert.equal(st.days.length, 14); assert.equal(st.days[13], 60000);
    assert.ok(!('pass' in st) && !('sessions' in st));
    // 先生以外は はずせない・コードを変えられない・消せない
    assert.equal((await s2.post('/api/class/remove', { id: cls.id, uid: st.uid })).status, 403);
    assert.equal((await s2.post('/api/class/code', { id: cls.id })).status, 403);
    assert.equal((await s2.post('/api/class/delete', { id: cls.id })).status, 403);
    // 先生がはずす
    assert.equal((await t.post('/api/class/remove', { id: cls.id, uid: st.uid })).json.class.count, 1);
    assert.equal((await t.post('/api/class/remove', { id: cls.id, uid: st.uid })).status, 404);
    // 生徒がぬける
    assert.equal((await s2.post('/api/class/leave', { id: cls.id })).status, 200);
    assert.equal((await s2.post('/api/class/leave', { id: cls.id })).status, 404);
    // コードを変えると 前のコードは使えない
    const old = cls.code;
    const nc = (await t.post('/api/class/code', { id: cls.id })).json.class.code;
    assert.notEqual(nc, old);
    assert.equal((await s2.post('/api/class/join', { code: old })).json.error, 'bad-code');
    assert.equal((await s2.post('/api/class/join', { code: nc })).status, 200);
    // クラスを消す
    assert.equal((await t.post('/api/class/delete', { id: cls.id })).status, 200);
    assert.equal((await s2.get('/api/class/mine')).json.joined.length, 0);
  } finally { await stopApp(ctx); }
});

test('クラス: 60 人まで・参加コードのまちがいは 1 時間 20 回まで', async () => {
  const ctx = await startApp({ limits: { apiPerMin: 10000, authPer10Min: 10000, signupPerHour: 10000 } });
  try {
    const t = new Client(ctx.port);
    await signup(t);
    const cls = (await t.post('/api/class/create', { name: 'おおきい クラス', grade: 5 })).json.class;
    const db = ctx.app._internal.db;
    for (let i = 0; i < 60; i++) db.classes[cls.id].members['u_' + String(i).padStart(16, '0')] = Date.now();
    const s = new Client(ctx.port); await signup(s);
    assert.equal((await s.post('/api/class/join', { code: cls.code })).json.error, 'class-full');
    const x = new Client(ctx.port); await signup(x);
    for (let i = 0; i < 20; i++) assert.equal((await x.post('/api/class/join', { code: 'AAAAAAA' + 'BCDEFGHJKLMNPQRSTUVWX'[i] })).status, 404);
    assert.equal((await x.post('/api/class/join', { code: cls.code })).status, 429);
  } finally { await stopApp(ctx); }
});

test('かだい（授業用リンク）: 作成・見る・送信・ダッシュボード', async () => {
  const ctx = await startApp({ limits: { taskPerMin: 1000 } });
  try {
    const t = new Client(ctx.port), s = new Client(ctx.port), other = new Client(ctx.port), guest = new Client(ctx.port);
    await signup(t, 'たんにん'); await signup(s, 'すもも'); await signup(other, 'よそ');
    const cls = (await t.post('/api/class/create', { name: '5年1組', grade: 5 })).json.class;
    await s.post('/api/class/join', { code: cls.code });
    const base = { cls: cls.id, lang: 'ja', grade: 5, minutes: 3 };
    assert.equal((await s.post('/api/task/create', { ...base, mode: 'practice' })).status, 403);
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'nope' })).status, 400);
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'practice', minutes: 0 })).status, 400);
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'lesson' })).status, 400);
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'custom', words: [] })).json.error, 'task-words');
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'custom', words: Array(101).fill('ねこ') })).json.error, 'task-words');
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'custom', words: ['漢字だけ'] })).json.error, 'task-words');
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'custom', words: ['しね'] })).json.error, 'task-words');
    assert.equal((await t.post('/api/task/create', { ...base, lang: 'en', mode: 'custom', words: ['ねこ'] })).json.error, 'task-words');
    // 100 こ・長い ことばでも 本文 32KB 以内
    const many = Array.from({ length: 100 }, (_, i) => ({ t: '学校の かえりみち' + i, k: 'がっこうの かえりみち' + i }));
    let r = await t.post('/api/task/create', { ...base, mode: 'custom', words: many, title: 'ふくしゅう' });
    assert.equal(r.status, 200, JSON.stringify(r.json));
    r = await t.post('/api/task/create', { ...base, mode: 'custom', words: ['ネコ', { t: '犬', k: 'いぬ' }], title: 'どうぶつ' });
    const task = r.json.task;
    assert.match(task.id, /^[A-HJ-NP-Z2-9]{10}$/);
    assert.deepEqual(task.words, [{ k: 'ネコ'.toLowerCase() }, { t: '犬', k: 'いぬ' }]);
    // 見る：ログインなしでも中身は見える（れんしゅうだけ）
    r = await guest.get('/api/task?id=' + task.id.toLowerCase());
    assert.equal(r.status, 200); assert.equal(r.json.role, 'guest'); assert.equal(r.json.task.cls.name, '5年1組');
    assert.ok(!('results' in r.json.task));
    assert.equal((await other.get('/api/task?id=' + task.id)).json.role, 'other');
    assert.equal((await s.get('/api/task?id=' + task.id)).json.role, 'member');
    assert.equal((await t.get('/api/task?id=' + task.id)).json.role, 'teacher');
    assert.equal((await guest.get('/api/task?id=XXXXXXXXXX')).status, 404);
    // 送信：メンバーだけ・時間は かだいの長さまで
    const res = { id: task.id, chars: 80, keys: 160, miss: 8, ms: 180000 };
    assert.equal((await guest.post('/api/task/submit', res)).status, 401);
    assert.equal((await other.post('/api/task/submit', res)).json.error, 'not-member');
    assert.equal((await s.post('/api/task/submit', { ...res, ms: 10 * 60000 })).json.error, 'invalid');
    r = await s.post('/api/task/submit', res);
    assert.equal(r.status, 200); assert.equal(r.json.best, true);
    assert.equal(r.json.score, Math.round(80 * (160 / 168) ** 2));
    await s.post('/api/task/submit', { ...res, chars: 10, keys: 20 });
    r = await t.get('/api/class/dashboard?id=' + cls.id);
    const tk = r.json.tasks.find((x) => x.id === task.id);
    assert.equal(tk.results.length, 1); assert.equal(tk.results[0].nick, 'すもも'); assert.equal(tk.results[0].tries, 2);
    assert.equal(tk.results[0].score, Math.round(80 * (160 / 168) ** 2));
    // けす（先生だけ）
    assert.equal((await s.post('/api/task/delete', { id: task.id })).status, 403);
    assert.equal((await t.post('/api/task/delete', { id: task.id })).status, 200);
    assert.equal((await guest.get('/api/task?id=' + task.id)).status, 404);
    // 30 こまで
    for (let i = 0; i < 29; i++) await t.post('/api/task/create', { ...base, mode: 'timeattack' });
    assert.equal((await t.post('/api/task/create', { ...base, mode: 'daily' })).json.error, 'task-limit');
  } finally { await stopApp(ctx); }
});

test('クラス対抗: 3 人以上あそんだクラスだけ・平均・名前と学年だけ', async () => {
  const ctx = await startApp({ limits: { scorePerMin: 1000 } });
  try {
    const ta = (c, chars) => c.post('/api/score', { mode: 'timeattack', grade: 4, lang: 'ja', chars, keys: chars * 2, miss: 0, ms: 60000 });
    const tA = new Client(ctx.port), tB = new Client(ctx.port);
    await signup(tA); await signup(tB);
    const A = (await tA.post('/api/class/create', { name: '4年1組', grade: 4 })).json.class;
    const B = (await tB.post('/api/class/create', { name: '4年2組', grade: 4 })).json.class;
    const kids = [];
    for (let i = 0; i < 6; i++) { const c = new Client(ctx.port); await signup(c, 'こ' + i); await c.post('/api/class/join', { code: (i < 3 ? A : B).code }); kids.push(c); }
    // A: 3 人（100・200・300 → 平均 200）。上位 3 回の平均: 0 番は 100,100,100,10 → 100
    for (const n of [100, 100, 100, 10]) await ta(kids[0], n);
    await ta(kids[1], 200); await ta(kids[2], 300);
    // B: 2 人しか あそんでいない → のらない
    await ta(kids[3], 450); await ta(kids[4], 450);
    let r = await kids[0].get('/api/class/ranking?lang=ja');
    assert.equal(r.status, 200);
    assert.deepEqual(r.json.rows, [{ name: '4年1組', grade: 4, score: 200, players: 3 }]);
    assert.deepEqual(r.json.mine, [{ name: '4年1組', grade: 4, rank: 1, players: 3 }]);
    await ta(kids[5], 300);
    r = await new Client(ctx.port).get('/api/class/ranking?lang=ja');
    assert.deepEqual(r.json.rows.map((x) => x.name), ['4年2組', '4年1組']);
    assert.equal(r.json.rows[0].score, 400);
    assert.equal((await new Client(ctx.port).get('/api/class/ranking?lang=en')).json.rows.length, 0);
    assert.equal((await new Client(ctx.port).get('/api/class/ranking?lang=xx')).status, 400);
  } finally { await stopApp(ctx); }
});

test('アカウントを消す: パスワードの確かめ・ランキング・クラス・かだいから消える', async () => {
  const ctx = await startApp();
  try {
    const t = new Client(ctx.port), s = new Client(ctx.port), view = new Client(ctx.port);
    const tj = await signup(t, 'たんにん', 'ねこねこ1234');
    const sj = await signup(s, 'きえるこ', 'いぬいぬ5678');
    const cls = (await t.post('/api/class/create', { name: '6年1組', grade: 6 })).json.class;
    await s.post('/api/class/join', { code: cls.code });
    const task = (await t.post('/api/task/create', { cls: cls.id, mode: 'timeattack', lang: 'ja', grade: 6, minutes: 2 })).json.task;
    await s.post('/api/task/submit', { id: task.id, chars: 50, keys: 100, miss: 1, ms: 60000 });
    await s.post('/api/score', { mode: 'timeattack', grade: 6, lang: 'ja', chars: 50, keys: 100, miss: 1, ms: 60000 });
    await s.post('/api/daily', { date: jstDay(), lang: 'ja', band: 3, chars: 50, keys: 100, miss: 1, ms: 60000 });
    await s.post('/api/save', { save: { hello: 1 }, rev: 0 });
    await s.post('/api/practice', { mode: 'practice', lang: 'ja', ms: 20000, keys: 50, miss: 2, chars: 25 });
    // 書き出し
    let r = await s.get('/api/account/export');
    assert.equal(r.status, 200);
    assert.equal(r.json.user.loginId, sj.user.loginId);
    assert.deepEqual(r.json.save, { hello: 1 });
    assert.equal(r.json.scores.length, 2); assert.equal(r.json.daily.length, 1); assert.equal(r.json.tasks.length, 1);
    assert.equal(r.json.classes.joined[0].name, '6年1組');
    assert.ok(r.json.practice.plays === 1);
    assert.ok(!JSON.stringify(r.json).includes('"hash"'), 'ハッシュは出さない');
    assert.equal((await view.get('/api/account/export')).status, 401);
    assert.equal((await view.get('/api/ranking?mode=timeattack&grade=6&lang=ja')).json.rows.length, 1);
    // パスワードちがい
    assert.equal((await s.post('/api/account/delete', { pass: 'ちがうちがう' })).json.error, 'bad-pass');
    assert.equal((await view.post('/api/account/delete', { pass: 'いぬいぬ5678' })).status, 401);
    r = await s.post('/api/account/delete', { pass: 'いぬいぬ5678' });
    assert.equal(r.status, 200);
    assert.equal((await s.get('/api/me')).json.user, null);
    // ランキング・おだい・クラス・かだいから消える
    assert.equal((await view.get('/api/ranking?mode=timeattack&grade=6&lang=ja')).json.rows.length, 0);
    assert.equal((await view.get('/api/ranking?mode=timeattack&grade=6&lang=ja&period=week')).json.rows.length, 0);
    assert.equal((await view.get('/api/daily?lang=ja&band=3')).json.rows.length, 0);
    r = await t.get('/api/class/dashboard?id=' + cls.id);
    assert.equal(r.json.students.length, 0); assert.equal(r.json.tasks[0].results.length, 0);
    const db = ctx.app._internal.db;
    assert.ok(!db.users[sj.user.uid]);
    assert.ok(!JSON.stringify(db).includes(sj.user.uid), 'uid が どこにも残らない');
    assert.ok(!fs.existsSync(path.join(ctx.dir, 'saves', sj.user.uid + '.json')), 'セーブのファイルも消える');
    // 同じ ID でまた作れる・前のパスワードではログインできない
    assert.equal((await view.post('/api/login', { loginId: sj.user.loginId, pass: 'いぬいぬ5678' })).status, 401);
    // 先生を消すと クラス・かだいも消える
    const s2 = new Client(ctx.port); await signup(s2, 'のこるこ');
    await s2.post('/api/class/join', { code: cls.code });
    assert.equal((await t.post('/api/account/delete', { pass: 'ねこねこ1234' })).status, 200);
    assert.equal(Object.keys(db.classes).length, 0); assert.equal(Object.keys(db.tasks).length, 0);
    assert.equal((await s2.get('/api/class/mine')).json.joined.length, 0);
    assert.equal((await view.get('/api/task?id=' + task.id)).status, 404);
    assert.ok(!db.users[tj.user.uid]);
  } finally { await stopApp(ctx); }
});

test('ランダム対戦: ことばと学年帯でわける・2 人は待ってから・4 人ですぐ・部屋主はそのまま部屋', async () => {
  const ctx = await startApp({ limits: { mmWaitMs: 300 } });
  try {
    const c = new Client(ctx.port);
    await signup(c, 'ログインさん');
    const cookie = Object.entries(c.jar).map(([k, v]) => `${k}=${v}`).join('; ');
    // ログインしている人の WebSocket（Cookie つき）
    const wsWithCookie = () => new Promise((resolve) => {
      const req = http.request({ host: '127.0.0.1', port: ctx.port, path: '/ws', headers: {
        Connection: 'Upgrade', Upgrade: 'websocket', 'Sec-WebSocket-Version': '13', 'Sec-WebSocket-Key': crypto.randomBytes(16).toString('base64'), Origin: ORIGIN, Cookie: cookie } });
      req.on('upgrade', () => resolve(true)); req.end();
    });
    assert.ok(await wsWithCookie());
    const p = [];
    for (let i = 0; i < 6; i++) p.push(await wsConnect(ctx.port));
    const until = async (ws, k) => { for (;;) { const m = await ws.next(3000); if (m.k === k) return m; } };
    // おかしな入力
    p[0].send({ k: 'queue', lang: 'xx', band: 1 });
    assert.deepEqual(await p[0].next(), { k: 'err', e: 'queue' });
    // 部屋を開いた接続は並べない
    p[5].send({ k: 'open', id: 'kp-ROOM99' }); await p[5].next();
    p[5].send({ k: 'queue', lang: 'ja', band: 2 });
    assert.deepEqual(await p[5].next(), { k: 'err', e: 'queue' });
    // 4 人そろうと すぐ（NG のニックネームは「プレイヤー」に）
    p[0].send({ k: 'queue', lang: 'ja', band: 2, nick: 'しね' });
    assert.deepEqual(await p[0].next(), { k: 'queued', n: 1 });
    p[0].send({ k: 'queue', lang: 'ja', band: 2 });   // 2 回目は断る
    assert.deepEqual(await p[0].next(), { k: 'err', e: 'queue' });
    p[4].send({ k: 'queue', lang: 'en', band: 2, nick: 'えいご' });   // ちがう ことば
    for (let i = 1; i < 4; i++) p[i].send({ k: 'queue', lang: 'ja', band: 2, nick: 'さくら' + i });
    const ms = await Promise.all(p.slice(0, 4).map((w) => until(w, 'match')));
    assert.equal(ms.filter((m) => m.host).length, 1);
    assert.ok(ms[0].host, 'いちばん先に並んだ人が部屋主');
    assert.ok(ms.every((m) => m.room === ms[0].room && m.pin === ms[0].pin && m.n === 4));
    assert.match(ms[0].room, /^kp-rm[A-Za-z0-9]{12}$/);
    assert.equal(ms[0].nick, 'プレイヤー'); assert.equal(ms[1].nick, 'さくら1');
    // ゲストは そのまま部屋主へ つなげる
    p[1].send({ k: 'open', id: 'kp-G1abc' }); assert.equal((await p[1].next()).k, 'opened');
    p[1].send({ k: 'connect', to: ms[0].room, cid: 'x1' });
    assert.equal((await until(p[0], 'conn')).from, 'kp-G1abc');
    // 1 人だけでは はじまらない。2 人目が来て waitMs たつと はじまる
    await new Promise((r) => setTimeout(r, 700));
    p[4].send({ k: 'unqueue' });
    assert.equal((await until(p[4], 'unqueued')).k, 'unqueued');
    const q = await wsConnect(ctx.port), q2 = await wsConnect(ctx.port);
    q.send({ k: 'queue', lang: 'en', band: 3 });
    assert.deepEqual(await q.next(), { k: 'queued', n: 1 });
    await assert.rejects(q.next(600), /ws timeout/);   // 1 人だけでは いつまでも はじまらない
    q2.send({ k: 'queue', lang: 'en', band: 3 });
    const [m1, m2] = await Promise.all([until(q, 'match'), until(q2, 'match')]);
    assert.equal(m1.n, 2); assert.ok(m1.host && !m2.host);
    // 切れたら列から消える
    const r1 = await wsConnect(ctx.port);
    r1.send({ k: 'queue', lang: 'ja', band: 4 }); await r1.next();
    r1.close();
    await new Promise((r) => setTimeout(r, 100));
    assert.equal(ctx.app._internal.mm._queues.size, 0);
    [...p, q, q2].forEach((w) => w.close());
  } finally { await stopApp(ctx); }
});
