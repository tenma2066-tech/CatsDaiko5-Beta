'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
(async () => {
  const srv = await serve(8783); const b = await launch(); const out = []; const errs = [];
  const ctx = await b.newContext({ viewport: { width: 1100, height: 860 } });
  await ctx.addInitScript(() => { localStorage.setItem('keypon.profile', JSON.stringify({ v: 4, tutorial: true, story: 8 })); localStorage.setItem('keypon.settings', JSON.stringify({ breakMin: 0 })); });
  const p = await ctx.newPage(); watch(p, errs);
  await p.goto('http://localhost:8783/'); await p.waitForTimeout(400);
  out.push('lastKana: ' + await p.evaluate(() => ['りんご', 'ケーキ', 'きしゃ', 'がっこう', 'コーヒー'].map(w => Modes.lastKana(Romaji.toHira(w))).join(',')));
  out.push('shiritori index kana=' + await p.evaluate(() => Modes.shiri().size) + ' words=' + await p.evaluate(() => [...Modes.shiri().values()].reduce((a, x) => a + x.length, 0)));
  // しりとり: 正しいカードを選んで打つ
  await p.evaluate(() => Screens.startMode('shiritori', {})); await p.waitForTimeout(2400);
  let ok = 0;
  for (let r = 0; r < 12; r++) {
    const word = await p.evaluate(() => { const need = document.querySelector('.shiri-need b').textContent; const c = [...document.querySelectorAll('.shiri-card')].find(n => n.querySelector('.shiri-first').textContent === need && !/n$/.test(n.querySelector('.tag-r').textContent)); const any = [...document.querySelectorAll('.shiri-card')].find(n => n.querySelector('.shiri-first').textContent === need); const card = c || any; return card ? card.querySelector('.tag-r').textContent : ''; });
    if (!word) break;
    await p.keyboard.type(word, { delay: 15 }); await p.waitForTimeout(120); ok++;
  }
  const chain = await p.evaluate(() => document.querySelector('.hud-chain .hud-v').textContent);
  out.push(`shiritori typed ${ok} correct cards → chain=${chain} msg="${await p.textContent('.shiri-msg')}"`);
  await p.screenshot({ path: 'tests/shots/N-shiritori.png' });
  // 間違ったカード
  const before = await p.evaluate(() => document.querySelector('.hud-hp .hud-v').textContent);
  const wrong = await p.evaluate(() => { const need = document.querySelector('.shiri-need b').textContent; const c = [...document.querySelectorAll('.shiri-card')].find(n => n.querySelector('.shiri-first').textContent !== need); return c ? c.querySelector('.tag-r').textContent : ''; });
  await p.keyboard.type(wrong, { delay: 15 }); await p.waitForTimeout(150);
  out.push(`wrong card: hearts ${before} → ${await p.evaluate(() => { const h = document.querySelector('.hud-hp .hud-v'); return h ? h.textContent + ' msg=' + document.querySelector('.shiri-msg').textContent : 'ゲームオーバー（ハート0）'; })}`);
  if (!(await p.$('.results'))) { await p.keyboard.press('Escape'); await p.waitForTimeout(100); await p.click('.pause-box .ghost'); await p.waitForTimeout(300); }
  out.push('shiritori result: ' + (await p.$('.results') ? await p.textContent('.results h1') : 'home'));
  // ストーリー第2部
  await p.evaluate(() => { UI.closeModal(); UI.show(Screens.storyMap); }); await p.waitForTimeout(200);
  out.push('story map nodes=' + await p.$$eval('.map-node', n => n.length) + ' open=' + await p.$$eval('.map-node.open', n => n.length) + ' note=' + await p.textContent('.storymap .note'));
  await p.screenshot({ path: 'tests/shots/N-map.png' });
  await p.click('.map-btn:has-text("9.")'); await p.waitForTimeout(2400);
  out.push('chapter9 bubble: ' + await p.textContent('.bubble'));
  for (let r = 0; r < 40 && !(await p.$('.results')); r++) await typeVisible(p, 20, { delay: 5 });
  out.push('chapter9 result: ' + (await p.$('.results') ? await p.textContent('.results h1') : 'none') + ' story=' + await p.evaluate(() => App.profile.story));
  // RPG: そうびが反映される
  await p.evaluate(() => { UI.closeModal(); App.profile.gear = { w: 3, s: 2 }; App.save(true); Screens.startMode('rpg', {}); }); await p.waitForTimeout(2400);
  out.push('rpg info: ' + await p.textContent('.rpg-info') + ' hearts=' + await p.textContent('.hp-hero'));
  await typeVisible(p, 30, { delay: 5 });
  await p.screenshot({ path: 'tests/shots/N-rpg.png' });
  // ずかん（28しゅ）
  await p.evaluate(() => { App.bus.emit('home'); UI.show(Screens.room, { tab: 'zukan' }); }); await p.waitForTimeout(200);
  out.push('zukan total=' + await p.$$eval('.zk', n => n.length));
  console.log(out.join('\n')); console.log('ERRORS: ' + (errs.join('\n') || 'none'));
  await b.close(); srv.close();
})();
