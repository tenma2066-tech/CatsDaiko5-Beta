// アプリのアイコン（PNG）を assets/icon.svg から作る。Chrome（Playwright）で描いて撮るだけ。
//
//   PLAYWRIGHT=/path/to/node_modules/playwright-core node typinggame/web/test/make-icons.mjs
//
// 作るもの: icon-192.png / icon-512.png（ふつう）・icon-maskable-512.png（まわりに余白と背景）・icon-180.png（iPhone のホーム画面）
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ASSETS = path.resolve(HERE, '../assets');
const svg = fs.readFileSync(path.join(ASSETS, 'icon.svg'), 'utf8');

async function loadPlaywright() {
  for (const t of [process.env.PLAYWRIGHT, 'playwright-core', 'playwright'].filter(Boolean)) {
    try {
      const spec = t.startsWith('/') ? pathToFileURL(path.join(t, fs.existsSync(path.join(t, 'index.mjs')) ? 'index.mjs' : 'index.js')).href : t;
      const m = await import(spec);
      return m.chromium || m.default?.chromium;
    } catch { /* 次 */ }
  }
  throw new Error('playwright-core が見つかりません（PLAYWRIGHT=… を指定）');
}

const BG = '#FFF6E6';
const page = (size, { pad, bg, round }) => `<!doctype html><html><body style="margin:0;background:transparent">
<div style="width:${size}px;height:${size}px;display:grid;place-items:center;background:${bg || 'transparent'};border-radius:${round ? size * 0.22 : 0}px;overflow:hidden">
<div style="width:${size * (1 - pad * 2)}px;height:${size * (1 - pad * 2)}px">${svg.replace('<svg ', '<svg width="100%" height="100%" ')}</div></div></body></html>`;

const OUT = [
  ['icon-192.png', 192, { pad: 0.04 }],
  ['icon-512.png', 512, { pad: 0.04 }],
  // マスク可能: 端末が丸や角丸に切り抜くので、中心 80% に収めて背景を塗る
  ['icon-maskable-512.png', 512, { pad: 0.17, bg: BG }],
  // iPhone は透明を黒にするので背景を塗る（角丸は iOS が付ける）
  ['icon-180.png', 180, { pad: 0.1, bg: BG }],
];

const chromium = await loadPlaywright();
const browser = await chromium.launch({ channel: 'chrome', headless: true });
try {
  for (const [name, size, o] of OUT) {
    const ctx = await browser.newContext({ viewport: { width: 640, height: 640 }, deviceScaleFactor: 1 });
    const p = await ctx.newPage();
    await p.setContent(page(size, o));
    await p.screenshot({ path: path.join(ASSETS, name), omitBackground: !o.bg, clip: { x: 0, y: 0, width: size, height: size } });
    await ctx.close();
    console.log('wrote', name);
  }
} finally { await browser.close(); }
