// レッスン一覧（js/data/drills.js）。グループごとに並べ、クリアした星を出す。
import { h } from '../dom.js';
import { get } from '../store.js';
import { t } from '../text.js';
import { lessons } from '../words.js';
import { screenHead, card } from '../ui.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';

export default async function lessonsScreen() {
  const all = await lessons();
  const s = get();
  const g = s.profile.grade;
  const stars = s.stats.lessons || {};
  const groups = new Map();
  for (const l of all) {
    const key = l.group || t('そのほか', 'その他');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(l);
  }
  const blocks = [];
  for (const [name, list] of groups) {
    blocks.push(h('h2.lesson-group', name));
    blocks.push(h('div.lesson-list', list.map((l) => {
      const n = stars[l.id] || 0;
      const sample = (l.items[0] && typeof l.items[0] === 'string' ? l.items[0] : '').slice(0, 3);
      const c = card({
        title: l.title,
        desc: (l.mode === 'ja' ? t('ローマじで かな', 'ローマ字でかな') : t('キーを そのまま', 'キーをそのまま')) + ` ・ ${l.items.length}` + t('もん', '問'),
        cls: 'lesson-card' + (n >= 3 ? '.is-clear' : ''),
        onclick: () => go('play', { mode: 'lesson', id: l.id }),
        attrs: { dataset: { lesson: l.id } },
      });
      const ic = h('span.card-ic', sample || '?');
      c.prepend(ic);
      c.appendChild(h('span.lesson-stars', { 'aria-label': t(`ほし ${n} / 3`, `星 ${n} / 3`) }, [1, 2, 3].map(i => h('span' + (i <= n ? '.is-on' : ''), icon('star', 16)))));
      if (l.grade > g) c.querySelector('.card-body').appendChild(h('span.lesson-chal', t('チャレンジ', 'チャレンジ')));
      return c;
    })));
  }
  const el = h('section.lessons',
    screenHead(t('レッスン', 'レッスン'), { sub: t('うえから じゅんばんに やってみよう。せいかく 95% で ほし 3つ！', '上から順番に。正確さ95%以上で星3つ') }),
    all.length ? blocks : h('p.muted', t('レッスンが よみこめなかったよ', 'レッスンを読み込めませんでした')),
  );
  return { el, title: t('レッスン', 'レッスン') };
}
