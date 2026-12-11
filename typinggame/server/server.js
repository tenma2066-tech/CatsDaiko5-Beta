'use strict';
/*
 * タイピングゲームのサーバー（Node 20・標準モジュールだけ・依存ゼロ）。契約は API.md。
 * - /api/*  … アカウント（ユーザーID＋パスワード／パスキー）・記録・スコアとランキング
 * - /ws     … 対戦の中継（中身は解釈しない。大きさと頻度だけ見る）
 * Caddy が同じホスト名の /api/* と /ws だけをここへ回す（画面は Caddy が静的に配る）。
 *
 * 子どもの個人情報: 保存するのはニックネームと学年だけ。IP は頻度制限のためメモリで使うだけで、保存も記録もしない。
 * パスワード・復活用コードは scrypt、セッションは sha256 のハッシュだけを保存する。
 */
const http = require('http');
const path = require('path');
const crypto = require('crypto');
const Store = require('./store.js');
const WA = require('./webauthn.js');
const { checkNick, hasNg } = require('./ngwords.js');
const Classroom = require('./classroom.js');

const DAY = 86400000;
const SESSION_MS = 30 * DAY;
const MAX_SESSIONS = 10;
const MAX_PASSKEYS = 10;
const CHALLENGE_MS = 5 * 60000;
const BODY_MAX = 16 * 1024;
const SAVE_MAX = 1024 * 1024;
const SAVE_BODY_MAX = SAVE_MAX + 16 * 1024;
const SCRYPT = { N: 16384, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
const RECOVERY_ABC = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';   // 見まちがえやすい 0 O 1 I は使わない
const RANK_ROWS = 50;
const MAX_SCORE_KEYS = 600;   // mode×grade×lang の組の上限（でたらめな mode で表を増やされないように）

const MESSAGES = {
  'bad-request': 'おくられた ないようが ただしくないよ',
  origin: 'このページからは つかえないよ',
  rate: 'すこし まってから もういちど ためしてね',
  'rate-code': 'まちがいが おおいので 1じかん まってから ためしてね',
  login: 'ログインしてね',
  'bad-login': 'IDか パスワードが ちがうよ',
  'bad-recovery': 'IDか ふっかつようコードが ちがうよ',
  'bad-pass': 'いまの パスワードが ちがうよ',
  pass: 'パスワードは 8〜64もじに してね',
  'pass-weak': 'その パスワードは かんたんすぎるよ。ほかの ひとに あてられない ものに してね',
  'pass-id': 'ユーザーIDと おなじ パスワードは つかえないよ',
  'id-format': 'ユーザーIDは 3〜16もじの えいすうじ（a〜z・0〜9・_）に してね',
  'id-private': 'でんわばんごうみたいな すうじは ユーザーIDに しないでね',
  'id-ng': 'その ユーザーIDは つかえないよ。べつの IDに してね',
  'id-taken': 'その ユーザーIDは もう つかわれているよ。べつの IDに してね',
  grade: 'がくねんを えらびなおしてね',
  nick: 'その なまえは つかえないよ。べつの なまえに してね',
  'nick-empty': 'なまえを いれてね',
  'nick-long': 'なまえは 12もじまでに してね',
  'nick-chars': 'なまえには もじと すうじだけ つかえるよ',
  'nick-private': 'でんわばんごうや ばんごうは なまえに しないでね',
  conflict: 'べつの たんまつで あたらしい きろくが あるよ',
  'too-large': 'きろくが おおきすぎるよ',
  invalid: 'その きろくは うけつけられないよ',
  passkey: 'パスキーを たしかめられなかったよ。もういちど ためしてね',
  'passkey-limit': 'パスキーは 10こまでだよ。いらないものを けしてね',
  'passkey-used': 'その パスキーは もう とうろく されているよ',
  'not-found': 'みつからないよ',
  server: 'サーバーで こまったことが おきたよ。すこし まってね',
  ...Classroom.MESSAGES,
};

/* ---------- 頻度制限（メモリだけ・固定窓） ---------- */
class Limiter {
  constructor() { this.m = new Map(); }
  hit(key, max, windowMs, n = 1) {
    const now = Date.now();
    let e = this.m.get(key);
    if (!e || now >= e.reset) { e = { c: 0, reset: now + windowMs }; this.m.set(key, e); }
    if (e.c + n > max) return false;
    e.c += n; return true;
  }
  count(key) { const e = this.m.get(key); return e && Date.now() < e.reset ? e.c : 0; }
  clear(key) { this.m.delete(key); }
  sweep() { const now = Date.now(); for (const [k, e] of this.m) if (now >= e.reset) this.m.delete(k); }
}

function jstWeekId(t = Date.now()) {
  const d = new Date(t + 9 * 3600000);
  const dow = (d.getUTCDay() + 6) % 7;   // 月曜 = 0
  return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - dow)).toISOString().slice(0, 10);
}

