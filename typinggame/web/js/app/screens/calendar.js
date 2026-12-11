// れんしゅうカレンダー：あそんだ日に スタンプ。れんぞく日数と さいこう記録。休んだ日を せめない。
import { h, todayKey } from '../dom.js';
import { get } from '../store.js';
import { t } from '../text.js';
import { screenHead } from '../ui.js';
import { icon } from '../mascot.js';
import { keepy } from '../looks.js';
import { diary, playedDays, streaks, totalMinutes, parseDay } from '../progress.js';

const WD = [['げつ', '月'], ['か', '火'], ['すい', '水'], ['もく', '木'], ['きん', '金'], ['ど', '土'], ['にち', '日']];
const minText = (ms) => {
  const m = Math.round(ms / 60000);
  return m >= 1 ? t(`${m}ぷん`, `${m}分`) : t('すこし', '1分未満');
};

export default function calendar(params) {
  const s = get();
  const d = diary(s);
  const played = playedDays(s);
  const st = streaks(s);
  const today = todayKey();
  const now = parseDay(today);
  let y = now.getFullYear(), m = now.getMonth();
  const pm = /^(\d{4})-(\d{2})$/.exec(params.m || '');
  if (pm) { y = +pm[1]; m = Math.max(0, Math.min(11, +pm[2] - 1)); }

  const grid = h('div.cal-grid', { role: 'grid' });
  const title = h('h2.cal-title', { 'aria-live': 'polite' });
  const detail = h('p.cal-detail', { 'aria-live': 'polite' });
  const prevBtn = h('button.btn-icon', { type: 'button', 'aria-label': t('まえの つき', '前の月'), onclick: () => move(-1) }, icon('back'));
  const nextBtn = h('button.btn-icon.cal-next', { type: 'button', 'aria-label': t('つぎの つき', '次の月'), onclick: () => move(1) }, icon('back'));

  function move(n) {
    m += n;
    if (m < 0) { m = 11; y--; } else if (m > 11) { m = 0; y++; }
    paint();
  }

  function dayText(k) {
    const v = d[k];
    const [, mm, dd] = k.split('-').map(Number);
    const date = t(`${mm}がつ ${dd}にち`, `${mm}月${dd}日`);
    if (v && v.plays) return `${date}： ${minText(v.ms)}${t(' れんしゅう', '練習')}・${v.plays}${t('かい', '回')}`;
    if (played.has(k)) return `${date}： ${t('れんしゅう したよ', '練習しました')}`;
    return k === today ? `${date}： ${t('きょうは まだ これから！', '今日はこれから！')}` : `${date}`;
  }

  function paint() {
    title.textContent = t(`${y}ねん ${m + 1}がつ`, `${y}年${m + 1}月`);
    const first = new Date(y, m, 1);
    const lead = (first.getDay() + 6) % 7;
    const days = new Date(y, m + 1, 0).getDate();
    let monthMs = 0, monthDays = 0;
    const cells = [];
    WD.forEach(w => cells.push(h('span.cal-wd', { role: 'columnheader' }, t(w[0], w[1]))));
    for (let i = 0; i < lead; i++) cells.push(h('span.cal-cell.is-empty', { 'aria-hidden': 'true' }));
    for (let day = 1; day <= days; day++) {
      const k = `${y}-${String(m + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
      const on = played.has(k);
      const v = d[k];
      if (on) { monthDays++; monthMs += v ? v.ms : 0; }
      const lvl = !on ? 0 : !v || v.ms < 3 * 60000 ? 1 : v.ms < 10 * 60000 ? 2 : 3;
      const label = dayText(k);
      cells.push(h('button.cal-cell' + (on ? '.is-on' : '') + (k === today ? '.is-today' : '') + (k > today ? '.is-future' : ''), {
        type: 'button', role: 'gridcell', title: label, 'aria-label': label, dataset: { day: k, lvl },
        onclick: (e) => { detail.textContent = label; grid.querySelectorAll('.is-sel').forEach(x => x.classList.remove('is-sel')); e.currentTarget.classList.add('is-sel'); },
      }, h('span.cal-n', String(day)), on ? h('span.cal-stamp', icon('heart', 18)) : null));
    }
    grid.replaceChildren(...cells);
    detail.textContent = monthDays
      ? t(`この つきは ${monthDays}にち、ぜんぶで ${Math.round(monthMs / 60000)}ぷん れんしゅう したよ`, `この月は${monthDays}日・合計${Math.round(monthMs / 60000)}分 練習しました`)
      : t('この つきは まだ スタンプが ないよ。いつでも まってるよ！', 'この月はまだスタンプがありません。いつでもどうぞ！');
    const ym = y * 12 + m, nowYm = now.getFullYear() * 12 + now.getMonth();
    nextBtn.disabled = ym >= nowYm;
  }
  paint();

  // やさしい ひとこと（休んでも せめない）
  const msg = st.today
    ? t('きょうも れんしゅう したね！ えらい！', '今日も練習しましたね。すばらしい！')
    : st.cur
      ? t(`きのうまで ${st.cur}にち つづいてるよ。きょうも あそぼう！`, `昨日まで${st.cur}日連続。今日もやってみよう！`)
      : st.total
        ? t('また あそぼう！ キーピーが まってるよ', 'またいつでもどうぞ。キーピーが待っています')
        : t('あそぶと ここに スタンプが つくよ', '遊ぶとここにスタンプが付きます');

  const el = h('section.calendar',
    screenHead(t('れんしゅう カレンダー', '練習カレンダー'), { sub: t('あそんだ ひに スタンプが つくよ', '練習した日にスタンプが付きます') }),
    h('div.cal-hero.panel',
      keepy({ me: true, face: st.today ? 'happy' : 'wink', size: 76 }),
      h('div.cal-hero-text',
        h('p.bubble', msg),
        h('div.cal-stats',
          h('div.cal-stat', h('span.cal-stat-v.num', String(st.cur)), h('span.cal-stat-l', t('いまの れんぞく', '連続日数'))),
          h('div.cal-stat', h('span.cal-stat-v.num', String(st.best)), h('span.cal-stat-l', t('さいこう れんぞく', '最高連続'))),
          h('div.cal-stat', h('span.cal-stat-v.num', String(st.total)), h('span.cal-stat-l', t('あそんだ ひ', '練習した日'))),
          h('div.cal-stat', h('span.cal-stat-v.num', String(totalMinutes(s))), h('span.cal-stat-l', t('ぜんぶの ぷん', '合計の分'))),
        ),
      ),
    ),
    h('div.panel.cal-panel',
      h('div.cal-head', prevBtn, title, nextBtn),
      grid,
      detail,
      h('p.muted.small.cal-legend',
        h('span.cal-key', { dataset: { lvl: 1 } }), t('すこし', '少し'), ' ',
        h('span.cal-key', { dataset: { lvl: 2 } }), t('3ぷん〜', '3分〜'), ' ',
        h('span.cal-key', { dataset: { lvl: 3 } }), t('10ぷん〜', '10分〜'), ' ・ ',
        t('ひにちを おすと じかんが みられるよ', '日付を押すと練習時間が見られます')),
    ),
  );
  return { el, title: t('カレンダー', 'カレンダー') };
}
