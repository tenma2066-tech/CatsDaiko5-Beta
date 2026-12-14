// 毎日のおだい：きょうのことば・のこり回数・きょうのランキング（学年帯・ことばごと）。
import { art } from '../art.js';
import { h, fmtInt } from '../dom.js';
import { get, update } from '../store.js';
import { t, gradeLabel } from '../text.js';
import { api, currentUser } from '../api.js';
import { screenHead, segmented, button } from '../ui.js';
import { icon, mascot } from '../mascot.js';
import { go } from '../router.js';
import { remember } from '../menusections.js';
import { dailyItems, gradeBand, bandLabel, jstToday, localStatus, DAILY_TRIES } from '../daily.js';

export function dateLabel(date) {
  const [, m, d] = date.split('-').map(Number);
  const w = '日月火水木金土'[new Date(date + 'T00:00:00Z').getUTCDay()];
  return t(`${m}がつ ${d}にち（${w}）`, `${m}月${d}日（${w}）`);
}

/** メニューに出す「きょうのおだい」カード */
export function dailyCard() {
  const s = get();
  const lang = s.profile.lang;
  const st = localStatus(lang);
  const done = st.left === 0;
  const dots = h('span.daily-dots', { 'aria-hidden': 'true' }, Array.from({ length: DAILY_TRIES }, (_, i) => h('span.daily-dot' + (i < st.tries ? '.is-on' : ''))));
  return h('button.card.daily-card' + (done ? '.is-done' : ''), { type: 'button', dataset: { mode: 'daily' }, onclick: () => { remember('daily'); go('daily'); } },
    h('span.daily-art', art('daily', 56)),
    h('span.card-body',
      h('span.card-title', t('きょうの おだい', '今日のおだい'), h('span.daily-date', dateLabel(jstToday()))),
      h('span.card-desc', done
        ? t(`きょうは おわり！ ベスト ${fmtInt(st.best)}。また あした！`, `今日は完了！ ベスト ${fmtInt(st.best)}。また明日`)
        : st.tries
          ? t(`ベスト ${fmtInt(st.best)}・あと ${st.left}かい ちょうせん できるよ`, `ベスト ${fmtInt(st.best)}・あと${st.left}回挑戦できます`)
          : t('みんな おなじ ことばで きょうそう！ 1にち 3かいまで', '全員同じ単語で競争。1日3回まで')),
    ),
    h('span.daily-status', dots, h('span.sr-only', t(`${st.tries}かい ちょうせん した`, `${st.tries}回挑戦済み`))),
  );
}

export default async function daily() {
  const s = get();
  let lang = s.profile.lang;
  const band = gradeBand(s.profile.grade);
  const date = jstToday();
  const el = h('section.daily');
  const preview = h('div.daily-words');
  const statusBox = h('div.daily-me');
  const list = h('div.table-wrap', { 'aria-live': 'polite' });
  let seq = 0;

  async function paint() {
    const my = ++seq;
    const st = localStatus(lang, date);
    const items = await dailyItems({ date, lang, band });
    if (my !== seq) return;
    preview.replaceChildren(...items.map(x => h('span.chip.daily-word', x.t)));
    const startBtn = button(st.left ? t('ちょうせん する', '挑戦する') : t('れんしゅう する', '練習する'), {
      kind: st.left ? 'primary' : 'ghost', size: 'lg', icon: 'play', attrs: { id: 'daily-go' },
      onclick: () => go('play', { mode: 'daily', lang }),
    });
    statusBox.replaceChildren(...[
      h('div.daily-tries', Array.from({ length: DAILY_TRIES }, (_, i) => h('span.daily-try' + (i < st.tries ? '.is-on' : ''), icon(i < st.tries ? 'check' : 'star', 18)))),
      h('p.small', st.left
        ? t(`あと ${st.left}かい。いちばん いい きろくが のこるよ`, `残り${st.left}回。一番良い記録が残ります`)
        : t('きょうの ちょうせんは おわり！ また あした あそんでね', '今日の挑戦は終わりです。また明日')),
      st.best ? h('p.small.muted', t('きょうの ベスト ', '今日のベスト ') + fmtInt(st.best)) : null,
      startBtn,
    ].filter(Boolean));
    list.replaceChildren(h('p.muted', t('よみこみちゅう…', '読み込み中…')));
    try {
      const r = await api(`daily?date=${date}&lang=${lang}&band=${band}`);
      if (my !== seq) return;
      list.replaceChildren(r.rows.length ? h('table.table',
        h('caption.sr-only', t('きょうの おだい ランキング', '今日のおだいランキング')),
        h('thead', h('tr', h('th', t('じゅんい', '順位')), h('th', t('なまえ', '名前')), h('th.r', t('スコア', 'スコア')), h('th.r', t('せいかく', '正確さ')))),
        h('tbody', r.rows.map((x, i) => h('tr' + (r.me && r.me.rank === i + 1 ? '.is-me' : ''),
          h('td', h('span.rank-pos' + (i < 3 ? '.p' + (i + 1) : ''), String(i + 1))),
          h('td', String(x.nick), ' ', h('span.chip', gradeLabel(x.grade))),
          h('td.r.num', fmtInt(x.score)), h('td.r.num', x.acc + '%'))))) : h('p.muted', t('まだ だれも いないよ。1ばんのりを ねらおう！', 'まだ記録がありません。一番乗りを狙おう！')),
      currentUser()
        ? h('p.small.muted', r.me ? t(`あなたは ${r.me.rank}い（${r.total}にん）`, `あなたは ${r.me.rank}位（${r.total}人中）`) : t('ちょうせんすると ここに のるよ', '挑戦するとランキングに載ります'))
        : h('p.small.muted', t('ログインすると ランキングに のれるよ', 'ログインするとランキングに参加できます'), ' ', h('a', { href: '#/account' }, t('ログイン', 'ログイン'))));
    } catch (e) {
      if (my !== seq) return;
      list.replaceChildren(h('div.notice.notice-warn', icon('wifi', 20), h('p', e.code === 'offline' ? t('いまは ランキングが みられないよ', 'ランキングを表示できません') : e.message)));
    }
  }

  el.append(
    screenHead(t('まいにちの おだい', '毎日のおだい'), { sub: dateLabel(date) + ' ・ ' + bandLabel(band) + ' ・ ' + t('みんな おなじ ことばだよ', '全員同じ単語') }),
    h('div.daily-grid',
      h('div.panel.stack',
        h('div.row', mascot({ avatar: s.profile.avatar, face: 'happy', size: 64 }),
          h('div', h('h2.panel-title', icon('star', 20), t('きょうの ことば', '今日の単語')),
            h('p.small.muted', t('はやく せいかくに うつほど スコアが あがるよ（1ぷんの もじ × せいかくさ）', '速く正確に打つほど高得点（1分あたりの文字数 × 正確さ²）')))),
        segmented('dlang', [{ id: 'ja', label: t('にほんご', '日本語') }, { id: 'en', label: t('えいご', '英語') }], lang, v => { lang = v; update(x => { x.profile.lang = v; }); paint(); }, { label: t('ことば', '言語') }),
        preview, statusBox,
      ),
      h('div.panel.stack', h('h2.panel-title', icon('trophy', 20), t('きょうの ランキング', '今日のランキング'), ' ', h('span.chip', bandLabel(band))), list),
    ),
  );
  await paint();
  return { el, title: t('まいにちの おだい', '毎日のおだい') };
}
