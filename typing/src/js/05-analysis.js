/* ==========================================================================
 * Analysis — 統計による適応型学習（外部AI不使用）
 *  苦手キー・苦手文字・苦手な組み合わせ・入力間隔・ミス傾向・成長速度 を分析し、
 *  練習メニューを自動生成する。
 * ========================================================================== */
const Analysis = (() => {
  'use strict';
  const MAXK = 400;
  const blank = () => ({ keys: {}, kana: {}, bi: {}, conf: {}, genre: {}, diff: {} });

  /** プレイ中の集計（1プレイ分）。終了時に profile.stats へ統合する */
  class Recorder {
    constructor(meta) {
      this.meta = meta; this.s = blank();
      this.correct = 0; this.miss = 0; this.words = 0; this.lastKeyT = 0; this.prevKey = '';
      this.activeMs = 0; this.started = 0; this.curve = []; this.maxCombo = 0; this.combo = 0;
      this.touch = false; this.intervals = []; this.missWords = [];
    }
    key(expected, typed, ok, t) {
      const k = (ok ? typed : expected) || '';
      if (!/^[a-z0-9\-,.!?'\[\]/~:;() ]$/.test(k)) return;
      const e = this.s.keys[k] || (this.s.keys[k] = [0, 0, 0]);
      if (this.lastKeyT) {
        const dt = t - this.lastKeyT;
        if (dt > 0 && dt < 3000) {
          if (ok) { e[2] += dt; this.intervals.push(dt); if (this.intervals.length > 2000) this.intervals.shift(); }
          if (this.prevKey) {
            const bk = this.prevKey + k;
            const b = this.s.bi[bk] || (this.s.bi[bk] = [0, 0, 0]);
            if (ok) { b[0]++; b[2] += dt; } else b[1]++;
          }
        }
      }
      if (ok) { e[0]++; this.correct++; this.combo++; this.maxCombo = Math.max(this.maxCombo, this.combo); this.prevKey = k; this.lastKeyT = t; }
      else {
        e[1]++; this.miss++; this.combo = 0;
        if (typed && expected && typed !== expected && /^[a-z]$/.test(typed)) {
          const ck = expected + '>' + typed; this.s.conf[ck] = (this.s.conf[ck] || 0) + 1;
        }
      }
    }
    commit(c) {
      const k = c.key.length <= 3 ? c.key : c.key.slice(0, 3);
      const e = this.s.kana[k] || (this.s.kana[k] = [0, 0, 0]);
      e[0]++; if (c.miss) e[1]++; e[2] += Math.min(c.ms || 0, 5000);
    }
    word(item, res) {
      this.words++;
      const gid = item.g[0];
      for (const [store, key] of [[this.s.genre, gid], [this.s.diff, String(item.diff)]]) {
        const e = store[key] || (store[key] = [0, 0, 0]);
        e[0] += res.correct; e[1] += res.miss; e[2] += res.ms;
      }
      if (res.miss >= 2) this.missWords.push(item.i);
    }
    sample(t) { this.curve.push([Math.round(t), this.correct]); if (this.curve.length > 600) this.curve.splice(0, 2); }
    summary(durationMs) {
      const min = Math.max(durationMs, 1) / 60000;
      const total = this.correct + this.miss;
      const sorted = this.intervals.slice().sort((a, b) => a - b);
      return {
        t: Date.now(), mode: this.meta.mode, genre: this.meta.genre || '', ms: Math.round(durationMs),
        correct: this.correct, miss: this.miss, words: this.words,
        acc: total ? Math.round(this.correct / total * 1000) / 10 : 0,
        kpm: Math.round(this.correct / min), wpm: Math.round(this.correct / 5 / min),
        combo: this.maxCombo, input: this.touch ? 'touch' : 'kbd',
        medianMs: sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0,
      };
    }
  }

  /** 累積統計へ統合（容量上限つき） */
  function merge(dst, src) {
    for (const part of ['keys', 'kana', 'bi', 'genre', 'diff']) {
      const d = dst[part] || (dst[part] = {});
      for (const k of Object.keys(src[part])) {
        const a = d[k] || (d[k] = [0, 0, 0]); const b = src[part][k];
        a[0] += b[0]; a[1] += b[1]; a[2] += b[2];
        // 古い傾向に引きずられないよう減衰
        if (a[0] + a[1] > 600) { a[0] = Math.round(a[0] * 0.7); a[1] = Math.round(a[1] * 0.7); a[2] = Math.round(a[2] * 0.7); }
      }
      const keys = Object.keys(d);
      if (keys.length > MAXK) keys.sort((x, y) => (d[x][0] + d[x][1]) - (d[y][0] + d[y][1])).slice(0, keys.length - MAXK).forEach(k => delete d[k]);
    }
    const c = dst.conf || (dst.conf = {});
    for (const k of Object.keys(src.conf)) c[k] = (c[k] || 0) + src.conf[k];
    const ck = Object.keys(c); if (ck.length > 120) ck.sort((x, y) => c[x] - c[y]).slice(0, ck.length - 120).forEach(k => delete c[k]);
    return dst;
  }

  /** ベイズ平滑化したミス率（少数サンプルで過剰反応しない） */
  const missRate = (e) => (e[1] + 0.5) / (e[0] + e[1] + 8);
  function weakList(map, n = 5, minN = 6) {
    return Object.keys(map || {}).filter(k => map[k][0] + map[k][1] >= minN)
      .map(k => ({ k, rate: missRate(map[k]), n: map[k][0] + map[k][1], avg: map[k][0] ? map[k][2] / map[k][0] : 0 }))
      .sort((a, b) => b.rate - a.rate).slice(0, n);
  }
  function slowList(map, n = 5) {
    return Object.keys(map || {}).filter(k => map[k][0] >= 8)
      .map(k => ({ k, avg: map[k][2] / map[k][0] })).sort((a, b) => b.avg - a.avg).slice(0, n);
  }
  /** 出題エンジン用の重み（0〜1） */
  function weights(stats) {
    const out = { kana: {}, keys: {} };
    if (!stats) return out;
    for (const [src, dst] of [[stats.kana, out.kana], [stats.keys, out.keys]]) {
      for (const k of Object.keys(src || {})) {
        const r = missRate(src[k]);
        if (r > 0.08) for (const ch of k) dst[ch] = Math.max(dst[ch] || 0, Math.min(1, (r - 0.08) * 4));
      }
    }
    return out;
  }

  /** 成長の傾き（直近セッションのKPMの回帰） */
  function trend(history, field = 'kpm') {
    const h = history.slice(-12);
    if (h.length < 3) return 0;
    const n = h.length; let sx = 0, sy = 0, sxy = 0, sxx = 0;
    h.forEach((s, i) => { sx += i; sy += s[field]; sxy += i * s[field]; sxx += i * i; });
    return (n * sxy - sx * sy) / Math.max(1, n * sxx - sx * sx);
  }

  /** 分析結果から「きょうのおすすめ」を自動生成 */
  function recommend(profile) {
    const st = profile.stats || blank();
    const hist = profile.history || [];
    const recent = hist.slice(-5);
    const acc = recent.length ? recent.reduce((a, s) => a + s.acc, 0) / recent.length : 0;
    const kpm = recent.length ? recent.reduce((a, s) => a + s.kpm, 0) / recent.length : 0;
    const wk = weakList(st.keys, 3);
    const wkana = weakList(st.kana, 3, 4);
    const menu = [];
    if (!hist.length) {
      menu.push({ mode: 'intro', title: 'ローマ字にゅうもん', why: 'はじめての人は ここから！', opts: {} });
      menu.push({ mode: 'touch', title: 'ホームポジション', why: 'ゆびの おく ばしょを おぼえよう', opts: {} });
      menu.push({ mode: 'check', title: 'じつりょく テスト', why: 'なれている人は ここで レベルを はかろう', opts: {} });
      return { acc, kpm, menu, weakKeys: wk, weakKana: wkana, trend: 0, level: 1 };
    }
    if (acc && acc < 88) menu.push({ mode: 'accuracy', title: 'せいかく チャレンジ', why: `せいかくりつ ${Math.round(acc)}%。ゆっくり ていねいに うつと ぐんぐん のびるよ`, opts: { genre: 'auto' } });
    if (!(profile.placement && profile.placement.t) && hist.length < 6) menu.unshift({ mode: 'check', title: 'じつりょく テスト', why: '60びょうで キミに ぴったりの むずかしさが わかるよ', opts: {} });
    if (wk.length && wk[0].rate > 0.14) menu.push({ mode: 'drill', title: `ゆびドリル「${wk.slice(0, 3).map(x => x.k.toUpperCase()).join(' ')}」`, why: 'にがてな キーを ゆびの うごきから なおそう', opts: {} });
    if (wk.length && wk[0].rate > 0.12) menu.push({ mode: 'weak', title: `にがてキー「${wk.map(x => x.k.toUpperCase()).join(' ')}」`, why: 'まちがえやすい キーを ねらって れんしゅう', opts: {} });
    if (wkana.length && wkana[0].rate > 0.15) menu.push({ mode: 'weak', title: `にがてな もじ「${wkana.map(x => x.k).join(' ')}」`, why: 'よく まちがえる もじが 多く 出るよ', opts: {} });
    if (acc >= 95 && kpm >= 60) menu.push({ mode: 'speed', title: 'スピード チャレンジ', why: 'せいかくさは バッチリ！ つぎは はやさに ちょうせん', opts: {} });
    if (kpm < 40) menu.push({ mode: 'intro', title: 'ローマ字 ふくしゅう', why: 'もじと キーの つながりを しっかり', opts: {} });
    menu.push({ mode: 'rpg', title: 'タイピングRPG', why: 'たのしく つづけるのが いちばんの れんしゅう', opts: {} });
    // 目安の学年レベル（KPM と正確率から）
    const level = kpm >= 200 && acc >= 95 ? 6 : kpm >= 150 ? 5 : kpm >= 110 ? 4 : kpm >= 75 ? 3 : kpm >= 40 ? 2 : 1;
    return { acc, kpm, menu: menu.slice(0, 4), weakKeys: wk, weakKana: wkana, trend: trend(hist), level, slowKeys: slowList(st.keys, 3), slowBi: slowList(st.bi, 3) };
  }

  /** 週ごとの上達レポート（今週と先週の比較） */
  function weekly(history, now = Date.now()) {
    const W = 7 * 86400000;
    const cur = history.filter(h => h.t > now - W), prev = history.filter(h => h.t <= now - W && h.t > now - 2 * W);
    const sum = (a) => ({ n: a.length, min: Math.round(a.reduce((x, h) => x + h.ms, 0) / 60000), keys: a.reduce((x, h) => x + h.correct, 0),
      kpm: a.length ? Math.round(a.reduce((x, h) => x + h.kpm, 0) / a.length) : 0, acc: a.length ? Math.round(a.reduce((x, h) => x + h.acc, 0) / a.length * 10) / 10 : 0,
      days: new Set(a.map(h => new Date(h.t).toDateString())).size });
    const c = sum(cur), p = sum(prev);
    const notes = [];
    if (!c.n) notes.push('こんしゅうは まだ あそんでいないよ。むりせず たのしもう！');
    else {
      if (p.n && c.kpm > p.kpm) notes.push(`はやさが せんしゅうより ${c.kpm - p.kpm} あがったよ！`);
      if (p.n && c.acc > p.acc + 0.5) notes.push(`せいかくりつが ${(c.acc - p.acc).toFixed(1)}ポイント あがったよ！`);
      if (c.days >= 3) notes.push(`${c.days}日 れんしゅうしたね。コツコツが いちばん！`);
      if (c.acc && c.acc < 90) notes.push('つぎは ゆっくり ていねいに うつのを めあてに しよう。');
      if (!notes.length) notes.push('いい ちょうしだね。この ペースで つづけよう！');
    }
    return { cur: c, prev: p, notes };
  }

  /** 推定スキルから出題難易度の初期値 */
  function startLevel(profile) {
    const h = (profile.history || []).slice(-5);
    if (!h.length) return 1.5;
    const kpm = h.reduce((a, s) => a + s.kpm, 0) / h.length;
    return Util.clamp(1 + kpm / 60, 1, 5.5);
  }

  /** 異常に速い入力の検出（オンライン・記録の妥当性確認） */
  function suspicious(summary) {
    if (summary.kpm > 900) return 'speed';
    if (summary.medianMs && summary.medianMs < 35 && summary.correct > 30) return 'interval';
    return '';
  }

  return { Recorder, merge, weakList, slowList, weights, recommend, weekly, startLevel, trend, suspicious, blank, missRate };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Analysis;
