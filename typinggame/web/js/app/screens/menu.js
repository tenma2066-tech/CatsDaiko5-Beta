// メニュー：あそびかたをえらぶ。
import { h } from '../dom.js';
import { get, update, getLocal, setLocal } from '../store.js';
import { mascot, icon } from '../mascot.js';
import { t, MODES, modeName, modeDesc, gradeLabel } from '../text.js';
import { card, segmented, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { go } from '../router.js';
import { KINDS, defaultKind } from '../words.js';
import { rankFor, rankName } from '../ranks.js';
import { menuSections } from '../menusections.js';
import { keepy } from '../looks.js';
import { selectedTitle, titleName } from '../titles.js';
import { dailyCard } from './daily.js';

export function currentKind(lang, grade) {
  const k = getLocal('kind.' + lang);
  return KINDS[lang].some(x => x.id === k) ? k : defaultKind(lang, grade);
}

const GREET = [
  ['きょうも いっしょに がんばろう！', '今日も一緒にがんばろう！'],
  ['ホームポジション、おぼえてる？', 'ホームポジション、覚えてる？'],
  ['あせらず ゆっくり、せいかくに！', 'あせらず、正確に！'],
  ['F と J の でっぱりが めじるしだよ', 'F と J の突起が目印だよ'],
  ['まいにち すこしずつが コツだよ', '毎日少しずつがコツ'],
];

export default function menu() {
  const s = get();
  const lang = s.profile.lang;
  const g = s.profile.grade;
  const name = s.profile.name;
  const greet = GREET[Math.floor(Math.random() * GREET.length)];

  const bestTA = s.stats.best[`timeattack:${lang}`];
  const rank = bestTA ? rankFor(bestTA.cpm) : null;

  const m = keepy({ me: true, face: 'happy', size: 92 });
  const myTitle = selectedTitle(s);
  m.classList.add('mascot-bob');

  const kindBox = h('div.menu-kind');
  const paintKind = () => {
    const L = get().profile.lang;
    kindBox.replaceChildren(segmented('kind', KINDS[L].map(k => ({ id: k.id, label: t(k.kana, k.normal) })), currentKind(L, g), v => setLocal('kind.' + L, v), { label: t('うつもの', '出題') }));
  };
  paintKind();

  const langSeg = segmented('lang', [
    { id: 'ja', label: t('にほんご', '日本語') },
    { id: 'en', label: t('えいご', '英語') },
  ], lang, v => { update(x => { x.profile.lang = v; }); paintKind(); }, { label: t('ことば', '言語') });

  const modeIds = ['practice', 'timeattack', 'falling', 'weak', 'lesson', 'battle', 'rpg', 'shiritori'];
  const targets = { practice: ['play', { mode: 'practice' }], timeattack: ['play', { mode: 'timeattack' }], falling: ['falling', {}], weak: ['play', { mode: 'weak' }], lesson: ['lessons', {}], battle: ['battle', {}], rpg: ['rpg', {}], shiritori: ['shiritori', {}] };
  const cards = modeIds.map(id => card({
    title: modeName(id), desc: modeDesc(id), ic: MODES[id].icon, cls: 'mode-' + id,
    badge: id === 'timeattack' && bestTA ? t('ベスト ', 'ベスト ') + bestTA.score : '',
    onclick: () => go(...targets[id]),
    attrs: { dataset: { mode: id } },
  }));

  const el = h('section.menu',
    likelyNoKeyboard() ? keyboardNotice() : null,
    h('div.menu-hero',
      h('a.menu-hero-m', { href: '#/dressup', 'aria-label': t('キーピーの きせかえ', 'キーピーの着せ替え'), title: t('きせかえ', '着せ替え') }, m),
      h('div.menu-hero-text',
        h('p.bubble.menu-bubble', (name ? name + t(' さん、', 'さん、') : '') + t(greet[0], greet[1])),
        h('div.menu-meta',
          myTitle ? h('a.title-tag', { href: '#/titles', dataset: { tier: myTitle.tier } }, icon('medal', 14), titleName(myTitle)) : null,
          h('span.chip.chip-accent', gradeLabel(g, true)),
          h('span.chip', icon('heart', 14), t('スタンプ ', 'スタンプ ') + s.stamps.length),
          rank ? h('span.chip', { style: { color: rank.color } }, icon('medal', 14), rankName(rank)) : null,
        ),
      ),
    ),
    h('div.menu-opts', h('h1.sr-only', t('メニュー', 'メニュー')), langSeg, kindBox),
    dailyCard(),   // きょうの おだい（daily.js）
    menuSections(cards),
    h('div.menu-sub',
      h('a.sublink', { href: '#/account' }, icon('user', 20), t('アカウント', 'アカウント')),
      h('a.sublink', { href: '#/classes' }, icon('book', 20), t('クラス', 'クラス')),
      h('a.sublink', { href: '#/start' }, icon('leaf', 20), t('がくねんを かえる', '学年を変える')),
      h('a.sublink', { href: '#/settings' }, icon('gear', 20), t('せってい', '設定')),
    ),
  );
  return { el, title: t('メニュー', 'メニュー') };
}
