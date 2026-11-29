/* ==========================================================================
 * Play — 全ゲームモード共通の実行基盤（Runner）
 *  出題・判定・計測・HUD・一時停止・カウントダウン・結果画面・報酬・保存
 *  各モードは「ルール」だけを実装する（modes.js）。
 * ========================================================================== */
const Play = (() => {
  'use strict';
  const { el } = Util;

  class Runner {
    constructor(mode, opts, scope) {
      this.mode = mode; this.opts = opts; this.scope = scope;
      this.state = 'ready'; this.t = 0; this.targets = []; this.locked = null; this.combo = 0; this.score = 0;
      this.uid = 0; this.tierLv = 0; this.ended = false; this.hudNodes = {}; this.hudTimer = 0; this.sampleT = 0;
      this.rec = new Analysis.Recorder({ mode: mode.id, genre: opts.genre || '' });
      const p = App.profile;
      const pool = opts.pool || Vocab.query(this.query());
      this.picker = Picker.create({
        pool, adaptive: opts.adaptive !== false, level: opts.level || Analysis.startLevel(p), levelRange: opts.levelRange,
        weak: Analysis.weights(p.stats), weakFocus: opts.weakFocus || 0, review: new Set(opts.review ? p.review : []),
        recent: p.recent, rnd: opts.seed ? Util.seeded(opts.seed) : Math.random,
      });
      this.build();
      this.ctrl = mode.create(this);
      if (this.ctrl.stage) this.stage.appendChild(this.ctrl.stage);
      this.ghost = opts.ghost ? (p.ghost[mode.bestKey ? mode.bestKey(opts) : ''] || null) : null;
    }
    query() {
      const o = this.opts;
      const q = { grade: o.grade || App.grade() };
      if (o.genre && o.genre !== 'auto' && o.genre !== 'all') q.genres = [o.genre];
      if (o.genre === 'all') q.grade = 6;
      if (o.keys) q.keys = o.keys;
      if (o.sentence !== undefined) q.sentence = o.sentence;
      if (o.diff) q.diff = o.diff;
      let pool = Vocab.query(q);
      if (pool.length < 12) { delete q.keys; delete q.diff; q.grade = 6; }
      return q;
    }
    build() {
      this.hud = el('div', { class: 'hud', role: 'group', 'aria-label': 'じょうたい' });
      this.stage = el('div', { class: 'stage stage-' + this.mode.id });
      this.panel = new UI.WordPanel();
      this.kbd = new UI.Keyboard((k) => Input.virtual(k));
      this.kbd.setTappable(Input.useOwnKeyboard());
      this.kbd.el.hidden = !App.settings.keyboard && !Input.useOwnKeyboard();
      this.kbd.hands.style.display = App.settings.fingers ? '' : 'none';
      this.pauseBtn = UI.button('', { icon: 'pause', kind: 'ghost icon-only', aria: 'いちじていし（Escキー）', onClick: () => this.pause('btn') });
      this.fxHost = el('div', { class: 'fx-host', 'aria-hidden': 'true' });
      this.root = el('div', { class: 'play play-' + this.mode.id }, [
        el('div', { class: 'play-top' }, [this.pauseBtn, el('h1', { class: 'sr-only', text: this.mode.name }), this.hud]),
        this.stage, this.panel.el, this.kbd.el, this.fxHost,
      ]);
    }
    /* ---- HUD ---- */
    hudSet(key, label, value, o = {}) {
      let n = this.hudNodes[key];
      if (!n) {
        const v = el('b', { class: 'hud-v' });
        n = el('div', { class: 'hud-i hud-' + key + (o.cls ? ' ' + o.cls : '') }, [o.icon ? el('span', { class: 'hud-ic', text: o.icon, 'aria-hidden': 'true' }) : null, el('span', { class: 'hud-l', text: label }), v]);
        n._v = v; this.hudNodes[key] = n; this.hud.appendChild(n);
      }
      const s = String(value);
      if (n._v.textContent !== s) n._v.textContent = s;
      return n;
    }
    stats() {
      const tot = this.rec.correct + this.rec.miss;
      return { acc: tot ? Math.round(this.rec.correct / tot * 1000) / 10 : 100, kpm: this.t > 1500 ? Math.round(this.rec.correct / (this.t / 60000)) : 0 };
    }
    hudCommon() {
      const st = this.stats();
      this.hudSet('acc', 'せいかく', st.acc + '%', { icon: '🎯' });
      this.hudSet('kpm', 'KPM', st.kpm, { icon: '⚡' });
      const n = this.hudSet('combo', 'コンボ', this.combo, { icon: '🔥' });
      const tier = Play.comboTier(this.combo);
      if (n._tier !== tier.lv) { n.classList.remove('tier-' + n._tier); n.classList.add('tier-' + tier.lv); n._tier = tier.lv; }
    }
    /* ---- ターゲット ---- */
    nextItem() { return this.picker.next(); }
    makeSession(item) { return new Romaji.Session(item.r, { style: App.settings.style, personal: App.profile.personal }); }
    addTarget(item, data = {}) {
      const t = { id: ++this.uid, item, s: this.makeSession(item), data, missed: 0, startT: this.t, misses: 0, view: null };
      this.targets.push(t);
      return t;
    }
    removeTarget(t) {
      const i = this.targets.indexOf(t); if (i >= 0) this.targets.splice(i, 1);
      if (this.ambig) this.ambig = this.ambig.filter(x => x !== t);
      if (this.locked === t) { this.locked = null; if (this.ctrl.multi) this.panel.clear(); }
      if (t.view && t.view.node) t.view.node.remove();
    }
    /** 1つの言葉だけを打つ通常形式 */
    setSingle(item, o = {}) {
      for (const t of this.targets.slice()) if (!t.data.keep) this.removeTarget(t);
      const t = this.addTarget(item, o.data);
      this.locked = t;
      this.panel.set(item, t.s, o);
      this.kbd.highlight(t.s.expectedKey());
      return t;
    }
    /** ステージ上に置く単語札（モンスター・落下・宝） */
    wordTag(t, cls = '') {
      const d = el('span', { class: 'tag-d', text: t.item.d });
      const typed = el('span', { class: 'tag-t' }), rest = el('span', { class: 'tag-r' });
      const node = el('div', { class: 'wtag ' + cls }, [d, el('span', { class: 'tag-roma', 'aria-hidden': 'true' }, [typed, rest])]);
      t.view = { node, update: () => {
        if (App.settings.kanaInput) { typed.textContent = t.s.original.slice(0, t.s.pos); rest.textContent = t.s.original.slice(t.s.pos); }
        else { typed.textContent = t.s.typed; rest.textContent = t.s.remaining(); }
        node.classList.toggle('locked', this.locked === t);
      } };
      t.view.update();
      return node;
    }

    /* ---- 入力 ---- */
    enter() { if (this.state === 'run' && this.ctrl.enter) this.ctrl.enter(); }
    key(ch, source) { this.input(ch, source, false); }
    kana(ch, source) { this.input(ch, source, true); }
    input(ch, source, isKana) {
      if (this.state !== 'run') { if (this.state === 'paused' && source === 'kbd' && ch === ' ') this.resume(); return; }
      if (source === 'touch') this.rec.touch = true;
      const now = this.t;
      let t = this.locked && !this.locked.s.done ? this.locked : null;
      if (!t && this.ctrl.multi) { if (this.ambigInput(ch, isKana)) return; t = this.locked; }
      if (!t) {
        const c = isKana ? Romaji.toHira(ch) : ch.toLowerCase();
        const cands = this.targets.filter(x => !x.s.done && (isKana ? x.s.text[x.s.pos] === c : x.s.acceptableKeys().has(c)));
        if (cands.length) {
          t = this.ctrl.pick ? this.ctrl.pick(cands) : cands[0];
          this.locked = t;
          if (this.ctrl.multi) this.panel.set(t.item, t.s, { hideHint: true });
          this.targets.forEach(x => x.view && x.view.update());
          if (this.ctrl.onLock) this.ctrl.onLock(t);
        }
      }
      if (!t) { this.miss(null, ch, ''); return; }
      const expected = t.s.expectedKey();
      const r = isKana ? t.s.inputKana(ch, now) : t.s.input(ch, now);
      if (!r.ok) { this.miss(t, ch, r.expected || expected); return; }
      this.rec.key(expected, ch.toLowerCase(), true, now);
      for (const c of r.committed) {
        this.rec.commit(c);
        if (c.key === 'し' || c.key === 'ち' || c.key === 'つ') App.profile.season['r_' + c.r.replace(/[^a-z]/g, '')] = 1;
      }
      this.combo++;
      this.kbd.press(ch, true);
      Sound.play('key', this.combo);
      if (r.committed.length && this.locked === t) this.panel.popSeg = true;
      this.panel.ok();
      if (this.ctrl.onKey) this.ctrl.onKey(t);
      if (r.done) this.wordDone(t);
      else {
        if (this.locked === t) { this.panel.update(); this.kbd.highlight(t.s.expectedKey()); }
        if (t.view) t.view.update();
      }
      const tier = Play.comboTier(this.combo);
      if (tier.lv > this.tierLv) this.comboFx(tier);
      this.tierLv = tier.lv;
    }
    /**
     * 複数ターゲットで、最初の数キーではどれを打っているか決まらない場合（例: か… と き… は どちらも k）。
     * 候補を全部すすめ、1つにしぼれた時点でロックする。外れた候補は打ち直しに戻す。
     * 戻り値: true=ここで処理済み / false=1つに決まったので通常処理へ
     */
    ambigInput(ch, isKana) {
      const c = isKana ? Romaji.toHira(ch) : ch.toLowerCase();
      const live = this.targets.filter(x => !x.s.done);
      const pool = (this.ambig || []).filter(x => live.includes(x));
      const base = pool.length ? pool : live;
      const acc = base.filter(x => isKana ? x.s.text[x.s.pos] === c : x.s.acceptableKeys().has(c));
      if (!acc.length) { this.miss(null, ch, base[0] ? base[0].s.expectedKey() : ''); return true; }
      const reset = (keep) => { for (const x of base) if (!keep.includes(x) && (x.s.pos || x.s.buf)) { x.s = this.makeSession(x.item); x.startT = this.t; x.misses = 0; if (x.view) x.view.update(); } };
      reset(acc);
      if (acc.length === 1) {
        this.ambig = null; this.locked = acc[0];
        this.panel.set(acc[0].item, acc[0].s, { hideHint: true });
        this.targets.forEach(x => x.view && x.view.update());
        if (this.ctrl.onLock) this.ctrl.onLock(acc[0]);
        return false;
      }
      const expected = acc[0].s.expectedKey();
      if (!acc.some(x => x.s.pos || x.s.buf)) acc.forEach(x => { x.startT = this.t; });
      for (const x of acc) { if (isKana) x.s.inputKana(ch, this.t); else x.s.input(ch, this.t); if (x.view) x.view.update(); }
      this.rec.key(expected, ch.toLowerCase(), true, this.t);
      this.combo++; this.kbd.press(ch, true); Sound.play('key', this.combo);
      this.ambig = acc;
      const done = acc.filter(x => x.s.done);
      if (done.length) {
        const win = this.ctrl.pick ? this.ctrl.pick(done) : done[0];
        reset([win]); this.ambig = null; this.locked = win;
        this.wordDone(win);
      } else this.kbd.highlight(acc[0].s.expectedKey());
      return true;
    }
    miss(t, ch, expected) {
      this.rec.key(expected, ch.toLowerCase(), false, this.t);
      const guard = Progress.skill(App.profile, 's_guard') && t && t.misses === 0;
      if (t) t.misses++;
      if (!guard) { this.combo = 0; this.tierLv = 0; }
      Sound.play('miss');
      this.kbd.press(ch, false);
      if (t && this.locked === t) { this.panel.miss(); this.kbd.highlight(t.s.expectedKey(), true); }
      else this.kbd.highlight(expected, true);
      if (this.ctrl.onMiss) this.ctrl.onMiss(t);
    }
    wordDone(t) {
      const res = { correct: t.s.typed.length || t.s.commits.length, miss: t.s.missCount, ms: this.t - t.startT, keys: t.s.keyCount, perfect: t.s.missCount === 0 };
      this.rec.word(t.item, res);
      this.picker.feedback(res);
      Sound.play('word');
      if (this.locked === t) {
        this.panel.update(); this.panel.done(); this.locked = null;
        // 複数ターゲットのモードでは、完了表示のあと空にする（古い「次のキー」を残さない）
        if (this.ctrl.multi) this.scope.timeout(() => { if (!this.locked) this.panel.clear(); }, 250);
      }
      const [x, y] = FX.centerOf(t.view ? t.view.node : this.panel.el);
      FX.burst(x, y, res.perfect ? 14 : 8);
      if (res.perfect && t.item.r.length >= 3) FX.stars(x, y - 10, 4);
      this.kbd.highlight('');
      this.ctrl.onWord(t, res);
      if (t.item.m && this.mode.showMeaning) UI.toast(`${t.item.d}：${t.item.m}`, 'info', 3200);
    }
    comboFx(tier) {
      Sound.play('combo', tier.lv);
      const r = this.panel.el.getBoundingClientRect();
      FX.floatText(this.fxHost, `${tier.name}！ ${this.combo} コンボ`, r.left + r.width / 2, r.top, 'combo tier-' + tier.lv);
      if (tier.lv >= 3) FX.stars(r.left + r.width / 2, r.top + 10, 6 + tier.lv * 2);
      this.panel.el.classList.remove('glow'); void this.panel.el.offsetWidth; this.panel.el.classList.add('glow');
    }
    floatAt(node, text, cls) { const [x, y] = FX.centerOf(node); FX.floatText(this.fxHost, text, x, y, cls); }

    /* ---- 進行 ---- */
    start() {
      Input.attach(this);
      Sound.startBgm(this.mode.bgm || 'play');
      this.countdown(() => {
        this.state = 'run';
        if (this.ctrl.start) this.ctrl.start();
        this.hudCommon();
      });
      this.scope.raf((dt) => this.frame(dt));
      this.scope.add(() => Input.detach(this));
    }
    countdown(done) {
      if (this.opts.noCountdown) { done(); return; }
      const box = el('div', { class: 'countdown', role: 'status', 'aria-live': 'assertive' });
      this.root.appendChild(box);
      let n = 3;
      const step = () => {
        if (!this.scope.alive) return;
        if (n === 0) { box.textContent = 'スタート！'; Sound.play('go'); this.scope.timeout(() => { box.remove(); done(); }, 380); return; }
        box.textContent = String(n); Sound.play('count');
        box.classList.remove('pop'); void box.offsetWidth; box.classList.add('pop');
        n--; this.scope.timeout(step, 560);
      };
      step();
    }
    frame(dt) {
      if (this.state !== 'run') return;
      this.t += dt;
      App.playMsSinceBreak += dt;
      if (this.ctrl.tick) this.ctrl.tick(dt);
      if (this.ended) return;
      if (this.ctrl.timeLimit) {
        const left = this.ctrl.timeLimit - this.t;
        this.hudSet('time', 'のこり', Util.fmtTime(left), { icon: '⏱', cls: left < 10000 ? 'warn' : '' });
        if (left <= 0) { this.end('time'); return; }
      }
      if (App.lesson && Date.now() > App.lesson.endAt) { this.end('lesson'); return; }
      this.hudTimer += dt; this.sampleT += dt;
      if (this.hudTimer > 150) { this.hudTimer = 0; this.hudCommon(); if (this.ghostNode) this.updateGhost(); }
      if (this.sampleT > 500) { this.sampleT = 0; this.rec.sample(this.t); }
    }
    showGhost(host) {
      if (!this.ghost || !this.ghost.length) return;
      this.ghostNode = el('div', { class: 'ghost-bar', 'aria-label': 'ゴースト（じこベストの じぶん）' }, [el('span', { class: 'g-me', text: 'いまの キミ' }), el('span', { class: 'g-ghost', text: 'ベストの キミ' })]);
      host.appendChild(this.ghostNode);
    }
    updateGhost() {
      const g = this.ghost; let gv = 0;
      for (const [t, v] of g) { if (t > this.t) break; gv = v; }
      const max = Math.max(g[g.length - 1][1], this.rec.correct, 1);
      this.ghostNode.firstChild.style.width = (this.rec.correct / max * 100) + '%';
      this.ghostNode.lastChild.style.width = (gv / max * 100) + '%';
      this.ghostNode.classList.toggle('ahead', this.rec.correct >= gv);
    }
    pause(reason) {
      if (this.state !== 'run') { if (this.state === 'paused' && reason === 'esc') this.resume(); return; }
      this.state = 'paused';
      Sound.stopBgm();
      const box = el('div', { class: 'pause-veil', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'いちじていし' }, [
        el('div', { class: 'pause-box' }, [
          el('h2', { text: reason === 'blur' || reason === 'hidden' ? 'ひとやすみ ちゅう' : 'いちじていし' }),
          el('p', { text: reason === 'blur' || reason === 'hidden' ? 'ほかの がめんに うつったので とめておいたよ。' : 'じゅんびが できたら つづけよう。' }),
          UI.button('つづける', { kind: 'primary big', icon: 'play', onClick: () => this.resume() }),
          UI.button('やめる', { kind: 'ghost', icon: 'exit', onClick: () => { this.pauseBox = null; this.end('quit'); } }),
        ]),
      ]);
      this.pauseBox = box; this.root.appendChild(box);
      setTimeout(() => { const b = box.querySelector('.btn'); if (b) b.focus(); }, 20);
    }
    resume() {
      if (this.state !== 'paused') return;
      if (this.pauseBox) { this.pauseBox.remove(); this.pauseBox = null; }
      this.state = 'run';
      Sound.startBgm(this.mode.bgm || 'play');
      Input.attach(this);
    }
    end(reason) {
      if (this.ended) return;
      this.ended = true; this.state = 'over';
      Input.detach(this);
      Sound.stopBgm();
      const info = (this.ctrl.finish && this.ctrl.finish(reason)) || {};
      const summary = this.rec.summary(Math.max(this.t, 1));
      if (reason === 'quit' && summary.correct < 10) { App.bus.emit('home'); return; }
      Results.show(this, summary, info, reason);
    }
  }
  /** コンボの段階（演出用） */
  const TIERS = [[0, ''], [10, 'ナイス'], [30, 'グレート'], [60, 'すごい'], [100, 'ファンタスティック'], [200, 'でんせつ']];
  function comboTier(c) { let lv = 0; TIERS.forEach(([n], i) => { if (c >= n) lv = i; }); return { lv, name: TIERS[lv][1] }; }
  return { Runner, comboTier };
})();

