// おちもの：上から落ちてくることばを打って消す。地面に着いたらライフが減る。
import { h, fmtPct } from '../dom.js';
import { get } from '../store.js';
import { t, modeName } from '../text.js';
import { Session, isImeKey } from '../session.js';
import { pool, pick, maxLenForGrade } from '../words.js';
import { toRomaji, isAscii } from '../engine.js';
import { createKeyboard } from '../keyboard.js';
import { sfx } from '../audio.js';
import { burst, floatText, bump } from '../fx.js';
import { icon } from '../mascot.js';
import { go } from '../router.js';
import { countdown, createImeHint, createPause, stat, watchBlur, swallow } from '../gamekit.js';
import { currentKind } from './menu.js';
import { keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { listPool } from '../mywords.js';

export default async function falling(params = {}) {
  const s = get();
  const grade = s.profile.grade;
  const L = params.list ? await listPool(params.list) : null; // じぶんの もんだい（mywords.js）
  const lang = L ? L.lang : s.profile.lang;
  let kind = currentKind(lang, grade);
  if (kind === 'sentences') kind = 'words'; // 文章は長すぎるのでことばで
  const src = L ? L.items : await pool({ lang, grade, kind });
  const max = Math.max(3, maxLenForGrade(grade) || 8);
  let bag = [];
  const draw = () => { if (!bag.length) bag = pick(src, 60, { maxLen: max, preferShort: grade <= 3 }); return bag.pop() || { t: 'a', k: 'a' }; };

  const LIVES = grade <= 2 ? 5 : grade <= 4 ? 4 : 3;
  const baseSpeed = 20 + Math.min(7, grade) * 5;     // px/秒
  let lives = LIVES;

  /* ---- 画面 ---- */
  const field = h('div.fall-field', { 'aria-label': t('ことばが おちてくる ばしょ', '言葉が落ちてくるエリア') }, h('div.fall-ground'));
  const ime = createImeHint();
  const livesEl = h('div.lives', { 'aria-label': '' });
  const stScore = stat(t('スコア', 'スコア'));
  const stCombo = stat(t('コンボ', 'コンボ'), '0', 'hud-combo');
  const stAcc = stat(t('せいかく', '正確さ'), '100%');
  const stWords = stat(t('けした', '消した'), '0', 'hud-main');
  const kb = s.settings.guide ? createKeyboard({ mini: true }) : null;
  const pauseBtn = h('button.btn-icon.hud-pause', { type: 'button', 'aria-label': t('いちじ ていし', '一時停止'), onclick: () => doPause() }, icon('pause'));
  const startHint = h('p.start-hint', h('span.kbd', 'Space'), ' ', t('で スタート', 'でスタート'));
  const startBox = h('div.overlay', h('div.pause-card', h('h2', modeName('falling')), h('p.muted', t(`ライフは ${LIVES}。じめんに つく まえに うとう！`, `ライフ${LIVES}。地面に着く前に打とう！`)), startHint));
  field.append(startBox, ime.el);
  const pause = createPause({ onResume: () => resume(), onQuit: () => { session.end(); go('menu'); } });
  field.appendChild(pause.el);
  const sr = h('p.sr-only', { 'aria-live': 'polite' });

  const el = h('section.play.falling',
    likelyNoKeyboard() ? keyboardNotice() : null,
    h('div.hud',
      h('div.hud-left', h('div.hud-title', h('span.hud-mode', modeName('falling')), livesEl)),
      h('div.hud-stats', stWords.el, stScore.el, stCombo.el, stAcc.el),
      pauseBtn,
    ),
    field, sr,
    kb ? h('div.fall-under', kb.el) : null,
  );

  function paintLives() {
    livesEl.replaceChildren(...Array.from({ length: LIVES }, (_, i) => h('span' + (i >= lives ? '.is-lost' : ''), icon('heart', 18))));
    livesEl.setAttribute('aria-label', t(`ライフ ${lives}`, `ライフ ${lives}`));
  }
  paintLives();

  /* ---- ことば ---- */
  const words = []; // { it, el, x, y, rEl }
  function spawn() {
    const it = draw();
    const fw = { it, y: -10, x: 10 + Math.random() * 80 };
    const r = isAscii(it.k) || lang === 'en' ? it.k : (toRomaji(it.k) || '');
    fw.rEl = h('span.fw-r', r);
    fw.el = h('div.fall-word', { style: { left: fw.x + '%' } },
      it.m ? h('span.fw-r', it.m) : null,
      h('span.fw-t', lang === 'en' || isAscii(it.k) ? it.k : it.t), lang === 'en' ? null : fw.rEl);
    field.appendChild(fw.el);
    // 横にはみ出さないように
    const w = fw.el.offsetWidth, W = field.clientWidth;
    if (W > 100 && w) {
      const half = Math.min(50, (w / 2 + 8) / W * 100);
      fw.x = Math.min(100 - half, Math.max(half, fw.x));
    } else fw.x = 50;
    fw.el.style.left = fw.x + '%';
    words.push(fw);
    return fw;
  }
  function lowest() {
    let best = null;
    for (const w of words) if (!w.dead && (!best || w.y > best.y)) best = w;
    return best;
  }
  function removeWord(w, popped) {
    w.dead = true;
    const i = words.indexOf(w); if (i >= 0) words.splice(i, 1);
    if (popped) { w.el.style.setProperty('--y', w.y + 'px'); w.el.classList.add('is-pop'); setTimeout(() => w.el.remove(), 320); }
    else w.el.remove();
  }

  let target = null;
  const session = new Session({
    lang,
    next: () => { target = lowest() || spawn(); target.el.classList.add('is-target'); return target.it; },
    onChange: (x) => paintTarget(x),
    onKey: (ok, ch, x) => {
      kb?.flash(ch, ok);
      if (ok) sfx.key(x.combo); else { sfx.miss(); target?.el.classList.remove('is-shake'); void target?.el.offsetWidth; target?.el.classList.add('is-shake'); }
      if (ok && x.combo && x.combo % 25 === 0) { sfx.combo(4); floatText(stCombo.el, x.combo + ' COMBO!', 'big'); bump(stCombo.el); }
      paintStats();
    },
    onWord: (it, x) => {
      sfx.word();
      const w = target;
      if (w) { burst(w.el, { n: 12 }); floatText(w.el, '+' + [...it.k].length); removeWord(w, true); }
      target = null;
      sr.textContent = '';
      paintStats(x);
    },
    onIme: () => ime.show(),
    onEnd: () => finish(),
  });

  function paintTarget(x) {
    if (!target || !x.m) return;
    if (lang === 'en' || isAscii(target.it.k)) {
      const fwT = target.el.querySelector('.fw-t');
      fwT.replaceChildren(h('b', { style: { color: 'var(--accent)' } }, x.m.typed), x.m.rest);
    } else {
      target.rEl.replaceChildren(h('b', x.m.typed), x.m.rest);
    }
    kb?.highlight(x.m.nextKeys);
    sr.textContent = target.it.t;
  }
  function paintStats() {
    const r = session.result();
    stScore.set(r.score); stCombo.set(session.combo); stWords.set(session.words);
    stAcc.set(fmtPct(r.acc).replace('.0%', '%'));
    stCombo.el.classList.toggle('is-hot', session.combo >= 10);
  }

  /* ---- 進行 ---- */
  let started = false, finished = false, raf = 0, last = 0, spawnIn = 0, beginning = false;
  function loop(now) {
    if (finished) return;
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    if (!session.paused) {
      const sec = session.elapsed() / 1000;
      const speed = baseSpeed + sec * 0.9;
      const H = field.clientHeight - 14;
      spawnIn -= dt;
      const cap = grade <= 2 ? 3 : grade <= 4 ? 4 : 5;
      if (spawnIn <= 0 && words.length < cap) { spawn(); spawnIn = Math.max(1.1, 3.4 - sec / 25) * (grade <= 2 ? 1.35 : 1); }
      for (const w of [...words]) {
        w.y += speed * dt;
        const hgt = w.el.offsetHeight;
        w.el.style.transform = `translate(-50%, ${w.y}px)`;
        w.el.classList.toggle('is-danger', w.y + hgt > H * 0.78);
        if (w.y + hgt >= H) {
          const wasTarget = w === target;
          removeWord(w, false);
          lives--; paintLives(); sfx.lose(); bump(livesEl, 'is-shake');
          if (lives <= 0) { session.end(); return; }
          if (wasTarget) { target = null; session.skip(); }
        }
      }
      // 目標より下に別のことばがあれば、打ちはじめていないなら乗りかえる
      const low = lowest();
      if (target && low && low !== target && session.m && session.m.keys === 0 && !session.m.typed) {
        target.el.classList.remove('is-target'); target.rEl.textContent = isAscii(target.it.k) || lang === 'en' ? '' : (toRomaji(target.it.k) || '');
        if (lang === 'en' || isAscii(target.it.k)) target.el.querySelector('.fw-t').textContent = target.it.k;
        target = null; session.skip();
      }
    }
    raf = requestAnimationFrame(loop);
  }

  async function begin() {
    if (started || beginning) return;
    beginning = true;
    startBox.remove();
    await countdown(field);
    if (finished) return;
    started = true;
    field.classList.add('is-live');
    session.start();
    paintTarget(session);
    last = performance.now();
    spawnIn = 0.6;
    raf = requestAnimationFrame(loop);
  }

  function finish() {
    if (finished) return;
    finished = true;
    cancelAnimationFrame(raf);
    sfx.finish();
    const r = session.result();
    go('result', {}, { ...r, mode: 'falling', lang, grade, kind, ranked: !L, list: L ? params.list : undefined, title: L ? L.name : modeName('falling'), retry: { name: 'falling', params: { list: L ? params.list : undefined } } });
  }

  function doPause() { if (!started || finished || pause.open) return; session.pause(); pause.show(); }
  function resume() { pause.hide(); session.resume(); last = performance.now(); }
  const unwatch = watchBlur(doPause);

  // 最初の 1 語を用意（Session は作った時点で next() を呼ぶ）
  paintStats();

  return {
    el, title: modeName('falling'),
    onKey(e) {
      if (pause.open) { if (e.key === ' ' || e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); resume(); } return; }
      if (e.key === 'Escape') { e.preventDefault(); doPause(); return; }
      if (isImeKey(e)) { ime.show(); return; }
      if (!started) { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); begin(); } return; }
      if (session.handle(e)) { e.preventDefault(); ime.hide(); } else swallow(e);
    },
    destroy() { finished = true; cancelAnimationFrame(raf); unwatch(); },
  };
}
