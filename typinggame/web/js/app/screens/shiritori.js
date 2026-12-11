// しりとりタイピング：まえの ことばの さいごの もじから はじまる ことばを、3つの こうほから えらんで うつ。
// 日本語は「ん」で おわる ことばを えらぶと おしまい。英語モードは さいごの アルファベットで つなぐ。
import { h, put, shuffle, reducedMotion, sleep } from '../dom.js';
import { get, update } from '../store.js';
import { t } from '../text.js';
import { isImeKey, printable } from '../session.js';
import { matcherFor, toRomaji, engine } from '../engine.js';
import { enWords, maxLenForGrade } from '../words.js';
import { createKeyboard } from '../keyboard.js';
import { sfx } from '../audio.js';
import { burst, floatText, bump, confetti } from '../fx.js';
import { mascot, icon } from '../mascot.js';
import { go } from '../router.js';
import { createImeHint, createPause, stat, watchBlur, swallow } from '../gamekit.js';
import { screenHead, button, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { record } from '../ranks.js';
import { rsfx } from '../rpg/sfx.js';
import { lastKana, endsN, canStart, turnSeconds } from '../shiritori-rules.js';

const GOAL = 30;

async function jaDict(grade) {
  const top = Math.max(2, Math.min(7, grade));
  const out = [];
  const seen = new Set();
  const maxLen = (maxLenForGrade(grade) || 9) + 1;
  for (let g = 1; g <= top; g++) {
    let arr = [];
    try { arr = (await import(`../../data/ja-g${g}.js`)).default; } catch { /* なし */ }
    for (const x of arr || []) {
      const k = String(x?.k || '');
      if (!/^[ぁ-ゖー]{2,}$/.test(k) || [...k].length > maxLen || seen.has(k)) continue;
      if (!canStart(k)) continue;
      if (engine().isTypeable && !engine().isTypeable(k)) continue;
      seen.add(k);
      out.push({ t: String(x.t || k), k, g });
    }
  }
  return out;
}

async function enDict(grade) {
  const arr = await enWords(grade);
  const seen = new Set();
  const maxLen = Math.max(4, (maxLenForGrade(grade) || 9) + 1);
  return arr.filter(x => /^[a-z]{2,}$/.test(x.k) && x.k.length <= maxLen && !seen.has(x.k) && seen.add(x.k)).map(x => ({ t: x.k, k: x.k, m: x.m || '' }));
}

export default async function shiritori() {
  const s = get();
  const grade = s.profile.grade;
  const lang = s.profile.lang === 'en' ? 'en' : 'ja';
  const JA = lang === 'ja';
  const dict = JA ? await jaDict(grade) : await enDict(grade);
  const head = JA ? (k) => [...k][0] : (k) => k[0];
  const tail = JA ? lastKana : (k) => k[k.length - 1];
  const index = new Map();
  for (const w of dict) { const f = head(w.k); if (!index.has(f)) index.set(f, []); index.get(f).push(w); }
  const used = new Set();
  const followers = (c) => (index.get(c) || []).filter(w => !used.has(w.k) && !(JA && endsN(w.k)));
  const LIMIT = turnSeconds(grade);

  /* ---- じょうたい ---- */
  let chain = 0;         // じぶんが つなげた かず
  let need = '';         // つぎに はじまる もじ
  let cands = [];        // { w, m, el, rEl, out }
  let locked = null;
  let phase = 'ready';   // ready | me | cpu | end
  let left = LIMIT;
  let keys = 0, miss = 0, combo = 0, maxCombo = 0, playMs = 0, chars = 0;
  const keyStat = {}, missMap = {};

  /* ---- 画面 ---- */
  const ime = createImeHint();
  const stChain = stat(t('つながった', 'つないだ数'), '0', 'hud-main');
  const stBest = stat(t('ベスト', 'ベスト'), String(bestOf()));
  const stTime = stat(t('のこり', '残り'), String(LIMIT));
  const pauseBtn = h('button.btn-icon.hud-pause', { type: 'button', 'aria-label': t('いちじ ていし', '一時停止'), onclick: () => doPause() }, icon('pause'));
  const chainEl = h('div.shiri-chain', { 'aria-label': t('つながった ことば', 'つながった言葉') });
  const needK = h('span.shiri-need-k');
  const needBox = h('div.shiri-need', h('span', t('つぎは', '次は')), needK, h('span', JA ? t('から はじまる ことば', 'から始まる言葉') : t('ではじまる たんご', 'で始まる単語')));
  const cpuFace = h('div', mascot({ avatar: 1, face: 'idle', size: 64 }));
  const cpuWord = h('div.shiri-cpu-word', { 'aria-live': 'polite' });
  const cpuBox = h('div.shiri-cpu', cpuFace, h('div', h('p.muted.small', 'CPU'), cpuWord));
  const candBox = h('div.shiri-cands', { role: 'group', 'aria-label': t('こうほ', '候補') });
  const timer = h('div.shiri-timer', { 'aria-hidden': 'true' }, h('span'));
  const kb = s.settings.guide ? createKeyboard({ mini: true }) : null;
  const sr = h('p.sr-only', { 'aria-live': 'assertive' });

  const rule = JA
    ? t('まえの ことばの さいごの もじから はじまる ことばを えらんで うとう。「ん」で おわると まけ！', '前の言葉の最後の文字から始まる言葉を選んで打とう。「ん」で終わる言葉を選ぶと負け！')
    : t('まえの たんごの さいごの もじで はじまる たんごを うとう。', '前の単語の最後の文字で始まる単語を打とう。');
  const startCard = h('div.overlay.shiri-start',
    h('div.pause-card',
      h('h2', t('しりとりタイピング', 'しりとりタイピング')),
      h('p.shiri-rule', rule),
      h('p.muted.small', t(`1ターン ${LIMIT}びょう ・ ${GOAL}こ つなげたら クリア`, `1ターン${LIMIT}秒・${GOAL}個つないだらクリア`)),
      h('p.muted.small', [h('span.kbd', '1'), h('span.kbd', '2'), h('span.kbd', '3'), t(' で えらぶ ことも できるよ ・ ', ' で候補を選べます・'), h('span.kbd', 'Backspace'), t(' で やりなおし', ' でやり直し')]),
      h('p.start-hint', h('span.kbd', 'Space'), ' ', t('で スタート', 'でスタート')),
      button(t('スタート', 'スタート'), { kind: 'primary', icon: 'play', onclick: () => begin(), attrs: { id: 'shiri-start' } }),
    ));
  const pause = createPause({ onResume: () => resume(), onQuit: () => { phase = 'end'; go('menu'); } });
  const endBox = h('div.overlay.shiri-end', { hidden: true });
  const stageEl = h('div.shiri-stage', chainEl, cpuBox, h('div.shiri-turn', needBox), timer, candBox, ime.el, startCard, pause.el, endBox);

  const el = h('section.shiri', { dataset: { lang } },
    likelyNoKeyboard() ? keyboardNotice() : null,
    screenHead(t('しりとりタイピング', 'しりとりタイピング'), { sub: JA ? t('にほんご', '日本語') : t('えいご（さいごの もじで つなぐ）', '英語（最後の文字でつなぐ）'), extra: h('div.shiri-hud', h('div.hud-stats', stChain.el, stTime.el, stBest.el), pauseBtn) }),
    stageEl, kb ? kb.el : null, sr,
  );

  function bestOf() { return Number(get().shiritori?.best?.[lang]) || 0; }

  function addLink(w, who) {
    if (chainEl.children.length) chainEl.appendChild(h('span.shiri-arrow', '→'));
    const tl = tail(w.k);
    const txt = JA ? w.t : w.k;
    chainEl.appendChild(h('span.shiri-link' + (who === 'cpu' ? '.is-cpu' : '.is-me'), txt, JA && w.t !== w.k ? h('small.muted', `（${w.k}）`) : null, h('b', tl)));
    chainEl.scrollLeft = chainEl.scrollWidth;
  }

  function setNeed(c) {
    need = c;
    needK.textContent = JA ? c : c.toUpperCase();
    bump(needK, 'is-pop');
  }

  /* ---- じぶんの ばん ---- */
  function deal() {
    const pool = (index.get(need) || []).filter(w => !used.has(w.k));
    const safe = shuffle(pool.filter(w => !(JA && endsN(w.k))));
    // つぎに つづけやすい ことばを 先に
    safe.sort((a, b) => Math.min(3, followers(tail(b.k)).length) - Math.min(3, followers(tail(a.k)).length));
    const picks = safe.slice(0, 3);
    const traps = JA ? shuffle(pool.filter(w => endsN(w.k))) : [];
    // ときどき「ん」で おわる ことばが まざる（えらぶと おしまい）
    if (traps.length && chain >= 1 && (picks.length < 3 || Math.random() < 0.4)) {
      if (picks.length >= 3) picks[2] = traps[0]; else picks.push(traps[0]);
    }
    return shuffle(picks);
  }

  function myTurn() {
    const list = deal();
    if (!list.length) { finish('stuck-me'); return; }
    phase = 'me';
    left = LIMIT;
    locked = null;
    cands = list.map((w, i) => {
      const m = matcherFor(w, lang);
      const rEl = h('span.shiri-cand-r');
      const el2 = h('button.shiri-cand', {
        type: 'button',
        dataset: { k: w.k, r: JA ? (toRomaji(w.k) || '') : w.k, safe: JA && endsN(w.k) ? '0' : '1' },
        onclick: () => lock(i),
      },
      h('span.kbd.shiri-cand-n', String(i + 1)),
      h('span.shiri-cand-t', JA ? w.t : w.k),
      JA && w.t !== w.k ? h('span.shiri-cand-k', w.k) : null,
      !JA && w.m ? h('span.shiri-cand-m', w.m) : null,
      JA ? rEl : null,
      h('span.shiri-cand-end', t('さいご「', '最後「') + (JA ? tail(w.k) : tail(w.k).toUpperCase()) + t('」', '」')),
      );
      return { w, m, el: el2, rEl, out: false };
    });
    candBox.replaceChildren(...cands.map(c => c.el));
    paintCands();
    sr.textContent = t('きみの ばん', 'あなたの番') + '：' + cands.map(c => c.w.t).join('、');
  }

  function alive() { return locked ? [locked] : cands.filter(c => !c.out); }

  function paintCands() {
    for (const c of cands) {
      c.el.classList.toggle('is-out', c.out || (locked && locked !== c));
      c.el.classList.toggle('is-locked', locked === c);
      c.el.classList.toggle('is-live', !c.out && !!c.m.typed && !locked);
      if (JA) c.rEl.replaceChildren(h('b', c.m.typed), c.m.rest);
      else c.el.querySelector('.shiri-cand-t').replaceChildren(h('b', { style: { color: 'var(--accent)' } }, c.m.typed), c.m.rest);
    }
    const nk = new Set();
    for (const c of alive()) for (const k of c.m.nextKeys) nk.add(k);
    kb?.highlight([...nk]);
  }

  function resetTyping() {
    for (const c of cands) { c.m = matcherFor(c.w, lang); c.out = false; }
    locked = null;
    paintCands();
  }

  function lock(i) {
    if (phase !== 'me' || !cands[i]) return;
    sfx.click();
    for (const c of cands) { c.m = matcherFor(c.w, lang); c.out = false; }
    locked = cands[i];
    paintCands();
  }

  function typeKey(ch) {
    const lo = ch.toLowerCase();
    const list = alive();
    const expect = (list[0]?.m.nextKeys[0] || '').toLowerCase();
    const ok = list.filter(c => c.m.nextKeys.some(k => k.toLowerCase() === lo));
    const ks = keyStat[expect] || (keyStat[expect] = { n: 0, miss: 0, lat: 0 });
    if (!ok.length) {
      miss++; combo = 0; ks.miss++; if (expect) missMap[expect] = (missMap[expect] || 0) + 1;
      sfx.miss(); kb?.flash(ch, false);
      for (const c of list) { c.el.classList.remove('is-shake'); void c.el.offsetWidth; c.el.classList.add('is-shake'); }
      return;
    }
    keys++; combo++; maxCombo = Math.max(maxCombo, combo); ks.n++;
    sfx.key(combo); kb?.flash(ch, true);
    for (const c of list) { if (ok.includes(c)) c.m.input(ch); else c.out = true; }
    const done = ok.find(c => c.m.done);
    paintCands();
    if (done) chose(done);
  }

  async function chose(c) {
    const w = c.w;
    used.add(w.k);
    chars += [...w.k].length;
    phase = 'cpu';
    addLink(w, 'me');
    burst(c.el, { n: 12 });
    if (JA && endsN(w.k)) { finish('n', w); return; }
    chain++;
    stChain.set(chain);
    bump(stChain.el);
    rsfx.chain(chain);
    floatText(c.el, '+1');
    if (chain >= GOAL) { finish('goal'); return; }
    setNeed(tail(w.k));
    candBox.replaceChildren();
    await cpuTurn();
  }

  /* ---- CPU の ばん ---- */
  async function cpuTurn() {
    phase = 'cpu';
    cpuFace.replaceChildren(mascot({ avatar: 1, face: 'wow', size: 64 }));
    cpuWord.replaceChildren(h('span.muted', t('かんがえちゅう…', '考え中…')));
    await wait(reducedMotion() ? 200 : 700);
    if (phase === 'end') return;
    const pool = followers(need);
    // プレイヤーが つづけやすい ことば（つぎの もじから 2つ いじょう えらべる）を えらぶ
    const good = shuffle(pool.filter(w => followers(tail(w.k)).filter(x => x.k !== w.k).length >= 2));
    const w = good[0] || shuffle(pool)[0];
    if (!w) { finish('stuck-cpu'); return; }
    used.add(w.k);
    const letters = [...(JA ? w.k : w.k)];
    for (let i = 1; i <= letters.length; i++) {
      if (phase === 'end') return;
      put(cpuWord, letters.slice(0, i).join(''), i < letters.length ? h('span.is-typing', '') : null);
      rsfx.cpu();
      await wait(reducedMotion() ? 0 : 110);
    }
    put(cpuWord, JA ? w.t : w.k, JA && w.t !== w.k ? h('small.muted', `（${w.k}）`) : null);
    cpuFace.replaceChildren(mascot({ avatar: 1, face: 'happy', size: 64 }));
    addLink(w, 'cpu');
    setNeed(tail(w.k));
    if (!followers(need).length) { finish('stuck-me'); return; }
    myTurn();
  }

  // ひとやすみ中は とまる sleep
  async function wait(ms) {
    let rest = ms;
    while (rest > 0) {
      const step = Math.min(rest, 50);
      await sleep(step);
      if (!paused) rest -= step;
      if (phase === 'end') return;
    }
  }

  /* ---- おわり ---- */
  function finish(why, w = null) {
    if (phase === 'end') return;
    phase = 'end';
    cancelAnimationFrame(raf);
    const total = keys + miss;
    const acc = total ? keys / total : 1;
    const ms = Math.max(1, playMs);
    if (keys > 0) record({ lang, mode: 'shiritori', keys, miss, chars, words: chain, ms, acc, cpm: keys / (ms / 60000), score: Math.round(chars * acc * acc), maxCombo, missMap, keyStat, ranked: false, grade });
    const prev = bestOf();
    const isBest = chain > prev;
    update(x => {
      const o = x.shiritori && typeof x.shiritori === 'object' ? x.shiritori : {};
      o.best = { ...(o.best || {}), [lang]: Math.max(prev, chain) };
      o.plays = (Number(o.plays) || 0) + 1;
      x.shiritori = o;
    });
    const win = why === 'goal' || why === 'stuck-cpu';
    let title, msg, face;
    if (why === 'n') {
      title = t('「ん」で おわっちゃった！', '「ん」で終わってしまった！');
      msg = t(`「${w.t}」は「ん」で おわるから、つづけられないね。でも ${chain}こ つなげたよ！`, `「${w.t}」は「ん」で終わるので続けられません。でも${chain}個つなげました！`);
      face = 'wow';
    } else if (why === 'time') {
      title = t('じかんぎれ！', '時間切れ！');
      msg = t(`${chain}こ つなげたよ。つぎは もっと はやく うってみよう！`, `${chain}個つなげました。次はもっと速く！`);
      face = 'sad';
    } else if (why === 'stuck-cpu') {
      title = t('CPUが こまっちゃった！ きみの かち！', 'CPUが降参！ あなたの勝ち！');
      msg = t(`つづく ことばが なくなったよ。${chain}こ つなげた！`, `続く言葉がなくなりました。${chain}個つなげました！`);
      face = 'happy';
    } else if (why === 'stuck-me') {
      title = t('つづく ことばが なくなった！', '続く言葉がなくなった！');
      msg = t(`ひきわけだね。${chain}こ つなげたよ。`, `引き分け。${chain}個つなげました。`);
      face = 'idle';
    } else {
      title = t(`${GOAL}こ つながった！ クリア！`, `${GOAL}個つながった！ クリア！`);
      msg = t('すごい！ しりとり めいじんだ！', 'すごい！ しりとり名人！');
      face = 'happy';
    }
    if (win || isBest) { sfx.best(); if (!reducedMotion()) confetti(win ? 80 : 40); } else rsfx.lose();
    const again = button(t('もういちど', 'もう一度'), { kind: 'primary', icon: 'play', onclick: () => go('shiritori', { r: Date.now() % 100000 }), attrs: { id: 'shiri-again' } });
    endBox.replaceChildren(h('div.pause-card',
      mascot({ avatar: get().profile.avatar, face, size: 84 }),
      h('h2', title),
      h('p.shiri-big.num', String(chain)),
      h('p.muted', t('つながった かず', 'つないだ数') + (isBest ? t(' ・ ベスト こうしん！', ' ・ ベスト更新！') : '')),
      h('p', msg),
      h('div.row.center-row', again, button(t('メニュー', 'メニュー'), { kind: 'ghost', onclick: () => go('menu') })),
    ));
    endBox.hidden = false;
    endBox.dataset.why = why;
    again.focus();
    sr.textContent = title;
  }

  /* ---- 進行 ---- */
  let raf = 0, last = 0, paused = false;
  function loop(now) {
    if (phase === 'end') return;
    const dt = Math.min(0.1, (now - last) / 1000); last = now;
    if (!paused) {
      playMs += dt * 1000;
      if (phase === 'me') {
        const before = Math.ceil(left);
        left -= dt;
        const sec = Math.max(0, Math.ceil(left));
        stTime.set(sec);
        if (sec < before && sec <= 3 && sec > 0) rsfx.tick();
        timer.firstChild.style.transform = `scaleX(${Math.max(0, left / LIMIT)})`;
        timer.classList.toggle('is-low', left < 5);
        stTime.el.classList.toggle('is-low', left < 5);
        if (left <= 0) { finish('time'); return; }
      }
    }
    raf = requestAnimationFrame(loop);
  }

  async function begin() {
    if (phase !== 'ready') return;
    startCard.remove();
    phase = 'cpu';
    last = performance.now();
    raf = requestAnimationFrame(loop);
    // さいしょは CPU から
    let first;
    if (JA) first = { t: 'しりとり', k: 'しりとり' };
    else first = shuffle(dict.filter(w => followers(tail(w.k)).length >= 3))[0] || dict[0];
    used.add(first.k);
    cpuWord.replaceChildren(JA ? first.t : first.k);
    addLink(first, 'cpu');
    setNeed(tail(first.k));
    if (!followers(need).length) { finish('stuck-me'); return; }
    myTurn();
  }

  function doPause() { if (phase === 'ready' || phase === 'end' || pause.open) return; paused = true; pause.show(); }
  function resume() { pause.hide(); paused = false; last = performance.now(); }
  const unwatch = watchBlur(doPause);

  return {
    el, title: t('しりとりタイピング', 'しりとりタイピング'),
    onKey(e) {
      if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
      if (pause.open) { if (e.key === ' ' || e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); resume(); } return; }
      if (phase === 'end') return;
      if (e.key === 'Escape') { e.preventDefault(); doPause(); return; }
      if (isImeKey(e)) { ime.show(); return; }
      if (phase === 'ready') { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); begin(); } return; }
      if (phase !== 'me') { swallow(e); return; }
      if (e.key === 'Backspace') { e.preventDefault(); resetTyping(); return; }
      if (/^[1-3]$/.test(e.key)) { e.preventDefault(); lock(Number(e.key) - 1); return; }
      const ch = printable(e);
      if (!ch || ch === ' ') { swallow(e); return; }
      e.preventDefault();
      ime.hide();
      typeKey(ch);
    },
    destroy() { phase = 'end'; cancelAnimationFrame(raf); unwatch(); },
  };
}
