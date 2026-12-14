// 画面の E2E テスト（Playwright + システムの Google Chrome）。
//
//   PLAYWRIGHT=/path/to/node_modules/playwright-core node typinggame/web/test/e2e.mjs
//
// - web/ を自前の小さなサーバーで配る。typinggame/server/server.js があれば一時フォルダで起動し、
//   /api と /ws を中継する（サーバーは Origin=https://<TYPING_HOST> を求めるので、中継で書き換える）。
// - SHOTS=<フォルダ> を付けると、メニュー・プレイ・結果のスクリーンショットを保存する。
// - ONLY=name1,name2 で一部だけ回せる。
import http from 'node:http';
import https from 'node:https';
import { execFileSync } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB = path.resolve(HERE, '..');
const SERVER = path.resolve(WEB, '../server/server.js');
const SHOTS = process.env.SHOTS || '';
const ONLY = (process.env.ONLY || '').split(',').filter(Boolean);

async function loadPlaywright() {
  const tries = [process.env.PLAYWRIGHT, 'playwright-core', 'playwright'].filter(Boolean);
  for (const t of tries) {
    try {
      const spec = t.startsWith('/') ? pathToFileURL(path.join(t, fs.existsSync(path.join(t, 'index.mjs')) ? 'index.mjs' : 'index.js')).href : t;
      const m = await import(spec);
      return m.chromium || m.default?.chromium;
    } catch { /* 次 */ }
  }
  throw new Error('playwright-core が見つかりません（PLAYWRIGHT=… を指定）');
}

