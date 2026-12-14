// 追加機能の E2E：カレンダー・きせかえ／せいちょう・しょうごう・せいちょうグラフ・じぶんの もんだい・ローマ字ひょう・リスニング・メニューの区分け。
// e2e.mjs から default export が呼ばれる。FEATURE_SHOTS=<フォルダ> で画面写真も撮る。
import fs from 'node:fs';
import path from 'node:path';

const pad = (n) => String(n).padStart(2, '0');
const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const daysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return dayKey(d); };

/** fresh() のあとに セーブへ 追加の中身を入れる（はじめの 1 回だけ） */
async function seed(page, extra) {
  await page.addInitScript((x) => {
    if (sessionStorage.getItem('seeded-x')) return;
    sessionStorage.setItem('seeded-x', '1');
    const s = JSON.parse(localStorage.getItem('tg.save.v1') || '{}');
    const merge = (a, b) => { for (const [k, v] of Object.entries(b)) { if (v && typeof v === 'object' && !Array.isArray(v) && a[k] && typeof a[k] === 'object') merge(a[k], v); else a[k] = v; } return a; };
    localStorage.setItem('tg.save.v1', JSON.stringify(merge(s, x)));
  }, extra);
}

/** speechSynthesis の かわり（よんだ ことばを window.__spoken に ためる） */
async function stubSpeech(page, available = true) {
  await page.addInitScript((ok) => {
    window.__spoken = [];
    if (!ok) {
      Object.defineProperty(window, 'speechSynthesis', { value: undefined, configurable: true });
      Object.defineProperty(window, 'SpeechSynthesisUtterance', { value: undefined, configurable: true });
      return;
    }
    class U { constructor(t) { this.text = t; this.rate = 1; } }
    Object.defineProperty(window, 'SpeechSynthesisUtterance', { value: U, configurable: true });
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: { speak(u) { window.__spoken.push({ text: u.text, rate: u.rate, lang: u.lang }); }, cancel() {}, getVoices() { return [{ lang: 'en-US', name: 'Test Voice' }]; }, addEventListener() {} },
    });
  }, available);
}

const save = (page) => page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')));

