// タイピングRPG：章のマップ（#/rpg?ch=2）とバトル（#/rpg?stage=2-3）。
// ことばを うつと こうげき。てきは じかんで こうげきしてくる。ボスは バリア・ためこうげき・いかり・かいふく を つかう。
import { h, put, fmtInt, reducedMotion, sleep, shuffle } from '../dom.js';
import { get, update } from '../store.js';
import { t } from '../text.js';
import { Session, isImeKey } from '../session.js';
import { createBoard } from '../board.js';
import { pool, pick, maxLenForGrade } from '../words.js';
import { toRomaji, isAscii } from '../engine.js';
import { sfx } from '../audio.js';
import { burst, floatText, bump, confetti } from '../fx.js';
import { mascot, icon } from '../mascot.js';
import { go } from '../router.js';
import { countdown, createImeHint, createPause, watchBlur, swallow } from '../gamekit.js';
import { screenHead, button, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { record } from '../ranks.js';
import { CHAPTERS, ENEMIES, KEEPY, NARRATOR, stageId, findStage } from '../rpg/story.js';
import { normRpg, gainExp, maxHp, expNext, unlocked, chapterUnlocked, chapterDone, cleared, currentChapter, makeEnemy, damage, starsFor, barrierTime, MAX_ITEM } from '../rpg/core.js';
import { monster, scene, keyArt, itemArt, KEY_COLORS } from '../rpg/art.js';
import { rsfx } from '../rpg/sfx.js';

const L = (pair) => t(pair[0], pair[1]);
const rpgState = () => normRpg(get().rpg);
function saveRpg(fn) {
  let out;
  update(s => { const r = normRpg(s.rpg); out = fn(r); s.rpg = r; });
  return out;
}

export default async function rpg(params = {}, state = null) {
  if (params.stage) {
    const f = findStage(params.stage);
    const r = rpgState();
    if (!f || !unlocked(r, f.ch.id, f.i)) return { redirect: { name: 'rpg', params: f ? { ch: f.ch.id } : {} } };
    return battle(f);
  }
  return mapScreen(params, state);
}

/* =====================================================================
   はなし（ストーリーの 会話）
   ===================================================================== */
function talk(lines, { boss = null } = {}) {
  return new Promise(resolve => {
    let i = 0;
    const portrait = h('div.rpg-talk-face');
    const who = h('p.rpg-talk-who');
    const text = h('p.rpg-talk-text', { 'aria-live': 'polite' });
    const nextBtn = h('button.btn.btn-primary.btn-sm.rpg-talk-next', { type: 'button', onclick: () => step() }, t('つぎへ', '次へ'));
    const skipBtn = h('button.btn.btn-ghost.btn-sm', { type: 'button', onclick: () => done() }, t('とばす', 'スキップ'));
    const box = h('div.rpg-talk', { role: 'dialog', 'aria-modal': 'true', 'aria-label': t('おはなし', 'ストーリー') },
      h('div.rpg-talk-card', portrait, h('div.rpg-talk-body', who, text, h('div.rpg-talk-actions', skipBtn, nextBtn))));
    const onKey = (e) => {
      if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); step(); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(); }
    };
    function paint() {
      const [sp, pair] = lines[i];
      const face = sp === 'kp' ? mascot({ avatar: get().profile.avatar, face: 'happy', size: 76 })
        : sp === 'boss' && boss ? monster(boss.art, { size: 76, boss: true })
          : mascot({ avatar: 4, face: 'wink', size: 76 });
      portrait.replaceChildren(face);
      who.textContent = sp === 'kp' ? L(KEEPY) : sp === 'boss' && boss ? L(boss.name) : L(NARRATOR);
      text.textContent = L(pair);
      nextBtn.textContent = i === lines.length - 1 ? t('はじめる', 'OK') : t('つぎへ ▶', '次へ ▶');
      box.classList.remove('is-in'); void box.offsetWidth; box.classList.add('is-in');
    }
    function step() { sfx.click(); i++; if (i >= lines.length) done(); else paint(); }
    function done() { removeEventListener('keydown', onKey, true); box.remove(); resolve(); }
    addEventListener('keydown', onKey, true);
    document.body.appendChild(box);
    paint();
    nextBtn.focus();
  });
}

/* =====================================================================
   マップ
   ===================================================================== */
