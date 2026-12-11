// じぶんの もんだい（自作の単語リスト）。端末のセーブに入り、ログイン中はセーブごと同期される。
//
// ほかの機能（先生の課題リンクなど）から使う窓口:
//   getLists()            → [{ id, name, lang, items: [{t,k}] | [{w,m}], at }]
//   getList(id)           → 1 つ（なければ null）
//   validateItems(items, lang) → { items: [...打てるものだけ・整えたもの], errors: [{ i, text, why }] }
//   parseText(text, lang) → 1 行 1 問（「表示,よみ」/「word,meaning」）を items にする
//   exportCode(id) / importCode(code) → 共有用の文字列（'TGW1.' + base64url）
//   listPool(id)          → { lang, name, items: ゲーム用 [{t,k,m?}] }（'row-ka' などはローマ字ひょうの行）
//
// セーブ上の形（小さく）: save.mywords = [{ id, name, lang, at, items: [[表示, よみ]] | [[word, meaning]] }]
import { get, update } from './store.js';
import { engine } from './engine.js';
import { t } from './text.js';
import { rowById, rowItems } from './kanarows.js';

export const MAX_LISTS = 20;
export const MAX_ITEMS = 200;
export const MAX_NAME = 20;
const MAX_T = 30, MAX_K = 40, MAX_M = 30;
// セーブ全体はサーバーで 1MB まで。もんだいは そのうち 140KB まで使える
export const MAX_BYTES = 140 * 1024;

const ASCII = /^[\x20-\x7e]+$/;
const KANJI = /[一-鿿㐀-䶿々〆]/;
const clean = (v, max) => String(v ?? '').normalize('NFKC').replace(/[\u0000-\u001f\u007f]/g, '').trim().slice(0, max);
const cleanJa = (v, max) => String(v ?? '').replace(/[\u0000-\u001f\u007f]/g, '').trim().slice(0, max); // かなは NFKC しない（濁点はエンジンが直す）
const newId = () => 'L' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

function rawLists(s = get()) {
  return Array.isArray(s.mywords) ? s.mywords : [];
}

function fromRaw(x) {
  if (!x || typeof x !== 'object' || typeof x.id !== 'string' || !/^[\w-]{1,24}$/.test(x.id)) return null;
  const lang = x.lang === 'en' ? 'en' : 'ja';
  const arr = Array.isArray(x.items) ? x.items.slice(0, MAX_ITEMS) : [];
  const items = arr.filter(Array.isArray).map(a => lang === 'en' ? { w: String(a[0] ?? ''), m: String(a[1] ?? '') } : { t: String(a[0] ?? ''), k: String(a[1] ?? '') });
  return { id: x.id, name: clean(x.name, MAX_NAME) || t('じぶんの もんだい', '自分の問題'), lang, at: Number(x.at) || 0, items: validateItems(items, lang).items };
}

export function getLists() { return rawLists().map(fromRaw).filter(Boolean).slice(0, MAX_LISTS); }
export function getList(id) { const x = rawLists().find(y => y && y.id === id); return x ? fromRaw(x) : null; }

/** 1 問を ととのえる。だめなら { why } */
export function validateItem(it, lang) {
  if (lang === 'en') {
    const w = clean(it?.w ?? it?.t ?? it?.k, MAX_K + 10).replace(/[’‘]/g, "'").replace(/[“”]/g, '"').replace(/\s+/g, ' ');
    const m = clean(it?.m, MAX_M + 10);
    if (!w) return { why: t('ことばが ないよ', '単語が空です') };
    if (!ASCII.test(w)) return { why: t('えいごの もじ（はんかく）だけで かいてね', '半角の英数字・記号だけにしてください') };
    if (w.length > MAX_K) return { why: t(`${MAX_K}もじ までだよ`, `${MAX_K}文字までです`) };
    if (m.length > MAX_M) return { why: t(`いみは ${MAX_M}もじ までだよ`, `意味は${MAX_M}文字までです`) };
    return { item: { w, m } };
  }
  let disp = cleanJa(it?.t, MAX_T + 10);
  let k = cleanJa(it?.k, MAX_K + 10);
  if (!k && disp) k = disp;
  if (!disp) disp = k;
  if (!k) return { why: t('よみが ないよ', 'よみが空です') };
  if (KANJI.test(k)) return { why: t('よみは ひらがなで かいてね', 'よみはひらがなで書いてください') };
  if (k.length > MAX_K) return { why: t(`よみは ${MAX_K}もじ までだよ`, `よみは${MAX_K}文字までです`) };
  if (disp.length > MAX_T) return { why: t(`ひょうじは ${MAX_T}もじ までだよ`, `表示は${MAX_T}文字までです`) };
  let ok = false;
  try { ok = engine().isTypeable(k); } catch { ok = false; }
  if (!ok) return { why: t('この よみは うてない もじが あるよ', 'タイピングできない文字が入っています') };
  return { item: { t: disp, k } };
}

export function validateItems(items, lang) {
  const out = [], errors = [];
  (Array.isArray(items) ? items : []).forEach((it, i) => {
    const r = validateItem(it, lang);
    if (r.item) out.push(r.item);
    else errors.push({ i, text: lang === 'en' ? String(it?.w ?? '') : String(it?.t || it?.k || ''), why: r.why });
  });
  if (out.length > MAX_ITEMS) errors.push({ i: MAX_ITEMS, text: '', why: t(`${MAX_ITEMS}もん までだよ。のこりは いれなかったよ`, `${MAX_ITEMS}問までです。残りは入れませんでした`) });
  return { items: out.slice(0, MAX_ITEMS), errors };
}

