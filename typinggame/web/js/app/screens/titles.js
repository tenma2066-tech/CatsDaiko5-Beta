// しょうごう：もっている しょうごうから 1つ えらんで、メニューや きせかえに 出す。
import { h, put } from '../dom.js';
import { get, update } from '../store.js';
import { t } from '../text.js';
import { screenHead } from '../ui.js';
import { icon } from '../mascot.js';
import { keepy } from '../looks.js';
import { sfx } from '../audio.js';
import { TITLES, ownedTitles, selectedTitle, titleName, grantTitles } from '../titles.js';

export default function titles() {
  // 前の記録から取れるものは ここでも わたす（はじめて開いたとき用）
  if (TITLES.some(x => !(get().titles || {})[x.id])) update(s => { grantTitles(s); }, { touch: false });
  const list = h('div.ti-grid', { role: 'radiogroup', 'aria-label': t('しょうごう', '称号') });
  const head = h('div.ti-now');

  function paint() {
    const s = get();
    const own = new Set(ownedTitles(s).map(x => x.id));
    const cur = selectedTitle(s);
    put(head, 
      keepy({ me: true, face: 'happy', size: 72 }),
      h('div', h('p.muted.small', t('いま つけている しょうごう', '表示中の称号')),
        cur ? h('p.title-tag.is-big', { dataset: { tier: cur.tier } }, icon('medal', 16), titleName(cur)) : h('p.muted', t('まだ ないよ', 'なし')),
        h('p.muted.small', `${own.size} / ${TITLES.length}`)),
    );
    put(list, 
      h('button.ti-item.ti-none', { type: 'button', role: 'radio', 'aria-checked': String(!cur), onclick: () => pick('') }, h('span.ti-name', t('つけない', '表示しない'))),
      ...TITLES.map(x => {
        const on = own.has(x.id);
        return h('button.ti-item' + (on ? '' : '.is-locked'), {
          type: 'button', role: 'radio', 'aria-checked': String(cur?.id === x.id), disabled: !on, dataset: { title: x.id, tier: x.tier },
          onclick: on ? () => pick(x.id) : null,
        }, h('span.ti-ic', icon(on ? 'medal' : 'key', 20)), h('span.ti-name', on ? titleName(x) : '？？？'), h('span.ti-how', t(x.how[0], x.how[1])));
      }),
    );
  }
  function pick(id) { sfx.click(); update(s => { s.titleSel = id; }); paint(); }
  paint();

  const el = h('section.titles',
    screenHead(t('しょうごう', '称号'), { back: 'menu', sub: t('がんばると しょうごうが もらえるよ。すきな ものを つけよう', '頑張りに応じて称号がもらえます。好きなものを表示しよう') }),
    h('div.panel', head),
    h('div.panel', list),
  );
  return { el, title: t('しょうごう', '称号') };
}