function mapScreen(params, state) {
  const r0 = rpgState();
  let chId = Number(params.ch) || currentChapter(r0);
  if (!CHAPTERS.find(c => c.id === chId) || !chapterUnlocked(r0, chId)) chId = currentChapter(r0);

  const status = h('div.rpg-status');
  const tabs = h('div.rpg-tabs', { role: 'tablist', 'aria-label': t('しょう', '章') });
  const mapBox = h('div.rpg-mapwrap');
  const cta = h('div.rpg-cta');

  function paintStatus() {
    const r = rpgState();
    const need = expNext(r.lv);
    status.replaceChildren(
      h('div.rpg-st-me', mascot({ avatar: get().profile.avatar, face: 'happy', size: 64 })),
      h('div.rpg-st-main',
        h('p.rpg-st-name', L(KEEPY), h('span.rpg-lv', 'Lv ' + r.lv)),
        h('div.rpg-bar.rpg-bar-exp', { role: 'progressbar', 'aria-label': 'EXP', 'aria-valuemin': '0', 'aria-valuemax': String(need), 'aria-valuenow': String(r.exp) },
          h('span', { style: { width: Math.min(100, r.exp / need * 100) + '%' } })),
        h('p.rpg-st-sub', `EXP ${fmtInt(r.exp)} / ${fmtInt(need)}`, ' ・ ', `HP ${maxHp(r.lv)}`),
      ),
      h('div.rpg-st-items',
        h('span.rpg-chip', itemArt('heal', 20), h('span', t('げんきのみ', '元気の実') + ' ×' + r.items.heal)),
        h('span.rpg-chip', itemArt('shield', 20), h('span', t('まもりのは', '守りの葉') + ' ×' + r.items.shield)),
      ),
      h('div.rpg-st-keys', { 'aria-label': t('あつめた キー', '集めたキー') },
        CHAPTERS.map((c, i) => h('span.rpg-keyslot' + (chapterDone(r, c) ? '.is-on' : ''), { title: L(c.key) }, keyArt(KEY_COLORS[i], 30)))),
    );
  }

  function paintTabs() {
    const r = rpgState();
    tabs.replaceChildren(...CHAPTERS.map(c => {
      const open = chapterUnlocked(r, c.id);
      return h('button.rpg-tab', {
        type: 'button', role: 'tab', 'aria-selected': String(c.id === chId), disabled: !open, dataset: { ch: String(c.id) },
        onclick: () => { if (!open) return; sfx.click(); chId = c.id; paint(); maybeIntro(); },
      }, h('span.rpg-tab-n', String(c.id)), h('span.rpg-tab-name', open ? L(c.name) : '？？？'), chapterDone(r, c) ? icon('check', 16) : !open ? h('span.rpg-lock', '🔒') : null);
    }));
  }

  function nodePos(n, i) {
    const x = n === 1 ? 50 : 13 + i * (74 / (n - 1));
    const y = i % 2 === 0 ? 66 : 32;
    return [x, i === n - 1 ? 48 : y];
  }

  function paintMap() {
    const r = rpgState();
    const ch = CHAPTERS.find(c => c.id === chId);
    const n = ch.stages.length;
    const pts = ch.stages.map((_, i) => nodePos(n, i));
    const path = pts.map(([x, y], i) => (i ? 'L' : 'M') + x + ' ' + y).join(' ');
    const line = new DOMParser().parseFromString(`<svg xmlns="http://www.w3.org/2000/svg" class="rpg-path" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d="${path}" class="rpg-path-bg"/><path d="${path}" class="rpg-path-fg"/></svg>`, 'image/svg+xml').documentElement;
    const nodes = ch.stages.map((st, i) => {
      const id = stageId(ch.id, i);
      const open = unlocked(r, ch.id, i);
      const done = cleared(r, id);
      const boss = i === n - 1;
      const [x, y] = pts[i];
      const stars = r.stars[id] || 0;
      return h('button.rpg-node' + (boss ? '.is-boss' : '') + (done ? '.is-done' : '') + (open && !done ? '.is-next' : ''), {
        type: 'button', disabled: !open, dataset: { stage: id },
        style: { left: x + '%', top: y + '%' },
        'aria-label': `${id} ${L(st.name)}${boss ? ' ' + t('ボス', 'ボス') : ''}${done ? ' ' + t('クリア', 'クリア') + ' ★' + stars : ''}`,
        onclick: () => { sfx.click(); go('rpg', { stage: id }); },
      },
      h('span.rpg-node-disc', boss ? monster(ENEMIES[st.enemies[0]].art, { size: 46, boss: true }) : h('span.rpg-node-n', String(i + 1))),
      h('span.rpg-node-label', L(st.name)),
      done ? h('span.rpg-node-stars', [1, 2, 3].map(k => h('span' + (k <= stars ? '.is-on' : ''), '★'))) : null,
      );
    });
    const bg = scene(ch.scene);
    mapBox.replaceChildren(h('div.rpg-map', { dataset: { scene: ch.scene } }, bg, line, nodes));
    // つぎに あそぶ ステージ
    const nextI = ch.stages.findIndex((_, i) => unlocked(r, ch.id, i) && !cleared(r, stageId(ch.id, i)));
    const target = nextI >= 0 ? stageId(ch.id, nextI) : null;
    const nextCh = CHAPTERS.find(c => c.id === ch.id + 1);
    put(cta, 
      h('p.rpg-cta-text', target ? `${L(ch.name)} ・ ${L(ch.stages[nextI].name)}` : chapterDone(r, ch) ? t('この しょうは クリア！', 'この章はクリア！') : ''),
      target ? button(t('すすむ', '進む'), { kind: 'primary', size: 'lg', icon: 'play', onclick: () => go('rpg', { stage: target }), attrs: { id: 'rpg-go', 'data-autofocus': '' } })
        : nextCh && chapterUnlocked(r, nextCh.id) ? button(t('つぎの しょうへ', '次の章へ'), { kind: 'primary', size: 'lg', onclick: () => { chId = nextCh.id; paint(); maybeIntro(); }, attrs: { id: 'rpg-go' } }) : null,
    );
  }

  function paint() {
    paintStatus(); paintTabs(); paintMap();
    // えらんだ章の タブが 見えるように（せまい画面）
    const sel = tabs.querySelector('[aria-selected="true"]');
    if (sel && tabs.scrollWidth > tabs.clientWidth) tabs.scrollLeft = Math.max(0, sel.offsetLeft - tabs.offsetLeft - 16);
  }

  async function maybeIntro() {
    const r = rpgState();
    const ch = CHAPTERS.find(c => c.id === chId);
    if (r.seen['in' + ch.id]) return;
    saveRpg(x => { x.seen['in' + ch.id] = 1; });
    await talk(ch.intro);
    el.querySelector('#rpg-go')?.focus();
  }

  const help = h('details.rpg-help',
    h('summary', t('あそびかた', '遊び方')),
    h('ul',
      h('li', t('ことばを さいごまで うつと こうげき！ ながい ことば・ミスなし・コンボで つよく なるよ。', '言葉を打ち切ると攻撃。長い言葉・ノーミス・コンボで威力アップ。')),
      h('li', t('てきの ゲージが たまると こうげきされるよ。', '敵のゲージがたまると攻撃される。')),
      h('li', [t('アイテム：', 'アイテム：'), h('span.kbd', '1'), t(' げんきのみ（かいふく） ', ' 元気の実（回復） '), h('span.kbd', '2'), t(' まもりのは（1かい ふせぐ）', ' 守りの葉（1回防ぐ）')]),
      h('li', t('ボスの「バリア」は あかい ことばを じかんない に うつと こわせるよ。', 'ボスの「バリア」は赤い言葉を時間内に打つと壊せる。')),
    ),
  );

  const el = h('section.rpg.rpg-mapscreen',
    screenHead(t('タイピングRPG', 'タイピングRPG'), { sub: t('キーピーと ことばの いずみ', 'キーピーと言葉の泉') }),
    status, tabs, mapBox, cta, help,
  );
  paint();

  return {
    el, title: t('タイピングRPG', 'タイピングRPG'),
    async onShow() {
      if (state && state.outro) {
        const ch = CHAPTERS.find(c => c.id === state.outro);
        if (ch && !rpgState().seen['out' + ch.id]) {
          saveRpg(x => { x.seen['out' + ch.id] = 1; });
          if (!reducedMotion()) confetti(70);
          await talk(ch.outro);
          const nx = CHAPTERS.find(c => c.id === ch.id + 1);
          if (nx) { chId = nx.id; paint(); }
        }
      }
      await maybeIntro();
    },
  };
}

