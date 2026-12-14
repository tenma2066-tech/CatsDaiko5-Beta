// ガラスの効果の 出し方：全部入り（full）か、軽い版（lite）かを 決める。ふちの 光の 向きも ここ。
//  - html[data-glass="full"]：カードの ぼかし・ポインターで 向きが かわる ふちの 光
//  - html[data-glass="lite"]：ぼかしは バーと ダイアログだけ。遅い 端末・「かるい ひょうじ」・うごきを へらす とき
// CSS の 取り決め：:root に --la（角度）・--lx・--ly（向き -1〜1）を 入れる。既定値は CSS が 持つ。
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
  const mode = glassMode(save);
  document.documentElement.dataset.glass = mode;
  if (mode !== 'full') resetLight();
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

/* ---------- 光の向き（ふちの 光が ポインターで 動く） ---------- */
function initLight() {
  const root = document.documentElement;
  let px = 0, py = 0, queued = false;
  const paint = () => {
    queued = false;
    if (root.dataset.glass !== 'full') return;
    const a = -2.25 + 1.2 * (px / Math.max(1, innerWidth) - .5) - .85 * (py / Math.max(1, innerHeight) - .5);
    root.style.setProperty('--la', (a * 180 / Math.PI).toFixed(1) + 'deg');
    root.style.setProperty('--lx', Math.cos(a).toFixed(3));
    root.style.setProperty('--ly', Math.sin(a).toFixed(3));
  };
  addEventListener('pointermove', (e) => {
    px = e.clientX; py = e.clientY;
    if (!queued) { queued = true; requestAnimationFrame(paint); }
  }, { passive: true });
}
function resetLight() {
  const st = document.documentElement.style;
  for (const k of ['--la', '--lx', '--ly']) st.removeProperty(k); // 軽い版では 既定の 向きに もどす
}

export function initGlass() {
  applyGlass();
  initLight();
  for (const mq of [mqT, mqM]) mq?.addEventListener?.('change', () => applyGlass());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) setTimeout(probeSpeed, 1500); });
}