/* ==========================================================================
 * Results — 結果画面と報酬・保存
 * ========================================================================== */
const Results = (() => {
  'use strict';
  const { el } = Util;
  function show(run, s, info, reason) {
    const p = App.profile, mode = run.mode;
    // 異常な速度は記録しない（自動入力などの疑い）
    const sus = Analysis.suspicious(s);
    const bestKey = !sus && mode.bestKey ? mode.bestKey(run.opts) + ':' + s.input : null;
    Analysis.merge(p.stats, run.rec.s);
    p.recent = run.picker.recent.slice(-40);
    const review = new Set(p.review); run.rec.missWords.forEach(i => review.add(i)); p.review = [...review].slice(-100);
    const score = info.score ?? s.kpm;
    const aw = Progress.award(p, { mode: mode.id, cat: mode.cat, summary: s, ex: info.ex, weakMode: mode.id === 'weak', bestKey, score, genre: run.opts.genre });
    if (aw.best && bestKey && run.rec.curve.length > 4) {
      p.ghost[bestKey] = run.rec.curve.filter((_, i) => i % 2 === 0).slice(0, 400);
      const gk = Object.keys(p.ghost); if (gk.length > 18) delete p.ghost[gk[0]];
    }
    App.save(true);
    Store.addSession(s);

    const scope = run.scope;
    UI.show((params, sc) => build(run, s, info, aw, sus, reason, sc), { onBack: () => App.bus.emit('home') }, { replace: true });
    if (scope) scope.dispose();
  }
  function stat(label, value, icon) { return el('div', { class: 'stat' }, [el('span', { class: 'stat-ic', text: icon, 'aria-hidden': 'true' }), el('span', { class: 'stat-l', text: label }), el('b', { class: 'stat-v', text: String(value) })]); }
  function build(run, s, info, aw, sus, reason, scope) {
    const p = App.profile;
    const cleared = info.cleared !== false;
    const head = info.title || (reason === 'lesson' ? 'じゅぎょうの じかん おわり！' : cleared ? 'クリア！' : 'おつかれさま！');
    const mood = cleared ? 'happy' : 'normal';
    const xpNeed = Progress.need(p.level);
    const rewardList = el('ul', { class: 'rewards' }, [
      ...aw.breakdown.map(([k, v]) => el('li', {}, [el('span', { text: k }), el('b', { text: '+' + v + ' XP' })])),
      el('li', { class: 'star-line' }, [el('span', { text: 'スター' }), el('b', { text: '+' + aw.stars + ' ★' })]),
    ]);
    const extras = [];
    if (aw.best) extras.push(el('div', { class: 'banner best', role: 'status' }, [Art.icon('trophy'), el('span', { text: 'じこベスト こうしん！' })]));
    aw.levelUps.forEach(lv => extras.push(el('div', { class: 'banner level' }, [Art.icon('star'), el('span', { text: `レベル ${lv} に なった！ スキルポイント +1` })])));
    aw.ach.forEach(a => extras.push(el('div', { class: 'banner ach' }, [Art.icon('trophy'), el('span', { text: `じっせき「${a.name}」` })])));
    aw.titles.forEach(t => extras.push(el('div', { class: 'banner title' }, [Art.icon('flag'), el('span', { text: `しょうごう「${Progress.TITLES[t]}」を てにいれた` })])));
    aw.items.forEach(it => extras.push(el('div', { class: 'banner item' }, [Art.icon('bag'), el('span', { text: `アイテム「${it.name}」が ふえた` })])));
    aw.missions.forEach(m => extras.push(el('div', { class: 'banner mission' }, [Art.icon('check'), el('span', { text: `ミッション「${m.name}」たっせい +${m.reward}★` })])));
    if (aw.pet) extras.push(el('div', { class: 'banner pet' }, [Art.icon('heart'), el('span', { text: aw.pet.stage === 1 ? 'たまごが かえったよ！' : `ペットが ${Progress.PET_NAMES[aw.pet.kind]} に そだった！` })]));
    if (sus) extras.push(el('div', { class: 'banner warn' }, [el('span', { text: 'にゅうりょくが はやすぎるため、きろくには のこさなかったよ。' })]));

    const weak = Analysis.weakList(run.rec.s.keys, 3, 3).filter(w => w.rate > 0.15);
    const tips = [];
    if (s.acc < 85 && s.correct > 20) tips.push('せいかくさを たいせつに。ゆっくりで だいじょうぶ！');
    if (weak.length) tips.push(`きょう まちがえやすかった キー：${weak.map(w => w.k.toUpperCase()).join('・')}`);
    if (s.acc >= 97 && s.correct > 40) tips.push('とても ていねい！ すこし スピードを あげても いいかも。');

    const node = el('div', { class: 'results panel' }, [
      el('div', { class: 'res-head' }, [Art.mascot({ ...avatarOf(p), mood, size: 110 }), el('div', {}, [el('h1', { text: head }), info.sub ? el('p', { class: 'res-sub', text: info.sub }) : null])]),
      info.scoreLabel ? el('div', { class: 'res-score' }, [el('span', { text: info.scoreLabel }), el('b', { text: String(info.score) })]) : null,
      el('div', { class: 'stats-grid' }, [stat('KPM', s.kpm, '⚡'), stat('せいかくりつ', s.acc + '%', '🎯'), stat('ミス', s.miss, '✗'), stat('さいだいコンボ', s.combo, '🔥'), stat('ことば', s.words, '📝'), stat('じかん', Util.fmtTime(s.ms), '⏱')]),
      el('div', { class: 'res-extras' }, extras),
      el('section', { class: 'res-xp' }, [el('h2', { text: 'もらった けいけんち' }), rewardList, el('div', { class: 'lv-line' }, [el('span', { text: `Lv.${p.level}` }), UI.progressBar(p.xp, xpNeed, 'つぎの レベルまで')])]),
      tips.length ? el('section', { class: 'res-tips' }, [el('h2', { text: 'ワンポイント' }), el('ul', {}, tips.map(t => el('li', { text: t })))]) : null,
      el('div', { class: 'res-actions' }, info.actions ? info.actions.map((a, i) => UI.button(a.label, { kind: i === 0 ? 'primary big' : '', icon: 'refresh', cls: i === 0 ? 'again' : '', onClick: a.fn })).concat([UI.button('ホーム', { kind: 'ghost', icon: 'home', onClick: () => App.bus.emit('home') })]) : [
        UI.button('もういちど', { kind: 'primary big', icon: 'refresh', onClick: () => Screens.startMode(run.mode.id, run.opts, { replace: true }), cls: 'again' }),
        UI.button('モードを えらぶ', { icon: 'map', onClick: () => Screens.modeList(run.mode.cat) }),
        UI.button('ホーム', { kind: 'ghost', icon: 'home', onClick: () => App.bus.emit('home') }),
      ]),
    ]);
    if (cleared || aw.levelUps.length || aw.best) { scope.timeout(() => FX.confetti(aw.levelUps.length ? 120 : 60), 200); Sound.play(aw.levelUps.length ? 'level' : 'win'); }
    else Sound.play('lose');
    // Enterで「もういちど」
    const onKey = (e) => { if (e.key === 'Enter' && !UI.modalOpen && document.activeElement === document.body) { e.preventDefault(); node.querySelector('.again').click(); } };
    scope.on(document, 'keydown', onKey);
    // 休憩のすすめ（連続プレイの疲労対策）
    const bm = App.settings.breakMin;
    if (bm && App.playMsSinceBreak > bm * 60000) scope.timeout(() => Screens.breakTime(), 900);
    return node;
  }
  const avatarOf = (p) => ({ color: p.avatar.color, hat: p.avatar.hat, acc: p.avatar.acc });
  return { show, avatarOf };
})();
