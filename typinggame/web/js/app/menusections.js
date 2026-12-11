// メニューの中身（モードの一覧）と、タイルの並べ方。
// どのタブに何を置くかは ここで決める（ホーム・あそぶ・れんしゅう・きろく・マイページ）。
import { h } from './dom.js';
import { get, getLocal, setLocal } from './store.js';
import { t } from './text.js';
import { art, artColors } from './art.js';
import { icon } from './mascot.js';
import { sfx } from './audio.js';

/** id → 行き先・名前・ひとこと（ひとことは 1 行に おさまる 長さに する） */
export const CATALOG = {
  practice: { href: '#/play?mode=practice', name: ['じゆう れんしゅう', '自由練習'], desc: ['ゆびの ガイドで じっくり', '指のガイドつきで じっくり'] },
  timeattack: { href: '#/play?mode=timeattack', name: ['タイムアタック', 'タイムアタック'], desc: ['60びょうで なんもじ？', '60秒でスコア勝負'] },
  falling: { href: '#/falling', name: ['おちもの', 'おちもの'], desc: ['おちる ことばを けそう', '落ちる言葉を打ち消す'] },
  battle: { href: '#/battle', name: ['たいせん', '対戦'], desc: ['ともだちや CPUと きょうそう', '友だち・CPUと競争'] },
  rpg: { href: '#/rpg', name: ['タイピングRPG', 'タイピングRPG'], desc: ['ことばで こうげき！ ぼうけんの たびへ', '言葉で攻撃！ モンスターを倒す冒険'] },
  shiritori: { href: '#/shiritori', name: ['しりとり', 'しりとり'], desc: ['ことばを つなげよう', '言葉をつなげて続ける'] },
  listen: { href: '#/listen', name: ['えいご リスニング', '英語リスニング'], desc: ['きいた えいごを うとう', '聞いた英単語を入力'] },
  daily: { href: '#/daily', name: ['きょうの おだい', '今日のおだい'], desc: ['みんなで おなじ もんだい', '全員同じ問題で競争'] },
  lesson: { href: '#/lessons', name: ['レッスン', 'レッスン'], desc: ['ホームポジションから', 'ホームポジションから順に'] },
  weak: { href: '#/play?mode=weak', name: ['にがてキー', '苦手キー特訓'], desc: ['にがてな キーを とっくん', 'ミスしやすいキーを集中'] },
  mywords: { href: '#/mywords', name: ['じぶんの もんだい', '自分の問題'], desc: ['すきな ことばで れんしゅう', '好きな言葉で練習'] },
  romajitable: { href: '#/romajitable', name: ['ローマじ ひょう', 'ローマ字表'], desc: ['うちかたを しらべよう', '綴りを調べてすぐ練習'] },
  calendar: { href: '#/calendar', name: ['カレンダー', 'カレンダー'], desc: ['まいにちの スタンプ', '毎日のスタンプ'] },
  growth: { href: '#/growth', name: ['せいちょう グラフ', '成長グラフ'], desc: ['しゅうごとの のび', '週ごとの伸び'] },
  collection: { href: '#/collection', name: ['バッジ・ベスト', 'バッジ・ベスト'], desc: ['もらった バッジと きろく', '獲得バッジと自己ベスト'] },
  ranking: { href: '#/ranking', name: ['ランキング', 'ランキング'], desc: ['みんなと くらべよう', '全国の記録と比べる'] },
  titles: { href: '#/titles', name: ['しょうごう', '称号'], desc: ['がんばりの しるし', '頑張りの証を集める'] },
  dressup: { href: '#/dressup', name: ['きせかえ', '着せ替え'], desc: ['キーピーを おしゃれに', 'キーピーをカスタマイズ'] },
  account: { href: '#/account', name: ['アカウント', 'アカウント'], desc: ['ログイン・データの ひきつぎ', 'ログイン・データ引き継ぎ'] },
  classes: { href: '#/classes', name: ['クラス', 'クラス'], desc: ['せんせいと いっしょに', '先生・クラスに参加'] },
  grade: { href: '#/start', name: ['なまえ・がくねん', '名前・学年'], desc: ['プロフィールを かえる', 'プロフィールを変更'] },
  settings: { href: '#/settings', name: ['せってい', '設定'], desc: ['みため・おと・もじの おおきさ', '見た目・音・文字サイズ'] },
};

