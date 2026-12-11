// せいちょうグラフ：週ごとの はやさ（1分の うちこみ）と せいかくさ。手がきの SVG（ライブラリなし）。
// 1 本のグラフに 1 つの数字（2 つの目もりは使わない）。表でも読める。
import { h, svg, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, modeName } from '../text.js';
import { screenHead } from '../ui.js';
import { icon } from '../mascot.js';
import { keepy } from '../looks.js';
import { weekly, compareWeeks, prog, parseDay } from '../progress.js';
import { listenTitle } from './listen.js';

const WEEKS = 12;
const md = (k) => { const d = parseDay(k); return `${d.getMonth() + 1}/${d.getDate()}`; };

/** 折れ線（1 系列）。rows: [{ x: ラベル, v: 値 | null }] */
function lineChart(rows, { unit = '', min = 0, max = null, cls = '', label = '' } = {}) {
  const W = 640, H = 220, L = 44, R = 14, T = 16, B = 30;
  const vals = rows.map(r => r.v).filter(v => v != null);
  let hi = max ?? Math.max(10, ...vals);
  let lo = min;
  if (max == null) hi = Math.ceil(hi * 1.15 / 20) * 20;
  if (min == null) lo = Math.max(0, Math.floor((Math.min(...vals, hi) - 5) / 5) * 5);
  const x = (i) => L + (rows.length <= 1 ? (W - L - R) / 2 : i * (W - L - R) / (rows.length - 1));
  const y = (v) => T + (1 - (v - lo) / Math.max(1, hi - lo)) * (H - T - B);
  const ticks = [0, 0.5, 1].map(f => Math.round(lo + (hi - lo) * f));
  // 線は あそんだ週だけを つなぐ（あいだが空いても線でつなぐ）
  const pts = rows.map((r, i) => (r.v == null ? null : [x(i), y(r.v), r, i])).filter(Boolean);
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
  const area = pts.length > 1 ? `${path} L${pts[pts.length - 1][0].toFixed(1)} ${H - B} L${pts[0][0].toFixed(1)} ${H - B} Z` : '';
  const el = svg(`<svg class="gr-chart ${cls}" viewBox="0 0 ${W} ${H}" role="img" preserveAspectRatio="xMidYMid meet">
    <title></title>
    <g class="gr-grid">${ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join('')}</g>
    <g class="gr-xl">${rows.map((r, i) => (i % 2 === (rows.length - 1) % 2 ? `<text x="${x(i)}" y="${H - 8}" text-anchor="middle"></text>` : '')).join('')}</g>
    ${area ? `<path class="gr-area" d="${area}"/>` : ''}
    ${pts.length > 1 ? `<path class="gr-line" d="${path}"/>` : ''}
    <g class="gr-pts"></g>
  </svg>`);
  el.querySelector('title').textContent = label;
  // x ラベル（textContent で入れる）
  const xl = [...el.querySelectorAll('.gr-xl text')];
  let j = 0;
  rows.forEach((r, i) => { if (i % 2 === (rows.length - 1) % 2) xl[j++].textContent = r.x; });
  const g = el.querySelector('.gr-pts');
  const NS = 'http://www.w3.org/2000/svg';
  pts.forEach(([px, py, r], k) => {
    const last = k === pts.length - 1;
    const c = document.createElementNS(NS, 'circle');
    c.setAttribute('cx', px); c.setAttribute('cy', py); c.setAttribute('r', last ? 6 : 4.5);
    c.setAttribute('class', 'gr-pt' + (last ? ' is-last' : ''));
    c.setAttribute('tabindex', '0');
    const tt = document.createElementNS(NS, 'title');
    tt.textContent = `${r.x}〜： ${r.v}${unit}`;
    c.appendChild(tt);
    g.appendChild(c);
    if (last) {
      const tx = document.createElementNS(NS, 'text');
      tx.setAttribute('x', Math.min(W - R - 4, px)); tx.setAttribute('y', Math.max(12, py - 12));
      tx.setAttribute('text-anchor', px > W - 60 ? 'end' : 'middle'); tx.setAttribute('class', 'gr-lbl');
      tx.textContent = `${r.v}${unit}`;
      g.appendChild(tx);
    }
  });
  return el;
}

const MODE_NAMES = () => ({ listen: listenTitle() });

