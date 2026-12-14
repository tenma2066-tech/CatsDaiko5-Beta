// 入口：テーマ・エンジン・ログイン確認・画面の登録。
import { $, clear, h } from './dom.js';
import { get, update, subscribe } from './store.js';
import { initTheme } from './theme.js';
import { loadEngine } from './engine.js';
import { refreshMe, onUser, currentUser } from './api.js';
import { initSync } from './sync.js';
import { route, startRouter, onRoute } from './router.js';
import { mascot, icon } from './mascot.js';
import { unlockAudio } from './audio.js';
import { gradeLabel, t } from './text.js';
import { keepy } from './looks.js';
import { initPWA } from './pwa.js';
import { initShell, paint as paintShell } from './shell.js';
import { initGlass, probeSpeed, chosenGlass, chooseGlass, recommendedGlass } from './glass.js';
import { refreshLenses } from './lens.js';
import { dialog, glassPick } from './ui.js';

const needProfile = (fn) => async (p, s) => (get().profile.grade ? fn(p, s) : { redirect: { name: 'start' } });
const lazy = (path, exp = 'default') => async (p, s) => (await import(path))[exp](p, s);

route('start', lazy('./screens/start.js'));
route('menu', needProfile(lazy('./screens/menu.js')));
// タブのトップ（ホームは menu）
for (const n of ['games', 'records', 'me']) route(n, needProfile(lazy('./screens/hub.js', n)));
route('practice', () => {
  // 古いリンクを履歴に残すと、ブラウザの「戻る」でまた転送される。
  history.replaceState(history.state, '', '#/games');
  return { redirect: { name: 'games' } };
});
route('play', needProfile(lazy('./screens/play.js')));
route('falling', needProfile(lazy('./screens/falling.js')));
route('lessons', needProfile(lazy('./screens/lessons.js')));
route('result', needProfile(lazy('./screens/result.js')));
route('collection', needProfile(lazy('./screens/collection.js')));
route('settings', lazy('./screens/settings.js'));
route('account', lazy('./screens/account.js'));
route('ranking', lazy('./screens/ranking.js'));
route('battle', needProfile(lazy('./screens/battle.js')));
// 毎日のおだい・クラス（先生モード）・授業用リンク・クラス対抗（task はプロフィールなしでも開ける）
route('daily', needProfile(lazy('./screens/daily.js')));
route('classes', lazy('./screens/classes.js'));
route('teacher', lazy('./screens/teacher.js'));
route('task', lazy('./screens/task.js'));
route('classrank', lazy('./screens/classrank.js'));
route('rpg', needProfile(lazy('./screens/rpg.js')));
route('shiritori', needProfile(lazy('./screens/shiritori.js')));
// きろく・きせかえ・じぶんの もんだい ほか（features.css）
for (const n of ['calendar', 'growth', 'dressup', 'titles', 'mywords', 'romajitable', 'listen']) route(n, needProfile(lazy(`./screens/${n}.js`)));
route('_default', async () => ({ redirect: { name: get().profile.grade ? 'menu' : 'start' } }));

function paintChrome() {
  const s = get();
  const snd = $('#btn-sound');
  clear(snd).appendChild(icon(s.settings.sound ? 'sound' : 'mute'));
  snd.setAttribute('aria-pressed', String(!!s.settings.sound));
  snd.setAttribute('aria-label', s.settings.sound ? t('おと オン', '音 オン') : t('おと オフ', '音 オフ'));
  const set = $('#btn-settings');
  if (set) {
    // 設定は マイページから。タブが 出ない はじめの 画面だけ 上に 出す
    set.hidden = !!s.profile.grade;
    clear(set).appendChild(icon('gear'));
    set.setAttribute('aria-label', t('せってい', '設定'));
  }
  const chip = $('#user-chip');
  const u = currentUser();
  clear(chip).append(
    h('span.uc-av', keepy({ me: true, face: 'idle', size: 28 })),
    h('span.uc-text',
      h('span.uc-name', s.profile.name || (u ? u.nick : t('おためし', 'ゲスト'))),
      h('span.uc-sub', (s.profile.grade ? gradeLabel(s.profile.grade) : '') + (u ? ' ・ ' + t('ログイン中', 'ログイン中') : '')),
    ),
  );
  chip.setAttribute('aria-label', t('アカウント', 'アカウント'));
  chip.classList.toggle('is-in', !!u);
  const mark = $('#brand-mark');
  if (!mark.firstChild) mark.appendChild(mascot({ avatar: 0, face: 'happy', size: 36 }));
  document.querySelector('.skip').textContent = t('ほんぶんへ すすむ', '本文へ移動');
}

/** 前から あそんで いる 人に、ひょうじ（洗練／軽量）を 1 回だけ きく（ホームで） */
let asking = false;
async function askGlassOnce(name) {
  if (asking || name !== 'menu' || !get().profile.grade || chosenGlass()) return;
  asking = true;
  let pick = recommendedGlass();
  await dialog({
    cls: 'dlg-glass', dismissible: false,
    title: t('ひょうじを えらぼう', '表示を選ぶ'),
    body: h('div.stack', h('p.muted.small', t('あとで「せってい」から かえられるよ。', 'あとで「設定」から変えられます。')), glassPick(pick, v => { pick = v; chooseGlass(v); }, { recommend: pick })),
    actions: [{ label: t('これで きまり', '決定'), kind: 'primary', value: true }],
  });
  chooseGlass(pick);
  asking = false;
}

async function boot() {
  initTheme();
  initGlass();
  unlockAudio();
  $('#btn-sound').addEventListener('click', () => update(s => { s.settings.sound = !s.settings.sound; }));
  subscribe(paintChrome);
  onUser(paintChrome);
  initShell($('#tabbar'));
  onRoute((name) => { document.getElementById('topbar').dataset.screen = name; paintShell(name); refreshLenses(); askGlassOnce(name); });
  paintChrome();
  initSync();
  await loadEngine();
  refreshMe(); // 待たない（オフラインでも遊べる）
  startRouter($('#main'));
  initPWA();
  setTimeout(probeSpeed, 2500); // 画面が 出て 落ち着いてから 測る
}

boot().catch(e => {
  console.error(e);
  const m = $('#main');
  clear(m).appendChild(h('div.notice', h('p', 'よみこみに しっぱいしました。ページを よみこみなおしてね。')));
});
