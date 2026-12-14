// ガラスの効果の 出し方：全部入り（full）か、軽い版（lite）かを 決める。ふちの 光の 向きも ここ。
//  - html[data-glass="full"]（洗練）：ふちの 屈折・カードの ぼかし・ポインターで 向きが かわる ふちの 光
//  - html[data-glass="lite"]（軽量）：ぼかしは バーと ダイアログだけ
// どちらに するかは、この 端末で 最初に えらぶ（はじめの 画面／前からの 人には 1 回だけ ダイアログ／設定）。
// CSS の 取り決め：:root に --la（角度）・--lx・--ly（向き -1〜1）を 入れる。既定値は CSS が 持つ。
import { get, getLocal, setLocal } from './store.js';
import { refreshLenses, initLenses } from './lens.js';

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

/* ---------- 洗練（full）か 軽量（lite）か：この 端末で 最初に えらぶ ---------- */
const MODE_KEY = 'glass.mode'; // 端末ごと（学校と 家で べつ。セーブには 入れない）

/** この 端末で えらんだ ひょうじ（'full' | 'lite'）。まだ なら '' */
export function chosenGlass(save = get()) {
  const v = getLocal(MODE_KEY, '');
  if (v === 'full' || v === 'lite') return v;
  return save.settings.glassLite ? 'lite' : ''; // 前の 版の「かるい ひょうじ」
}
export function chooseGlass(mode) {
  setLocal(MODE_KEY, mode === 'lite' ? 'lite' : 'full');
  applyGlass();
}
/** えらぶ ときの おすすめ（おそい・小さい 端末は 軽量） */
export function recommendedGlass() { return weakDevice() || knownSlow() ? 'lite' : 'full'; }

/** いまの 設定と 端末で full / lite の どちらに するか */
export function glassMode(save = get()) {
  const st = save.settings;
  // 見やすさの 設定が 先（くっきり・うごきを へらす・透明度を 下げる）
  if (st.contrast || st.motion === false) return 'lite';
  if ((mqT && mqT.matches) || (mqM && mqM.matches)) return 'lite';
  return chosenGlass(save) || recommendedGlass();
}

export function applyGlass(save = get()) {
  const mode = glassMode(save);
  document.documentElement.dataset.glass = mode;
  if (mode !== 'full') resetLight();
  refreshLenses();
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
    if (median > 34) { setLocal(SLOW_KEY, Date.now()); applyGlass(); } // 30fps を 下回る（まだ えらんで いない 人は 軽量に。えらんだ 人は そのまま）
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
  initLenses();
  for (const mq of [mqT, mqM]) mq?.addEventListener?.('change', () => applyGlass());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) setTimeout(probeSpeed, 1500); });
}
