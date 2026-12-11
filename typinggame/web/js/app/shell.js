// アプリの枠：5つのタブ（ホーム／あそぶ／れんしゅう／きろく／マイページ）。
// パソコンは左のサイドバー、スマホは下のタブバー。あそんでいる画面では かくす。
import { h, clear } from './dom.js';
import { get } from './store.js';
import { t } from './text.js';
import { icon } from './mascot.js';

export const TABS = [
  { id: 'home', route: 'menu', ic: 'home', kana: 'ホーム', normal: 'ホーム' },
  { id: 'games', route: 'games', ic: 'game', kana: 'あそぶ', normal: '遊ぶ' },
  { id: 'practice', route: 'practice', ic: 'leaf', kana: 'れんしゅう', normal: '練習' },
  { id: 'records', route: 'records', ic: 'chart', kana: 'きろく', normal: '記録' },
  { id: 'me', route: 'me', ic: 'user', kana: 'マイページ', normal: 'マイページ' },
];

/** 画面 → 所属するタブ（もどるボタンの行き先にも使う） */
const PARENT = {
  menu: 'home',
  games: 'games', battle: 'games', rpg: 'games', shiritori: 'games', falling: 'games', listen: 'games', daily: 'games', task: 'games',
  practice: 'practice', play: 'practice', lessons: 'practice', mywords: 'practice', romajitable: 'practice',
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

let nav = null;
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
  clear(nav).append(
    h('ul.tabbar-list', TABS.map(x => h('li',
      h('a.tab', { href: '#/' + x.route, dataset: { tab: x.id }, 'aria-current': x.id === cur ? 'page' : null },
        h('span.tab-ic', icon(x.ic, 24)),
        h('span.tab-l', t(x.kana, x.normal)),
      ),
    ))),
  );
  nav.setAttribute('aria-label', t('メインメニュー', 'メインメニュー'));
}