const isInt = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;
const sha256hex = (s) => crypto.createHash('sha256').update(String(s)).digest('hex');
function scryptHex(secret, saltHex) {
  return new Promise((res, rej) => crypto.scrypt(String(secret), Buffer.from(saltHex, 'hex'), 32, SCRYPT, (e, k) => (e ? rej(e) : res(k.toString('hex')))));
}
async function hashSecret(secret) { const salt = crypto.randomBytes(16).toString('hex'); return { salt, hash: await scryptHex(secret, salt) }; }
async function checkSecret(secret, rec) {
  const h = Buffer.from(await scryptHex(secret, rec ? rec.salt : '00'), 'hex');
  return !!rec && crypto.timingSafeEqual(h, Buffer.from(rec.hash, 'hex'));
}
const normPass = (p) => (typeof p === 'string' ? p.normalize('NFKC') : null);
const normRecovery = (r) => (typeof r === 'string' ? r.normalize('NFKC').toUpperCase().replace(/[^A-Z0-9]/g, '') : '');
// よく使われていて すぐ当てられるパスワード（NFKC・小文字にしてから比べる）
const COMMON_PASS = new Set([
  '12345678', '123456789', '1234567890', '0123456789', '87654321', '98765432', '11111111', '00000000', '12341234', '11223344',
  '12121212', '123123123', '1qaz2wsx', 'zaq12wsx', '1q2w3e4r', '1q2w3e4r5t', 'q1w2e3r4', 'qwertyui', 'qwertyuiop', 'qwerty12',
  'qwerty123', 'qwerty1234', 'asdfghjk', 'asdfasdf', 'zxcvbnm1', 'abcdefgh', 'abcd1234', 'abc12345', 'abc123456', 'a1b2c3d4',
  'password', 'password1', 'password12', 'password123', 'passw0rd', 'p@ssw0rd', 'pa55word', 'iloveyou', 'iloveyou1', 'letmein1',
  'welcome1', 'sunshine', 'princess', 'football', 'baseball', 'superman', 'dragon12', 'monkey12', 'pokemon1', 'pokemon123',
  'minecraft', 'doraemon', 'pikachu1', 'pikachu123', 'anpanman', 'aaaaaaaa', 'abcabcabc', 'trustno1', 'starwars', 'admin123',
  'ぱすわーど', 'パスワード',
]);
const LOGIN_ID_RE = /^[a-z0-9_]{3,16}$/;
const normLoginId = (v) => (typeof v === 'string' ? v.normalize('NFKC').trim().toLowerCase() : '');
/** 新しいユーザーID を確かめる。だめなら HttpError のコード、良ければ null */
function loginIdProblem(id) {
  if (!LOGIN_ID_RE.test(id)) return 'id-format';
  if (/[0-9]{6,}/.test(id.replace(/_/g, ''))) return 'id-private';   // 電話番号らしいもの（旧ログインコードの 6 けたとも重ならない）
  if (hasNg(id)) return 'id-ng';
  return null;
}
/** 新しいパスワードを確かめる（NFKC 済み）。だめなら HttpError のコード */
function passProblem(pass, loginId) {
  if (typeof pass !== 'string') return 'pass';
  const n = [...pass].length;
  if (n < 8 || n > 64) return 'pass';
  const low = pass.toLowerCase();
  if (loginId && low === loginId) return 'pass-id';
  if (COMMON_PASS.has(low) || /^(.)\1+$/u.test(pass)) return 'pass-weak';
  return null;
}
function newRecovery() { let s = ''; for (let i = 0; i < 16; i++) s += RECOVERY_ABC[crypto.randomInt(RECOVERY_ABC.length)]; return s; }

function parseCookies(h) {
  const out = {};
  for (const part of String(h || '').split(';')) {
    const i = part.indexOf('=');
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  }
  return out;
}

class HttpError extends Error { constructor(status, code, extra) { super(code); this.status = status; this.code = code; this.extra = extra; } }

/**
 * サーバーを作る（listen はしない）。
 * opts: { dataDir, host, trustProxy, limits: {…} }
 */
