// 小さな DOM ヘルパー。innerHTML に利用者の文字列を入れないこと（h() の子は textContent になる）。

/**
 * h('div.card#id', { onclick, 'aria-label': '…', dataset: {…} }, ...children)
 * 子は文字列（テキストとして入る）・Node・配列・null/false（無視）。
 */
export function h(sel, attrs, ...kids) {
  if (attrs == null || typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs)) {
    if (attrs != null && attrs !== false) kids.unshift(attrs);
    attrs = {};
  }
  const m = /^([a-z0-9-]+)?((?:[.#][\w-]+)*)$/i.exec(sel) || [];
  const el = document.createElement(m[1] || 'div');
  (m[2] || '').replace(/([.#])([\w-]+)/g, (_, p, v) => {
    if (p === '.') el.classList.add(v); else el.id = v;
    return '';
  });
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'class') el.className += ' ' + v;
    else if (k === 'html') el.innerHTML = v; // 自前の固定 SVG/マークアップ専用
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, String(v));
  }
  append(el, kids);
  return el;
}

export function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false || k === true) continue;
    el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

/** 自前の固定 SVG 文字列から要素を作る（利用者の文字列は入れない） */
export function svg(markup) {
  const t = document.createElement('template');
  t.innerHTML = markup.trim();
  return t.content.firstElementChild;
}

export const reducedMotion = () => {
  try { return matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.motion === 'off'; }
  catch { return false; }
};

export const sleep = (ms) => new Promise(r => setTimeout(r, ms));

/** ふりがな付きの表示（例: ruby('学校','がっこう')） */
export function ruby(base, rt) {
  if (!rt || base === rt) return document.createTextNode(base);
  return h('ruby', base, h('rp', '('), h('rt', rt), h('rp', ')'));
}

export function fmtInt(n) { return Math.round(n || 0).toLocaleString('ja-JP'); }
export function fmtPct(x) { return (Math.round((x || 0) * 1000) / 10).toFixed(1) + '%'; }
export function fmtTime(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function shuffle(a, rnd = Math.random) {
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

/** 種付き乱数（対戦で同じ並びを作る） */
export function seeded(seed) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s >>>= 0; s ^= s >> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
}

export function todayKey(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** 中身を入れかえる（null・false は無視） */
export function put(el, ...kids) { clear(el); return append(el, kids); }
