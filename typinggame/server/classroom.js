'use strict';
/*
 * 学校で使うための API（server.js から install する）。契約は API.md の「毎日のおだい」以降。
 * - 毎日のおだい（日付ごと・学年帯ごと・ことばごとのランキング。1日3回まで・いちばん良い回が残る）
 * - れんしゅうの記録（人ごとに日ごとの合計だけ。60日分）
 * - クラス（先生モード）・授業用リンク（かだい）・クラス対抗
 * - アカウントを消す・自分のデータを書き出す
 * - ランダム対戦のマッチング（/ws の上。server.js の Conn から呼ぶ）
 */
const crypto = require('crypto');
const { checkNick, hasNg } = require('./ngwords.js');

const DAY = 86400000;
const CODE_ABC = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';   // 見まちがえやすい 0 O 1 I は使わない
const DAILY_TRIES = 3;
const DAILY_KEEP_DAYS = 14;
const PRAC_KEEP_DAYS = 60;
const MAX_CLASSES = 5;          // 先生 1 人あたり
const MAX_MEMBERS = 60;         // クラス 1 つあたり
const MAX_JOINED = 3;           // 生徒 1 人あたり
const MAX_TASKS = 30;           // クラス 1 つあたり
const MAX_TASK_WORDS = 100;
const TASK_MODES = ['practice', 'timeattack', 'lesson', 'custom', 'daily'];
const RANK_ROWS = 50;
const CLASS_RANK_MIN = 3;

const MESSAGES = {
  forbidden: 'これは みられないよ',
  'not-member': 'この クラスに はいっていないよ',
  'class-name': 'クラスの なまえは 1〜20もじの もじと すうじに してね',
  'class-limit': 'クラスは 5つまで つくれるよ',
  'class-full': 'この クラスは いっぱいだよ（60にんまで）',
  'join-limit': 'はいれる クラスは 3つまでだよ',
  'bad-code': 'その さんかコードの クラスは みつからないよ',
  'own-class': 'じぶんの クラスには はいれないよ',
  'task-limit': 'かだいは 1クラス 30こまでだよ。ふるいものを けしてね',
  'task-words': 'ことばの リストを たしかめてね（100こまで・1つ 40もじまで）',
  'daily-date': 'きょうの おだいでは ないよ。ページを よみこみなおしてね',
  'daily-limit': 'きょうの おだいは 3かいまでだよ。また あした！',
};

const isInt = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;
const isLang = (v) => v === 'ja' || v === 'en';
/** 日本時間の日付 'YYYY-MM-DD' */
const jstDay = (t = Date.now()) => new Date(t + 9 * 3600000).toISOString().slice(0, 10);
/** 学年 → 学年帯（1=小1・2 2=小3・4 3=小5・6 4=中学以上） */
const gradeBand = (g) => (g <= 2 ? 1 : g <= 4 ? 2 : g <= 6 ? 3 : 4);
function randCode(n) { let s = ''; for (let i = 0; i < n; i++) s += CODE_ABC[crypto.randomInt(CODE_ABC.length)]; return s; }
const normCode = (c) => (typeof c === 'string' ? c.normalize('NFKC').toUpperCase().replace(/[^A-Z0-9]/g, '') : '');

/** クラス名・かだいの題名（NG 語・記号・電話番号らしいものは断る） */
function cleanTitle(raw, max = 20) {
  if (typeof raw !== 'string') return null;
  const s = raw.normalize('NFKC').replace(/\s+/g, ' ').trim();
  if (!s || [...s].length > max) return null;
  if (!/^[\p{L}\p{N}ー・_\- ]+$/u.test(s)) return null;
  if (/[0-9]{6,}/.test(s.replace(/[\s_\-ー・]/g, ''))) return null;
  if (hasNg(s)) return null;
  return s;
}

