/* ==========================================================================
 * Store — データ保存
 *  localStorage: 設定・プロフィール（小さく頻繁に読む）＋ 直前の正常データのバックアップ
 *  IndexedDB   : プレイ履歴の詳細（大きい・追記型）。使えない環境ではメモリで代替。
 *  読み込み・インポートは全てスキーマ検証を通し、未知のキーは捨てる。
 * ========================================================================== */
const Store = (() => {
  'use strict';
  const { V } = Guard;
  const VERSION = 4;
  const K = { profile: 'keypon.profile', backup: 'keypon.profile.bak', settings: 'keypon.settings', teacher: 'keypon.teacher' };
  const ID = /^[a-z0-9_]{1,24}$/;
  const STATKEY = /^[\s\S]{1,6}$/;
  const triple = V.arr(V.num(0, 1e9), 3);

  const DEFAULT_SETTINGS = () => ({
    style: 'hepburn', fontScale: 1, contrast: false, cvd: false, motion: 'auto', quality: 'auto',
    sfx: 0.7, bgm: 0.4, mute: false, showRomaji: true, showKana: true, keyboard: true, fingers: true,
    vkbd: 'auto', kanaInput: false, breakMin: 20, furigana: 'auto', grade: 0,
  });
  const SETTINGS_SCHEMA = V.obj({
    style: V.soft(V.oneOf(['hepburn', 'kunrei']), 'hepburn'),
    fontScale: V.soft(V.num(0.8, 1.6), 1), contrast: V.soft(V.bool(), false), cvd: V.soft(V.bool(), false),
    motion: V.soft(V.oneOf(['auto', 'reduce', 'full']), 'auto'), quality: V.soft(V.oneOf(['auto', 'high', 'low']), 'auto'),
    sfx: V.soft(V.num(0, 1), 0.7), bgm: V.soft(V.num(0, 1), 0.4), mute: V.soft(V.bool(), false),
    showRomaji: V.soft(V.bool(), true), showKana: V.soft(V.bool(), true), keyboard: V.soft(V.bool(), true), fingers: V.soft(V.bool(), true),
    vkbd: V.soft(V.oneOf(['auto', 'on', 'off']), 'auto'), kanaInput: V.soft(V.bool(), false),
    breakMin: V.soft(V.int(0, 60), 20), furigana: V.soft(V.oneOf(['auto', 'always', 'off']), 'auto'), grade: V.soft(V.int(0, 6), 0),
  }, Object.keys(DEFAULT_SETTINGS()));

  const DEFAULT_PROFILE = () => ({
    v: VERSION, created: Date.now(), nick: '', avatar: { color: 'coral', hat: 'none', acc: 'none' },
    xp: 0, level: 1, stars: 0, skillPts: 0, skills: {}, items: ['theme_sky', 'hat_none', 'acc_none', 'color_coral'],
    theme: 'theme_sky', title: 't_new', titles: ['t_new'], ach: {},
    pet: { kind: 'egg', xp: 0, stage: 0, name: 'ポコ', fed: 0, last: 0 },
    best: {}, ghost: {}, stats: Analysis.blank(), history: [], review: [],
    totals: { plays: 0, keys: 0, words: 0, ms: 0, days: 0, lastDay: '', bossWins: 0, perfect: 0 },
    daily: { day: '', done: [], prog: {} }, weekly: { week: '', done: [], prog: {} },
    story: 0, rpg: 1, zukan: {}, tutorial: false, recent: [], personal: {}, season: {},
    placement: { t: 0, kpm: 0, acc: 0, level: 0 }, gear: { w: 0, s: 0 },
  });

  const sessionSchema = V.obj({
    t: V.num(0, 1e13), mode: V.str(24, ID), genre: V.str(24, /^[a-z0-9_]*$/), ms: V.num(0, 1e8), correct: V.int(0, 1e7), miss: V.int(0, 1e7),
    words: V.int(0, 1e6), acc: V.num(0, 100), kpm: V.num(0, 3000), wpm: V.num(0, 600), combo: V.int(0, 1e6), input: V.oneOf(['kbd', 'touch']),
    medianMs: V.num(0, 1e5),
  }, ['medianMs', 'genre']);
  const statsSchema = V.obj({
    keys: V.soft(V.map(STATKEY, triple, 500), {}), kana: V.soft(V.map(STATKEY, triple, 500), {}),
    bi: V.soft(V.map(STATKEY, triple, 500), {}), conf: V.soft(V.map(/^.{1,2}>.{1,2}$/, V.int(0, 1e7), 200), {}),
    genre: V.soft(V.map(ID, triple, 100), {}), diff: V.soft(V.map(/^[0-9]$/, triple, 10), {}),
  }, ['keys', 'kana', 'bi', 'conf', 'genre', 'diff']);
  const bestSchema = V.map(/^[a-z0-9_:]{1,40}$/, V.obj({ score: V.num(-1e9, 1e9), kpm: V.num(0, 3000), acc: V.num(0, 100), t: V.num(0, 1e13) }, ['kpm', 'acc', 't']), 200);
  const progSchema = V.obj({ day: V.soft(V.str(12), ''), week: V.soft(V.str(12), ''), done: V.soft(V.arr(V.str(24, ID), 20), []), prog: V.soft(V.map(ID, V.num(0, 1e9), 40), {}) }, ['day', 'week', 'done', 'prog']);

  const PROFILE_SCHEMA = V.obj({
    v: V.int(0, 99), created: V.soft(V.num(0, 1e13), Date.now),
    nick: V.soft(V.str(20, /^[ぁ-ゖァ-ヺー]*$/), ''),
    avatar: V.soft(V.obj({ color: V.str(24, ID), hat: V.str(24, ID), acc: V.str(24, ID) }), { color: 'coral', hat: 'none', acc: 'none' }),
    xp: V.soft(V.int(0, 1e9), 0), level: V.soft(V.int(1, 999), 1), stars: V.soft(V.int(0, 1e8), 0), skillPts: V.soft(V.int(0, 9999), 0),
    skills: V.soft(V.map(ID, V.int(0, 5), 40), {}), items: V.soft(V.arr(V.str(24, ID), 300), []),
    theme: V.soft(V.str(24, ID), 'theme_sky'), title: V.soft(V.str(24, ID), 't_new'), titles: V.soft(V.arr(V.str(24, ID), 200), ['t_new']),
    ach: V.soft(V.map(ID, V.num(0, 1e13), 300), {}),
    pet: V.soft(V.obj({ kind: V.str(24, ID), xp: V.int(0, 1e9), stage: V.int(0, 5), name: V.str(12, /^[ぁ-ゖァ-ヺー]*$/), fed: V.int(0, 1e7), last: V.num(0, 1e13) }), DEFAULT_PROFILE().pet),
    best: V.soft(bestSchema, {}),
    ghost: V.soft(V.map(/^[a-z0-9_:]{1,40}$/, V.arr(V.arr(V.num(0, 1e7), 2), 400), 20), {}),
    stats: V.soft(statsSchema, Analysis.blank),
    history: V.soft(V.arr(sessionSchema, 400), []),
    review: V.soft(V.arr(V.int(0, 1e6), 100), []),
    totals: V.soft(V.obj({ plays: V.int(0, 1e8), keys: V.int(0, 1e10), words: V.int(0, 1e9), ms: V.num(0, 1e12), days: V.int(0, 1e6), lastDay: V.str(12), bossWins: V.int(0, 1e7), perfect: V.int(0, 1e7) }, ['bossWins', 'perfect']), DEFAULT_PROFILE().totals),
    daily: V.soft(progSchema, DEFAULT_PROFILE().daily), weekly: V.soft(progSchema, DEFAULT_PROFILE().weekly),
    story: V.soft(V.int(0, 100), 0), rpg: V.soft(V.int(1, 999), 1), zukan: V.soft(V.map(ID, V.int(0, 1e7), 200), {}),
    tutorial: V.soft(V.bool(), false), recent: V.soft(V.arr(V.int(0, 1e6), 40), []),
    personal: V.soft(V.map(/^[ぁ-ゖ]{1,2}$/, V.str(6, /^[a-z'\-]{1,6}$/), 80), {}),
    season: V.soft(V.map(/^[A-Za-z0-9_-]{1,24}$/, V.int(0, 1e6), 60), {}),
    placement: V.soft(V.obj({ t: V.num(0, 1e13), kpm: V.num(0, 3000), acc: V.num(0, 100), level: V.int(0, 6) }), () => ({ t: 0, kpm: 0, acc: 0, level: 0 })),
    gear: V.soft(V.obj({ w: V.int(0, 9), s: V.int(0, 9) }), () => ({ w: 0, s: 0 })),
  }, Object.keys(DEFAULT_PROFILE()).filter(k => k !== 'v'));

  /** バージョン間の移行（古い保存データを現在の形式へ） */
  const MIGRATIONS = {
    1: (p) => { p.ghost = {}; p.personal = {}; return p; },            // v1→v2: ゴースト・好み表記を追加
    2: (p) => { p.season = {}; if (p.totals) p.totals.perfect = p.totals.perfect || 0; return p; }, // v2→v3
    3: (p) => { p.placement = { t: 0, kpm: 0, acc: 0, level: 0 }; p.gear = { w: 0, s: 0 }; return p; }, // v3→v4: 実力テスト・RPG装備
  };
  function migrate(p) {
    let v = Number.isInteger(p.v) ? p.v : 1;
    while (v < VERSION) { if (MIGRATIONS[v]) p = MIGRATIONS[v](p); v++; }
    p.v = VERSION;
    return p;
  }
  function sanitizeProfile(raw) {
    if (!Guard.isPlainObj(raw)) return null;
    const p = migrate(Object.assign({}, raw));
    const out = Guard.check(PROFILE_SCHEMA, p);
    if (!out) return null;
    return Object.assign(DEFAULT_PROFILE(), out, { v: VERSION });
  }

  // ---- localStorage（プライベートブラウズ・容量不足に対応） ----
  let lsOk = true;
  const memLS = new Map();
  function lsGet(k) {
    try { return localStorage.getItem(k); } catch (_) { lsOk = false; return memLS.has(k) ? memLS.get(k) : null; }
  }
  function lsSet(k, v) {
    try { localStorage.setItem(k, v); return true; } catch (e) {
      lsOk = false; memLS.set(k, v);
      Errors.report(e, 'localStorage');
      return false;
    }
  }
  const events = new Util.Emitter();
  let status = { persistent: true, recovered: false, reason: '' };

  function loadSettings() {
    const raw = Util.safeParse(lsGet(K.settings) || '');
    const s = raw ? Guard.check(SETTINGS_SCHEMA, raw) : null;
    return Object.assign(DEFAULT_SETTINGS(), s || {});
  }
  function saveSettings(s) { return lsSet(K.settings, JSON.stringify(s)); }

  function loadProfile() {
    const main = lsGet(K.profile);
    if (main === null) return DEFAULT_PROFILE();
    let p = sanitizeProfile(Util.safeParse(main));
    if (p) return p;
    // 破損 → バックアップから復旧
    const bak = sanitizeProfile(Util.safeParse(lsGet(K.backup) || ''));
    status.recovered = true;
    if (bak) { status.reason = 'backup'; return bak; }
    status.reason = 'reset';
    lsSet(K.profile + '.broken', String(main).slice(0, 500000)); // 調査用に退避
    return DEFAULT_PROFILE();
  }

  let saveTimer = 0, lastGood = '';
  function saveProfile(p, immediate) {
    const doSave = () => {
      saveTimer = 0;
      let json = JSON.stringify(p);
      if (json.length > 1_500_000) { p.history = p.history.slice(-150); json = JSON.stringify(p); }
      if (lastGood && lastGood !== json) lsSet(K.backup, lastGood);
      if (!lsSet(K.profile, json)) {
        // 容量不足: 履歴を減らして再試行
        p.history = p.history.slice(-60);
        if (!lsSet(K.profile, JSON.stringify(p))) { status.persistent = false; events.emit('savefail', 'quota'); return false; }
      }
      lastGood = json;
      status.persistent = lsOk;
      return true;
    };
    if (immediate) { clearTimeout(saveTimer); return doSave(); }
    if (!saveTimer) saveTimer = setTimeout(doSave, 400);
    return true;
  }

  // ---- IndexedDB（詳細履歴） ----
  let db = null; const memSessions = [];
  function openDB() {
    return new Promise((resolve) => {
      if (typeof indexedDB === 'undefined') return resolve(null);
      let req;
      try { req = indexedDB.open('keypon', 1); } catch (e) { Errors.report(e, 'idb'); return resolve(null); }
      req.onupgradeneeded = () => { const d = req.result; if (!d.objectStoreNames.contains('sessions')) d.createObjectStore('sessions', { autoIncrement: true }); };
      req.onsuccess = () => { db = req.result; resolve(db); };
      req.onerror = () => { Errors.report(req.error, 'idb'); resolve(null); };
      req.onblocked = () => resolve(null);
    });
  }
  function addSession(s) {
    const clean = Guard.check(sessionSchema, s);
    if (!clean) return Promise.resolve(false);
    if (!db) { memSessions.push(clean); if (memSessions.length > 2000) memSessions.shift(); return Promise.resolve(true); }
    return new Promise((resolve) => {
      try {
        const tx = db.transaction('sessions', 'readwrite');
        tx.objectStore('sessions').add(clean);
        tx.oncomplete = () => resolve(true);
        tx.onerror = () => { Errors.report(tx.error, 'idb add'); memSessions.push(clean); resolve(false); };
      } catch (e) { Errors.report(e, 'idb add'); memSessions.push(clean); resolve(false); }
    });
  }
  function allSessions() {
    if (!db) return Promise.resolve(memSessions.slice());
    return new Promise((resolve) => {
      try {
        const req = db.transaction('sessions', 'readonly').objectStore('sessions').getAll();
        req.onsuccess = () => resolve(req.result.concat(memSessions));
        req.onerror = () => resolve(memSessions.slice());
      } catch (_) { resolve(memSessions.slice()); }
    });
  }
  function clearSessions() {
    memSessions.length = 0;
    if (!db) return Promise.resolve();
    return new Promise((resolve) => { try { const tx = db.transaction('sessions', 'readwrite'); tx.objectStore('sessions').clear(); tx.oncomplete = resolve; tx.onerror = resolve; } catch (_) { resolve(); } });
  }

  // ---- バックアップ（エクスポート／インポート） ----
  function exportJSON(profile, settings) {
    return JSON.stringify({ app: 'keypon-typing', format: 1, exported: new Date().toISOString(), profile, settings }, null, 1);
  }
  /** 厳密な検証つきインポート。成功時 {profile, settings}、失敗時 {error} */
  function importJSON(text) {
    if (typeof text !== 'string' || text.length > 3_000_000) return { error: 'ファイルが大きすぎるか、読めない形式です。' };
    const raw = Util.safeParse(text, 3_000_000);
    if (!Guard.isPlainObj(raw) || raw.app !== 'keypon-typing' || raw.format !== 1) return { error: 'このゲームのバックアップファイルではないようです。' };
    const profile = sanitizeProfile(raw.profile);
    if (!profile) return { error: 'データの中身が正しくありません。' };
    const settings = Object.assign(DEFAULT_SETTINGS(), Guard.check(SETTINGS_SCHEMA, raw.settings) || {});
    return { profile, settings };
  }
  function csvCell(v) {
    let s = String(v ?? '');
    if (/^[=+\-@\t\r]/.test(s)) s = "'" + s; // CSVインジェクション対策
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  function toCSV(rows, cols) {
    return '﻿' + [cols.map(c => csvCell(c[1])).join(',')].concat(rows.map(r => cols.map(c => csvCell(typeof c[0] === 'function' ? c[0](r) : r[c[0]])).join(','))).join('\r\n');
  }

  function resetAll() {
    for (const k of Object.values(K)) { try { localStorage.removeItem(k); } catch (_) { /* プライベートモード */ } memLS.delete(k); }
    lastGood = '';
    return clearSessions();
  }

  // ---- 先生モード設定（端末内のみ。完全な管理権限は保証できない） ----
  const TEACHER_SCHEMA = V.obj({ pinHash: V.str(80, /^[a-f0-9]*$/), lessonMin: V.int(0, 90), forceMute: V.bool(), online: V.bool(), lock: V.bool() });
  const DEFAULT_TEACHER = () => ({ pinHash: '', lessonMin: 0, forceMute: false, online: true, lock: false });
  const loadTeacher = () => Object.assign(DEFAULT_TEACHER(), Guard.check(TEACHER_SCHEMA, Util.safeParse(lsGet(K.teacher) || '') || {}) || {});
  const saveTeacher = (t) => lsSet(K.teacher, JSON.stringify(t));

  async function requestPersist() {
    try { if (navigator.storage && navigator.storage.persist) return await navigator.storage.persist(); } catch (e) { Errors.report(e, 'persist'); }
    return false;
  }

  return {
    VERSION, DEFAULT_PROFILE, DEFAULT_SETTINGS, sanitizeProfile, migrate, loadProfile, saveProfile, loadSettings, saveSettings,
    openDB, addSession, allSessions, exportJSON, importJSON, toCSV, resetAll, loadTeacher, saveTeacher, requestPersist,
    events, get status() { return status; }, get lsOk() { return lsOk; }, SETTINGS_SCHEMA, K,
  };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Store;