export default function growth() {
  const s = get();
  const rows = weekly(s, WEEKS);
  const cmp = compareWeeks(rows);
  const played = rows.filter(r => r.plays);
  const p = prog(s);

  let msg, face = 'happy';
  if (!played.length) { msg = t('あそぶと ここに グラフが できるよ。まずは 1かい やってみよう！', '遊ぶとここにグラフができます。まずは1回やってみよう！'); face = 'idle'; }
  else if (!cmp) msg = t('2しゅう あそぶと、まえの しゅうと くらべられるよ', '2週続けて遊ぶと、前の週と比べられます');
  else if (cmp.cpmPct > 0) { msg = t(`せんしゅう より はやさが ${cmp.cpmPct}% アップ！ すごい！`, `先週より速さが ${cmp.cpmPct}% アップ！`); face = 'wow'; }
  else if (cmp.accDiff > 0) msg = t(`せいかくさが ${cmp.accDiff}ポイント アップ！ ていねいだね`, `正確さが ${cmp.accDiff}ポイント アップ！`);
  else msg = t('はやさは ひとやすみ。ゆっくり せいかくに うつと また のびるよ', '今週は横ばい。正確さを意識するとまた伸びます');

  const cpmRows = rows.map(r => ({ x: md(r.start), v: r.plays ? r.cpm : null }));
  const accRows = rows.map(r => ({ x: md(r.start), v: r.plays ? r.acc : null }));
  const accVals = accRows.map(r => r.v).filter(v => v != null);
  const accMin = accVals.length ? Math.max(0, Math.min(80, Math.floor((Math.min(...accVals) - 5) / 10) * 10)) : 80;

  // 文字だけの まとめ（よみあげ・グラフが見えない人のため）
  const lastP = [...played].reverse();
  const summary = played.length
    ? t(`さいきん ${played.length}しゅう あそんだよ。いちばん あたらしい しゅうは 1ぷん ${lastP[0].cpm}うち、せいかく ${lastP[0].acc}%。`,
      `直近${WEEKS}週のうち${played.length}週練習。最新の週は 1分あたり ${lastP[0].cpm}打・正確さ ${lastP[0].acc}%。`)
    : t('まだ きろくが ないよ', 'まだ記録がありません');

  const table = h('table.table.gr-table',
    h('caption.sr-only', t('しゅうごとの きろく', '週ごとの記録')),
    h('thead', h('tr', h('th', t('しゅう', '週')), h('th.r', t('かい', '回数')), h('th.r', t('ぷん', '分')), h('th.r', t('1ぷんの うちこみ', '打/分')), h('th.r', t('せいかく', '正確さ')))),
    h('tbody', [...rows].reverse().filter(r => r.plays).map(r => h('tr',
      h('td', md(r.start) + '〜'), h('td.r.num', String(r.plays)), h('td.r.num', String(Math.round(r.ms / 60000))), h('td.r.num', String(r.cpm)), h('td.r.num', r.acc + '%')))));

  // モードごとの ベスト
  const names = MODE_NAMES();
  const bestRows = Object.entries(p.mb).sort((a, b) => b[1].cpm - a[1].cpm).map(([k, v]) => {
    const [mode, lang] = k.split(':');
    return h('div.gr-best',
      h('span.gr-best-m', names[mode] || modeName(mode)),
      h('span.chip', lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')),
      h('span.gr-best-v.num', fmtInt(v.cpm), h('small', t(' うち/ぷん', ' 打/分'))),
      h('span.gr-best-a.num', v.acc + '%'));
  });

  const el = h('section.growth',
    screenHead(t('せいちょう グラフ', '成長グラフ'), { sub: t('しゅうごとの はやさと せいかくさ', '週ごとの速さと正確さ') }),
    h('div.cal-hero.panel', keepy({ me: true, face, size: 76 }), h('div.cal-hero-text', h('p.bubble.gr-msg', msg), h('p.muted.small.gr-summary', summary))),
    h('div.gr-grid2',
      h('div.panel',
        h('h2.panel-title', icon('bolt', 20), t('はやさ（1ぷんの うちこみ）', '速さ（1分あたりの打鍵）')),
        played.length ? lineChart(cpmRows, { unit: t('うち', '打'), cls: 'gr-cpm', label: t('しゅうごとの はやさ', '週ごとの速さ') }) : h('p.muted.gr-empty', t('まだ データが ないよ', 'まだデータがありません')),
      ),
      h('div.panel',
        h('h2.panel-title', icon('target', 20), t('せいかくさ', '正確さ')),
        played.length ? lineChart(accRows, { unit: '%', min: accMin, max: 100, cls: 'gr-acc', label: t('しゅうごとの せいかくさ', '週ごとの正確さ') }) : h('p.muted.gr-empty', t('まだ データが ないよ', 'まだデータがありません')),
      ),
    ),
    h('div.panel',
      h('h2.panel-title', icon('trophy', 20), t('モードごとの ベスト', 'モード別ベスト')),
      bestRows.length ? h('div.gr-bests', bestRows) : h('p.muted', t('20もじ いじょう、10びょう いじょう あそぶと きろくされるよ', '10秒以上・20打以上のプレイが記録されます')),
    ),
    played.length ? h('details.panel.gr-details', h('summary', t('ひょうで みる', '表で見る')), h('div.table-wrap', table)) : null,
  );
  return { el, title: t('せいちょう グラフ', '成長グラフ') };
}
