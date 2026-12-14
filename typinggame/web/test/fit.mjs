// 窓の大きさへの対応を実ブラウザで測る（Playwright + システムの Google Chrome）。
//   PLAYWRIGHT=/path/to/node_modules/playwright-core node typinggame/web/test/fit.mjs [出力フォルダ] [shots]
// 窓の大きさ 16 通り × 学年 3 通り × 画面 で、
//  - あそぶ最中の画面が 1 画面に収まるか（高さ 560px 以上）／出題が最初に見えるか（それ未満）
//  - 横にはみ出さないか・キーが小さすぎないか・広い窓で中身が小さな島にならないか
// を調べ、だめな所があれば 1 で終わる。出力フォルダに report.txt / report.json（shots で画像も）。
import http from 'node:http'; import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
const HERE = path.dirname(fileURLToPath(import.meta.url));
async function loadPlaywright() {
  for (const t of [process.env.PLAYWRIGHT, 'playwright-core', 'playwright'].filter(Boolean)) {
    try { const m = await import(t.startsWith('/') ? pathToFileURL(path.join(t, fs.existsSync(path.join(t, 'index.mjs')) ? 'index.mjs' : 'index.js')).href : t); return m.chromium || m.default?.chromium; } catch { /* 次 */ }
  }
  throw new Error('playwright-core が見つかりません（PLAYWRIGHT=… を指定）');
}
const chromium = await loadPlaywright();
const WEB = path.resolve(HERE, '..'), OUT = process.argv[2] || fs.mkdtempSync(path.join(os.tmpdir(), 'tg-fit-')), SHOT = process.argv[3] === 'shots';
fs.mkdirSync(OUT, { recursive: true });
const T = { '.html':'text/html; charset=utf-8','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.webmanifest':'application/manifest+json' };
const srv = http.createServer((q,r)=>{ let p = decodeURIComponent(q.url.split('?')[0]); if (p==='/') p='/index.html'; const f = path.join(WEB,p); if(p==='/sw.js'||!f.startsWith(WEB)||!fs.existsSync(f)){r.writeHead(404);return r.end();} r.writeHead(200,{'content-type':T[path.extname(f)]||'application/octet-stream','cache-control':'no-store'}); fs.createReadStream(f).pipe(r); }).listen(0);
const base = `http://127.0.0.1:${srv.address().port}/`;
const VPS = [[2560,1440],[1920,1080],[1920,940],[1536,730],[1366,768],[1366,650],[1280,720],[1280,600],[1024,768],[1024,600],[900,600],[800,500],[768,1024],[844,390],[390,844],[320,568]];
// fit: あそぶ最中の画面（スクロールなしで 1 画面に収まってほしい）
const FIT = ['play?mode=practice','play?mode=timeattack','play?mode=weak','falling','listen','shiritori','rpg?stage=1-1'];
const FLOW = ['menu','games','records','me','lessons','settings','battle','daily','rpg','calendar','growth','dressup','titles','mywords','romajitable','ranking','collection','account','classes'];
// [学年, 明暗, 文字の大きさ, 問題の種類, あそび始めてから測る]
const GRADES = [[2,'light','m','words',false],[5,'light','m','words',false],[7,'auto','m','words',false],
  [5,'light','xl','sentences',false],[2,'light','l','sentences',true],[5,'dark','m','sentences',true],[7,'auto','m','words',true]];
