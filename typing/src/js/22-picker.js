/* ==========================================================================
 * Picker — 出題エンジン
 *  連続出題防止 / 最近の問題の優先度低下 / 苦手文字の重点出題 / 復習 / 自動難易度調整
 * ========================================================================== */
const Picker = (() => {
  'use strict';
  const romaCache = new Map();
  const roma = (it) => { let r = romaCache.get(it.i); if (r === undefined) { r = Romaji.romanize(it.r); romaCache.set(it.i, r); } return r; };

  /**
   * opts: { pool, rnd, weak: {kana:{}, keys:{}}, review: Set<i>, recent: number[],
   *         adaptive: bool, level: 初期難易度, levelRange: [min,max], weakFocus: 0..1 }
   */
  function create(opts) {
    const pool = opts.pool.length ? opts.pool : Vocab.query({ grade: 2 });
    const rnd = opts.rnd || Math.random;
    const recent = (opts.recent || []).slice(-40);
    const weak = opts.weak || { kana: {}, keys: {} };
    const review = opts.review || new Set();
    const range = opts.levelRange || [1, 6];
    let level = Util.clamp(opts.level || 2, range[0], range[1]);
    const focus = opts.weakFocus || 0;

    function weakScore(it) {
      // 苦手な文字・キーを「含む」問題を重点的に（平均ではなく合計、上限1）
      let s = 0;
      for (const ch of it.r) s += weak.kana[ch] || 0;
      for (const ch of roma(it)) s += (weak.keys[ch] || 0) * 0.3;
      return Math.min(1, s);
    }

    function next() {
      const last = new Set(recent.slice(-3));
      const recentSet = new Set(recent);
      let total = 0;
      const w = new Float64Array(pool.length);
      for (let k = 0; k < pool.length; k++) {
        const it = pool[k];
        if (last.has(it.i) && pool.length > 4) { w[k] = 0; continue; }
        let x = 1;
        if (recentSet.has(it.i)) x *= pool.length > 60 ? 0.03 : 0.3;
        if (opts.adaptive) x *= Math.exp(-((it.diff - level) ** 2) / 1.2);
        if (focus) x *= 1 + focus * 6 * weakScore(it);
        if (review.has(it.i)) x *= 3;
        w[k] = x; total += x;
      }
      let pickIdx = 0;
      if (total <= 0) pickIdx = Math.floor(rnd() * pool.length);
      else {
        let t = rnd() * total;
        for (let k = 0; k < pool.length; k++) { t -= w[k]; if (t <= 0) { pickIdx = k; break; } }
      }
      const it = pool[pickIdx];
      recent.push(it.i); if (recent.length > 40) recent.shift();
      return it;
    }

    /** 1問の結果から難易度を調整（正確で速い→上げる / ミスが多い→下げる） */
    function feedback(r) {
      if (!opts.adaptive) return;
      const acc = r.keys ? r.correct / (r.correct + r.miss) : 1;
      const kps = r.ms > 0 ? r.correct / (r.ms / 1000) : 0;
      if (acc >= 0.96 && kps >= 1.6) level += 0.25;
      else if (acc >= 0.9) level += 0.08;
      else if (acc < 0.75) level -= 0.4;
      else level -= 0.12;
      level = Util.clamp(level, range[0], range[1]);
    }
    return { next, feedback, get level() { return level; }, recent, size: pool.length };
  }
  return { create, roma };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Picker;
