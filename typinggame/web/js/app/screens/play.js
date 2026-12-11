// れんしゅう・タイムアタック・にがてキー とっくん・レッスン の画面。
import { h, fmtPct, shuffle } from '../dom.js';
import { get } from '../store.js';
import { t, modeName } from '../text.js';
import { Session, isImeKey } from '../session.js';
import { createBoard } from '../board.js';
import { pool, pick, lessons, maxLenForGrade } from '../words.js';
import { toRomaji, isAscii } from '../engine.js';
import { sfx } from '../audio.js';
import { burst, floatText, bump } from '../fx.js';
import { mascot, icon } from '../mascot.js';
import { go } from '../router.js';
import { countdown, createImeHint, createPause, stat, watchBlur, swallow } from '../gamekit.js';
import { currentKind } from './menu.js';
import { weakKeys } from '../ranks.js';
import { keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { extSource } from '../playsrc.js';
import { listPool } from '../mywords.js';
import { keepy } from '../looks.js';
import { readAloudButton } from './listen.js';

const TA_MS = 60000;
const PRACTICE_N = 10;

/** にがてキーの練習問題を作る */
async function weakItems(lang, grade, kind) {
  const weak = weakKeys(5).map(x => x.k);
  const keys = weak.length ? weak : ['f', 'j', 'd', 'k'];
  const out = [];
  // キーだけの練習（ホーム＋にがて）
  for (let i = 0; i < 4; i++) {
    const a = keys[i % keys.length], b = keys[(i + 1) % keys.length];
    const s = [a, a, b, a, b, b].join('');
    out.push({ t: s.toUpperCase(), k: s, drill: true });
  }
  // にがてキーをふくむことば
  const p = await pool({ lang, grade, kind: kind === 'letters' ? 'words' : kind === 'sentences' ? 'words' : kind });
  const scored = p.slice(0, 1500).map(it => {
    const r = (lang === 'en' || isAscii(it.k) ? it.k : toRomaji(it.k)) || '';
    let sc = 0; for (const ch of r.toLowerCase()) if (keys.includes(ch)) sc++;
    return { it, sc: sc / Math.max(4, r.length) };
  }).filter(x => x.sc > 0).sort((a, b) => b.sc - a.sc);
  const words = shuffle(scored.slice(0, 40)).slice(0, 10).map(x => x.it);
  return { items: shuffle(out.concat(words)), weak };
}

export default async function play(params) {
  const s = get();
  // 毎日のおだい・授業用リンクのかだい（playsrc.js）は 出題・時間・結果を外から決める
  const ext = await extSource(params, s);
  if (ext && ext.redirect) return ext;
  const mode = ext ? ext.mode : ['practice', 'timeattack', 'weak', 'lesson'].includes(params.mode) ? params.mode : 'practice';
  const grade = s.profile.grade;
  let lang = ext ? ext.lang : s.profile.lang;
  const kind = currentKind(lang, grade);
  const LIMIT = ext?.limitMs || TA_MS;
  const timed = mode === 'timeattack' || !!ext?.limitMs;
  const fmtLeft = (ms) => { const sec = Math.ceil(ms / 1000); return LIMIT > 60000 ? `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}` : String(sec); };

  /* ---- 出題を用意 ---- */
  let items = [], title = modeName(mode), lesson = null, weakInfo = [];
  if (ext) {
    items = ext.items; title = ext.title;
  } else if (mode === 'lesson') {
    const all = await lessons();
    lesson = all.find(x => x.id === params.id);
    if (!lesson) return { redirect: { name: 'lessons' } };
    title = lesson.title;
    const raw = lesson.items.map(x => typeof x === 'string' ? x : (x.k || x.t || ''));
    items = raw.filter(Boolean).map(x => ({ t: x, k: x }));
    lang = lesson.mode === 'en' || (lesson.mode !== 'ja' && items.every(x => /^[\x20-\x7e]+$/.test(x.k))) ? 'en' : 'ja';
  } else if (params.list && mode !== 'weak') {
    // じぶんの もんだい・ローマ字ひょうの行（mywords.js）
    const L = await listPool(params.list);
    if (!L) return { redirect: { name: 'menu' } };
    lang = L.lang; title = L.name;
    items = pick(L.items, timed ? 200 : Math.min(20, L.items.length));
  } else if (mode === 'weak') {
    const r = await weakItems(lang, grade, kind);
    items = r.items; weakInfo = r.weak;
  } else {
    const p = await pool({ lang, grade, kind });
    const n = timed ? 200 : PRACTICE_N;
    items = pick(p, n, { maxLen: timed ? maxLenForGrade(grade) : maxLenForGrade(grade) + 2, preferShort: grade <= 2 });
  }
  if (!items.length) items = [{ t: 'asdf', k: 'asdf' }];

  let idx = 0;
  const total = timed ? 0 : items.length;
  const next = () => {
    if (timed) { if (idx >= items.length) idx = 0; return items[idx++]; }
    return idx < items.length ? items[idx++] : null;
  };

  /* ---- 画面 ---- */
  const board = createBoard({ lang, keyboard: true, hands: mode !== 'timeattack' });
  const ime = createImeHint();
  const face = keepy({ me: true, face: 'idle', size: 56 });
  const faceBox = h('div.hud-mascot', face);
  const setFace = (f) => { const m = keepy({ me: true, face: f, size: 56 }); faceBox.replaceChildren(m); };

  const stScore = stat(t('スコア', 'スコア'), '0');
  const stCombo = stat(t('コンボ', 'コンボ'), '0', 'hud-combo');
  const stAcc = stat(t('せいかく', '正確さ'), '100%');
  const stProg = stat(timed ? t('のこり', '残り') : t('すすみ', '進み'), timed ? fmtLeft(LIMIT) : `0/${total}`, 'hud-main');
  const bar = h('div.hud-bar', h('div.hud-bar-fill'));
  const barFill = bar.firstChild;

  const pauseBtn = h('button.btn-icon.hud-pause', { type: 'button', 'aria-label': t('いちじ ていし', '一時停止'), onclick: () => doPause() }, icon('pause'));
  const readAloud = readAloudButton(lang); // 英語の「よみあげ」（listen.js）
  const hud = h('div.hud',
    h('div.hud-left', faceBox, h('div.hud-title', h('span.hud-mode', title), h('span.hud-kind', lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')))),
    h('div.hud-stats', stProg.el, stScore.el, stCombo.el, stAcc.el),
    lang === 'en' ? readAloud.el : null,
    pauseBtn,
  );
  const startHint = h('p.start-hint', h('span.kbd', 'Space'), ' ', t('か さいしょの もじを うつと はじまるよ', 'または最初の文字を打つとスタート'));
  const stage = h('div.stage', bar, board.el, ime.el, startHint);
  const pause = createPause({ onResume: () => resume(), onQuit: () => { session.end(); go('menu'); } });
  stage.appendChild(pause.el);

  const weakNote = mode === 'weak' ? h('div.notice.weak-note', icon('target', 20),
    h('p', weakInfo.length
      ? [t('にがてな キー： ', '苦手なキー：'), ...weakInfo.map(k => h('span.kbd', k.toUpperCase())), ' ', t('を とっくん しよう', 'を集中練習')]
      : t('まだ データが すくないよ。まずは ホームポジションの キーで れんしゅう！', 'まだ記録が少ないので、ホームポジションから練習します'))) : null;

  const el = h('section.play', { dataset: { mode } },
    likelyNoKeyboard() ? keyboardNotice() : null,
    hud, weakNote, stage, board.guide,
  );

  /* ---- ゲームの進行 ---- */
  let started = false, finished = false, raf = 0;
  const session = new Session({
    lang, next,
    onChange: (x) => { board.render(x); paintStats(); readAloud.item(x.item); },
    onKey: (ok, ch, x) => {
      board.flash(ch, ok);
      if (ok) {
        sfx.key(x.combo);
        if (x.combo && x.combo % 25 === 0) { sfx.combo(Math.min(12, x.combo / 25 * 2)); floatText(stCombo.el, x.combo + ' COMBO!', 'big'); bump(stCombo.el); setFace('wow'); }
        if (x.combo === 10) setFace('happy');
      } else { sfx.miss(); if (x.miss % 3 === 1) setFace('sad'); }
      paintStats();
    },
    onWord: (it, x) => {
      sfx.word();
      burst(board.word, { n: x.combo >= 25 ? 18 : 10 });
      floatText(board.word, '+' + [...it.k].length);
      if (x.combo >= 10) setFace('happy'); else setFace('idle');
    },
    onIme: () => ime.show(),
    onEnd: () => finish(),
  });

  function paintStats() {
    const r = session.result();
    stScore.set(r.score);
    stCombo.set(session.combo);
    stCombo.el.classList.toggle('is-hot', session.combo >= 10);
    stAcc.set(fmtPct(r.acc).replace('.0%', '%'));
    if (!timed) {
      stProg.set(`${Math.min(session.words, total)}/${total}`);
      barFill.style.transform = `scaleX(${total ? session.words / total : 0})`;
    }
  }

  function tick() {
    if (finished) return;
    if (timed && started) {
      const left = Math.max(0, LIMIT - session.elapsed());
      stProg.set(fmtLeft(left));
      barFill.style.transform = `scaleX(${left / LIMIT})`;
      stProg.el.classList.toggle('is-low', left < 10000);
      if (left <= 0) { session.endMs = LIMIT; session.end(); return; }
    }
    raf = requestAnimationFrame(tick);
  }

  let beginning = false;
  async function begin() {
    if (started || beginning) return;
    beginning = true;
    startHint.remove();
    if (timed) {
      await countdown(stage);
      if (finished) return;
      session.start();
    }
    started = true;
    stage.classList.add('is-live');
    tick();
  }

  function finish() {
    if (finished) return;
    finished = true;
    cancelAnimationFrame(raf);
    sfx.finish();
    const r = session.result();
    if (timed) r.ms = LIMIT;
    let stars = 0;
    if (lesson) stars = r.acc >= 0.95 ? 3 : r.acc >= 0.85 ? 2 : 1;
    go('result', {}, {
      ...r, mode, lang, grade, kind,
      ranked: timed && !params.list && !ext, title, list: params.list || undefined,
      lessonId: lesson?.id, stars,
      retry: ext ? ext.retry : { name: 'play', params: { mode, id: lesson?.id, list: params.list } },
      ...(ext ? ext.decorate(r) : {}),
    });
  }

  function doPause() {
    if (finished || pause.open || !started) return;
    session.pause(); pause.show();
  }
  function resume() {
    pause.hide(); session.resume();
    stage.focus?.();
  }
  const unwatch = watchBlur(doPause);

  board.render(session);
  readAloud.item(session.item);
  paintStats();
  if (!timed) { started = true; startHint.remove(); stage.classList.add('is-live'); tick(); }

  return {
    el, title,
    onKey(e) {
      if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
      if (pause.open) {
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); resume(); }
        else if (e.key === 'Escape') { e.preventDefault(); resume(); }
        return;
      }
      if (e.key === 'Escape') { e.preventDefault(); doPause(); return; }
      if (!started) {
        if (isImeKey(e)) { ime.show(); return; }
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); begin(); return; }
        // 最初の文字でもはじめる（タイムアタックはカウントダウン）
        if (e.key && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); begin(); return; }
        return;
      }
      if (isImeKey(e)) { ime.show(); return; }
      if (timed && !session.startAt) return; // カウントダウン中
      if (session.handle(e)) { e.preventDefault(); ime.hide(); }
      else swallow(e);
    },
    destroy() { finished = true; cancelAnimationFrame(raf); unwatch(); readAloud.stop(); },
  };
}

