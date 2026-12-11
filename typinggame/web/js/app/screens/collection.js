// スタンプカードとバッジのコレクション。
import { h, fmtInt, todayKey } from '../dom.js';
import { get } from '../store.js';
import { t } from '../text.js';
import { BADGES, RANKS, rankFor, rankName } from '../ranks.js';
import { screenHead } from '../ui.js';
import { icon } from '../mascot.js';

export default function collection() {
  const s = get();
  const st = s.stats;
  const n = s.stamps.length;
  const cardSize = Math.max(20, Math.ceil((n + 1) / 10) * 10);
  const today = todayKey();
  const stamps = Array.from({ length: cardSize }, (_, i) => {
    const on = i < n;
    const day = on ? s.stamps[i] : '';
    return h('div.stamp' + (on ? '.is-on' : ''), { title: day, 'aria-label': on ? day : t('まだ', '未') },
      on ? icon('heart', 22) : String(i + 1), day === today ? h('span.sr-only', t('きょう', '今日')) : null);
  });

  const owned = BADGES.filter(b => s.badges[b.id]).length;
  const badges = BADGES.map(b => {
    const on = !!s.badges[b.id];
    return h('div.badge' + (on ? '.is-on' : '.is-off'),
      h('span.badge-ic', icon(b.icon, 28)),
      h('span.badge-name', on ? t(b.kana, b.normal) : '？？？'),
      h('span.badge-how', t(b.how[0], b.how[1])),
    );
  });

  const best = Object.entries(st.best).map(([k, v]) => {
    const [mode, lang] = k.split(':');
    return h('tr', h('td', mode === 'timeattack' ? t('タイムアタック', 'タイムアタック') : mode === 'falling' ? t('おちもの', 'おちもの') : mode),
      h('td', lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')),
      h('td.r.num', fmtInt(v.score)), h('td.r.num', fmtInt(v.cpm)), h('td.r.num', v.acc + '%'), h('td', rankName(rankFor(v.cpm))));
  });

  const el = h('section.collection',
    screenHead(t('スタンプ・バッジ', 'スタンプ・バッジ'), { sub: t('あそんだ ひに スタンプが 1こ たまるよ', '遊んだ日にスタンプが1つたまります') }),
    h('div.panel',
      h('h2.panel-title', icon('heart', 20), t('スタンプカード', 'スタンプカード'), h('span.chip.chip-accent', `${n}`)),
      h('div.stamp-card', stamps),
    ),
    h('div.panel',
      h('h2.panel-title', icon('star', 20), t('バッジ', 'バッジ'), h('span.chip.chip-accent', `${owned} / ${BADGES.length}`)),
      h('div.badge-grid', badges),
    ),
    h('div.panel',
      h('h2.panel-title', icon('trophy', 20), t('じこベスト', '自己ベスト')),
      best.length ? h('div.table-wrap', h('table.table',
        h('thead', h('tr', h('th', t('モード', 'モード')), h('th', t('ことば', '言語')), h('th.r', t('スコア', 'スコア')), h('th.r', t('1ぷん', '打/分')), h('th.r', t('せいかく', '正確さ')), h('th', t('ランク', 'ランク')))),
        h('tbody', best))) : h('p.muted', t('タイムアタックや おちもので きろくを つくろう', 'タイムアタックやおちもので記録を作ろう')),
      h('p.muted.small', t('ぜんぶで ', '合計 ') + fmtInt(st.keys) + t(' かい うったよ', ' 打鍵') + ' ・ ' + t('ランクは 1ぷんの うちこみで きまるよ：', 'ランクは1分あたりの打鍵で決まります：') + RANKS.map(r => `${rankName(r)} ${r.min}+`).join(' / ')),
    ),
  );
  return { el, title: t('コレクション', 'コレクション') };
}