/** 打った数の確かめ（/api/score と同じ考え方）。おかしければ false */
function plausible({ keys, miss, chars, ms }, { minMs = 3000, maxMs = 30 * 60000, minKeys = 1 } = {}) {
  if (!isInt(ms, minMs, maxMs) || !isInt(keys, minKeys, 1e6) || !isInt(chars, minKeys, 1e6) || !isInt(miss, 0, 1e6)) return false;
  if (chars > keys || miss > Math.max(10, keys * 10)) return false;
  if (keys > ms / 25) return false;   // 1 秒 40 打より速いのは人ではない
  return true;
}

/**
 * ctx: { on, HttpError, db, store, lim, L, needUser, sessionOf, pub, users: { byLogin, bySession, byCred }, rankCache,
 *        checkSecret, normPass, jstWeekId, MODE_RE, clearSid }
 */
function install(ctx) {
  const { on, HttpError, db, store, lim, L, needUser, sessionOf, pub, rankCache, jstWeekId, MODE_RE } = ctx;
  if (!db.daily || typeof db.daily !== 'object') db.daily = {};
  if (!db.classes || typeof db.classes !== 'object') db.classes = {};
  if (!db.tasks || typeof db.tasks !== 'object') db.tasks = {};
  const lm = Object.assign({ dailyPerMin: 20, pracPerMin: 60, joinFailPerHour: 20, taskPerMin: 30, mmWaitMs: 8000 }, L);

  /* ---------- 索引 ---------- */
  const byCode = new Map();
  for (const c of Object.values(db.classes)) byCode.set(c.code, c.id);
  const classesOf = (uid) => Object.values(db.classes).filter((c) => c.members && c.members[uid]);
  const teaching = (uid) => Object.values(db.classes).filter((c) => c.teacher === uid);
  function classOr404(id) { const c = typeof id === 'string' && db.classes[id]; if (!c) throw new HttpError(404, 'not-found'); return c; }
  function mustTeach(u, id) { const c = classOr404(id); if (c.teacher !== u.uid) throw new HttpError(403, 'forbidden'); return c; }
  const newId = (prefix, taken) => { let id; do id = prefix + crypto.randomBytes(6).toString('hex'); while (taken[id]); return id; };

  /* =========================================================
     毎日のおだい
     ========================================================= */
  function dailyDateOk(date) {
    if (typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return false;
    const now = Date.now();
    // 日付が変わってすぐ（10 分まで）は、きのうの おだいの送信も受ける（遊んでいる途中で 0 時をまたいだ）
    return date === jstDay(now) || date === jstDay(now - 10 * 60000);
  }
  function dailyTable(date, key, create) {
    let d = db.daily[date];
    if (!d) {
      if (!create) return null;
      d = db.daily[date] = {};
      const keep = jstDay(Date.now() - DAILY_KEEP_DAYS * DAY);
      for (const k of Object.keys(db.daily)) if (k < keep) delete db.daily[k];
    }
    if (!d[key] && create) d[key] = {};
    return d[key] || null;
  }
  const dailyRows = (tbl) => Object.entries(tbl || {}).filter(([uid, e]) => db.users[uid] && e.score > 0)
    .map(([uid, e]) => ({ uid, ...e })).sort((a, b) => b.score - a.score || a.at - b.at);

  on('POST', '/api/daily', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('daily:' + u.uid, lm.dailyPerMin, 60000)) throw new HttpError(429, 'rate');
    const { date, lang, band, chars, keys, miss, ms } = body;
    if (!isLang(lang) || !isInt(band, 1, 4)) throw new HttpError(400, 'invalid');
    if (!dailyDateOk(date)) throw new HttpError(400, 'daily-date');
    if (!plausible({ chars, keys, miss, ms }) || (keys * 60000) / ms > 1200) throw new HttpError(400, 'invalid');
    const tbl = dailyTable(date, `${band}|${lang}`, true);
    const old = tbl[u.uid];
    if (old && old.tries >= DAILY_TRIES) throw new HttpError(400, 'daily-limit');
    const acc = keys / (keys + miss);
    const score = Math.round(((chars * 60000) / ms) * acc * acc);
    const entry = { score, cpm: Math.round((keys * 60000) / ms), acc: Math.round(acc * 1000) / 10, at: Date.now(), tries: (old ? old.tries : 0) + 1 };
    const best = !old || score > old.score;
    tbl[u.uid] = best ? entry : { ...old, tries: entry.tries };
    store.save();
    const rows = dailyRows(tbl);
    const i = rows.findIndex((r) => r.uid === u.uid);
    return { score, best, tries: entry.tries, left: DAILY_TRIES - entry.tries, rank: i >= 0 ? i + 1 : null, total: rows.length };
  });

  on('GET', '/api/daily', ({ req, query }) => {
    const date = query.get('date') || jstDay(), lang = query.get('lang'), band = Number(query.get('band'));
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !isLang(lang) || !isInt(band, 1, 4)) throw new HttpError(400, 'bad-request');
    const tbl = dailyTable(date, `${band}|${lang}`, false);
    const rows = dailyRows(tbl);
    const s = sessionOf(req);
    let me = null;
    if (s && tbl && tbl[s.u.uid]) {
      const e = tbl[s.u.uid], i = rows.findIndex((r) => r.uid === s.u.uid);
      me = { rank: i >= 0 ? i + 1 : null, score: e.score, tries: e.tries, left: Math.max(0, DAILY_TRIES - e.tries) };
    }
    return {
      date, today: jstDay(), tries: DAILY_TRIES,
      rows: rows.slice(0, RANK_ROWS).map((r) => { const ru = db.users[r.uid]; return { nick: ru.nick, grade: ru.grade, score: r.score, cpm: r.cpm, acc: r.acc, at: r.at }; }),
      total: rows.length, me,
    };
  });

  /* =========================================================
     れんしゅうの記録（先生のダッシュボード用）
     u.prac = { d: { 'YYYY-MM-DD': [ms, plays, keys, miss] }, ms, plays, keys, miss, last, best, weak: { key: 重み } }
     ========================================================= */
  on('POST', '/api/practice', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('prac:' + u.uid, lm.pracPerMin, 60000)) throw new HttpError(429, 'rate');
    const { mode, lang, ms, keys, miss, chars } = body;
    if (typeof mode !== 'string' || !MODE_RE.test(mode) || !isLang(lang)) throw new HttpError(400, 'invalid');
    if (!isInt(ms, 1000, 2 * 3600000) || !isInt(keys, 0, 1e6) || !isInt(miss, 0, 1e6) || !isInt(chars, 0, 1e6) || chars > Math.max(keys, 0) || keys > ms / 25) throw new HttpError(400, 'invalid');
    const wk = body.weakKeys === undefined ? [] : body.weakKeys;
    if (!Array.isArray(wk) || wk.length > 5 || !wk.every((k) => typeof k === 'string' && /^[!-~]$/.test(k))) throw new HttpError(400, 'invalid');
    const p = u.prac || (u.prac = { d: {}, ms: 0, plays: 0, keys: 0, miss: 0, last: 0, best: 0, weak: {} });
    const day = jstDay();
    const b = p.d[day] || (p.d[day] = [0, 0, 0, 0]);
    b[0] += ms; b[1] += 1; b[2] += keys; b[3] += miss;
    const keep = jstDay(Date.now() - PRAC_KEEP_DAYS * DAY);
    for (const k of Object.keys(p.d)) if (k < keep) delete p.d[k];
    p.ms += ms; p.plays += 1; p.keys += keys; p.miss += miss; p.last = Date.now();
    if (ms >= 20000 && keys >= 20) p.best = Math.max(p.best || 0, Math.round((keys * 60000) / ms));
    // にがてキー：古いものは少しずつ薄める。上位ほど重い
    for (const k of Object.keys(p.weak)) { p.weak[k] = Math.round(p.weak[k] * 0.9 * 100) / 100; if (p.weak[k] < 0.3) delete p.weak[k]; }
    [...new Set(wk.map((k) => k.toLowerCase()))].forEach((k, i) => { p.weak[k] = Math.round(((p.weak[k] || 0) + (5 - i)) * 100) / 100; });
    const top = Object.entries(p.weak).sort((a, b2) => b2[1] - a[1]).slice(0, 12);
    p.weak = Object.fromEntries(top);
    store.save();
    return {};
  });

  /* =========================================================
     クラス（先生モード）
     ========================================================= */
  const classPub = (c) => ({ id: c.id, name: c.name, grade: c.grade, code: c.code, created: c.created, count: Object.keys(c.members).length });
  const classShort = (c) => ({ id: c.id, name: c.name, grade: c.grade, teacher: (db.users[c.teacher] || {}).nick || '', count: Object.keys(c.members).length });

  on('POST', '/api/class/create', ({ req, body }) => {
    const u = needUser(req);
    const name = cleanTitle(body.name);
    if (!name) throw new HttpError(400, 'class-name');
    if (!isInt(body.grade, 1, 7)) throw new HttpError(400, 'grade');
    if (teaching(u.uid).length >= MAX_CLASSES) throw new HttpError(400, 'class-limit');
    let code; do code = randCode(8); while (byCode.has(code));
    const id = newId('c_', db.classes);
    const c = { id, name, grade: body.grade, teacher: u.uid, code, created: Date.now(), members: {} };
    db.classes[id] = c; byCode.set(code, id); store.save();
    return { class: classPub(c) };
  });

  on('GET', '/api/class/mine', ({ req }) => {
    const u = needUser(req);
    return { teaching: teaching(u.uid).map(classPub), joined: classesOf(u.uid).map(classShort) };
  });

  on('POST', '/api/class/join', ({ req, body }) => {
    const u = needUser(req);
    const code = normCode(body.code);
    if (lim.count('joinfail:' + u.uid) >= lm.joinFailPerHour) throw new HttpError(429, 'rate');
    const id = code.length === 8 ? byCode.get(code) : null;
    const c = id && db.classes[id];
    if (!c) { lim.hit('joinfail:' + u.uid, Infinity, 3600000); throw new HttpError(404, 'bad-code'); }
    if (c.teacher === u.uid) throw new HttpError(400, 'own-class');
    if (c.members[u.uid]) return { class: classShort(c) };
    if (classesOf(u.uid).length >= MAX_JOINED) throw new HttpError(400, 'join-limit');
    if (Object.keys(c.members).length >= MAX_MEMBERS) throw new HttpError(400, 'class-full');
    c.members[u.uid] = Date.now(); store.save();
    return { class: classShort(c) };
  });

  on('POST', '/api/class/leave', ({ req, body }) => {
    const u = needUser(req);
    const c = classOr404(body.id);
    if (!c.members[u.uid]) throw new HttpError(404, 'not-found');
    delete c.members[u.uid]; store.save();
    return {};
  });

  on('POST', '/api/class/remove', ({ req, body }) => {
    const u = needUser(req);
    const c = mustTeach(u, body.id);
    if (typeof body.uid !== 'string' || !c.members[body.uid]) throw new HttpError(404, 'not-found');
    delete c.members[body.uid]; store.save();
    return { class: classPub(c) };
  });

  on('POST', '/api/class/code', ({ req, body }) => {
    const u = needUser(req);
    const c = mustTeach(u, body.id);
    byCode.delete(c.code);
    let code; do code = randCode(8); while (byCode.has(code));
    c.code = code; byCode.set(code, c.id); store.save();
    return { class: classPub(c) };
  });

  function deleteClass(c) {
    for (const [tid, tk] of Object.entries(db.tasks)) if (tk.cls === c.id) delete db.tasks[tid];
    byCode.delete(c.code);
    delete db.classes[c.id];
    classRankCache.clear();
  }
  on('POST', '/api/class/delete', ({ req, body }) => {
    const u = needUser(req);
    deleteClass(mustTeach(u, body.id)); store.save();
    return {};
  });

  function weekMs(p, weekId) {
    let sum = 0;
    for (const [d, b] of Object.entries(p.d || {})) if (d >= weekId) sum += b[0];
    return sum;
  }
  const taskPub = (tk) => ({ id: tk.id, title: tk.title, mode: tk.mode, lang: tk.lang, grade: tk.grade, lesson: tk.lesson || null, words: tk.words || null, minutes: tk.minutes, created: tk.created });

  on('GET', '/api/class/dashboard', ({ req, query }) => {
    const u = needUser(req);
    const c = mustTeach(u, query.get('id'));
    const week = jstWeekId();
    const days = [];
    for (let i = 13; i >= 0; i--) days.push(jstDay(Date.now() - i * DAY));
    const students = Object.entries(c.members).filter(([uid]) => db.users[uid]).map(([uid, joined]) => {
      const s = db.users[uid], p = s.prac || {};
      const tot = (p.keys || 0) + (p.miss || 0);
      return {
        uid, nick: s.nick, loginId: s.loginId, grade: s.grade, joined,
        last: p.last || null, totalMs: p.ms || 0, plays: p.plays || 0, keys: p.keys || 0, miss: p.miss || 0,
        bestCpm: p.best || 0, acc: tot ? Math.round(((p.keys || 0) / tot) * 1000) / 10 : null,
        weekMs: weekMs(p, week),
        days: days.map((d) => ((p.d || {})[d] ? p.d[d][0] : 0)),
        weak: Object.entries(p.weak || {}).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([k]) => k),
      };
    }).sort((a, b) => a.nick.localeCompare(b.nick, 'ja'));
    const tasks = Object.values(db.tasks).filter((tk) => tk.cls === c.id).sort((a, b) => b.created - a.created).map((tk) => ({
      ...taskPub(tk),
      results: Object.entries(tk.results || {}).filter(([uid]) => db.users[uid] && c.members[uid])
        .map(([uid, r]) => ({ uid, nick: db.users[uid].nick, score: r.score, cpm: r.cpm, acc: r.acc, ms: r.ms, tries: r.tries, at: r.at }))
        .sort((a, b) => b.score - a.score),
    }));
    return { class: classPub(c), days, week, students, tasks };
  });

  /* =========================================================
     授業用リンク（かだい）
     ========================================================= */
  const JA_K = /^[ぁ-ゖゝゞァ-ヺーヽヾ、。！？!?,.\-a-z0-9 ]+$/u;
  const EN_K = /^[\x20-\x7e]+$/;
  function cleanWords(arr, lang) {
    if (!Array.isArray(arr) || arr.length < 1 || arr.length > MAX_TASK_WORDS) return null;
    const out = [];
    for (const w of arr) {
      const o = typeof w === 'string' ? { k: w } : w;
      if (!o || typeof o !== 'object' || typeof o.k !== 'string') return null;
      const k = o.k.normalize('NFKC').trim();
      const t = typeof o.t === 'string' && o.t.trim() ? o.t.normalize('NFKC').trim() : k;
      if (!k || [...k].length > 40 || [...t].length > 40) return null;
      if (!(lang === 'en' ? EN_K : JA_K).test(lang === 'en' ? k : k.toLowerCase())) return null;
      if (/[\u0000-\u001f\u007f<>]/.test(t) || hasNg(t) || hasNg(k)) return null;
      out.push(t === k ? { k: lang === 'en' ? k : k.toLowerCase() } : { t, k: lang === 'en' ? k : k.toLowerCase() });
    }
    return out;
  }

  on('POST', '/api/task/create', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('task:' + u.uid, lm.taskPerMin, 60000)) throw new HttpError(429, 'rate');
    const c = mustTeach(u, body.cls);
    const { mode, lang, grade, minutes } = body;
    if (!TASK_MODES.includes(mode) || !isLang(lang) || !isInt(grade, 1, 7) || !isInt(minutes, 1, 45)) throw new HttpError(400, 'bad-request');
    const title = body.title === undefined || body.title === '' ? '' : cleanTitle(body.title);
    if (title === null) throw new HttpError(400, 'class-name');
    let lesson = null, words = null;
    if (mode === 'lesson') {
      if (typeof body.lesson !== 'string' || !/^[a-z0-9_-]{1,32}$/i.test(body.lesson)) throw new HttpError(400, 'bad-request');
      lesson = body.lesson;
    }
    if (mode === 'custom') { words = cleanWords(body.words, lang); if (!words) throw new HttpError(400, 'task-words'); }
    if (Object.values(db.tasks).filter((tk) => tk.cls === c.id).length >= MAX_TASKS) throw new HttpError(400, 'task-limit');
    let id; do id = randCode(10); while (db.tasks[id]);
    const tk = { id, cls: c.id, by: u.uid, title, mode, lang, grade, lesson, words, minutes, created: Date.now(), results: {} };
    db.tasks[id] = tk; store.save();
    return { task: taskPub(tk) };
  }, { bodyMax: 32 * 1024 });

  on('GET', '/api/task', ({ req, query }) => {
    const id = normCode(query.get('id'));
    const tk = id.length === 10 && db.tasks[id];
    if (!tk) throw new HttpError(404, 'not-found');
    const c = db.classes[tk.cls];
    if (!c) throw new HttpError(404, 'not-found');
    const s = sessionOf(req);
    const role = !s ? 'guest' : c.teacher === s.u.uid ? 'teacher' : c.members[s.u.uid] ? 'member' : 'other';
    const r = s && tk.results[s.u.uid];
    return { task: { ...taskPub(tk), cls: { name: c.name, grade: c.grade } }, role, mine: r ? { score: r.score, cpm: r.cpm, acc: r.acc, tries: r.tries, at: r.at } : null };
  });

  on('POST', '/api/task/submit', ({ req, body }) => {
    const u = needUser(req);
    if (!lim.hit('task:' + u.uid, lm.taskPerMin, 60000)) throw new HttpError(429, 'rate');
    const id = normCode(body.id);
    const tk = id.length === 10 && db.tasks[id];
    if (!tk) throw new HttpError(404, 'not-found');
    const c = db.classes[tk.cls];
    if (!c || !c.members[u.uid]) throw new HttpError(403, 'not-member');
    const { chars, keys, miss, ms } = body;
    if (!plausible({ chars, keys, miss, ms }, { minMs: 3000, maxMs: tk.minutes * 60000 + 10000 })) throw new HttpError(400, 'invalid');
    const acc = keys / (keys + miss);
    const score = Math.round(chars * acc * acc);
    const old = tk.results[u.uid];
    const entry = { score, cpm: Math.round((keys * 60000) / ms), acc: Math.round(acc * 1000) / 10, ms, at: Date.now(), tries: (old ? old.tries : 0) + 1 };
    const best = !old || score > old.score;
    tk.results[u.uid] = best ? entry : { ...old, tries: entry.tries };
    store.save();
    return { score, best, tries: entry.tries };
  });

  on('POST', '/api/task/delete', ({ req, body }) => {
    const u = needUser(req);
    const tk = typeof body.id === 'string' && db.tasks[normCode(body.id)];
    if (!tk) throw new HttpError(404, 'not-found');
    mustTeach(u, tk.cls);
    delete db.tasks[tk.id]; store.save();
    return {};
  });

  /* =========================================================
     クラス対抗（今週・タイムアタック）
     1 人の点 = 今週のタイムアタックの上位 3 回の平均。クラスの点 = 遊んだ人の平均（3 人以上遊んだクラスだけ）
     ========================================================= */
  const classRankCache = new Map();
  function noteTimeAttack(u, lang, score) {
    const w = jstWeekId();
    if (!u.ta || u.ta.w !== w) u.ta = { w, ja: [], en: [] };
    const arr = u.ta[lang];
    arr.push(score); arr.sort((a, b) => b - a); arr.length = Math.min(arr.length, 3);
    classRankCache.clear();
  }
  function classRanking(lang) {
    const w = jstWeekId();
    const hit = classRankCache.get(lang);
    if (hit && hit.w === w && Date.now() - hit.at < 30000) return hit.rows;
    const rows = [];
    for (const c of Object.values(db.classes)) {
      const ps = Object.keys(c.members).map((uid) => db.users[uid]).filter((m) => m && m.ta && m.ta.w === w && m.ta[lang] && m.ta[lang].length)
        .map((m) => m.ta[lang].reduce((a, b) => a + b, 0) / m.ta[lang].length);
      if (ps.length < CLASS_RANK_MIN) continue;
      rows.push({ id: c.id, name: c.name, grade: c.grade, score: Math.round(ps.reduce((a, b) => a + b, 0) / ps.length), players: ps.length, created: c.created });
    }
    rows.sort((a, b) => b.score - a.score || b.players - a.players || a.created - b.created);
    classRankCache.set(lang, { w, at: Date.now(), rows });
    return rows;
  }
  on('GET', '/api/class/ranking', ({ req, query }) => {
    const lang = query.get('lang') || 'ja';
    if (!isLang(lang)) throw new HttpError(400, 'bad-request');
    const rows = classRanking(lang);
    const s = sessionOf(req);
    let mine = [];
    if (s) {
      const my = [...teaching(s.u.uid), ...classesOf(s.u.uid)];
      mine = my.map((c) => { const i = rows.findIndex((r) => r.id === c.id); return { name: c.name, grade: c.grade, rank: i >= 0 ? i + 1 : null, players: i >= 0 ? rows[i].players : 0 }; });
    }
    return { week: jstWeekId(), min: CLASS_RANK_MIN, rows: rows.slice(0, RANK_ROWS).map(({ name, grade, score, players }) => ({ name, grade, score, players })), mine };
  });

  /* =========================================================
     アカウントを消す・データの書き出し
     ========================================================= */
  function removeUser(u) {
    const { byLogin, bySession, byCred } = ctx.users;
    for (const s of u.sessions || []) bySession.delete(s.h);
    for (const k of u.keys || []) byCred.delete(k.id);
    if (byLogin.get(u.loginId) === u.uid) byLogin.delete(u.loginId);
    for (const tbl of [db.scores.all, (db.scores.week || {}).data || {}]) for (const key of Object.keys(tbl)) { delete tbl[key][u.uid]; if (!Object.keys(tbl[key]).length) delete tbl[key]; }
    for (const d of Object.values(db.daily)) for (const key of Object.keys(d)) delete d[key][u.uid];
    for (const c of Object.values(db.classes)) {
      if (c.teacher === u.uid) deleteClass(c);
      else delete c.members[u.uid];
    }
    for (const tk of Object.values(db.tasks)) if (tk.results) delete tk.results[u.uid];
    store.deleteSave(u.uid);
    delete db.users[u.uid];
    rankCache.clear(); classRankCache.clear();
    store.save(); store.flush();
  }

  on('POST', '/api/account/delete', async ({ req, body }) => {
    const s = sessionOf(req);
    if (!s) throw new HttpError(401, 'login');
    const u = s.u;
    if (lim.count('pwfail:' + u.uid) >= L.idFailPerHour) throw new HttpError(429, 'rate-code', { error: 'rate' });
    const cur = ctx.normPass(body.pass);
    if (!cur || [...cur].length > 64 || !(await ctx.checkSecret(cur, u.pass))) { lim.hit('pwfail:' + u.uid, Infinity, 3600000); throw new HttpError(400, 'bad-pass'); }
    if (!db.users[u.uid]) throw new HttpError(401, 'login');   // 確かめている間に消えた
    removeUser(u);
    return { $cookie: [ctx.clearSid] };
  });

  on('GET', '/api/account/export', ({ req }) => {
    const u = needUser(req);
    const scores = [];
    for (const [period, tbl] of [['all', db.scores.all], ['week', (db.scores.week || {}).data || {}]]) {
      for (const [key, t] of Object.entries(tbl)) if (t[u.uid]) { const [mode, grade, lang] = key.split('|'); scores.push({ period, mode, grade: +grade, lang, ...t[u.uid] }); }
    }
    const daily = [];
    for (const [date, d] of Object.entries(db.daily)) for (const [key, t] of Object.entries(d)) if (t[u.uid]) { const [band, lang] = key.split('|'); daily.push({ date, band: +band, lang, ...t[u.uid] }); }
    const tasks = Object.values(db.tasks).filter((tk) => tk.results && tk.results[u.uid]).map((tk) => ({ title: tk.title, mode: tk.mode, class: (db.classes[tk.cls] || {}).name || '', ...tk.results[u.uid] }));
    return {
      exportedAt: Date.now(),
      user: pub(u),
      passkeys: (u.keys || []).map((k) => ({ created: k.created, lastUsed: k.lastUsed || null })),
      save: u.rev ? store.readSave(u.uid) : null,
      practice: u.prac || null,
      scores, daily, tasks,
      classes: {
        teaching: teaching(u.uid).map((c) => ({ name: c.name, grade: c.grade, code: c.code, created: c.created, count: Object.keys(c.members).length })),
        joined: classesOf(u.uid).map((c) => ({ name: c.name, grade: c.grade, joined: c.members[u.uid] })),
      },
    };
  });

  return { noteTimeAttack, removeUser, MESSAGES, matchmaker: (o) => createMatchmaker({ ...o, waitMs: lm.mmWaitMs }) };
}

