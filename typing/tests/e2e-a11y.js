'use strict';
const { serve, launch, watch } = require('./helpers');
(async () => {
  const srv = await serve(8773);
  const browser = await launch();
  const ctx = await browser.newContext({ viewport: { width: 1200, height: 900 } });
  await ctx.addInitScript(() => { try { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true })); } catch (e) {} });
  const page = await ctx.newPage(); const errs = []; watch(page, errs);
  await page.goto('http://localhost:8773/'); await page.waitForSelector('.home');
  const audit = () => page.evaluate(() => {
    const issues = [];
    const name = (n) => (n.getAttribute('aria-label') || n.textContent || n.getAttribute('title') || '').trim();
    document.querySelectorAll('button, [role=button], [role=tab], [role=radio], [role=switch], a').forEach(b => { if (!name(b) && !b.closest('[aria-hidden=true]')) issues.push('名前なし: ' + b.outerHTML.slice(0, 60)); });
    document.querySelectorAll('input, select, textarea').forEach(i => { if (i.id === 'typer') return; const l = i.getAttribute('aria-label') || (i.id && document.querySelector(`label[for="${i.id}"]`)); if (!l && i.type !== 'file') issues.push('ラベルなし: ' + i.outerHTML.slice(0, 60)); });
    const ids = [...document.querySelectorAll('[id]')].map(n => n.id); const dup = ids.filter((x, i) => ids.indexOf(x) !== i); if (dup.length) issues.push('重複ID: ' + dup.join(','));
    document.querySelectorAll('svg.art[role=img]').forEach(s => { if (!s.querySelector('title')) issues.push('SVG名前なし'); });
    const small = [...document.querySelectorAll('button')].filter(b => { const r = b.getBoundingClientRect(); return r.width > 0 && (r.height < 40 || r.width < 40) && !b.classList.contains('key'); }).map(b => name(b).slice(0, 10));
    if (small.length) issues.push('小さいタップ領域: ' + small.slice(0, 5).join('/'));
    if (!document.querySelector('h1')) issues.push('h1なし');
    return issues;
  });
  const out = [];
  const screens = { home: () => App.bus.emit('home'), modes: () => Screens.modeList('game'), setup: () => UI.show(Screens.setup, { id: 'time' }), room: () => UI.show(Screens.room), records: () => UI.show(Screens.records), settings: () => UI.show(Screens.settings), teacher: () => UI.show(Screens.teacher), story: () => UI.show(Screens.storyMap), online: () => Online.lobby(), play: () => Screens.startMode('rpg', {}) };
  for (const [k, fn] of Object.entries(screens)) { await page.evaluate(fn); await page.waitForTimeout(k === 'play' ? 2500 : 200); const is = await audit(); out.push(`${k}: ${is.length ? is.join(' | ') : 'OK'}`); }
  // キーボードだけで操作: ホーム → Tab で「れんしゅう」→ Enter → モード一覧 → Esc で戻る
  await page.evaluate(() => App.bus.emit('home'));
  await page.waitForTimeout(200);
  let found = false;
  for (let i = 0; i < 25; i++) { await page.keyboard.press('Tab'); const t = await page.evaluate(() => document.activeElement && document.activeElement.textContent); if (t && t.includes('れんしゅう') && !t.includes('ミッション')) { found = true; break; } }
  await page.keyboard.press('Enter'); await page.waitForTimeout(200);
  const onModes = !!(await page.$('.modes'));
  const focusVisible = await page.evaluate(() => { const a = document.activeElement; return a && getComputedStyle(a).outlineStyle; });
  await page.keyboard.press('Escape'); await page.waitForTimeout(200);
  out.push(`keyboard-only: tab-to-tile=${found} enter-opens=${onModes} esc-back=${!!(await page.$('.home'))} focus-on-heading=${focusVisible}`);
  // チップ（ラジオ）を矢印キーで操作
  await page.evaluate(() => UI.show(Screens.setup, { id: 'time' })); await page.waitForTimeout(200);
  await page.focus('.chips[aria-label="じかん"] [aria-checked=true]'); await page.keyboard.press('ArrowRight');
  out.push('radio arrow keys: ' + await page.$eval('.chips[aria-label="じかん"] [aria-checked=true]', n => n.textContent));
  // 設定: 文字サイズ・ハイコントラスト・動き軽減が反映される
  await page.evaluate(() => { App.settings.fontScale = 1.4; App.settings.contrast = true; App.settings.motion = 'reduce'; App.saveSettings(); });
  out.push('settings applied: ' + JSON.stringify(await page.evaluate(() => ({ fs: getComputedStyle(document.documentElement).fontSize, hc: document.documentElement.classList.contains('hc'), rm: document.documentElement.classList.contains('reduce-motion') }))));
  await page.evaluate(() => App.bus.emit('home')); await page.waitForTimeout(200);
  await page.screenshot({ path: 'tests/shots/a11y-hc-large.png' });
  const emu = await ctx.newPage(); await emu.emulateMedia({ reducedMotion: 'reduce' }); await emu.goto('http://localhost:8773/'); await emu.waitForTimeout(300);
  out.push('prefers-reduced-motion auto: ' + await emu.evaluate(() => { App.settings.motion = 'auto'; App.applySettings(); return document.documentElement.classList.contains('reduce-motion'); }));
  console.log(out.join('\n')); console.log('ERRORS: ' + (errs.join('\n') || 'none'));
  await browser.close(); srv.close();
})();
