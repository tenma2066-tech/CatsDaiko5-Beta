/* ==========================================================================
 * Modes — ゲームモード定義（ルールの違いをここに集約）
 *  各モード: { id, name, cat, icon, desc, rules[], setup[], create(run) → ctrl }
 *  ctrl: { stage, start, onWord, onMiss, onKey, tick, finish, timeLimit, multi, pick }
 * ========================================================================== */
const Modes = (() => {
  'use strict';
  const { el, clamp } = Util;
  const list = [];
  const def = (m) => { list.push(m); return m; };
  const P = () => App.profile;
  const sk = (id) => Progress.skill(P(), id);
  const hearts = (n, max) => '❤'.repeat(Math.max(0, n)) + '♡'.repeat(Math.max(0, max - n));
  const zukan = (id) => { const z = P().zukan; z[id] = (z[id] || 0) + 1; };
  const bar = (cls, label) => { const f = el('div', { class: 'bar-fill' }); const b = el('div', { class: 'bar ' + cls, role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100' }, f); b.set = (v) => { const pct = clamp(v, 0, 1) * 100; f.style.width = pct + '%'; b.setAttribute('aria-valuenow', String(Math.round(pct))); }; return b; };
  /** 1語ずつ出題する基本パターン */
  function sequential(run, o = {}) {
    let count = 0;
    return {
      next() {
        if (o.max && count >= o.max) { run.end('done'); return; }
        count++;
        const it = o.supply ? o.supply(count) : run.nextItem();
        run.setSingle(it, o.setOpts);
        if (o.onShow) o.onShow(it, count);
      },
      get count() { return count; },
    };
  }

  /* =========================== 基本モード =========================== */
  def({ id: 'free', name: 'じゆう れんしゅう', cat: 'basic', icon: '🌱', bgm: 'calm', showMeaning: true,
    desc: 'じかん せいげん なし。すきな ジャンルを じぶんの ペースで。', rules: ['おわりたい ときは Esc →「やめる」', 'ことばの いみも おぼえられるよ'],
    setup: ['genre'], create(run) {
      const q = sequential(run);
      const endBtn = UI.button('おわる', { kind: 'ghost', icon: 'exit', onClick: () => run.end('done') });
      return { stage: el('div', { class: 'free-stage' }, [Art.mascot({ ...Results.avatarOf(P()), mood: 'happy', size: 90 }), endBtn]),
        start: () => q.next(), onWord: () => { run.hudSet('words', 'ことば', q.count, { icon: '📝' }); q.next(); }, finish: () => ({ title: 'れんしゅう おつかれさま！' }) };
    } });

  def({ id: 'time', name: 'じかん チャレンジ', cat: 'basic', icon: '⏱', bestKey: (o) => `time${o.time || 60}`,
    desc: 'きめられた じかんで、どれだけ 正しく うてるかな？', rules: ['スコア = 正しく うった キー × せいかくりつ', 'ゴーストの じぶんと きそえるよ'],
    setup: ['genre', 'time'], create(run) {
      const q = sequential(run);
      const host = el('div', { class: 'time-stage' });
      run.showGhost(host);
      const score = () => Math.round(run.rec.correct * (run.stats().acc / 100));
      return { stage: host, timeLimit: (run.opts.time || 60) * 1000, start: () => q.next(),
        onWord: () => { run.hudSet('score', 'スコア', score(), { icon: '★' }); q.next(); },
        finish: () => ({ score: score(), scoreLabel: 'スコア', title: `${run.opts.time || 60}びょう チャレンジ` }) };
    } });

  def({ id: 'accuracy', name: 'せいかく チャレンジ', cat: 'basic', icon: '🎯', bestKey: () => 'acc',
    desc: 'ハートが なくなるまで。あわてず ていねいに！', rules: ['ミスすると ハートが 1つ へる', 'ミスなしの ことば 5こで ハートが 1つ もどる'],
    setup: ['genre'], create(run) {
      const max = 5; let hp = max, streak = 0;
      const q = sequential(run);
      const meter = el('div', { class: 'hearts', 'aria-live': 'polite' });
      const upd = () => { meter.textContent = hearts(hp, max); meter.setAttribute('aria-label', `ハート ${hp}`); };
      upd();
      return { stage: el('div', { class: 'acc-stage' }, [meter, el('p', { class: 'stage-tip', text: 'ゆっくりで いいよ。せいかくさが いちばん！' })]),
        start: () => q.next(),
        onMiss: (t) => { if (!t) return; hp--; streak = -1; upd(); FX.shake(meter); if (hp <= 0) run.end('lose'); },
        onWord: (t, r) => { if (r.perfect) { streak = Math.max(0, streak) + 1; if (streak >= 5 && hp < max) { hp++; streak = 0; upd(); Sound.play('coin'); } } else streak = 0; run.hudSet('words', 'ことば', q.count, { icon: '📝' }); q.next(); },
        finish: () => ({ score: q.count - (hp > 0 ? 0 : 1), scoreLabel: 'クリアした ことば', cleared: true }) };
    } });

  def({ id: 'speed', name: 'スピード チャレンジ', cat: 'basic', icon: '⚡', bestKey: (o) => 'speed' + (o.genre || ''),
    desc: '15この ことばを なんびょうで うてるかな？', rules: ['ぜんぶ うつまでの タイムを きそう', 'ミスは 1かい 0.5びょう ペナルティ'],
    setup: ['genre'], create(run) {
      const N = 15; const q = sequential(run, { max: N });
      const prog = bar('speed-bar', 'すすみぐあい');
      const host = el('div', { class: 'speed-stage' }, [prog]);
      run.showGhost(host);
      let penalty = 0;
      return { stage: host, start: () => q.next(), onMiss: (t) => { if (t) penalty += 500; },
        onWord: () => { prog.set(q.count / N); run.hudSet('words', 'のこり', N - q.count, { icon: '📝' }); q.next(); },
        tick: () => run.hudSet('time', 'タイム', (run.t / 1000).toFixed(1) + 'びょう', { icon: '⏱' }),
        finish: (reason) => { const total = (run.t + penalty) / 1000; const ok = q.count >= N && reason === 'done'; return { cleared: ok, score: ok ? Math.round(-total * 10) / 10 : -9999, scoreLabel: 'タイム（びょう）', sub: ok ? `タイム ${total.toFixed(1)}びょう（ペナルティ ${(penalty / 1000).toFixed(1)}）` : 'さいごまで いけなかったね' }; } };
    } });

  def({ id: 'weak', name: 'にがて こくふく', cat: 'basic', icon: '💪',
    desc: 'キミの にがてな もじ・キー・まちがえた ことばを あつめて しゅつだい。', rules: ['20この ことばに ちょうせん', 'がんばると とくべつな けいけんちが もらえる'],
    setup: [], create(run) {
      const N = 20; const q = sequential(run, { max: N });
      const rec = Analysis.recommend(P());
      const weakKeys = rec.weakKeys.map(w => w.k.toUpperCase()).join(' ') || 'まだ データが すくないよ';
      const prog = bar('weak-bar', 'すすみぐあい');
      return { stage: el('div', { class: 'weak-stage' }, [el('p', { text: 'ねらう キー：' + weakKeys }), prog]),
        start: () => q.next(), onWord: () => { prog.set(q.count / N); q.next(); },
        finish: () => ({ title: 'にがてに ちょうせんした！', sub: 'ちょうせんした ぶんだけ つよく なれるよ' }) };
    }, defaults: { weakFocus: 1, review: true } });

  def({ id: 'grade', name: 'がくねん べつ', cat: 'basic', icon: '🎒', bestKey: (o) => 'grade' + o.grade,
    desc: 'その がくねんで ならう かん字の ことばを れんしゅう。', rules: ['20この ことば', 'かん字には ふりがなが つくよ'],
    setup: ['grade'], create(run) {
      const N = 20; const q = sequential(run, { max: N });
      const g = run.opts.grade || 1;
      const prog = bar('grade-bar', 'すすみぐあい');
      return { stage: el('div', { class: 'grade-stage' }, [el('div', { class: 'big-badge', text: `${g}ねんせい` }), prog]),
        start: () => q.next(), onWord: () => { prog.set(q.count / N); q.next(); },
        finish: () => ({ score: run.stats().kpm, scoreLabel: 'KPM' }) };
    }, pool: (o) => { const g = o.grade || 1; let pool = Vocab.query({ genres: ['kanji' + g], grade: 6 }); pool = pool.concat(Vocab.query({ grade: g }).filter(it => it.kg === g)); return pool; } });

  /* ローマ字入門: レッスン別。全ての受理表記を表示して「どれでもOK」を体験 */
  const LESSONS = [
    { id: 'l1', name: 'あいうえお', kana: 'あいうえお', words: ['あい', 'うえ', 'あお', 'いえ', 'おい'] },
    { id: 'l2', name: 'かきくけこ', kana: 'かきくけこ', words: ['かき', 'こけ', 'いけ', 'かお', 'あき'] },
    { id: 'l3', name: 'さしすせそ', kana: 'さしすせそ', words: ['すし', 'あさ', 'いす', 'しお', 'かさ'] },
    { id: 'l4', name: 'たちつてと', kana: 'たちつてと', words: ['くつ', 'たこ', 'ちかい', 'て', 'いと'] },
    { id: 'l5', name: 'なにぬねの', kana: 'なにぬねの', words: ['ねこ', 'いぬ', 'なつ', 'にく', 'あの'] },
    { id: 'l6', name: 'はひふへほ', kana: 'はひふへほ', words: ['はな', 'ふね', 'ほし', 'ひと', 'へそ'] },
    { id: 'l7', name: 'まみむめも', kana: 'まみむめも', words: ['まめ', 'むし', 'もも', 'みみ', 'あめ'] },
    { id: 'l8', name: 'やゆよ・らりるれろ', kana: 'やゆよらりるれろ', words: ['よる', 'ゆき', 'りす', 'そら', 'くるま'] },
    { id: 'l9', name: 'わをん', kana: 'わをん', words: ['わに', 'みかん', 'ほん', 'てんき', 'こんにちは'] },
    { id: 'l10', name: 'てんてん・まる', kana: 'がぎぐげござじずぜぞだでどばびぶべぼぱぴぷぺぽ', words: ['ごはん', 'かぜ', 'でんしゃ', 'ぶどう', 'ぱんだ'] },
    { id: 'l11', name: 'ちいさい ゃゅょ', kana: 'きゃしゅちょにゃりゅ', words: ['きゅうり', 'しゃしん', 'ちょうちょ', 'きんぎょ', 'じゃんけん'] },
    { id: 'l12', name: 'ちいさい っ', kana: 'っ', words: ['きって', 'がっこう', 'ねっこ', 'まっすぐ', 'いっぱい'] },
    { id: 'l13', name: 'のばす ー', kana: 'ー', words: ['ケーキ', 'ボール', 'スープ', 'カレー', 'ノート'] },
  ];
  def({ id: 'intro', name: 'ローマ字 にゅうもん', cat: 'basic', icon: '🔤',
    desc: 'もじと キーの かんけいを 1つずつ。いろいろな うちかたが あるよ。', rules: ['「し」は si でも shi でも OK', 'ゆっくり ていねいに'],
    setup: ['lesson'], create(run) {
      const L = LESSONS.find(l => l.id === run.opts.lesson) || LESSONS[0];
      const singles = [];
      for (let i = 0; i < L.kana.length; i++) { const two = L.kana.substr(i, 2); if (Romaji.DOUBLE[two]) { singles.push(two); i++; } else if (L.kana[i] !== 'っ' && L.kana[i] !== 'ー') singles.push(L.kana[i]); }
      const seq = singles.concat(singles.slice().reverse()).concat(L.words).map((w, i) => ({ i: -1 - i, d: w, r: w, m: '', g: ['romaji'], kg: 0, keys: Romaji.minKeys(w), diff: 1, grade: 1 }));
      const ways = el('div', { class: 'ways', 'aria-live': 'polite' });
      const q = sequential(run, { max: seq.length, supply: (n) => seq[n - 1], setOpts: { forceRoma: true }, onShow: (it) => {
        Util.clear(ways);
        const opts = Romaji.DOUBLE[it.r] || Romaji.SINGLE[it.r];
        if (opts && opts.length > 1) ways.append('うちかた：', ...opts.map(o => el('code', { text: o })), ' どれでも OK！');
        else if (it.r.length === 1 && opts) ways.append('うちかた：', el('code', { text: opts[0] }));
        else ways.append('ことばに ちょうせん！');
      } });
      const prog = bar('intro-bar', 'すすみぐあい');
      return { stage: el('div', { class: 'intro-stage' }, [el('div', { class: 'lesson-name', text: 'レッスン：' + L.name }), ways, prog]),
        start: () => q.next(), onWord: () => { prog.set(q.count / seq.length); q.next(); },
        finish: (r) => { if (r === 'done') P().season['lesson_' + L.id] = 1; return { title: r === 'done' ? `「${L.name}」クリア！` : 'また ちょうせんしてね' }; } };
    } });

  /* タッチタイピング: キーの位置を体で覚える（英字ドリル） */
  const TOUCH = [
    { id: 't1', name: 'ホームポジション F・J', keys: 'fj' }, { id: 't2', name: 'ホーム（ひだり）', keys: 'asdf' }, { id: 't3', name: 'ホーム（みぎ）', keys: 'jkl;' },
    { id: 't4', name: 'ホーム ぜんぶ', keys: 'asdfghjkl;' }, { id: 't5', name: 'うえの だん', keys: 'qwertyuiop' }, { id: 't6', name: 'したの だん', keys: 'zxcvbnm,./' },
    { id: 't7', name: 'ぼいん AIUEO', keys: 'aiueo' }, { id: 't8', name: 'すうじ', keys: '1234567890' }, { id: 't9', name: 'ぜんぶの もじ', keys: 'abcdefghijklmnopqrstuvwxyz' },
  ];
  def({ id: 'touch', name: 'タッチタイピング', cat: 'basic', icon: '🖐', bestKey: (o) => 'touch' + (o.lesson || 't1'),
    desc: 'キーボードを 見ないで うつ れんしゅう。ゆびの ばしょを おぼえよう。', rules: ['F と J の でっぱりに ひとさしゆびを おこう', 'さいごは キーボード ガイドが きえるよ'],
    setup: ['touch'], create(run) {
      const L = TOUCH.find(l => l.id === run.opts.lesson) || TOUCH[0];
      const rnd = Math.random; const N = 18;
      const mk = (n) => { const len = n < 6 ? 3 : n < 12 ? 4 : 5; let s = ''; for (let i = 0; i < len; i++) s += L.keys[Math.floor(rnd() * L.keys.length)]; return { i: -100 - n, d: s, r: s, m: '', g: ['touch'], kg: 0, keys: len, diff: 1, grade: 1, en: true }; };
      const q = sequential(run, { max: N, supply: mk, setOpts: { forceRoma: true }, onShow: (it, n) => { run.kbd.el.classList.toggle('blind', n > 12); } });
      const prog = bar('touch-bar', 'すすみぐあい');
      return { stage: el('div', { class: 'touch-stage' }, [el('div', { class: 'lesson-name', text: L.name }), el('p', { class: 'stage-tip', text: 'がめんの キーボードを 見て、ゆびを うごかそう。13もんめから ガイドが うすく なるよ。' }), prog]),
        start: () => { run.kbd.el.hidden = false; q.next(); }, onWord: () => { prog.set(q.count / N); q.next(); }, finish: () => ({ score: run.stats().kpm, scoreLabel: 'KPM' }) };
    } });

  /* =========================== ゲームモード =========================== */
  function battleView(heroLabel) {
    const hero = el('div', { class: 'hero' }, Art.mascot({ ...Results.avatarOf(P()), size: 96 }));
    const enemyBox = el('div', { class: 'enemy' });
    const hpHero = el('div', { class: 'hp-hero', 'aria-live': 'polite' });
    const hpEnemy = bar('hp-enemy', 'てきの HP');
    const atk = bar('atk', 'てきの こうげき ゲージ');
    const name = el('div', { class: 'enemy-name' });
    const node = el('div', { class: 'battle' }, [el('div', { class: 'side hero-side' }, [hero, hpHero]), el('div', { class: 'side enemy-side' }, [name, enemyBox, hpEnemy, atk])]);
    return { node, hero, enemyBox, hpHero, hpEnemy, atk, name,
      setEnemy(id, o = {}) { Util.clear(enemyBox); enemyBox.appendChild(Art.monster(id, o.size || 130, { label: true, cls: o.cls })); name.textContent = Art.MON[id].name + (o.suffix || ''); },
      hit() { enemyBox.classList.remove('hit'); void enemyBox.offsetWidth; enemyBox.classList.add('hit'); },
      hurt() { hero.classList.remove('hurt'); void hero.offsetWidth; hero.classList.add('hurt'); },
    };
  }

  const WEAPONS = [['ぼうきれ', 0], ['きの けん', 1], ['てつの けん', 2], ['ほしの けん', 3], ['にじの けん', 4]];
  const SHIELDS = [['なべの ふた', 0], ['きの たて', 1], ['てつの たて', 2], ['ほしの たて', 3]];
  def({ id: 'rpg', name: 'タイピング RPG', cat: 'game', icon: '⚔', bgm: 'adventure', bestKey: () => 'rpg',
    desc: 'ダンジョンを すすもう！ ことばで こうげき、てきの ゲージが たまる まえに たおせ。', rules: ['ミスなしの ことばは かいしんの いちげき', '5かい ごとに チェックポイント', 'Enter で やくそう（HP かいふく）'],
    setup: [], create(run) {
      const v = battleView();
      const gear = P().gear;
      const maxHp = 3 + sk('s_hp') + SHIELDS[gear.s][1];
      let hp = maxHp, floor = Math.max(1, Math.floor((P().rpg - 1) / 5) * 5 + 1), kills = 0, herbs = 1, enemy = null, atkT = 0;
      const regular = Art.MONSTERS.filter(m => !m.boss);
      const info = el('div', { class: 'rpg-info' });
      const upd = () => { v.hpHero.textContent = hearts(hp, maxHp); info.textContent = `ちか ${floor}かい ・ やくそう ×${herbs} ・ ${WEAPONS[gear.w][0]}・${SHIELDS[gear.s][0]}`; run.hudSet('floor', 'かい', floor, { icon: '🏰' }); };
      const spawn = () => {
        const isBoss = floor % 5 === 0 && kills % 3 === 2;
        const m = isBoss ? Art.MONSTERS.filter(x => x.boss)[Math.floor(floor / 5 - 1) % Art.MONSTERS.filter(x => x.boss).length] : regular[(floor * 7 + kills * 3) % regular.length];
        const maxe = Math.round((m.boss ? 6 : 2 + m.hp) * (1 + floor * 0.06));
        enemy = { m, hp: maxe, max: maxe, boss: isBoss };
        v.setEnemy(m.id, { suffix: isBoss ? '（ボス）' : '' });
        v.hpEnemy.set(1); atkT = kills === 0 ? -3000 : -900; // 出だしと撃破直後は少し待ってくれる
      };
      const atkTime = () => Math.max(4500, 11000 - floor * 250) * (enemy && enemy.boss ? 0.85 : 1);
      const q = sequential(run);
      const herbBtn = UI.button('やくそう', { icon: 'heart', kind: 'ghost', onClick: () => heal() });
      const heal = () => { if (herbs > 0 && hp < maxHp) { herbs--; hp++; Sound.play('coin'); upd(); } };
      upd();
      return { stage: el('div', { class: 'rpg-stage' }, [v.node, el('div', { class: 'rpg-foot' }, [info, herbBtn])]),
        start: () => { spawn(); q.next(); }, enter: heal,
        tick: (dt) => {
          if (!enemy) return;
          atkT += dt; v.atk.set(atkT / atkTime());
          if (atkT >= atkTime()) { atkT = 0; hp--; v.hurt(); Sound.play('hurt'); upd(); if (hp <= 0) run.end('lose'); }
        },
        onWord: (t, r) => {
          let dmg = 1 + Math.floor(t.item.keys / 8) + WEAPONS[gear.w][1];
          if (r.perfect) dmg = Math.round(dmg * (1.5 + 0.2 * sk('s_crit')));
          enemy.hp -= dmg; v.hit(); Sound.play('hit');
          run.floatAt(v.enemyBox, (r.perfect ? 'かいしん！ ' : '') + '-' + dmg, r.perfect ? 'crit' : '');
          v.hpEnemy.set(enemy.hp / enemy.max);
          atkT = Math.max(0, atkT - 800);
          if (enemy.hp <= 0) {
            zukan(enemy.m.id); kills++;
            if (enemy.boss) P().totals.bossWins++;
            FX.stars(...FX.centerOf(v.enemyBox), 10);
            if (Math.random() < 0.3) { herbs++; UI.toast('やくそうを みつけた！', 'good', 1500); }
            // そうび: ふかい かいほど よい ものが でる（てに いれたら じどうで そうび）
            if (Math.random() < (enemy.boss ? 0.8 : 0.12)) {
              const tier = Math.min(Math.floor(floor / 5) + 1, 4);
              if (Math.random() < 0.5 && tier > gear.w && tier < WEAPONS.length) { gear.w = tier; UI.toast(`「${WEAPONS[tier][0]}」を てにいれた！ こうげき アップ`, 'good', 2400); Sound.play('level'); }
              else if (Math.min(tier, 3) > gear.s) { gear.s = Math.min(tier, 3); UI.toast(`「${SHIELDS[gear.s][0]}」を てにいれた！ つぎの ぼうけんから HP アップ`, 'good', 2400); Sound.play('level'); }
            }
            if (kills % 3 === 0) { floor++; P().rpg = Math.max(P().rpg, floor); UI.announce(`ちか ${floor}かいへ すすんだ`); }
            upd(); spawn();
          }
          q.next();
        },
        finish: () => ({ score: floor * 100 + kills, scoreLabel: 'とうたつ', title: `ちか ${floor}かい まで すすんだ！`, sub: `たおした モンスター：${kills}たい`, cleared: kills > 0 }) };
    }, defaults: { keys: [2, 16] } });
  // RPGは Enter でやくそう
  const rpgEnter = (run) => run.ctrl.enter && run.ctrl.enter();

  def({ id: 'boss', name: 'ボス バトル', cat: 'game', icon: '👑', bgm: 'boss', bestKey: (o) => 'boss_' + (o.boss || 'm_pochi'),
    desc: '大きな ボスと 1たい1！ ボスの ためこうげきは「シールドの ことば」で ふせごう。', rules: ['ながい ことばほど 大ダメージ', 'ボスが ためはじめたら、あかい ことばを いそいで うつ', '120びょう いないに たおそう'],
    setup: ['boss'], create(run) {
      const v = battleView();
      const m = Art.MON[run.opts.boss] || Art.MON.m_pochi;
      const maxHp = 4 + sk('s_hp');
      let hp = maxHp, bhp = m.hp * 6, bmax = bhp, charge = -1, chargeT = 0, nextCharge = 14000, shield = false, win = false;
      v.setEnemy(m.id, { size: 160, cls: 'boss-mon' });
      const q = sequential(run);
      const warn = el('div', { class: 'boss-warn', role: 'alert' });
      const upd = () => { v.hpHero.textContent = hearts(hp, maxHp); v.hpEnemy.set(bhp / bmax); run.hudSet('bhp', 'ボスHP', Math.max(0, bhp), { icon: '👑' }); };
      upd();
      const longPool = Vocab.query({ grade: App.grade(), keys: [10, 30] });
      return { stage: el('div', { class: 'boss-stage' }, [v.node, warn]), timeLimit: 120000,
        start: () => q.next(),
        tick: (dt) => {
          if (charge < 0) { nextCharge -= dt; if (nextCharge <= 0) {
            charge = 0; chargeT = 7000 + Math.min(4000, 400 * App.grade()); shield = true;
            warn.textContent = 'ボスが ちからを ためている！ あかい ことばで ふせげ！';
            run.setSingle(longPool.length ? longPool[Math.floor(Math.random() * longPool.length)] : run.nextItem());
            run.panel.el.classList.add('shield');
          } }
          else { charge += dt; v.atk.set(charge / chargeT); if (charge >= chargeT) {
            hp -= 2; v.hurt(); Sound.play('hurt'); FX.shake(run.root); charge = -1; nextCharge = 12000; shield = false;
            warn.textContent = ''; run.panel.el.classList.remove('shield'); v.atk.set(0); upd();
            if (hp <= 0) { run.end('lose'); return; } q.next();
          } }
        },
        onMiss: (t) => { if (t && !shield && Math.random() < 0.15) { hp--; v.hurt(); upd(); if (hp <= 0) run.end('lose'); } },
        onWord: (t, r) => {
          if (shield) { shield = false; charge = -1; nextCharge = 11000 + Math.random() * 5000; warn.textContent = 'シールド せいこう！'; run.panel.el.classList.remove('shield'); v.atk.set(0); Sound.play('coin'); run.scope.timeout(() => { warn.textContent = ''; }, 1500); }
          const dmg = Math.round(t.item.keys * (r.perfect ? 1.3 + 0.2 * sk('s_crit') : 1) * (charge >= 0 ? 0 : 1));
          bhp -= dmg; v.hit(); Sound.play('hit'); run.floatAt(v.enemyBox, '-' + dmg, r.perfect ? 'crit' : '');
          upd();
          if (bhp <= 0) { win = true; zukan(m.id); run.end('win'); return; }
          if (bhp < bmax / 3) v.enemyBox.classList.add('angry');
          q.next();
        },
        finish: () => ({ cleared: win, ex: { bossWin: win, hp }, score: win ? Math.round(120000 - run.t) : 0, scoreLabel: win ? 'のこりタイム（ms）' : null, title: win ? `${m.name}を たおした！` : 'まけちゃった…また ちょうせんしよう', sub: win ? `のこり HP ${hp}` : '' }) };
    } });

  def({ id: 'monster', name: 'モンスター たいじ', cat: 'game', icon: '👾', bestKey: () => 'monster',
    desc: 'ちかづいてくる モンスターの ことばを うって たいじ！ どれから うつかは キミしだい。', rules: ['さいしょの キーで ねらう あいてが きまる', 'キミの ところまで きたら ハートが へる', 'だんだん かずが ふえるよ'],
    setup: ['genre'], multi: true, create(run) {
      const field = el('div', { class: 'mon-field' });
      const heroN = el('div', { class: 'mon-hero' }, Art.mascot({ ...Results.avatarOf(P()), size: 70 }));
      field.appendChild(heroN);
      let hp = 3, kills = 0, spawnT = 0, wave = 1;
      const pace = 0.72 + App.grade() * 0.07; // 低学年はゆっくり
      const upd = () => run.hudSet('hp', 'ハート', hearts(hp, 3), { icon: '' });
      const regular = Art.MONSTERS.filter(m => !m.boss);
      const spawn = () => {
        const it = run.picker.next();
        const m = regular[Math.floor(Math.random() * Math.min(regular.length, 4 + wave * 2))];
        const t = run.addTarget(it, { x: 86, y: 8 + Math.random() * 60, speed: (2.2 + wave * 0.45) * pace / Math.max(4, it.keys) * 4.2, m });
        const node = el('div', { class: 'mon-unit' }, [Art.monster(m.id, 56), run.wordTag(t)]);
        t.view.node = node; field.appendChild(node);
        node.style.top = t.data.y + '%';
      };
      upd();
      return { stage: field, multi: true,
        pick: (c) => c.sort((a, b) => a.data.x - b.data.x)[0],
        start: () => { spawn(); },
        tick: (dt) => {
          spawnT += dt;
          const maxN = Math.min(2 + wave, 6);
          if (spawnT > Math.max(1200, 3600 - wave * 300) && run.targets.length < maxN) { spawnT = 0; spawn(); }
          for (const t of run.targets.slice()) {
            t.data.x -= t.data.speed * dt / 1000 * (run.locked === t ? 0.6 : 1);
            t.view.node.style.left = t.data.x + '%';
            if (t.data.x <= 8) { run.removeTarget(t); hp--; upd(); Sound.play('hurt'); FX.shake(heroN); if (hp <= 0) { run.end('lose'); return; } }
          }
        },
        onWord: (t) => { kills++; zukan(t.data.m.id); if (kills % 8 === 0) { wave++; UI.announce('ウェーブ ' + wave); run.floatAt(field, 'ウェーブ ' + wave, 'combo'); } run.hudSet('kills', 'たいじ', kills, { icon: '⚔' }); run.removeTarget(t); if (!run.targets.length) spawn(); },
        finish: () => ({ score: kills, scoreLabel: 'たいじした かず', sub: `ウェーブ ${wave} まで すすんだ`, cleared: kills >= 5 }) };
    }, defaults: { keys: [2, 10], sentence: false } });

  def({ id: 'race', name: 'タイピング レース', cat: 'game', icon: '🏁', bestKey: () => 'race',
    desc: 'CPUの くるまと きょうそう！ 正しく うつほど はやく すすむ。', rules: ['200キーで ゴール', 'ミスすると くるまが すこし スリップ', '1いを めざそう'],
    setup: ['genre', 'cpu'], create(run) {
      const GOAL = 200;
      const lvl = run.opts.cpu || 2;
      const base = [0, 45, 80, 130, 200][lvl];
      const cpus = [{ name: 'ピコ', kpm: base * 0.85, c: '#5AA9FF' }, { name: 'ムー', kpm: base, c: '#3CC8A8' }, { name: 'ガルル', kpm: base * 1.15, c: '#A58CF5' }].map(c => ({ ...c, pos: 0, done: 0 }));
      const lanes = el('div', { class: 'race-track' });
      const mkLane = (label, color, me) => { const car = el('div', { class: 'car' + (me ? ' me' : '') }, [el('span', { class: 'car-body', text: me ? '🚙' : '🚗', 'aria-hidden': 'true' }), el('span', { class: 'car-name', text: label })]); car.style.setProperty('--c', color); const lane = el('div', { class: 'lane' }, [car, el('div', { class: 'goal', 'aria-hidden': 'true', text: '🏁' })]); lanes.appendChild(lane); return car; };
      const myCar = mkLane('キミ', '#FF7A59', true);
      cpus.forEach(c => { c.car = mkLane(c.name, c.c, false); });
      let slip = 0, place = 0, finishedAt = 0;
      const q = sequential(run);
      const rankOf = () => 1 + cpus.filter(c => c.pos > run.rec.correct).length;
      return { stage: lanes, start: () => q.next(),
        tick: (dt) => {
          slip = Math.max(0, slip - dt);
          for (const c of cpus) { if (c.pos < GOAL) { c.pos += (c.kpm / 60000) * dt * (0.85 + Math.random() * 0.3); if (c.pos >= GOAL) c.done = run.t; } c.car.style.left = Math.min(c.pos / GOAL, 1) * 88 + '%'; }
          myCar.style.left = Math.min(run.rec.correct / GOAL, 1) * 88 + '%';
          myCar.classList.toggle('slip', slip > 0);
          run.hudSet('rank', 'じゅんい', rankOf() + 'い', { icon: '🏁' });
          if (cpus.every(c => c.pos >= GOAL) && !place) { place = 4; run.end('lose'); }
        },
        onMiss: () => { slip = 300; },
        onKey: () => { if (run.rec.correct >= GOAL && !place) { place = rankOf(); finishedAt = run.t; run.end('done'); } },
        onWord: () => q.next(),
        finish: () => ({ cleared: place === 1, score: place ? 5 - place : 0, scoreLabel: 'じゅんい', title: place ? `${place}い で ゴール！` : 'レース しゅうりょう', sub: finishedAt ? `タイム ${(finishedAt / 1000).toFixed(1)}びょう` : '' }) };
    }, defaults: { keys: [2, 16] } });

  def({ id: 'falling', name: 'ことばの つみき', cat: 'game', icon: '🧱', bestKey: () => 'falling',
    desc: 'ふってくる ことばを うって けそう。じめんに おちると つみきに なって つみあがる！', rules: ['つみきに なった ことばも うてば けせる', 'てっぺんまで つみあがったら おわり', 'みじかい ことばが はやく おちてくる'],
    setup: ['genre'], multi: true, create(run) {
      const COLS = 5, ROWS = 6;
      const box = el('div', { class: 'fall-field' });
      const ground = new Array(COLS).fill(0);
      let spawnT = 800, cleared = 0, speedUp = 1;
      const pace = 0.72 + App.grade() * 0.07;
      const spawn = () => {
        const it = run.picker.next();
        const col = Math.floor(Math.random() * COLS);
        const t = run.addTarget(it, { col, y: 0, landed: false, vy: (7 + speedUp * 2) * pace / Math.max(3, it.keys) * 4 });
        const node = run.wordTag(t, 'fall-word');
        node.style.left = (col * (100 / COLS) + 1) + '%'; node.style.width = (100 / COLS - 2) + '%';
        box.appendChild(node);
      };
      const rowH = 100 / (ROWS + 2);
      return { stage: box, multi: true,
        pick: (c) => c.sort((a, b) => (b.data.landed ? 200 : b.data.y) - (a.data.landed ? 200 : a.data.y))[0],
        start: () => spawn(),
        tick: (dt) => {
          spawnT -= dt;
          if (spawnT <= 0) { spawnT = Math.max(900, 2800 - cleared * 40); spawn(); }
          speedUp = 1 + cleared / 15;
          for (const t of run.targets.slice()) {
            const d = t.data; if (d.landed) continue;
            const floorY = 100 - (ground[d.col] + 1) * rowH;
            d.y = Math.min(floorY, d.y + d.vy * dt / 1000 * (run.locked === t ? 0.5 : 1));
            t.view.node.style.top = d.y + '%';
            if (d.y >= floorY) {
              d.landed = true; d.row = ground[d.col]; ground[d.col]++; t.view.node.classList.add('landed'); Sound.play('pop');
              if (ground[d.col] >= ROWS) { run.end('lose'); return; }
            }
          }
          run.hudSet('h', 'たかさ', Math.max(...ground) + '/' + ROWS, { icon: '🧱' });
        },
        onWord: (t) => {
          cleared++;
          const d = t.data;
          if (d.landed) {
            // 上に積まれたブロックを1段下げる
            ground[d.col]--;
            for (const o of run.targets) if (o !== t && o.data.col === d.col && o.data.landed && o.data.row > d.row) { o.data.row--; o.view.node.style.top = (100 - (o.data.row + 1) * rowH) + '%'; }
          }
          run.hudSet('cl', 'けした', cleared, { icon: '✨' });
          run.removeTarget(t);
        },
        finish: () => ({ score: cleared, scoreLabel: 'けした ことば', cleared: cleared >= 10 }) };
    }, defaults: { keys: [2, 9], sentence: false } });

  def({ id: 'treasure', name: 'たから さがし', cat: 'game', icon: '💎', bgm: 'adventure', bestKey: () => 'treasure',
    desc: 'マスの ことばを うって ほりだそう。ヒントを たよりに おたからを みつけて！', rules: ['ほれる かいすうは かぎられている', '「あつい」ほど おたからが ちかい', '3つ みつけると つぎの しまへ'],
    setup: ['genre'], multi: true, create(run) {
      const W = 5, H = 4;
      let island = 1, digs = 0, found = 0, total = 0, maxDigs = 11;
      const grid = el('div', { class: 'tr-grid' });
      const hint = el('div', { class: 'tr-hint', 'aria-live': 'polite', text: 'すきな マスの ことばを うってね' });
      let gems = [];
      const setup = () => {
        for (const t of run.targets.slice()) run.removeTarget(t);
        Util.clear(grid); digs = 0; found = 0; maxDigs = 11 + sk('s_radar');
        const cells = Util.shuffle([...Array(W * H).keys()]);
        gems = cells.slice(0, 3);
        for (let i = 0; i < W * H; i++) {
          const it = run.picker.next();
          const t = run.addTarget(it, { cell: i });
          const n = el('div', { class: 'tr-cell' }, run.wordTag(t));
          t.view.node = n; grid.appendChild(n);
        }
        run.hudSet('isl', 'しま', island, { icon: '🏝' });
      };
      const dist = (a, b) => Math.abs(a % W - b % W) + Math.abs(Math.floor(a / W) - Math.floor(b / W));
      const dirName = (from, to) => { const dx = to % W - from % W, dy = Math.floor(to / W) - Math.floor(from / W); return (dy < 0 ? 'うえ' : dy > 0 ? 'した' : '') + (dx < 0 ? 'ひだり' : dx > 0 ? 'みぎ' : ''); };
      return { stage: el('div', { class: 'tr-stage' }, [hint, grid]), multi: true, timeLimit: 150000,
        start: setup,
        onWord: (t) => {
          digs++;
          const c = t.data.cell;
          const cellNode = t.view.node;
          t.view.node = null; run.removeTarget(t);
          cellNode.classList.add('dug');
          if (gems.includes(c)) {
            found++; total++; gems = gems.filter(g => g !== c);
            Util.clear(cellNode).appendChild(el('span', { class: 'gem', text: '💎', role: 'img', 'aria-label': 'おたから' }));
            Sound.play('coin'); FX.stars(...FX.centerOf(cellNode), 10);
            hint.textContent = `おたからを みつけた！（${found}/3）`;
            P().season.treasures = (P().season.treasures || 0) + 1;
            if (found >= 3) { island++; hint.textContent = 'つぎの しまへ！'; run.scope.timeout(setup, 900); return; }
          } else {
            const d = Math.min(...gems.map(g => dist(c, g)));
            const word = d <= 1 ? 'あつい！🔥' : d === 2 ? 'あたたかい ☀' : d === 3 ? 'ぬるい 🌤' : 'つめたい ❄';
            const near = gems.reduce((a, g) => dist(c, g) < dist(c, a) ? g : a, gems[0]);
            Util.clear(cellNode).appendChild(el('span', { class: 'heat', text: d <= 1 ? '🔥' : d === 2 ? '☀' : d === 3 ? '🌤' : '❄' }));
            hint.textContent = word + (sk('s_radar') >= 2 || (sk('s_radar') && d <= 2) ? `（${dirName(c, near)}の ほう）` : '');
          }
          run.hudSet('dig', 'のこり', Math.max(0, maxDigs - digs) + 'かい', { icon: '⛏' });
          if (digs >= maxDigs) run.end('done');
        },
        finish: () => ({ score: total, scoreLabel: 'おたから', sub: `${island}ばんめの しま まで いった`, cleared: total >= 3 }) };
    }, defaults: { keys: [2, 8], sentence: false } });

  const PLANETS = ['ポポロ星', 'キラリン星', 'モクモク星', 'プルル星', 'ゴロン星', 'ハッパ星', 'ミルキー星', 'ドーナツ星', 'ピカピカ星', 'ヒエヒエ星', 'ポカポカ星', 'ニジイロ星'];
  def({ id: 'space', name: 'うちゅう たんけん', cat: 'game', icon: '🚀', bgm: 'space', bestKey: () => 'space',
    desc: 'ねんりょうを うって ほしの うみへ！ ねんりょうが なくなる まえに とおくへ。', rules: ['正しく うつと ねんりょうが ふえる', 'いん石は みじかい じかんで うたないと ねんりょうが へる', 'わくせいを はっけんすると ずかんに のこる'],
    setup: ['genre'], create(run) {
      let fuel = 60, dist = 0, found = 0, rock = null;
      const sky = el('div', { class: 'space-sky' });
      const ship = el('div', { class: 'ship', text: '🚀', role: 'img', 'aria-label': 'うちゅうせん' });
      const fuelBar = bar('fuel', 'ねんりょう');
      const planetsRow = el('div', { class: 'planets', 'aria-live': 'polite' });
      const rockBox = el('div', { class: 'rock-box' });
      sky.append(ship, rockBox);
      const q = sequential(run);
      const eff = 1 - 0.12 * sk('s_fuel');
      let nextPlanet = 300, rockT = 9000;
      const rockPool = Vocab.query({ keys: [2, 6] });
      return { stage: el('div', { class: 'space-stage' }, [sky, fuelBar, planetsRow]),
        start: () => q.next(),
        tick: (dt) => {
          fuel -= dt / 1000 * (1.6 + dist / 800) * eff;
          dist += dt / 1000 * (4 + fuel / 12);
          fuelBar.set(fuel / 100);
          sky.style.setProperty('--sp', String(1 + fuel / 50));
          run.hudSet('dist', 'きょり', Math.floor(dist) + 'km', { icon: '🚀' });
          if (dist >= nextPlanet) { const name = PLANETS[found % PLANETS.length]; found++; nextPlanet += 300 + found * 120; planetsRow.appendChild(el('span', { class: 'planet', text: '🪐 ' + name })); UI.toast(`${name}を はっけん！`, 'good', 1800); P().season.planets = (P().season.planets || 0) + 1; Sound.play('coin'); }
          if (!rock) { rockT -= dt; if (rockT <= 0 && rockPool.length) {
            const it = rockPool[Math.floor(Math.random() * rockPool.length)];
            rock = run.addTarget(it, { left: 4000, keep: true });
            const n = el('div', { class: 'rock' }, [el('span', { text: '☄', 'aria-hidden': 'true' }), run.wordTag(rock, 'rock-tag')]);
            rock.view.node = n; Util.clear(rockBox).appendChild(n);
            run.locked = null; UI.announce('いん石が きた！');
          } } else {
            rock.data.left -= dt;
            rock.view.node.style.opacity = String(0.4 + rock.data.left / 4000 * 0.6);
            if (rock.data.left <= 0) { fuel -= 20; Sound.play('hurt'); FX.shake(ship); run.removeTarget(rock); rock = null; rockT = 7000 + Math.random() * 5000; if (!run.locked) q.next(); }
          }
          if (fuel <= 0) run.end('done');
        },
        pick: (c) => c.find(x => x === rock) || c[0],
        onKey: () => { fuel = Math.min(100, fuel + 0.9); },
        onWord: (t) => {
          if (t === rock) { run.removeTarget(rock); rock = null; rockT = 8000 + Math.random() * 6000; fuel = Math.min(100, fuel + 6); run.floatAt(ship, 'よけた！', 'crit'); if (!run.targets.length) q.next(); return; }
          q.next();
        },
        finish: () => ({ score: Math.floor(dist), scoreLabel: 'とんだ きょり（km）', sub: `はっけんした わくせい：${found}こ`, cleared: found > 0 }) };
    }, multiAware: true });

  def({ id: 'survival', name: 'サバイバル', cat: 'game', icon: '🔥', bestKey: () => 'survival',
    desc: 'じかんが どんどん へっていく！ ことばを うって じかんを かせごう。', rules: ['ことばを うつと じかんが ふえる', 'ミスなしなら ボーナス', 'じかんの へりかたは だんだん はやくなる'],
    setup: ['genre'], create(run) {
      let bank = 20000 + sk('s_time') * 3000;
      const clock = el('div', { class: 'surv-clock', 'aria-live': 'off' });
      const q = sequential(run);
      return { stage: el('div', { class: 'surv-stage' }, [clock]), start: () => q.next(),
        tick: (dt) => { bank -= dt * (1 + run.t / 90000); clock.textContent = (Math.max(0, bank) / 1000).toFixed(1); clock.classList.toggle('low', bank < 5000); if (bank <= 0) run.end('done'); },
        onMiss: (t) => { if (t) bank -= 500; },
        onWord: (t, r) => { const add = t.item.keys * 300 + (r.perfect ? 1000 : 0); bank += add; run.floatAt(clock, '+' + (add / 1000).toFixed(1), r.perfect ? 'crit' : ''); q.next(); },
        finish: () => ({ score: Math.round(run.t / 100) / 10, scoreLabel: 'いきのこった じかん（びょう）', cleared: run.t > 30000 }) };
    }, defaults: { keys: [2, 16] } });

  def({ id: 'endless', name: 'むげん チャレンジ', cat: 'game', icon: '♾', bestKey: () => 'endless',
    desc: '1つ1つの ことばに タイマー！ どこまで つづけられるかな？', rules: ['タイマーが きれると ハートが へる', '10こ ごとに レベルアップ', 'ハートが なくなったら おわり'],
    setup: ['genre'], create(run) {
      let hp = 3, level = 1, n = 0, limit = 0, left = 0;
      const tb = bar('word-timer', 'ことばの のこりじかん');
      const q = sequential(run, { onShow: (it) => { limit = Math.max(2500, (it.keys * 600 + 3000) * Math.pow(0.93, level - 1)) + sk('s_time') * 500; left = limit; if (n < 3) { limit += 1500; left = limit; } } });
      const upd = () => run.hudSet('hp', 'ハート', hearts(hp, 3), { icon: '' });
      upd();
      return { stage: el('div', { class: 'endless-stage' }, [tb]), start: () => q.next(),
        tick: (dt) => { left -= dt; tb.set(left / limit); if (left <= 0) { hp--; upd(); Sound.play('hurt'); FX.shake(run.panel.el); if (hp <= 0) { run.end('lose'); return; } q.next(); } },
        onWord: () => { n++; if (n % 10 === 0) { level++; run.floatAt(tb, 'レベル ' + level, 'combo'); } run.hudSet('lv', 'レベル', level, { icon: '♾' }); q.next(); },
        finish: () => ({ score: n, scoreLabel: 'クリアした ことば', sub: `レベル ${level} まで とうたつ`, cleared: n >= 10 }) };
    }, defaults: { keys: [2, 16] } });

  def({ id: 'story', name: 'ストーリー', cat: 'game', icon: '🗺', bgm: 'calm',
    desc: 'キーポンと いっしょに しまの もじを とりもどす ぼうけん。', rules: ['おはなしの ぶんを うって すすもう', 'さいごに ボスが まっている'],
    setup: ['chapter'], create(run) {
      const ch = STORY[run.opts.chapter || 0] || STORY[0];
      const lines = ch.lines.map((l, i) => ({ i: -500 - i, d: l[0], r: l[1], m: '', g: ['story'], kg: KanjiGrades.gradeOf(l[0]), keys: Romaji.minKeys(l[1]), diff: 3, grade: 1 }));
      const talk = el('div', { class: 'story-talk' }, [el('div', { class: 'talker' }, Art.mascot({ color: 'coral', size: 80, mood: 'happy' })), el('div', { class: 'bubble', text: ch.title })]);
      const v = battleView(); v.node.hidden = true;
      let phase = 'story', bhp = 0, bmax = 0, atkT = 0, hp = 3 + sk('s_hp'), win = false;
      const q = sequential(run, { max: lines.length, supply: (n) => lines[n - 1], onShow: (it) => { talk.lastChild.textContent = it.d; } });
      const bossStart = () => {
        phase = 'boss'; talk.hidden = true; v.node.hidden = false;
        const m = Art.MON[ch.boss]; v.setEnemy(m.id, { size: 130 });
        bmax = bhp = 6 + Math.min(run.opts.chapter || 0, 7) * 2; v.hpEnemy.set(1); v.hpHero.textContent = hearts(hp, 3 + sk('s_hp'));
        Sound.startBgm('boss'); UI.announce(m.name + 'が あらわれた！');
        run.setSingle(run.nextItem());
      };
      return { stage: el('div', { class: 'story-stage bg-' + ch.bg }, [talk, v.node]),
        start: () => q.next(),
        tick: (dt) => {
          if (phase !== 'boss') return;
          atkT += dt; const T = Math.max(5000, 10000 - (run.opts.chapter || 0) * 500);
          v.atk.set(atkT / T);
          if (atkT >= T) { atkT = 0; hp--; v.hurt(); Sound.play('hurt'); v.hpHero.textContent = hearts(hp, 3 + sk('s_hp')); if (hp <= 0) run.end('lose'); }
        },
        onWord: (t, r) => {
          if (phase === 'story') { if (q.count >= lines.length) { bossStart(); return; } q.next(); return; }
          bhp -= r.perfect ? 2 : 1; v.hit(); Sound.play('hit'); v.hpEnemy.set(bhp / bmax); atkT = Math.max(0, atkT - 1000);
          if (bhp <= 0) { win = true; zukan(ch.boss); const idx = (run.opts.chapter || 0) + 1; P().story = Math.max(P().story, idx); run.end('win'); return; }
          run.setSingle(run.nextItem());
        },
        finish: () => ({ cleared: win, ex: { bossWin: win, hp }, title: win ? `「${ch.title}」クリア！` : 'もういちど ちょうせんしよう', sub: win && (run.opts.chapter || 0) + 1 < STORY.length ? 'つぎの ステージが ひらいた！' : '' }) };
    }, defaults: { keys: [2, 16] } });

  const CPU_NAMES = ['', 'よわい', 'ふつう', 'つよい', 'めちゃつよ'];
  def({ id: 'cpu', name: 'CPU たいせん（つなひき）', cat: 'versus', icon: '🤖', bestKey: (o) => 'cpu' + (o.cpu || 2),
    desc: 'ことばを うって つなを ひっぱろう！ CPUに まけるな。', rules: ['ことばを うつと つなが キミの ほうへ', 'まんなかの はたを はしまで ひいたら かち', '90びょうで おわり'],
    setup: ['genre', 'cpu'], create(run) {
      const lvl = run.opts.cpu || 2;
      const cpuKpm = [0, 50, 90, 140, 210][lvl];
      let rope = 0, cpuAcc = 0, win = null;
      const ropeN = el('div', { class: 'rope' }, [el('div', { class: 'rope-line' }), el('div', { class: 'flag', text: '🚩', 'aria-hidden': 'true' })]);
      const me = el('div', { class: 'tug me' }, Art.mascot({ ...Results.avatarOf(P()), size: 70 }));
      const cpu = el('div', { class: 'tug cpu' }, Art.monster('m_tsuno', 70, { label: true }));
      const q = sequential(run);
      const meter = el('div', { class: 'sr-only', 'aria-live': 'polite' });
      const upd = () => { ropeN.style.setProperty('--x', String(rope)); };
      return { stage: el('div', { class: 'tug-stage' }, [me, ropeN, cpu, meter, el('div', { class: 'cpu-lv', text: 'CPU：' + CPU_NAMES[lvl] })]), timeLimit: 90000,
        start: () => q.next(),
        tick: (dt) => {
          cpuAcc += (cpuKpm / 60000) * dt * (0.8 + Math.random() * 0.4);
          if (cpuAcc >= 7) { rope += cpuAcc * 0.9; cpuAcc = 0; cpu.classList.remove('pull'); void cpu.offsetWidth; cpu.classList.add('pull'); }
          rope = clamp(rope, -100, 100); upd();
          if (rope >= 100) { win = false; run.end('lose'); }
        },
        onWord: (t) => { rope -= t.item.keys * 0.9 + 1; me.classList.remove('pull'); void me.offsetWidth; me.classList.add('pull'); upd(); if (rope <= -100) { win = true; run.end('win'); return; } meter.textContent = rope < 0 ? 'リード' : 'ピンチ'; q.next(); },
        finish: () => { if (win === null) win = rope < 0; return { cleared: win, title: win ? 'つなひき しょうり！' : 'まけちゃった…', score: win ? lvl * 1000 - Math.round(run.t / 100) : 0, scoreLabel: win ? 'スコア' : null, sub: 'CPU：' + CPU_NAMES[lvl] }; } };
    }, defaults: { keys: [2, 16] } });

  /* ミニゲーム: キーもぐらたたき（キーの位置を覚える） */
  def({ id: 'mole', name: 'キーもぐら', cat: 'game', icon: '🐹', bestKey: () => 'mole',
    desc: 'キーボードから かおを だした もぐらの キーを すばやく おそう！', rules: ['45びょうの ミニゲーム', 'ちがう キーは ミス'],
    setup: [], create(run) {
      const keys = 'asdfghjklqwertyuiopzxcvbnm';
      let mole = '', moleT = 0, hits = 0;
      const tip = el('p', { class: 'stage-tip', text: 'キーボードの もぐらを さがしてね' });
      const pop = () => { mole = keys[Math.floor(Math.random() * keys.length)]; moleT = Math.max(900, 2200 - hits * 40); run.kbd.highlight(mole); run.kbd.keys.get(mole).classList.add('mole'); };
      const clearMole = () => { const k = run.kbd.keys.get(mole); if (k) k.classList.remove('mole'); };
      const orig = run.input.bind(run);
      run.input = (ch, source) => {
        if (run.state !== 'run') return;
        if (source === 'touch') run.rec.touch = true;
        const c = ch.toLowerCase();
        if (c === mole) { run.rec.key(mole, c, true, run.t); run.combo++; hits++; Sound.play('pop'); FX.burst(...FX.centerOf(run.kbd.keys.get(mole)), 8); clearMole(); run.hudSet('hit', 'たたいた', hits, { icon: '🐹' }); pop(); }
        else { run.rec.key(mole, c, false, run.t); run.combo = 0; Sound.play('miss'); run.kbd.press(c, false); }
      };
      return { stage: el('div', { class: 'mole-stage' }, [tip]), timeLimit: 45000,
        start: () => { run.kbd.el.hidden = false; run.panel.el.hidden = true; pop(); },
        tick: (dt) => { moleT -= dt; if (moleT <= 0) { clearMole(); pop(); } },
        onWord: () => {}, finish: () => { clearMole(); run.input = orig; return { score: hits, scoreLabel: 'たたいた かず', cleared: hits >= 15 }; } };
    } });

  /* デイリーチャレンジ: 日付で問題が決まる（みんな同じ問題） */
  def({ id: 'daily', name: 'きょうの チャレンジ', cat: 'basic', icon: '📅', bestKey: () => 'daily' + Util.todayKey().replace(/-/g, ''),
    desc: 'きょうだけの 60びょう チャレンジ。クラスの みんなと おなじ もんだいだよ。', rules: ['ひにちで もんだいが きまる', 'なんかいでも ちょうせん できる'],
    setup: [], create(run) {
      const q = sequential(run);
      const score = () => Math.round(run.rec.correct * (run.stats().acc / 100));
      return { stage: el('div', { class: 'time-stage' }, [el('div', { class: 'big-badge', text: Util.todayKey() })]), timeLimit: 60000, start: () => q.next(),
        onWord: () => { run.hudSet('score', 'スコア', score(), { icon: '★' }); q.next(); }, finish: () => ({ score: score(), scoreLabel: 'スコア' }) };
    }, defaults: () => ({ seed: Util.hashStr(Util.todayKey()), adaptive: false, level: 3, genre: 'all' }) });

  /* しりとり タイピング: つづく ことばを えらんで うつ */
  const SMALL = { 'ぁ': 'あ', 'ぃ': 'い', 'ぅ': 'う', 'ぇ': 'え', 'ぉ': 'お', 'ゃ': 'や', 'ゅ': 'ゆ', 'ょ': 'よ', 'っ': 'つ', 'ゎ': 'わ' };
  function lastKana(r) { let i = r.length - 1; while (i > 0 && r[i] === 'ー') i--; const c = r[i]; return SMALL[c] || c; }
  let shiriIndex = null;
  function shiri() {
    if (shiriIndex) return shiriIndex;
    const map = new Map();
    for (const it of Vocab.items) {
      if (it.en || it.r.length < 2 || it.r.length > 6 || !/^[ぁ-ゖー]+$/.test(it.r) || /^[んーゃゅょぁぃぅぇぉっ]/.test(it.r)) continue;
      if (it.g.some(g => ['romaji', 'counter', 'verb', 'adj', 'onoma'].includes(g))) continue;
      const k = it.r[0]; if (!map.has(k)) map.set(k, []); map.get(k).push(it);
    }
    return (shiriIndex = map);
  }
  def({ id: 'shiritori', name: 'しりとり タイピング', cat: 'game', icon: '🔗', bgm: 'adventure', bestKey: () => 'shiritori',
    desc: 'まえの ことばの さいごの もじから はじまる ことばを えらんで うとう！', rules: ['3まいの カードから つながる ことばを うつ', 'つながらない ことば・「ん」で おわる ことばは ハートが へる', '120びょうで どこまで つなげるかな'],
    setup: [], multi: true, create(run) {
      const idx = shiri(); const keys = [...idx.keys()];
      const pick = (a) => a[Math.floor(Math.random() * a.length)];
      let cur = null, hp = 3, chain = 0, best = 0;
      const gLim = Math.max(2, App.grade());
      const fit = (a) => { const f = a.filter(x => x.kg <= gLim && x.kg < 7); return f.length ? f : a; }; // 学年に あった ことばを ゆうせん
      const curBox = el('div', { class: 'shiri-cur', 'aria-live': 'polite' });
      const cards = el('div', { class: 'shiri-cards' });
      const msg = el('p', { class: 'shiri-msg', 'aria-live': 'polite' });
      const upd = () => { run.hudSet('hp', 'ハート', hearts(hp, 3), { icon: '' }); run.hudSet('chain', 'れんさ', chain, { icon: '🔗' }); };
      const setCur = (it) => {
        cur = it; Util.clear(curBox);
        curBox.append(el('span', { class: 'shiri-word', text: it.d }), el('span', { class: 'shiri-need' }, ['つぎは「', el('b', { text: lastKana(it.r) }), '」から']));
      };
      const deal = () => {
        for (const t of run.targets.slice()) run.removeTarget(t);
        Util.clear(cards);
        const need = lastKana(cur.r);
        const good = fit((idx.get(need) || []).filter(x => x.i !== cur.i));
        if (!good.length) { msg.textContent = 'つづく ことばが ないので、あたらしい ことばから！'; setCur(pick(fit(idx.get(pick(keys))))); return deal(); }
        const okNoN = good.filter(x => !x.r.endsWith('ん'));
        const chosen = [pick(okNoN.length ? okNoN : good)];
        const trap = good.filter(x => x.r.endsWith('ん'));
        if (trap.length && Math.random() < 0.35) chosen.push(pick(trap));
        while (chosen.length < 3) { const k = pick(keys); if (k === need) continue; chosen.push(pick(fit(idx.get(k)))); }
        Util.shuffle(chosen);
        for (const it of chosen) {
          const t = run.addTarget(it, { ok: it.r[0] === need, endsN: it.r.endsWith('ん') });
          const node = el('div', { class: 'shiri-card' }, [el('span', { class: 'shiri-first', text: it.r[0] }), run.wordTag(t)]);
          t.view.node = node; cards.appendChild(node);
        }
      };
      upd();
      return { stage: el('div', { class: 'shiri-stage' }, [curBox, cards, msg]), multi: true, timeLimit: 120000,
        start: () => { run.panel.el.hidden = true; setCur(pick(fit(idx.get(pick(keys))))); deal(); },
        onWord: (t) => {
          if (!t.data.ok) { hp--; chain = 0; msg.textContent = `「${lastKana(cur.r)}」から はじまって いないよ…`; Sound.play('hurt'); FX.shake(cards); }
          else if (t.data.endsN) { hp--; chain = 0; msg.textContent = '「ん」で おわっちゃった！ ハートが へったよ'; Sound.play('hurt'); setCur(pick(fit(idx.get(pick(keys))))); }
          else { chain++; best = Math.max(best, chain); msg.textContent = chain % 5 === 0 ? `${chain}れんさ！ すごい！` : 'つながった！'; Sound.play('coin'); setCur(t.item); }
          upd();
          if (hp <= 0) { run.end('lose'); return; }
          deal();
        },
        finish: () => ({ score: best, scoreLabel: 'さいだい れんさ', title: best >= 10 ? 'しりとり めいじん！' : 'しりとり おつかれさま！', cleared: best >= 5, ex: { chain: best } }) };
    } });

  /* 実力テスト: 60秒でだんだん難しくなる。結果から おすすめの むずかしさ を判定 */
  const LEVEL_NAMES = ['', 'たまご', 'ひよこ', 'うさぎ', 'チーター', 'はやぶさ', 'いなずま'];
  const levelOf = (kpm, acc) => kpm >= 200 && acc >= 95 ? 6 : kpm >= 150 ? 5 : kpm >= 110 ? 4 : kpm >= 75 ? 3 : kpm >= 40 ? 2 : 1;
  def({ id: 'check', name: 'じつりょく テスト', cat: 'basic', icon: '📏',
    desc: '60びょうで いまの じつりょくを はかるよ。だんだん むずかしく なる。', rules: ['あせらず いつもどおりに', 'けっかから キミに あった むずかしさを おすすめ'],
    setup: [], create(run) {
      const pools = [1, 2, 3, 4, 5].map(d => Vocab.query({ grade: 6, diff: [d, d], sentence: false }));
      const rnd = Util.seeded(Util.hashStr('check'));
      const q = sequential(run, { supply: (n) => { const pl = pools[Math.min(4, Math.floor((n - 1) / 4))]; return pl[Math.floor(rnd() * pl.length)]; } });
      const meter = bar('check-bar', 'すすみぐあい');
      return { stage: el('div', { class: 'time-stage' }, [el('div', { class: 'big-badge', text: 'じつりょく テスト' }), meter]), timeLimit: 60000,
        start: () => q.next(), tick: () => meter.set(run.t / 60000), onWord: () => q.next(),
        finish: (reason) => {
          const st = run.stats(); const lv = levelOf(st.kpm, st.acc);
          if (reason !== 'time') return { title: 'テストを ちゅうだんしたよ', cleared: false };
          P().placement = { t: Date.now(), kpm: st.kpm, acc: Math.round(st.acc), level: lv };
          return { title: `キミの レベルは「${LEVEL_NAMES[lv]}」！`, cleared: true, score: lv, scoreLabel: 'レベル（1〜6）',
            sub: `KPM ${st.kpm}・せいかくりつ ${st.acc}%。${lv}ねんせい むけの ことばが ちょうど いいよ。`,
            actions: [{ label: `この むずかしさに する（${lv}ねん むけ）`, fn: () => { App.settings.grade = lv; App.saveSettings(); UI.toast('むずかしさを せっていしたよ。「せってい」で いつでも かえられるよ。', 'good'); App.bus.emit('home'); } },
              { label: 'ほかの モードを えらぶ', fn: () => Screens.modeList('basic') }] };
        } };
    } });

  /* ゆびドリル: 苦手なキー・時間のかかる組み合わせから自動でドリルを作る */
  const HOME = { lp: 'a', lr: 's', lm: 'd', li: 'f', ri: 'j', rm: 'k', rr: 'l', rp: ';', th: ' ' };
  function drillPlan(p) {
    const wk = Analysis.weakList(p.stats.keys, 4, 6).filter(w => /^[a-z]$/.test(w.k)).map(w => w.k);
    const keys = wk.length >= 2 ? wk : ['q', 'p', 'z', 'x', 'y'].filter(k => !wk.includes(k)).slice(0, 4 - wk.length).concat(wk);
    const bis = Analysis.slowList(p.stats.bi, 3).map(b => b.k).filter(b => /^[a-z]{2}$/.test(b));
    return { keys: keys.slice(0, 4), bis };
  }
  def({ id: 'drill', name: 'ゆび ドリル', cat: 'basic', icon: '🖐',
    desc: 'キミの にがてな キーだけを あつめた とっくん。キーボードを 見て ゆびの うごきを おぼえよう。', rules: ['① キーだけ → ② くみあわせ → ③ ことば の 3ステップ', 'ゆびの おうち（ホームポジション）に もどるのが コツ'],
    setup: [], create(run) {
      const plan = drillPlan(P());
      const rnd = Math.random, pk = (a) => a[Math.floor(rnd() * a.length)];
      const items = [];
      const mk = (d, step) => ({ i: -2000 - items.length, d, r: d, m: step, g: ['drill'], kg: 0, keys: d.length, diff: 1, grade: 1, en: true });
      for (const k of plan.keys) { const h = HOME[UI.FINGER[k]] || 'f'; const home = h === ' ' ? 'f' : h; items.push(mk(home + k + home, 'ステップ1：キー'), mk(k + k + home + k, 'ステップ1：キー')); }
      const pairs = plan.bis.length ? plan.bis : plan.keys.map(k => k + pk('aiueo'));
      for (const b of pairs) items.push(mk(b + b + ' ' + b, 'ステップ2：くみあわせ'), mk(b + pk('aiueo') + b, 'ステップ2：くみあわせ'));
      const words = Vocab.query({ grade: App.grade(), keys: [3, 10], sentence: false }).filter(it => plan.keys.some(k => Picker.roma(it).includes(k)));
      for (let i = 0; i < 8 && words.length; i++) items.push(words[Math.floor(rnd() * words.length)]);
      const stepBox = el('div', { class: 'lesson-name', 'aria-live': 'polite' });
      const prog = bar('drill-bar', 'すすみぐあい');
      const q = sequential(run, { max: items.length, supply: (n) => items[n - 1], setOpts: { forceRoma: true }, onShow: (it) => { stepBox.textContent = it.en ? it.m : 'ステップ3：ことば'; } });
      return { stage: el('div', { class: 'touch-stage' }, [el('p', { class: 'stage-tip', text: 'ねらう キー：' + plan.keys.map(k => k.toUpperCase()).join(' ') }), stepBox, prog]),
        start: () => { run.kbd.el.hidden = false; q.next(); }, onWord: () => { prog.set(q.count / items.length); q.next(); },
        finish: (r) => ({ title: r === 'done' ? 'ドリル クリア！' : 'また ちょうせんしよう', sub: 'にがての キー：' + plan.keys.map(k => k.toUpperCase()).join('・') }) };
    }, defaults: { adaptive: false } });

  const get = (id) => list.find(m => m.id === id);
  return { list, get, LESSONS, TOUCH, CPU_NAMES, rpgEnter, WEAPONS, SHIELDS, lastKana, shiri, LEVEL_NAMES, levelOf, drillPlan };
})();
