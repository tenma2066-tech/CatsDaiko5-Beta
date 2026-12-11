// クラス対抗（今週）：クラスの なまえと学年だけを出す。
import { h, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, gradeLabel } from '../text.js';
import { api } from '../api.js';
import { screenHead, segmented } from '../ui.js';
import { icon } from '../mascot.js';

export default function classrank(params) {
  let lang = params.lang === 'en' || params.lang === 'ja' ? params.lang : (get().profile.lang || 'ja');
  const list = h('div.table-wrap', { 'aria-live': 'polite' });
  const mine = h('div.classrank-mine');
  let seq = 0;
  async function load() {
    const my = ++seq;
    list.replaceChildren(h('p.muted', t('よみこみちゅう…', '読み込み中…')));
    try {
      const r = await api('class/ranking?lang=' + lang);
      if (my !== seq) return;
      list.replaceChildren(r.rows.length ? h('table.table',
        h('caption.sr-only', t('クラスたいこう', 'クラス対抗')),
        h('thead', h('tr', h('th', t('じゅんい', '順位')), h('th', t('クラス', 'クラス')), h('th.r', t('てんすう', '得点')), h('th.r', t('にんずう', '人数')))),
        h('tbody', r.rows.map((x, i) => h('tr',
          h('td', h('span.rank-pos' + (i < 3 ? '.p' + (i + 1) : ''), i < 3 ? h('span', icon('medal', 16), String(i + 1)) : String(i + 1))),
          h('td', String(x.name), ' ', h('span.chip', gradeLabel(x.grade))),
          h('td.r.num', fmtInt(x.score)), h('td.r.num', String(x.players))))))
        : h('p.muted', t('まだ のっている クラスは ないよ', 'まだ載っているクラスはありません')));
      mine.replaceChildren(...r.mine.map(c => h('p.small', icon('flag', 16), ' ', c.name, '：',
        c.rank ? t(`${c.rank}い`, `${c.rank}位`) : t(`あと ${r.min}にん あそぶと のるよ`, `${r.min}人以上遊ぶと載ります`))));
    } catch (e) {
      if (my !== seq) return;
      list.replaceChildren(h('div.notice.notice-warn', icon('wifi', 20), h('p', e.code === 'offline' ? t('いまは みられないよ', '表示できません') : e.message)));
    }
  }
  const el = h('section.classrank',
    screenHead(t('クラスたいこう', 'クラス対抗'), { back: 'ranking', sub: t('こんしゅうの タイムアタック。ひとりずつ いい 3かいの へいきんを だして、クラスで へいきん するよ（3にん いじょう）', '今週のタイムアタック。一人ずつ上位3回の平均を出し、クラスで平均します（3人以上遊んだクラス）') }),
    h('div.panel.stack',
      segmented('crlang', [{ id: 'ja', label: t('にほんご', '日本語') }, { id: 'en', label: t('えいご', '英語') }], lang, v => { lang = v; load(); }, { label: t('ことば', '言語') }),
      mine, list),
  );
  load();
  return { el, title: t('クラスたいこう', 'クラス対抗') };
}
