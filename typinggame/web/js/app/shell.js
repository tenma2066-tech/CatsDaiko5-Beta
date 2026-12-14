// アプリの枠：4つのタブ（ホーム／あそぶ／きろく／マイページ）。
// パソコンは左のサイドバー、スマホは下のタブバー。あそんでいる画面では かくす。
import { h, clear } from './dom.js';
import { get } from './store.js';
import { t } from './text.js';
import { icon } from './mascot.js';

export const TABS = [
  { id: 'home', route: 'menu', ic: 'home', kana: 'ホーム', normal: 'ホーム' },
  { id: 'games', route: 'games', ic: 'game', kana: 'あそぶ', normal: '遊ぶ' },
  { id: 'records', route: 'records', ic: 'chart', kana: 'きろく', normal: '記録' },
  { id: 'me', route: 'me', ic: 'user', kana: 'マイページ', normal: 'マイページ' },
];

/** 画面 → 所属するタブ（もどるボタンの行き先にも使う） */
const PARENT = {
  menu: 'home', daily: 'home',
  games: 'games', battle: 'games', rpg: 'games', shiritori: 'games', falling: 'games', listen: 'games', task: 'games',
  practice: 'games', play: 'games', lessons: 'games', mywords: 'games', romajitable: 'games',
  records: 'records', calendar: 'records', growth: 'records', collection: 'records', ranking: 'records', titles: 'records', classrank: 'records', result: 'records',
  me: 'me', start: 'me', account: 'me', classes: 'me', teacher: 'me', settings: 'me', dressup: 'me',
};

/** あそびの最中（全面を使う）画面。タブを かくす */
const IMMERSIVE = new Set(['result', 'play', 'falling', 'listen', 'shiritori']);

export function tabOf(name) { return PARENT[name] || 'home'; }
/** もどる先のルート名（タブのトップ） */
export function parentRoute(name) {
  const tab = TABS.find(x => x.id === tabOf(name));
  if (!tab || tab.route === name) return 'menu';
  return tab.route;
}
export function isTabRoot(name) { return TABS.some(x => x.route === name); }

let nav = null, moveT = 0;
export function initShell(el) {
  nav = el;
  paint('');
}

/** 画面の とちゅうで タブを 出す／かくす（対戦の レースなど） */
export function setShell(on) { document.documentElement.dataset.shell = on && get().profile.grade ? 'on' : 'off'; }

export function paint(name) {
  if (!nav) return;
  const hasProfile = !!get().profile.grade;
  // RPG は マップだけ タブを出す（たたかいの 画面は 全面）
  const stage = name === 'rpg' && /[?&]stage=/.test(location.hash);
  setShell(hasProfile && !IMMERSIVE.has(name) && !stage);
  const cur = tabOf(name);
  // 選択を しめす ガラスの粒（.tab-lens）は 作り直さない（画面が かわるとき すべって 動く）。位置は CSS が --tab-i から 決める
  let lens = nav.querySelector('.tab-lens');
  if (!lens) { clear(nav); lens = nav.appendChild(h('span.tab-lens', { 'aria-hidden': 'true' })); }
  const idx = String(Math.max(0, TABS.findIndex(x => x.id === cur)));
  if (nav.style.getPropertyValue('--tab-i') && nav.style.getPropertyValue('--tab-i') !== idx) {
    lens.dataset.move = '1'; clearTimeout(moveT); moveT = setTimeout(() => { delete lens.dataset.move; }, 450); // 進む 向きへ 少し のびる
  }
  nav.style.setProperty('--tab-i', idx);
  nav.style.setProperty('--tab-n', String(TABS.length));
  nav.querySelector('.tabbar-list')?.remove();
  nav.append(
    h('ul.tabbar-list', TABS.map(x => h('li',
      h('a.tab', { href: '#/' + x.route, dataset: { tab: x.id }, 'aria-current': x.id === cur ? 'page' : null },
        h('span.tab-ic', icon(x.ic, 24)),
        h('span.tab-l', t(x.kana, x.normal)),
      ),
    ))),
  );
  nav.setAttribute('aria-label', t('メインメニュー', 'メインメニュー'));
}