/* =========================================================
   ランダム対戦のマッチング
   クライアント → { k:"queue", lang, band, nick?, av?, grade? } / { k:"unqueue" }
   サーバー → { k:"queued", n } / { k:"unqueued" } / { k:"match", host, room, pin, n, nick } / { k:"err", e:"queue" }
   ========================================================= */
function createMatchmaker({ ids, waitMs = 8000, nickOf }) {
  const queues = new Map();   // 'lang|band' → [{ conn, at, nick }]
  const where = new Map();    // conn → key

  function counts(key) {
    const q = queues.get(key) || [];
    for (const e of q) e.conn.send({ k: 'queued', n: q.length });
  }
  function remove(conn) {
    const key = where.get(conn);
    if (!key) return false;
    where.delete(conn);
    const q = (queues.get(key) || []).filter((e) => e.conn !== conn);
    if (q.length) queues.set(key, q); else queues.delete(key);
    counts(key);
    return true;
  }
  function roomId() {
    const abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
    let id;
    do { id = 'kp-rm'; for (let i = 0; i < 12; i++) id += abc[crypto.randomInt(abc.length)]; } while (ids.has(id));
    return id;
  }
  function match(key, group) {
    const q = queues.get(key).filter((e) => !group.includes(e));
    if (q.length) queues.set(key, q); else queues.delete(key);
    const room = roomId(), pin = String(crypto.randomInt(100)).padStart(2, '0');
    const host = group[0].conn;
    host.id = room; ids.set(room, host);   // 部屋主の接続を部屋の id として登録しておく（ゲストはすぐ dial できる）
    group.forEach((e, i) => { where.delete(e.conn); e.conn.send({ k: 'match', host: i === 0, room, pin, n: group.length, nick: e.nick }); });
    counts(key);
  }
  function check(now = Date.now()) {
    for (const [key, q] of [...queues]) {
      while (q.length >= 4 && queues.get(key) === q) match(key, q.slice(0, 4));
      const cur = queues.get(key);
      if (cur && cur.length >= 2 && now - cur[0].at >= waitMs) match(key, cur.slice(0, 4));
    }
  }
  function onMessage(conn, m) {
    if (m.k === 'unqueue') { remove(conn); conn.send({ k: 'unqueued' }); return; }
    // 部屋に入っている接続・おかしな入力は並べない
    if (conn.id || conn.vc.size || where.has(conn) || !isLang(m.lang) || !isInt(m.band, 1, 4)) return conn.send({ k: 'err', e: 'queue' });
    const key = `${m.lang}|${m.band}`;
    let nick = nickOf(conn);
    if (!nick) { const r = checkNick(typeof m.nick === 'string' ? m.nick : ''); nick = r.ok ? r.nick : 'プレイヤー'; }
    const q = queues.get(key) || [];
    q.push({ conn, at: Date.now(), nick });
    queues.set(key, q); where.set(conn, key);
    counts(key);
    check();
  }
  const timer = setInterval(check, 1000);
  timer.unref();
  return { onMessage, remove, check, stop: () => clearInterval(timer), _queues: queues };
}

module.exports = { install, jstDay, gradeBand, MESSAGES, createMatchmaker, CODE_ABC };
