// ふちで 背景が 曲がる ガラス（屈折）。Chromium だけ・data-glass="full" の ときだけ。
// CSS の 取り決め：
//   :root { --lens-targets: ".topbar, .tabbar"; }  … レンズに する 要素（セレクターの 文字列。最大 8 こ）
//   その要素に data-lens="on" と --lens: url(#…) を 入れる → CSS が backdrop-filter の 先頭に 置く
//   強さは 要素の --lens-bend（0〜1）・--lens-bezel（ふちの 幅 px）・--lens-split（色の 分かれ 0〜1）
const NS = 'http://www.w3.org/2000/svg';
const MAX = 8;
const MAX_AREA = 1_600_000;
const live = new Map(); // 要素 → { id, filter, ro, key }
let defs = null, seq = 0, queued = false;

/** url() つきの backdrop-filter を 正しく 描ける ブラウザか（Safari は 受けつけるが 描かない） */
function supported() {
  try {
    if (!CSS.supports('backdrop-filter', 'url(#a) blur(1px)')) return false;
    return !/Apple/.test(navigator.vendor || '');
  } catch { return false; }
}
const OK = supported();

function host() {
  if (!defs) {
    defs = document.createElementNS(NS, 'svg');
    defs.setAttribute('aria-hidden', 'true');
    defs.setAttribute('class', 'lens-defs');
    defs.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
    document.body.appendChild(defs);
  }
  return defs;
}

/**
 * 角丸の 四角の「ふちだけ 内がわへ 引く」変位マップ（R=よこ・G=たて、128 が うごかない）。
 * ふちから bezel px の 帯で、ふちに 近いほど 強く 曲げる（丸く もりあがった ガラスの ふち）。
 */
export function lensMap(w, h, r, bezel) {
  const data = new Uint8ClampedArray(w * h * 4);
  const hw = w / 2, hh = h / 2;
  for (let y = 0; y < h; y++) {
    const py = y + .5 - hh, sy = py < 0 ? -1 : 1, qy = Math.abs(py) - (hh - r), ay = Math.max(qy, 0);
    for (let x = 0; x < w; x++) {
      const px = x + .5 - hw, sx = px < 0 ? -1 : 1, qx = Math.abs(px) - (hw - r), ax = Math.max(qx, 0);
      const len = Math.hypot(ax, ay);
      const d = r - len - Math.min(Math.max(qx, qy), 0); // ふちからの きょり（内がわが 正）
      const i = (y * w + x) * 4;
      let dx = 0, dy = 0;
      if (d >= 0 && d < bezel) {
        let nx, ny;
        if (len > 1e-4) { nx = sx * ax / len; ny = sy * ay / len; } else if (qx > qy) { nx = sx; ny = 0; } else { nx = 0; ny = sy; }
        const t = 1 - d / bezel, m = t * t; // ふちに 近いほど 強く
        dx = -nx * m; dy = -ny * m;         // 内がわの 絵を ふちへ 引きよせる
      }
      data[i] = 128 + dx * 127; data[i + 1] = 128 + dy * 127; data[i + 2] = 128; data[i + 3] = 255;
    }
  }
  return data;
}

function mapURL(w, h, r, bezel) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  c.getContext('2d').putImageData(new ImageData(lensMap(w, h, r, bezel), w, h), 0, 0);
  return c.toDataURL('image/png');
}

const el = (name, attrs) => { const e = document.createElementNS(NS, name); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v)); return e; };
const num = (cs, name, def) => { const v = parseFloat(cs.getPropertyValue(name)); return Number.isFinite(v) ? v : def; };

function build(target) {
  const st = live.get(target);
  if (!st || !target.isConnected) return;
  const w = Math.round(target.offsetWidth), h = Math.round(target.offsetHeight);
  if (w < 24 || h < 24 || w * h > MAX_AREA) { off(target, st); return; }
  const cs = getComputedStyle(target);
  const r = Math.max(1, Math.min(parseFloat(cs.borderTopLeftRadius) || 0, w / 2, h / 2));
  const bend = Math.max(0, Math.min(1, num(cs, '--lens-bend', .6)));
  const bezel = Math.max(4, Math.min(num(cs, '--lens-bezel', 18), Math.min(w, h) / 2));
  const split = Math.max(0, Math.min(1, num(cs, '--lens-split', .35)));
  const key = [w, h, r, bend, bezel, split].join('/');
  if (key === st.key) return;
  st.key = key;
  const scale = bend * bezel * 2.2; // マップの 1.0 が scale/2 px の ずれ
  const f = st.filter;
  f.replaceChildren(el('feImage', { href: mapURL(w, h, Math.round(r), bezel), x: 0, y: 0, width: w, height: h, preserveAspectRatio: 'none', result: 'map' }));
  const chan = (name, k, row) => {
    f.append(
      el('feDisplacementMap', { in: 'SourceGraphic', in2: 'map', scale: (scale * k).toFixed(2), xChannelSelector: 'R', yChannelSelector: 'G', result: 'd' + name }),
      el('feColorMatrix', { in: 'd' + name, type: 'matrix', values: row, result: name }),
    );
  };
  if (split > 0.01) {
    // 色を わずかに 分ける（赤は 強く・青は 弱く 曲げる）
    chan('r', 1 + .16 * split, '1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0');
    chan('g', 1, '0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0');
    chan('b', 1 - .16 * split, '0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0');
    f.append(el('feBlend', { in: 'r', in2: 'g', mode: 'screen', result: 'rg' }), el('feBlend', { in: 'rg', in2: 'b', mode: 'screen' }));
  } else {
    f.append(el('feDisplacementMap', { in: 'SourceGraphic', in2: 'map', scale: scale.toFixed(2), xChannelSelector: 'R', yChannelSelector: 'G' }));
  }
  target.style.setProperty('--lens', `url(#${st.id})`);
  target.dataset.lens = 'on';
}

function off(target, st) {
  st.key = '';
  target.style.removeProperty('--lens');
  delete target.dataset.lens;
}

function add(target) {
  const id = 'lens-' + (++seq);
  const filter = el('filter', { id, x: 0, y: 0, width: '100%', height: '100%', 'color-interpolation-filters': 'sRGB' });
  host().appendChild(filter);
  const st = { id, filter, key: '', ro: null };
  live.set(target, st);
  st.ro = new ResizeObserver(() => build(target));
  st.ro.observe(target);
}

function drop(target) {
  const st = live.get(target);
  if (!st) return;
  st.ro.disconnect();
  st.filter.remove();
  off(target, st);
  live.delete(target);
}

function targets() {
  const root = document.documentElement;
  if (!OK || root.dataset.glass !== 'full') return [];
  const sel = getComputedStyle(root).getPropertyValue('--lens-targets').trim().replace(/^["']|["']$/g, '').trim();
  if (!sel) return [];
  try { return [...document.querySelectorAll(sel)].filter(e => e.offsetWidth > 0).slice(0, MAX); } catch { return []; }
}

/** いまの 画面の レンズを そろえる（画面が かわった・設定が かわった ときに よぶ） */
export function refreshLenses() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => {
    queued = false;
    const want = new Set(targets());
    for (const t of [...live.keys()]) if (!want.has(t) || !t.isConnected) drop(t);
    for (const t of want) { if (!live.has(t)) add(t); else build(t); }
  });
}

export function initLenses() {
  if (!OK) return;
  // ダイアログなど、body に 足された ものも ひろう
  new MutationObserver(refreshLenses).observe(document.body, { childList: true });
  refreshLenses();
}
