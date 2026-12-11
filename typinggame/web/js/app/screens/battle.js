// たいせん：ともだちと（/ws 中継・ホストが正）または CPU と。
import { setShell } from '../shell.js';
import { h, put, fmtPct, fmtTime, seeded, shuffle } from '../dom.js';
import { get } from '../store.js';
import { t, gradeLabel } from '../text.js';
import { HostRoom, GuestRoom, EMOTES, MAX_PLAYERS } from '../room.js';
import { Session, isImeKey } from '../session.js';
import { createBoard } from '../board.js';
import { pool, maxLenForGrade } from '../words.js';
import { screenHead, button, segmented, toggle, toast, keyboardNotice, likelyNoKeyboard } from '../ui.js';
import { mascot, icon } from '../mascot.js';
import { keepy, encodeLook, savedLook } from '../looks.js';
import { sfx } from '../audio.js';
import { burst, confetti } from '../fx.js';
import { record } from '../ranks.js';
import { countdown, createImeHint, swallow, watchBlur } from '../gamekit.js';
import { currentUser } from '../api.js';
import { Relay } from '../relay.js';
import { gradeBand, bandLabel } from '../daily.js';
import { reportPractice } from '../school.js';

const WHY = {
  pin: ['へやの ばんごうが ちがうみたい', '部屋番号が違うようです'],
  full: ['へやが いっぱいだよ（6にんまで）', '満員です（6人まで）'],
  playing: ['いま たいせんちゅうだよ。すこし まってね', '対戦中です。少し待ってください'],
  version: ['ゲームを よみこみなおしてね', 'ページを再読み込みしてください'],
  noroom: ['その へやは みつからないよ', '部屋が見つかりません'],
  code: ['ばんごうは 6けたの すうじだよ', '番号は6桁の数字です'],
  host: ['へやの ひとが ぬけたよ', '部屋主が退出しました'],
  down: ['つうしんが きれたよ', '通信が切れました'],
  rate: ['おくりすぎだよ', '送信が多すぎます'],
  timeout: ['へんじが ないよ。もういちど ためしてね', '応答がありません'],
};
const why = (k) => { const x = WHY[k] || ['つながらなかったよ', '接続できませんでした']; return t(x[0], x[1]); };

