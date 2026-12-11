// E2E（サーバーあり）：毎日のおだい・クラス／ダッシュボード／CSV・授業用リンク・ランダム対戦・アカウント削除とデータ。
// e2e.mjs から呼ばれる（ひとりでは動かない）。ONLY=daily-flow,class-dashboard-csv,... で一部だけ回せる。
import fs from 'node:fs';

export default async function schoolTests({ test, assert, fresh, browser, BASE, typeByGuide, shot }) {
  let seq = 0;
  const uniq = (p) => `${p}${Date.now().toString(36).slice(-4)}${++seq}`;
  /** 画面の中から API でアカウントを作って、読みこみなおす（ログイン状態になる） */
  async function signupVia(page, nick, grade = 3) {
    const loginId = uniq('e2e_');
    const r = await page.evaluate(async (b) => (await fetch('/api/signup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) })).json(),
      { loginId, nick, grade, pass: 'e2e-secret-2026' });
    assert(r.ok, 'signup: ' + JSON.stringify(r));
    await page.reload();
    return loginId;
  }
  const until = (page, sel) => async () => !!(await page.$(sel));

  await test('daily-flow', async () => {
    const A = await fresh(browser, { grade: 3 });
    const B = await fresh(browser, { grade: 4 });
    const { page } = A;
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.daily-card');
    assert((await page.$$('.daily-card .daily-dot.is-on')).length === 0, 'まだ 0 回');
    await page.click('.daily-card');
    await page.waitForSelector('#daily-go');
    // 同じ学年帯（小3・小4）は 同じことば
    await B.page.goto(BASE + '#/daily');
    await B.page.waitForSelector('.daily-word');
    const wa = await page.$$eval('.daily-word', e => e.map(x => x.textContent));
    const wb = await B.page.$$eval('.daily-word', e => e.map(x => x.textContent));
    assert(wa.length === 12 && JSON.stringify(wa) === JSON.stringify(wb), 'みんな同じことば: ' + wa.join('/') + ' | ' + wb.join('/'));
    await B.ctx.close();
    await shot(page, 'daily');
    // ログインなしで 1 回
    await page.click('#daily-go');
    await page.waitForSelector('.wb-units .u');
    await typeByGuide(page, 800, until(page, '.result'), 60);   // 人の速さ（1 分 1200 打より速いと サーバーが断る）
    await page.waitForSelector('.result');
    await page.waitForFunction(() => /のこり|残り|あと/.test(document.querySelector('.school-line')?.textContent || ''));
    // ログインして もう 1 回 → ランキング
    await signupVia(page, 'おだいくん', 3);
    await page.goto(BASE + '#/daily');
    await page.waitForSelector('.daily-try.is-on');
    await page.click('#daily-go');
    await page.waitForSelector('.wb-units .u');
    await typeByGuide(page, 800, until(page, '.result'), 60);   // 人の速さ（1 分 1200 打より速いと サーバーが断る）
    await page.waitForFunction(() => /位|い（/.test(document.querySelector('.school-line')?.textContent || ''), null, { timeout: 6000 })
      .catch(async () => { throw new Error('school-line: ' + await page.textContent('.school-line')); });
    const r = await page.evaluate(async () => {
      const d = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
      return (await fetch(`/api/daily?date=${d}&lang=ja&band=2`)).json();
    });
    assert(r.me && r.me.rank === 1 && r.rows[0].nick === 'おだいくん', 'おだいのランキング: ' + JSON.stringify(r));
    await page.goto(BASE + '#/daily');
    await page.waitForSelector('table.table tr.is-me');
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.daily-card');
    assert((await page.$$('.daily-card .daily-dot.is-on')).length === 2, 'メニューに 2 回');
    assert(!page.errors.length, page.errors.join('\n'));
    await A.ctx.close();
  });

  // クラス → 生徒が参加 → 練習 → ダッシュボード → CSV → 授業用リンク
  await test('class-dashboard-csv-task', async () => {
    const T = await fresh(browser, { grade: 5 });
    const S = await fresh(browser, { grade: 5, clock: true });
    await T.page.goto(BASE + '#/menu');
    await signupVia(T.page, 'たんにん', 5);
    await T.page.goto(BASE + '#/classes');
    await T.page.waitForSelector('#class-name');
    await T.page.fill('#class-name', '5年1組');
    await T.page.selectOption('#class-grade', '5');
    await T.page.click('#class-create');
    await T.page.waitForSelector('#class-code');
    const code = (await T.page.textContent('#class-code')).trim();
    assert(/^[A-Z2-9]{4}-[A-Z2-9]{4}$/.test(code), 'さんかコード: ' + code);
    await shot(T.page, 'teacher-empty');

    // 生徒：マイページでコードを入れる
    await S.page.goto(BASE + '#/menu');
    const sid = await signupVia(S.page, 'すもも', 5);
    await S.page.goto(BASE + '#/account');
    await S.page.waitForSelector('#class-join-code');
    await S.page.fill('#class-join-code', 'ZZZZZZZZ');
    await S.page.click('#class-join-go');
    await S.page.waitForFunction(() => [...document.querySelectorAll('.class-joined .form-error')].some(e => e.textContent));
    await S.page.fill('#class-join-code', code.replace('-', '').toLowerCase());
    await S.page.click('#class-join-go');
    await S.page.waitForSelector('.class-item');
    assert((await S.page.textContent('.class-item')).includes('5年1組'), 'クラスに はいった');
    // 生徒：れんしゅう 1 回（ログイン中は先生のダッシュボードに記録される）
    await S.page.goto(BASE + '#/play?mode=practice');
    await S.page.waitForSelector('.wb-units .u');
    const sent = S.page.waitForResponse(r => r.url().includes('/api/practice'), { timeout: 30000 });
    await S.page.keyboard.press('q');   // ミス 1 つ（にがてキー）
    await typeByGuide(S.page, 800, until(S.page, '.result'), 30);
    await S.page.waitForSelector('.result');
    const pr = await sent;
    assert(pr.status() === 200, 'れんしゅうの記録の送信: ' + pr.status() + ' ' + await pr.text());

    // 先生：ダッシュボード
    await T.page.reload();
    await T.page.waitForSelector('.teacher-table tbody tr');
    const row = await T.page.textContent('.teacher-table tbody tr');
    assert(row.includes('すもも') && row.includes(sid), 'ダッシュボードに 生徒: ' + row);
    const plays = await T.page.$eval('.teacher-table tbody tr td:nth-child(5)', e => e.textContent.trim());
    assert(plays === '1', '回数 1: ' + plays);
    await shot(T.page, 'teacher-dashboard');
    // CSV
    const [dl] = await Promise.all([T.page.waitForEvent('download'), T.page.click('#csv-students')]);
    const csv = fs.readFileSync(await dl.path(), 'utf8');
    assert(csv.charCodeAt(0) === 0xfeff && csv.includes('ニックネーム') && csv.includes('すもも') && csv.includes(sid), 'CSV: ' + csv.slice(0, 200));
    assert(/\.csv$/.test(dl.suggestedFilename()), 'ファイル名 ' + dl.suggestedFilename());

    // 授業用リンク：先生のことばリスト・1 分
    await T.page.click('.seg-btn[data-v="custom"]');
    await T.page.fill('#task-title', 'どうぶつ');
    await T.page.fill('#task-words', 'ねこ\nいぬ\n兎,うさぎ');
    await T.page.selectOption('#task-minutes', '1');
    await T.page.click('#task-create');
    await T.page.waitForSelector('#task-url');
    const url = (await T.page.textContent('#task-url')).trim();
    const id = /#\/task\?id=([A-Z0-9]{10})$/.exec(url)?.[1];
    assert(id, 'リンク: ' + url);

    // 生徒がリンクを開く → 1 分で自動でおわる → 先生にとどく
    await S.page.goto(BASE + '#/task?id=' + id);
    await S.page.waitForSelector('.task-role[data-role="member"]');
    await shot(S.page, 'task-intro');
    await S.page.click('#task-go');
    await S.page.waitForSelector('.wb-units .u');
    const words = await S.page.textContent('.stage');
    assert(/ねこ|いぬ|兎/.test(words), '先生のことばが出る: ' + words.slice(0, 80));
    await S.page.keyboard.press('Space');
    await S.page.clock.runFor(3600);
    await typeByGuide(S.page, 40);
    await S.page.clock.runFor(61000);
    await S.page.waitForSelector('.result');
    await S.page.waitForFunction(() => /とどいた|届きました/.test(document.querySelector('.school-line')?.textContent || ''), null, { timeout: 6000 })
      .catch(async () => { throw new Error('school-line: ' + await S.page.textContent('.school-line')); });
    await T.page.reload();
    await T.page.waitForSelector('.task-item');
    assert((await T.page.textContent('.task-item .task-count')).includes('1/1'), 'かだいの けっか 1/1');
    await T.page.click('.task-item summary');
    assert((await T.page.textContent('.task-results')).includes('すもも'), 'けっかに 名前');

    // ログインしていない人は れんしゅうだけ
    const G = await fresh(browser);
    await G.page.goto(BASE + '#/task?id=' + id);
    await G.page.waitForSelector('.task-role[data-role="guest"]');
    await G.page.click('#task-go');
    await G.page.waitForSelector('.wb-units .u');
    // ほかの人はダッシュボードを見られない
    const cid = new URL(T.page.url().replace('#/', '')).searchParams.get('id');
    const forbid = await S.page.evaluate(async (c) => (await fetch('/api/class/dashboard?id=' + c)).status, cid);
    assert(forbid === 403, '生徒はダッシュボードを見られない: ' + forbid);
    for (const p of [T.page, S.page, G.page]) assert(!p.errors.length, p.errors.join('\n'));
    await G.ctx.close(); await T.ctx.close(); await S.ctx.close();
  });

  await test('random-match-two-pages', async () => {
    const A = await fresh(browser, { grade: 3 });
    const B = await fresh(browser, { grade: 4 });
    await A.page.goto(BASE + '#/battle');
    await B.page.goto(BASE + '#/battle');
    await A.page.click('#random-go');
    await A.page.waitForFunction(() => /1/.test(document.querySelector('#random-count')?.textContent || ''));
    await shot(A.page, 'random-wait');
    await B.page.click('#random-go');
    // 2 人なら 8 秒まってから組む → 部屋主がそろったら自動スタート
    await Promise.all([A.page.waitForSelector('.lane', { timeout: 20000 }), B.page.waitForSelector('.lane', { timeout: 20000 })]);
    assert((await A.page.$$('.lane')).length === 2, '2 人のレース');
    await A.page.waitForTimeout(3500);
    await Promise.all([
      typeByGuide(A.page, 500, until(A.page, '.podium'), 30),
      typeByGuide(B.page, 500, until(B.page, '.podium'), 30),
    ]);
    await Promise.all([A.page.waitForSelector('.podium', { timeout: 20000 }), B.page.waitForSelector('.podium', { timeout: 20000 })]);
    assert(await A.page.$('#again-random'), 'もういちど さがす');
    await A.page.click('#again-random');
    await A.page.waitForSelector('#random-cancel');
    await A.page.click('#random-cancel');
    await A.page.waitForSelector('#random-go');
    for (const p of [A.page, B.page]) assert(!p.errors.length, p.errors.join('\n'));
    await A.ctx.close(); await B.ctx.close();
  });

  await test('school-narrow-320', async () => {
    const { ctx, page } = await fresh(browser, { width: 320, height: 700, grade: 2 });
    await page.goto(BASE + '#/menu');
    await signupVia(page, 'せまいくん', 2);
    const r = await page.evaluate(async () => (await fetch('/api/class/create', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'ほそながクラス', grade: 2 }) })).json());
    for (const hash of ['#/menu', '#/daily', '#/classes', '#/classrank', '#/account', '#/teacher?id=' + r.class.id, '#/battle']) {
      await page.goto(BASE + hash);
      await page.waitForTimeout(500);
      const w = await page.evaluate(() => document.documentElement.scrollWidth);
      assert(w <= 320, `${hash} が はみ出す: ${w}px`);
    }
    await shot(page, 'teacher-320');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('account-delete-export-import', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4 });
    await page.goto(BASE + '#/menu');
    const lid = await signupVia(page, 'けすくん', 4);
    await page.goto(BASE + '#/account');
    await page.waitForSelector('#export-data');
    await shot(page, 'mypage-school');
    // データを ダウンロード
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#export-data')]);
    const exp = JSON.parse(fs.readFileSync(await dl.path(), 'utf8'));
    assert(exp.format === 'typinggame-export' && exp.local && exp.server && exp.server.user.loginId === lid, '書き出し: ' + JSON.stringify(exp).slice(0, 200));
    // データを よみこむ（おかしいものは断る・正しいものはまぜる）
    await page.setInputFiles('#import-file', { name: 'bad.json', mimeType: 'application/json', buffer: Buffer.from('{"v":1,"profile":{},"stats":{"plays":-5}}') });
    await page.waitForSelector('.toast-bad');
    exp.local.stats.best['timeattack:ja'] = { score: 4321, cpm: 200, acc: 98.5, at: 1 };
    exp.local.stamps = ['2026-01-02'];
    exp.local.badges = { first: 1 };
    await page.setInputFiles('#import-file', { name: 'ok.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(exp)) });
    await page.click('.dlg .btn-primary');
    await page.waitForSelector('.toast-good');
    const save = await page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')));
    assert(save.stats.best['timeattack:ja'].score === 4321 && save.stamps.includes('2026-01-02') && save.badges.first, 'よみこみ: ' + JSON.stringify(save.stats.best));
    // アカウントを けす
    await page.click('.danger-zone summary');
    await page.fill('#del-pass', 'ちがうパスワード');
    await page.check('#del-sure');
    await page.click('#del-go');
    await page.waitForFunction(() => /ちがう/.test(document.querySelector('.danger-zone .form-error')?.textContent || ''));
    await page.fill('#del-pass', 'e2e-secret-2026');
    await page.click('#del-go');
    await page.waitForSelector('#login-id');
    const me = await page.evaluate(async () => (await fetch('/api/me')).json());
    assert(me.user === null, 'ログアウトされた');
    const login = await page.evaluate(async (l) => (await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ loginId: l, pass: 'e2e-secret-2026' }) })).status, lid);
    assert(login === 401, 'もうログインできない');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });
}