/* ---------- 配信と中継 ---------- */
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json', '.png': 'image/png' };
function startWeb(apiPort, { tls = null, port = 0 } = {}) {
  const handler = (req, res) => {
    const u = new URL(req.url, 'http://x');
    if (u.pathname.startsWith('/api/')) {
      if (!apiPort) { res.writeHead(404, { 'Content-Type': 'text/plain' }); return res.end('no api'); }
      const headers = { ...req.headers, host: 'localhost' };
      if (headers.origin) headers.origin = 'https://localhost';
      const p = http.request({ port: apiPort, host: '127.0.0.1', method: req.method, path: req.url, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
      p.on('error', () => { res.writeHead(502); res.end(); });
      return req.pipe(p);
    }
    let f = path.join(WEB, decodeURIComponent(u.pathname));
    if (!f.startsWith(WEB)) { res.writeHead(403); return res.end(); }
    if (u.pathname.endsWith('/')) f = path.join(f, 'index.html');
    fs.readFile(f, async (e, d) => {
      if (e) { res.writeHead(404); return res.end(); }
      // 本番のデプロイと同じく、sw.js にはいまのファイル一覧を入れて配る
      if (u.pathname === '/sw.js') d = (await import('./sw-files.mjs')).swWithFiles(d.toString('utf8'));
      res.writeHead(200, { 'Content-Type': TYPES[path.extname(f)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
      res.end(d);
    });
  };
  const srv = tls ? https.createServer(tls, handler) : http.createServer(handler);
  srv.on('upgrade', (req, sock) => {
    if (!apiPort) return sock.destroy();
    const up = net.connect(apiPort, '127.0.0.1', () => {
      const h = { ...req.headers, origin: 'https://localhost', host: 'localhost' };
      up.write(`${req.method} ${req.url} HTTP/1.1\r\n` + Object.entries(h).map(([k, v]) => `${k}: ${v}`).join('\r\n') + '\r\n\r\n');
      sock.pipe(up); up.pipe(sock);
    });
    up.on('error', () => sock.destroy()); sock.on('error', () => up.destroy());
  });
  return new Promise((r, j) => { srv.once('error', j); 
    // macOS は 1024 未満のポートを「全アドレス」でなら一般ユーザーでも開ける（127.0.0.1 指定だと EACCES）
    if (port) srv.listen(port, () => r({ srv, port: srv.address().port }));
    else srv.listen(0, '127.0.0.1', () => r({ srv, port: srv.address().port }));
  });
}

/** https://localhost（443）で配る。パスキーは Origin が https://localhost でないと通らないため */
async function startTlsWeb(apiPort) {
  try {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tg-tls-'));
    execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', path.join(dir, 'k.pem'), '-out', path.join(dir, 'c.pem'), '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], { stdio: 'ignore' });
    const tls = { key: fs.readFileSync(path.join(dir, 'k.pem')), cert: fs.readFileSync(path.join(dir, 'c.pem')) };
    fs.rmSync(dir, { recursive: true, force: true });
    return await startWeb(apiPort, { tls, port: 443 });
  } catch (e) { return { error: e.message }; }
}

async function startApi() {
  if (!fs.existsSync(SERVER)) return null;
  const port = 20000 + Math.floor(Math.random() * 20000);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tg-e2e-'));
  const child = spawn(process.execPath, [SERVER], { env: { ...process.env, PORT: String(port), TYPING_HOST: 'localhost', TYPING_DATA_DIR: dir }, stdio: ['ignore', 'pipe', 'pipe'] });
  for (let i = 0; i < 50; i++) {
    try { const r = await fetch(`http://127.0.0.1:${port}/api/me`); if (r.ok) return { child, port, dir }; } catch { /* まだ */ }
    await new Promise(r => setTimeout(r, 100));
  }
  child.kill();
  return null;
}

/* ---------- 小道具 ---------- */
const results = [];
async function test(name, fn) {
  if (ONLY.length && !ONLY.includes(name)) return;
  const t0 = Date.now();
  try { await fn(); results.push([name, 'ok', Date.now() - t0]); console.log(`ok   ${name} (${Date.now() - t0}ms)`); }
  catch (e) { results.push([name, 'FAIL', e.message]); console.log(`FAIL ${name}\n     ${e.stack?.split('\n').slice(0, 3).join('\n     ')}`); }
}
function assert(c, msg) { if (!c) throw new Error(msg || 'assert'); }

/** 画面の「次のキー」を見ながら本物のキー入力で打つ */
async function typeByGuide(page, maxKeys = 200, until = () => false, delay = 0) {
  for (let i = 0; i < maxKeys; i++) {
    if (await until()) return i;
    const k = await page.evaluate(() => {
      const e = document.querySelector('.kb-key.is-next[data-k]:not([data-k^="Shift"])');
      return e ? e.dataset.k : null;
    });
    if (k == null) return i;
    await page.keyboard.press(k === ' ' ? 'Space' : k);
    if (delay) await page.waitForTimeout(delay);
  }
  return maxKeys;
}

async function fresh(browser, { width = 1280, height = 860, grade, lang = 'ja', settings = {}, clock = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  page.errors = [];
  page.on('pageerror', e => page.errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) page.errors.push(m.text()); });
  if (clock) await page.clock.install();
  if (grade) {
    await page.addInitScript(([g, l, st]) => {
      if (sessionStorage.getItem('seeded')) return;
      sessionStorage.setItem('seeded', '1');
      const save = { v: 1, updatedAt: 1, profile: { name: 'テスト', grade: g, lang: l, avatar: 1 }, settings: { sound: false, ...st } };
      localStorage.setItem('tg.save.v1', JSON.stringify(save));
      localStorage.setItem('tg.glass.mode', JSON.stringify('full')); // ひょうじは えらび ずみ（きく ダイアログを 出さない）
    }, [grade, lang, settings]);
  }
  return { ctx, page };
}

async function shot(page, name) {
  if (!SHOTS) return;
  fs.mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(450);
  await page.screenshot({ path: path.join(SHOTS, name + '.png'), fullPage: true });
}

/* ---------- 本体 ---------- */
const chromium = await loadPlaywright();
const api = await startApi();
const web = await startWeb(api?.port);
const BASE = `http://localhost:${web.port}/`;
console.log(`web ${BASE}  api ${api ? api.port : '(なし)'}`);
const browser = await chromium.launch({ channel: 'chrome', headless: true });

try {
  await test('start-choose-grade', async () => {
    const { ctx, page } = await fresh(browser);
    await page.goto(BASE);
    await page.waitForSelector('.grade-btn');
    assert(await page.evaluate(() => location.hash) === '#/start', 'はじめは学年えらび');
    await page.click('.grade-btn[data-g="3"]');
    assert(await page.getAttribute('html', 'data-theme') === 'pop', '小3 はポップ');
    await page.fill('#start-name', 'たろう');
    await page.click('#start-go');
    await page.waitForSelector('.home');
    assert(await page.getAttribute('html', 'data-shell') === 'on', 'ホームでは タブが出る');
    assert((await page.$$('#tabbar .tab')).length === 4, 'タブは 4 つ');
    const save = await page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')));
    assert(save.profile.grade === 3 && save.profile.name === 'たろう', 'プロフィールが保存される');
    assert((await page.textContent('#user-chip')).includes('たろう'), 'ヘッダーに名前');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('theme-switching', async () => {
    const { ctx, page } = await fresh(browser, { grade: 1 });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home');
    assert(await page.getAttribute('html', 'data-theme') === 'pop', '小1 ポップ');
    await page.goto(BASE + '#/start');
    await page.click('.grade-btn[data-g="5"]');
    assert(await page.getAttribute('html', 'data-theme') === 'std', '小5 スタンダード');
    await page.click('.grade-btn[data-g="7"]');
    assert(await page.getAttribute('html', 'data-theme') === 'sty', '中学 スタイリッシュ');
    assert(await page.getAttribute('html', 'data-scheme') === 'dark', 'スタイリッシュは暗い');
    await page.click('#start-go');
    await page.goto(BASE + '#/settings');
    await page.click('.theme-pv[data-pv="pop"]');
    assert(await page.getAttribute('html', 'data-theme') === 'pop', '設定でポップに上書き');
    await page.click('.seg[aria-label="ちいさい"], .seg-btn[data-v="xl"]');
    assert(await page.getAttribute('html', 'data-fs') === 'xl', '文字の大きさ');
    await page.click('text=ハイコントラスト');
    assert(await page.getAttribute('html', 'data-contrast') === 'high', 'ハイコントラスト');
    await page.click('.theme-pv[data-pv="auto"]');
    assert(await page.getAttribute('html', 'data-theme') === 'sty', '自動に戻す');
    await ctx.close();
  });

  await test('practice-typing-real-keys', async () => {
    const { ctx, page } = await fresh(browser, { grade: 2 });
    await page.goto(BASE + '#/play?mode=practice');
    await page.waitForSelector('.wb-units .u');
    const before = await page.textContent('.hud-main .hud-v');
    assert(before.startsWith('0/'), '0 からはじまる');
    // 1 語ぶん打つ
    await typeByGuide(page, 80, async () => (await page.textContent('.hud-main .hud-v')).startsWith('1/'));
    assert((await page.textContent('.hud-main .hud-v')).startsWith('1/'), '1 語すすむ');
    // まちがいキー → ミスとしてかぞえ、すすまない
    await page.keyboard.press('q');
    await page.keyboard.press('q');
    const acc = await page.textContent('.hud-stat:last-child .hud-v');
    assert(acc !== '100%', 'ミスで正確さが下がる: ' + acc);
    // 修飾キーつき・リピートは無視
    await page.keyboard.down('Control'); await page.keyboard.press('a'); await page.keyboard.up('Control');
    await shot(page, 'pop-1280-play');
    assert(!page.errors.length, page.errors.join('\n'));
    await ctx.close();
  });

  await test('romaji-alternatives', async () => {
    const { ctx, page } = await fresh(browser, { grade: 2 });
    // さ行レッスン：さ・し・す… を「si」で打つ（shi でなく）
    await page.goto(BASE + '#/play?mode=lesson&id=kana-sa');
    await page.waitForSelector('.wb-units .u');
    const prog = () => page.textContent('.hud-main .hud-v');
    await page.keyboard.type('sa');
    assert((await prog()).startsWith('1/'), 'さ = sa');
    await page.keyboard.type('si');
    assert((await prog()).startsWith('2/'), 'し = si（訓令式）');
    await page.keyboard.type('su');
    await page.keyboard.type('se');
    await page.keyboard.type('so');
    assert((await prog()).startsWith('5/'), 'す・せ・そ');
    // すし: ヘボンで打ちはじめ「sus」→「hi」
    await page.keyboard.type('sushi');
    assert((await prog()).startsWith('6/'), 'すし = sushi');
    await ctx.close();
    // た行：ち = ti / chi、つ = tu / tsu
    const b = await fresh(browser, { grade: 2 });
    await b.page.goto(BASE + '#/play?mode=lesson&id=kana-ta');
    await b.page.waitForSelector('.wb-units .u');
    await b.page.keyboard.type('ta');
    await b.page.keyboard.type('ti');
    assert((await b.page.textContent('.hud-main .hud-v')).startsWith('2/'), 'ち = ti');
    await b.page.keyboard.type('tsu');
    assert((await b.page.textContent('.hud-main .hud-v')).startsWith('3/'), 'つ = tsu');
    // ローマ字ガイドが打った表記に追従する
    await b.page.keyboard.type('te');
    await b.page.keyboard.type('to');
    await b.page.keyboard.type('tak'); // たこ の途中
    const guide = await b.page.textContent('.wb-units');
    assert(/ta/.test(guide) && /k/.test(guide), 'ガイド表示: ' + guide);
    await b.ctx.close();
  });

  await test('ime-warning', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4 });
    await page.goto(BASE + '#/play?mode=practice');
    await page.waitForSelector('.wb-units .u');
    assert(await page.isHidden('.ime-hint'), 'はじめは出ない');
    await page.evaluate(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Process', keyCode: 229, isComposing: true, bubbles: true })));
    await page.waitForSelector('.ime-hint:not([hidden])', { timeout: 2000 });
    const txt = await page.textContent('.ime-hint');
    assert(txt.includes('英数入力'), 'おしらせの文: ' + txt);
    await ctx.close();
  });

  await test('time-attack-results', async () => {
    const { ctx, page } = await fresh(browser, { grade: 5, clock: true });
    await page.goto(BASE + '#/play?mode=timeattack');
    await page.waitForSelector('.wb-units .u');
    await page.keyboard.press('Space');            // カウントダウン
    await page.clock.runFor(3600);
    await page.waitForSelector('.stage.is-live');
    await typeByGuide(page, 30);
    await page.clock.runFor(61000);
    await page.waitForSelector('.result', { timeout: 5000 });
    const score = await page.textContent('.res-tile[data-k="acc"] .res-tile-v');
    assert(/%$/.test(score), '正確さが出る');
    assert(await page.isVisible('.medal'), 'ランクのメダル');
    assert(await page.$('.kb-heatmap'), 'ミスのヒートマップ');
    const live = await page.textContent('#live');
    assert(live.includes('スコア'), 'aria-live で読み上げ');
    const save = await page.evaluate(() => JSON.parse(localStorage.getItem('tg.save.v1')));
    assert(save.stats.best['timeattack:ja'], '自己ベストを保存');
    assert(save.stamps.length === 1 && save.badges.first, 'スタンプとバッジ');
    await ctx.close();
  });

  await test('english-mode', async () => {
    const { ctx, page } = await fresh(browser, { grade: 6, lang: 'en' });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.home');
    await page.click('.seg-btn[data-v="words"]');
    await page.click('#tabbar .tab[data-tab="games"]');
    await page.click('.tile[data-mode="practice"]');
    await page.waitForSelector('.wb-ascii .u');
    const meaning = await page.textContent('.wb-meaning');
    assert(meaning.trim().length > 0, '意味が出る');
    const word = await page.evaluate(() => [...document.querySelectorAll('.wb-units .u')].map(x => x.textContent).join(''));
    await page.keyboard.type(word.replace(/ /g, ' '));
    assert((await page.textContent('.hud-main .hud-v')).startsWith('1/'), '英単語を打てる: ' + word);
    await ctx.close();
  });

  await test('falling-and-pause', async () => {
    const { ctx, page } = await fresh(browser, { grade: 3, clock: true });
    await page.goto(BASE + '#/falling');
    await page.waitForSelector('.fall-field');
    await page.keyboard.press('Space');
    await page.clock.runFor(3500);
    await page.clock.runFor(1500);
    assert(await page.$('.fall-word.is-target'), '落ちてくることば');
    await page.evaluate(() => window.dispatchEvent(new Event('blur')));
    await page.waitForSelector('.overlay-pause:not([hidden])');
    await page.keyboard.press('Space');
    assert(await page.isHidden('.overlay-pause'), 'スペースで再開');
    await typeByGuide(page, 20);
    await page.clock.runFor(120000);
    await page.waitForSelector('.result', { timeout: 8000 });
    await ctx.close();
  });

  await test('cpu-battle', async () => {
    const { ctx, page } = await fresh(browser, { grade: 4 });
    await page.goto(BASE + '#/battle');
    await page.click('#cpu-go');
    await page.waitForSelector('.lane');
    assert((await page.$$('.lane')).length === 3, '自分＋CPU2');
    await page.waitForTimeout(3600);
    await typeByGuide(page, 400, async () => !!(await page.$('.podium')), 30);
    await page.waitForSelector('.podium', { timeout: 60000 });
    await ctx.close();
  });

  await test('mobile-notice', async () => {
    const ctx = await browser.newContext({ viewport: { width: 375, height: 760 }, hasTouch: true, isMobile: true });
    const page = await ctx.newPage();
    await page.addInitScript(() => { localStorage.setItem('tg.save.v1', JSON.stringify({ v: 1, profile: { grade: 2, lang: 'ja' }, settings: { sound: false } })); localStorage.setItem('tg.glass.mode', JSON.stringify('full')); });
    await page.goto(BASE + '#/menu');
    await page.waitForSelector('.notice-kb');
    const sw = await page.evaluate(() => document.documentElement.scrollWidth);
    assert(sw <= 375, '横スクロールしない: ' + sw);
    await page.goto(BASE + '#/ranking');
    await page.waitForSelector('.ranking');
    await ctx.close();
  });

  await test('narrow-320-no-overflow', async () => {
    for (const g of [1, 7]) {
      const { ctx, page } = await fresh(browser, { width: 320, height: 640, grade: g });
      for (const r of ['#/start', '#/menu', '#/play?mode=practice', '#/settings', '#/collection', '#/account', '#/account?tab=signup', '#/battle', '#/lessons']) {
        await page.goto(BASE + r);
        await page.waitForTimeout(250);
        const sw = await page.evaluate(() => document.documentElement.scrollWidth);
        assert(sw <= 320, `${r} 小${g}: 横幅 ${sw}`);
      }
      await ctx.close();
    }
  });

  /* ---------- 機能ごとの追加テスト（test/e2e/*.mjs。default export に道具を渡す） ---------- */
  const EXTRA = path.join(HERE, 'e2e');
  if (fs.existsSync(EXTRA)) {
    for (const f of fs.readdirSync(EXTRA).filter(x => x.endsWith('.mjs')).sort()) {
      const mod = await import(pathToFileURL(path.join(EXTRA, f)).href);
      await mod.default({ test, assert, fresh, typeByGuide, shot, browser, BASE, api, SHOTS });
    }
  }

  /* ---------- サーバーあり ---------- */
  if (api) {
    await test('account-signup-login-ranking', async () => {
      const { ctx, page } = await fresh(browser, { grade: 5, clock: true });
      await page.goto(BASE + '#/account?tab=signup');
      await page.waitForSelector('#su-id');
      await page.fill('#su-id', 'Test_Kun');
      await page.fill('#su-nick', 'テストくん');
      await page.selectOption('select[name="grade"]', '5');
      // 画面での確かめ: 短い・かんたん・2つがちがう
      const suErr = () => page.textContent('.form-error');
      await page.fill('#su-pass', 'abc'); await page.fill('#su-pass2', 'abc');
      await page.click('#su-submit');
      assert((await suErr()).includes('8〜64'), '短いパスワード: ' + await suErr());
      await page.fill('#su-pass', '12345678'); await page.fill('#su-pass2', '12345678');
      assert((await page.textContent('.pass-strength')).includes('弱い'), 'つよさのめやす');
      await page.click('#su-submit');
      assert((await suErr()).includes('簡単'), 'かんたんすぎる: ' + await suErr());
      await page.fill('#su-pass', 'ひみつのことば2026'); await page.fill('#su-pass2', 'ひみつのことば2027');
      await page.click('#su-submit');
      assert((await suErr()).includes('一致'), '確認ちがい: ' + await suErr());
      // みせる／かくす
      assert((await page.getAttribute('#su-pass', 'type')) === 'password');
      await page.click('.pass-toggle[data-for="su-pass"]');
      assert((await page.getAttribute('#su-pass', 'type')) === 'text', 'パスワードを見せる');
      await page.click('.pass-toggle[data-for="su-pass"]');
      assert((await page.getAttribute('#su-pass', 'type')) === 'password', 'パスワードを隠す');
      await page.fill('#su-pass2', 'ひみつのことば2026');
      await page.click('#su-submit');
      await page.waitForSelector('#memo-id');
      assert((await page.textContent('#memo-id')).trim() === 'test_kun', 'ユーザーID（小文字）');
      assert(!/\b\d{6}\b/.test(await page.textContent('.memo')), '6けたのコードは出ない');
      const recovery = (await page.textContent('#memo-recovery')).trim();
      assert(recovery.length >= 16, '復活用コード');
      assert(await page.isDisabled('#memo-next'), 'メモしたにチェックするまで次へ行けない');
      await page.check('#memo-ok');
      await page.click('#memo-next');
      await page.waitForSelector('#pk-create, .notice');
      await page.click('text=あとで');
      await page.waitForSelector('#logout');
      // タイムアタック → スコア送信 → ランキング
      await page.goto(BASE + '#/play?mode=timeattack');
      await page.waitForSelector('.wb-units .u');
      await page.keyboard.press('Space');
      await page.clock.runFor(3600);
      await typeByGuide(page, 60);
      await page.clock.runFor(61000);
      await page.waitForSelector('.result');
      await page.waitForFunction(() => /ランキング \d+位|ランキングに送信しました/.test(document.querySelector('.res-net')?.textContent || ''), null, { timeout: 5000 })
        .catch(async (e) => { throw new Error('res-net: ' + await page.textContent('.res-net') + ' / ' + e.message.split('\n')[0]); });
      await page.goto(BASE + '#/ranking?mode=timeattack&lang=ja&grade=5');
      await page.waitForSelector('table.table tr.is-me', { timeout: 5000 });
      // セーブ同期
      const r = await page.evaluate(async () => (await fetch('/api/save')).json());
      assert(r.rev >= 1 && r.save && r.save.stats, 'セーブがサーバーに: rev ' + r.rev);
      // ログアウト → ユーザーID ＋ パスワード
      await page.goto(BASE + '#/account');
      assert((await page.textContent('#me-id')).trim() === 'test_kun', 'マイページに ユーザーID');
      await page.click('#logout');
      await page.waitForSelector('#login-id');
      await page.fill('#login-id', 'TEST_KUN');
      await page.fill('#login-pass', 'ちがうちがうちがう');
      await page.click('#login-submit');
      await page.waitForFunction(() => [...document.querySelectorAll('.form-error')].some(e => e.textContent.includes('IDか パスワードが ちがう')));
      await page.fill('#login-pass', 'ひみつのことば2026');
      await page.click('#login-submit');
      await page.waitForSelector('#logout');
      // パスワードを かえる
      await page.fill('#pw-cur', 'まちがいまちがい');
      await page.fill('#pw-new', 'あたらしいパス2026');
      await page.fill('#pw-new2', 'あたらしいパス2026');
      await page.click('#pw-submit');
      await page.waitForFunction(() => [...document.querySelectorAll('.form-error')].some(e => e.textContent.includes('いまの パスワードが ちがう')));
      await page.fill('#pw-cur', 'ひみつのことば2026');
      await page.click('#pw-submit');
      await page.waitForFunction(() => document.querySelector('#pw-cur')?.value === '' && ![...document.querySelectorAll('.form-error')].some(e => e.textContent));
      await page.click('#logout');
      await page.fill('#login-id', 'test_kun');
      await page.fill('#login-pass', 'あたらしいパス2026');
      await page.click('#login-submit');
      await page.waitForSelector('#logout');
      // パスワードを わすれたとき（復活用コード）
      await page.click('#logout');
      await page.click('#forgot');
      await page.fill('#rc-id', 'test_kun');
      await page.fill('#rc-rec', recovery);
      await page.fill('#rc-pass', 'もどってきたパス99');
      await page.fill('#rc-pass2', 'もどってきたパス99');
      await page.click('#rc-submit');
      await page.waitForSelector('#memo-recovery');
      assert((await page.textContent('#memo-recovery')).trim() !== recovery, '新しい復活用コード');
      // ほかの人に ID は使えない
      const dup = await page.evaluate(async () => (await fetch('/api/signup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ loginId: 'test_kun', nick: 'まね', grade: 1, pass: 'manekko-2026' }) })).json());
      assert(dup.error === 'id-taken', 'ID の重複: ' + JSON.stringify(dup));
      assert(!page.errors.length, page.errors.join('\n'));
      await ctx.close();
    });

    await test('passkey-virtual-authenticator', async () => {
      // サーバーは Origin=https://<TYPING_HOST> を確かめるので、https://localhost（443・自己署名）で配って試す。
      const tw = await startTlsWeb(api.port);
      if (tw.error) { console.log('     skip: https://localhost:443 を開けない（' + tw.error + '）'); return; }
      const b2 = await chromium.launch({ channel: 'chrome', headless: true, args: ['--ignore-certificate-errors'] });
      try {
        const ctx = await b2.newContext({ ignoreHTTPSErrors: true });
        const page = await ctx.newPage();
        const cdp = await ctx.newCDPSession(page);
        await cdp.send('WebAuthn.enable');
        const { authenticatorId } = await cdp.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
        await page.addInitScript(() => { if (!localStorage.getItem('tg.save.v1')) localStorage.setItem('tg.save.v1', JSON.stringify({ v: 1, profile: { grade: 5, lang: 'ja' }, settings: { sound: false } })); localStorage.setItem('tg.glass.mode', JSON.stringify('full')); });
        await page.goto('https://localhost/#/account?tab=signup');
        await page.fill('#su-id', 'passkey_kun');
        await page.fill('#su-nick', 'パスキーくん');
        await page.fill('#su-pass', 'passkey-secret-1');
        await page.fill('#su-pass2', 'passkey-secret-1');
        await page.click('#su-submit');
        await page.check('#memo-ok');
        await page.click('#memo-next');
        await page.click('#pk-create');
        await page.waitForSelector('.pk-item .btn-danger', { timeout: 8000 });
        const n = (await cdp.send('WebAuthn.getCredentials', { authenticatorId })).credentials.length;
        assert(n === 1, '認証器に 1 つ');
        // ログアウト → 「パスキーでログイン」
        await page.evaluate(() => fetch('/api/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }));
        await cdp.send('WebAuthn.setAutomaticPresenceSimulation', { authenticatorId, enabled: false }); // 自動入力（conditional）を止める
        await page.goto('https://localhost/#/menu');
        await page.reload();
        await page.goto('https://localhost/#/account');
        await page.waitForSelector('#pk-login');
        await cdp.send('WebAuthn.setAutomaticPresenceSimulation', { authenticatorId, enabled: true });
        // 自動入力（conditional）で先にログインできて ボタンが消えることもある（どちらでも パスキーでログイン）
        await page.click('#pk-login', { timeout: 4000 }).catch(() => {});
        await page.waitForSelector('#logout', { timeout: 8000 });
        assert((await page.textContent('#user-chip')).includes('パスキーくん'), 'パスキーでログインできた');
        // パスキーを消す
        page.once('dialog', () => {});
        await page.click('.pk-item .btn-danger');
        await page.click('.dlg .btn-primary');
        await page.waitForFunction(() => !document.querySelector('.pk-item .btn-danger'));
        await ctx.close();
      } finally { await b2.close(); tw.srv.close(); }
    });

    await test('online-battle-two-pages', async () => {
      const A = await fresh(browser, { grade: 3 });
      const B = await fresh(browser, { grade: 6 });
      await A.page.goto(BASE + '#/battle');
      await A.page.click('#create-room');
      await A.page.waitForFunction(() => /^\d{4}-\d{2}$/.test(document.querySelector('#room-code')?.textContent || ''));
      const code = (await A.page.textContent('#room-code')).trim();
      await B.page.goto(BASE + '#/battle');
      await B.page.fill('#join-code', code.replace('-', ''));
      await B.page.click('#join-go');
      await B.page.waitForSelector('#room-ready');
      await A.page.waitForFunction(() => document.querySelectorAll('.player').length === 2);
      // まちがった番号は入れない
      const C = await fresh(browser, { grade: 2 });
      await C.page.goto(BASE + '#/battle');
      await C.page.fill('#join-code', code.slice(0, 5) + String((Number(code.slice(-1)) + 1) % 10));
      await C.page.click('#join-go');
      await C.page.waitForFunction(() => [...document.querySelectorAll('.form-error')].some(e => e.textContent.length > 0), null, { timeout: 8000 });
      await C.ctx.close();
      assert(await A.page.isDisabled('#room-start'), '準備前はスタートできない');
      await B.page.click('#room-ready');
      await A.page.waitForFunction(() => !document.querySelector('#room-start').disabled);
      await A.page.click('.seg-btn[data-v="5"]');
      await shot(A.page, 'battle-lobby');
      await A.page.click('#room-start');
      await Promise.all([A.page.waitForSelector('.lane'), B.page.waitForSelector('.lane')]);
      await B.page.click('.emote-btn >> nth=2');
      await A.page.waitForSelector('.lane-emote', { timeout: 3000 });
      await A.page.waitForTimeout(3500);
      await Promise.all([
        typeByGuide(A.page, 500, async () => !!(await A.page.$('.podium')), 30),
        typeByGuide(B.page, 500, async () => !!(await B.page.$('.podium')), 30),
      ]);
      await Promise.all([A.page.waitForSelector('.podium', { timeout: 20000 }), B.page.waitForSelector('.podium', { timeout: 20000 })]);
      await shot(B.page, 'battle-result');
      const rows = await A.page.$$eval('.podium-row', r => r.length);
      assert(rows === 2, '2 人の結果');
      // ホストがロビーへ → ゲストもロビーへ
      await A.page.click('#again');
      await B.page.waitForSelector('#room-ready');
      // ゲストが抜ける → ホストのロビーから消える
      await B.page.click('text=退出');
      await A.page.waitForFunction(() => document.querySelectorAll('.player').length === 1);
      await A.ctx.close(); await B.ctx.close();
    });
  }

  /* ---------- 学校まわり（おだい・クラス・授業用リンク・ランダム対戦・アカウント削除）: e2e-school.mjs ---------- */
  if (api) await (await import('./e2e-school.mjs')).default({ test, assert, fresh, browser, BASE, typeByGuide, shot });

  /* ---------- タイピングRPG・しりとり・オフライン（PWA）: e2e-play3.mjs ---------- */
  await (await import('./e2e-play3.mjs')).default({ test, assert, fresh, browser, BASE, typeByGuide, shot });

  /* ---------- スクリーンショット ---------- */
  if (SHOTS) {
    await test('screenshots', async () => {
      for (const [theme, g] of [['pop', 2], ['stylish', 7], ['standard', 5]]) {
        for (const w of [1280, 375]) {
          const { ctx, page } = await fresh(browser, { width: w, height: w > 500 ? 860 : 780, grade: g, clock: true });
          await page.goto(BASE + '#/start');
          await shot(page, `${theme}-${w}-start`);
          await page.goto(BASE + '#/menu');
          await shot(page, `${theme}-${w}-menu`);
          await page.goto(BASE + '#/play?mode=practice');
          await page.waitForSelector('.wb-units .u');
          await page.keyboard.press('x');
          await typeByGuide(page, 3);
          await shot(page, `${theme}-${w}-play`);
          await page.goto(BASE + '#/play?mode=timeattack');
          await page.waitForSelector('.wb-units .u');
          await page.keyboard.press('Space');
          await page.clock.runFor(3600);
          await typeByGuide(page, 40);
          await page.keyboard.press('q');
          await page.keyboard.press('z');
          await page.clock.runFor(61000);
          await page.waitForSelector('.result');
          await page.clock.runFor(2000);
          await shot(page, `${theme}-${w}-result`);
          await ctx.close();
        }
      }
      const { ctx, page } = await fresh(browser, { width: 1280, grade: 4, clock: true });
      await page.goto(BASE + '#/falling');
      await page.waitForSelector('.fall-field');
      await page.keyboard.press('Space');
      await page.clock.runFor(3500);
      await page.clock.runFor(6000);
      await shot(page, 'standard-1280-falling');
      await page.goto(BASE + '#/collection'); await shot(page, 'standard-1280-collection');
      await page.goto(BASE + '#/settings'); await shot(page, 'standard-1280-settings');
      await page.goto(BASE + '#/account'); await shot(page, 'standard-1280-account');
      await page.goto(BASE + '#/lessons'); await shot(page, 'standard-1280-lessons');
      await page.goto(BASE + '#/battle'); await shot(page, 'standard-1280-battle');
      await page.goto(BASE + '#/ranking'); await shot(page, 'standard-1280-ranking');
      await ctx.close();
    });
  }
} finally {
  await browser.close();
  web.srv.close();
  if (api) { api.child.kill(); await new Promise(r => setTimeout(r, 300)); try { fs.rmSync(api.dir, { recursive: true, force: true }); } catch { /* あとで消える */ } }
}

const failed = results.filter(r => r[1] !== 'ok');
console.log(`\n${results.length - failed.length}/${results.length} ok`);
process.exit(failed.length ? 1 : 0);
