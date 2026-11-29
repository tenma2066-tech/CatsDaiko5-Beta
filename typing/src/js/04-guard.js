/* ==========================================================================
 * Guard — 外部入力の厳密な検証（保存データ・インポート・URL・P2Pメッセージ）
 *  スキーマに無いキーは捨て、型・範囲・長さ・パターンを全て確認する。
 * ========================================================================== */
const Guard = (() => {
  'use strict';
  // 別レルム（iframe 等）の素のオブジェクトも正しく判定する。クラスのインスタンスや配列は拒否
  const isPlainObj = (v) => {
    if (v === null || typeof v !== 'object' || Array.isArray(v)) return false;
    if (Object.prototype.toString.call(v) !== '[object Object]') return false;
    const pr = Object.getPrototypeOf(v);
    return pr === null || Object.getPrototypeOf(pr) === null;
  };
  const BAD_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

  // 各バリデータは (値) => [ok, 正規化後の値]
  const V = {
    int: (min, max) => (v) => (Number.isInteger(v) && v >= min && v <= max) ? [true, v] : [false],
    num: (min, max) => (v) => (typeof v === 'number' && Number.isFinite(v) && v >= min && v <= max) ? [true, v] : [false],
    bool: () => (v) => typeof v === 'boolean' ? [true, v] : [false],
    str: (maxLen, re) => (v) => (typeof v === 'string' && v.length <= maxLen && (!re || re.test(v))) ? [true, v] : [false],
    oneOf: (list) => (v) => list.includes(v) ? [true, v] : [false],
    arr: (item, maxLen) => (v) => {
      if (!Array.isArray(v) || v.length > maxLen) return [false];
      const out = [];
      for (const x of v) { const [ok, y] = item(x); if (!ok) return [false]; out.push(y); }
      return [true, out];
    },
    /** 辞書型: キーはパターン一致、値は item */
    map: (keyRe, item, maxKeys) => (v) => {
      if (!isPlainObj(v)) return [false];
      const keys = Object.keys(v);
      if (keys.length > maxKeys) return [false];
      const out = Object.create(null);
      for (const k of keys) {
        if (BAD_KEYS.has(k) || !keyRe.test(k)) continue; // 不正キーは捨てる
        const [ok, y] = item(v[k]);
        if (ok) out[k] = y;
      }
      return [true, out];
    },
    /** 固定スキーマ。opt に含まれるキーは省略可 */
    obj: (shape, opt = []) => (v) => {
      if (!isPlainObj(v)) return [false];
      const out = {};
      for (const k of Object.keys(shape)) {
        if (!Object.prototype.hasOwnProperty.call(v, k)) { if (opt.includes(k)) continue; return [false]; }
        const [ok, y] = shape[k](v[k]);
        if (!ok) { if (opt.includes(k)) continue; return [false]; }
        out[k] = y;
      }
      return [true, out];
    },
    /** 失敗時は既定値に置き換える（保存データの部分的な破損から回復するため） */
    soft: (inner, fallback) => (v) => { const [ok, y] = inner(v); return ok ? [true, y] : [true, typeof fallback === 'function' ? fallback() : fallback]; },
    any: () => (v) => [true, v],
  };

  function check(schema, value) { const [ok, out] = schema(value); return ok ? out : null; }

  /** トークンバケット方式の頻度制限 */
  class RateLimiter {
    constructor(perSec, burst) { this.rate = perSec; this.cap = burst; this.tokens = burst; this.t = Util.now(); }
    take(n = 1) {
      const t = Util.now();
      this.tokens = Math.min(this.cap, this.tokens + (t - this.t) / 1000 * this.rate);
      this.t = t;
      if (this.tokens < n) return false;
      this.tokens -= n; return true;
    }
  }

  /** URLのハッシュ部分（#key=value&...）を許可リストで解析 */
  function parseHash(hash, allow) {
    const out = Object.create(null);
    const h = String(hash || '').replace(/^#/, '');
    if (h.length > 600) return out;
    for (const part of h.split('&')) {
      const i = part.indexOf('=');
      if (i <= 0) continue;
      const k = part.slice(0, i);
      let v;
      try { v = decodeURIComponent(part.slice(i + 1)); } catch (_) { continue; }
      if (Object.prototype.hasOwnProperty.call(allow, k) && allow[k].test(v)) out[k] = v;
    }
    return out;
  }

  /** 表示前に、ユーザー由来の短い文字列を許可文字だけに制限する */
  function cleanLabel(s, max = 16) {
    return String(s || '').replace(/[^\p{L}\p{N}ー・ 　]/gu, '').slice(0, max);
  }

  return { V, check, RateLimiter, parseHash, cleanLabel, isPlainObj };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Guard;
