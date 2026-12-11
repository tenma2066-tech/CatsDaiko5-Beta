// えいご リスニング：ことばを よみあげ（speechSynthesis）で きいて、見ないで うつ。
// よみあげが 使えないブラウザでは、ことばを見せて ふつうの英語れんしゅうに なる。
import { h, fmtPct } from '../dom.js';
import { get, getLocal, setLocal } from '../store.js';
import { t } from '../text.js';
import { Session, isImeKey } from '../session.js';
import { pool, pick } from '../words.js';
import { createKeyboard } from '../keyboard.js';
import { sfx } from '../audio.js';
import { burst } from '../fx.js';
import { icon } from '../mascot.js';
import { keepy } from '../looks.js';
import { go } from '../router.js';
import { createImeHint, createPause, stat, watchBlur, swallow } from '../gamekit.js';
import { keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { canSpeak, speak, stopSpeaking } from '../speech.js';

const N = 10;
export const listenTitle = () => t('えいご リスニング', '英語リスニング');

/** ふつうの英語れんしゅうの「よみあげ」ボタン（play.js から使う） */
export function readAloudButton(lang) {
  let on = !!getLocal('speak.en', false), last = null;
  if (lang !== 'en' || !canSpeak()) return { el: null, item() {}, stop() {} };
  const el = h('button.btn-icon.hud-speak', {
    type: 'button', 'aria-pressed': String(on), title: t('よみあげ', '読み上げ'), 'aria-label': t('よみあげ', '読み上げ'),
    onclick: () => { on = !on; setLocal('speak.en', on); el.setAttribute('aria-pressed', String(on)); sfx.click(); if (on && last) speak(last.k); else stopSpeaking(); },
  }, icon(on ? 'sound' : 'mute'));
  const paint = () => el.replaceChildren(icon(on ? 'sound' : 'mute'));
  el.addEventListener('click', paint);
  return {
    el,
    item(it) { if (!it || it === last) return; last = it; if (on) setTimeout(() => speak(it.k), 120); },
    stop() { stopSpeaking(); },
  };
}

export default async function listen() {
  const s = get();
  const grade = s.profile.grade;
  const voice = canSpeak();
  const src = await pool({ lang: 'en', grade, kind: 'words' });
  // 1 語（スペースなし）で、学年に あう 長さ
  const maxLen = grade <= 2 ? 5 : grade <= 4 ? 7 : grade <= 6 ? 9 : 12;
  let cand = src.filter(x => /^[A-Za-z'-]+$/.test(x.k) && x.k.length <= maxLen);
  if (cand.length < N) cand = src;
  const items = pick(cand, N);
  let idx = 0;
  const next = () => (idx < items.length ? items[idx++] : null);

  let slow = !!getLocal('listen.slow', false);
  let hint = !!getLocal('listen.hint', grade <= 4);
  let peek = -1; // 「つぎの もじ」を見せている位置

  /* ---- 画面 ---- */
  const ime = createImeHint();
  const stProg = stat(t('すすみ', '進み'), `0/${items.length}`, 'hud-main');
  const stAcc = stat(t('せいかく', '正確さ'), '100%');
  const stCombo = stat(t('コンボ', 'コンボ'), '0', 'hud-combo');
  const bar = h('div.hud-bar', h('div.hud-bar-fill'));
  const pauseBtn = h('button.btn-icon.hud-pause', { type: 'button', 'aria-label': t('いちじ ていし', '一時停止'), onclick: () => doPause() }, icon('pause'));
  const kb = s.settings.guide ? createKeyboard({ mini: false }) : null;

  const slots = h('p.ls-slots', { 'aria-hidden': 'true' });
  const meaning = h('p.ls-meaning');
  const prev = h('p.ls-prev', { 'aria-live': 'polite' });
  const sr = h('p.sr-only', { 'aria-live': 'polite' });

  const playBtn = h('button.ls-play', { type: 'button', 'aria-label': t('もういちど きく', 'もう一度聞く'), onclick: () => say() },
    icon('sound', 44), h('span.ls-play-l', t('きく', '聞く')));
  const slowBtn = h('button.chip-btn.ls-slow', { type: 'button', 'aria-pressed': String(slow), onclick: () => { slow = !slow; setLocal('listen.slow', slow); slowBtn.setAttribute('aria-pressed', String(slow)); sfx.click(); say(); } }, t('ゆっくり', 'ゆっくり'));
  const hintBtn = h('button.chip-btn.ls-hint', { type: 'button', 'aria-pressed': String(hint), onclick: () => { hint = !hint; setLocal('listen.hint', hint); hintBtn.setAttribute('aria-pressed', String(hint)); sfx.click(); paint(); } }, t('いみを みる', '意味を見る'));
  const peekBtn = h('button.chip-btn.ls-peek', { type: 'button', onclick: () => { if (!session.m) return; peek = session.m.typed.length; sfx.click(); paint(); } }, t('つぎの もじ', '次の文字'));

  const stage = h('div.stage.ls-stage',
    bar,
    voice ? h('div.ls-top', playBtn, h('div.ls-tools', slowBtn, hintBtn, peekBtn)) :
      h('div.notice.notice-warn.ls-nov', icon('mute', 20), h('p', t('この ブラウザでは よみあげが つかえないよ。ことばを みて うってね。', 'このブラウザは読み上げに対応していません。単語を見て入力してください。'))),
    slots, meaning, prev, ime.el, sr,
  );
  const pause = createPause({ onResume: () => resume(), onQuit: () => { session.end(); go('menu'); } });
  stage.appendChild(pause.el);

  const el = h('section.play.listen',
    likelyNoKeyboard() ? keyboardNotice() : null,
    h('div.hud',
      h('div.hud-left', h('div.hud-mascot', keepy({ me: true, face: 'happy', size: 56 })), h('div.hud-title', h('span.hud-mode', listenTitle()), h('span.hud-kind', voice ? t('きいて うとう', '聞いて入力') : t('みて うとう', '見て入力')))),
      h('div.hud-stats', stProg.el, stCombo.el, stAcc.el),
      pauseBtn,
    ),
    stage,
    voice ? h('p.muted.small.center', h('span.kbd', 'Enter'), ' ', t('もういちど きく', 'もう一度聞く')) : null,
    kb ? h('div.guide', kb.el) : null,
  );

  function say() { const it = session.item; if (voice && it) speak(it.k, { slow }); }

  function paint() {
    const m = session.m, it = session.item;
    if (!m || !it) return;
    const typed = m.typed.length;
    slots.replaceChildren(...[...m.text].map((c, i) => {
      if (i < typed) return h('span.ls-c.is-done', c);
      const show = !voice || i === peek;
      return h('span.ls-c' + (i === typed ? '.is-cur' : '') + (show ? '.is-peek' : ''), c === ' ' ? ' ' : show ? c : '');
    }));
    meaning.textContent = it.m ? t('いみ： ', '意味：') + it.m : '';
    meaning.hidden = !(hint || !voice) || !it.m;
    kb?.highlight(!voice || peek === typed ? m.nextKeys : []);
    const r = session.result();
    stProg.set(`${Math.min(session.words, items.length)}/${items.length}`);
    stAcc.set(fmtPct(r.acc).replace('.0%', '%'));
    stCombo.set(session.combo);
    bar.firstChild.style.transform = `scaleX(${session.words / items.length})`;
  }

  let finished = false;
  let lastItem = null;
  const session = new Session({
    lang: 'en', next,
    onChange: (x) => {
      if (x.item !== lastItem) { lastItem = x.item; peek = -1; slots.classList.remove('wb-in'); void slots.offsetWidth; slots.classList.add('wb-in'); setTimeout(say, 250); sr.textContent = voice ? t('つぎの ことば', '次の単語') : x.item.k; }
      paint();
    },
    onKey: (ok, ch) => {
      kb?.flash(ch, ok);
      if (ok) sfx.key(session.combo); else { sfx.miss(); slots.classList.remove('is-shake'); void slots.offsetWidth; slots.classList.add('is-shake'); }
      paint();
    },
    onWord: (it) => {
      sfx.word(); burst(slots, { n: 10 });
      prev.replaceChildren(icon('check', 18), ' ', h('b', { lang: 'en' }, it.k), it.m ? `（${it.m}）` : '');
    },
    onIme: () => ime.show(),
    onEnd: () => finish(),
  });
  lastItem = session.item;

  function finish() {
    if (finished) return;
    finished = true;
    stopSpeaking();
    sfx.finish();
    const r = session.result();
    go('result', {}, { ...r, mode: 'listen', lang: 'en', grade, kind: 'words', ranked: false, title: listenTitle(), retry: { name: 'listen', params: {} } });
  }
  function doPause() { if (finished || pause.open) return; session.pause(); pause.show(); }
  function resume() { pause.hide(); session.resume(); }
  const unwatch = watchBlur(doPause);
  paint();

  return {
    el, title: listenTitle(),
    onShow() { setTimeout(say, 350); },
    onKey(e) {
      if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
      if (pause.open) { if (e.key === ' ' || e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); resume(); } return; }
      if (e.key === 'Escape') { e.preventDefault(); doPause(); return; }
      if (e.key === 'Enter') { if (!(e.target instanceof HTMLButtonElement)) { e.preventDefault(); say(); } return; }
      if (isImeKey(e)) { ime.show(); return; }
      if (session.handle(e)) { e.preventDefault(); ime.hide(); } else swallow(e);
    },
    destroy() { finished = true; unwatch(); stopSpeaking(); },
  };
}