export default async function features({ test, assert, fresh, typeByGuide, browser, BASE }) {
  await test('menu-sections', async () => {
    const { ctx, page } = await fresh(browser, { grade: 3 });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home');
    // 4 つの タブ（ホーム・あそぶ・きろく・マイページ）
    const tabs = await page.$$eval('#tabbar .tab', els => els.map(e => e.dataset.tab));
    assert(tabs.join() === 'home,games,records,me', '4 つの タブ: ' + tabs);
    assert(await page.getAttribute('#tabbar .tab[data-tab="home"]', 'aria-current') === 'page', 'ホームが えらばれている');
    assert(await page.getAttribute('.home-go', 'href') === '#/play?mode=practice', 'はじめは 自由練習');
    assert(!await page.$('.home-more, .home-sec, .tiles-picks'), 'ほかの あそび・おすすめは 出さない');
    assert(await page.$('.home-daily .daily-card') && await page.$('.home-today'), 'きょうの おだいと きろく');
    // ことば・もんだいの きりかえには 見える ラベル
    assert((await page.textContent('.home-opts')).includes('ことば'), 'ことばの ラベル');
    // あそぶ
    await page.click('#tabbar .tab[data-tab="games"]');
    await page.waitForSelector('.hub-games');
    const sections = await page.$$eval('.hub-games section.hub-sec', els => els.map(el => ({
      title: el.querySelector('.sec-h h2').textContent,
      modes: [...el.querySelectorAll('.tiles .tile, ul.rowlist > li > .tile-row')].map(a => a.dataset.mode).join(),
    })));
    assert(sections.map(s => s.title).join() === 'れんしゅう,ゲーム,どうぐ', 'あそぶの 見出し');
    assert(sections[0].modes === 'practice,lesson,weak', 'れんしゅうの 並び');
    assert(sections[1].modes === 'timeattack,falling,rpg,battle,shiritori,listen', 'ゲームの 並び');
    assert(sections[2].modes === 'mywords,romajitable' && await page.$('.hub-games ul.rowlist'), 'どうぐの 行');
    assert(!await page.$('.hub-games .tile-hero, .hub-games [data-mode="daily"]'), '大きなタイルと おだいは 出さない');
    // きろく
    await page.click('#tabbar .tab[data-tab="records"]');
    await page.waitForSelector('.hub-records');
    for (const r of ['titles', 'calendar', 'growth', 'collection', 'ranking']) assert(await page.$(`.hub-records .tile[data-rec="${r}"]`), 'きろく: ' + r);
    // マイページ
    await page.click('#tabbar .tab[data-tab="me"]');
    await page.waitForSelector('.hub-me');
    for (const r of ['dressup', 'grade', 'account', 'classes', 'settings']) assert(await page.$(`.hub-me .tile[data-mode="${r}"]`), 'マイページ: ' + r);
    // こまかい 画面の もどる は 親の タブへ
    await page.click('.hub-me .tile[data-mode="settings"]');
    await page.waitForSelector('.sc-back');
    assert(await page.getAttribute('#tabbar .tab[data-tab="me"]', 'aria-current') === 'page', 'せっていは マイページの なか');
    await page.click('.sc-back');
    await page.waitForSelector('.hub-me');
    // あそびの 画面では タブを かくす
    await page.goto(BASE + '#/play?mode=practice');
    await page.waitForSelector('.wb-units .u');
    assert(await page.getAttribute('#tabbar .tab[data-tab="games"]', 'aria-current') === 'page', '自由練習は あそぶの なか');
    assert(await page.getAttribute('html', 'data-shell') === 'off', 'プレイ中は タブを かくす');
    assert(await page.isHidden('#tabbar'), 'タブが 見えない');
    // ホームの キーピー → きせかえ
    await page.goto(BASE + '#/menu');
    await page.click('a.menu-hero-m');
    await page.waitForSelector('.dressup');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('practice-redirect', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5 });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home');
    await page.goto(BASE + '#/practice');
    await page.waitForSelector('.hub-games');
    assert(page.url() === BASE + '#/games', '古いリンクは あそぶへ');
    const titles = await page.$$eval('.hub-sec .sec-h h2', els => els.map(e => e.textContent));
    assert(titles.join() === '練習,ゲーム,ツール', '高学年の 見出し');
    await page.goBack();
    await page.waitForSelector('.home');
    await page.click('#tabbar .tab[data-tab="games"]');
    for (const id of ['lesson', 'mywords', 'romajitable']) {
      await page.click(`.hub-games .tile[data-mode="${id}"]`);
      await page.waitForSelector('.sc-back');
      assert(await page.getAttribute('#tabbar .tab[data-tab="games"]', 'aria-current') === 'page', id + ' は あそぶの なか');
      await page.click('.sc-back');
      await page.waitForSelector('.hub-games');
    }
    await page.click('#tabbar .tab[data-tab="home"]');
    assert(await page.getAttribute('.home-go', 'href') === '#/romajitable', 'どうぐも つづきから 開ける');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('home-continue', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5 });
    await page.goto(BASE + '#/games');
    await page.click('.tile[data-mode="timeattack"]');
    await page.waitForSelector('.wb-units .u');
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home-go');
    assert((await page.textContent('.home-go')).includes('タイムアタック'), 'つづきから: ' + await page.textContent('.home-go'));
    assert((await page.getAttribute('.home-go', 'href')) === '#/play?mode=timeattack', 'つづきからの 行き先');
    await ctx.close();
  });

  await test('calendar-streaks', async () => {
    const { ctx, page } = await fresh(browser, { grade: 2 });
    const diary = { [daysAgo(1)]: [12 * 60000, 900, 30, 3], [daysAgo(2)]: [4 * 60000, 300, 10, 1], [daysAgo(3)]: [60000, 50, 2, 1], [daysAgo(20)]: [5 * 60000, 400, 5, 2] };
    await seed(page, { diary, stamps: [daysAgo(20), daysAgo(3), daysAgo(2), daysAgo(1)] });
    await page.goto(BASE + '#/calendar');
    await page.waitForSelector('.cal-grid');
    const vals = await page.$$eval('.cal-stat-v', e => e.map(x => x.textContent));
    assert(vals[0] === '3' && vals[1] === '3', 'れんぞく 3・さいこう 3: ' + vals);
    const bubble = await page.textContent('.cal-hero .bubble');
    assert(/つづいてる|あそぼう/.test(bubble) && !/さぼ|だめ/.test(bubble), 'やさしい ことば: ' + bubble);
    const y1 = daysAgo(1);
    const sameMonth = y1.slice(0, 7) === dayKey(new Date()).slice(0, 7);
    if (!sameMonth) await page.click('.cal-head .btn-icon:first-child');
    await page.click(`.cal-cell[data-day="${y1}"]`);
    const det = await page.textContent('.cal-detail');
    assert(det.includes('12ふん') || det.includes('12ぷん'), '時間が出る: ' + det);
    assert(await page.$(`.cal-cell[data-day="${y1}"].is-on[data-lvl="3"]`), '10ぷん いじょうは こい スタンプ');
    assert(await page.isDisabled('.cal-next'), 'みらいの つきには すすまない');
    // あそぶと きょうの きろくが ふえる（ローマ字ひょうの「あ」の行）
    await page.goto(BASE + '#/play?mode=practice&list=row-a');
    await page.waitForSelector('.wb-units .u');
    await typeByGuide(page, 300, async () => !!(await page.$('.result')));
    await page.waitForSelector('.result');
    const s = await save(page);
    const today = dayKey(new Date());
    assert(Array.isArray(s.diary[today]) && s.diary[today][3] === 1 && s.diary[today][1] > 0, 'きょうの きろく: ' + JSON.stringify(s.diary[today]));
    assert(s.prog.row === 1, 'ローマ字ひょうから れんしゅう: ' + JSON.stringify(s.prog));
    await page.goto(BASE + '#/calendar');
    await page.waitForSelector(`.cal-cell[data-day="${today}"].is-on`);
    assert((await page.$$eval('.cal-stat-v', e => e[0].textContent)) === '4', 'きょうで 4にち れんぞく');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('dressup-growth-and-battle-look', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4 });
    await seed(page, { stats: { keys: 2500, plays: 12 } });
    await page.goto(BASE + '#/dressup');
    await page.waitForSelector('.du-grid');
    assert((await page.getAttribute('.du-preview svg.keepy', 'data-stage')) === '3', '2500うち で わかば（3だん）');
    assert(await page.isDisabled('.du-item[data-item="crown"]'), 'おうかんは まだ');
    await page.click('.du-item[data-item="cap"]');
    await page.click('.seg-btn[data-v="bg"]');
    await page.click('.du-item[data-item="sky"]');
    await page.click('.seg-btn[data-v="color"]');
    await page.click('.du-item[data-item="mint"]');
    const s = await save(page);
    assert(s.look.hat === 'cap' && s.look.bg === 'sky' && s.look.color === 'mint', 'きせかえを ほぞん: ' + JSON.stringify(s.look));
    assert(s.titles.fashion, 'しょうごう「おしゃれさん」');
    await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('称号')), null, { timeout: 3000 });
    assert(await page.$('#user-chip svg.keepy[data-stage="3"]'), 'ヘッダーにも きせかえ');
    // もういちど おすと はずれる
    await page.click('.seg-btn[data-v="hat"]');
    await page.click('.du-item[data-item="cap"]');
    assert(!(await save(page)).look.hat, 'ぼうしを はずす');
    await page.click('.du-item[data-item="cap"]');
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.menu-hero-m svg.keepy', { timeout: 3000 });
    // 対戦（CPU）でも 自分の すがた
    await page.goto(BASE + '#/battle');
    await page.click('#cpu-go');
    await page.waitForSelector('.lane');
    assert((await page.$$('.lane-av svg.keepy')).length === 1, 'レーンに 自分の きせかえ（CPU は ふつう）');
    // 対戦の lk の検査（壊れた値・知らないアイテム）
    const r = await page.evaluate(async () => {
      const L = await import('/js/app/looks.js');
      return { enc: L.encodeLook(L.savedLook()), bad: L.decodeLook('<script>.x.y.z.9'), unk: L.decodeLook('zzz.cap.nope.sky.9') };
    });
    assert(r.enc === 'mint.cap.-.sky.3', 'lk: ' + r.enc);
    assert(r.bad === null && r.unk.color === '' && r.unk.hat === 'cap' && r.unk.acc === '' && r.unk.stage === 5, 'lk の検査: ' + JSON.stringify(r));
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('titles-choose-and-toast', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5 });
    await seed(page, { stats: { plays: 0, keys: 1200, maxCombo: 120 }, prog: { perfect: 5, en: 10 } });
    await page.goto(BASE + '#/titles');
    await page.waitForSelector('.ti-grid');
    const n = await page.$$eval('.ti-item[data-title]', e => e.length);
    assert(n >= 20, 'しょうごう 20こ いじょう: ' + n);
    for (const id of ['nomiss', 'english', 'combo', 'k1']) assert(!(await page.isDisabled(`.ti-item[data-title="${id}"]`)), 'もっている: ' + id);
    assert(await page.isDisabled('.ti-item[data-title="champ"]'), 'まだの しょうごう');
    await page.click('.ti-item[data-title="nomiss"]');
    assert((await save(page)).titleSel === 'nomiss', 'えらんだ');
    await page.goto(BASE + '#/menu');
    assert((await page.textContent('.menu-hero .title-tag')).includes('ミスなし名人'), 'メニューに しょうごう');
    // あそんで あたらしい しょうごう → トースト
    await page.goto(BASE + '#/play?mode=practice&list=row-ka');
    await page.waitForSelector('.wb-units .u');
    await typeByGuide(page, 300, async () => !!(await page.$('.result')));
    await page.waitForSelector('.result');
    const s = await save(page);
    assert(s.titles.hello && s.titles.steady === undefined, 'はじめの いっぽ');
    await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('称号獲得')), null, { timeout: 6000 });
    assert((await page.textContent('.res-get')).includes('称号'), 'もらったもの に しょうごう');
    await ctx.close();
  });

  await test('growth-graph', async () => {
    const { ctx, page } = await fresh(browser, { grade: 6 });
    // 先週 100うち/ぷん → 今週 120うち/ぷん（20% アップ）
    const d = new Date(); const wd = (d.getDay() + 6) % 7; // 月曜からの日数
    const thisMon = daysAgo(wd), lastMon = daysAgo(wd + 7);
    await seed(page, { diary: { [lastMon]: [60000 * 5, 500, 25, 4], [thisMon]: [60000 * 5, 600, 12, 5] }, prog: { mb: { 'timeattack:ja': { cpm: 140, acc: 97.5, at: 1 }, 'listen:en': { cpm: 60, acc: 90, at: 1 } } } });
    await page.goto(BASE + '#/growth');
    await page.waitForSelector('.gr-chart');
    assert((await page.$$('.gr-chart')).length === 2, 'はやさ と せいかくさ の 2 まい');
    const msg = await page.textContent('.gr-msg');
    assert(msg.includes('20% アップ'), '先週より: ' + msg);
    const sum = await page.textContent('.gr-summary');
    assert(sum.includes('120') && sum.includes('%'), '文字の まとめ: ' + sum);
    assert((await page.getAttribute('.gr-cpm', 'role')) === 'img' && (await page.textContent('.gr-cpm title')).length > 0, 'グラフに 名前');
    assert((await page.$$('.gr-cpm .gr-pt')).length === 2, '点が 2 つ');
    const bests = await page.$$eval('.gr-best', e => e.map(x => x.textContent));
    assert(bests.length === 2 && bests[0].includes('140') && bests[1].includes('リスニング'), 'モードごとの ベスト: ' + bests);
    await page.click('.gr-details summary');
    assert((await page.$$('.gr-table tbody tr')).length === 2, 'ひょうでも 見られる');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('mywords-create-play-share', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5 });
    page.on('dialog', d => d.accept());
    await page.goto(BASE + '#/mywords');
    await page.waitForSelector('.mw-empty');
    await page.click('#mw-new');
    await page.fill('#mw-name', 'りかの ことば');
    await page.fill('#mw-text', '学校,がっこう\nりんご\n漢字だけ\nコーヒー,こーひー');
    await page.fill('#mw-one1', '理科');
    await page.fill('#mw-one2', 'りか');
    await page.click('#mw-add');
    const rep = await page.textContent('.mw-report');
    assert(rep.includes('4問') && rep.includes('漢字だけ'), 'チェック: ' + rep);
    await page.click('#mw-save');
    await page.waitForSelector('.mw-card');
    const s = await save(page);
    assert(s.mywords.length === 1 && s.mywords[0].items.length === 4 && s.mywords[0].items[0][0] === '学校', 'ほぞん: ' + JSON.stringify(s.mywords));
    // API（ほかの機能から使う）
    const api = await page.evaluate(async () => {
      const M = await import('/js/app/mywords.js');
      const l = M.getLists();
      return { n: l.length, one: M.getList(l[0].id)?.name, v: M.validateItems([{ t: 'ねこ', k: 'ねこ' }, { t: '犬', k: '犬' }, { t: '', k: '' }], 'ja'), en: M.validateItems([{ w: 'apple', m: 'りんご' }, { w: 'りんご' }], 'en') };
    });
    assert(api.n === 1 && api.one === 'りかの ことば', 'getLists/getList');
    assert(api.v.items.length === 1 && api.v.errors.length === 2 && api.en.items.length === 1 && api.en.errors.length === 1, 'validateItems: ' + JSON.stringify(api));
    // れんしゅう
    await page.click('.mw-card [data-act="practice"]');
    await page.waitForSelector('.wb-units .u');
    assert((await page.textContent('.hud-mode')).includes('りかの ことば'), 'リストの なまえ');
    assert((await page.textContent('.hud-main .hud-v')) === '0/4', '4もん');
    await typeByGuide(page, 80, async () => (await page.textContent('.hud-main .hud-v')).startsWith('1/'));
    // おちもの
    await page.goto(BASE + '#/mywords');
    await page.click('.mw-card [data-act="falling"]');
    await page.waitForSelector('.fall-field');
    // かきだし → 別の端末で よみこみ
    await page.goto(BASE + '#/mywords');
    await page.click('.mw-card [data-act="export"]');
    await page.waitForSelector('#mw-code');
    const code = await page.inputValue('#mw-code');
    assert(code.startsWith('TGW1.'), 'コード: ' + code.slice(0, 12));
    await ctx.close();
    const b = await fresh(browser, { grade: 2 });
    await b.page.goto(BASE + '#/mywords');
    await b.page.click('#mw-import');
    await b.page.fill('#mw-import-text', 'せんせいから: ' + code);
    await b.page.click('#mw-import-go');
    await b.page.waitForSelector('#mw-name');
    assert((await b.page.inputValue('#mw-name')) === 'りかの ことば', 'よみこんだ なまえ');
    await b.page.click('#mw-save');
    await b.page.waitForSelector('.mw-card');
    // けす
    await b.page.click('.mw-card [data-act="delete"]');
    await b.page.click('.dlg .btn-primary');
    await b.page.waitForSelector('.mw-empty');
    assert(!b.page.errors.length, b.page.errors.join('\n'));
    await b.ctx.close();
  });

  await test('romaji-table', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4 });
    await page.goto(BASE + '#/romajitable');
    await page.waitForSelector('.rt-row');
    for (const g of ['basic', 'dakuon', 'yoon', 'small', 'tsu', 'nn', 'gairai']) assert(await page.$(`.rt-group[data-group="${g}"]`), '区分け: ' + g);
    const shi = await page.$$eval('.rt-row[data-row="sa"] .rt-cell', cs => { const c = cs.find(x => x.querySelector('.rt-kana')?.textContent === 'し'); return [...c.querySelectorAll('.rt-sp')].map(s => s.className + ':' + s.textContent); });
    assert(shi.some(x => x.includes('is-hep') && x.endsWith(':shi')) && shi.some(x => x.includes('is-kun') && x.endsWith(':si')) && shi.some(x => x.endsWith(':ci')), 'し の つづり: ' + shi);
    const kka = await page.textContent('.rt-row[data-row="xtu"]');
    assert(kka.includes('kka') && kka.includes('xtu'), 'っ: ' + kka);
    await page.click('.rt-row[data-row="sa"]');
    await page.waitForSelector('.wb-units .u');
    assert((await page.textContent('.hud-mode')).includes('さ'), 'さ行の れんしゅう');
    await typeByGuide(page, 40, async () => (await page.textContent('.hud-main .hud-v')).startsWith('1/'));
    assert((await page.textContent('.hud-main .hud-v')).startsWith('1/'), 'すぐ うてる');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('listening-mode', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5, lang: 'en' });
    await stubSpeech(page, true);
    await page.goto(BASE + '#/listen');
    await page.waitForSelector('.ls-slots .ls-c');
    await page.waitForFunction(() => window.__spoken.length > 0);
    const first = await page.evaluate(() => window.__spoken[window.__spoken.length - 1]);
    assert(first.lang === 'en-US' && /^[A-Za-z'-]+$/.test(first.text), 'えいごで よむ: ' + JSON.stringify(first));
    const hidden = await page.$$eval('.ls-c', e => e.map(x => x.textContent).join(''));
    assert(hidden === '', 'もじは かくれている: ' + hidden);
    assert((await page.$$('.ls-c')).length === first.text.length, 'もじの かずは わかる');
    await page.keyboard.press('Enter');
    await page.click('.ls-slow');
    const slow = await page.evaluate(() => window.__spoken[window.__spoken.length - 1]);
    assert(slow.rate < 0.8, 'ゆっくり: ' + slow.rate);
    await page.keyboard.type(first.text);
    assert((await page.textContent('.hud-main .hud-v')).startsWith('1/'), '1 もん すすむ');
    assert((await page.textContent('.ls-prev')).includes(first.text), 'こたえを みせる');
    await page.waitForFunction((w) => window.__spoken.some(x => x.text !== w), first.text);
    await ctx.close();
    // よみあげが ない ブラウザ
    const b = await fresh(browser, { grade: 5, lang: 'en' });
    await stubSpeech(b.page, false);
    await b.page.goto(BASE + '#/listen');
    await b.page.waitForSelector('.ls-nov');
    const shown = await b.page.$$eval('.ls-c', e => e.map(x => x.textContent).join(''));
    assert(shown.length > 0, 'ことばを みせる');
    await b.page.keyboard.type(shown);
    assert((await b.page.textContent('.hud-main .hud-v')).startsWith('1/'), 'みて うてる');
    assert(!b.page.errors.length, b.page.errors.join('\n'));
    await b.ctx.close();
    // ふつうの 英語れんしゅうの「よみあげ」
    const c = await fresh(browser, { grade: 6, lang: 'en' });
    await stubSpeech(c.page, true);
    await c.page.goto(BASE + '#/play?mode=practice');
    await c.page.waitForSelector('.hud-speak');
    assert((await c.page.getAttribute('.hud-speak', 'aria-pressed')) === 'false', 'はじめは オフ');
    await c.page.click('.hud-speak');
    const word = await c.page.evaluate(() => [...document.querySelectorAll('.wb-units .u')].map(x => x.textContent).join(''));
    await c.page.waitForFunction((w) => window.__spoken.some(x => x.text === w), word);
    await c.ctx.close();
  });

  await test('glass-full-lite-light-and-tab-lens', async () => {
    const { ctx, page } = await fresh(browser, { width: 1280, height: 800, grade: 5 });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home-hero');
    const mode = () => page.evaluate(() => document.documentElement.dataset.glass);
    assert(['full', 'lite'].includes(await mode()), 'data-glass が 付く: ' + await mode());
    // 設定の「ひょうじ」で 軽量に、洗練に もどせる（この 端末だけに おぼえる）
    await page.goto(BASE + '#/settings');
    const local = () => page.evaluate(() => JSON.parse(localStorage.getItem('tg.glass.mode')));
    await page.click('.settings .glass-opt[data-glass-opt="lite"]');
    assert((await mode()) === 'lite' && (await local()) === 'lite', '軽量に なる');
    assert(await page.locator('.settings .glass-opt[data-glass-opt="lite"]').getAttribute('aria-checked') === 'true', '軽量が えらばれて いる');
    await page.click('.settings .glass-opt[data-glass-opt="full"]');
    assert((await mode()) === 'full' && (await local()) === 'full', '洗練に もどる');
    assert(!('glassLite' in (await page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')).settings))), 'セーブには 入れない');
    // くっきり みやすく の ときは いつも lite
    await page.locator('.sw', { hasText: /くっきり みやすく|ハイコントラスト/ }).click();
    assert((await mode()) === 'lite', 'lite に なる');
    await page.locator('.sw', { hasText: /くっきり みやすく|ハイコントラスト/ }).click();
    // full の ときだけ、ポインターで 光の 向きが かわる（遅い 端末あつかい なら とばす）
    await page.evaluate(() => { localStorage.removeItem('tg.glass.slow'); });
    await page.goto(BASE + '#/menu');
    await page.reload();
    await page.waitForSelector('.home-hero');
    if (await mode() === 'full') {
      const la = () => page.evaluate(() => document.documentElement.style.getPropertyValue('--la'));
      await page.mouse.move(100, 100); await page.waitForTimeout(80);
      const a = await la();
      await page.mouse.move(1100, 700); await page.waitForTimeout(80);
      const b = await la();
      assert(/deg$/.test(a) && /deg$/.test(b) && a !== b, `--la が ポインターで かわる: ${a} → ${b}`);
    }
    // タブの ガラスの粒：1 つだけ あり、画面を かえても 作り直さず 番号だけ かわる
    const lens = () => page.evaluate(() => { const n = document.querySelector('#tabbar'); const l = n.querySelectorAll('.tab-lens'); l[0].dataset.keep = l[0].dataset.keep || 'x'; return { n: l.length, i: n.style.getPropertyValue('--tab-i'), keep: l[0].dataset.keep, tabs: n.querySelectorAll('.tab').length }; });
    const l0 = await lens();
    assert(l0.n === 1 && l0.i === '0' && l0.tabs === 4, 'ホームで 粒は 0 番: ' + JSON.stringify(l0));
    await page.click('.tab[data-tab="records"]');
    await page.waitForSelector('.hub-records');
    const l1 = await lens();
    assert(l1.n === 1 && l1.i === '2' && l1.keep === 'x' && l1.tabs === 4, 'きろくで 粒は 2 番: ' + JSON.stringify(l1));
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('glass-choose-first', async () => {
    // はじめての 人：はじめの 画面の いちばん 上で えらぶ。えらぶと その場で かわる
    const a = await fresh(browser, { width: 1280, height: 860 });
    await a.page.goto(BASE);
    await a.page.waitForSelector('.start .glass-pick');
    const order = await a.page.evaluate(() => { const p = document.querySelector('.start-panel'); return [...p.children].findIndex(e => e.classList.contains('glass-pick')) < [...p.children].findIndex(e => e.classList.contains('grade-grid')); });
    assert(order, 'ひょうじ は 学年より 前');
    assert(await a.page.locator('.start .glass-opt-rec').count() === 1, 'おすすめ は 1 つ');
    await a.page.click('.start .glass-opt[data-glass-opt="lite"]');
    assert(await a.page.evaluate(() => document.documentElement.dataset.glass) === 'lite', 'その場で 軽量');
    await a.page.click('.grade-btn[data-g="4"]');
    await a.page.click('#start-go');
    await a.page.waitForSelector('.home-hero');
    assert(await a.page.evaluate(() => JSON.parse(localStorage.getItem('tg.glass.mode'))) === 'lite', '軽量を おぼえる');
    assert(await a.page.locator('dialog.dlg-glass').count() === 0, 'えらんだ 人には きかない');
    assert(!a.page.errors.length, a.page.errors.join('\n'));
    await a.ctx.close();
    // 前からの 人（まだ えらんで いない）：ホームで 1 回だけ きく
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const page = await ctx.newPage();
    page.errors = []; page.on('pageerror', e => page.errors.push(e.message));
    await page.addInitScript(() => { if (!localStorage.getItem('tg.save.v1')) localStorage.setItem('tg.save.v1', JSON.stringify({ v: 1, profile: { grade: 5, lang: 'ja' }, settings: { sound: false } })); });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('dialog.dlg-glass[open] .glass-pick');
    await page.click('dialog.dlg-glass .glass-opt[data-glass-opt="full"]');
    await page.click('dialog.dlg-glass .dlg-actions .btn-primary');
    await page.waitForSelector('dialog.dlg-glass', { state: 'detached' });
    assert(await page.evaluate(() => JSON.parse(localStorage.getItem('tg.glass.mode'))) === 'full', '洗練を おぼえる');
    await page.goto(BASE + '#/games'); await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home-hero');
    await page.waitForTimeout(200);
    assert(await page.locator('dialog.dlg-glass').count() === 0, '2 回目は きかない');
    // 前の 版で「かるい ひょうじ」に して いた 人は、きかずに 軽量
    const c2 = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const p2 = await c2.newPage();
    await p2.addInitScript(() => { if (!localStorage.getItem('tg.save.v1')) localStorage.setItem('tg.save.v1', JSON.stringify({ v: 1, profile: { grade: 5, lang: 'ja' }, settings: { sound: false, glassLite: true } })); });
    await p2.goto(BASE + '#/menu');
    await p2.waitForSelector('.home-hero');
    assert(await p2.evaluate(() => document.documentElement.dataset.glass) === 'lite' && await p2.locator('dialog.dlg-glass').count() === 0, '前の 設定を ひきつぐ');
    assert(!page.errors.length, page.errors.join('\n'));
    await c2.close(); await ctx.close();
  });

  await test('features-narrow-320', async () => {
    for (const g of [1, 7]) {
      const { ctx, page } = await fresh(browser, { width: 320, height: 640, grade: g });
      await seed(page, { stats: { keys: 9000 }, diary: { [daysAgo(1)]: [600000, 900, 30, 3] }, mywords: [{ id: 'Ltest', name: 'テスト', lang: 'ja', at: 1, items: [['がっこう', 'がっこう']] }] });
      for (const r of ['#/menu', '#/games', '#/calendar', '#/growth', '#/dressup', '#/titles', '#/mywords', '#/romajitable', '#/listen']) {
        await page.goto(BASE + r);
        await page.waitForTimeout(250);
        const sw = await page.evaluate(() => document.documentElement.scrollWidth);
        assert(sw <= 320, `${r} 小${g}: 横幅 ${sw}`);
      }
      assert(!page.errors.length, page.errors.join('\n'));
      await ctx.close();
    }
  });

  const DIR = process.env.FEATURE_SHOTS;
  if (DIR) {
    await test('features-screenshots', async () => {
      fs.mkdirSync(DIR, { recursive: true });
      const diary = {};
      for (let i = 0; i < 70; i++) if (i % 3 !== 2 || i < 6) diary[daysAgo(i)] = [60000 * (3 + (i * 7) % 14), Math.round(300 + (70 - i) * 12 + (i % 4) * 30), 10 + (i % 5) * 4, 1 + (i % 3)];
      const stamps = Object.keys(diary).sort();
      for (const [theme, g] of [['pop', 2], ['sty', 7]]) {
        for (const w of [1280, 375]) {
          const { ctx, page } = await fresh(browser, { width: w, height: w > 500 ? 860 : 780, grade: g, lang: 'ja' });
          await stubSpeech(page, true);
          await seed(page, {
            stats: { keys: 9200, plays: 60, maxCombo: 130 }, diary, stamps,
            look: { hat: 'wizard', acc: 'glasses', bg: 'stars', color: '' }, titles: { hello: 1, steady: 1, nomiss: 1 }, titleSel: 'nomiss',
            prog: { perfect: 6, en: 4, mb: { 'timeattack:ja': { cpm: 168, acc: 96.4, at: 1 }, 'practice:ja': { cpm: 120, acc: 98, at: 1 }, 'listen:en': { cpm: 64, acc: 91, at: 1 } } },
            mywords: [{ id: 'Lshot', name: 'りかの ことば', lang: 'ja', at: 1, items: [['学校', 'がっこう'], ['理科', 'りか'], ['実験', 'じっけん'], ['電池', 'でんち']] }, { id: 'Lshot2', name: 'My English', lang: 'en', at: 1, items: [['apple', 'りんご'], ['river', 'かわ']] }],
          });
          const snap = async (name) => { await page.waitForTimeout(500); await page.screenshot({ path: path.join(DIR, `${theme}-${w}-${name}.png`), fullPage: true }); };
          for (const r of ['menu', 'calendar', 'growth', 'dressup', 'titles', 'mywords', 'romajitable']) { await page.goto(BASE + '#/' + r); await snap(r); }
          await page.goto(BASE + '#/mywords'); await page.click('.mw-card [data-act="edit"]'); await snap('mywords-edit');
          await page.goto(BASE + '#/listen'); await page.waitForSelector('.ls-c'); await page.keyboard.press('Enter'); await snap('listen');
          await ctx.close();
        }
      }
    });
  }
}
