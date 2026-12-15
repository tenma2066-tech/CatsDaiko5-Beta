// オフラインでも遊べるようにする Service Worker。
// - 画面の部品（HTML・JS・CSS・ことばのデータ・アイコン）を版ごとのキャッシュに入れておく。
// - index.html（ページ）はネット優先。つながらないときだけキャッシュを出す。
// - それ以外の自分のファイルはキャッシュ優先（版が変わると全部入れかえる）。
// - /api/ と /ws（ログイン・ランキング・対戦）はキャッシュしない。
// 版（VERSION）と一覧（FILES）は、デプロイのときに remote-setup.sh が中身から作り直して書きかえる。
// 手元で一覧を直すときは: node typinggame/web/test/sw-files.mjs
const VERSION = 'dev';
const FILES = /*FILES*/["./","assets/icon-180.png","assets/icon-192.png","assets/icon-512.png","assets/icon-maskable-512.png","assets/icon.svg","assets/manifest.webmanifest","css/base.css","css/components.css","css/features.css","css/game.css","css/glass.css","css/rpg.css","css/school.css","css/shell.css","index.html","js/app/api.js","js/app/art.js","js/app/audio.js","js/app/board.js","js/app/daily.js","js/app/dom.js","js/app/engine.js","js/app/fx.js","js/app/gamekit.js","js/app/glass.js","js/app/kanarows.js","js/app/keyboard.js","js/app/lens.js","js/app/looks.js","js/app/main.js","js/app/mascot.js","js/app/menusections.js","js/app/mypage.js","js/app/mywords.js","js/app/passkey.js","js/app/playsrc.js","js/app/progress.js","js/app/pwa.js","js/app/ranks.js","js/app/relay.js","js/app/room.js","js/app/router.js","js/app/rpg/art.js","js/app/rpg/core.js","js/app/rpg/sfx.js","js/app/rpg/story.js","js/app/school.js","js/app/screens/account.js","js/app/screens/battle.js","js/app/screens/calendar.js","js/app/screens/classes.js","js/app/screens/classrank.js","js/app/screens/collection.js","js/app/screens/daily.js","js/app/screens/dressup.js","js/app/screens/falling.js","js/app/screens/growth.js","js/app/screens/hub.js","js/app/screens/lessons.js","js/app/screens/listen.js","js/app/screens/menu.js","js/app/screens/mywords.js","js/app/screens/play.js","js/app/screens/ranking.js","js/app/screens/result.js","js/app/screens/romajitable.js","js/app/screens/rpg.js","js/app/screens/settings.js","js/app/screens/shiritori.js","js/app/screens/start.js","js/app/screens/task.js","js/app/screens/teacher.js","js/app/screens/titles.js","js/app/session.js","js/app/shell.js","js/app/shiritori-rules.js","js/app/speech.js","js/app/store.js","js/app/sync.js","js/app/text.js","js/app/theme.js","js/app/titles.js","js/app/ui.js","js/app/words.js","js/data/drills.js","js/data/en-letters.js","js/data/en-sentences.js","js/data/en-words-e.js","js/data/en-words-j.js","js/data/ja-g1.js","js/data/ja-g2.js","js/data/ja-g3.js","js/data/ja-g4.js","js/data/ja-g5.js","js/data/ja-g6.js","js/data/ja-g7.js","js/data/ja-sentences.js","js/data/kanji-grades.js","js/engine/romaji.js"]/*END*/;
const CACHE = 'tg-' + VERSION;

self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const c = await caches.open(CACHE);
    // HTTP のキャッシュ（max-age）を通さず、いまの版を取りにいく
    await Promise.all(FILES.map(async (f) => {
      try {
        const r = await fetch(new Request(f, { cache: 'reload' }));
        if (r.ok) await c.put(f, r);
      } catch { /* 1 つ取れなくても入れる（あとで取れたときに入る） */ }
    }));
  })());
});

self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith('tg-') && k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener('message', (e) => {
  if (e.data && e.data.type === 'skip-waiting') self.skipWaiting();
});

const isPage = (req, url) => req.mode === 'navigate' || url.pathname.endsWith('/') || url.pathname.endsWith('/index.html');

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const base = new URL('./', self.location).pathname;
  const rel = url.pathname.startsWith(base) ? url.pathname.slice(base.length) : url.pathname;
  if (rel.startsWith('api/') || rel === 'ws' || rel === 'sw.js') return;
  // ゲームとは別の単独ページ（/adhd・/bench）は ふつうにネットから（キャッシュの index.html を上書きしない）
  if (/^(adhd|bench)(\/|$)/.test(rel)) return;

  // 手元（版が 'dev' のまま）は つねに ネット優先（なおしたファイルが すぐ見えるように）
  if (isPage(req, url) || VERSION === 'dev') {
    e.respondWith((async () => {
      const c = await caches.open(CACHE);
      try {
        const r = await fetch(req, { cache: 'no-cache' });
        if (r.ok) c.put(isPage(req, url) ? 'index.html' : req, r.clone());
        return r;
      } catch {
        if (!isPage(req, url)) return (await c.match(req, { ignoreSearch: true })) || Response.error();
        return (await c.match('index.html')) || (await c.match('./')) || Response.error();
      }
    })());
    return;
  }

  e.respondWith((async () => {
    const c = await caches.open(CACHE);
    const hit = await c.match(req, { ignoreSearch: true });
    if (hit) return hit;
    const r = await fetch(req);
    // 一覧から漏れたファイルも、一度取れたら入れておく
    if (r.ok && r.type === 'basic') c.put(req, r.clone());
    return r;
  })());
});