/** 1 行 1 問。区切りは , 、 ， タブ。空行と # ではじまる行は とばす */
export function parseText(text, lang) {
  const lines = String(text || '').split(/\r?\n/);
  const items = [];
  for (const line of lines) {
    const L = line.trim();
    if (!L || L.startsWith('#')) continue;
    const m = /^(.*?)\s*[,，、\t]\s*(.*)$/.exec(L);
    const a = m ? m[1] : L, b = m ? m[2] : '';
    items.push(lang === 'en' ? { w: a, m: b } : { t: a, k: b || a });
  }
  return items;
}

/** items → テキスト（1 行 1 問） */
export function toText(items, lang) {
  return items.map(x => lang === 'en' ? (x.m ? `${x.w},${x.m}` : x.w) : (x.t === x.k ? x.k : `${x.t},${x.k}`)).join('\n');
}

const toRaw = (l) => ({ id: l.id, name: l.name, lang: l.lang, at: l.at, items: l.items.map(x => l.lang === 'en' ? [x.w, x.m] : [x.t, x.k]) });
const bytes = (v) => { try { return new TextEncoder().encode(JSON.stringify(v)).length; } catch { return JSON.stringify(v).length * 3; } };

/**
 * 作る・なおす。{ id?, name, lang, items } → { ok, id, errors, why }
 */
export function saveList({ id, name, lang, items }) {
  lang = lang === 'en' ? 'en' : 'ja';
  const v = validateItems(items, lang);
  if (!v.items.length) return { ok: false, why: t('うてる もんだいが 1つも ないよ', '使える問題が1つもありません'), errors: v.errors };
  const lists = rawLists();
  const exists = id && lists.some(x => x && x.id === id);
  if (!exists && lists.length >= MAX_LISTS) return { ok: false, why: t(`もんだいは ${MAX_LISTS}こ まで つくれるよ`, `問題リストは${MAX_LISTS}個までです`), errors: v.errors };
  const list = { id: exists ? id : newId(), name: clean(name, MAX_NAME) || t('じぶんの もんだい', '自分の問題'), lang, at: Date.now(), items: v.items };
  const next = exists ? lists.map(x => (x && x.id === id ? toRaw(list) : x)) : lists.concat([toRaw(list)]);
  if (bytes(next) > MAX_BYTES) return { ok: false, why: t('もんだいが おおすぎて ほぞん できないよ。すこし へらしてね', '容量の上限をこえています。問題を減らしてください'), errors: v.errors };
  update(s => { s.mywords = next; });
  return { ok: true, id: list.id, errors: v.errors, count: v.items.length };
}

export function deleteList(id) {
  update(s => { s.mywords = rawLists(s).filter(x => !x || x.id !== id); });
}

/* ---------- 共有コード ---------- */
function b64urlEncode(str) {
  const u8 = new TextEncoder().encode(str);
  let bin = '';
  for (let i = 0; i < u8.length; i += 0x8000) bin += String.fromCharCode(...u8.subarray(i, i + 0x8000));
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function b64urlDecode(s) {
  const b = s.replace(/-/g, '+').replace(/_/g, '/');
  const bin = atob(b + '==='.slice((b.length + 3) % 4));
  const u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return new TextDecoder().decode(u8);
}

export function exportCode(id) {
  const l = typeof id === 'object' ? id : getList(id);
  if (!l) return '';
  return 'TGW1.' + b64urlEncode(JSON.stringify({ n: l.name, l: l.lang, i: l.items.map(x => l.lang === 'en' ? [x.w, x.m] : [x.t, x.k]) }));
}

export function exportText(id) {
  const l = typeof id === 'object' ? id : getList(id);
  if (!l) return '';
  return `# ${l.name}（${l.lang === 'en' ? 'えいご' : 'にほんご'}）\n` + toText(l.items, l.lang);
}

/** 共有コード → { name, lang, items, errors }（読めなければ null） */
export function importCode(code) {
  const m = /TGW1\.([A-Za-z0-9_-]{4,400000})/.exec(String(code || '').replace(/\s+/g, ''));
  if (!m) return null;
  try {
    const o = JSON.parse(b64urlDecode(m[1]));
    if (!o || typeof o !== 'object' || !Array.isArray(o.i)) return null;
    const lang = o.l === 'en' ? 'en' : 'ja';
    const items = o.i.slice(0, MAX_ITEMS * 2).filter(Array.isArray).map(a => lang === 'en' ? { w: a[0], m: a[1] } : { t: a[0], k: a[1] });
    const v = validateItems(items, lang);
    return { name: clean(o.n, MAX_NAME), lang, items: v.items, errors: v.errors };
  } catch { return null; }
}

/* ---------- ゲームで使う ---------- */
export function toPlayItems(list) {
  return list.items.map(x => list.lang === 'en' ? { t: x.w, k: x.w, m: x.m || '' } : { t: x.t, k: x.k });
}

/** 'L…'（じぶんの もんだい）か 'row-ka'（ローマ字ひょうの行）→ { lang, name, items } */
export async function listPool(id) {
  id = String(id || '');
  if (id.startsWith('row-')) {
    const r = rowById(id.slice(4));
    if (!r) return null;
    const items = rowItems(r.id);
    return items.length ? { lang: 'ja', name: t(`${r.kana} の れんしゅう`, `「${r.kana}」の練習`), items, row: true } : null;
  }
  const l = getList(id);
  if (!l || !l.items.length) return null;
  return { lang: l.lang, name: l.name, items: toPlayItems(l) };
}
