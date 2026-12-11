// 結果：スコア・正確さ・1分あたりの打鍵・ミスのヒートマップ・ランク・自己ベスト・バッジ。
import { h, fmtInt, fmtPct, fmtTime, svg, reducedMotion } from '../dom.js';
import { get } from '../store.js';
import { t, modeName } from '../text.js';
import { record, rankFor, rankName, BADGES } from '../ranks.js';
import { createKeyboard } from '../keyboard.js';
import { mascot, icon } from '../mascot.js';
import { button, toast } from '../ui.js';
import { go } from '../router.js';
import { sfx } from '../audio.js';
import { confetti } from '../fx.js';
import { post, currentUser } from '../api.js';
import { afterResult } from '../school.js';
import { keepy, itemById, STAGES } from '../looks.js';
import { titleById, titleName } from '../titles.js';

function medal(rank) {
  const el = svg(`<svg class="medal" viewBox="0 0 120 120" aria-hidden="true">
    <defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
    <path d="M38 6h16l8 26H46zM66 6h16l-8 26H58z" class="medal-ribbon"/>
    <circle cx="60" cy="72" r="40" class="medal-disc"/>
    <circle cx="60" cy="72" r="40" fill="url(#mg)"/>
    <circle cx="60" cy="72" r="31" class="medal-ring"/>
    <path d="m60 50 6.5 13.2 14.5 2.1-10.5 10.2 2.5 14.5L60 83.2 47 90l2.5-14.5L39 65.3l14.5-2.1z" class="medal-star"/>
  </svg>`);
  el.style.setProperty('--rank', rank.color);
  return el;
}

