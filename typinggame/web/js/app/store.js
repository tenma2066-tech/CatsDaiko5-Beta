// 端末のセーブ（localStorage）。使えない環境（プライベート・ブロック）でもメモリで動く。
const KEY = 'tg.save.v1';
const MAX_KEYSTAT = 80;

export function defaultSave() {
  return {
    v: 1,
    updatedAt: 0,
    profile: { name: '', grade: 0, lang: 'ja', avatar: 0 },
    settings: {
      theme: 'auto',      // auto | pop | std | sty
      scheme: 'auto',     // auto | light | dark
      fontSize: 'm',      // s | m | l | xl
      contrast: false,
      glassLite: false,   // かるい ひょうじ（ガラスの 屈折・ぼかしを へらす）
      motion: true,
      sound: true,
      volume: 0.7,
      guide: true,        // ゆびガイド・キーボード表示
      romaji: true,       // ローマ字ガイド
      style: 'hepburn',   // hepburn | kunrei
    },
    stats: {
      plays: 0, keys: 0, miss: 0, ms: 0, maxCombo: 0,
      best: {},           // `${mode}:${lang}` → { score, cpm, acc, at }
      keyStat: {},        // key → { n, miss, lat }（lat はミリ秒の合計、正打鍵のみ）
      modes: {},          // mode → 回数
      lessons: {},        // lessonId → ほし 1..3
      battle: { plays: 0, wins: 0 },
    },
    stamps: [],           // 'YYYY-MM-DD'
    badges: {},           // id → 取った時刻
  };
}

let mem = null;
const subs = new Set();

function merge(base, over) {
  if (!over || typeof over !== 'object' || Array.isArray(over)) return base;
  for (const [k, v] of Object.entries(over)) {
    if (k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
    if (v && typeof v === 'object' && !Array.isArray(v) && base[k] && typeof base[k] === 'object' && !Array.isArray(base[k])) merge(base[k], v);
    else base[k] = v;
  }
  return base;
}

/** 形を整えて読み込む（サーバーから来たものにも使う） */
export function normalize(obj) {
  const s = merge(defaultSave(), obj);
  s.profile.grade = Math.max(0, Math.min(7, Number(s.profile.grade) | 0));
  if (!['ja', 'en'].includes(s.profile.lang)) s.profile.lang = 'ja';
  s.profile.name = String(s.profile.name || '').slice(0, 12);
  if (!Array.isArray(s.stamps)) s.stamps = [];
  s.stamps = s.stamps.filter(x => typeof x === 'string').slice(-400);
  return s;
}

export function load() {
  if (mem) return mem;
  let raw = null;
  try { raw = localStorage.getItem(KEY); } catch { /* 使えない */ }
  try { mem = normalize(raw ? JSON.parse(raw) : null); } catch { mem = defaultSave(); }
  return mem;
}

export function get() { return load(); }

/** 変更して保存。fn(save) の中で書き換える */
export function update(fn, { touch = true } = {}) {
  const s = load();
  fn(s);
  if (touch) s.updatedAt = Date.now();
  persist();
  subs.forEach(f => { try { f(s); } catch (e) { console.error(e); } });
  return s;
}

export function replace(obj) {
  mem = normalize(obj);
  persist();
  subs.forEach(f => { try { f(mem); } catch (e) { console.error(e); } });
}

function persist() {
  try {
    // keyStat が大きくなりすぎないように
    const ks = mem.stats.keyStat;
    const keys = Object.keys(ks);
    if (keys.length > MAX_KEYSTAT) keys.slice(MAX_KEYSTAT).forEach(k => delete ks[k]);
    localStorage.setItem(KEY, JSON.stringify(mem));
  } catch { /* 容量・禁止。メモリのまま続ける */ }
}

export function subscribe(fn) { subs.add(fn); return () => subs.delete(fn); }

export function resetAll() {
  try { localStorage.removeItem(KEY); } catch { /* noop */ }
  mem = defaultSave();
  subs.forEach(f => f(mem));
}

/* 小さな汎用キー（セーブとは別。同期しない） */
export function getLocal(k, def = null) { try { const v = localStorage.getItem('tg.' + k); return v == null ? def : JSON.parse(v); } catch { return def; } }
export function setLocal(k, v) { try { localStorage.setItem('tg.' + k, JSON.stringify(v)); } catch { /* noop */ } }
