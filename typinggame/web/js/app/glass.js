// ガラスの効果の 出し方：全部入り（full）か、軽い版（lite）かを 決める。表面を すべる 光も ここ。
//  - html[data-glass="full"]：屈折・カードの ぼかし・ポインターに ついてくる 光
//  - html[data-glass="lite"]：ぼかしは バーと ダイアログだけ。遅い 端末・「かるい ひょうじ」・うごきを へらす とき
// CSS の 取り決め：光らせたい 要素に --sheen: 1 を 付ける。ここが その要素に --mx / --my（%）を 入れる。
import { get, getLocal, setLocal } from './store.js';

const SLOW_KEY = 'glass.slow';
const SLOW_DAYS = 30;
const mqT = (() => { try { return matchMedia('(prefers-reduced-transparency: reduce)'); } catch { return null; } })();
const mqM = (() => { try { return matchMedia('(prefers-reduced-motion: reduce)'); } catch { return null; } })();

function knownSlow() {
  const at = Number(getLocal(SLOW_KEY, 0)) || 0;
  return at > 0 && Date.now() - at < SLOW_DAYS * 864e5;
}
function weakDevice() {
  const mem = navigator.deviceMemory, cpu = navigator.hardwareConcurrency;
  return (typeof mem === 'number' && mem <= 2) || (typeof cpu === 'number' && cpu <= 2);
}

/** いまの 設定と 端末で full / lite の どちらに するか */
export function glassMode(save = get()) {
  const st = save.settings;
  if (st.glassLite || st.contrast || st.motion === false) return 'lite';
  if ((mqT && mqT.matches) || (mqM && mqM.matches)) return 'lite';
  if (weakDevice() || knownSlow()) return 'lite';
  return 'full';
}

export function applyGlass(save = get()) {
  document.documentElement.dataset.glass = glassMode(save);
}

/* ---------- 動きが かくつく 端末は 自動で 軽く する ---------- */
let probing = false;
/** 画面が 出て 落ち着いた あと、こま送りの 間隔を 測る。おそければ lite に して おぼえる（30日） */
export function probeSpeed() {
  if (probing || document.documentElement.dataset.glass !== 'full' || document.hidden) return;
  probing = true;
  const gaps = [];
  let last = 0, n = 0;
  const step = (now) => {
    if (document.hidden) { probing = false; return; } // 裏に 回ったら 測りなおし
    if (last) gaps.push(now - last);
    last = now;
    if (++n < 70) { requestAnimationFrame(step); return; }
    probing = false;
    const xs = gaps.slice(10).sort((a, b) => a - b); // はじめの 数こまは 読みこみで 乱れる
    const median = xs[Math.floor(xs.length / 2)] || 0;
    if (median > 34) { setLocal(SLOW_KEY, Date.now()); applyGlass(); } // 30fps を 下回る
  };
  requestAnimationFrame(step);
}

/* ---------- 表面を すべる 光 ---------- */
function registerProps() {
  // 継承しない プロパティに する（中の 要素まで 光らせない・入れ子の ガラスが 親の 位置を 使わない）
  if (!globalThis.CSS || !CSS.registerProperty) return false;
  try {
    CSS.registerProperty({ name: '--sheen', syntax: '<number>', inherits: false, initialValue: '0' });
    CSS.registerProperty({ name: '--mx', syntax: '<percentage>', inherits: false, initialValue: '30%' });
    CSS.registerProperty({ name: '--my', syntax: '<percentage>', inherits: false, initialValue: '20%' });
    return true;
  } catch { return false; }
}

function initSheen() {
  if (!registerProps()) return;
  const root = document.documentElement;
  let cur = null, x = 0, y = 0, queued = false;
  const hasSheen = (el) => getComputedStyle(el).getPropertyValue('--sheen').trim() === '1';
  const find = (el) => { for (let e = el, i = 0; e && e !== root && e.nodeType === 1 && i < 12; e = e.parentElement, i++) if (hasSheen(e)) return e; return null; };
  const paint = () => {
    queued = false;
    if (!cur || !cur.isConnected) { cur = null; return; }
    const r = cur.getBoundingClientRect();
    if (!r.width || !r.height) return;
    cur.style.setProperty('--mx', (Math.max(0, Math.min(1, (x - r.left) / r.width)) * 100).toFixed(1) + '%');
    cur.style.setProperty('--my', (Math.max(0, Math.min(1, (y - r.top) / r.height)) * 100).toFixed(1) + '%');
  };
  document.addEventListener('pointerover', (e) => {
    if (root.dataset.glass !== 'full') { cur = null; return; }
    cur = e.target instanceof Element ? find(e.target) : null;
  }, { passive: true });
  document.addEventListener('pointermove', (e) => {
    if (!cur) return;
    x = e.clientX; y = e.clientY;
    if (!queued) { queued = true; requestAnimationFrame(paint); }
  }, { passive: true });
}

export function initGlass() {
  applyGlass();
  initSheen();
  for (const mq of [mqT, mqM]) mq?.addEventListener?.('change', () => applyGlass());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) setTimeout(probeSpeed, 1500); });
}
