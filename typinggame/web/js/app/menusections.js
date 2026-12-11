// メニューを「あそぶ／れんしゅう／きろく」に わける。
// menu.js が作ったモードのカード（data-mode つき）を受け取り、ここで足すカードと いっしょに並べる。
// しらないモード（あとから足されたもの）は「あそぶ」に入る。
import { h } from './dom.js';
import { get } from './store.js';
import { t } from './text.js';
import { card } from './ui.js';
import { icon } from './mascot.js';
import { go } from './router.js';
import { streaks } from './progress.js';
import { ITEMS } from './looks.js';
import { ownedTitles, TITLES } from './titles.js';
import { getLists } from './mywords.js';

const PRACTICE = new Set(['weak', 'lesson', 'mywords', 'romajitable']);
const ORDER_PLAY = ['practice', 'timeattack', 'falling', 'listen', 'battle'];

export function menuSections(modeCards) {
  const s = get();
  const lists = getLists().length;
  const extra = {
    listen: card({
      title: t('えいご リスニング', '英語リスニング'), desc: t('きこえた えいごを うとう', '聞こえた英単語を入力'), ic: 'sound', cls: 'mode-listen',
      onclick: () => go('listen'), attrs: { dataset: { mode: 'listen' } },
    }),
    mywords: card({
      title: t('じぶんの もんだい', '自分の問題'), desc: t('すきな ことばで れんしゅう', '好きな言葉で練習'), ic: 'copy', cls: 'mode-mywords',
      badge: lists ? `${lists}` : '', onclick: () => go('mywords'), attrs: { dataset: { mode: 'mywords' } },
    }),
    romajitable: card({
      title: t('ローマじ ひょう', 'ローマ字表'), desc: t('うちかたを しらべて すぐ れんしゅう', '綴りを調べてすぐ練習'), ic: 'key', cls: 'mode-romajitable',
      onclick: () => go('romajitable'), attrs: { dataset: { mode: 'romajitable' } },
    }),
  };
  const all = [...modeCards, ...Object.values(extra)];
  const modeOf = (c) => c.dataset.mode || '';
  const play = all.filter(c => !PRACTICE.has(modeOf(c)))
    .sort((a, b) => rank(modeOf(a)) - rank(modeOf(b)));
  const practice = all.filter(c => PRACTICE.has(modeOf(c)));

  const keys = s.stats.keys || 0;
  const st = streaks(s);
  const tile = (href, ic, label, sub, id) => h('a.rec-tile', { href, dataset: { rec: id } }, h('span.rec-ic', icon(ic, 22)), h('span.rec-text', h('span.rec-l', label), sub ? h('span.rec-s', sub) : null));
  const records = h('div.rec-tiles',
    tile('#/dressup', 'star', t('きせかえ', '着せ替え'), `${ITEMS.filter(x => x.need <= keys).length}/${ITEMS.length}`, 'dressup'),
    tile('#/titles', 'medal', t('しょうごう', '称号'), `${ownedTitles(s).length}/${TITLES.length}`, 'titles'),
    tile('#/calendar', 'heart', t('カレンダー', 'カレンダー'), st.cur ? t(`${st.cur}にち れんぞく`, `${st.cur}日連続`) : t('スタンプ ', 'スタンプ ') + st.total, 'calendar'),
    tile('#/growth', 'bolt', t('せいちょう グラフ', '成長グラフ'), t('しゅうごとの のび', '週ごとの伸び'), 'growth'),
    tile('#/collection', 'trophy', t('バッジ・ベスト', 'バッジ・ベスト'), `${Object.keys(s.badges || {}).length}`, 'collection'),
    tile('#/ranking', 'flag', t('ランキング', 'ランキング'), '', 'ranking'),
  );

  const sec = (id, ic, title, body) => h('section.menu-sec', { dataset: { sec: id }, 'aria-labelledby': 'msec-' + id },
    h('h2.menu-sec-h#msec-' + id, icon(ic, 18), title), body);
  return h('div.menu-secs',
    sec('play', 'play', t('あそぶ', '遊ぶ'), h('div.cards.cards-modes', play)),
    sec('practice', 'leaf', t('れんしゅう', '練習'), h('div.cards.cards-modes.cards-sub', practice)),
    sec('records', 'star', t('きろく・キーピー', '記録・キーピー'), records),
  );
}

function rank(id) { const i = ORDER_PLAY.indexOf(id); return i < 0 ? 50 : i; }