function createApp(opts = {}) {
  const HOST = String(opts.host || process.env.TYPING_HOST || 'localhost').toLowerCase();
  const ORIGIN = 'https://' + HOST;
  const TRUST_PROXY = opts.trustProxy !== undefined ? !!opts.trustProxy : process.env.TYPING_TRUST_PROXY === '1';
  const L = Object.assign({
    apiPerMin: 300,         // IP ごと /api 全体
    authPer10Min: 60,       // IP ごと ログイン系（学校は1つの回線に何十人もいるので、ゆるめ）
    signupPerHour: 60,      // IP ごと 新規作成
    idFailPerHour: 10,      // ユーザーID ごとのログイン失敗（パスワード変更はユーザーごと）
    scorePerMin: 30,        // 人ごと
    savePerMin: 30,         // 人ごと
    wsMsgPerSec: 40,
    wsMaxConns: 2000,
    wsPerIp: 64,
    wsMaxVirtual: 12,
  }, opts.limits || {});

  const store = Store.create(opts.dataDir || process.env.TYPING_DATA_DIR || path.join(__dirname, 'data'));
  const db = store.db;
  const lim = new Limiter();

  /* ---------- 索引（起動時に作り直す） ---------- */
  const byLogin = new Map(), bySession = new Map(), byCred = new Map();
  const now0 = Date.now();
  let migrated = false;
  for (const u of Object.values(db.users)) {
    // 移行: 前の「6けたのログインコード」の人は、そのコードをユーザーID にする（合言葉はそのままパスワードとして使える）
    if (!u.loginId && u.code) { u.loginId = String(u.code); migrated = true; }
    if (u.code !== undefined) { delete u.code; migrated = true; }
    byLogin.set(u.loginId, u.uid);
    u.sessions = (u.sessions || []).filter((s) => s.exp > now0);
    for (const s of u.sessions) bySession.set(s.h, u.uid);
    u.keys = u.keys || [];
    for (const k of u.keys) byCred.set(k.id, u.uid);
  }
  if (migrated) { store.save(); store.flush(); }

  const pub = (u) => (u ? { uid: u.uid, loginId: u.loginId, nick: u.nick, grade: u.grade, created: u.created } : null);

  function newSession(u) {
    const token = WA.b64u(crypto.randomBytes(32));
    const h = sha256hex(token);
    u.sessions.push({ h, exp: Date.now() + SESSION_MS });
    while (u.sessions.length > MAX_SESSIONS) bySession.delete(u.sessions.shift().h);
    bySession.set(h, u.uid);
    store.save();
    return `tg_sid=${token}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=${SESSION_MS / 1000}`;
  }
  function dropAllSessions(u, keep) {
    for (const s of u.sessions) if (s.h !== keep) bySession.delete(s.h);
    u.sessions = u.sessions.filter((s) => s.h === keep);
  }
  const clearSid = 'tg_sid=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0';
  function sessionOf(req) {
    const t = parseCookies(req.headers.cookie).tg_sid;
    if (!t || t.length > 100) return null;
    const h = sha256hex(t), uid = bySession.get(h), u = uid && db.users[uid];
    if (!u) return null;
    const s = u.sessions.find((x) => x.h === h);
    if (!s || s.exp <= Date.now()) { bySession.delete(h); return null; }
    return { u, h };
  }
  function needUser(req) { const s = sessionOf(req); if (!s) throw new HttpError(401, 'login'); return s.u; }
  function nickOrThrow(raw) {
    const r = checkNick(raw);
    if (!r.ok) throw new HttpError(400, r.reason === 'ng' ? 'nick' : 'nick-' + r.reason);
    return r.nick;
  }
  const gradeOk = (g) => isInt(g, 0, 7);

  /* ---------- パスキーのチャレンジ ---------- */
  const regCh = new Map();     // uid -> { c, exp }
  const loginCh = new Map();   // tg_pk の値 -> { c, exp }
  const newChallenge = () => WA.b64u(crypto.randomBytes(32));
  function takeChallenge(map, key) {
    const e = map.get(key); map.delete(key);
    return e && e.exp > Date.now() ? e.c : null;
  }

  /* ---------- スコア ---------- */
  const rankCache = new Map();
  function weekBucket() {
    const id = jstWeekId();
    if (db.scores.week.id !== id) { db.scores.week = { id, data: {} }; rankCache.clear(); store.save(); }
    return db.scores.week.data;
  }
  function sorted(period, key) {
    const ck = period + '|' + key;
    let rows = rankCache.get(ck);
    if (!rows) {
      const table = (period === 'week' ? weekBucket() : db.scores.all)[key] || {};
      rows = Object.entries(table).filter(([uid]) => db.users[uid]).map(([uid, e]) => ({ uid, ...e }));
      rows.sort((a, b) => b.score - a.score || a.at - b.at);
      rankCache.set(ck, rows);
    }
    return rows;
  }

  /* ---------- 入力の読み取り ---------- */
  function clientIp(req) {
    if (TRUST_PROXY) {
      const xff = String(req.headers['x-forwarded-for'] || '').split(',').map((s) => s.trim()).filter(Boolean);
      if (xff.length) return xff[xff.length - 1];
    }
    return req.socket.remoteAddress || '?';
  }
  function readBody(req, max) {
    return new Promise((resolve, reject) => {
      const len = +req.headers['content-length'];
      if (len > max) { reject(new HttpError(413, 'too-large')); req.resume(); return; }
      const chunks = []; let size = 0, done = false;
      req.on('data', (c) => {
        if (done) return;
        size += c.length;
        if (size > max) { done = true; reject(new HttpError(413, 'too-large')); req.resume(); return; }
        chunks.push(c);
      });
      req.on('end', () => {
        if (done) return; done = true;
        const raw = Buffer.concat(chunks);
        if (!raw.length) return resolve({});
        if (!/^application\/json\b/i.test(String(req.headers['content-type'] || ''))) return reject(new HttpError(415, 'bad-request'));
        try {
          const v = JSON.parse(raw.toString('utf8'));
          if (!v || typeof v !== 'object' || Array.isArray(v)) return reject(new HttpError(400, 'bad-request'));
          resolve(v);
        } catch (e) { reject(new HttpError(400, 'bad-request')); }
      });
      req.on('error', () => { if (!done) { done = true; reject(new HttpError(400, 'bad-request')); } });
    });
  }

  /* ---------- 各 API ---------- */
  const routes = {};
  const on = (method, p, fn, o = {}) => { routes[method + ' ' + p] = { fn, ...o }; };
  const authLimit = (ip) => { if (!lim.hit('auth:' + ip, L.authPer10Min, 10 * 60000)) throw new HttpError(429, 'rate'); };

  on('GET', '/api/health', () => ({}));
  on('GET', '/api/me', ({ req }) => { const s = sessionOf(req); return { user: pub(s && s.u) }; });

  on('POST', '/api/signup', async ({ body, ip }) => {
    authLimit(ip);
    const loginId = normLoginId(body.loginId);
    const idp = loginIdProblem(loginId);
    if (idp) throw new HttpError(400, idp);
    const nick = nickOrThrow(body.nick);
    if (!gradeOk(body.grade)) throw new HttpError(400, 'grade');
    const pass = normPass(body.pass);
    const pp = passProblem(pass, loginId);
    if (pp) throw new HttpError(400, pp);
    if (byLogin.has(loginId)) throw new HttpError(409, 'id-taken');
    if (!lim.hit('signup:' + ip, L.signupPerHour, 3600000)) throw new HttpError(429, 'rate');
    const recovery = newRecovery();
    const [ph, rh] = await Promise.all([hashSecret(pass), hashSecret(recovery)]);
    if (byLogin.has(loginId)) throw new HttpError(409, 'id-taken');   // ハッシュの間に同じ ID が作られた
    const uid = 'u_' + crypto.randomBytes(8).toString('hex');
    const u = { uid, loginId, nick, grade: body.grade, created: Date.now(), pass: ph, rec: rh, sessions: [], keys: [], rev: 0 };
    db.users[uid] = u; byLogin.set(loginId, uid);
    const cookie = newSession(u);
    return { user: pub(u), recovery, $cookie: [cookie] };
  });

  /** ユーザーID で探して check（パスワード／復活用コード）を確かめる。失敗は ID ごとに数える */
  async function idLogin(ip, rawId, check, failCode) {
    authLimit(ip);
    const id = normLoginId(rawId);
    if (!LOGIN_ID_RE.test(id)) throw new HttpError(401, failCode);
    if (lim.count('idfail:' + id) >= L.idFailPerHour) throw new HttpError(429, 'rate-code', { error: 'rate' });
    const uid = byLogin.get(id), u = uid && db.users[uid];
    const ok = await check(u);   // u が無くても同じだけ時間をかける
    if (!ok || !u) { lim.hit('idfail:' + id, Infinity, 3600000); return null; }
    lim.clear('idfail:' + id);
    return u;
  }

  on('POST', '/api/login', async ({ body, ip }) => {
    const pass = normPass(body.pass);
    if (!pass || [...pass].length > 64) throw new HttpError(401, 'bad-login');
    const u = await idLogin(ip, body.loginId, (x) => checkSecret(pass, x && x.pass), 'bad-login');
    if (!u) throw new HttpError(401, 'bad-login');
    return { user: pub(u), $cookie: [newSession(u)] };
  });

  on('POST', '/api/login/recover', async ({ body, ip }) => {
    const rec = normRecovery(body.recovery);
    const np = normPass(body.newPass);
    const pp = passProblem(np, normLoginId(body.loginId));
    if (pp) throw new HttpError(400, pp);
    if (rec.length !== 16) throw new HttpError(401, 'bad-recovery');
    const u = await idLogin(ip, body.loginId, (x) => checkSecret(rec, x && x.rec), 'bad-recovery');
    if (!u) throw new HttpError(401, 'bad-recovery');
    const recovery = newRecovery();
    [u.pass, u.rec] = await Promise.all([hashSecret(np), hashSecret(recovery)]);
    dropAllSessions(u, null);   // パスワードを作り直したので、ほかの端末のログインは切る
    return { user: pub(u), recovery, $cookie: [newSession(u)] };
  });

  on('POST', '/api/logout', ({ req }) => {
    const s = sessionOf(req);
    if (s) { s.u.sessions = s.u.sessions.filter((x) => x.h !== s.h); bySession.delete(s.h); store.save(); }
    return { $cookie: [clearSid] };
  });

  on('POST', '/api/password', async ({ req, body }) => {
    const s = sessionOf(req);
    if (!s) throw new HttpError(401, 'login');
    const u = s.u;
    const cur = normPass(body.pass);
    const np = normPass(body.newPass);
    const pp = passProblem(np, u.loginId);
    if (pp) throw new HttpError(400, pp);
    if (lim.count('pwfail:' + u.uid) >= L.idFailPerHour) throw new HttpError(429, 'rate-code', { error: 'rate' });
    if (!cur || [...cur].length > 64 || !(await checkSecret(cur, u.pass))) { lim.hit('pwfail:' + u.uid, Infinity, 3600000); throw new HttpError(400, 'bad-pass'); }
    lim.clear('pwfail:' + u.uid);
    u.pass = await hashSecret(np);
    dropAllSessions(u, s.h);   // ほかの端末のログインは切る（この端末は そのまま）
    store.save();
    return { user: pub(u) };
  });

  on('POST', '/api/profile', ({ req, body }) => {
    const u = needUser(req);
    if (body.nick !== undefined) u.nick = nickOrThrow(body.nick);
    if (body.grade !== undefined) { if (!gradeOk(body.grade)) throw new HttpError(400, 'grade'); u.grade = body.grade; }
    rankCache.clear(); store.save();
    return { user: pub(u) };
  });

  /* パスキー */
  on('POST', '/api/passkey/register/options', ({ req }) => {
    const u = needUser(req);
    const c = newChallenge();
    regCh.set(u.uid, { c, exp: Date.now() + CHALLENGE_MS });
    return { options: {
      challenge: c,
      rp: { id: HOST, name: 'タイピングゲーム' },
      user: { id: WA.b64u(Buffer.from(u.uid, 'utf8')), name: u.loginId, displayName: u.nick },
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }, { type: 'public-key', alg: -257 }],
      timeout: CHALLENGE_MS,
      attestation: 'none',
      authenticatorSelection: { residentKey: 'required', requireResidentKey: true, userVerification: 'preferred' },
      excludeCredentials: u.keys.map((k) => ({ type: 'public-key', id: k.id, transports: k.transports || undefined })),
    } };
  });

  on('POST', '/api/passkey/register/verify', ({ req, body }) => {
    const u = needUser(req);
    const c = takeChallenge(regCh, u.uid);
    if (!c) throw new HttpError(400, 'passkey');
    if (u.keys.length >= MAX_PASSKEYS) throw new HttpError(400, 'passkey-limit');
    let r;
    try { r = WA.verifyRegistration(body, { challenge: c, origin: ORIGIN, rpId: HOST }); } catch (e) { throw new HttpError(400, 'passkey'); }
    if (byCred.has(r.id)) throw new HttpError(400, 'passkey-used');
    const tr = body.response && Array.isArray(body.response.transports)
      ? body.response.transports.filter((t) => typeof t === 'string' && /^[a-z-]{1,16}$/.test(t)).slice(0, 6) : undefined;
    const t = Date.now();
    u.keys.push({ id: r.id, jwk: r.jwk, alg: r.alg, signCount: r.signCount, created: t, lastUsed: 0, transports: tr });
    byCred.set(r.id, u.uid); store.save();
    return { count: u.keys.length };
  });

  on('POST', '/api/passkey/login/options', ({ ip }) => {
    authLimit(ip);
    if (loginCh.size > 20000) for (const [k, e] of loginCh) if (e.exp <= Date.now()) loginCh.delete(k);
    if (loginCh.size > 20000) throw new HttpError(429, 'rate');
    const token = WA.b64u(crypto.randomBytes(24)), c = newChallenge();
    loginCh.set(token, { c, exp: Date.now() + CHALLENGE_MS });
    return {
      options: { challenge: c, rpId: HOST, timeout: CHALLENGE_MS, userVerification: 'preferred', allowCredentials: [] },
      $cookie: [`tg_pk=${token}; HttpOnly; Secure; SameSite=Lax; Path=/api/passkey; Max-Age=${CHALLENGE_MS / 1000}`],
    };
  });

  on('POST', '/api/passkey/login/verify', ({ req, body, ip }) => {
    authLimit(ip);
    const clearPk = 'tg_pk=; HttpOnly; Secure; SameSite=Lax; Path=/api/passkey; Max-Age=0';
    const token = parseCookies(req.headers.cookie).tg_pk;
    const c = token ? takeChallenge(loginCh, token) : null;
    if (!c) throw new HttpError(400, 'passkey', { $cookie: [clearPk] });
    const id = typeof body.id === 'string' ? body.id : '';
    const uid = byCred.get(id), u = uid && db.users[uid];
    const key = u && u.keys.find((k) => k.id === id);
    if (!key) throw new HttpError(400, 'passkey', { $cookie: [clearPk] });
    const uh = body.response && body.response.userHandle;
    if (uh) {
      let s = ''; try { s = WA.fromB64u(uh).toString('utf8'); } catch (e) { /* 下で断る */ }
      if (s !== uid) throw new HttpError(400, 'passkey', { $cookie: [clearPk] });
    }
    let r;
    try { r = WA.verifyAssertion(body, { challenge: c, origin: ORIGIN, rpId: HOST, key }); } catch (e) { throw new HttpError(400, 'passkey', { $cookie: [clearPk] }); }
    key.signCount = r.signCount; key.lastUsed = Date.now();
    return { user: pub(u), $cookie: [clearPk, newSession(u)] };
  });

  on('GET', '/api/passkey/list', ({ req }) => {
    const u = needUser(req);
    return { keys: u.keys.map((k) => ({ id: k.id, created: k.created, lastUsed: k.lastUsed || null })) };
  });
  on('POST', '/api/passkey/delete', ({ req, body }) => {
    const u = needUser(req);
    const i = u.keys.findIndex((k) => k.id === body.id);
    if (i < 0) throw new HttpError(404, 'not-found');
    byCred.delete(u.keys[i].id); u.keys.splice(i, 1); store.save();
    return {};
  });

  /* 記録 */
  on('GET', '/api/save', ({ req }) => {
    const u = needUser(req);
    return { save: u.rev ? store.readSave(u.uid) : null, rev: u.rev || 0 };
  });
  on('POST', '/api/save', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('save:' + u.uid, L.savePerMin, 60000)) throw new HttpError(429, 'rate');
    const save = body.save;
    if (!save || typeof save !== 'object' || Array.isArray(save) || !isInt(body.rev, 0, Number.MAX_SAFE_INTEGER)) throw new HttpError(400, 'bad-request');
    if (Buffer.byteLength(JSON.stringify(save)) > SAVE_MAX) throw new HttpError(413, 'too-large');
    if (body.rev !== (u.rev || 0)) throw new HttpError(409, 'conflict', { rev: u.rev || 0 });
    store.writeSave(u.uid, save);
    u.rev = (u.rev || 0) + 1; store.save();
    return { rev: u.rev };
  }, { bodyMax: SAVE_BODY_MAX });

  /* スコア */
  const MODE_RE = /^[a-z0-9][a-z0-9_-]{0,23}$/;
  on('POST', '/api/score', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('score:' + u.uid, L.scorePerMin, 60000)) throw new HttpError(429, 'rate');
    const { mode, grade, lang, chars, keys, miss, ms } = body;
    if (typeof mode !== 'string' || !MODE_RE.test(mode) || !gradeOk(grade) || (lang !== 'ja' && lang !== 'en')) throw new HttpError(400, 'invalid');
    if (!isInt(ms, 3000, 30 * 60000) || !isInt(keys, 1, 1e6) || !isInt(chars, 1, 1e6) || !isInt(miss, 0, 1e6)) throw new HttpError(400, 'invalid');
    const cpm = (keys * 60000) / ms;
    if (chars > keys || cpm > 1200 || keys > ms / 25 || miss > keys * 10) throw new HttpError(400, 'invalid');
    const acc = keys / (keys + miss);
    const score = Math.round(chars * acc * acc);
    const key = `${mode}|${grade}|${lang}`;
    const all = db.scores.all, week = weekBucket();
    if (!all[key] && Object.keys(all).length >= MAX_SCORE_KEYS) throw new HttpError(400, 'invalid');
    const entry = { score, cpm: Math.round(cpm), acc: Math.round(acc * 1000) / 10, at: Date.now() };
    let best = false;
    const put = (tbl, period) => {
      tbl[key] = tbl[key] || {};
      const old = tbl[key][u.uid];
      if (!old || score > old.score) { tbl[key][u.uid] = entry; rankCache.delete(period + '|' + key); return true; }
      return false;
    };
    best = put(all, 'all');
    put(week, 'week');
    if (mode === 'timeattack') classroom.noteTimeAttack(u, lang, score);
    store.save();
    const rows = sorted('all', key);
    const i = rows.findIndex((r) => r.uid === u.uid);
    return { best, rank: i >= 0 ? i + 1 : null };
  });

  on('GET', '/api/ranking', ({ req, query }) => {
    const mode = query.get('mode'), grade = Number(query.get('grade')), lang = query.get('lang'), period = query.get('period') || 'all';
    if (!mode || !MODE_RE.test(mode) || !gradeOk(grade) || (lang !== 'ja' && lang !== 'en') || (period !== 'week' && period !== 'all')) throw new HttpError(400, 'bad-request');
    const rows = sorted(period, `${mode}|${grade}|${lang}`);
    const s = sessionOf(req);
    let me = null;
    if (s) { const i = rows.findIndex((r) => r.uid === s.u.uid); if (i >= 0) me = { rank: i + 1, score: rows[i].score }; }
    return {
      rows: rows.slice(0, RANK_ROWS).map((r) => { const ru = db.users[r.uid]; return { nick: ru.nick, grade: ru.grade, score: r.score, cpm: r.cpm, acc: r.acc, at: r.at }; }),
      me,
    };
  });

  /* 毎日のおだい・れんしゅうの記録・クラス・かだい・クラス対抗・アカウント削除（classroom.js） */
  const classroom = Classroom.install({
    on, HttpError, db, store, lim, L, needUser, sessionOf, pub, rankCache, jstWeekId, MODE_RE,
    users: { byLogin, bySession, byCred }, checkSecret, normPass, clearSid,
  });

  /* ---------- HTTP ---------- */
  function send(res, status, obj, cookies) {
    const body = JSON.stringify(obj);
    const h = {
      'Content-Type': 'application/json; charset=utf-8',
      'Content-Length': Buffer.byteLength(body),
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    };
    if (cookies && cookies.length) h['Set-Cookie'] = cookies;
    res.writeHead(status, h);
    res.end(body);
  }
  function fail(res, status, code, extra) {
    const ex = Object.assign({}, extra);
    const cookies = ex.$cookie; delete ex.$cookie;
    const error = ex.error || code; delete ex.error;
    send(res, status, { ok: false, error, message: MESSAGES[code] || MESSAGES['bad-request'], ...ex }, cookies);
  }

  async function handle(req, res) {
    let url;
    try { url = new URL(req.url || '/', 'http://x'); } catch (e) { return fail(res, 400, 'bad-request'); }
    const route = routes[req.method + ' ' + url.pathname];
    if (!route) {
      if (url.pathname.startsWith('/api/')) return fail(res, routes['GET ' + url.pathname] || routes['POST ' + url.pathname] ? 405 : 404, 'not-found');
      return fail(res, 404, 'not-found');
    }
    const ip = clientIp(req);
    if (!lim.hit('api:' + ip, L.apiPerMin, 60000)) return fail(res, 429, 'rate');
    try {
      let body = {};
      if (req.method === 'POST') {
        // CSRF 対策: 状態を変える POST は、このホストの画面からだけ受け付ける
        if (req.headers.origin !== ORIGIN) { req.resume(); return fail(res, 403, 'origin'); }
        body = await readBody(req, route.bodyMax || BODY_MAX);
      }
      const out = await route.fn({ req, body, ip, query: url.searchParams });
      const cookies = out.$cookie; delete out.$cookie;
      send(res, 200, { ok: true, ...out }, cookies);
    } catch (e) {
      if (e instanceof HttpError) return fail(res, e.status, e.code, e.extra);
      console.error('typing api error:', e && e.message);
      fail(res, 500, 'server');
    }
  }

  const server = http.createServer((req, res) => { handle(req, res).catch(() => { try { fail(res, 500, 'server'); } catch (e) { /* もう返せない */ } }); });
  server.headersTimeout = 20000;
  server.requestTimeout = 30000;

  /* ---------- WebSocket 中継（RFC 6455・テキストのみ） ---------- */
  const MAX_FRAME = 32 * 1024;
  const ids = new Map();   // id -> Conn
  const conns = new Set();
  const ipConns = new Map();
  // ランダム対戦のマッチング。ログイン中ならアカウントのニックネーム（NG 語は登録時に確かめ済み）を使う
  const mm = classroom.matchmaker({ ids, nickOf: (c) => (c.uid && db.users[c.uid] ? db.users[c.uid].nick : '') });

  class Conn {
    constructor(sock, ip, uid) {
      this.sock = sock; this.ip = ip; this.uid = uid || null; this.buf = Buffer.alloc(0);
      this.id = null; this.vc = new Map();   // cid -> 相手 Conn
      this.win = Date.now(); this.n = 0; this.strikes = 0; this.seen = Date.now();
      conns.add(this);
      sock.on('data', (d) => this.onData(d));
      sock.on('end', () => sock.destroy());   // http のソケットは半開きを許すので、相手が閉じたらこちらも閉じる
      sock.on('close', () => this.onClose());
      sock.on('error', () => {});
    }
    allow() {
      const now = Date.now();
      if (now - this.win >= 1000) { this.win = now; this.n = 0; }
      return ++this.n <= L.wsMsgPerSec;
    }
    onData(d) {
      this.seen = Date.now();
      this.buf = this.buf.length ? Buffer.concat([this.buf, d]) : d;
      if (this.buf.length > MAX_FRAME * 4) return this.sock.destroy();
      for (;;) {
        const b = this.buf;
        if (b.length < 2) return;
        const fin = b[0] & 128, op = b[0] & 15, masked = b[1] & 128;
        let len = b[1] & 127, off = 2;
        if (len === 126) { if (b.length < 4) return; len = b.readUInt16BE(2); off = 4; }
        else if (len === 127) { if (b.length < 10) return; const big = b.readBigUInt64BE(2); if (big > BigInt(MAX_FRAME)) return this.sock.destroy(); len = Number(big); off = 10; }
        if (len > MAX_FRAME || !masked || !fin) return this.sock.destroy();   // 分割フレームは使わない
        if (b.length < off + 4 + len) return;
        const mask = b.subarray(off, off + 4); off += 4;
        const payload = Buffer.from(b.subarray(off, off + len));
        for (let i = 0; i < len; i++) payload[i] ^= mask[i & 3];
        this.buf = b.subarray(off + len);
        if (op === 8) { this.frame(8, Buffer.alloc(0)); this.sock.end(); return; }
        if (op === 9) { this.frame(10, payload.subarray(0, 125)); continue; }
        if (op === 10) continue;
        if (op !== 1) return this.sock.destroy();
        if (!this.allow()) { if (++this.strikes > 200) return this.sock.destroy(); continue; }
        let m; try { m = JSON.parse(payload.toString('utf8')); } catch (e) { continue; }
        if (m && typeof m === 'object') { try { this.handle(m); } catch (e) { console.error('ws error:', e && e.message); } }
      }
    }
    frame(op, payload) {
      if (this.sock.destroyed || !this.sock.writable) return;
      const len = payload.length; let head;
      if (len < 126) head = Buffer.from([128 | op, len]);
      else if (len < 65536) { head = Buffer.alloc(4); head[0] = 128 | op; head[1] = 126; head.writeUInt16BE(len, 2); }
      else { head = Buffer.alloc(10); head[0] = 128 | op; head[1] = 127; head.writeBigUInt64BE(BigInt(len), 2); }
      this.sock.write(Buffer.concat([head, payload]));
    }
    send(o) { this.frame(1, Buffer.from(JSON.stringify(o))); }
    handle(m) {
      const cidOk = typeof m.cid === 'string' && m.cid.length >= 1 && m.cid.length <= 64;
      switch (m.k) {
        case 'open': {
          const id = m.id;
          if (typeof id !== 'string' || !/^kp-[A-Za-z0-9_-]{3,37}$/.test(id)) return this.send({ k: 'err', e: 'bad-id' });
          if (this.id === id) return this.send({ k: 'opened', id });
          if (this.id || ids.has(id)) return this.send({ k: 'err', e: 'unavailable-id' });
          mm.remove(this);   // 部屋に入るなら 待ち行列から抜ける
          this.id = id; ids.set(id, this);
          return this.send({ k: 'opened', id });
        }
        case 'connect': {
          if (!cidOk) return;
          const peer = typeof m.to === 'string' ? ids.get(m.to) : null;
          if (!this.id || !peer || peer === this || this.vc.has(m.cid) || peer.vc.has(m.cid)
              || this.vc.size >= L.wsMaxVirtual || peer.vc.size >= L.wsMaxVirtual) return this.send({ k: 'err', e: 'peer-unavailable', cid: m.cid });
          this.vc.set(m.cid, peer); peer.vc.set(m.cid, this);
          peer.send({ k: 'conn', from: this.id, cid: m.cid });
          return this.send({ k: 'ack', cid: m.cid });
        }
        case 'data': {
          if (!cidOk || typeof m.d !== 'string' || m.d.length > 4096) return;
          const peer = this.vc.get(m.cid);
          if (peer) peer.send({ k: 'data', cid: m.cid, d: m.d });
          return;
        }
        case 'queue':
        case 'unqueue':
          return mm.onMessage(this, m);
        case 'close': {
          if (!cidOk) return;
          const peer = this.vc.get(m.cid);
          if (!peer) return;
          this.vc.delete(m.cid);
          if (peer.vc.get(m.cid) === this) { peer.vc.delete(m.cid); peer.send({ k: 'close', cid: m.cid }); }
          return;
        }
        default:
      }
    }
    onClose() {
      if (!conns.delete(this)) return;
      mm.remove(this);
      const n = (ipConns.get(this.ip) || 1) - 1;
      if (n > 0) ipConns.set(this.ip, n); else ipConns.delete(this.ip);
      if (this.id && ids.get(this.id) === this) ids.delete(this.id);
      for (const [cid, peer] of this.vc) {
        if (peer.vc.get(cid) === this) { peer.vc.delete(cid); peer.send({ k: 'close', cid }); }
      }
      this.vc.clear();
    }
  }

  server.on('upgrade', (req, sock) => {
    sock.on('error', () => {});
    const reject = (code, text) => { sock.end(`HTTP/1.1 ${code} ${text}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`); };
    const key = req.headers['sec-websocket-key'];
    let p = ''; try { p = new URL(req.url || '/', 'http://x').pathname; } catch (e) { /* 下で断る */ }
    if (p !== '/ws' || String(req.headers.upgrade || '').toLowerCase() !== 'websocket' || !key || !/^[A-Za-z0-9+/]{22}==$/.test(key)) return reject(400, 'Bad Request');
    if (req.headers.origin !== ORIGIN) return reject(403, 'Forbidden');
    const ip = clientIp(req);
    const n = ipConns.get(ip) || 0;
    if (conns.size >= L.wsMaxConns || n >= L.wsPerIp) return reject(503, 'Service Unavailable');
    ipConns.set(ip, n + 1);
    const accept = crypto.createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    sock.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
    sock.setNoDelay(true);
    const ses = sessionOf(req);
    new Conn(sock, ip, ses ? ses.u.uid : null);
  });

  /* ---------- 片づけ ---------- */
  const sweeper = setInterval(() => {
    const t = Date.now();
    lim.sweep();
    for (const [k, e] of regCh) if (e.exp <= t) regCh.delete(k);
    for (const [k, e] of loginCh) if (e.exp <= t) loginCh.delete(k);
    for (const c of conns) {
      if (t - c.seen > 75000) c.sock.destroy();
      else c.frame(9, Buffer.alloc(0));   // 25秒ごとの ping（ブラウザが自動で pong を返す）
    }
  }, 25000);
  sweeper.unref();
  server.on('close', () => { clearInterval(sweeper); mm.stop(); store.flush(); });

  function closeAll() { for (const c of conns) c.sock.destroy(); }

  return { server, store, closeAll, _internal: { lim, db, ids, mm } };
}

module.exports = { createApp, jstWeekId, MESSAGES };

if (require.main === module) {
  const PORT = +process.env.PORT || 8080;
  const app = createApp();
  const stop = () => { app.store.flush(); process.exit(0); };
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
  app.server.listen(PORT, '0.0.0.0', () => console.log(`typing api on :${PORT} (host ${process.env.TYPING_HOST || 'localhost'}, users ${Object.keys(app.store.db.users).length})`));
}