/** タブごとの並び（先頭の hero は大きく出す） */
export const TAB_ITEMS = {
  games: { hero: 'rpg', items: ['timeattack', 'falling', 'battle', 'shiritori', 'listen', 'daily'] },
  practice: { hero: 'practice', items: ['lesson', 'weak', 'mywords', 'romajitable'] },
  records: { hero: null, items: ['calendar', 'growth', 'collection', 'ranking', 'titles'] },
};

export const modeTitle = (id) => { const c = CATALOG[id]; return c ? t(c.name[0], c.name[1]) : id; };
export const modeLine = (id) => { const c = CATALOG[id]; return c ? t(c.desc[0], c.desc[1]) : ''; };

/** さいごに えらんだ モード（ホームの「つづきから」） */
export function lastMode() { const m = getLocal('last.mode'); return CATALOG[m] && TAB_ITEMS.games.items.concat('rpg', TAB_ITEMS.practice.items, 'practice').includes(m) ? m : null; }
function remember(id) { if (TAB_ITEMS.games.items.includes(id) || TAB_ITEMS.practice.items.includes(id) || id === 'rpg' || id === 'practice') setLocal('last.mode', id); }

/** モードの タイル（リンク）。kind: 'tile' | 'hero' | 'row' | 'mini' */
export function tile(id, { kind = 'tile', badge = '', sub = '', attrs = {}, cta = '' } = {}) {
  const c = CATALOG[id];
  const size = kind === 'hero' ? 104 : kind === 'row' ? 48 : kind === 'mini' ? 44 : 56;
  const isRec = TAB_ITEMS.records.items.includes(id);
  const [a1, a2] = artColors(id);
  const el = h(`a.tile.tile-${kind}`, {
    href: c.href, dataset: isRec ? { rec: id, art: id } : { mode: id, art: id }, ...attrs,
    onclick: () => { sfx.click(); remember(id); },
  },
    h('span.tile-art', art(id, size)),
    h('span.tile-body',
      h('span.tile-title', modeTitle(id)),
      h('span.tile-desc', sub || modeLine(id)),
      kind === 'hero' ? h('span.tile-cta', icon('play', 18), cta || t('はじめる', 'はじめる')) : null,
    ),
    badge ? h('span.tile-badge', badge) : null,
    kind === 'row' ? h('span.tile-chev', icon('chev', 20)) : null,
  );
  el.style.setProperty('--a1', a1);
  el.style.setProperty('--a2', a2);
  return el;
}

/**
 * タイルを すきまなく ならべる。数に あわせて 列を えらび、
 * はみ出す分は 先頭の タイルを 2 マス ぶんに して 行を そろえる（ひとりぼっちの タイルを 作らない）。
 */
export function tileGrid(nodes, { cls = '' } = {}) {
  const n = nodes.length;
  const colsD = n % 3 === 0 ? 3 : n % 4 === 0 ? 4 : 3;
  const colsM = 2;
  const fillD = (colsD - (n % colsD)) % colsD;
  const fillM = (colsM - (n % colsM)) % colsM;
  nodes.forEach((el, i) => {
    el.style.setProperty('--span-d', i < fillD ? '2' : '1');
    el.style.setProperty('--span-m', i < fillM ? '2' : '1');
    el.classList.toggle('is-wide-d', i < fillD);
    el.classList.toggle('is-wide-m', i < fillM);
  });
  const grid = h('div.tiles' + (cls ? '.' + cls : ''), nodes);
  grid.style.setProperty('--cols-d', String(colsD));
  grid.style.setProperty('--cols-m', String(colsM));
  grid.dataset.n = String(n);
  return grid;
}

export function badgeFor(id) {
  const s = get();
  if (id === 'timeattack') { const b = s.stats.best[`timeattack:${s.profile.lang}`]; return b ? t('ベスト ', 'ベスト ') + b.score : ''; }
  return '';
}
