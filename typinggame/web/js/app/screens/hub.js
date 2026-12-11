// タブのトップ画面：あそぶ／れんしゅう／きろく／マイページ。
import { h, fmtInt } from '../dom.js';
import { get } from '../store.js';
import { t, gradeLabel } from '../text.js';
import { icon } from '../mascot.js';
import { tile, tileGrid, TAB_ITEMS, badgeFor } from '../menusections.js';
import { streaks, totalMinutes } from '../progress.js';
import { ITEMS, keepy } from '../looks.js';
import { ownedTitles, TITLES, selectedTitle, titleName } from '../titles.js';
import { getLists } from '../mywords.js';
import { currentUser } from '../api.js';
import { keyboardNotice, likelyNoKeyboard } from '../ui.js';

function head(title, sub) {
  return h('header.sc-head.hub-head', h('div.sc-titles', h('h1.sc-title', title), sub ? h('p.sc-sub', sub) : null));
}

function modeHub(tab, title, sub, extra = {}) {
  const def = TAB_ITEMS[tab];
  const el = h('section.hub.hub-' + tab, { dataset: { tab } },
    head(title, sub),
    likelyNoKeyboard() ? keyboardNotice() : null,
    def.hero ? tile(def.hero, { kind: 'hero', cta: extra.cta }) : null,
    tileGrid(def.items.map(id => tile(id, { badge: (extra.badges || {})[id] || badgeFor(id) }))),
  );
  return { el, title };
}

export function games() {
  return modeHub('games', t('あそぶ', '遊ぶ'), t('ゲームで たのしく うでだめし', 'ゲームで腕試し'), { cta: t('ぼうけんに でる', '冒険に出る') });
}

export function practice() {
  const lists = getLists().length;
  return modeHub('practice', t('れんしゅう', '練習'), t('じぶんの ペースで うまくなろう', '自分のペースで上達しよう'), {
    cta: t('はじめる', 'はじめる'),
    badges: { mywords: lists ? t(`${lists}こ`, `${lists}件`) : '' },
  });
}

export function records() {
  const s = get();
  const st = streaks(s);
  const best = s.stats.best[`timeattack:${s.profile.lang}`];
  const keys = s.stats.keys || 0;
  const stat = (ic, v, unit, l) => h('div.kpi', h('span.kpi-ic', icon(ic, 20)), h('span.kpi-v', h('span.num', v), unit ? h('small', unit) : null), h('span.kpi-l', l));
  const subs = {
    calendar: st.cur ? t(`${st.cur}にち れんぞく ちゅう`, `${st.cur}日連続中`) : t(`スタンプ ${st.total}こ`, `スタンプ ${st.total}個`),
    titles: `${ownedTitles(s).length} / ${TITLES.length}`,
    collection: t(`バッジ ${Object.keys(s.badges || {}).length}こ`, `バッジ ${Object.keys(s.badges || {}).length}個`),
  };
  const items = TAB_ITEMS.records.items.map(id => tile(id, { sub: subs[id] || '' }));
  const el = h('section.hub.hub-records', { dataset: { tab: 'records' } },
    head(t('きろく', '記録'), t('がんばりが ひとめで わかる', '頑張りがひと目でわかる')),
    h('div.kpis', { role: 'list' },
      stat('heart', String(st.cur), t('にち', '日'), t('れんぞく', '連続')),
      stat('key', fmtInt(keys), t('かい', '打'), t('うった キー', '総打鍵')),
      stat('clock', fmtInt(totalMinutes(s)), t('ふん', '分'), t('れんしゅう じかん', '練習時間')),
      stat('bolt', best ? String(best.score) : '—', '', t('タイムアタック ベスト', 'タイムアタック自己ベスト')),
    ),
    tileGrid(items),
  );
  [...el.querySelectorAll('.kpi')].forEach(k => k.setAttribute('role', 'listitem'));
  return { el, title: t('きろく', '記録') };
}

export function me() {
  const s = get();
  const u = currentUser();
  const myTitle = selectedTitle(s);
  const keys = s.stats.keys || 0;
  const k = keepy({ me: true, face: 'happy', size: 112 });
  const row = (id, sub = '') => h('li', tile(id, { kind: 'row', sub }));
  const el = h('section.hub.hub-me', { dataset: { tab: 'me' } },
    head(t('マイページ', 'マイページ')),
    h('div.me-card',
      h('a.me-av', { href: '#/dressup', 'aria-label': t('きせかえ', '着せ替え') }, k),
      h('div.me-info',
        h('p.me-name', s.profile.name || (u ? u.nick : t('おためし', 'ゲスト'))),
        h('div.menu-meta',
          h('span.chip.chip-accent', gradeLabel(s.profile.grade, true)),
          myTitle ? h('a.title-tag', { href: '#/titles', dataset: { tier: myTitle.tier } }, icon('medal', 14), titleName(myTitle)) : null,
        ),
        h('p.me-login', u ? h('span.me-dot.is-on') : h('span.me-dot'), u ? t(`ログイン ちゅう（${u.nick}）`, `ログイン中（${u.nick}）`) : t('ログイン して いないよ', '未ログイン（この端末だけに保存）')),
      ),
    ),
    h('h2.list-h', t('じぶん', 'プロフィール')),
    h('ul.rowlist', row('dressup', `${ITEMS.filter(x => x.need <= keys).length} / ${ITEMS.length}`), row('grade'), row('account', u ? t('ログイン ちゅう', 'ログイン中') : '')),
    h('h2.list-h', t('がっこう', '学校')),
    h('ul.rowlist', row('classes')),
    h('h2.list-h', t('せってい', '設定')),
    h('ul.rowlist', row('settings')),
  );
  return { el, title: t('マイページ', 'マイページ') };
}
