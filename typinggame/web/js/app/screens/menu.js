// ホーム：「つづきから」の大きなボタン・ことばの えらび・きょうの おだい・きょうの きろく・おすすめ。
import { h, fmtInt, todayKey } from '../dom.js';
import { get, update, getLocal, setLocal } from '../store.js';
import { icon } from '../mascot.js';
import { t, gradeLabel } from '../text.js';
import { segmented, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { KINDS, defaultKind } from '../words.js';
import { rankFor, rankName } from '../ranks.js';
import { tile, lastMode, modeTitle, CATALOG, badgeFor } from '../menusections.js';
import { keepy } from '../looks.js';
import { selectedTitle, titleName } from '../titles.js';
import { streaks, diary } from '../progress.js';
import { sfx } from '../audio.js';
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

/** ラベルつきの 切り替え（見出しが 目に見える） */
function labeled(id, label, control) {
  return h('div.optfield', h('span.optfield-l#' + id, label), control);
}

export default function menu() {
  const s = get();
  const lang = s.profile.lang;
  const g = s.profile.grade;
  const name = s.profile.name;
  const greet = GREET[Math.floor(Math.random() * GREET.length)];

  const bestTA = s.stats.best[`timeattack:${lang}`];
  const rank = bestTA ? rankFor(bestTA.cpm) : null;
  const myTitle = selectedTitle(s);
  const st = streaks(s);
  const today = diary(s)[todayKey()] || null;

  const m = keepy({ me: true, face: 'happy', size: 148 });
  m.classList.add('mascot-bob');

  /* ことば・もんだいの えらび */
  const kindBox = h('div.optfield-c');
  const paintKind = () => {
    const L = get().profile.lang;
    kindBox.replaceChildren(segmented('kind', KINDS[L].map(k => ({ id: k.id, label: t(k.kana, k.normal) })), currentKind(L, g), v => setLocal('kind.' + L, v), { label: t('もんだいの しゅるい', '問題の種類') }));
  };
  paintKind();
  const langSeg = segmented('lang', [
    { id: 'ja', label: t('にほんご', '日本語') },
    { id: 'en', label: t('えいご', '英語') },
  ], lang, v => { update(x => { x.profile.lang = v; }); paintKind(); }, { label: t('ことば', '言語') });

  /* つづきから */
  const last = lastMode();
  const cont = last || 'practice';
  const go = h('a.btn.btn-primary.btn-lg.home-go', { href: CATALOG[cont].href, onclick: () => sfx.click() },
    icon('play', 22),
    h('span.home-go-t', h('small', last ? t('つづきから', 'つづきから') : t('まずは ここから', 'まずはここから')), h('b', modeTitle(cont))));

  /* おすすめ（さいごの モードを のぞいて 3 つ） */
  const picks = ['timeattack', 'lesson', 'rpg', 'practice', 'falling'].filter(x => x !== cont).slice(0, 3);

  const stat = (ic, v, l) => h('div.today-stat', h('span.today-ic', icon(ic, 20)), h('span.today-v.num', v), h('span.today-l', l));

  const el = h('section.home',
    h('h1.sr-only', t('ホーム', 'ホーム')),
    likelyNoKeyboard() ? keyboardNotice() : null,
    h('div.home-hero.menu-hero',
      h('div.home-hero-text',
        h('p.home-hello', name ? t(`${name} さん、こんにちは！`, `${name}さん、こんにちは`) : t('こんにちは！', 'こんにちは')),
        h('p.home-greet', t(greet[0], greet[1])),
        h('div.menu-meta',
          myTitle ? h('a.title-tag', { href: '#/titles', dataset: { tier: myTitle.tier } }, icon('medal', 14), titleName(myTitle)) : null,
          h('span.chip.chip-on-hero', gradeLabel(g, true)),
          rank ? h('span.chip.chip-on-hero', icon('medal', 14), rankName(rank)) : null,
        ),
        h('div.home-actions', go,
          h('a.btn.btn-ghost.btn-lg.home-more', { href: '#/games', onclick: () => sfx.click() }, icon('game', 22), h('span', t('ほかの あそび', 'ほかの遊び')))),
      ),
      h('a.menu-hero-m', { href: '#/dressup', 'aria-label': t('キーピーの きせかえ', 'キーピーの着せ替え'), title: t('きせかえ', '着せ替え') }, m),
    ),
    h('div.home-opts.menu-opts', { role: 'group', 'aria-label': t('もんだいの せってい', '出題の設定') },
      labeled('opt-lang', t('ことば', '言語'), langSeg),
      labeled('opt-kind', t('もんだい', '問題'), kindBox),
    ),
    h('div.home-row',
      h('div.home-daily', dailyCard()),
      h('a.home-today', { href: '#/records', 'aria-label': t('きろくを みる', '記録を見る') },
        h('span.home-today-h', t('きょうの きろく', '今日の記録'), icon('chev', 18)),
        h('div.today-stats',
          stat('heart', String(st.cur || 0), t('にち れんぞく', '日連続')),
          stat('key', fmtInt(today ? today.keys : 0), t('きょう うった', '今日の打鍵')),
          stat('bolt', bestTA ? String(bestTA.score) : '—', t('ベスト', 'ベスト')),
        ),
      ),
    ),
    h('section.home-sec', { 'aria-labelledby': 'home-picks' },
      h('div.sec-h', h('h2#home-picks', t('おすすめ', 'おすすめ')), h('a.sec-more', { href: '#/games' }, t('ぜんぶ みる', 'すべて見る'), icon('chev', 16))),
      h('div.tiles.tiles-picks', picks.map(id => tile(id, { badge: badgeFor(id) }))),
    ),
  );
  return { el, title: t('ホーム', 'ホーム') };
}
