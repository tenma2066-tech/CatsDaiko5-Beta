// 打鍵の受け取りと集計（画面に依存しない芯）。
import { matcherFor } from './engine.js';

/** IME（日本語入力）がオンのときのキーか */
export function isImeKey(e) {
  return e.isComposing || e.key === 'Process' || e.keyCode === 229;
}

/** ゲームで使う印字キーか（修飾キー・リピートは無視） */
export function printable(e) {
  if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return null;
  if (typeof e.key !== 'string' || [...e.key].length !== 1) return null;
  return e.key;
}

export class Session {
  /**
   * @param {object} o
   * @param {'ja'|'en'} o.lang
   * @param {() => object|null} o.next 次の出題（{t,k,m?}）。null で終わり
   */
  constructor({ lang, next, onKey, onWord, onChange, onIme, onEnd }) {
    Object.assign(this, { lang, nextItem: next, onKey, onWord, onChange, onIme, onEnd });
    this.keys = 0; this.miss = 0; this.chars = 0; this.words = 0;
    this.combo = 0; this.maxCombo = 0;
    this.missMap = {};      // key → 回数（その場で打つべきだったキー）
    this.keyStat = {};      // key → { n, miss, lat }
    this.startAt = 0; this.pausedMs = 0; this.pauseAt = 0; this.lastKeyAt = 0;
    this.ended = false; this.paused = false;
    this.item = null; this.m = null;
    this.load(true);
  }

  /** 次の出題を読む（init=true はコンストラクタから：コールバックを呼ばない） */
  load(init = false) {
    this.item = this.nextItem();
    if (!this.item) { this.m = null; if (!init) this.end(); return; }
    this.m = matcherFor(this.item, this.lang);
    if (!init) this.onChange?.(this);
  }

  /** 開始時刻を決める（カウントダウン後など）。未呼び出しなら最初のキーで始まる */
  start(at = performance.now()) { if (!this.startAt) { this.startAt = at; this.lastKeyAt = at; } }

  elapsed(now = performance.now()) {
    if (!this.startAt) return 0;
    const p = this.paused ? now - this.pauseAt : 0;
    return Math.max(0, now - this.startAt - this.pausedMs - p);
  }

  pause() { if (this.paused || this.ended) return; this.paused = true; this.pauseAt = performance.now(); }
  resume() {
    if (!this.paused) return;
    const d = performance.now() - this.pauseAt;
    this.pausedMs += d; this.lastKeyAt += d; this.paused = false;
  }

  /** keydown を渡す。処理したら true */
  handle(e) {
    if (this.ended || this.paused || !this.m) return false;
    if (isImeKey(e)) { this.onIme?.(); return true; }
    const ch = printable(e);
    if (!ch) return false;
    if (ch === ' ' && this.m.nextKeys[0] !== ' ') return true; // 余計なスペースは無視（スクロール防止）
    return this.type(ch);
  }

  /** 1 文字打つ（CPU やテストからも使える） */
  type(ch) {
    if (this.ended || this.paused || !this.m) return false;
    const now = performance.now();
    this.start(now);
    const expect = (this.m.nextKeys[0] || '').toLowerCase();
    const before = this.m.units.filter(u => u.state === 'done').length;
    const r = this.m.input(ch);
    if (r.ignored) return false;
    const ks = this.keyStat[expect] || (this.keyStat[expect] = { n: 0, miss: 0, lat: 0 });
    if (r.ok) {
      this.keys++; this.combo++; this.maxCombo = Math.max(this.maxCombo, this.combo);
      ks.n++; ks.lat += Math.min(3000, now - this.lastKeyAt);
      const after = this.m.done ? this.m.units.length : this.m.units.filter(u => u.state === 'done').length;
      this.chars += Math.max(0, after - before);
    } else {
      this.miss++; this.combo = 0;
      if (expect) { ks.miss++; this.missMap[expect] = (this.missMap[expect] || 0) + 1; }
    }
    this.lastKeyAt = now;
    this.onKey?.(r.ok, ch, this);
    if (r.ok && this.m.done) {
      this.words++;
      const it = this.item;
      this.onWord?.(it, this);
      if (!this.ended) this.load();
    } else {
      this.onChange?.(this);
    }
    return true;
  }

  /** 今の問題を飛ばす（おちもの等で使う） */
  skip() { if (!this.ended) this.load(); }

  end() {
    if (this.ended) return;
    this.ended = true;
    this.endMs = this.elapsed();
    this.onEnd?.(this);
  }

  result() {
    const ms = this.endMs ?? this.elapsed();
    const total = this.keys + this.miss;
    const acc = total ? this.keys / total : 1;
    const cpm = ms > 0 ? this.keys / (ms / 60000) : 0;
    return {
      lang: this.lang, keys: this.keys, miss: this.miss, chars: this.chars, words: this.words, ms,
      acc, cpm, score: Math.round(this.chars * acc * acc), maxCombo: this.maxCombo,
      missMap: { ...this.missMap }, keyStat: JSON.parse(JSON.stringify(this.keyStat)),
    };
  }
}
