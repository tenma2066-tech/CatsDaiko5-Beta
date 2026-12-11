// 学年に合わせた出題の用意。データ（js/data/*.js）は必要になったときに読む。
import { shuffle } from './dom.js';
import { engine } from './engine.js';

const cache = new Map();

async function data(name) {
  if (cache.has(name)) return cache.get(name);
  let arr = [];
  try {
    arr = (await import(`../data/${name}.js`)).default;
  } catch (e) {
    console.warn('data load failed', name, e?.message);
  }
  if (!Array.isArray(arr)) arr = [];
  if (name.startsWith('ja-') && engine().isTypeable) arr = arr.filter(x => x && typeof x.k === 'string' && engine().isTypeable(x.k));
  cache.set(name, arr);
  return arr;
}

const clampG = (g) => Math.max(1, Math.min(7, Number(g) || 1));

const jaItem = (x, g) => ({ t: String(x.t || x.k), k: String(x.k), c: x.c || '', d: Number(x.d) || 1, g: x.g || g });
const enItem = (x) => ({ t: String(x.w), k: String(x.w), m: x.m || '', c: x.c || '', d: Number(x.d) || 1, g: x.g || 0 });

/** 日本語の単語：その学年 6 割＋下の学年 4 割 */
export async function jaWords(grade) {
  const g = clampG(grade);
  const cur = (await data('ja-g' + g)).map(x => jaItem(x, g));
  const lowers = [];
  for (let i = Math.max(1, g - 2); i < g; i++) lowers.push(...(await data('ja-g' + i)).map(x => jaItem(x, i)));
  if (!lowers.length) return cur;
  const nLow = Math.round(cur.length * 0.66);
  return cur.concat(shuffle(lowers).slice(0, nLow));
}

export async function jaSentences(grade) {
  const g = clampG(grade);
  const all = (await data('ja-sentences')).map(x => jaItem(x, x.g));
  const fit = all.filter(x => (x.g || 1) <= g && (x.g || 1) >= g - 2);
  return fit.length >= 5 ? fit : all.filter(x => (x.g || 1) <= g);
}

export async function enWords(grade) {
  const g = clampG(grade);
  const e = (await data('en-words-e')).map(enItem);
  if (g <= 6) {
    const maxD = g <= 2 ? 1 : g <= 4 ? 2 : 5;
    const f = e.filter(x => x.d <= maxD);
    return f.length >= 20 ? f : e;
  }
  const j = (await data('en-words-j')).map(enItem);
  return j.concat(shuffle(e.slice()).slice(0, Math.round(j.length * 0.3)));
}

export async function enSentences(grade) {
  const g = clampG(grade);
  const all = (await data('en-sentences')).map(enItem);
  const f = all.filter(x => !x.g || x.g <= Math.max(5, g));
  return f.length ? f : all;
}

export async function enLetters(grade) {
  let arr = [];
  try { arr = (await import('../data/en-letters.js')).default; } catch { /* 生成する */ }
  if (Array.isArray(arr) && arr.length) {
    const g = clampG(grade);
    const items = arr.map(x => typeof x === 'string' ? { t: x, k: x, d: 1, c: '' } : enItem(x));
    // 低学年は小文字と数字だけ
    return g <= 3 ? items.filter(x => x.c !== 'upper') : items;
  }
  const g = clampG(grade);
  const home = 'asdfghjkl', top = 'qwertyuiop', bot = 'zxcvbnm';
  const sets = g <= 2 ? [home, home + top] : [home + top + bot];
  const out = [];
  for (const s of sets) for (let i = 0; i < 40; i++) {
    const n = g <= 2 ? 1 : 2 + (i % 3);
    let w = ''; for (let j = 0; j < n; j++) w += s[Math.floor(Math.random() * s.length)];
    out.push({ t: w.toUpperCase(), k: w, d: 1 });
  }
  return out;
}

export async function lessons() {
  const arr = await data('drills');
  return arr.filter(x => x && x.id && Array.isArray(x.items));
}

/** 内容の種類ごとに出題プールを返す */
export async function pool({ lang, grade, kind }) {
  if (lang === 'en') {
    if (kind === 'letters') return enLetters(grade);
    if (kind === 'sentences') return enSentences(grade);
    return enWords(grade);
  }
  if (kind === 'sentences') return jaSentences(grade);
  return jaWords(grade);
}

/** 学年ごとの既定の種類 */
export function defaultKind(lang, grade) {
  if (lang === 'en') return grade <= 3 ? 'letters' : 'words';
  return 'words';
}

export const KINDS = {
  ja: [{ id: 'words', kana: 'ことば', normal: '単語' }, { id: 'sentences', kana: 'ぶんしょう', normal: '文章' }],
  en: [{ id: 'letters', kana: 'もじ', normal: '文字' }, { id: 'words', kana: 'たんご', normal: '単語' }, { id: 'sentences', kana: 'ぶん', normal: '文' }],
};

/**
 * プールから n 個えらぶ。maxLen はよみの長さの上限（ハンデ・低学年）。
 * 同じ語が続かないようにシャッフルして並べる。
 */
export function pick(items, n, { maxLen = 0, rnd = Math.random, preferShort = false } = {}) {
  let list = items.slice();
  if (maxLen) { const f = list.filter(x => [...x.k].length <= maxLen); if (f.length >= Math.min(n, 8)) list = f; }
  if (preferShort) list.sort((a, b) => a.k.length - b.k.length), list = list.slice(0, Math.max(n * 3, Math.ceil(list.length * 0.6)));
  shuffle(list, rnd);
  const out = [];
  while (out.length < n && list.length) out.push(...list.slice(0, n - out.length));
  return out;
}

/** 学年ごとの単語の長さの目安（ハンデ・低学年用） */
export function maxLenForGrade(g) {
  return g <= 1 ? 4 : g <= 2 ? 5 : g <= 3 ? 6 : g <= 4 ? 7 : g <= 6 ? 9 : 0;
}
