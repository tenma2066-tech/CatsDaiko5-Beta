// 出題の表示（ことば・かな・ローマ字ガイド）とキーボード／ゆびガイドをまとめた部品。
import { h, clear } from './dom.js';
import { createKeyboard, createHands } from './keyboard.js';
import { get } from './store.js';
import { t } from './text.js';

export function createBoard({ lang, keyboard = true, hands = true, mini = false } = {}) {
  const st = get().settings;
  const showKb = keyboard && st.guide;
  const showHands = hands && st.guide;
  const showRomaji = st.romaji;

  const meaning = h('p.wb-meaning');
  const disp = h('p.wb-disp', { lang: lang === 'en' ? 'en' : 'ja' });
  const units = h('p.wb-units', { 'aria-hidden': 'true' });
  const next = h('p.wb-next');
  const word = h('div.wb', { dataset: { lang } }, meaning, disp, units);
  const kb = showKb ? createKeyboard({ mini }) : null;
  const hd = showHands ? createHands() : null;
  const guide = (kb || hd) ? h('div.guide', hd ? hd.el : null, kb ? kb.el : null) : null;
  const sr = h('p.sr-only', { 'aria-live': 'polite' });

  let lastItem = null;
  function render(s) {
    const m = s.m;
    if (!m) return;
    const it = s.item;
    if (it !== lastItem) {
      lastItem = it;
      meaning.textContent = it.m || '';
      meaning.hidden = !it.m;
      if (lang === 'en' || /^[\x20-\x7e]+$/.test(it.k)) {
        disp.textContent = '';
        disp.hidden = true;
      } else {
        disp.hidden = it.t === it.k;
        disp.textContent = it.t;
      }
      word.classList.remove('wb-in'); void word.offsetWidth; word.classList.add('wb-in');
      sr.textContent = (it.t || it.k) + (it.m ? '（' + it.m + '）' : '');
      word.classList.toggle('wb-long', [...it.k].length > 14);
      word.classList.toggle('wb-xlong', [...it.k].length > 26);
    }
    clear(units);
    const ascii = lang === 'en' || /^[\x20-\x7e]+$/.test(it.k);
    units.classList.toggle('wb-ascii', ascii);
    for (const u of m.units) {
      if (ascii) {
        units.appendChild(h('span.u.u-' + u.state + (u.kana === ' ' ? '.u-space' : ''), u.kana === ' ' ? ' ' : u.kana));
        continue;
      }
      const r = h('span.u-r', u.typed ? h('b', u.typed) : null, showRomaji ? u.rest : '');
      units.appendChild(h('span.u.u-' + u.state + (u.kana === ' ' || u.kana === '　' ? '.u-space' : ''), h('span.u-k', u.kana === ' ' ? ' ' : u.kana), r));
    }
    const nk = m.nextKeys || [];
    kb?.highlight(nk);
    hd?.show(nk[0]);
  }
  function flash(ch, ok) {
    kb?.flash(ch, ok);
    if (!ok) { word.classList.remove('is-shake'); void word.offsetWidth; word.classList.add('is-shake'); }
  }
  return { el: h('div.board', word, sr), word, guide, render, flash, kb, next, hint: () => t('つぎ', '次') };
}
