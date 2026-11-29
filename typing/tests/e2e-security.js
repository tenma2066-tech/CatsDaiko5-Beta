'use strict';
const { serve, launch, watch, typeVisible } = require('./helpers');
const fs = require('fs');
(async () => {
  const srv = await serve(8771);
  const browser = await launch();
  const out = []; const errs = [];
  const ctx = await browser.newContext({ viewport: { width: 1100, height: 850 }, acceptDownloads: true });
  await ctx.addInitScript(() => { window.__xss = 0; });
  const page = await ctx.newPage(); watch(page, errs);
  const csp = [];
  page.on('console', m => { if (/Content Security Policy|Refused/.test(m.text())) csp.push(m.text().slice(0, 80)); });
  // 1) URL ハッシュからの注入
  const payload = encodeURIComponent('<img src=x onerror="window.__xss=1">');
  await page.goto(`http://localhost:8771/#m=${payload}&g=${payload}&join=${payload}&t=60`);
  await page.waitForTimeout(600);
  out.push('hash injection: xss=' + await page.evaluate(() => window.__xss) + ' lesson=' + await page.evaluate(() => JSON.stringify(App.lesson)) + ' imgs=' + await page.$$eval('img', n => n.length));
  // 2) CSP: 動的なインラインスクリプト・eval は実行されない
  const r = await page.evaluate(() => {
    const s = document.createElement('script'); s.textContent = 'window.__xss=2'; document.body.appendChild(s);
    let ev = 'blocked'; try { eval('window.__xss=3'); ev = 'ran'; } catch (e) { ev = 'blocked'; }
    let fn = 'blocked'; try { new Function('window.__xss=4')(); fn = 'ran'; } catch (e) { fn = 'blocked'; }
    const d = document.createElement('div'); d.setAttribute('onclick', 'window.__xss=5'); document.body.appendChild(d); d.click();
    return { xss: window.__xss, eval: ev, fn };
  });
  try { await page.addScriptTag({ url: '/tests/probe/evalprobe.js' }); } catch (e) { csp.push('probe: ' + e.message.slice(0, 60)); }
  await page.waitForTimeout(200);
  out.push('CSP inline-script/handler injection: xss=' + (r.xss === 4 ? 'blocked (only DevTools-evaluated code ran)' : r.xss) + ' violations=' + csp.length + ' | same-origin script probe: ' + JSON.stringify(await page.evaluate(() => window.__probe)));
  // 3) 悪意のあるバックアップの読み込み
  await page.evaluate(() => { UI.closeModal(); UI.show(Screens.settings); });
  const evil = JSON.parse(await page.evaluate(() => Store.exportJSON(App.profile, App.settings)));
  evil.profile.nick = '<img src=x onerror="window.__xss=6">';
  evil.profile.title = '"><script>window.__xss=7</script>';
  evil.profile.items.push('javascript:alert(1)');
  evil.profile.level = 99; evil.profile.stars = 12345;
  evil.profile.ach = { a_first: 1, '__proto__': 5 };
  fs.writeFileSync('/tmp/evil.json', JSON.stringify(evil).replace('"ach":{', '"ach":{"constructor":{"prototype":{"x":1}},'));
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.click('button:has-text("バックアップを よみこむ")')]);
  await chooser.setFiles('/tmp/evil.json');
  await page.waitForTimeout(400);
  const modalTxt = await page.$('.modal') ? await page.textContent('.modal') : '';
  if (await page.$('.modal .primary')) await page.click('.modal .primary');
  await page.waitForTimeout(500);
  out.push('evil import: modal="' + modalTxt.slice(0, 20) + '" xss=' + await page.evaluate(() => window.__xss) + ' nick=' + JSON.stringify(await page.evaluate(() => App.profile.nick)) + ' level=' + await page.evaluate(() => App.profile.level) + ' items-ok=' + await page.evaluate(() => App.profile.items.every(i => /^[a-z0-9_]+$/.test(i))) + ' proto=' + await page.evaluate(() => ({}).x));
  // 4) 保存データ破損 → 復旧
  const p2 = await ctx.newPage(); watch(p2, errs, 'p2 ');
  await p2.addInitScript(() => { if (!sessionStorage.getItem('done')) { sessionStorage.setItem('done', '1'); localStorage.setItem('keypon.profile', '{"v":3,"level":'); localStorage.setItem('keypon.profile.bak', JSON.stringify({ v: 3, level: 7, tutorial: true })); } });
  await page.close();
  const page2 = p2; await page2.goto('http://localhost:8771/'); await page2.waitForTimeout(600);
  out.push('corrupt storage: toast=' + (await page2.$$eval('.toast', n => n.map(x => x.textContent).join('|'))).slice(0, 40) + ' level(from backup)=' + await page2.evaluate(() => App.profile.level));
  // 5) エクスポート（ダウンロード）が動く
  await page2.evaluate(() => { UI.closeModal(); UI.show(Screens.settings); });
  const [dl] = await Promise.all([page2.waitForEvent('download'), page2.click('button:has-text("きろくを CSVで ほぞん")')]);
  const csvPath = await dl.path(); const csv = fs.readFileSync(csvPath, 'utf8');
  out.push('csv export: ' + dl.suggestedFilename() + ' header=' + csv.split('\n')[0].slice(1, 40));
  const [dl2] = await Promise.all([page2.waitForEvent('download'), page2.click('button:has-text("バックアップを ほぞん")')]);
  const back = JSON.parse(fs.readFileSync(await dl2.path(), 'utf8'));
  out.push('json export: app=' + back.app + ' v=' + back.profile.v);
  console.log(out.join('\n'));
  console.log('ERRORS: ' + (errs.filter(e => !/Content Security Policy|Refused|EvalError|eval/.test(e)).join('\n') || 'none'));
  await browser.close(); srv.close();
})();
