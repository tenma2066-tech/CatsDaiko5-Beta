'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
(async () => {
  const srv = await serve(8772);
  const browser = await launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await ctx.addInitScript(() => { try { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true })); localStorage.setItem('keypon.settings', JSON.stringify({ breakMin: 0 })); } catch (e) {} });
  const page = await ctx.newPage(); const errs = []; watch(page, errs);
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Performance.enable');
  const metrics = async () => { await cdp.send('HeapProfiler.collectGarbage'); const m = (await cdp.send('Performance.getMetrics')).metrics; const g = (n) => m.find(x => x.name === n).value; return { heapMB: +(g('JSHeapUsedSize') / 1048576).toFixed(1), nodes: g('Nodes'), listeners: g('JSEventListeners') }; };
  const t0 = Date.now();
  await page.goto('http://localhost:8772/'); await page.waitForSelector('.home');
  const out = ['load+vocab build: ' + (Date.now() - t0) + 'ms (vocab build ' + await page.evaluate(() => App.vocabBuildMs) + 'ms)'];
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
  out.push('cold vocab rebuild @6x CPU: ' + await page.evaluate(() => { const t = performance.now(); Vocab.build(VOCAB_SOURCES); return Math.round(performance.now() - t); }) + 'ms');
  // 1キーあたりの処理時間（6倍CPU低速化）
  await page.evaluate(() => Screens.startMode('time', { time: 120, genre: 'all' }));
  await page.waitForTimeout(3500);
  const per = await page.evaluate(async () => {
    const ts = [];
    for (let i = 0; i < 200; i++) {
      const c = (document.querySelector('.sg.cur .sr-n') || document.querySelector('.r-next')).textContent; const ch = c === '␣' ? ' ' : c;
      const t = performance.now();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: ch, bubbles: true }));
      ts.push(performance.now() - t);
      if (i % 10 === 0) await new Promise(r => setTimeout(r, 16));
    }
    ts.sort((a, b) => a - b);
    return { median: +ts[100].toFixed(2), p95: +ts[190].toFixed(2), max: +ts[199].toFixed(2) };
  });
  out.push('per-key handling @6x CPU (ms): ' + JSON.stringify(per));
  // フレーム時間（落ちものゲーム・6倍低速）
  await page.evaluate(() => App.bus.emit('home'));
  await page.evaluate(() => Screens.startMode('falling', {}));
  await page.waitForTimeout(2500);
  const fr = await page.evaluate(() => new Promise(res => { const ts = []; let last = performance.now(); const f = (t) => { ts.push(t - last); last = t; if (ts.length < 180) requestAnimationFrame(f); else { ts.sort((a, b) => a - b); res({ medianFrame: +ts[90].toFixed(1), p95: +ts[171].toFixed(1) }); } }; requestAnimationFrame(f); }));
  out.push('falling-mode frame time @6x CPU (ms): ' + JSON.stringify(fr));
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
  await page.evaluate(() => App.bus.emit('home'));
  // メモリリーク検査: 40回 開始→プレイ→やめる
  const before = await metrics();
  const ids = ['time', 'monster', 'falling', 'rpg', 'treasure', 'space', 'race', 'boss'];
  for (let i = 0; i < 40; i++) {
    await page.evaluate((id) => Screens.startMode(id, { time: 30 }), ids[i % ids.length]);
    await page.waitForTimeout(2200);
    await typeVisible(page, 15);
    await page.evaluate(() => { const r = UI.current; App.bus.emit('home'); });
    await page.waitForTimeout(50);
  }
  await page.waitForTimeout(1500);
  const after = await metrics();
  out.push('leak check 40 cycles: before=' + JSON.stringify(before) + ' after=' + JSON.stringify(after));
  // 長時間連続プレイ（自由練習で 2000キー）
  await page.evaluate(() => Screens.startMode('free', {}));
  await page.waitForTimeout(2300);
  const s0 = await metrics();
  const tA = Date.now(); await typeVisible(page, 2000); const dur = Date.now() - tA;
  const s1 = await metrics();
  out.push(`continuous 2000 keys in ${(dur / 1000).toFixed(0)}s: start=${JSON.stringify(s0)} end=${JSON.stringify(s1)}`);
  console.log(out.join('\n'));
  console.log('ERRORS: ' + (errs.join('\n') || 'none'));
  await browser.close(); srv.close();
})();
