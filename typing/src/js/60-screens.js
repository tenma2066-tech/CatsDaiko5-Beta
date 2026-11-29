/* ==========================================================================
 * Screens — 各画面（メニュー階層は最大2段。戻る操作は左上ボタンと Esc で統一）
 * ========================================================================== */
const Screens = (() => {
  'use strict';
  const { el, clear } = Util;
  const P = () => App.profile;
  const lastOpts = {};
  const CAT = { basic: 'れんしゅう', game: 'ゲーム', versus: 'たいせん' };

  /* ---------------- ホーム ---------------- */
  function home() {
    const p = P();
    Sound.startBgm('home');
    const rec = Analysis.recommend(p);
    const top = rec.menu[0];
    const avatar = el('div', { class: 'home-avatar' }, Art.mascot({ ...Results.avatarOf(p), mood: 'happy', size: 120, label: 'キミの キャラクター' }));
    const prof = el('div', { class: 'home-prof' }, [
      el('div', { class: 'home-title', text: Progress.TITLES[p.title] || '' }),
      el('div', { class: 'home-name', text: (p.nick || 'ぼうけんしゃ') + ' さん' }),
      el('div', { class: 'lv-line' }, [el('b', { text: 'Lv.' + p.level }), UI.progressBar(p.xp, Progress.need(p.level), 'つぎの レベルまで'), el('span', { class: 'stars', text: '★ ' + p.stars, 'aria-label': 'スター ' + p.stars })]),
    ]);
    const quick = UI.button('あそぶ！', { kind: 'primary huge', icon: 'play', iconSize: 30, cls: 'quick-play', onClick: () => startMode(top.mode, top.opts || {}) });
    const quickSub = el('div', { class: 'quick-sub', text: `おすすめ：${top.title}` });
    const tiles = [
      ['れんしゅう', 'keyboard', () => modeList('basic'), 'tile-a'], ['ゲーム', 'star', () => modeList('game'), 'tile-b'],
      ['ストーリー', 'map', () => UI.show(storyMap), 'tile-c'], ['たいせん', 'people', () => UI.show(versus), 'tile-d'],
      ['おへや', 'heart', () => UI.show(room), 'tile-e', Progress.SKILLS.some(s => Progress.canLearn(p, s.id)) ? '!' : ''],
      ['きろく', 'chart', () => UI.show(records), 'tile-f'], ['せってい', 'gear', () => UI.show(settings), 'tile-g'], ['せんせい', 'teacher', () => UI.show(teacher), 'tile-h'],
    ].map(([label, icon, fn, cls, badge]) => UI.button(label, { icon, iconSize: 30, kind: 'tile ' + cls, onClick: fn, badge }));

    const dl = Progress.todayMissions(), wl = Progress.weekMissions();
    const mrow = (state, m) => {
      const done = state.done.includes(m.id) && (state.day === Util.todayKey() || state.week === Util.weekKey());
      const v = (state.day === Util.todayKey() || state.week === Util.weekKey()) ? (state.prog[m.id] || 0) : 0;
      return el('li', { class: done ? 'done' : '' }, [el('span', { class: 'm-check', text: done ? '✓' : '○', 'aria-hidden': 'true' }), el('span', { class: 'm-name', text: m.name }), el('span', { class: 'm-prog', text: done ? 'たっせい' : `${Math.min(v, m.goal)}/${m.goal}` }), el('span', { class: 'm-rew', text: '+' + m.reward + '★' })]);
    };
    const se = Progress.season();
    const evN = p.season['ev_' + se.id] || 0;
    const missions = el('section', { class: 'card missions' }, [
      el('h2', { text: 'きょうの ミッション' }), el('ul', {}, dl.map(m => mrow(p.daily, m))),
      el('h2', { text: 'こんしゅうの ミッション' }), el('ul', {}, wl.map(m => mrow(p.weekly, m))),
      el('p', { class: 'note', text: 'ミッションは あそべる ときだけで だいじょうぶ。まいにち じゃなくても OK！' }),
    ]);
    const hat = Progress.ITEMS.find(i => i.type === 'hat' && i.season === se.id);
    const seasonCard = el('section', { class: 'card season' }, [
      el('h2', { text: '🎉 ' + se.name }),
      el('p', { text: `きせつの ジャンル（${se.genres.map(g => Vocab.genre(g) && Vocab.genre(g).name).filter(Boolean).join('・')}）の ことばを ${Progress.SEASON_GOAL}こ うつと「${hat ? hat.name : ''}」が もらえるよ。` }),
      UI.progressBar(evN, Progress.SEASON_GOAL, 'きせつイベントの しんちょく'),
      evN >= Progress.SEASON_GOAL && hat && !p.items.includes(hat.id) ? UI.button('うけとる', { kind: 'primary', onClick: () => { const h = Progress.claimSeason(p); if (h) { App.save(); UI.toast(`「${h.name}」を もらった！`, 'good'); Sound.play('level'); UI.show(home, {}, { root: true }); } } }) : null,
      UI.button('きせつの ことばで あそぶ', { kind: 'ghost', onClick: () => startMode('time', { genre: se.genres[0], time: 60 }) }),
    ]);
    const recCard = el('section', { class: 'card recommend' }, [
      el('h2', { text: 'キミへの おすすめ' }),
      el('ul', { class: 'rec-list' }, rec.menu.map(r => el('li', {}, UI.button(r.title, { kind: 'rec', onClick: () => startMode(r.mode, r.opts || {}) }), ))),
      rec.menu.length ? el('p', { class: 'note', text: rec.menu[0].why }) : null,
    ]);
    const lessonCard = App.lesson ? el('section', { class: 'card lesson' }, [el('h2', { text: '📚 せんせいからの かだい' }), el('p', { text: `${Modes.get(App.lesson.mode).name}${App.lesson.genre && Vocab.genre(App.lesson.genre) ? '（' + Vocab.genre(App.lesson.genre).name + '）' : ''}` }), UI.button('はじめる', { kind: 'primary', icon: 'play', onClick: () => startMode(App.lesson.mode, { genre: App.lesson.genre, time: App.lesson.time, grade: App.lesson.grade }) })]) : null;
    const petBox = el('button', { type: 'button', class: 'home-pet', 'aria-label': 'ペットを みる' }, Art.pet(p.pet, 70));
    petBox.addEventListener('click', () => UI.show(room, { tab: 'pet' }));
    return el('main', { class: 'home' }, [
      el('header', { class: 'home-head' }, [el('h1', { class: 'logo' }, [el('span', { class: 'logo-a', text: 'キーポン' }), el('span', { class: 'logo-b', text: 'タイピング アイランド' })]), UI.soundToggleExport()]),
      el('section', { class: 'hero-card card' }, [avatar, prof, petBox]),
      lessonCard,
      el('div', { class: 'quick' }, [quick, quickSub]),
      el('nav', { class: 'tiles', 'aria-label': 'メニュー' }, tiles),
      el('div', { class: 'home-cols' }, [recCard, missions, seasonCard]),
      el('footer', { class: 'home-foot' }, [el('p', { text: 'こじんじょうほうは あつめていません。データは この たんまつの なかだけに ほぞんされます。' })]),
    ]);
  }

  /* ---------------- モード一覧 ---------------- */
  function modeList(cat) { UI.show(modeListScreen, { cat }); }
  function modeListScreen({ cat }) {
    const ms = Modes.list.filter(m => m.cat === cat || (cat === 'versus' && m.id === 'cpu'));
    return el('main', { class: 'modes' }, [
      UI.header(CAT[cat] || 'モード'),
      cat === 'basic' ? el('div', { class: 'btn-row' }, [UI.button('ローマ字ひょうを みる', { icon: 'book', onClick: () => UI.show(romajiTable) })]) : null,
      el('div', { class: 'mode-grid' }, ms.map(m => {
        const best = m.bestKey ? bestOf(m) : null;
        const b = el('button', { type: 'button', class: 'mode-card' }, [
          el('span', { class: 'mode-icon', text: m.icon, 'aria-hidden': 'true' }),
          el('span', { class: 'mode-name', text: m.name }), el('span', { class: 'mode-desc', text: m.desc }),
          el('ul', { class: 'mode-rules' }, m.rules.map(r => el('li', { text: r }))),
          best ? el('span', { class: 'mode-best', text: 'ベスト ' + best }) : null,
        ]);
        b.addEventListener('click', () => { Sound.play('select'); if (m.id === 'story') UI.show(storyMap); else if (m.setup.length) UI.show(setup, { id: m.id }); else startMode(m.id, {}); });
        return b;
      })),
    ]);
  }
  function bestOf(m) {
    const p = P(); const keys = Object.keys(p.best).filter(k => k.startsWith(m.bestKey(lastOpts[m.id] || { time: 60, grade: 1 }).replace(/[0-9]+$/, '')));
    if (!keys.length) return null;
    const v = Math.max(...keys.map(k => p.best[k].score));
    return m.id === 'speed' ? (-v).toFixed(1) + 'びょう' : String(Math.round(v * 10) / 10);
  }

  /* ---------------- 開始前の設定（1画面のみ） ---------------- */
  function setup({ id }) {
    const m = Modes.get(id);
    const o = Object.assign({ genre: 'auto', time: 60, grade: App.grade(), cpu: 2, lesson: 'l1', boss: 'm_pochi' }, lastOpts[id] || {});
    const fields = [];
    if (m.setup.includes('genre')) {
      const gs = [['auto', 'おまかせ', '✨'], ['all', 'ぜんぶ', '🌈']].concat(Vocab.genres.filter(g => !['romaji', 'story'].includes(g.id)).map(g => [g.id, g.name, g.icon]));
      fields.push(UI.chips('ジャンル', gs, o.genre, v => { o.genre = v; }, { cls: 'genre-chips' }));
    }
    if (m.setup.includes('grade')) fields.push(UI.chips('がくねん', [1, 2, 3, 4, 5, 6].map(g => [g, g + 'ねん']), o.grade, v => { o.grade = v; }));
    if (m.setup.includes('time')) fields.push(UI.chips('じかん', [[30, '30びょう'], [60, '1ぷん'], [90, '1ぷん30びょう'], [120, '2ふん'], [180, '3ぷん']], o.time, v => { o.time = v; }));
    if (m.setup.includes('cpu')) fields.push(UI.chips('CPUの つよさ', [1, 2, 3, 4].map(l => [l, Modes.CPU_NAMES[l]]), o.cpu, v => { o.cpu = v; }));
    if (m.setup.includes('lesson')) fields.push(UI.chips('レッスン', Modes.LESSONS.map(l => [l.id, (P().season['lesson_' + l.id] ? '✓ ' : '') + l.name]), o.lesson, v => { o.lesson = v; }));
    if (m.setup.includes('touch')) { if (!o.lesson.startsWith('t')) o.lesson = 't1'; fields.push(UI.chips('レッスン', Modes.TOUCH.map(l => [l.id, l.name]), o.lesson, v => { o.lesson = v; })); }
    if (m.setup.includes('boss')) {
      const avail = Art.MONSTERS.filter(x => x.boss).filter((b, i) => i === 0 || P().zukan[b.id] || P().story >= i);
      fields.push(UI.chips('ボス', avail.map(b => [b.id, b.name]), avail.some(b => b.id === o.boss) ? o.boss : avail[0].id, v => { o.boss = v; }));
      if (!avail.some(b => b.id === o.boss)) o.boss = avail[0].id;
    }
    return el('main', { class: 'setup' }, [
      UI.header(m.name),
      el('section', { class: 'card setup-card' }, [el('p', { class: 'mode-desc', text: m.desc }), el('ul', { class: 'mode-rules' }, m.rules.map(r => el('li', { text: r }))), ...fields,
        UI.button('スタート！', { kind: 'primary huge', icon: 'play', onClick: () => startMode(id, o), cls: 'start-btn' })]),
    ]);
  }

  /** モード開始 */
  function startMode(id, opts = {}, uiOpts = {}) {
    const m = Modes.get(id);
    if (!m) { Errors.friendly(new Error('unknown mode ' + id), 'startMode'); return; }
    if (id === 'story' && opts.chapter === undefined) { UI.show(storyMap); return; }
    const d = typeof m.defaults === 'function' ? m.defaults() : (m.defaults || {});
    const o = Object.assign({ ghost: true }, d, opts);
    if (o.genre === 'auto') delete o.genre;
    lastOpts[id] = Object.assign({}, opts);
    if (m.pool) o.pool = m.pool(o);
    UI.show((params, scope) => {
      const run = new Play.Runner(m, o, scope);
      scope.timeout(() => run.start(), 60);
      return run.root;
    }, { onBack: () => {} }, uiOpts);
  }

  /* ---------------- ローマ字ひょう ---------------- */
  const ROWS50 = [['あ行', 'あいうえお', 'l1'], ['か行', 'かきくけこ', 'l2'], ['さ行', 'さしすせそ', 'l3'], ['た行', 'たちつてと', 'l4'], ['な行', 'なにぬねの', 'l5'], ['は行', 'はひふへほ', 'l6'],
    ['ま行', 'まみむめも', 'l7'], ['や行', 'やゆよ', 'l8'], ['ら行', 'らりるれろ', 'l8'], ['わ行', 'わをん', 'l9'], ['が行', 'がぎぐげご', 'l10'], ['ざ行', 'ざじずぜぞ', 'l10'], ['だ行', 'だぢづでど', 'l10'],
    ['ば行', 'ばびぶべぼ', 'l10'], ['ぱ行', 'ぱぴぷぺぽ', 'l10'], ['きゃ行', 'きゃ きゅ きょ', 'l11'], ['しゃ行', 'しゃ しゅ しょ', 'l11'], ['ちゃ行', 'ちゃ ちゅ ちょ', 'l11'], ['にゃ行', 'にゃ にゅ にょ', 'l11'],
    ['ひゃ行', 'ひゃ ひゅ ひょ', 'l11'], ['りゃ行', 'りゃ りゅ りょ', 'l11'], ['じゃ行', 'じゃ じゅ じょ', 'l11'], ['ちいさい字', 'ぁ ぃ ぅ ぇ ぉ っ', 'l12'], ['がいらいご', 'ふぁ てぃ でぃ うぃ ゔぁ', 'l13']];
  function romajiTable() {
    const units = (str) => str.includes(' ') ? str.split(' ') : [...str];
    return el('main', { class: 'romaji-table' }, [UI.header('ローマ字ひょう'),
      el('p', { class: 'note', text: 'つよい もじ（上）が がめんに でる うちかた。ほかの うちかたでも せいかいに なるよ。ぎょうを おすと れんしゅう できる。' }),
      el('div', { class: 'rt-grid' }, ROWS50.map(([name, str, lesson]) => {
        const b = el('button', { type: 'button', class: 'rt-row', 'aria-label': name + 'を れんしゅう' }, [el('span', { class: 'rt-name', text: name }),
          el('span', { class: 'rt-cells' }, units(str).map(k => { const o = Romaji.DOUBLE[k] || Romaji.SINGLE[k] || []; const main = Romaji.romanize(k, App.settings.style);
            return el('span', { class: 'rt-cell' }, [el('b', { text: k }), el('code', { text: main }), el('small', { text: o.filter(x => x !== main).slice(0, 3).join(' ') })]); }))]);
        b.addEventListener('click', () => startMode('intro', { lesson }));
        return b;
      })),
      el('section', { class: 'card' }, [el('h2', { text: 'おぼえておくと べんり' }), el('ul', {}, [
        el('li', { text: '「ん」は nn と うつ。つぎが か・さ・た などの ときは n 1かいでも OK。' }),
        el('li', { text: '「っ」は つぎの もじの さいしょを 2かい（きって → kitte）。xtu や ltu でも うてる。' }),
        el('li', { text: '「ー」は - キー（0の みぎ）。' }),
        el('li', { text: 'ちいさい「ゃ」だけを うつ ときは xya や lya。' }),
      ])]),
    ]);
  }

  /* ---------------- ストーリーマップ ---------------- */
  function storyMap() {
    const p = P();
    const W = 1000, H = 540;
    const pts = [[70, 460], [190, 380], [320, 450], [450, 360], [580, 430], [700, 330], [830, 400], [930, 290], [850, 180], [700, 120], [530, 170], [360, 100]];
    const svg = Util.svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'map-svg', role: 'img', 'aria-label': 'ワールドマップ' });
    svg.appendChild(Util.svg('path', { d: 'M' + pts.map(q => q.join(' ')).join(' L'), stroke: '#fff', 'stroke-width': 10, fill: 'none', 'stroke-dasharray': '4 18', 'stroke-linecap': 'round', opacity: 0.9 }));
    const list = el('ol', { class: 'map-list' });
    STORY.forEach((ch, i) => {
      const open = i <= p.story, done = i < p.story;
      const g = Util.svg('g', { class: 'map-node' + (open ? ' open' : ' locked') + (done ? ' done' : '') });
      g.appendChild(Util.svg('circle', { cx: pts[i][0], cy: pts[i][1], r: 34 }));
      g.appendChild(Util.svg('text', { x: pts[i][0], y: pts[i][1] + 9, 'text-anchor': 'middle', 'font-size': 26, 'font-weight': 700, text: done ? '★' : open ? String(i + 1) : '🔒' }));
      svg.appendChild(g);
      const b = UI.button(`${i + 1}. ${ch.title}${done ? ' ✓' : ''}`, { kind: open ? 'map-btn' : 'map-btn locked', disabled: !open, onClick: () => startMode('story', { chapter: i, grade: ch.grade, genre: 'story' }) });
      list.appendChild(el('li', {}, b));
    });
    return el('main', { class: 'storymap' }, [UI.header('ストーリー'), el('div', { class: 'map-wrap card' }, [svg]), list,
      el('p', { class: 'note', text: p.story >= STORY.length ? 'ぜんぶ クリア！ なんどでも あそべるよ。' : p.story >= 8 ? 'だい2ぶ「とおくの しまじま」へ しゅっぱつ！' : 'つぎの ステージを えらんでね。' })]);
  }

  /* ---------------- たいせん ---------------- */
  function versus() {
    const t = App.teacher;
    return el('main', { class: 'versus' }, [UI.header('たいせん'),
      el('div', { class: 'mode-grid' }, [
        cardBtn('🤖', 'CPU たいせん', 'コンピューターと つなひき。いつでも ひとりで あそべるよ。', () => UI.show(setup, { id: 'cpu' })),
        cardBtn('🏁', 'CPU レース', 'CPUの くるまと レース。', () => UI.show(setup, { id: 'race' })),
        cardBtn('🌐', 'オンライン たいせん', t.online ? 'しょうたいコードで ともだちと あそぶ（しらない人とは つながらない）' : 'せんせいの せっていで いまは つかえないよ', () => { if (t.online) Online.lobby(); else UI.toast('オンラインは せんせいの せっていで オフに なっています。', 'warn'); }, !t.online),
      ])]);
  }
  function cardBtn(icon, name, desc, fn, disabled) {
    const b = el('button', { type: 'button', class: 'mode-card' + (disabled ? ' off' : ''), 'aria-disabled': disabled ? 'true' : undefined }, [el('span', { class: 'mode-icon', text: icon, 'aria-hidden': 'true' }), el('span', { class: 'mode-name', text: name }), el('span', { class: 'mode-desc', text: desc })]);
    b.addEventListener('click', () => { Sound.play('select'); fn(); });
    return b;
  }

  /* ---------------- おへや（アバター/おみせ/ペット/スキル/しょうごう/じっせき/ずかん） ---------------- */
  function room(params, scope) {
    const tabs = [['avatar', 'アバター'], ['shop', 'おみせ'], ['pet', 'ペット'], ['skill', 'スキル'], ['title', 'しょうごう'], ['ach', 'じっせき'], ['zukan', 'ずかん']];
    let tab = params.tab || 'avatar';
    const body = el('div', { class: 'room-body' });
    const bar = el('div', { class: 'tabs', role: 'tablist', 'aria-label': 'おへやの メニュー' });
    const btns = tabs.map(([id, label]) => {
      const b = el('button', { type: 'button', role: 'tab', class: 'tab', 'aria-selected': String(id === tab), id: 'tab-' + id, 'aria-controls': 'room-panel', text: label });
      b.addEventListener('click', () => { tab = id; params.tab = id; render(); });
      return b;
    });
    bar.addEventListener('keydown', (e) => {
      const i = btns.indexOf(document.activeElement); if (i < 0) return;
      const j = e.key === 'ArrowRight' ? (i + 1) % btns.length : e.key === 'ArrowLeft' ? (i - 1 + btns.length) % btns.length : -1;
      if (j >= 0) { e.preventDefault(); btns[j].click(); btns[j].focus(); }
    });
    btns.forEach(b => bar.appendChild(b));
    const panel = el('section', { class: 'card room-panel', id: 'room-panel', role: 'tabpanel' }, body);
    function render() {
      btns.forEach((b, i) => { b.setAttribute('aria-selected', String(tabs[i][0] === tab)); b.tabIndex = tabs[i][0] === tab ? 0 : -1; });
      panel.setAttribute('aria-labelledby', 'tab-' + tab);
      clear(body).appendChild(({ avatar: roomAvatar, shop: roomShop, pet: roomPet, skill: roomSkill, title: roomTitle, ach: roomAch, zukan: roomZukan })[tab](render));
    }
    render();
    return el('main', { class: 'room' }, [UI.header('おへや'), el('div', { class: 'stars big', text: '★ ' + P().stars + ' スター' }), bar, panel]);
  }
  function itemGrid(items, onPick, isOn) {
    return el('div', { class: 'item-grid' }, items.map(it => {
      const b = el('button', { type: 'button', class: 'item' + (isOn(it) ? ' on' : ''), 'aria-pressed': String(isOn(it)) }, [previewOf(it), el('span', { text: it.name })]);
      b.addEventListener('click', () => onPick(it));
      return b;
    }));
  }
  function previewOf(it) {
    const a = Results.avatarOf(P());
    if (it.type === 'hat') return Art.mascot({ ...a, hat: it.id.slice(4), size: 60 });
    if (it.type === 'acc') return Art.mascot({ ...a, acc: it.id.slice(4), size: 60 });
    if (it.type === 'color') return Art.mascot({ ...a, color: it.id.slice(6), size: 60 });
    const sw = el('span', { class: 'theme-sw t-' + it.id.slice(6), 'aria-hidden': 'true' }); return sw;
  }
  function roomAvatar(render) {
    const p = P(); const own = Progress.ITEMS.filter(i => p.items.includes(i.id));
    const pick = (it) => { Progress.equip(p, it.id); App.save(); if (it.type === 'theme') App.applyTheme(); Sound.play('select'); render(); };
    const on = (it) => it.type === 'theme' ? p.theme === it.id : it.type === 'hat' ? p.avatar.hat === it.id.slice(4) : it.type === 'acc' ? p.avatar.acc === it.id.slice(4) : p.avatar.color === it.id.slice(6);
    const nickChoices = ['ぼうけんしゃ', 'ゆうしゃ', 'はかせ', 'まほうつかい', 'たんけんか', 'キーマスター', 'ほしのこ', 'もりのこ'];
    return el('div', {}, [
      el('div', { class: 'avatar-preview' }, Art.mascot({ ...Results.avatarOf(p), mood: 'happy', size: 150 })),
      UI.chips('よびな（なまえは いれないでね）', nickChoices.map(n => [n, n]), p.nick || 'ぼうけんしゃ', v => { p.nick = v; App.save(); }),
      ...['color', 'hat', 'acc', 'theme'].map(type => el('div', {}, [el('h3', { text: { color: 'いろ', hat: 'ぼうし', acc: 'アクセサリー', theme: 'はいけい' }[type] }), itemGrid(own.filter(i => i.type === type), pick, on)])),
    ]);
  }
  function roomShop(render) {
    const p = P(); const se = Progress.season();
    const items = Progress.ITEMS.filter(i => i.price !== undefined && i.price > 0 && !p.items.includes(i.id));
    const locked = Progress.ITEMS.filter(i => i.unlock && !p.items.includes(i.id));
    return el('div', {}, [
      el('p', { class: 'note', text: 'スターは あそぶと たまるよ。ねだんは いつも おなじ。くじは ありません。' }),
      el('div', { class: 'item-grid' }, items.map(it => {
        const b = el('button', { type: 'button', class: 'item' + (p.stars < it.price ? ' cant' : '') }, [previewOf(it), el('span', { text: it.name }), el('b', { text: it.price + '★' }), it.season && it.season !== se.id ? el('small', { text: 'まえの きせつの アイテム' }) : null]);
        b.addEventListener('click', async () => {
          if (!(await UI.confirm('かいますか？', `「${it.name}」を ${it.price}スターで かいます。`, 'かう'))) return;
          const r = Progress.buy(p, it.id); UI.toast(r.msg, r.ok ? 'good' : 'warn'); if (r.ok) { Sound.play('coin'); App.save(); render(); }
        });
        return b;
      })),
      items.length ? null : el('p', { text: 'ぜんぶ かったよ！ すごい！' }),
      el('h3', { text: 'がんばると もらえる アイテム' }),
      el('ul', { class: 'unlock-list' }, locked.map(it => el('li', { text: `${it.name}：${unlockText(it.unlock)}` }))),
    ]);
  }
  function unlockText(u) { const [k, v] = u.split(':'); return k === 'lv' ? `レベル ${v}` : k === 'story' ? `ストーリー ${v}しょう クリア` : `じっせき「${(Progress.ACHMAP[v] || {}).name}」`; }
  function roomPet(render) {
    const p = P(); const st = p.pet.stage; const nextN = Progress.PET_STAGES[st + 1];
    return el('div', { class: 'pet-room' }, [
      el('div', { class: 'pet-big' }, Art.pet({ ...p.pet, happy: true }, 180)),
      el('h3', { text: Progress.PET_NAMES[p.pet.kind] || 'ペット' }),
      nextN ? el('div', {}, [el('p', { text: st === 0 ? 'あそぶと たまごが あたたまるよ' : 'つぎの せいちょうまで' }), UI.progressBar(p.pet.xp - Progress.PET_STAGES[st], nextN - Progress.PET_STAGES[st], 'ペットの せいちょう')]) : el('p', { text: 'さいこうの すがたに なったよ！' }),
      el('p', { class: 'note', text: 'ペットは キミの あそびかたで すがたが かわるよ（はやさ・ていねいさ・コツコツ）。おなかが すいて よわる ことは ないので あんしんしてね。' }),
      UI.button('おやつを あげる（5★）', { kind: 'primary', icon: 'heart', onClick: () => { const r = Progress.feedPet(p); UI.toast(r.msg, r.ok ? 'good' : 'warn'); if (r.ok) { Sound.play('coin'); App.save(); render(); } } }),
    ]);
  }
  function roomSkill(render) {
    const p = P();
    return el('div', {}, [el('p', { text: `スキルポイント：${p.skillPts}（レベルアップで ふえる）` }), el('p', { class: 'note', text: 'スキルは ゲームモードを すこし あそびやすく するよ。れんしゅうモードの きろくには えいきょう しません。' }),
      el('div', { class: 'skill-tree' }, Progress.SKILLS.map(s => {
        const lv = Progress.skill(p, s.id), can = Progress.canLearn(p, s.id);
        const b = el('button', { type: 'button', class: 'skill' + (lv ? ' has' : '') + (can ? ' can' : ''), disabled: !can }, [el('b', { text: s.name }), el('span', { text: s.desc }), el('span', { class: 'sk-lv', text: `Lv ${lv}/${s.max}` }), s.req ? el('small', { text: 'ひつよう：' + Progress.SKILLMAP[s.req].name }) : null]);
        b.addEventListener('click', () => { if (Progress.learn(p, s.id)) { Sound.play('level'); App.save(); render(); } });
        return b;
      }))]);
  }
  function roomTitle(render) {
    const p = P();
    return el('div', {}, [UI.chips('つける しょうごう', p.titles.map(t => [t, Progress.TITLES[t] || t]), p.title, v => { p.title = v; App.save(); }),
      el('p', { class: 'note', text: `あつめた しょうごう：${p.titles.length} / ${Object.keys(Progress.TITLES).length}` })]);
  }
  function roomAch() {
    const p = P();
    const got = Progress.ACH.filter(a => p.ach[a.id]).length;
    return el('div', {}, [el('p', { text: `じっせき ${got} / ${Progress.ACH.length}` }), el('ul', { class: 'ach-list' }, Progress.ACH.map(a => {
      const has = !!p.ach[a.id];
      return el('li', { class: has ? 'has' : '' }, [el('span', { class: 'ach-ic', text: has ? '🏅' : a.hidden ? '❔' : '○', 'aria-hidden': 'true' }), el('b', { text: has || !a.hidden ? a.name : '？？？（かくし じっせき）' }), el('span', { text: has || !a.hidden ? a.desc : 'なにかを すると みつかるかも' })]);
    }))]);
  }
  function roomZukan() {
    const p = P(); const n = Art.MONSTERS.filter(m => p.zukan[m.id]).length;
    return el('div', {}, [el('p', { text: `ずかん ${n} / ${Art.MONSTERS.length}` }), el('div', { class: 'zukan' }, Art.MONSTERS.map(m => {
      const has = !!p.zukan[m.id];
      return el('div', { class: 'zk' + (has ? ' has' : '') }, [Art.monster(m.id, 80, { silhouette: !has, label: has }), el('b', { text: has ? m.name : '？？？' }), el('small', { text: has ? `${m.desc}（${p.zukan[m.id]}かい）` : (m.boss ? 'ボス' : 'まだ であっていない') })]);
    }))]);
  }

  /* ---------------- きろく（成長記録） ---------------- */
  function lineChart(data, fields, h = 180) {
    const W = 640, pad = 34;
    const s = Util.svg('svg', { viewBox: `0 0 ${W} ${h}`, class: 'chart', role: 'img', 'aria-label': 'せいちょうの グラフ' });
    if (data.length < 2) { s.appendChild(Util.svg('text', { x: W / 2, y: h / 2, 'text-anchor': 'middle', text: 'あそぶと グラフが できるよ', 'font-size': 18 })); return s; }
    for (const f of fields) {
      const vals = data.map(d => d[f.key]); const max = Math.max(f.max || 0, ...vals) || 1; const min = f.min ?? 0;
      const pts = vals.map((v, i) => [pad + i * (W - pad * 2) / (vals.length - 1), h - pad - (v - min) / (max - min || 1) * (h - pad * 2)]);
      s.appendChild(Util.svg('path', { d: 'M' + pts.map(q => q.map(n => n.toFixed(1)).join(' ')).join(' L'), stroke: f.color, 'stroke-width': 3, fill: 'none', 'stroke-dasharray': f.dash || '', 'stroke-linejoin': 'round' }));
      pts.forEach(([x, y]) => s.appendChild(Util.svg('circle', { cx: x, cy: y, r: 3.5, fill: f.color })));
      s.appendChild(Util.svg('text', { x: pad + (fields.indexOf(f)) * 160, y: 18, 'font-size': 14, fill: f.color, text: `${f.dash ? '┅' : '━'} ${f.label}（さいだい ${Math.round(max)}）` }));
    }
    return s;
  }
  function records() {
    const p = P(); const h = p.history.slice(-30);
    const rec = Analysis.recommend(p);
    const first = p.history.slice(0, 5), last = p.history.slice(-5);
    const avg = (a, k) => a.length ? Math.round(a.reduce((x, s) => x + s[k], 0) / a.length) : 0;
    const growth = p.history.length >= 10 ? `さいしょの 5かいと くらべて KPM が ${avg(first, 'kpm')} → ${avg(last, 'kpm')}、せいかくりつが ${avg(first, 'acc')}% → ${avg(last, 'acc')}% に なったよ。` : 'あそぶほど せいちょうの きろくが たまるよ。';
    // 苦手キーのヒートマップ
    const kb = new UI.Keyboard(null);
    for (const [k, node] of kb.keys) { const e = p.stats.keys[k]; if (!e || e[0] + e[1] < 5) continue; const r = Analysis.missRate(e); node.style.setProperty('--heat', String(Math.min(1, r * 4))); node.classList.add('heat'); node.title = `${k.toUpperCase()}：ミス ${Math.round(r * 100)}%`; }
    kb.hands.style.display = 'none';
    const tbl = (rows, cols) => el('table', { class: 'tbl' }, [el('thead', {}, el('tr', {}, cols.map(c => el('th', { text: c })))), el('tbody', {}, rows.map(r => el('tr', {}, r.map(c => el('td', { text: String(c) })))))]);
    const genreRows = Object.keys(p.stats.genre).map(g => { const e = p.stats.genre[g]; return [Vocab.genre(g) ? Vocab.genre(g).name : g, e[0] + e[1], Math.round(e[0] / Math.max(1, e[0] + e[1]) * 100) + '%']; }).sort((a, b) => b[1] - a[1]).slice(0, 10);
    const diffRows = Object.keys(p.stats.diff).sort().map(d => { const e = p.stats.diff[d]; return ['★'.repeat(+d), Math.round(e[0] / Math.max(1, e[0] + e[1]) * 100) + '%', e[0] ? Math.round(e[0] / (e[2] / 60000)) : 0]; });
    const wr = Analysis.weekly(p.history);
    const diff = (a, b, unit = '') => b ? (a - b >= 0 ? `（せんしゅう ${b}${unit} → +${Math.round((a - b) * 10) / 10}）` : `（せんしゅう ${b}${unit}）`) : '';
    const report = el('section', { class: 'card week-report' }, [el('h2', { text: '📅 こんしゅうの レポート' }),
      el('div', { class: 'stats-grid' }, [stat('あそんだ 日', wr.cur.days + '日'), stat('れんしゅう', wr.cur.min + 'ふん'), stat('うった キー', wr.cur.keys)]),
      wr.cur.n ? el('p', { text: `へいきん KPM ${wr.cur.kpm}${diff(wr.cur.kpm, wr.prev.kpm)}、せいかくりつ ${wr.cur.acc}%${diff(wr.cur.acc, wr.prev.acc, '%')}` }) : null,
      el('ul', { class: 'week-notes' }, wr.notes.map(n => el('li', { text: n }))),
      p.placement && p.placement.t ? el('p', { class: 'note', text: `じつりょく テスト：レベル「${Modes.LEVEL_NAMES[p.placement.level]}」（${new Date(p.placement.t).toLocaleDateString('ja-JP')}）` }) : UI.button('じつりょく テストを うける', { kind: 'ghost', onClick: () => startMode('check', {}) })]);
    return el('main', { class: 'records' }, [UI.header('きろく'), report,
      el('section', { class: 'card' }, [el('h2', { text: 'これまでの がんばり' }), el('div', { class: 'stats-grid' }, [
        stat('あそんだ かいすう', p.totals.plays), stat('あそんだ 日', p.totals.days + '日'), stat('うった キー', p.totals.keys), stat('うった ことば', p.totals.words), stat('れんしゅう じかん', Math.round(p.totals.ms / 60000) + 'ふん'), stat('ボス げきは', p.totals.bossWins)]),
        el('p', { class: 'growth', text: growth })]),
      el('section', { class: 'card' }, [el('h2', { text: 'さいきんの せいちょう（KPM と せいかくりつ）' }), lineChart(h, [{ key: 'kpm', label: 'KPM', color: '#FF7A59' }, { key: 'acc', label: 'せいかくりつ', color: '#2F9C82', dash: '6 4', min: 50, max: 100 }])]),
      el('section', { class: 'card' }, [el('h2', { text: 'にがてな キー（あかいほど まちがえやすい）' }), kb.el,
        el('p', { text: 'にがてな キー：' + (rec.weakKeys.map(w => `${w.k.toUpperCase()}（${Math.round(w.rate * 100)}%）`).join('、') || 'まだ わからないよ') }),
        el('p', { text: 'にがてな もじ：' + (rec.weakKana.map(w => w.k).join('、') || 'まだ わからないよ') }),
        rec.slowBi && rec.slowBi.length ? el('p', { text: 'じかんが かかる キーの くみあわせ：' + rec.slowBi.map(b => b.k.toUpperCase().split('').join('→')).join('、') }) : null,
        Object.keys(p.stats.conf || {}).length ? el('p', { text: 'よくある まちがい：' + Object.entries(p.stats.conf).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([k]) => k.toUpperCase().replace('>', 'を ') + 'と うった').join('、') }) : null,
        UI.button('にがて こくふくを する', { kind: 'primary', onClick: () => startMode('weak', {}) })]),
      el('section', { class: 'card' }, [el('h2', { text: 'ジャンルべつ' }), genreRows.length ? tbl(genreRows, ['ジャンル', 'キー', 'せいかくりつ']) : el('p', { text: 'まだ データが ないよ' })]),
      el('section', { class: 'card' }, [el('h2', { text: 'むずかしさべつ' }), diffRows.length ? tbl(diffRows, ['むずかしさ', 'せいかくりつ', 'KPM']) : el('p', { text: 'まだ データが ないよ' })]),
    ]);
  }
  function stat(label, v) { return el('div', { class: 'stat' }, [el('span', { class: 'stat-l', text: label }), el('b', { class: 'stat-v', text: String(v) })]); }

  /* ---------------- せってい ---------------- */
  function settings(params, scope) {
    const s = App.settings, save = () => App.saveSettings();
    const status = Store.status;
    const vs = Vocab.stats();
    const fileIn = el('input', { type: 'file', class: 'sr-only', id: 'import-file' });
    fileIn.setAttribute('accept', 'application/json,.json');
    fileIn.addEventListener('change', async () => {
      const f = fileIn.files && fileIn.files[0]; if (!f) return;
      if (f.size > 3_000_000) { UI.toast('ファイルが 大きすぎます。', 'warn'); return; }
      const text = await f.text();
      const r = Store.importJSON(text);
      if (r.error) { UI.toast(r.error, 'warn', 4000); return; }
      if (!(await UI.confirm('よみこみますか？', 'いまの データは バックアップの データに おきかわります。', 'よみこむ'))) return;
      App.profile = r.profile; App.settings = r.settings; App.save(true); App.saveSettings(); App.applyTheme();
      UI.toast('よみこみ ました！', 'good'); UI.show(home, {}, { root: true });
    });
    const sec = (title, kids) => el('section', { class: 'card set-sec' }, [el('h2', { text: title }), ...kids]);
    return el('main', { class: 'settings' }, [UI.header('せってい'),
      sec('にゅうりょく', [
        UI.chips('ローマ字の ひょうじ', [['hepburn', 'ヘボンしき（shi, chi, tsu）'], ['kunrei', 'くんれいしき（si, ti, tu）']], s.style, v => { s.style = v; save(); }),
        el('p', { class: 'note', text: 'どちらの ひょうじでも、ほかの うちかたで うって OK です。' }),
        UI.toggle('かな にゅうりょく（フリック・かなキー）', s.kanaInput, v => { s.kanaInput = v; save(); }, 'スマホの フリック入力などで ひらがなを うつ'),
        UI.chips('がめんの キーボード', [['auto', 'じどう'], ['on', 'つかう'], ['off', 'つかわない']], s.vkbd, v => { s.vkbd = v; save(); }),
      ]),
      sec('みため', [
        UI.slider('もじの 大きさ', 0.8, 1.6, 0.1, s.fontScale, v => { s.fontScale = v; save(); }, v => Math.round(v * 100) + '%'),
        UI.toggle('ローマ字を ひょうじ', s.showRomaji, v => { s.showRomaji = v; save(); }),
        UI.toggle('よみがなを ひょうじ', s.showKana, v => { s.showKana = v; save(); }),
        UI.chips('かん字の ふりがな', [['auto', 'じどう'], ['always', 'いつも'], ['off', 'なし']], s.furigana, v => { s.furigana = v; save(); }),
        UI.toggle('キーボード ガイド', s.keyboard, v => { s.keyboard = v; save(); }),
        UI.toggle('ゆび ガイド', s.fingers, v => { s.fingers = v; save(); }),
        UI.toggle('はっきり みやすい いろ（ハイコントラスト）', s.contrast, v => { s.contrast = v; save(); }),
        UI.toggle('いろの みわけを しやすく', s.cvd, v => { s.cvd = v; save(); }, '赤と緑を つかわない はいしょく'),
        UI.chips('うごき', [['auto', 'じどう'], ['reduce', 'へらす'], ['full', 'ふつう']], s.motion, v => { s.motion = v; save(); }),
        UI.chips('がしつ', [['auto', 'じどう'], ['high', 'きれい'], ['low', 'かるい（ひくい スペック むけ）']], s.quality, v => { s.quality = v; save(); }),
      ]),
      sec('おと', [
        UI.toggle('おとを けす', s.mute, v => { s.mute = v; save(); }),
        UI.slider('こうかおん', 0, 1, 0.1, s.sfx, v => { s.sfx = v; save(); Sound.play('select'); }, v => Math.round(v * 100) + '%'),
        UI.slider('BGM', 0, 1, 0.1, s.bgm, v => { s.bgm = v; save(); Sound.stopBgm(); Sound.startBgm('home'); }, v => Math.round(v * 100) + '%'),
      ]),
      sec('あそびかた', [
        UI.chips('がくねん', [[0, 'じどう'], [1, '1ねん'], [2, '2ねん'], [3, '3ねん'], [4, '4ねん'], [5, '5ねん'], [6, '6ねん']], s.grade, v => { s.grade = v; save(); }),
        UI.chips('きゅうけいの おしらせ', [[0, 'なし'], [10, '10ぷん'], [15, '15ふん'], [20, '20ぷん'], [30, '30ぷん']], s.breakMin, v => { s.breakMin = v; save(); }),
        UI.button('チュートリアルを もういちど', { kind: 'ghost', onClick: () => tutorial(true) }),
      ]),
      sec('データ', [
        el('p', { text: status.persistent && Store.lsOk ? 'データは この たんまつの ブラウザに ほぞん されています。' : '⚠ いまは データを ほぞん できない かんきょうです（プライベートモードなど）。とじると きえます。' }),
        el('p', { class: 'note', text: 'ブラウザの データを けすと、きろくも きえます。だいじな ときは バックアップを とってね。' }),
        el('div', { class: 'btn-row' }, [
          UI.button('バックアップを ほぞん（JSON）', { icon: 'bag', onClick: () => download('keypon-backup.json', Store.exportJSON(App.profile, App.settings), 'application/json') }),
          UI.button('バックアップを よみこむ', { icon: 'refresh', onClick: () => fileIn.click() }), fileIn,
          UI.button('きろくを CSVで ほぞん', { icon: 'chart', onClick: () => exportCSV() }),
          UI.button('データを ぜんぶ けす', { kind: 'danger', icon: 'cross', onClick: async () => {
            if (!(await UI.confirm('ほんとうに けしますか？', 'レベル・アイテム・きろくが ぜんぶ きえます。もとに もどせません。', 'けす'))) return;
            await Store.resetAll(); App.profile = Store.DEFAULT_PROFILE(); App.settings = Store.DEFAULT_SETTINGS(); App.save(true); App.saveSettings(); App.applyTheme(); UI.show(home, {}, { root: true });
          } }),
        ]),
      ]),
      sec('このゲームについて', [
        el('p', { text: `しゅうろく されている もんだい：${vs.total}こ（${vs.perGenre.length}ジャンル）` }),
        el('details', {}, [el('summary', { text: 'ジャンルべつの かず' }), el('ul', { class: 'cols' }, vs.perGenre.map(g => el('li', { text: `${g.name}：${g.count}` })))]),
        el('details', {}, [el('summary', { text: 'もんだいデータの けんさ' }), (() => { const box = el('div'); const b = UI.button('けんさする', { onClick: () => { const r = Vocab.validate(); clear(box).appendChild(el('ul', {}, Object.keys(r).map(k => el('li', { text: `${k}：${r[k].length}けん` })))); } }); return el('div', {}, [b, box]); })()]),
        el('p', { class: 'note', text: 'アカウント とうろく・こうこく・トラッキングは ありません。オンライン たいせん いがいで がいぶと つうしんは しません。' }),
      ]),
    ]);
  }
  function download(name, text, type) {
    try {
      const url = URL.createObjectURL(new Blob([text], { type }));
      const a = el('a', { href: '#', class: 'sr-only' }); a.setAttribute('href', url); a.setAttribute('download', name);
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      UI.toast('ほぞん しました：' + name, 'good');
    } catch (e) { Errors.friendly(e, 'download'); }
  }
  async function exportCSV() {
    const rows = await Store.allSessions();
    const p = App.profile;
    const all = rows.length ? rows : p.history;
    const csv = Store.toCSV(all, [[(r) => new Date(r.t).toLocaleString('ja-JP'), 'にちじ'], [(r) => (Modes.get(r.mode) || {}).name || r.mode, 'モード'], [(r) => (Vocab.genre(r.genre) || {}).name || '', 'ジャンル'],
      ['kpm', 'KPM'], ['wpm', 'WPM'], ['acc', 'せいかくりつ(%)'], ['correct', 'せいかいキー'], ['miss', 'ミス'], ['words', 'ことば'], ['combo', 'さいだいコンボ'], [(r) => Math.round(r.ms / 1000), 'じかん(秒)'], [(r) => r.input === 'touch' ? 'タッチ' : 'キーボード', 'にゅうりょく']]);
    download('keypon-records.csv', csv, 'text/csv');
  }

  /* ---------------- せんせい（授業モード） ---------------- */
  async function hashPin(pin) {
    const data = new TextEncoder().encode('keypon:' + pin);
    try { const h = await crypto.subtle.digest('SHA-256', data); return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, '0')).join(''); }
    catch (_) { return Util.hashStr('keypon:' + pin).toString(16); }
  }
  let teacherUnlocked = false;
  function teacher(params, scope) {
    const t = App.teacher;
    const box = el('div');
    const main = el('main', { class: 'teacher' }, [UI.header('せんせいモード'), box]);
    const renderLock = () => {
      const pin = el('input', { type: 'password', inputmode: 'numeric', maxlength: '8', autocomplete: 'off', 'aria-label': 'ピン（すうじ 4〜8けた）', class: 'pin' });
      const msg = el('p', { class: 'note', role: 'status' });
      const go = async () => {
        const v = pin.value;
        if (!/^[0-9]{4,8}$/.test(v)) { msg.textContent = '4〜8けたの すうじを いれてください。'; return; }
        const h = await hashPin(v);
        if (!t.pinHash) { t.pinHash = h; Store.saveTeacher(t); teacherUnlocked = true; render(); return; }
        if (h === t.pinHash) { teacherUnlocked = true; render(); } else { msg.textContent = 'PINが ちがいます。'; pin.value = ''; }
      };
      pin.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
      clear(box).append(el('section', { class: 'card' }, [el('h2', { text: t.pinHash ? 'PINを いれてください' : 'はじめに 先生用の PIN を きめてください' }), pin, UI.button('ひらく', { kind: 'primary', onClick: go }), msg,
        el('p', { class: 'note', text: '※ この PIN は たんまつ内の かんたんな ロックです。ブラウザの データを けすと かいじょされます。きびしい かんり（せいとが せっていを かえられない ほしょう）は できません。' })]));
      setTimeout(() => pin.focus(), 30);
    };
    const render = () => {
      if (!teacherUnlocked) { renderLock(); return; }
      const lesson = { mode: 'time', genre: 'auto', time: 60, grade: 3, min: 15 };
      const urlOut = el('input', { type: 'text', readonly: true, class: 'url-out', 'aria-label': 'じゅぎょう用 URL' });
      const makeUrl = () => { const h = `#m=${lesson.mode}&g=${lesson.genre}&t=${lesson.time}&gr=${lesson.grade}&min=${lesson.min}`; urlOut.value = location.origin + location.pathname + h; };
      makeUrl();
      const modes = Modes.list.filter(m => !['story', 'mole'].includes(m.id)).map(m => [m.id, m.name]);
      const genres = [['auto', 'おまかせ'], ['all', 'ぜんぶ']].concat(Vocab.genres.filter(g => !['romaji', 'story'].includes(g.id)).map(g => [g.id, g.name]));
      clear(box).append(
        el('section', { class: 'card' }, [el('h2', { text: 'じゅぎょう用 URL を つくる' }), el('p', { class: 'note', text: 'この URL を ひらいた たんまつでは、ホームに「せんせいからの かだい」が でて、じゅぎょう じかんが すぎると じどうで おわります。' }),
          UI.chips('モード', modes, lesson.mode, v => { lesson.mode = v; makeUrl(); }), UI.chips('ジャンル', genres, lesson.genre, v => { lesson.genre = v; makeUrl(); }),
          UI.chips('1かいの じかん', [[30, '30秒'], [60, '1分'], [120, '2分'], [180, '3分']], lesson.time, v => { lesson.time = v; makeUrl(); }),
          UI.chips('がくねん', [1, 2, 3, 4, 5, 6].map(g => [g, g + '年']), lesson.grade, v => { lesson.grade = v; makeUrl(); }),
          UI.chips('じゅぎょう じかん', [[0, 'せいげんなし'], [10, '10分'], [15, '15分'], [20, '20分'], [30, '30分'], [45, '45分']], lesson.min, v => { lesson.min = v; makeUrl(); }),
          urlOut, UI.button('URLを コピー', { icon: 'link', onClick: () => copy(urlOut.value) }), UI.button('この たんまつで はじめる', { kind: 'primary', onClick: () => { applyLesson({ m: lesson.mode, g: lesson.genre, t: String(lesson.time), gr: String(lesson.grade), min: String(lesson.min) }); UI.show(home, {}, { root: true }); } })]),
        el('section', { class: 'card' }, [el('h2', { text: 'たんまつの せってい' }),
          UI.toggle('おとを ぜんぶ けす（こうかおん・BGM）', t.forceMute, v => { t.forceMute = v; Store.saveTeacher(t); App.applySettings(); }),
          UI.toggle('オンライン たいせんを つかえるように する', t.online, v => { t.online = v; Store.saveTeacher(t); }),
          App.lesson ? UI.button('じゅぎょう じかんを おわりに する', { onClick: () => { App.lesson = null; UI.toast('かいじょ しました'); } }) : null]),
        el('section', { class: 'card' }, [el('h2', { text: 'れんしゅうの けっか' }), el('p', { text: `この たんまつの きろく：${App.profile.history.length}かい` }),
          resultTable(App.profile.history.slice(-15).reverse()),
          el('div', { class: 'btn-row' }, [UI.button('CSVで ほぞん', { icon: 'chart', onClick: exportCSV }), UI.button('JSONで ほぞん', { icon: 'bag', onClick: () => download('keypon-backup.json', Store.exportJSON(App.profile, App.settings), 'application/json') })]),
          el('p', { class: 'note', text: 'サーバーが ないため、クラス ぜんいんの けっかを じどうで あつめる ことは できません。かく たんまつで CSV を ほぞんして あつめてください。' })]),
        el('section', { class: 'card' }, [el('h2', { text: 'クラスで たいせん' }), el('p', { class: 'note', text: 'オンライン たいせんは しょうたい せい です。先生が へやを つくり、しょうたいコードを 黒板などで つたえてください。WebRTCの せいしつ上、つながった たんまつ どうしで IPアドレスが わかる ことが あります。' })]),
        el('section', { class: 'card' }, [UI.button('PINを かえる', { onClick: () => { t.pinHash = ''; Store.saveTeacher(t); teacherUnlocked = false; render(); } }), UI.button('ロックする', { kind: 'ghost', onClick: () => { teacherUnlocked = false; render(); } })]),
      );
    };
    render();
    return main;
  }
  function resultTable(rows) {
    return el('table', { class: 'tbl' }, [el('thead', {}, el('tr', {}, ['日時', 'モード', 'KPM', '正確率', 'ミス'].map(c => el('th', { text: c })))),
      el('tbody', {}, rows.map(r => el('tr', {}, [new Date(r.t).toLocaleString('ja-JP', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }), (Modes.get(r.mode) || {}).name || r.mode, r.kpm, r.acc + '%', r.miss].map(c => el('td', { text: String(c) })))))]);
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); UI.toast('コピーしました', 'good'); }
    catch (_) { UI.toast('コピーできませんでした。てで えらんで コピーしてね。', 'warn'); }
  }
  /** URL のじゅぎょう設定を適用（許可リストで検証済みの値のみ） */
  function applyLesson(h) {
    if (!h.m || !Modes.get(h.m)) return false;
    const min = Util.clamp(parseInt(h.min || '0', 10) || 0, 0, 90);
    App.lesson = { mode: h.m, genre: h.g && (h.g === 'auto' || h.g === 'all' || Vocab.genre(h.g)) ? h.g : 'auto', time: Util.clamp(parseInt(h.t || '60', 10) || 60, 15, 300), grade: Util.clamp(parseInt(h.gr || '3', 10) || 3, 1, 6), endAt: min ? Date.now() + min * 60000 : Infinity };
    if (min) setTimeout(() => { if (App.lesson && Date.now() >= App.lesson.endAt) UI.toast('じゅぎょうの じかんが おわりました。', 'warn', 6000); }, min * 60000 + 500);
    return true;
  }

  /* ---------------- チュートリアル ---------------- */
  function tutorial(force) {
    const p = P();
    if (p.tutorial && !force) return;
    let step = 0;
    const steps = [
      () => [Art.mascot({ color: 'coral', mood: 'happy', size: 140 }), el('p', { class: 'big', text: 'こんにちは！ ぼくは キーポン。' }), el('p', { text: 'いっしょに キーボードの れんしゅうを しよう！' })],
      () => [handsPic(), el('p', { class: 'big', text: 'F と J に ひとさしゆびを のせてね。' }), el('p', { text: 'F と J には ちいさな でっぱりが あるよ。ここが ゆびの おうち（ホームポジション）。' })],
      () => { const box = el('div', { class: 'tut-try' }); const s = new Romaji.Session('あい'); const pnl = new UI.WordPanel(); pnl.set({ d: 'あい', r: 'あい', m: '', en: false, kg: 0 }, s); box.appendChild(pnl.el);
        const h = { key: (ch) => { const r = s.input(ch); if (r.ok) { Sound.play('key'); pnl.update(); if (r.done) { pnl.done(); Sound.play('word'); Input.detach(h); setTimeout(() => nextBtn.click(), 600); } } else { Sound.play('miss'); pnl.miss(); } }, kana: (ch) => { const r = s.inputKana(ch); pnl.update(); if (r.done) { Input.detach(h); setTimeout(() => nextBtn.click(), 600); } }, pause: () => {} };
        setTimeout(() => Input.attach(h), 50);
        return [el('p', { class: 'big', text: 'ためしに「あい」と うってみよう。' }), el('p', { text: 'A の あとに I を おすよ。にほんご にゅうりょくは OFF（えいすう）にしてね。' }), box]; },
      () => [el('p', { class: 'big', text: 'なんねんせい かな？' }), UI.chips('がくねん', [[0, 'ひみつ（じどう）'], [1, '1ねん'], [2, '2ねん'], [3, '3ねん'], [4, '4ねん'], [5, '5ねん'], [6, '6ねん']], App.settings.grade, v => { App.settings.grade = v; App.saveSettings(); }), el('p', { class: 'note', text: 'あとで「せってい」で かえられるよ。' })],
      () => [Art.mascot({ color: 'coral', mood: 'happy', size: 120, hat: 'star' }), el('p', { class: 'big', text: 'じゅんび かんりょう！' }), el('p', { text: 'まちがえても だいじょうぶ。ゆっくり ていねいに うつと、どんどん はやく なるよ。' })],
    ];
    const body = el('div', { class: 'tut-body' });
    let nextBtn;
    const finish = () => { p.tutorial = true; App.save(); Input.detach(); UI.closeModal(); };
    const box = UI.openModal({ title: 'はじめての かたへ', body, cls: 'tutorial sticky', actions: [{ label: 'とばす', kind: 'ghost', onClick: finish }, { label: 'つぎへ', kind: 'primary', keep: true, onClick: () => { step++; if (step >= steps.length) { finish(); return; } draw(); } }], onClose: () => { p.tutorial = true; App.save(); } });
    nextBtn = box.querySelector('.modal-actions .primary');
    const draw = () => { Input.detach(); clear(body).append(...steps[step]()); body.appendChild(el('p', { class: 'tut-dots', 'aria-label': `${step + 1} / ${steps.length}`, text: steps.map((_, i) => i === step ? '●' : '○').join(' ') })); if (step === steps.length - 1) nextBtn.querySelector('.btn-label').textContent = 'はじめる！'; };
    draw();
  }
  function handsPic() { const k = new UI.Keyboard(null); k.highlight('f'); k.keys.get('j').classList.add('next'); k.fingers.ri.classList.add('next'); return k.el; }

  /* ---------------- きゅうけい ---------------- */
  function breakTime() {
    if (UI.modalOpen) return;
    let left = 20;
    const cnt = el('b', { class: 'break-count', text: String(left) });
    const body = el('div', { class: 'break' }, [el('div', { class: 'stretch' }, Art.mascot({ color: 'mint', mood: 'happy', size: 120 })),
      el('p', { class: 'big', text: 'ひとやすみ しよう！' }),
      el('ul', {}, [el('li', { text: 'とおくの けしきを 見て、目を やすめよう' }), el('li', { text: 'うでを のばして、かたを まわそう' }), el('li', { text: 'お水を のもう' })]),
      el('p', {}, ['あと ', cnt, ' びょう'])]);
    const box = UI.openModal({ title: 'きゅうけい タイム', body, cls: 'sticky', actions: [{ label: 'あとで', kind: 'ghost', onClick: () => { App.playMsSinceBreak = App.settings.breakMin * 30000; } }, { label: 'やすんだよ！', kind: 'primary', onClick: () => { App.playMsSinceBreak = 0; P().season.rested = (P().season.rested || 0) + 1; App.save(); } }] });
    const ok = box.querySelector('.modal-actions .primary'); ok.disabled = true;
    const iv = setInterval(() => { left--; cnt.textContent = String(Math.max(0, left)); if (left <= 0) { clearInterval(iv); ok.disabled = false; ok.focus(); } if (!document.body.contains(box)) clearInterval(iv); }, 1000);
  }

  return { home, modeList, setup, startMode, storyMap, romajiTable, room, records, settings, teacher, tutorial, breakTime, applyLesson, download, copy };
})();
