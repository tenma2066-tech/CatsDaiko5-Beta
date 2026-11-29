/* ==========================================================================
 * Online — オンライン対戦の画面（招待制ルーム・定型スタンプのみ・安全機能）
 * ========================================================================== */
const Online = (() => {
  'use strict';
  const { el, clear } = Util;
  let session = null; // { role:'host'|'client', host?, client?, muted:Set }
  const MODE_NAMES = { race: 'タイピング レース', team: 'チーム せん', coop: 'きょうりょく ボスバトル' };
  const P = () => App.profile;
  const myNick = () => Math.max(0, Proto.NICKS.indexOf(P().nick || 'ぼうけんしゃ'));
  const myAv = () => ({ color: P().avatar.color.replace(/[^a-z]/g, '') || 'coral', hat: (P().avatar.hat || 'none').replace(/[^a-z]/g, '') || 'none' });
  const nameOf = (p) => p.cpu ? 'CPU-' + (p.pid) : `${Proto.NICKS[p.nick] || 'プレイヤー'}${p.num > 1 ? p.num : ''}`;

  function lobby() {
    UI.show((params, scope) => {
      const codeIn = el('input', { type: 'text', class: 'code-in', maxlength: '24', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', 'aria-label': 'しょうたいコード', placeholder: 'れい: abcd2efgh3-jkmnpqrs' });
      const pre = Guard.parseHash(location.hash, { join: /^[a-z0-9-]{19,24}$/ });
      if (pre.join) codeIn.value = pre.join;
      let local = false;
      const msg = el('p', { class: 'note', role: 'status' });
      const busy = (b) => { main.classList.toggle('busy', b); msg.textContent = b ? 'つないでいます…' : msg.textContent; };
      const create = async () => {
        busy(true);
        const host = new Net.Host(local ? new Net.LocalTransport() : new Net.PeerTransport(), { nick: myNick(), av: myAv() });
        try { await host.open(); } catch (e) { busy(false); Errors.report(e, 'host open'); msg.textContent = Net.message(e.type || e.message); return; }
        session = { role: 'host', host, muted: new Set(), local };
        room();
      };
      const join = async () => {
        const c = Proto.parseCode(codeIn.value);
        if (!c) { msg.textContent = 'しょうたいコードの かたちが ちがうよ。もういちど たしかめてね。'; codeIn.focus(); return; }
        busy(true);
        const client = new Net.Client(local ? new Net.LocalTransport() : new Net.PeerTransport(), { nick: myNick(), av: myAv() });
        const t = setTimeout(() => { if (!client.pid) { busy(false); msg.textContent = Net.message('timeout'); client.leave(true); } }, NET_CONFIG.connectTimeoutMs + 2000);
        // 参加時だけの一回きりの処理（再接続のたびに画面が切り替わらないように解除する）
        const offKick = client.em.on('kicked', (why) => { clearTimeout(t); busy(false); msg.textContent = kickText(why); offKick(); });
        const offJoin = client.em.on('joined', () => { offJoin(); offKick(); clearTimeout(t); session = { role: 'client', client, muted: new Set(), local }; room(); });
        try { await client.join(c.code); } catch (e) { clearTimeout(t); busy(false); Errors.report(e, 'join'); msg.textContent = Net.message(e.type || e.message); client.leave(true); }
      };
      const main = el('main', { class: 'online' }, [UI.header('オンライン たいせん'),
        el('section', { class: 'card safety' }, [el('h2', { text: 'あんぜんに あそぶ やくそく' }), el('ul', {}, [
          el('li', { text: 'しょうたいコードは しっている ともだちや クラスの 人にだけ おしえよう' }),
          el('li', { text: 'なまえや じゅうしょなど じぶんの ことは つたえない（このゲームでは チャットは できません）' }),
          el('li', { text: 'こまったら すぐに「ぬける」を おして、おうちの人や せんせいに つたえよう' }),
        ]), el('details', {}, [el('summary', { text: 'おうちの方・先生へ（技術的な注意）' }), el('p', { class: 'note', text: 'P2P（WebRTC）で直接つながるため、接続した端末どうしでIPアドレスが互いに分かる場合があります。接続の仲介に公開のPeerJSサーバーとSTUNサーバーを使います（設定で自前サーバーやTURNに変更可）。招待コードを知っている人だけが参加でき、公開ルームの検索はありません。' })])]),
        el('section', { class: 'card' }, [
          UI.chips('つなぎかた', [[false, 'インターネット'], [true, 'この たんまつだけ（べつの タブ）']], local, v => { local = v; }),
          el('div', { class: 'online-actions' }, [
            el('div', { class: 'oa' }, [el('h2', { text: 'へやを つくる' }), el('p', { class: 'note', text: 'しょうたいコードが でるので ともだちに つたえてね。' }), UI.button('へやを つくる', { kind: 'primary big', icon: 'home', onClick: create })]),
            el('div', { class: 'oa' }, [el('h2', { text: 'へやに はいる' }), el('label', { class: 'field-label', for: 'code-in', text: 'しょうたいコード' }), codeIn, UI.button('はいる', { kind: 'primary big', icon: 'people', onClick: join })]),
          ]), msg]),
      ]);
      codeIn.id = 'code-in';
      codeIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') join(); });
      return main;
    });
  }
  const kickText = (why) => ({ full: 'へやが いっぱいだったよ（さいだい ' + NET_CONFIG.maxPlayers + 'にん）。', code: 'しょうたいコードが ちがうよ。', ver: 'ゲームの バージョンが ちがうよ。ページを よみこみなおしてね。', kick: 'ホストが へやから ぬけるように しました。', state: 'いまは はいれないよ（たいせん ちゅう）。', abuse: 'つうしんが おおすぎたため きれました。', close: 'ホストが へやを とじました。' })[why] || 'せつぞくが きれました。';

  // ページを閉じるときは、きちんと退出を伝える
  window.addEventListener('pagehide', () => leave());
  function leave() {
    if (!session) return;
    if (session.role === 'host') session.host.close(); else session.client.leave();
    session = null;
  }

  /* ---- へや ---- */
  function room() {
    UI.show((params, scope) => {
      const s = session;
      const isHost = s.role === 'host';
      const list = el('ul', { class: 'players', 'aria-live': 'polite' });
      const stamps = el('div', { class: 'stamp-feed', 'aria-live': 'polite' });
      const status = el('p', { class: 'net-status', role: 'status' });
      let ready = false;
      const modeBox = el('div');
      const startBtn = UI.button('スタート！', { kind: 'primary huge', icon: 'play', onClick: () => { if (!s.host.start(App.grade())) UI.toast('いまは はじめられないよ', 'warn'); } });
      const readyBtn = UI.button('じゅんび OK', { kind: 'primary big', icon: 'check', onClick: () => { ready = !ready; s.client.ready(ready); readyBtn.classList.toggle('on', ready); readyBtn.querySelector('.btn-label').textContent = ready ? 'じゅんび OK！（とりけす）' : 'じゅんび OK'; } });
      const players = () => isHost ? [...s.host.players.values()].map(p => s.host.pub(p)) : s.client.players;
      const mode = () => isHost ? s.host.mode : s.client.mode;
      const render = () => {
        clear(list);
        for (const p of players()) {
          const me = isHost ? p.pid === s.host.me.pid : p.pid === s.client.pid;
          const li = el('li', { class: 'player' + (p.on ? '' : ' off') + (me ? ' me' : '') }, [
            p.cpu ? Art.monster('m_tsuno', 44) : Art.mascot({ color: p.av.color, hat: p.av.hat, size: 44 }),
            el('span', { class: 'pname', text: nameOf(p) + (p.host ? '（ホスト）' : '') + (me ? '（キミ）' : '') }),
            mode() === 'team' ? el('span', { class: 'team t' + p.team, text: p.team ? 'あおチーム' : 'あかチーム' }) : null,
            el('span', { class: 'pready', text: !p.on ? 'せつぞく まち' : p.ready ? '✓ OK' : '… じゅんび ちゅう' }),
            !me && !p.cpu ? UI.button(s.muted.has(p.pid) ? 'スタンプを ひょうじ' : 'スタンプを かくす', { kind: 'ghost small', onClick: () => { if (s.muted.has(p.pid)) s.muted.delete(p.pid); else s.muted.add(p.pid); render(); } }) : null,
            isHost && !me ? UI.button(p.cpu ? 'けす' : 'ぬけてもらう', { kind: 'ghost small danger', onClick: async () => { if (p.cpu || await UI.confirm('ぬけて もらいますか？', `${nameOf(p)} さんは この へやに もどれなく なります。`, 'ぬけてもらう')) s.host.kick(p.pid); } }) : null,
          ]);
          list.appendChild(li);
        }
        clear(modeBox);
        if (isHost) {
          modeBox.append(UI.chips('あそびかた', Proto.MODES.map(m => [m, MODE_NAMES[m]]), mode(), v => { s.host.setMode(v); }),
            el('div', { class: 'btn-row' }, [1, 2, 3, 4].map(l => UI.button('CPU（' + Modes.CPU_NAMES[l] + '）を いれる', { kind: 'ghost small', onClick: () => { if (!s.host.addCpu(l)) UI.toast('もう はいれないよ', 'warn'); } }))));
          const n = s.host.players.size;
          startBtn.disabled = n < 2 || !s.host.allReady();
          status.textContent = n < 2 ? 'ともだちか CPU が はいると はじめられるよ' : s.host.allReady() ? 'みんな じゅんび OK！' : 'みんなの じゅんびを まっています';
        } else modeBox.append(el('p', { class: 'mode-now', text: 'あそびかた：' + MODE_NAMES[mode()] }));
      };
      const codeView = isHost ? el('section', { class: 'card code-card' }, [el('h2', { text: 'しょうたいコード' }),
        el('div', { class: 'code-big', text: s.host.code.replace('-', ' - '), 'aria-label': 'しょうたいコード ' + s.host.code.split('').join(' ') }),
        el('div', { class: 'btn-row' }, [UI.button('コードを コピー', { icon: 'link', onClick: () => Screens.copy(s.host.code) }), UI.button('しょうたい URL を コピー', { icon: 'link', onClick: () => Screens.copy(location.origin + location.pathname + '#join=' + s.host.code) })]),
        el('p', { class: 'note', text: `さいだい ${NET_CONFIG.maxPlayers}にん（CPUを ふくむ）。${s.local ? 'この たんまつの べつの タブで ひらいて はいってね。' : ''}` })]) : null;
      const em = isHost ? s.host.em : s.client.em;
      const offs = [
        em.on('change', render), em.on('roster', render),
        em.on('stamp', (m) => { if (s.muted.has(m.from)) return; const p = players().find(x => x.pid === m.from); const n = el('div', { class: 'stamp', text: `${p ? nameOf(p) : '？'}：${Proto.STAMPS[m.id]}` }); stamps.prepend(n); while (stamps.children.length > 5) stamps.lastChild.remove(); Sound.play('pop'); }),
        em.on('start', (m) => play(m)),
        em.on('lost', () => { status.textContent = 'つうしんが ふあんてい… さいせつぞく ちゅう'; }),
        em.on('back', () => { status.textContent = 'もどったよ！'; s.client && s.client.send({ t: 'sync' }); }),
        em.on('gone', () => { UI.toast('ホストとの せつぞくが きれました。', 'warn', 4000); session = null; App.bus.emit('home'); }),
        em.on('kicked', (why) => { UI.toast(kickText(why), 'warn', 4000); session = null; App.bus.emit('home'); }),
        em.on('flag', (f) => { const p = players().find(x => x.pid === f.pid); UI.toast(`${p ? nameOf(p) : '？'} の にゅうりょくが はやすぎるため、きろくを とめました`, 'warn'); }),
      ];
      scope.add(() => offs.forEach(f => f()));
      const stampBar = el('div', { class: 'stamp-bar', role: 'group', 'aria-label': 'スタンプ' }, Object.keys(Proto.STAMPS).map(id => UI.button(Proto.STAMPS[id], { kind: 'stamp-btn', onClick: () => {
        if (isHost) { s.host.broadcast({ t: 'stampx', from: s.host.me.pid, id }); s.host.em.emit('stamp', { from: s.host.me.pid, id }); } else s.client.stamp(id);
      } })));
      const helpBtn = UI.button('こまったとき', { kind: 'ghost', icon: 'shield', onClick: () => UI.openModal({ title: 'こまったときは', body: el('div', {}, [el('p', { text: 'いやな きもちに なったら、すぐに へやを ぬけて だいじょうぶ。' }), el('p', { text: 'おうちの人や せんせいに、なにが あったか つたえてね。' }), el('p', { class: 'note', text: 'このゲームには サーバーが ないため、ここから つうほうを おくる ことは できません。ホストは「ぬけてもらう」で その人を へやに もどれなく できます。' })]), actions: [{ label: 'へやを ぬける', kind: 'danger', onClick: () => { leave(); App.bus.emit('home'); } }, { label: 'とじる', kind: 'primary' }] }) });
      render();
      if (!isHost) s.client.send({ t: 'sync' });
      return el('main', { class: 'online-room' }, [
        UI.header(isHost ? 'へや（ホスト）' : 'へや', { right: helpBtn }),
        codeView,
        el('section', { class: 'card' }, [el('h2', { text: 'さんかしゃ' }), list, modeBox, status, isHost ? startBtn : readyBtn]),
        el('section', { class: 'card' }, [el('h2', { text: 'スタンプ' }), stampBar, stamps]),
      ]);
    }, { onBack: async () => { if (await UI.confirm('へやを ぬけますか？', session && session.role === 'host' ? 'ホストが ぬけると へやが なくなります。' : 'たいせんから ぬけます。', 'ぬける')) { leave(); App.bus.emit('home'); } } });
  }

  /* ---- 対戦（Runner を使う） ---- */
  function play(start) {
    const s = session; if (!s) return;
    const isHost = s.role === 'host';
    const words = (isHost ? start.words : s.client.words).map((w, i) => ({ i: -1000 - i, d: w[0], r: w[1], m: '', g: ['online'], kg: KanjiGrades.gradeOf(w[0]), keys: Romaji.minKeys(w[1]), diff: 2, grade: 1 }));
    if (!words.length) return;
    const mode = {
      id: 'online', name: 'オンライン ' + MODE_NAMES[start.mode], cat: 'versus', bgm: start.mode === 'coop' ? 'boss' : 'play',
      create(run) {
        let idx = 0, result = null, lastT = 0;
        const lanes = el('div', { class: 'net-lanes' });
        const bossBar = el('div', { class: 'bar boss-net' }, el('div', { class: 'bar-fill' }));
        const info = el('p', { class: 'net-info', 'aria-live': 'polite' });
        const stage = el('div', { class: 'net-stage' }, [start.mode === 'coop' ? el('div', { class: 'coop-boss' }, [Art.monster('m_king', 110, { label: true }), bossBar]) : null, lanes, info]);
        const roster = () => isHost ? [...s.host.players.values()].map(p => s.host.pub(p)) : s.client.players;
        const meId = isHost ? s.host.me.pid : s.client.pid;
        const show = (st) => {
          clear(lanes);
          const ps = roster();
          const team = [0, 0];
          for (const pr of st.ps) {
            const p = ps.find(x => x.pid === pr.pid); if (!p) continue;
            team[p.team] += pr.k;
            const bar = el('div', { class: 'lane-fill' }); bar.style.width = Math.min(100, pr.w / words.length * 100) + '%';
            lanes.appendChild(el('div', { class: 'net-lane' + (pr.pid === meId ? ' me' : '') + (start.mode === 'team' ? ' t' + p.team : '') }, [el('span', { class: 'ln', text: nameOf(p) + (pr.flag ? ' ⚠' : '') }), el('div', { class: 'lane-bar' }, bar), el('b', { text: String(pr.k) })]));
          }
          if (start.mode === 'team') info.textContent = `あかチーム ${team[0]} ー ${team[1]} あおチーム`;
          if (start.mode === 'coop') { bossBar.firstChild.style.width = Math.max(0, st.boss) / Math.max(1, start.boss) * 100 + '%'; info.textContent = `ボスの HP ${Math.max(0, st.boss)} ・ のこりハート ${'❤'.repeat(Math.max(0, st.lives))}`; }
        };
        const offs = [];
        const em = isHost ? s.host.em : s.client.em;
        offs.push(em.on('state', show));
        offs.push(em.on('end', (e) => { result = e; run.end('online'); }));
        offs.push(em.on('gone', () => { result = null; run.end('online'); }));
        run.scope.add(() => offs.forEach(f => f()));
        return {
          stage, timeLimit: start.limit + 2000,
          start: () => { lastT = performance.now(); run.setSingle(words[0]); },
          onWord: (t, r) => {
            const nowT = performance.now(); const ms = Math.round(nowT - lastT); lastT = nowT; // 実時間（rAFは背景タブで止まるため使わない）
            if (isHost) s.host.hostWord(idx, t.s.typed.length, r.miss, ms); else s.client.word(idx, t.s.typed.length, r.miss, ms);
            idx++;
            if (idx < words.length) run.setSingle(words[idx]); else { run.panel.clear(); info.textContent = 'ぜんぶ うった！ みんなを まっています…'; }
          },
          finish: () => {
            const e = result;
            const ps = roster();
            if (!e) return { title: 'たいせんが ちゅうだん されました', cleared: false, actions: backActions() };
            let title = 'たいせん しゅうりょう！', cleared = false;
            if (start.mode === 'race') { const w = ps.find(p => p.pid === e.win); cleared = e.win === meId; title = cleared ? '1い！ おめでとう！' : `${w ? nameOf(w) : '？'} さんの かち！`; }
            if (start.mode === 'team') { const me = ps.find(p => p.pid === meId); cleared = me && e.team === me.team; title = e.team < 0 ? 'ひきわけ！' : (e.team === 0 ? 'あかチーム' : 'あおチーム') + 'の かち！'; }
            if (start.mode === 'coop') { cleared = e.team === 1; title = cleared ? 'みんなで ボスを たおした！' : 'ボスに まけちゃった…'; }
            const sorted = e.ps.slice().sort((a, b) => b.k - a.k);
            const sub = sorted.map((pr, i) => { const p = ps.find(x => x.pid === pr.pid); return `${i + 1}. ${p ? nameOf(p) : '？'}（${pr.k}キー）${pr.flag ? '⚠' : ''}`; }).join('  ');
            return { title, cleared, sub, ex: { bossWin: start.mode === 'coop' && cleared }, actions: backActions() };
          },
        };
      },
    };
    const backActions = () => [{ label: 'へやに もどる', fn: () => { if (session) room(); else App.bus.emit('home'); } }];
    UI.show((params, scope) => {
      const run = new Play.Runner(mode, { pool: words, adaptive: false, noCountdown: true }, scope);
      const cd = el('div', { class: 'countdown', role: 'status', 'aria-live': 'assertive' });
      run.root.appendChild(cd);
      const begin = Date.now() + (start.at || 0);
      const tickCd = () => { if (!scope.alive) return; const left = begin - Date.now(); if (left <= 0) { cd.remove(); Sound.play('go'); run.start(); return; } cd.textContent = String(Math.ceil(left / 1000)); scope.timeout(tickCd, 100); };
      tickCd();
      return run.root;
    }, { onBack: () => {} });
  }

  /** 招待URL（#join=）で開かれたとき */
  function handleJoinHash() {
    const h = Guard.parseHash(location.hash, { join: /^[a-z0-9-]{19,24}$/ });
    if (h.join && Proto.parseCode(h.join)) { if (App.teacher.online) lobby(); else UI.toast('オンラインは せんせいの せっていで オフに なっています。', 'warn'); return true; }
    return false;
  }
  return { lobby, room, handleJoinHash, get session() { return session; } };
})();
