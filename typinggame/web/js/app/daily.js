// 毎日のおだい：日本時間の日付ごとに、みんな同じことばのセット（ことば・学年帯ごと）。
// データ（js/data/*.js）から「日付＋ことば＋学年帯」を種にした並べかえで決める（サーバーは日付だけ確かめる）。
import { seeded, shuffle } from './dom.js';
import { engine } from './engine.js';
import { getLocal, setLocal } from './store.js';
import { t } from './text.js';

export const DAILY_TRIES = 3;

/** 日本時間の今日 'YYYY-MM-DD'（端末の時間帯に関係なく） */
export function jstToday(now = Date.now()) { return new Date(now + 9 * 3600000).toISOString().slice(0, 10); }

/** 学年 → 学年帯 1..4（サーバーと同じ） */
export const gradeBand = (g) => (g <= 2 ? 1 : g <= 4 ? 2 : g <= 6 ? 3 : 4);
export const BANDS = {
  1: { kana: 'しょう1・2', normal: '小1・2', grades: [1, 2], n: 10, maxLen: 5 },
  2: { kana: 'しょう3・4', normal: '小3・4', grades: [3, 4], n: 12, maxLen: 7 },
  3: { kana: '小5・6', normal: '小5・6', grades: [5, 6], n: 15, maxLen: 9 },
  4: { kana: '中学〜', normal: '中学〜', grades: [7], n: 15, maxLen: 12 },
};
export const bandLabel = (b) => t(BANDS[b].kana, BANDS[b].normal);

/** 文字列 → 32bit（FNV-1a） */
export function hash32(s) {
  let h = 0x811c9dc5;
  for (const ch of String(s)) { h ^= ch.codePointAt(0); h = Math.imul(h, 0x01000193) >>> 0; }
  return h >>> 0;
}

async function load(name) {
  try { const arr = (await import(`../data/${name}.js`)).default; return Array.isArray(arr) ? arr : []; } catch { return []; }
}

/** その日のことば（同じ日付・ことば・学年帯なら、だれでも同じ並び） */
export async function dailyItems({ date = jstToday(), lang, band }) {
  const B = BANDS[band] || BANDS[1];
  let src = [];
  if (lang === 'en') {
    const maxD = band === 1 ? 1 : band === 2 ? 2 : 5;
    const raw = band === 4 ? await load('en-words-j') : (await load('en-words-e')).filter(x => (Number(x.d) || 1) <= maxD);
    src = raw.filter(x => x && typeof x.w === 'string' && /^[\x20-\x7e]+$/.test(x.w)).map(x => ({ t: x.w, k: x.w, ...(x.m ? { m: String(x.m) } : {}) }));
  } else {
    const ok = engine().isTypeable;
    for (const g of B.grades) {
      for (const x of await load('ja-g' + g)) {
        if (!x || typeof x.k !== 'string' || (ok && !ok(x.k))) continue;
        // 帯の下の学年がまだ習っていない漢字は出さない（上の学年のことばは よみで出す）
        src.push({ t: g > B.grades[0] ? x.k : String(x.t || x.k), k: x.k });
      }
    }
  }
  // 長さの上限（足りなければ ゆるめる）・同じ読みは 1 つに
  const seen = new Set();
  src = src.filter(x => { if (seen.has(x.k)) return false; seen.add(x.k); return true; });
  const short = src.filter(x => [...x.k].length <= B.maxLen);
  const list = short.length >= B.n * 2 ? short : src;
  return shuffle(list.slice(), seeded(hash32(`${date}|${lang}|${band}`))).slice(0, B.n);
}

/** おだいのスコア（サーバーと同じ）: 1分あたりの文字 × 正確さ² */
export function dailyScore({ chars, keys, miss, ms }) {
  const acc = keys + miss ? keys / (keys + miss) : 0;
  return ms > 0 ? Math.round((chars * 60000 / ms) * acc * acc) : 0;
}

/* ---- この端末での きょうの記録（ログインしていなくても数える） ---- */
export function localStatus(lang, date = jstToday()) {
  const all = getLocal('daily', {}) || {};
  const x = all.date === date && all[lang] ? all[lang] : { tries: 0, best: 0 };
  return { tries: Number(x.tries) || 0, best: Number(x.best) || 0, left: Math.max(0, DAILY_TRIES - (Number(x.tries) || 0)) };
}
export function noteLocal(lang, score, date = jstToday(), serverTries = null) {
  const all = getLocal('daily', {}) || {};
  const cur = all.date === date ? all : { date };
  const x = cur[lang] || { tries: 0, best: 0 };
  x.tries = Math.min(DAILY_TRIES, Math.max(serverTries || 0, x.tries + 1));   // この端末で遊んだ回数と サーバーの回数の 多いほう
  x.best = Math.max(x.best || 0, score || 0);
  cur[lang] = x;
  setLocal('daily', cur);
  return x;
}
