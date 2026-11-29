'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
(async () => {
  const srv = await serve(8766);
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errs = []; watch(page, errs);
  const results = [];
  await page.goto('http://localhost:8766/');
  await page.waitForSelector('.tutorial');
  // チュートリアル: つぎへ ×2 → 「あい」を入力 → 自動で進む → つぎへ → はじめる
  await page.click('.modal .primary'); await page.click('.modal .primary');
  await page.waitForTimeout(150);
  await page.keyboard.type('ai');
  await page.waitForTimeout(900);
  const step = await page.textContent('.tut-dots');
  results.push(['tutorial typing advanced', step.indexOf('●') === 6 ? 'ok' : 'NG ' + step]);
  await page.click('.modal .primary'); await page.click('.modal .primary');
  await page.waitForTimeout(200);
  results.push(['tutorial closed', (await page.$('.modal')) ? 'NG' : 'ok']);
  await page.screenshot({ path: 'tests/shots/02-home.png', fullPage: true });
  const modes = await page.evaluate(() => Modes.list.map(m => m.id));
  for (const id of modes) {
    const before = errs.length;
    await page.evaluate((id) => Screens.startMode(id, id === 'story' ? { chapter: 0 } : { time: 30, grade: 2, lesson: id === 'touch' ? 't1' : 'l1', cpu: 1 }), id);
    await page.waitForTimeout(2300);
    const n = await typeVisible(page, id === 'mole' ? 25 : 70, { missEvery: 23 });
    await page.screenshot({ path: `tests/shots/mode-${id}.png` });
    // Esc → やめる
    const onResult = await page.$('.results');
    if (!onResult) {
      await page.keyboard.press('Escape');
      await page.waitForTimeout(150);
      const quit = await page.$('.pause-box .ghost');
      if (quit) await quit.click();
      await page.waitForTimeout(400);
    }
    const res = await page.$('.results');
    const title = res ? await page.textContent('.results h1') : '(no results)';
    if (res) await page.screenshot({ path: `tests/shots/result-${id}.png` });
    results.push([id, `typed=${n} result="${title}" errors=${errs.length - before}`]);
    // モーダル（休憩など）を閉じてホームへ
    await page.evaluate(() => { UI.closeModal(); App.bus.emit('home'); });
    await page.waitForTimeout(150);
  }
  const prof = await page.evaluate(() => ({ lv: App.profile.level, xp: App.profile.xp, plays: App.profile.totals.plays, ach: Object.keys(App.profile.ach), zukan: Object.keys(App.profile.zukan).length, keys: Object.keys(App.profile.stats.keys).length }));
  results.push(['profile', JSON.stringify(prof)]);
  console.log(results.map(r => r.join(' : ')).join('\n'));
  console.log('ERRORS:\n' + (errs.join('\n') || 'none'));
  await browser.close(); srv.close();
})();
