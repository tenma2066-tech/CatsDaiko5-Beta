/* ==========================================================================
 * Util — 共通ユーティリティ（安全なDOM生成・乱数・タイマー管理・イベント）
 * 方針: innerHTML へ外部由来の文字列を入れない。テキストは必ず textContent。
 * ========================================================================== */
const Util = (() => {
  'use strict';
  const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

  /** 安全な要素生成: el('div', {class:'a', onclick: fn, attrs...}, [children]) */
  const SAFE_ATTR = /^(class|id|role|tabindex|title|type|value|name|for|min|max|step|placeholder|disabled|checked|selected|hidden|lang|draggable|inputmode|autocomplete|autocapitalize|autocorrect|spellcheck|enterkeyhint|maxlength|width|height|href|target|rel|data-[a-z0-9-]+|aria-[a-z-]+)$/;
  function el(tag, props, children) {
    const node = document.createElement(tag);
    if (props) {
      for (const k of Object.keys(props)) {
        const v = props[k];
        if (v === undefined || v === null || v === false) continue;
        if (k === 'text') node.textContent = String(v);
        else if (k === 'class') node.className = String(v);
        else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
        else if (k === 'style' && typeof v === 'object') Object.assign(node.style, v);
        else if (k === 'href') {
          const s = String(v);
          if (/^(https:|#|\.\/|mailto:)/.test(s)) node.setAttribute('href', s);
        } else if (SAFE_ATTR.test(k)) node.setAttribute(k, v === true ? '' : String(v));
      }
    }
    append(node, children);
    return node;
  }
  function append(node, children) {
    if (children === undefined || children === null) return node;
    const list = Array.isArray(children) ? children : [children];
    for (const c of list) {
      if (c === null || c === undefined || c === false) continue;
      if (c instanceof Node) node.appendChild(c);
      else node.appendChild(document.createTextNode(String(c)));
    }
    return node;
  }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); return node; }

  /** SVG 要素生成（アプリ内部で定義した図形のみに使用） */
  const SVGNS = 'http://www.w3.org/2000/svg';
  const SVG_ATTR = /^(viewBox|d|cx|cy|r|rx|ry|x|y|x1|x2|y1|y2|width|height|fill|stroke|stroke-width|stroke-linecap|stroke-linejoin|opacity|transform|points|class|font-size|text-anchor|font-weight|dominant-baseline|fill-opacity|stroke-dasharray|aria-hidden|role|preserveAspectRatio|offset|stop-color|id|gradientTransform|focusable)$/;
  function svg(tag, attrs, children) {
    const n = document.createElementNS(SVGNS, tag);
    if (attrs) for (const k of Object.keys(attrs)) {
      if (k === 'text') n.textContent = String(attrs[k]);
      else if (SVG_ATTR.test(k) && attrs[k] !== undefined && attrs[k] !== null) n.setAttribute(k, String(attrs[k]));
    }
    if (children) for (const c of (Array.isArray(children) ? children : [children])) if (c) n.appendChild(c);
    return n;
  }

  /** 暗号論的乱数 */
  function secureBytes(n) {
    const a = new Uint8Array(n);
    if (typeof crypto !== 'undefined' && crypto.getRandomValues) crypto.getRandomValues(a);
    else throw new Error('secure random unavailable');
    return a;
  }
  const B32 = 'abcdefghjkmnpqrstuvwxyz23456789'; // 紛らわしい文字を除いた31文字
  function secureToken(len) {
    const bytes = secureBytes(len * 2);
    let out = '';
    for (let i = 0; out.length < len && i < bytes.length; i++) {
      const v = bytes[i];
      if (v < 248) out += B32[v % 31]; // 偏りを避けるための棄却
    }
    while (out.length < len) out += B32[secureBytes(1)[0] % 31];
    return out;
  }

  /** 再現可能な乱数（デイリー問題・対戦用） */
  function seeded(seed) {
    let s = (seed >>> 0) || 1;
    return () => {
      s = (s + 0x6D2B79F5) >>> 0;
      let t = s;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function hashStr(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function shuffle(arr, rnd = Math.random) {
    for (let i = arr.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [arr[i], arr[j]] = [arr[j], arr[i]]; }
    return arr;
  }
  const pick = (arr, rnd = Math.random) => arr[Math.floor(rnd() * arr.length)];

  /** __proto__ 等を取り除く JSON パース（Prototype Pollution 対策） */
  function safeParse(text, maxLen = 2_000_000) {
    if (typeof text !== 'string' || text.length > maxLen) return undefined;
    try {
      return JSON.parse(text, (k, v) => (k === '__proto__' || k === 'constructor' || k === 'prototype') ? undefined : v);
    } catch (_) { return undefined; }
  }

  /** 画面ごとに破棄できるタイマー・リスナー管理（メモリリーク防止） */
  class Scope {
    constructor() { this.items = []; this.alive = true; }
    timeout(fn, ms) { const id = setTimeout(() => { if (this.alive) fn(); }, ms); this.items.push(() => clearTimeout(id)); return id; }
    interval(fn, ms) { const id = setInterval(() => { if (this.alive) fn(); }, ms); this.items.push(() => clearInterval(id)); return id; }
    raf(fn) {
      let id = 0, last = 0;
      const loop = (t) => { if (!this.alive) return; const dt = last ? Math.min(100, t - last) : 16; last = t; fn(dt, t); id = requestAnimationFrame(loop); };
      id = requestAnimationFrame(loop);
      this.items.push(() => cancelAnimationFrame(id));
    }
    on(target, type, fn, opts) { target.addEventListener(type, fn, opts); this.items.push(() => target.removeEventListener(type, fn, opts)); }
    add(disposer) { this.items.push(disposer); }
    dispose() { this.alive = false; for (const d of this.items.splice(0)) { try { d(); } catch (e) { Errors.report(e, 'scope'); } } }
  }

  /** 簡易イベントバス */
  class Emitter {
    constructor() { this.map = new Map(); }
    on(t, fn) { if (!this.map.has(t)) this.map.set(t, new Set()); this.map.get(t).add(fn); return () => this.map.get(t).delete(fn); }
    emit(t, d) { const s = this.map.get(t); if (s) for (const fn of [...s]) { try { fn(d); } catch (e) { Errors.report(e, 'emit:' + t); } } }
  }

  const fmtTime = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
  const todayKey = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const weekKey = (d = new Date()) => {
    const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
    const day = t.getUTCDay() || 7; t.setUTCDate(t.getUTCDate() + 4 - day);
    const y0 = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
    return `${t.getUTCFullYear()}-W${String(Math.ceil(((t - y0) / 86400000 + 1) / 7)).padStart(2, '0')}`;
  };
  const prefersReducedMotion = () => typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;

  return { hasOwn, clamp, now, el, append, clear, svg, secureBytes, secureToken, seeded, hashStr, shuffle, pick, safeParse, Scope, Emitter, fmtTime, todayKey, weekKey, prefersReducedMotion };
})();

/* エラー管理: 握りつぶさず記録し、子ども向けの案内を出す */
const Errors = (() => {
  'use strict';
  const log = [];
  let notifier = null;
  function report(err, where) {
    const msg = (err && err.message) ? err.message : String(err);
    log.push({ t: Date.now(), where: String(where || ''), msg: msg.slice(0, 300) });
    if (log.length > 50) log.shift();
    if (typeof console !== 'undefined') console.warn('[keypon]', where, err);
  }
  function friendly(err, where) {
    report(err, where);
    if (notifier) notifier('うまくいかなかったよ。もういちど ためしてね。', 'warn');
  }
  return { report, friendly, log, setNotifier: (fn) => { notifier = fn; } };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = { Util, Errors };