function countUp(el, to, ms = 900) {
  if (reducedMotion() || to <= 0) { el.textContent = fmtInt(to); return; }
  const t0 = performance.now();
  const step = (now) => {
    const p = Math.min(1, (now - t0) / ms);
    el.textContent = fmtInt(to * (1 - (1 - p) ** 3));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

export default function result(_params, r) {
  if (!r || typeof r.keys !== 'number') return { redirect: { name: 'menu' } };
  const out = record(r);
  const s = get();
  const rank = rankFor(r.cpm);
  const good = r.acc >= 0.9;

  const scoreEl = h('span.res-score-v.num', '0');
  const bestLine = h('p.res-best');
  if (r.ranked) {
    if (out.best && out.prevBest) bestLine.append(h('span.tag-new', t('じこベスト こうしん！', '自己ベスト更新！')), ' ', t('まえの ベスト ', '前回のベスト ') + fmtInt(out.prevBest.score));
    else if (out.best) bestLine.append(h('span.tag-new', t('はじめての きろく', '初記録')));
    else if (out.prevBest) bestLine.textContent = t('じこベスト ', '自己ベスト ') + fmtInt(out.prevBest.score);
  } else if (r.lessonId && r.stars) {
    bestLine.append(...[1, 2, 3].map(i => h('span.star' + (i <= r.stars ? '.is-on' : ''), icon('star', 30))));
  }

  const tiles = [
    [t('せいかく', '正確さ'), fmtPct(r.acc), 'acc'],
    [t('1ぷんの うちこみ', '1分あたりの打鍵'), fmtInt(r.cpm), 'cpm'],
    [t('ミス', 'ミス'), fmtInt(r.miss), 'miss'],
    [t('さいだい コンボ', '最大コンボ'), fmtInt(r.maxCombo), 'combo'],
    [t('うった もじ', '入力した文字'), fmtInt(r.chars), 'chars'],
    [t('じかん', '時間'), fmtTime(r.ms), 'time'],
  ].map(([l, v, k]) => h('div.res-tile', { dataset: { k } }, h('span.res-tile-l', l), h('span.res-tile-v.num', v)));

  const kb = createKeyboard({ mini: true });
  kb.heat(r.missMap || {});
  const worst = Object.entries(r.missMap || {}).sort((a, b) => b[1] - a[1]).slice(0, 3);

  const rankLine = h('p.res-net.muted.small');
  const schoolLine = h('div.res-school', { 'aria-live': 'polite' });   // おだい・かだいの送信（school.js）
  const newBadges = out.newBadges.map(id => BADGES.find(b => b.id === id)).filter(Boolean);

  const m = keepy({ me: true, face: good ? 'happy' : 'wink', size: 110 });
  // しょうごう・きせかえアイテム・そだち（titles.js / looks.js）
  const newTitles = (out.newTitles || []).map(titleById).filter(Boolean);
  const newItems = (out.newItems || []).map(itemById).filter(Boolean);
  const grown = out.stageUp ? STAGES[out.stageUp - 1] : null;
  m.classList.add('mascot-jump');

  const el = h('section.result',
    h('div.res-hero.panel',
      h('div.res-medal', medal(rank), h('p.res-rank', { style: { '--rank': rank.color } }, rankName(rank))),
      h('div.res-main',
        h('h1.res-title', (r.title || modeName(r.mode)) + ' ' + t('の けっか', 'の結果')),
        h('p.res-score', h('span.res-score-l', t('スコア', 'スコア')), scoreEl),
        bestLine,
        rankLine,
        schoolLine,
      ),
      h('div.res-m', m),
    ),
    h('div.res-tiles', tiles),
    h('div.res-actions',
      button(t('もういちど', 'もう一度'), { kind: 'primary', size: 'lg', icon: 'play', onclick: () => go(r.retry?.name || 'menu', r.retry?.params || {}), attrs: { id: 'res-retry' } }),
      button(t('ホームへ', 'ホームへ'), { kind: 'ghost', size: 'lg', icon: 'home', onclick: () => go('menu') }),
    ),
    h('div.res-grid',
      h('div.panel.res-heat',
        h('h2.panel-title', icon('target', 20), t('まちがえた キー', 'ミスしたキー')),
        kb.el,
        h('p.muted.small', worst.length
          ? [t('とくに ', '特に '), ...worst.map(([k, n]) => h('span.kbd', (k === ' ' ? 'Space' : k.toUpperCase()) + ' ×' + n)), t(' を れんしゅう しよう', ' を練習しよう')]
          : t('ミス なし！ すごい！', 'ミスなし！ お見事！')),
      ),
      h('div.panel.res-get',
        h('h2.panel-title', icon('star', 20), t('もらったもの', '獲得したもの')),
        out.stamp ? h('div.get-item', h('span.get-ic.stamp-ic', icon('heart', 22)), h('span', t('きょうの スタンプ', '今日のスタンプ'))) : null,
        ...newBadges.map(b => h('div.get-item', h('span.get-ic', icon(b.icon, 22)), h('span', t(b.kana, b.normal)), h('span.tag-new', 'NEW'))),
        ...newTitles.map(x => h('div.get-item', h('span.get-ic', icon('medal', 22)), h('span', t('しょうごう「', '称号「') + titleName(x) + '」'), h('span.tag-new', 'NEW'))),
        grown ? h('div.get-item', h('span.get-ic', icon('leaf', 22)), h('span', t(`キーピーが「${grown.kana}」に そだった！`, `キーピーが「${grown.normal}」に成長！`))) : null,
        newItems.length ? h('a.get-item.get-link', { href: '#/dressup' }, h('span.get-ic', icon('star', 22)), h('span', t('きせかえ ', '着せ替え ') + newItems.map(x => t(x.kana, x.normal)).join('・')), h('span.tag-new', 'NEW')) : null,
        (!out.stamp && !newBadges.length && !newTitles.length && !newItems.length) ? h('p.muted.small', t('あそぶと スタンプや バッジが もらえるよ', 'スタンプやバッジを集めよう')) : null,
        h('a.sublink.small', { href: '#/collection' }, t('コレクションを みる', 'コレクションを見る')),
      ),
    ),
    h('p.muted.small.center', h('span.kbd', 'Enter'), ' ', t('もういちど', 'もう一度'), '　', h('span.kbd', 'Esc'), ' ', t('ホーム', 'ホーム')),
  );

  // スコア送信（ランキング）
  async function send() {
    if (!r.ranked) return;
    if (!currentUser()) {
      rankLine.replaceChildren(icon('trophy', 16), ' ', t('ログインすると ランキングに のれるよ', 'ログインするとランキングに参加できます'), ' ', h('a', { href: '#/account' }, t('ログイン', 'ログイン')));
      return;
    }
    rankLine.textContent = t('ランキングに おくっているよ…', 'ランキングに送信中…');
    try {
      const x = await post('score', { mode: r.mode, grade: r.grade, lang: r.lang, chars: r.chars, keys: r.keys, miss: r.miss, ms: Math.round(r.ms) });
      rankLine.replaceChildren(icon('trophy', 16), ' ',
        x.rank ? t(`ランキング ${x.rank}い`, `ランキング ${x.rank}位`) : t('ランキングに おくったよ', 'ランキングに送信しました'),
        x.best ? t('（じこベスト！）', '（自己ベスト！）') : '', ' ',
        h('a', { href: `#/ranking?mode=${r.mode}&lang=${r.lang}` }, t('みる', '見る')));
    } catch (e) {
      rankLine.textContent = e.code === 'offline' ? t('いまは ランキングに おくれないよ', '今はランキングに送信できません') : e.message;
    }
  }

  let shownAt = performance.now();
  const live = document.getElementById('live');
  if (live) live.textContent = `${t('スコア', 'スコア')} ${fmtInt(r.score)}、${t('せいかく', '正確さ')} ${fmtPct(r.acc)}、${t('1ぷんの うちこみ', '1分あたりの打鍵')} ${fmtInt(r.cpm)}、${t('ランク', 'ランク')} ${rankName(rank)}`;

  return {
    el, title: t('けっか', '結果'),
    onShow() {
      shownAt = performance.now();
      countUp(scoreEl, r.score);
      if (out.best) { setTimeout(() => { sfx.best(); confetti(70); }, 500); }
      newBadges.forEach((b, i) => setTimeout(() => { sfx.stamp(); toast(t('バッジ ゲット！ ', 'バッジ獲得！ ') + t(b.kana, b.normal), 'good'); }, 900 + i * 700));
      const t0 = 900 + newBadges.length * 700;
      newTitles.forEach((x, i) => setTimeout(() => { sfx.stamp(); toast(t('しょうごう ゲット！ ', '称号獲得！ ') + titleName(x), 'good'); }, t0 + i * 700));
      if (grown) setTimeout(() => toast(t(`キーピーが「${grown.kana}」に そだったよ！`, `キーピーが「${grown.normal}」に成長しました！`), 'good'), t0 + newTitles.length * 700);
      if (newItems.length) setTimeout(() => toast(t('あたらしい きせかえが ふえたよ！', '新しい着せ替えアイテム！'), 'good'), t0 + (newTitles.length + (grown ? 1 : 0)) * 700);
      send();
      afterResult(r, schoolLine);
    },
    onKey(e) {
      if (e.repeat || performance.now() - shownAt < 700) { if (e.key.length === 1 || e.key === 'Enter') e.preventDefault(); return; }
      if (e.key === 'Enter' && !(e.target instanceof HTMLButtonElement) && !(e.target instanceof HTMLAnchorElement)) { e.preventDefault(); go(r.retry?.name || 'menu', r.retry?.params || {}); }
      else if (e.key === 'Escape') { e.preventDefault(); go('menu'); }
    },
  };
}
