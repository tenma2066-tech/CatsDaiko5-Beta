'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
(async () => {
  const srv = await serve(8767);
  const browser = await launch();
  const errs = [];
  const out = [];
  for (const [w, h, name, touch] of [[1280, 900, 'desk', false], [768, 1024, 'tablet', true], [375, 740, 'phone', true], [320, 568, 'small', true], [740, 360, 'landscape', true]]) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: touch, isMobile: touch && w < 800, deviceScaleFactor: 1 });
    const page = await ctx.newPage(); watch(page, errs, name + ' ');
    await page.addInitScript(() => { try { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true })); } catch (e) {} });
    await page.goto('http://localhost:8767/');
    await page.waitForTimeout(500);
    if (touch) await page.tap('.home-name');
    await page.screenshot({ path: `tests/shots/L-${name}-home.png`, fullPage: true });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    out.push(name + ' pre: ' + JSON.stringify(await page.evaluate(() => ({ own: Input.useOwnKeyboard(), phys: App.hasPhysicalKeys, coarse: matchMedia('(pointer: coarse)').matches }))));
    await page.evaluate(() => Screens.startMode('time', { time: 30, genre: 'animal' }));
    await page.waitForTimeout(2400);
    const vk0 = await page.evaluate(() => document.querySelector('.kbd-wrap').classList.contains('tappable'));
    if (!vk0) await typeVisible(page, 12);
    const ov2 = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    const vk = vk0;
    await page.screenshot({ path: `tests/shots/L-${name}-play.png` });
    // タップ入力（画面キーボード）
    let tapOk = 'n/a';
    if (vk) {
      const next = await page.evaluate(() => (document.querySelector('.sg.cur .sr-n') || document.querySelector('.r-next')).textContent);
      const before = await page.evaluate(() => document.querySelectorAll('.sg.done').length * 10 + (document.querySelector('.sg.cur .sr-t') || document.querySelector('.r-typed')).textContent.length);
      await page.tap(`.key[data-k="${next}"]`);
      await page.waitForTimeout(100);
      const after = await page.evaluate(() => document.querySelectorAll('.sg.done').length * 10 + (document.querySelector('.sg.cur .sr-t') || document.querySelector('.r-typed')).textContent.length);
      tapOk = after > before ? 'ok' : 'NG(' + next + ')';
      for (let i = 0; i < 10; i++) { const n2 = await page.evaluate(() => (document.querySelector('.sg.cur .sr-n') || document.querySelector('.r-next')).textContent); await page.tap(`.key[data-k="${n2 === '␣' ? ' ' : n2}"]`); }
    }
    out.push(`${name}: homeOverflow=${overflow} playOverflow=${ov2} ownKeyboard=${vk} tap=${tapOk}`);
    await ctx.close();
  }
  console.log(out.join('\n'));
  console.log('ERRORS:\n' + (errs.join('\n') || 'none'));
  await browser.close(); srv.close();
})();
