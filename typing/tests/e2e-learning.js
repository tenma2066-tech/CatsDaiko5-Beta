'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
(async () => {
  const srv = await serve(8782); const b = await launch(); const out = []; const errs = [];
  const ctx = await b.newContext({ viewport: { width: 1100, height: 860 } });
  await ctx.addInitScript(() => { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true })); localStorage.setItem('keypon.settings', JSON.stringify({ breakMin: 0 })); });
  const p = await ctx.newPage(); watch(p, errs);
  await p.goto('http://localhost:8782/'); await p.waitForTimeout(400);
  out.push('migrated to v4: ' + JSON.stringify(await p.evaluate(() => ({ v: App.profile.v, placement: App.profile.placement, gear: App.profile.gear }))));
  out.push('first-time menu: ' + await p.evaluate(() => Analysis.recommend(App.profile).menu.map(m => m.mode).join(',')));
  // ローマ字ひょう
  await p.evaluate(() => UI.show(Screens.romajiTable)); await p.waitForTimeout(200);
  out.push('romaji table rows=' + await p.$$eval('.rt-row', n => n.length) + ' shi=' + await p.evaluate(() => [...document.querySelectorAll('.rt-cell')].find(c => c.querySelector('b').textContent === 'し').textContent));
  await p.screenshot({ path: 'tests/shots/N-romaji.png' });
  await p.click('.rt-row:has-text("さ行")'); await p.waitForTimeout(400);
  out.push('row click starts intro: ' + await p.evaluate(() => !!document.querySelector('.play-intro')) + ' lesson=' + await p.textContent('.lesson-name'));
  await p.evaluate(() => App.bus.emit('home'));
  // 実力テスト（60秒・人間らしい速さ）
  await p.evaluate(() => Screens.startMode('check', {})); await p.waitForTimeout(2300);
  const t0 = Date.now(); while (Date.now() - t0 < 62000 && !(await p.$('.results'))) await typeVisible(p, 10, { delay: 140 });
  await p.waitForSelector('.results', { timeout: 8000 });
  out.push('placement result: ' + await p.textContent('.results h1') + ' | ' + JSON.stringify(await p.evaluate(() => App.profile.placement)));
  await p.screenshot({ path: 'tests/shots/N-placement.png' });
  await p.click('button:has-text("この むずかしさに する")'); await p.waitForTimeout(300);
  out.push('grade set: ' + await p.evaluate(() => App.settings.grade));
  // 苦手を作ってからドリル
  await p.evaluate(() => { const s = App.profile.stats; s.keys.y = [5, 9, 3000]; s.keys.p = [6, 8, 3000]; s.bi.ky = [10, 0, 9000]; App.save(true); });
  out.push('drill plan: ' + JSON.stringify(await p.evaluate(() => Modes.drillPlan(App.profile))));
  out.push('menu has drill: ' + await p.evaluate(() => Analysis.recommend(App.profile).menu.some(m => m.mode === 'drill')));
  await p.evaluate(() => Screens.startMode('drill', {})); await p.waitForTimeout(2300);
  const firstItems = [];
  for (let i = 0; i < 4; i++) { firstItems.push(await p.textContent('.w-disp') + '(' + await p.textContent('.lesson-name') + ')'); await typeVisible(p, (await p.textContent('.w-disp')).length, { delay: 20 }); await p.waitForTimeout(80); }
  out.push('drill items: ' + firstItems.join(' / '));
  for (let r = 0; r < 40 && !(await p.$('.results')); r++) await typeVisible(p, 10, { delay: 10 });
  out.push('drill result: ' + (await p.$('.results') ? await p.textContent('.results h1') : 'none'));
  // 週レポート
  await p.evaluate(() => { UI.closeModal(); UI.show(Screens.records); }); await p.waitForTimeout(200);
  out.push('weekly: ' + (await p.textContent('.week-report')).replace(/\s+/g, ' ').slice(0, 160));
  await p.screenshot({ path: 'tests/shots/N-records.png' });
  console.log(out.join('\n')); console.log('ERRORS: ' + (errs.join('\n') || 'none'));
  await b.close(); srv.close();
})();
