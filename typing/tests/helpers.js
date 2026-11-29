'use strict';
const { chromium } = require('/opt/npm-tools/node_modules/playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..');
function serve(port) {
  return new Promise(r => { const s = http.createServer((req, res) => {
    const u = decodeURIComponent(req.url.split('?')[0].split('#')[0]); const f = path.join(root, u === '/' ? 'index.html' : u);
    if (!f.startsWith(root) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'content-type': f.endsWith('.html') ? 'text/html; charset=utf-8' : 'application/javascript' }); res.end(fs.readFileSync(f));
  }).listen(port, () => r(s)); });
}
async function launch() { return chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'] }); }
function watch(page, errs, tag = '') {
  page.on('console', m => { if (m.type() === 'error' || (m.type() === 'warning' && !/AudioContext/.test(m.text()))) errs.push(tag + m.type() + ': ' + m.text()); });
  page.on('pageerror', e => errs.push(tag + 'pageerror: ' + e.message + '\n' + (e.stack || '').split('\n').slice(0, 3).join('\n')));
}
/** 画面の「次に打つ文字」を読んで打つ（単語パネル or 単語札） */
async function typeVisible(page, n, opts = {}) {
  let typed = 0;
  for (let i = 0; i < n; i++) {
    const ch = await page.evaluate((miss) => {
      const panel = document.querySelector('.word-panel:not([hidden]) .sg.cur .sr-n') || document.querySelector('.word-panel:not([hidden]) .r-next');
      let c = panel && panel.textContent;
      if (!c) { const tag = document.querySelector('.wtag.locked .tag-r, .locked .tag-r') || document.querySelector('.wtag .tag-r'); c = tag && tag.textContent[0]; }
      if (!c) { const mole = document.querySelector('.key.mole'); c = mole && mole.dataset.k; }
      return c === '␣' ? ' ' : c || '';
    });
    if (!ch) { await page.waitForTimeout(120); continue; }
    if (opts.missEvery && i % opts.missEvery === 0) await page.keyboard.type('q' === ch ? 'z' : 'q');
    await page.keyboard.type(ch);
    typed++;
    if (opts.delay) await page.waitForTimeout(opts.delay);
  }
  return typed;
}
module.exports = { serve, launch, watch, typeVisible };
