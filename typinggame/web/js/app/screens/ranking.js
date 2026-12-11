// ランキング：今週／ぜんぶ・学年・モード・ことば で切り替え。
import { h, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, GRADES, gradeLabel } from '../text.js';
import { api, currentUser } from '../api.js';
import { screenHead, segmented } from '../ui.js';
import { icon } from '../mascot.js';

const MODES = [
  { id: 'timeattack', kana: 'タイムアタック', normal: 'タイムアタック' },
  { id: 'falling', kana: 'おちもの', normal: 'おちもの' },
];

export default function ranking(params) {
  const s = get();
  const q = {
    period: params.period === 'all' ? 'all' : 'week',
    mode: MODES.some(m => m.id === params.mode) ? params.mode : 'timeattack',
    lang: params.lang === 'en' ? 'en' : params.lang === 'ja' ? 'ja' : (s.profile.lang || 'ja'),
    grade: Number(params.grade) || s.profile.grade || 1,
  };
  const list = h('div.table-wrap', { 'aria-live': 'polite', 'aria-busy': 'true' });
  const meLine = h('p.small.muted');
  let seq = 0;

  async function load() {
    const my = ++seq;
    list.setAttribute('aria-busy', 'true');
    list.replaceChildren(h('p.muted', t('よみこみちゅう…', '読み込み中…')));
    try {
      const r = await api(`ranking?mode=${q.mode}&grade=${q.grade}&lang=${q.lang}&period=${q.period}`);
      if (my !== seq) return;
      const rows = r.rows || [];
      list.replaceChildren(rows.length ? h('table.table',
        h('caption.sr-only', t('ランキング', 'ランキング')),
        h('thead', h('tr', h('th', t('じゅんい', '順位')), h('th', t('なまえ', '名前')), h('th.r', t('スコア', 'スコア')), h('th.r', t('1ぷん', '打/分')), h('th.r', t('せいかく', '正確さ')))),
        h('tbody', rows.map((x, i) => h('tr' + (r.me && r.me.rank === i + 1 ? '.is-me' : ''),
          h('td', h('span.rank-pos' + (i < 3 ? '.p' + (i + 1) : ''), i < 3 ? h('span', icon('medal', 16), String(i + 1)) : String(i + 1))),
          h('td', String(x.nick), ' ', h('span.chip', gradeLabel(x.grade))),
          h('td.r.num', fmtInt(x.score)), h('td.r.num', fmtInt(x.cpm)), h('td.r.num', x.acc + '%')))),
      ) : h('p.muted', t('まだ だれも いないよ。1ばんのりを ねらおう！', 'まだ記録がありません。一番乗りを狙おう！')));
      meLine.textContent = currentUser()
        ? (r.me ? t(`あなたは ${r.me.rank}い（スコア ${fmtInt(r.me.score)}）`, `あなたは ${r.me.rank}位（スコア ${fmtInt(r.me.score)}）`) : t('あなたの きろくは まだ ないよ', 'あなたの記録はまだありません'))
        : t('ログインすると じぶんの きろくが のるよ', 'ログインすると自分の記録が載ります');
    } catch (e) {
      if (my !== seq) return;
      list.replaceChildren(h('div.notice.notice-warn', icon('wifi', 20), h('p', e.code === 'offline' ? t('いまは ランキングが みられないよ（サーバーに つながらない）', 'サーバーに接続できないため、ランキングを表示できません') : e.message)));
      meLine.textContent = '';
    } finally { list.setAttribute('aria-busy', 'false'); }
  }

  const gradeSel = h('select', { 'aria-label': t('がくねん', '学年'), onchange: (e) => { q.grade = Number(e.target.value); load(); } },
    GRADES.map(g => h('option', { value: g.g, selected: g.g === q.grade }, g.long)));

  const el = h('section.ranking',
    screenHead(t('ランキング', 'ランキング'), { sub: t('おなじ がくねんの みんなと くらべよう', '同じ学年のみんなと比べよう') }),
    h('div.panel',
      h('div.rank-filters',
        segmented('period', [{ id: 'week', label: t('こんしゅう', '今週') }, { id: 'all', label: t('ぜんぶ', '全期間') }], q.period, v => { q.period = v; load(); }),
        segmented('mode', MODES.map(m => ({ id: m.id, label: t(m.kana, m.normal) })), q.mode, v => { q.mode = v; load(); }),
        segmented('lang', [{ id: 'ja', label: t('にほんご', '日本語') }, { id: 'en', label: t('えいご', '英語') }], q.lang, v => { q.lang = v; load(); }),
        gradeSel,
      ),
      meLine,
      list,
    ),
    h('div.menu-sub',
      h('a.sublink', { href: '#/daily' }, icon('star', 20), t('きょうの おだい', '今日のおだい')),
      h('a.sublink', { href: '#/classrank' }, icon('flag', 20), t('クラスたいこう', 'クラス対抗'))),
  );
  load();
  return { el, title: t('ランキング', 'ランキング') };
}
