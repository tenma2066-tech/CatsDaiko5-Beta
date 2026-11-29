const { serve, launch, typeVisible } = require('./helpers');
(async () => { const srv = await serve(8775); const b = await launch(); const ctx = await b.newContext({ viewport: { width: 1100, height: 820 } });
 await ctx.addInitScript(() => { try { localStorage.setItem('keypon.profile', JSON.stringify({ v: 3, tutorial: true, level: 12, stars: 240, items: ['theme_sky', 'hat_none', 'acc_none', 'color_coral', 'hat_crown', 'acc_scarf', 'color_mint', 'theme_forest'], pet: { kind: 'kirari', xp: 2400, stage: 3, name: 'ポコ', fed: 2, last: 0 }, zukan: { m_puni: 3, m_tsuno: 2, m_pochi: 1, m_hono: 4, m_kabo: 1 }, story: 3 })); localStorage.setItem('keypon.settings', JSON.stringify({ breakMin: 0 })); } catch (e) {} });
 const p = await ctx.newPage(); await p.goto('http://localhost:8775/'); await p.waitForTimeout(500);
 await p.evaluate(() => { Progress.equip(App.profile, 'hat_crown'); Progress.equip(App.profile, 'acc_scarf'); App.bus.emit('home'); }); await p.waitForTimeout(300);
 await p.screenshot({ path: 'tests/shots/S-home.png' });
 for (const [id, o, keys, wait] of [['monster', {}, 14, 5000], ['falling', {}, 6, 7000], ['treasure', {}, 9, 500], ['rpg', {}, 22, 300], ['race', { cpu: 2 }, 40, 300], ['boss', { boss: 'm_pochi' }, 30, 300], ['story', { chapter: 1 }, 30, 200], ['cpu', { cpu: 2 }, 30, 200]]) {
   await p.evaluate(([id, o]) => Screens.startMode(id, o), [id, o]); await p.waitForTimeout(2400);
   await typeVisible(p, keys, { delay: 60 }); await p.waitForTimeout(wait);
   await p.screenshot({ path: `tests/shots/S-${id}.png` });
   await p.evaluate(() => App.bus.emit('home'));
 }
 await p.evaluate(() => UI.show(Screens.room, { tab: 'pet' })); await p.waitForTimeout(200); await p.screenshot({ path: 'tests/shots/S-pet.png' });
 await p.evaluate(() => UI.show(Screens.room, { tab: 'zukan' })); await p.waitForTimeout(200); await p.screenshot({ path: 'tests/shots/S-zukan.png' });
 await p.evaluate(() => UI.show(Screens.storyMap)); await p.waitForTimeout(200); await p.screenshot({ path: 'tests/shots/S-map.png' });
 await b.close(); srv.close(); })();