const b = await chromium.launch({ channel: 'chrome' });
const rows = [];
for (const [w,hh] of VPS) for (const [g,sc,fs0,kind,started] of GRADES) {
  const extra = fs0 !== 'm' || kind !== 'words' || started; const tag = `g${g}${fs0 !== 'm' ? '-fs' + fs0 : ''}${kind !== 'words' ? '-文章' : ''}${started ? '-開始後' : ''}`;
  const ctx = await b.newContext({ viewport:{width:w,height:hh} });
  await ctx.addInitScript(([x, k]) => { localStorage.setItem('tg.save.v1', JSON.stringify(x)); localStorage.setItem('tg.kind.ja', JSON.stringify(k)); localStorage.setItem('tg.glass.mode', JSON.stringify('full')); }, [{ v:1, profile:{ name:'てすと', grade:g, lang:'ja', avatar:0 }, settings:{ theme:'auto', scheme:sc, motion:false, fontSize:fs0 }, stats:{ plays:3, keys:500, best:{} }, stamps:[] }, kind]);
  const pg = await ctx.newPage();
  for (const r of [...FIT, ...(extra ? [] : g === 5 ? FLOW : ['menu','games'])]) {
    await pg.goto(base + '#/' + r); await pg.waitForTimeout(350);
    if (started) { await pg.keyboard.press('Space'); await pg.waitForTimeout(1500); }
    const m = await pg.evaluate(() => {
      const de = document.documentElement, main = document.querySelector('#main');
      const vis = (sel) => { const e = document.querySelector(sel); if (!e) return null; const q = e.getBoundingClientRect(); return q.height ? { top: Math.round(q.top), bottom: Math.round(q.bottom), w: Math.round(q.width), h: Math.round(q.height) } : null; };
      const sc = main.firstElementChild; const q = sc ? sc.getBoundingClientRect() : { width: 0 };
      const kbd = document.querySelector('.kb-key'); const word = document.querySelector('.stage .w-main, .stage [class*="word"], .stage h2, .stage p');
      return { overY: de.scrollHeight - innerHeight, overX: de.scrollWidth - innerWidth, contentW: Math.round(q.width), kb: vis('.kb'), hands: vis('.hands-wrap'), stage: vis('.stage, .fall-field, .rpg-stage, .shiri-stage'),
        keyPx: kbd ? Math.round(kbd.getBoundingClientRect().width) : 0, rootFs: parseFloat(getComputedStyle(de).fontSize) };
    });
    const fit = FIT.includes(r);
    const bad = [];
    if (m.overX > 1) bad.push(`横はみ出し ${m.overX}px`);
    if (fit && hh < 560) { if (m.stage && m.stage.top > hh - 80) bad.push(`出題が最初の画面に見えない（上端 ${m.stage.top}/${hh}）`); }
    else if (fit && m.overY > 1) bad.push(`縦に収まらない +${m.overY}px` + (m.kb ? `（キーボード下端 ${m.kb.bottom}/${hh}）` : ''));
    if (fit && m.kb && w >= 768 && m.keyPx < 22) bad.push(`キーが小さい ${m.keyPx}px`);
    if (w >= 1536 && !['settings','account'].includes(r) && m.contentW && m.contentW / w < 0.6) bad.push(`広い窓で中身が狭い ${m.contentW}/${w}`);
    if (fit && m.kb && m.kb.bottom > hh + 1 && hh >= 560 && !bad.length) bad.push('キーボードが切れる');
    rows.push({ vp: `${w}x${hh}`, grade: tag, route: r, fit, ...m, bad });
    if (SHOT && bad.length && (fit ? ['play?mode=practice','falling','rpg?stage=1-1','shiritori'].includes(r) : true)) await pg.screenshot({ path: path.join(OUT, `${w}x${hh}-${tag}-${r.replace(/[?=&]/g,'_')}.png`) });
  }
  await ctx.close();
}
await b.close(); srv.close();
fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(rows, null, 1));
const badRows = rows.filter(r => r.bad.length);
const lines = badRows.map(r => `${r.vp}\t${r.grade}\t${r.route}\t${r.bad.join(' / ')}`);
fs.writeFileSync(path.join(OUT, 'report.txt'), lines.join('\n') + '\n');
console.log(`checked ${rows.length}, bad ${badRows.length}`);
const by = {}; for (const r of badRows) for (const x of r.bad) { const k = x.replace(/[\d+]+px.*|[\d/]+$/,'').trim(); by[k] = (by[k]||0)+1; } console.log(by);
console.log('report: ' + path.join(OUT, 'report.txt'));
if (badRows.length) { console.log(lines.slice(0, 40).join('\n')); process.exit(1); }
