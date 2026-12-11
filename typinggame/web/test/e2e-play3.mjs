// E2E：タイピングRPG・しりとりタイピング・オフライン（PWA）。e2e.mjs から呼ばれる。
export default async function ({ test, assert, fresh, browser, BASE, typeByGuide, shot }) {
  /** セーブに RPG の進み具合を足す（fresh の あと・最初の 1 回だけ） */
  async function seedRpg(page, rpg) {
    await page.addInitScript((r) => {
      if (sessionStorage.getItem('seeded-rpg')) return;
      sessionStorage.setItem('seeded-rpg', '1');
      const s = JSON.parse(localStorage.getItem('tg.save.v1') || '{}');
      s.rpg = r;
      localStorage.setItem('tg.save.v1', JSON.stringify(s));
    }, rpg);
  }
  const save = (page) => page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')));
  const hpNow = (page) => page.$eval('.rpg-bar-hp', e => Number(e.getAttribute('aria-valuenow')));

  await test('rpg-map-story-and-clear', async () => {
    const { ctx, page } = await fresh(browser, { grade: 2 });
    await page.goto(BASE + '#/menu');
    await page.click('.card[data-mode="rpg"]');
    await page.waitForSelector('.rpg-map');
    // はじめての章は おはなしが出る
    await page.waitForSelector('.rpg-talk');
    assert((await page.textContent('.rpg-talk-text')).length > 4, 'おはなしの文');
    await shot(page, 'pop-1280-rpg-talk');
    for (let i = 0; i < 6 && await page.$('.rpg-talk'); i++) await page.keyboard.press('Enter');
    assert(!(await page.$('.rpg-talk')), 'おはなしを とじた');
    assert((await page.$$('.rpg-node')).length === 4, '1章は 4 ステージ');
    assert(!(await page.isDisabled('.rpg-node[data-stage="1-1"]')), '1-1 は あいている');
    assert(await page.isDisabled('.rpg-node[data-stage="1-2"]'), '1-2 は まだ');
    assert(await page.isDisabled('.rpg-tab[data-ch="2"]'), '2章は まだ');
    await shot(page, 'pop-1280-rpg-map');
    // 1-1 を クリアする
    await page.click('#rpg-go');
    await page.waitForSelector('.rpg-battle[data-stage="1-1"]');
    await page.keyboard.press('Space');
    await page.waitForSelector('.rpg-stage.is-live', { timeout: 6000 });
    await typeByGuide(page, 900, async () => !!(await page.$('.rpg-res.is-win')), 5);
    await page.waitForSelector('.rpg-res.is-win', { timeout: 8000 });
    await shot(page, 'pop-1280-rpg-win');
    const s = await save(page);
    assert(s.rpg && s.rpg.stars['1-1'] >= 1, 'ほしを保存: ' + JSON.stringify(s.rpg));
    assert(s.rpg.exp > 0 || s.rpg.lv > 1, 'EXP をもらった');
    assert(s.rpg.items.heal >= 2, 'はじめての クリアで げんきのみ');
    assert(s.stats.modes.rpg >= 1, 'あそんだ記録');
    // つぎの ステージへ
    await page.click('#rpg-next');
    await page.waitForSelector('.rpg-battle[data-stage="1-2"]');
    await page.goto(BASE + '#/rpg');
    await page.waitForSelector('.rpg-map');
    assert(!(await page.isDisabled('.rpg-node[data-stage="1-2"]')), '1-2 が あいた');
    // まだ入れない ステージは マップへ もどされる
    await page.goto(BASE + '#/rpg?stage=2-1');
    await page.waitForSelector('.rpg-map');
    assert(!(await page.$('.rpg-battle')), 'ロック中の ステージには 入れない');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('rpg-enemy-attack-pause-items', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4, clock: true });
    await seedRpg(page, { seen: { in1: 1 }, items: { heal: 2, shield: 1 } });
    await page.goto(BASE + '#/rpg?stage=1-1');
    await page.waitForSelector('#rpg-start');
    await page.keyboard.press('Space');
    await page.clock.runFor(3600);
    await page.waitForSelector('.rpg-stage.is-live');
    const full = await hpNow(page);
    await page.clock.runFor(7000); // 小4 は 6.5 びょうごとに こうげき
    const hurt = await hpNow(page);
    assert(hurt < full, `てきの こうげきで HP が へる ${full} → ${hurt}`);
    // げんきのみ（1）
    await page.keyboard.press('1');
    assert(await hpNow(page) > hurt, 'げんきのみで かいふく');
    assert((await save(page)).rpg.items.heal === 1, 'アイテムが へる');
    // まもりのは（2）→ つぎの こうげきを ふせぐ
    await page.keyboard.press('2');
    assert(await page.isVisible('.rpg-shield'), 'まもりの まく');
    const before = await hpNow(page);
    await page.clock.runFor(7000);
    assert(await hpNow(page) === before, 'まもりのはで ふせいだ');
    assert(await page.isHidden('.rpg-shield'), 'まくは 1かいで きえる');
    // よそ見（blur）で とまる
    await page.evaluate(() => window.dispatchEvent(new Event('blur')));
    await page.waitForSelector('.overlay-pause:not([hidden])');
    const paused = await hpNow(page);
    await page.clock.runFor(30000);
    assert(await hpNow(page) === paused, 'ひとやすみ中は こうげきされない');
    await page.keyboard.press('Space');
    assert(await page.isHidden('.overlay-pause'), 'スペースで さいかい');
    // ほうっておくと まける → やさしい メッセージ
    await page.clock.runFor(100000);
    await page.waitForSelector('.rpg-res.is-lose', { timeout: 5000 });
    assert((await page.textContent('.rpg-res.is-lose')).includes('EXP'), 'EXP は のこると つたえる');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('rpg-boss-barrier', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4, clock: true, settings: { theme: 'sty' } });
    await seedRpg(page, { seen: { in1: 1 }, stars: { '1-1': 3, '1-2': 3, '1-3': 3 } });
    await page.goto(BASE + '#/rpg?stage=1-4');
    await page.waitForSelector('#rpg-start');
    await page.keyboard.press('Space');
    await page.clock.runFor(3600);
    await page.waitForSelector('.rpg-foe .mo-boss');
    // 2かいめの こうどうで バリア
    for (let i = 0; i < 30 && await page.isHidden('.rpg-barrier'); i++) await page.clock.runFor(500);
    assert(await page.isVisible('.rpg-barrier'), 'ボスが バリアを はる');
    assert(await page.isVisible('.rpg-btimer'), 'バリアことばの タイマー');
    await shot(page, 'sty-1280-rpg-barrier');
    await typeByGuide(page, 60, async () => await page.isHidden('.rpg-barrier'));
    assert(await page.isHidden('.rpg-barrier'), 'じかんない に うって バリアを こわした');
    assert((await page.textContent('.rpg-foe-tag')).includes('こわ') || (await page.textContent('.rpg-foe-tag')).includes('壊'), 'こわした おしらせ');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('rpg-english-and-375', async () => {
    const { ctx, page } = await fresh(browser, { grade: 6, lang: 'en', width: 375, height: 780 });
    await seedRpg(page, { seen: { in1: 1 } });
    await page.goto(BASE + '#/rpg');
    await page.waitForSelector('.rpg-map');
    let sw = await page.evaluate(() => document.documentElement.scrollWidth);
    assert(sw <= 375, 'マップ 横スクロールなし: ' + sw);
    await shot(page, 'std-375-rpg-map');
    await page.goto(BASE + '#/rpg?stage=1-1');
    await page.waitForSelector('#rpg-start');
    await page.keyboard.press('Space');
    await page.waitForSelector('.rpg-stage.is-live', { timeout: 6000 });
    const word = await page.evaluate(() => [...document.querySelectorAll('.wb-units .u')].map(x => x.textContent).join(''));
    assert(/^[a-z]+$/i.test(word), '英単語: ' + word);
    await typeByGuide(page, 40);
    sw = await page.evaluate(() => document.documentElement.scrollWidth);
    assert(sw <= 375, 'バトル 横スクロールなし: ' + sw);
    await shot(page, 'std-375-rpg-battle');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('play3-narrow-320', async () => {
    for (const g of [1, 7]) {
      const { ctx, page } = await fresh(browser, { width: 320, height: 640, grade: g });
      await seedRpg(page, { seen: { in1: 1 } });
      for (const r of ['#/rpg', '#/rpg?stage=1-1', '#/shiritori']) {
        await page.goto(BASE + r);
        await page.waitForTimeout(300);
        const sw = await page.evaluate(() => document.documentElement.scrollWidth);
        assert(sw <= 320, `${r} 小${g}: 横幅 ${sw}`);
      }
      await ctx.close();
    }
  });

  /* ---------- しりとり ---------- */
  async function playSafeTurn(page) {
    await page.waitForSelector('.shiri-cand[data-safe="1"]', { timeout: 8000 });
    const { i, r } = await page.$$eval('.shiri-cand', els => { const i = els.findIndex(e => e.dataset.safe === '1'); return { i, r: els[i].dataset.r }; });
    await page.keyboard.press(String(i + 1));
    for (const c of r) await page.keyboard.press(c === '-' ? 'Minus' : c);
  }

  await test('shiritori-ja', async () => {
    const { ctx, page } = await fresh(browser, { grade: 2 });
    await page.goto(BASE + '#/menu');
    await page.click('.card[data-mode="shiritori"]');
    await page.waitForSelector('#shiri-start');
    await page.keyboard.press('Space');
    await page.waitForSelector('.shiri-cand');
    assert((await page.textContent('.shiri-need-k')).trim() === 'り', 'しりとり の つぎは り');
    const n = (await page.$$('.shiri-cand')).length;
    assert(n >= 1 && n <= 3, 'こうほは 3つまで: ' + n);
    const first = await page.$$eval('.shiri-cand', els => els.map(e => e.dataset.k));
    assert(first.every(k => k.startsWith('り')), 'こうほは り から: ' + first);
    // まちがった キーは ミス・すすまない
    await page.keyboard.press('q');
    await playSafeTurn(page);
    await page.waitForFunction(() => document.querySelector('.hud-main .hud-v').textContent === '1');
    // CPU が つないで、また じぶんの ばん
    await page.waitForFunction(() => document.querySelectorAll('.shiri-link').length >= 3, null, { timeout: 8000 });
    await playSafeTurn(page);
    await page.waitForFunction(() => document.querySelector('.hud-main .hud-v').textContent === '2');
    await shot(page, 'pop-1280-shiritori');
    const links = await page.$$eval('.shiri-link', els => els.length);
    assert(links >= 4, 'くさりが のびる');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('shiritori-n-and-timeout', async () => {
    // 「ん」で おわる ことばを えらぶと おしまい（Math.random を小さくして かならず まぜる）
    const a = await fresh(browser, { grade: 3 });
    await a.page.addInitScript(() => { Math.random = () => 0.05; });
    await a.page.goto(BASE + '#/shiritori');
    await a.page.waitForSelector('#shiri-start');
    await a.page.keyboard.press('Space');
    let picked = false;
    for (let turn = 0; turn < 12 && !picked; turn++) {
      await a.page.waitForSelector('.shiri-cand', { timeout: 8000 });
      const trap = await a.page.$$eval('.shiri-cand', els => { const i = els.findIndex(e => e.dataset.safe === '0'); return i < 0 ? null : { i, r: els[i].dataset.r }; });
      if (trap) {
        await a.page.keyboard.press(String(trap.i + 1));
        for (const c of trap.r) await a.page.keyboard.press(c === '-' ? 'Minus' : c);
        picked = true;
      } else {
        await playSafeTurn(a.page);
        await a.page.waitForFunction((n) => document.querySelectorAll('.shiri-link').length >= n, (turn + 1) * 2 + 1, { timeout: 8000 });
      }
    }
    assert(picked, '「ん」の ことばが こうほに 出た');
    await a.page.waitForSelector('.shiri-end:not([hidden])');
    assert(await a.page.getAttribute('.shiri-end', 'data-why') === 'n', '「ん」で おわり');
    assert((await a.page.textContent('.shiri-end h2')).includes('ん'), 'やさしい おしらせ');
    await shot(a.page, 'pop-1280-shiritori-n');
    assert(!a.page.errors.length, a.page.errors.join('\n'));
    await a.ctx.close();

    // じかんぎれ（小7 は 10 びょう）
    const b = await fresh(browser, { grade: 7, clock: true });
    await b.page.goto(BASE + '#/shiritori');
    await b.page.waitForSelector('#shiri-start');
    await b.page.keyboard.press('Space');
    await b.page.waitForSelector('.shiri-cand');
    await b.page.clock.runFor(6000);
    await b.page.evaluate(() => window.dispatchEvent(new Event('blur')));
    await b.page.waitForSelector('.overlay-pause:not([hidden])');
    await b.page.clock.runFor(30000);
    assert(await b.page.isHidden('.shiri-end'), 'ひとやすみ中は じかんが へらない');
    await b.page.keyboard.press('Space');
    await b.page.clock.runFor(6000);
    await b.page.waitForSelector('.shiri-end:not([hidden])');
    assert(await b.page.getAttribute('.shiri-end', 'data-why') === 'time', 'じかんぎれ');
    await b.ctx.close();
  });

  await test('shiritori-en', async () => {
    const { ctx, page } = await fresh(browser, { grade: 6, lang: 'en', width: 375, height: 780 });
    await page.goto(BASE + '#/shiritori');
    await page.waitForSelector('#shiri-start');
    await page.keyboard.press('Space');
    await page.waitForSelector('.shiri-cand');
    const need = (await page.textContent('.shiri-need-k')).trim().toLowerCase();
    const ks = await page.$$eval('.shiri-cand', els => els.map(e => e.dataset.k));
    assert(ks.every(k => k[0] === need), `つぎの もじ ${need}: ${ks}`);
    await playSafeTurn(page);
    await page.waitForFunction(() => document.querySelector('.hud-main .hud-v').textContent === '1');
    const sw = await page.evaluate(() => document.documentElement.scrollWidth);
    assert(sw <= 375, '横スクロールなし: ' + sw);
    await shot(page, 'sty-375-shiritori-en');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  /* ---------- オフライン（PWA） ---------- */
  await test('pwa-offline', async () => {
    const { ctx, page } = await fresh(browser, { grade: 3 });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.cards-modes');
    // マニフェスト
    const mf = await page.evaluate(async () => (await fetch(document.querySelector('link[rel=manifest]').href)).json());
    assert(mf.name === 'タイピングゲーム' && mf.display === 'standalone', 'マニフェスト');
    const sizes = mf.icons.map(i => i.sizes + ':' + (i.purpose || 'any'));
    assert(sizes.includes('192x192:any') && sizes.includes('512x512:any') && sizes.includes('512x512:maskable'), 'アイコン: ' + sizes);
    for (const ic of mf.icons) {
      const ok = await page.evaluate(async (u) => (await fetch(new URL(u, new URL('assets/', location.href)))).ok, ic.src);
      assert(ok, 'アイコンが ある: ' + ic.src);
    }
    assert(await page.$('link[rel="apple-touch-icon"]') && await page.$('meta[name="apple-mobile-web-app-capable"]'), 'iOS の meta');
    // Service Worker が はいって、ページを うけもつまで まつ
    await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller, null, { timeout: 15000 });
    await page.waitForFunction(async () => {
      const ks = await caches.keys();
      if (!ks.length) return false;
      const c = await caches.open(ks[0]);
      return !!(await c.match('js/data/ja-g3.js')) && !!(await c.match('js/app/screens/play.js'));
    }, null, { timeout: 15000, polling: 300 });
    // /api は キャッシュしない
    const apiCached = await page.evaluate(async () => { for (const k of await caches.keys()) { const c = await caches.open(k); for (const r of await c.keys()) if (new URL(r.url).pathname.startsWith('/api/')) return true; } return false; });
    assert(!apiCached, '/api は キャッシュに入らない');
    // オフラインで よみこみなおしても あそべる
    await ctx.setOffline(true);
    await page.reload();
    await page.waitForSelector('.cards-modes', { timeout: 10000 });
    await page.goto(BASE + '#/play?mode=practice');
    await page.waitForSelector('.wb-units .u', { timeout: 10000 });
    assert(await page.evaluate(() => fetch('api/me?x=' + Date.now()).then(() => 'online', () => 'offline')) === 'offline', 'ほんとうに オフライン');
    assert(await page.evaluate(() => !!navigator.serviceWorker.controller), 'SW が うけもっている');
    await typeByGuide(page, 80, async () => (await page.textContent('.hud-main .hud-v')).startsWith('1/'));
    assert((await page.textContent('.hud-main .hud-v')).startsWith('1/'), 'オフラインでも れんしゅう できる');
    await page.goto(BASE + '#/rpg');
    await page.waitForSelector('.rpg-map', { timeout: 10000 });
    await ctx.setOffline(false);
    // あたらしい バージョンの おしらせ（見た目と ボタン）
    await page.evaluate(async () => (await import('./js/app/pwa.js')).showUpdate({ postMessage() { window.__skip = true; } }));
    await page.waitForSelector('.pwa-update');
    assert((await page.textContent('.pwa-update')).includes('あたらしい バージョン'), 'こうしんの おしらせ');
    await page.click('.pwa-update-go');
    assert(await page.evaluate(() => window.__skip === true), 'こうしんを おすと 新しい版に 切りかえを たのむ');
    page.errors = page.errors.filter(e => !/ERR_INTERNET_DISCONNECTED|Failed to fetch|NetworkError/.test(e));
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });
}