/* =====================================================================
   バトル
   ===================================================================== */
async function battle(f) {
  const s = get();
  const grade = s.profile.grade;
  const lang = s.profile.lang;
  const { ch, i: stIdx, stage, boss: isBossStage } = f;
  const sid = f.id;
  const r0 = rpgState();

  /* ---- ことば ---- */
  let src = await pool({ lang, grade, kind: 'words' });
  src = src.filter(x => lang === 'en' ? /^[a-z]+$/i.test(x.k) : !isAscii(x.k) && !/[0-9０-９]/.test(x.k));
  if (!src.length) src = [{ t: 'asdf', k: 'asdf' }];
  const keyLen = (it) => (lang === 'en' || isAscii(it.k) ? it.k.length : (toRomaji(it.k) || it.k).length);
  const baseMax = maxLenForGrade(grade) || 9;
  const maxLen = Math.min(14, baseMax + Math.floor((ch.id - 1) / 2));
  let bag = [];
  const refill = () => { bag = pick(src, 80, { maxLen, preferShort: grade <= 2 }); };
  refill();
  const avgKeys = bag.reduce((a, x) => a + keyLen(x), 0) / Math.max(1, bag.length);
  const shortPool = bag.slice().sort((a, b) => keyLen(a) - keyLen(b)).slice(0, Math.max(6, Math.round(bag.length * 0.4)));
  let special = null;   // 次に出す とくべつな ことば（バリア）
  const draw = () => {
    if (special) return special;
    if (!bag.length) refill();
    return bag.pop();
  };

  /* ---- じょうたい ---- */
  let lv = r0.lv;
  let hpMax = maxHp(lv);
  let hp = hpMax;
  let shieldOn = false;
  const queue = stage.enemies.map(id => makeEnemy(id, ch, grade));
  let foe = null, foeIdx = -1;
  let expGot = 0, lvUps = 0, itemsGot = { heal: 0, shield: 0 };
  let phase = 'ready'; // ready | fight | between | end
  let barrier = null;  // { item, left, total }
  let lastComboReward = 0;
  let wordMiss0 = 0;

  /* ---- 画面 ---- */
  const board = createBoard({ lang, keyboard: true, hands: false, mini: true });
  const ime = createImeHint();

  const foeName = h('p.rpg-foe-name');
  const foeHpFill = h('span');
  const foeHpBar = h('div.rpg-bar.rpg-bar-foe', { role: 'progressbar', 'aria-label': t('てきの HP', '敵のHP') }, foeHpFill);
  const gaugeFill = h('span');
  const gauge = h('div.rpg-gauge', { 'aria-hidden': 'true' }, icon('bolt', 14), h('div.rpg-gauge-bar', gaugeFill));
  const foeStatus = h('p.rpg-foe-tag', { 'aria-live': 'polite' });
  const foeInfo = h('div.rpg-foe-info', foeName, foeHpBar, gauge, foeStatus);
  const foeBox = h('div.rpg-foe');
  const barrierRing = h('div.rpg-barrier', { hidden: true, 'aria-hidden': 'true' });
  const foeWrap = h('div.rpg-foe-wrap', foeBox, barrierRing);

  const meFace = h('div.rpg-me-face');
  const setFace = (fc) => meFace.replaceChildren(mascot({ avatar: get().profile.avatar, face: fc, size: 96 }));
  setFace('idle');
  const shieldBubble = h('div.rpg-shield', { hidden: true, 'aria-hidden': 'true' });
  const meBox = h('div.rpg-me', meFace, shieldBubble);

  const arena = h('div.rpg-arena', { dataset: { scene: ch.scene } }, scene(ch.scene), h('div.rpg-ground'), meBox, foeWrap, foeInfo);

  const hpFill = h('span');
  const hpText = h('span.rpg-hp-num.num');
  const hpBar = h('div.rpg-bar.rpg-bar-hp', { role: 'progressbar', 'aria-label': 'HP' }, hpFill);
  const lvEl = h('span.rpg-lv');
  const itemBtn = (kind, key) => h('button.rpg-item', { type: 'button', dataset: { item: kind }, onclick: () => useItem(kind) },
    itemArt(kind, 24), h('span.rpg-item-n.num'), h('span.kbd', key));
  const healBtn = itemBtn('heal', '1');
  const shieldBtn = itemBtn('shield', '2');
  const meInfo = h('div.rpg-me-info',
    h('div.rpg-me-line', h('span.rpg-me-name', L(KEEPY)), lvEl, hpText),
    hpBar,
  );
  const barrierBar = h('div.rpg-btimer', { hidden: true }, h('span.rpg-btimer-label', t('バリアことば！ はやく うって！', 'バリアの言葉！ 急いで打とう！')), h('div.rpg-btimer-bar', h('span')));
  const pauseBtn = h('button.btn-icon.hud-pause', { type: 'button', 'aria-label': t('いちじ ていし', '一時停止'), onclick: () => doPause() }, icon('pause'));

  const head = h('div.rpg-bhead',
    h('button.btn-icon.sc-back', { type: 'button', 'aria-label': t('マップへ もどる', 'マップへ戻る'), onclick: () => { sfx.click(); go('rpg', { ch: ch.id }); } }, icon('back')),
    h('div.rpg-btitle', h('span.rpg-btitle-ch', `${t('だい', '第')}${ch.id}${t('しょう', '章')} ・ ${sid}`), h('span.rpg-btitle-st', L(stage.name))),
    h('div.rpg-items', healBtn, shieldBtn),
    pauseBtn,
  );

  const startCard = h('div.overlay.rpg-start',
    h('div.pause-card',
      h('h2', L(stage.name)),
      h('div.rpg-start-foes', queue.map(e => h('div.rpg-start-foe', monster(e.art, { size: e.boss ? 84 : 60, boss: e.boss }), h('span', L(e.name))))),
      h('p.muted', isBossStage ? t('ボス バトル！ バリアに きを つけて', 'ボス戦！ バリアに注意') : t('ことばを うって やっつけよう！', '言葉を打って倒そう！')),
      h('p.start-hint', h('span.kbd', 'Space'), ' ', t('で スタート', 'でスタート')),
      button(t('スタート', 'スタート'), { kind: 'primary', icon: 'play', onclick: () => begin(), attrs: { id: 'rpg-start' } }),
    ),
  );
  const pause = createPause({ onResume: () => resume(), onQuit: () => { phase = 'end'; go('rpg', { ch: ch.id }); } });
  const endBox = h('div.overlay.rpg-end', { hidden: true });

  const panel = h('div.rpg-panel', meInfo, barrierBar, h('div.rpg-word', board.el));
  const stageEl = h('div.rpg-stage', arena, panel, ime.el, startCard, pause.el, endBox);

  const el = h('section.rpg.rpg-battle', { dataset: { stage: sid } },
    likelyNoKeyboard() ? keyboardNotice() : null,
    head, stageEl, board.guide,
  );

  function paintMe() {
    hpFill.style.width = Math.max(0, hp / hpMax * 100) + '%';
    hpBar.setAttribute('aria-valuenow', String(Math.max(0, Math.round(hp))));
    hpBar.setAttribute('aria-valuemax', String(hpMax));
    hpBar.classList.toggle('is-low', hp / hpMax < 0.3);
    hpText.textContent = `HP ${Math.max(0, Math.round(hp))}/${hpMax}`;
    lvEl.textContent = 'Lv ' + lv;
    const r = rpgState();
    for (const [b, k] of [[healBtn, 'heal'], [shieldBtn, 'shield']]) {
      b.querySelector('.rpg-item-n').textContent = '×' + r.items[k];
      b.disabled = r.items[k] <= 0;
      b.setAttribute('aria-label', (k === 'heal' ? t('げんきのみ', '元気の実') : t('まもりのは', '守りの葉')) + ' ' + r.items[k]);
    }
    shieldBubble.hidden = !shieldOn;
  }
  function paintFoe() {
    if (!foe) return;
    foeName.textContent = L(foe.name);
    foeHpFill.style.width = Math.max(0, foe.hp / foe.maxHp * 100) + '%';
    foeHpBar.setAttribute('aria-valuenow', String(Math.max(0, Math.round(foe.hp))));
    foeHpBar.setAttribute('aria-valuemax', String(foe.maxHp));
  }
  function paintGauge() {
    if (!foe) return;
    const need = foe.charging ? foe.interval * 1.3 : foe.interval;
    gaugeFill.style.transform = `scaleX(${Math.min(1, foe.t / need)})`;
    gauge.classList.toggle('is-charge', !!foe.charging);
    gauge.classList.toggle('is-rage', !!foe.rage);
  }
  function tag(text, cls = '') {
    foeStatus.textContent = text;
    foeStatus.className = 'rpg-foe-tag' + (cls ? ' ' + cls : '');
  }

  /* ---- てき ---- */
  function spawnNext() {
    foeIdx++;
    foe = queue[foeIdx];
    if (!foe) return false;
    Object.assign(foe, { t: 0, turn: 0, charging: false, chargeHits: 0, rage: false, healed: false });
    foeBox.replaceChildren(monster(foe.art, { size: foe.boss ? 190 : 140, boss: foe.boss, label: L(foe.name) }));
    foeWrap.classList.remove('is-dead', 'is-hit'); foeWrap.classList.add('is-in');
    tag(foe.boss && foe.lines ? `「${L(foe.lines[0])}」` : '', foe.boss ? 'is-bad' : '');
    paintFoe(); paintGauge();
    return true;
  }

  function foeAct() {
    foe.turn++;
    foe.t = 0;
    const P = foe.patterns;
    if (foe.charging) {
      foe.charging = false;
      tag('');
      hitPlayer(Math.round(foe.atk * 2.2), true);
      return;
    }
    if (P.includes('heal') && !foe.healed && foe.hp / foe.maxHp < 0.3) {
      foe.healed = true;
      const n = Math.round(foe.maxHp * 0.2);
      foe.hp = Math.min(foe.maxHp, foe.hp + n);
      rsfx.heal(); floatText(foeBox, '+' + n, 'rpg-heal-f'); tag(t('かいふく した！', '回復した！'), 'is-heal');
      paintFoe();
      return;
    }
    if (P.includes('barrier') && foe.turn % 3 === 2 && !barrier) { raiseBarrier(); return; }
    if (P.includes('charge') && foe.turn % 4 === 1) {
      foe.charging = true; foe.chargeHits = 0;
      rsfx.charge();
      tag(t('ちからを ためている！ ことばを 2つ うって とめよう！', '力をためている！ 言葉を2つ打って止めよう！'), 'is-charge');
      foeWrap.classList.add('is-charging');
      return;
    }
    hitPlayer(foe.atk, false);
  }

  function hitPlayer(n, big) {
    foeWrap.classList.remove('is-charging');
    bump(foeWrap, 'is-lunge');
    if (shieldOn) {
      shieldOn = false;
      rsfx.block();
      floatText(meBox, t('ガード！', 'ガード！'), 'rpg-guard-f');
      paintMe();
      return;
    }
    hp -= n;
    rsfx.hurt();
    floatText(meBox, '-' + n, 'rpg-hurt-f');
    bump(meBox, 'is-hurt');
    if (big && !reducedMotion()) bump(stageEl, 'is-quake');
    setFace('sad');
    setTimeout(() => { if (phase === 'fight') setFace('idle'); }, 700);
    paintMe();
    if (hp <= 0) lose();
  }

  function raiseBarrier() {
    const it = shuffle(shortPool.slice())[0];
    const total = barrierTime(grade, keyLen(it));
    barrier = { item: { ...it, barrier: true }, left: total, total };
    special = barrier.item;
    rsfx.barrier();
    tag(t('バリアを はった！', 'バリアを張った！'), 'is-barrier');
    barrierRing.hidden = false;
    barrierBar.hidden = false;
    panel.classList.add('is-barrier');
    session.skip(); // いまの ことばを とりけして バリアことばへ
    wordMiss0 = session.miss;
  }
  function endBarrier(ok) {
    barrierRing.hidden = true;
    barrierBar.hidden = true;
    panel.classList.remove('is-barrier');
    special = null;
    barrier = null;
    if (ok) {
      rsfx.breakIt();
      tag(t('バリアを こわした！', 'バリアを壊した！'), 'is-good');
      burst(foeWrap, { n: 22, spread: 110, colors: ['#9BE7FF', '#fff', 'var(--accent)'] });
      foe.t = 0;
    } else {
      tag(t('バリアから はんげき！', 'バリアから反撃！'), 'is-bad');
      session.skip();
      wordMiss0 = session.miss;
      hitPlayer(Math.round(foe.atk * 1.5), true);
    }
  }

  /* ---- こうげき ---- */
  function attack(it, x) {
    const miss = x.miss - wordMiss0;
    const d = damage({ lv, keys: keyLen(it), avgKeys, miss, combo: x.combo });
    let dmg = d.dmg;
    if (it.barrier) dmg = Math.round(dmg * 1.5);
    foe.hp -= dmg;
    d.crit ? rsfx.crit() : rsfx.slash(1 + Math.min(0.5, x.combo / 100));
    bump(meBox, 'is-dash');
    bump(foeWrap, 'is-hit');
    burst(foeBox, { n: d.crit ? 20 : 10, spread: d.crit ? 100 : 70 });
    floatText(foeBox, (d.crit ? t('かいしん！ ', '会心！ ') : d.perfect ? '' : '') + dmg, d.crit ? 'rpg-crit-f' : 'rpg-dmg-f');
    paintFoe();
    if (foe.charging && !it.barrier) {
      foe.chargeHits++;
      if (foe.chargeHits >= 2) {
        foe.charging = false; foe.t = 0;
        foeWrap.classList.remove('is-charging');
        tag(t('ひるんだ！ ためこうげきを とめた！', 'ひるんだ！ ため攻撃を止めた！'), 'is-good');
      }
    }
    if (foe.patterns.includes('rage') && !foe.rage && foe.hp > 0 && foe.hp / foe.maxHp < 0.5) {
      foe.rage = true; foe.interval *= 0.75;
      tag(t('おこった！ こうげきが はやく なった', '怒った！ 攻撃が速くなった'), 'is-bad');
      foeWrap.classList.add('is-rage');
    }
    // コンボの ごほうび
    if (x.combo >= lastComboReward + 40) {
      lastComboReward = x.combo - (x.combo % 40);
      giveItem(Math.random() < 0.5 ? 'heal' : 'shield', true);
    }
    if (foe.hp <= 0) foeDown();
  }

  function giveItem(kind, show) {
    const ok = saveRpg(r => { if (r.items[kind] >= MAX_ITEM) return false; r.items[kind]++; return true; });
    if (!ok) return;
    itemsGot[kind]++;
    if (show) { rsfx.item(); floatText(kind === 'heal' ? healBtn : shieldBtn, '+1', 'rpg-item-f'); bump(kind === 'heal' ? healBtn : shieldBtn); }
    paintMe();
  }

  function useItem(kind) {
    if (phase !== 'fight' || session.paused) return;
    const r = rpgState();
    if (r.items[kind] <= 0) return;
    if (kind === 'heal' && hp >= hpMax) { floatText(meBox, t('HPは まんたん', 'HP満タン'), 'rpg-guard-f'); return; }
    if (kind === 'shield' && shieldOn) return;
    saveRpg(x => { x.items[kind]--; });
    if (kind === 'heal') {
      const n = Math.round(hpMax * 0.4);
      hp = Math.min(hpMax, hp + n);
      rsfx.heal(); floatText(meBox, '+' + n, 'rpg-heal-f');
      setFace('happy');
    } else {
      shieldOn = true; rsfx.block();
    }
    paintMe();
  }

  async function foeDown() {
    const e = foe;
    phase = 'between';
    rsfx.defeat();
    foeWrap.classList.add('is-dead');
    burst(foeBox, { n: 28, spread: 130 });
    tag(e.boss && e.lines ? `「${L(e.lines[1])}」` : t('やっつけた！', 'やっつけた！'), 'is-good');
    if (barrier) { barrierRing.hidden = true; barrierBar.hidden = true; panel.classList.remove('is-barrier'); barrier = null; special = null; }
    expGot += e.exp;
    const ups = saveRpg(r => gainExp(r, e.exp));
    floatText(foeInfo, '+' + e.exp + ' EXP', 'rpg-exp-f');
    if (ups) {
      lvUps += ups;
      lv = rpgState().lv;
      hpMax = maxHp(lv); hp = hpMax;
      rsfx.levelUp();
      floatText(meBox, t('レベルアップ！', 'レベルアップ！'), 'rpg-lvup-f');
      setFace('wow');
      paintMe();
    }
    await sleep(reducedMotion() ? 300 : 900);
    if (phase === 'end') return;
    if (spawnNext()) {
      if (session.paused) { /* ひとやすみ中なら そのまま */ }
      phase = 'fight';
      session.skip();
      wordMiss0 = session.miss;
      setFace('idle');
    } else win();
  }

  /* ---- おわり ---- */
  function finishStats() {
    const res = session.result();
    if (res.keys > 0) record({ ...res, mode: 'rpg', lang, grade, ranked: false });
    return res;
  }

  function win() {
    phase = 'end';
    cancelAnimationFrame(raf);
    session.end();
    const res = finishStats();
    const stars = starsFor({ acc: res.acc, hpLeft: hp, hpMax });
    const first = !cleared(rpgState(), sid);
    saveRpg(r => { r.stars[sid] = Math.max(r.stars[sid] || 0, stars); r.wins++; });
    if (first) { giveItem('heal', false); if (isBossStage) giveItem('shield', false); }
    else if (Math.random() < 0.35) giveItem(Math.random() < 0.5 ? 'heal' : 'shield', false);
    rsfx.win();
    setFace('happy');
    if (!reducedMotion()) confetti(isBossStage ? 90 : 40);

    const nextI = stIdx + 1 < ch.stages.length ? stIdx + 1 : -1;
    const keyLine = isBossStage
      ? h('div.rpg-gotkey', keyArt(KEY_COLORS[ch.id - 1], 56), h('p', L(ch.key), t(' を てに いれた！', ' を手に入れた！')))
      : null;
    const lines = [
      h('p.rpg-res-line', 'EXP ', h('b.num', '+' + expGot), lvUps ? h('span.rpg-lvup', t(' レベルアップ！ Lv ', ' レベルアップ！ Lv ') + lv) : null),
      itemsGot.heal || itemsGot.shield ? h('p.rpg-res-line', t('アイテム ', 'アイテム '),
        itemsGot.heal ? h('span.rpg-chip', itemArt('heal', 18), '×' + itemsGot.heal) : null,
        itemsGot.shield ? h('span.rpg-chip', itemArt('shield', 18), '×' + itemsGot.shield) : null) : null,
      h('p.rpg-res-line.muted', t('せいかく ', '正確さ ') + Math.round(res.acc * 100) + '% ・ ' + t('さいだい コンボ ', '最大コンボ ') + res.maxCombo),
    ];
    const primary = isBossStage
      ? button(t('マップへ', 'マップへ'), { kind: 'primary', icon: 'play', onclick: () => go('rpg', { ch: ch.id }, { outro: ch.id }), attrs: { id: 'rpg-next', 'data-k': 'enter' } })
      : button(t('つぎの ステージ', '次のステージ'), { kind: 'primary', icon: 'play', onclick: () => go('rpg', { stage: stageId(ch.id, nextI) }), attrs: { id: 'rpg-next' } });
    endBox.replaceChildren(h('div.pause-card.rpg-res.is-win',
      h('h2', t('ステージ クリア！', 'ステージクリア！')),
      h('div.rpg-res-stars', { 'aria-label': t('ほし ', '星 ') + stars }, [1, 2, 3].map(k => h('span' + (k <= stars ? '.is-on' : ''), { style: { animationDelay: k * 0.15 + 's' } }, '★'))),
      keyLine, lines,
      h('div.row.center-row', primary,
        button(t('もういちど', 'もう一度'), { kind: 'ghost', onclick: () => go('rpg', { stage: sid }) }),
        isBossStage ? null : button(t('マップ', 'マップ'), { kind: 'ghost', onclick: () => go('rpg', { ch: ch.id }) })),
    ));
    endBox.hidden = false;
    primary.focus();
    announce(t('ステージ クリア', 'ステージクリア'));
  }

  function lose() {
    if (phase === 'end') return;
    phase = 'end';
    cancelAnimationFrame(raf);
    session.end();
    finishStats();
    rsfx.lose();
    setFace('sad');
    const again = button(t('もういちど', 'もう一度'), { kind: 'primary', icon: 'play', onclick: () => go('rpg', { stage: sid }), attrs: { id: 'rpg-retry' } });
    endBox.replaceChildren(h('div.pause-card.rpg-res.is-lose',
      mascot({ avatar: get().profile.avatar, face: 'sad', size: 84 }),
      h('h2', t('まけちゃった…', '負けてしまった…')),
      h('p', t('でも だいじょうぶ！ もらった EXP は のこるよ。レベルを あげて また ちょうせんしよう。', '大丈夫！ もらったEXPは残ります。レベルを上げて再挑戦しよう。')),
      expGot ? h('p.rpg-res-line', 'EXP ', h('b.num', '+' + expGot)) : null,
      h('p.muted.small', t('ヒント：げんきのみ（1）・まもりのは（2）を つかってみよう', 'ヒント：元気の実（1）・守りの葉（2）を使おう')),
      h('div.row.center-row', again, button(t('マップ', 'マップ'), { kind: 'ghost', onclick: () => go('rpg', { ch: ch.id }) })),
    ));
    endBox.hidden = false;
    again.focus();
    announce(t('まけちゃった', '負けてしまった'));
  }

  const sr = h('p.sr-only', { 'aria-live': 'assertive' });
  el.appendChild(sr);
  const announce = (m) => { sr.textContent = m; };

  /* ---- タイピング ---- */
  const session = new Session({
    lang,
    next: draw,
    onChange: (x) => { board.render(x); },
    onKey: (ok, ch2, x) => {
      board.flash(ch2, ok);
      if (ok) sfx.key(x.combo); else sfx.miss();
    },
    onWord: (it, x) => {
      if (phase !== 'fight' || !foe) return;
      const wasBarrier = !!it.barrier;
      if (wasBarrier) endBarrier(true);
      attack(it, x);
      wordMiss0 = x.miss;
    },
    onIme: () => ime.show(),
    onEnd: () => {},
  });
  // Session は 作ったときに 1 語目を 読む
  board.render(session);

  /* ---- 進行 ---- */
  let raf = 0, last = 0;
  function loop(now) {
    if (phase === 'end') return;
    const dt = Math.min(0.1, (now - last) / 1000); last = now;
    if (phase === 'fight' && !session.paused && foe) {
      if (barrier) {
        barrier.left -= dt;
        barrierBar.querySelector('.rpg-btimer-bar span').style.transform = `scaleX(${Math.max(0, barrier.left / barrier.total)})`;
        if (barrier.left <= 0) endBarrier(false);
      } else {
        foe.t += dt;
        const need = foe.charging ? foe.interval * 1.3 : foe.interval;
        if (foe.t >= need) foeAct();
        paintGauge();
      }
    }
    raf = requestAnimationFrame(loop);
  }

  let beginning = false;
  async function begin() {
    if (phase !== 'ready' || beginning) return;
    beginning = true;
    startCard.remove();
    await countdown(stageEl);
    if (phase === 'end') return;
    spawnNext();
    phase = 'fight';
    session.start();
    wordMiss0 = session.miss;
    stageEl.classList.add('is-live');
    last = performance.now();
    raf = requestAnimationFrame(loop);
  }

  function doPause() { if (phase !== 'fight' && phase !== 'between') return; if (pause.open) return; session.pause(); pause.show(); }
  function resume() { pause.hide(); session.resume(); last = performance.now(); }
  const unwatch = watchBlur(doPause);

  paintMe();

  return {
    el, title: t('タイピングRPG', 'タイピングRPG'),
    onKey(e) {
      if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
      if (pause.open) { if (e.key === ' ' || e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); resume(); } return; }
      if (phase === 'end') {
        if (e.key === 'Enter' || e.key === ' ') { const b = endBox.querySelector('.btn-primary'); if (b && document.activeElement !== b) { e.preventDefault(); b.click(); } }
        return;
      }
      if (e.key === 'Escape') { e.preventDefault(); doPause(); return; }
      if (isImeKey(e)) { ime.show(); return; }
      if (phase === 'ready') { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); begin(); } return; }
      if (phase !== 'fight' && phase !== 'between') return;
      if (!session.startAt) return;
      if (e.key === '1' && !e.repeat) { e.preventDefault(); useItem('heal'); return; }
      if (e.key === '2' && !e.repeat) { e.preventDefault(); useItem('shield'); return; }
      if (phase !== 'fight') { swallow(e); return; }
      if (session.handle(e)) { e.preventDefault(); ime.hide(); } else swallow(e);
    },
    destroy() { phase = 'end'; cancelAnimationFrame(raf); unwatch(); },
  };
}