export default function battle() {
  const s = get();
  const me = { name: s.profile.name || currentUser()?.nick || 'プレイヤー', grade: s.profile.grade, av: s.profile.avatar, lk: encodeLook(savedLook(s)) };
  const el = h('section.battle');
  let room = null, offs = [], view = 'home', race = null, cpuLevel = 2, cpuCount = 2;
  let mmRelay = null, autoTimer = 0;   // ランダム対戦の待ち行列・自動スタート

  const unwatch = watchBlur(() => { /* 対戦は止めない（みんなの時間は進む） */ });

  function bind(r) {
    room = r;
    offs.forEach(f => f()); offs = [];
    offs.push(r.on('lobby', () => { if (view === 'lobby') renderLobby(); else if (view === 'result' && !r.isHost && r.phase === 'lobby') renderLobby(); }));
    offs.push(r.on('start', (x) => startRace(x)));
    offs.push(r.on('state', (x) => race?.state(x)));
    offs.push(r.on('result', (x) => showResult(x)));
    offs.push(r.on('emote', (x) => showEmote(x)));
    offs.push(r.on('join', () => sfx.stamp()));
    offs.push(r.on('closed', (k) => { toast(why(k), 'bad'); leave(); }));
  }

  async function makeWords(cfg, players) {
    const lang = get().profile.lang;
    const humans = players.filter(p => !p.cpu);
    const minG = Math.min(...humans.map(p => p.grade));
    const src = (await pool({ lang, grade: minG, kind: 'words' }));
    const rnd = seeded(Date.now() & 0xffffffff);
    const lim = maxLenForGrade(Math.max(...humans.map(p => p.grade))) || 10;
    const base = shuffle(src.filter(x => [...x.k].length <= Math.max(lim, 6)), rnd).slice(0, cfg.n).map(x => ({ t: x.t, k: x.k, ...(x.m ? { m: String(x.m).slice(0, 60) } : {}) }));
    const words = base.length ? base : [{ t: 'asdf', k: 'asdf' }];
    let perPlayer = null;
    if (cfg.hc) {
      perPlayer = {};
      for (const p of players) {
        const ml = maxLenForGrade(p.grade);
        if (!ml) continue;
        const short = shuffle(src.filter(x => [...x.k].length <= ml), rnd);
        let j = 0;
        perPlayer[p.id] = words.map(w => ([...w.k].length <= ml || !short.length) ? w : (({ t: tt, k, m }) => ({ t: tt, k, ...(m ? { m } : {}) }))(short[j++ % short.length]));
      }
    }
    return { words, perPlayer, lang };
  }

  /* ---------- はじめ ---------- */
  function renderHome() {
    view = 'home';
    const code = h('input.input.input-code#join-code', { inputmode: 'numeric', maxlength: 7, placeholder: '0000-00', autocomplete: 'off', 'aria-label': t('へやの ばんごう', '部屋番号') });
    const err = h('p.form-error', { role: 'alert' });
    const joinBtn = button(t('へやに はいる', '部屋に入る'), { kind: 'primary', attrs: { id: 'join-go', type: 'submit' } });
    const create = button(t('へやを つくる', '部屋を作る'), {
      kind: 'primary', size: 'lg', icon: 'flag', attrs: { id: 'create-room' }, onclick: async () => {
        err.textContent = '';
        const r = new HostRoom({ me, makeWords });
        bind(r);
        try { await r.openRoom(); renderLobby(); }
        catch (e) { err.textContent = e.message === 'busy' ? t('いま こんでいるよ', '混雑しています') : t('サーバーに つながらないよ。CPU と たいせん してみてね', 'サーバーに接続できません。CPU対戦をお試しください'); r.leave(); room = null; }
      },
    });
    const form = h('form.stack', {
      onsubmit: async (e) => {
        e.preventDefault(); err.textContent = '';
        const r = new GuestRoom({ me });
        bind(r);
        busy(true);
        try { await r.join(code.value); renderLobby(); }
        catch (x) { err.textContent = why(x.message === 'ws' ? 'down' : x.message); r.leave(); room = null; }
        finally { busy(false); }
      },
    }, h('div.row', code, joinBtn));
    const busy = (on) => { joinBtn.disabled = on; };
    code.addEventListener('input', () => {
      const d = code.value.replace(/\D/g, '').slice(0, 6);
      code.value = d.length > 4 ? d.slice(0, 4) + '-' + d.slice(4) : d;
    });

    setShell(true);
    put(el, 
      screenHead(t('たいせん', '対戦'), { sub: t('おなじ ことばを はやく うてたら かち！ チャットは なしで スタンプで おうえん', '同じ言葉を速く打てたら勝ち。チャットなし・スタンプで応援') }),
      likelyNoKeyboard() ? keyboardNotice() : null,
      h('div.panel.stack.random-panel',
        h('h2.panel-title', icon('globe', 22), t('ランダムたいせん', 'ランダム対戦')),
        h('p.muted.small', t(`おなじ くらいの がくねん（${bandLabel(gradeBand(me.grade))}）の だれかと 2〜4にんで たいせん。なまえと スタンプだけ だよ`, `同じくらいの学年（${bandLabel(gradeBand(me.grade))}）の誰かと2〜4人で対戦。表示は名前とスタンプだけです`)),
        h('div.row', button(t('ランダムたいせん', 'ランダム対戦'), { kind: 'primary', size: 'lg', icon: 'globe', attrs: { id: 'random-go' }, onclick: () => startRandom() })),
      ),
      h('div.battle-grid',
        h('div.panel.stack',
          h('h2.panel-title', icon('flag', 22), t('ともだちと', '友だちと')),
          h('p.muted.small', t(`へやを つくって ばんごうを ともだちに おしえよう（${MAX_PLAYERS}にんまで）`, `部屋を作って番号を友だちに伝えよう（${MAX_PLAYERS}人まで）`)),
          create,
          h('div.divider', t('または', 'または')),
          h('p.field-label', t('ばんごうで はいる', '番号で入る')),
          form, err,
        ),
        h('div.panel.stack',
          h('h2.panel-title', icon('robot', 22), t('CPU と', 'CPUと')),
          h('p.muted.small', t('ひとりでも れんしゅうできるよ。インターネットが なくても OK', 'ひとりで練習。オフラインでもOK')),
          h('p.field-label', t('つよさ', '強さ')),
          segmented('cpu', [{ id: '1', label: t('よわい', '弱い') }, { id: '2', label: t('ふつう', '普通') }, { id: '3', label: t('つよい', '強い') }], String(cpuLevel), v => { cpuLevel = Number(v); }),
          h('p.field-label', t('なんにん', '人数')),
          segmented('cpun', [{ id: '1', label: '1' }, { id: '2', label: '2' }, { id: '3', label: '3' }], String(cpuCount), v => { cpuCount = Number(v); }),
          button(t('CPU と たいせん', 'CPU と対戦'), {
            kind: 'primary', size: 'lg', icon: 'play', attrs: { id: 'cpu-go' }, onclick: async () => {
              const r = new HostRoom({ me, makeWords, online: false });
              bind(r);
              for (let i = 0; i < cpuCount; i++) r.addCpu(cpuLevel);
              await r.start();
            },
          }),
        ),
      ),
    );
  }

  /* ---------- ロビー ---------- */
  function renderLobby() {
    view = 'lobby';
    const r = room;
    const ps = r.players;
    const meId = r.isHost ? 'h' : r.you;
    const mine = ps.find(p => p.id === meId);
    const list = h('ul.players', ps.map(p => h('li.player', { dataset: { pid: p.id } },
      keepy({ avatar: p.av, look: p.lk, face: p.ready ? 'happy' : 'idle', size: 40 }),
      h('span.grow', p.name, p.id === meId ? t('（じぶん）', '（自分）') : '', p.host ? h('span.chip', { style: { marginLeft: '6px' } }, t('へやぬし', '部屋主')) : null),
      h('span.chip', gradeLabel(p.grade)),
      p.ready ? h('span.ready', icon('check', 16), t('OK', 'OK')) : h('span.notready', t('じゅんびちゅう', '準備中')),
    )));
    const controls = [];
    if (r.random) {
      controls.push(h('p.muted.small#random-note', r.isHost && r.players.length < 2
        ? t('あいてを まっているよ…', '相手を待っています…')
        : t('みんな そろったら じどうで はじまるよ', '全員そろうと自動で始まります')));
    } else if (r.isHost) {
      controls.push(
        h('div.set-row', h('span.set-label', t('ことばの かず', '単語数')),
          segmented('n', [{ id: '5', label: '5' }, { id: '8', label: '8' }, { id: '12', label: '12' }], String(r.cfg.n), v => r.setCfg({ ...r.cfg, n: Number(v) }))),
        toggle(t('ハンデ（ひくい がくねんは みじかい ことば）', 'ハンデ（低学年は短い単語）'), r.cfg.hc, v => r.setCfg({ ...r.cfg, hc: v })),
        h('div.row',
          button(t('スタート', 'スタート'), { kind: 'primary', size: 'lg', icon: 'play', attrs: { id: 'room-start', disabled: !r.canStart() }, onclick: () => r.start() }),
          ps.length < MAX_PLAYERS ? button(t('CPU を いれる', 'CPU を追加'), { kind: 'ghost', icon: 'robot', onclick: () => r.addCpu(2) }) : null,
        ),
        !r.canStart() ? h('p.muted.small', ps.length < 2 ? t('ともだちを まっているよ…', '参加者を待っています…') : t('みんなの じゅんびを まっているよ', '全員の準備を待っています')) : null,
      );
    } else {
      controls.push(
        h('p.muted.small', t(`ことば ${r.cfg.n}こ ・ ハンデ ${r.cfg.hc ? 'あり' : 'なし'}`, `単語 ${r.cfg.n}個・ハンデ ${r.cfg.hc ? 'あり' : 'なし'}`)),
        button(mine?.ready ? t('じゅんび やめる', '準備を取り消す') : t('じゅんび OK！', '準備OK！'), { kind: mine?.ready ? 'ghost' : 'primary', size: 'lg', attrs: { id: 'room-ready' }, onclick: () => r.setReady(!mine?.ready) }),
        h('p.muted.small', t('へやぬしが スタートを おすと はじまるよ', '部屋主がスタートすると始まります')),
      );
    }
    setShell(false);
    put(el, 
      screenHead(t('たいせん ロビー', '対戦ロビー'), { back: null, extra: button(t('でる', '退出'), { kind: 'ghost', size: 'sm', onclick: leave }) }),
      h('div.battle-grid',
        h('div.panel.stack',
          h('h2.panel-title', icon('key', 20), t('へやの ばんごう', '部屋番号')),
          h('p.room-code#room-code', { 'aria-live': 'polite' }, r.random ? t('ランダム', 'ランダム') : r.isHost ? r.code : '・・・'),
          r.random ? null : r.isHost ? h('p.muted.small', t('この ばんごうを ともだちに おしえてね', 'この番号を友だちに伝えてください')) : h('p.muted.small', t('はいれたよ！', '入室しました')),
          ...controls,
        ),
        h('div.panel.stack',
          h('h2.panel-title', icon('user', 20), t(`さんかしゃ ${ps.length}/${MAX_PLAYERS}`, `参加者 ${ps.length}/${MAX_PLAYERS}`)),
          list,
          emoteBar(),
          h('div.lobby-emotes'),
        ),
      ),
    );
  }

  function emoteBar() {
    return h('div.emotes', { role: 'group', 'aria-label': t('スタンプ', 'スタンプ') }, EMOTES.map((e, i) =>
      h('button.emote-btn.emote-txt', { type: 'button', 'aria-label': e.text, title: e.text, onclick: () => room?.emote(i) }, keepy({ me: true, face: e.face, size: 26 }), h('span', e.text))));
  }

  function showEmote({ id, s: idx }) {
    const e = EMOTES[idx]; if (!e || !room) return;
    const p = room.players.find(x => x.id === id);
    sfx.click();
    const lane = el.querySelector(`.lane[data-pid="${id}"] .lane-track`);
    const host = lane || el.querySelector(`.player[data-pid="${id}"]`);
    if (host) {
      const b = h('span.lane-emote', e.text);
      if (lane) b.style.left = (race?.pos(id) ?? 0) * 100 + '%';
      host.style.position = 'relative';
      host.appendChild(b);
      setTimeout(() => b.remove(), 1700);
    } else if (p) toast(`${p.name}：${e.text}`);
  }

  /* ---------- レース ---------- */
  async function startRace({ words, delay, lang }) {
    view = 'race';
    const r = room;
    const meId = r.isHost ? 'h' : r.you;
    const N = words.length;
    let idx = 0;
    const board = createBoard({ lang, keyboard: true, hands: false, mini: true });
    const ime = createImeHint();
    const lanes = new Map();
    const pos = new Map();
    const laneEls = r.players.map(p => {
      const fill = h('div.lane-fill');
      const av = h('span.lane-av', keepy({ avatar: p.av, look: p.lk, face: 'idle', size: 34 }));
      const pct = h('span.lane-pct.num', '0%');
      const ln = h('div.lane' + (p.id === meId ? '.is-me' : ''), { dataset: { pid: p.id } },
        h('span.lane-name', p.name), h('div.lane-track', fill, av), pct);
      lanes.set(p.id, { ln, fill, av, pct });
      return ln;
    });
    const status = h('p.muted.small.center', { 'aria-live': 'polite' });
    const stage = h('div.stage', board.el, ime.el);
    setShell(false);
    put(el, 
      h('div.race', { 'aria-label': t('みんなの すすみ', 'みんなの進み') }, laneEls),
      stage, status, board.guide, emoteBar(),
    );
    const setLane = (id, p, done) => {
      const L = lanes.get(id); if (!L) return;
      pos.set(id, p);
      L.fill.style.width = p * 100 + '%';
      L.av.style.left = p * 100 + '%';
      L.pct.textContent = done === 2 ? t('ぬけた', '退出') : Math.round(p * 100) + '%';
      L.ln.classList.toggle('is-done', done === 1);
    };

    let started = false, finished = false;
    const session = new Session({
      lang,
      next: () => (idx < N ? words[idx++] : null),
      onChange: (x) => { board.render(x); report(); },
      onKey: (ok, ch, x) => { board.flash(ch, ok); ok ? sfx.key(x.combo) : sfx.miss(); report(); },
      onWord: () => { sfx.word(); burst(board.word, { n: 8 }); },
      onIme: () => ime.show(),
      onEnd: () => {
        finished = true;
        const res = session.result();
        r.finish({ keys: res.keys, miss: res.miss, ms: Math.round(res.ms) });
        setLane(meId, 1, 1);
        status.textContent = t('ゴール！ みんなを まっているよ…', 'ゴール！ 他の人を待っています…');
        sfx.finish();
        if (race) race.res = res; // 結果が先に届いて race が片付いていることがある
      },
    });
    function report() {
      const p = Math.min(0.999, (session.words + (session.m ? session.m.progress : 0)) / N);
      setLane(meId, p, 0);
      r.progress(p, session.words);
    }
    race = {
      session,
      state({ ps }) { for (const [id, p, done] of ps) if (id !== meId || done) setLane(id, p, done); },
      pos: (id) => pos.get(id) || 0,
      onKey(e) {
        if (!started || finished) { if (isImeKey(e)) ime.show(); swallow(e); return; }
        if (isImeKey(e)) { ime.show(); return; }
        if (session.handle(e)) { e.preventDefault(); ime.hide(); } else swallow(e);
      },
      res: null,
    };
    board.render(session);
    await countdown(stage, { from: Math.max(1, Math.round((delay - 400) / 1000)) });
    if (view !== 'race') return;
    started = true;
    session.start();
  }

  /* ---------- 結果 ---------- */
  function showResult({ rows }) {
    view = 'result';
    const r = room;
    const meId = r.isHost ? 'h' : r.you;
    const mine = rows.find(x => x.id === meId);
    const place = mine?.place || 0;
    if (race?.res) {
      record({ ...race.res, mode: 'battle', lang: get().profile.lang, grade: get().profile.grade, ranked: false, place });
      reportPractice({ ...race.res, mode: 'battle', lang: get().profile.lang });
    }
    race = null;
    if (place === 1) { sfx.best(); confetti(80); } else sfx.finish();
    const live = document.getElementById('live');
    if (live) live.textContent = place ? t(`${place}い でした`, `${place}位でした`) : '';
    put(el, 
      screenHead(place === 1 ? t('1い！ おめでとう！', '1位！ おめでとう！') : t('たいせん けっか', '対戦結果'), { back: null }),
      h('div.panel', h('div.podium', rows.map(x => {
        const p = r.players.find(y => y.id === x.id) || { name: '?', av: 0, grade: 1 };
        return h('div.podium-row' + (x.id === meId ? '.is-me' : ''),
          h('span.podium-place', String(x.place)),
          keepy({ avatar: p.av, look: p.lk, face: x.place === 1 ? 'happy' : 'idle', size: 44 }),
          h('span.grow', h('strong', p.name), ' ', h('span.chip', gradeLabel(p.grade))),
          h('span.small.muted.num', x.ms ? `${fmtTime(x.ms)} ・ ${fmtPct(x.acc)} ・ ${x.cpm}/${t('ぷん', '分')}` : t('ゴール ならず', '未完走')));
      }))),
      h('div.res-actions',
        r.random ? button(t('もういちど さがす', 'もう一度さがす'), { kind: 'primary', size: 'lg', icon: 'globe', attrs: { id: 'again-random' }, onclick: () => { leave(); startRandom(); } })
        : r.isHost ? button(r.online ? t('もういちど（ロビーへ）', 'もう一度（ロビーへ）') : t('もういちど', 'もう一度'), {
          kind: 'primary', size: 'lg', icon: 'play', attrs: { id: 'again' },
          onclick: async () => { r.backToLobby(); if (r.online) renderLobby(); else await r.start(); },
        }) : h('p.muted', t('へやぬしが もういちどを おすと ロビーに もどるよ', '部屋主の操作を待っています')),
        button(t('でる', '退出'), { kind: 'ghost', size: 'lg', onclick: leave }),
      ),
      emoteBar(),
    );
  }

  function leave() {
    offs.forEach(f => f()); offs = [];
    stopRandom();
    room?.leave(); room = null; race = null;
    renderHome();
  }

  /* ---------- ランダム対戦（サーバーの待ち行列 → 組めたら 部屋主は そのまま部屋・ほかは 入る） ---------- */
  function stopRandom() {
    clearInterval(autoTimer); autoTimer = 0;
    if (mmRelay) { try { mmRelay.unqueue(); } catch { /* noop */ } if (!room || room.relay !== mmRelay) mmRelay.close(); mmRelay = null; }
  }
  async function startRandom() {
    view = 'random';
    const lang = get().profile.lang;
    const band = gradeBand(me.grade);
    const count = h('p.small.muted#random-count', { 'aria-live': 'polite' }, t('さがしているよ…', '探しています…'));
    put(el,
      screenHead(t('ランダムたいせん', 'ランダム対戦'), { back: null }),
      h('div.panel.random-wait',
        mascot({ avatar: get().profile.avatar, face: 'wow', size: 72 }),
        h('h2.panel-title', t('あいてを さがしているよ', '対戦相手を探しています')),
        h('div.random-dots', { 'aria-hidden': 'true' }, h('span'), h('span'), h('span')),
        h('p.small', (lang === 'en' ? t('えいご', '英語') : t('にほんご', '日本語')) + ' ・ ' + bandLabel(band)),
        count,
        button(t('やめる', 'やめる'), { kind: 'ghost', attrs: { id: 'random-cancel' }, onclick: () => { stopRandom(); renderHome(); } }),
      ),
    );
    const relay = new Relay();
    mmRelay = relay;
    try { await relay.connect(); } catch { if (mmRelay === relay) { mmRelay = null; toast(why('down'), 'bad'); renderHome(); } return; }
    if (mmRelay !== relay) { relay.close(); return; }
    relay.onDown = () => { if (mmRelay === relay) { mmRelay = null; toast(why('down'), 'bad'); renderHome(); } };
    relay.onQueue = async (m) => {
      if (mmRelay !== relay) return;
      if (m.k === 'queued') count.textContent = t(`いま ${m.n}にん まっているよ`, `いま ${m.n}人が待っています`);
      else if (m.k === 'err') { mmRelay = null; relay.close(); toast(why(''), 'bad'); renderHome(); }
      else if (m.k === 'match') {
        relay.onQueue = null;
        mmRelay = null;
        if (m.host) {
          const r = new HostRoom({ me, makeWords });
          bind(r); r.adopt(relay, m);
          renderLobby();
          autoStart(r);
        } else {
          const r = new GuestRoom({ me });
          bind(r);
          try { await r.joinRandom(relay, m); r.setReady(true); renderLobby(); }
          catch (x) { toast(why(x.message === 'ws' ? 'down' : x.message), 'bad'); r.leave(); room = null; renderHome(); }
        }
      }
    };
    relay.queue({ lang, band, nick: me.name });
  }
  /** 部屋主：組まれた人数がそろうか 12 秒たったら（2 人以上・全員準備OK）はじめる。20 秒たっても 1 人なら やめる */
  function autoStart(r) {
    const t0 = Date.now();
    clearInterval(autoTimer);
    autoTimer = setInterval(() => {
      if (room !== r || r.phase !== 'lobby') { clearInterval(autoTimer); autoTimer = 0; return; }
      const n = r.players.length, ready = n >= 2 && r.players.every(p => p.ready);
      if (ready && (n >= (r.expect || 2) || Date.now() - t0 > 12000)) { clearInterval(autoTimer); autoTimer = 0; r.start(); }
      else if (n < 2 && Date.now() - t0 > 20000) { clearInterval(autoTimer); autoTimer = 0; toast(t('あいてが こなかったよ。もういちど さがしてね', '相手が来ませんでした。もう一度探してください'), 'bad'); leave(); }
    }, 300);
  }

  renderHome();
  return {
    el, title: t('たいせん', '対戦'),
    onKey(e) {
      if (view === 'race' && race) race.onKey(e);
    },
    destroy() { unwatch(); offs.forEach(f => f()); stopRandom(); room?.leave(); },
  };
}
