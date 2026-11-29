/* ==========================================================================
 * Sound — Web Audio API による効果音とオリジナルBGM（外部音源なし）
 * ========================================================================== */
const Sound = (() => {
  'use strict';
  let ctx = null, master = null, sfxBus = null, bgmBus = null;
  let cfg = { sfx: 0.7, bgm: 0.4, mute: false };
  let bgm = null, schedTimer = 0, lastTick = 0, unlocked = false, pending = null, lowPower = false;
  const midi = (n) => 440 * Math.pow(2, (n - 69) / 12);

  function ensure() {
    if (!unlocked) return false;
    if (ctx) { if (ctx.state === 'suspended') ctx.resume().catch(e => Errors.report(e, 'audio resume')); return true; }
    const AC = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
    if (!AC) return false;
    try {
      ctx = new AC();
      master = ctx.createGain(); master.connect(ctx.destination);
      const comp = ctx.createDynamicsCompressor(); comp.connect(master);
      sfxBus = ctx.createGain(); sfxBus.connect(comp);
      bgmBus = ctx.createGain(); bgmBus.connect(comp);
      apply();
      return true;
    } catch (e) { Errors.report(e, 'audio init'); ctx = null; return false; }
  }
  function apply() {
    if (!ctx) return;
    master.gain.value = cfg.mute ? 0 : 1;
    sfxBus.gain.value = cfg.sfx * 0.5;
    bgmBus.gain.value = cfg.bgm * 0.22;
  }
  function configure(s) { cfg = { sfx: s.sfx, bgm: s.bgm, mute: s.mute }; lowPower = !!s.low; apply(); if (cfg.mute || cfg.bgm === 0) stopBgm(); }

  function tone(freq, dur, opt = {}) {
    if (!ctx || cfg.mute) return;
    const t = (opt.at || ctx.currentTime);
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = opt.type || 'sine';
    o.frequency.setValueAtTime(freq, t);
    if (opt.slide) o.frequency.exponentialRampToValueAtTime(opt.slide, t + dur);
    const v = opt.vol ?? 0.5;
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(v, t + Math.min(0.01, dur / 4));
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g); g.connect(opt.bus || sfxBus);
    o.start(t); o.stop(t + dur + 0.02);
  }
  function noise(dur, vol = 0.3, at) {
    if (!ctx || cfg.mute) return;
    const t = at || ctx.currentTime;
    const len = Math.floor(ctx.sampleRate * dur);
    const buf = ctx.createBuffer(1, len, ctx.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const src = ctx.createBufferSource(); src.buffer = buf;
    const f = ctx.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 1800;
    const g = ctx.createGain(); g.gain.value = vol;
    src.connect(f); f.connect(g); g.connect(sfxBus); src.start(t);
  }

  const SFX = {
    // 打鍵: やわらかい2層の音。コンボが続くと音階が上がる（ドレミ…）
    key: (combo = 0) => { const scale = [0, 2, 4, 5, 7, 9, 11]; const n = 72 + scale[combo % 7] + (Math.floor(combo / 7) % 2) * 12; tone(midi(n), 0.06, { type: 'triangle', vol: 0.16 }); tone(midi(n + 12), 0.03, { type: 'sine', vol: 0.06 }); },
    miss: () => { tone(160, 0.12, { type: 'square', vol: 0.12, slide: 110 }); },
    word: () => { const t = ctx.currentTime; tone(midi(79), 0.09, { type: 'triangle', vol: 0.3, at: t }); tone(midi(84), 0.16, { type: 'triangle', vol: 0.3, at: t + 0.07 }); },
    combo: (lv = 1) => { const t = ctx.currentTime; const ns = [76, 79, 84, 88, 91, 96].slice(0, 2 + lv); ns.forEach((n, i) => tone(midi(n), 0.13, { type: 'square', vol: 0.11, at: t + i * 0.05 })); if (lv >= 4) noise(0.25, 0.08, t + ns.length * 0.05); },
    level: () => { const t = ctx.currentTime; [72, 76, 79, 84, 79, 84, 88].forEach((n, i) => tone(midi(n), 0.18, { type: 'triangle', vol: 0.3, at: t + i * 0.09 })); },
    hit: () => { noise(0.08, 0.25); tone(220, 0.1, { type: 'sawtooth', vol: 0.15, slide: 90 }); },
    hurt: () => { tone(300, 0.25, { type: 'sawtooth', vol: 0.14, slide: 80 }); },
    coin: () => { const t = ctx.currentTime; tone(midi(88), 0.06, { type: 'square', vol: 0.12, at: t }); tone(midi(95), 0.12, { type: 'square', vol: 0.12, at: t + 0.05 }); },
    count: () => tone(midi(69), 0.12, { type: 'sine', vol: 0.35 }),
    go: () => tone(midi(81), 0.3, { type: 'sine', vol: 0.4 }),
    select: () => tone(midi(84), 0.05, { type: 'sine', vol: 0.2 }),
    back: () => tone(midi(72), 0.06, { type: 'sine', vol: 0.18 }),
    win: () => { const t = ctx.currentTime; [[72, 0], [76, .12], [79, .24], [84, .36], [83, .6], [84, .72]].forEach(([n, d]) => tone(midi(n), 0.22, { type: 'triangle', vol: 0.32, at: t + d })); },
    lose: () => { const t = ctx.currentTime; [[72, 0], [69, .2], [65, .4]].forEach(([n, d]) => tone(midi(n), 0.3, { type: 'triangle', vol: 0.25, at: t + d })); },
    pop: () => tone(midi(91), 0.05, { type: 'sine', vol: 0.2, slide: midi(96) }),
  };
  function play(name, arg) { if (!ensure() || cfg.mute || !cfg.sfx) return; try { SFX[name] && SFX[name](arg); } catch (e) { Errors.report(e, 'sfx'); } }

  /* ---- BGM: 小さなステップシーケンサ（オリジナル曲） ---- */
  function drum(kind, at) {
    if (!ctx) return;
    if (kind === 'k') { tone(110, 0.12, { type: 'sine', vol: 0.5, slide: 45, at, bus: bgmBus }); return; }
    const len = Math.floor(ctx.sampleRate * 0.05), buf = ctx.createBuffer(1, len, ctx.sampleRate), d = buf.getChannelData(0);
    for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const src = ctx.createBufferSource(); src.buffer = buf;
    const f = ctx.createBiquadFilter(); f.type = 'highpass'; f.frequency.value = kind === 's' ? 1500 : 6000;
    const g = ctx.createGain(); g.gain.value = kind === 's' ? 0.35 : 0.18;
    src.connect(f); f.connect(g); g.connect(bgmBus); src.start(at);
  }
  const SONGS = {
    home: { bpm: 96, mel: [72, 0, 76, 0, 79, 0, 76, 74, 72, 0, 74, 0, 76, 0, 0, 0, 77, 0, 76, 0, 74, 0, 72, 71, 72, 0, 74, 0, 67, 0, 0, 0],
      bass: [48, 48, 55, 55, 53, 53, 55, 55], wave: 'triangle' },
    play: { bpm: 128, mel: [76, 79, 81, 79, 76, 0, 74, 76, 72, 74, 76, 0, 79, 0, 76, 0, 77, 81, 84, 81, 77, 0, 76, 77, 74, 76, 77, 0, 79, 0, 0, 0],
      bass: [45, 45, 48, 48, 50, 50, 43, 43], wave: 'square', drums: 'k.h.s.h.k.h.s.hh' },
    boss: { bpm: 140, mel: [69, 0, 72, 69, 76, 0, 75, 0, 69, 0, 72, 69, 74, 72, 71, 0, 69, 0, 72, 69, 77, 0, 76, 0, 74, 0, 72, 0, 71, 0, 68, 0],
      bass: [45, 45, 41, 41, 43, 43, 40, 40], wave: 'sawtooth', drums: 'k.hks.h.k.hks.hs' },
    adventure: { bpm: 118, mel: [67, 0, 72, 74, 76, 0, 74, 72, 74, 0, 67, 0, 69, 71, 72, 0, 76, 0, 79, 77, 76, 0, 74, 72, 71, 72, 74, 0, 72, 0, 0, 0],
      bass: [48, 48, 43, 43, 45, 45, 41, 43], wave: 'triangle', drums: 'k.h.s.h.k.k.s.h.' },
    space: { bpm: 100, mel: [76, 0, 0, 83, 0, 0, 81, 0, 79, 0, 0, 76, 0, 0, 74, 0, 76, 0, 0, 79, 0, 0, 83, 0, 84, 0, 0, 83, 0, 0, 79, 0],
      bass: [40, 40, 45, 45, 43, 43, 38, 38], wave: 'sine', drums: 'k...h...s...h...' },
    calm: { bpm: 72, mel: [79, 0, 0, 76, 0, 0, 74, 0, 72, 0, 0, 0, 74, 0, 76, 0, 77, 0, 0, 76, 0, 0, 72, 0, 74, 0, 0, 0, 0, 0, 0, 0],
      bass: [48, 48, 53, 53, 45, 45, 50, 50], wave: 'sine' },
  };
  function unlock() { if (unlocked) return; unlocked = true; ensure(); if (pending) { const n = pending; pending = null; startBgm(n); } }
  function startBgm(name) {
    if (!unlocked) { pending = name; return; }
    if (!ensure() || cfg.mute || !cfg.bgm) return;
    if (bgm && bgm.name === name) return;
    stopBgm();
    const song = SONGS[name]; if (!song) return;
    bgm = { name, song, step: 0, next: ctx.currentTime + 0.1 };
    const spb = 60 / song.bpm / 2; // 8分音符
    schedTimer = setInterval(() => {
      if (!bgm || !ctx) return;
      lastTick = Date.now();
      while (bgm.next < ctx.currentTime + 0.25) {
        const i = bgm.step % song.mel.length;
        const n = song.mel[i];
        if (n) tone(midi(n), spb * 0.9, { type: song.wave, vol: song.wave === 'sine' ? 0.5 : 0.22, at: bgm.next, bus: bgmBus });
        if (i % 4 === 0) { const b = song.bass[(i / 4) % song.bass.length]; tone(midi(b), spb * 3.6, { type: 'triangle', vol: 0.45, at: bgm.next, bus: bgmBus }); }
        if (song.drums && !lowPower) { const d = song.drums[bgm.step % song.drums.length]; if (d !== '.') drum(d, bgm.next); }
        bgm.step++; bgm.next += spb;
      }
    }, 60);
  }
  function stopBgm() { clearInterval(schedTimer); schedTimer = 0; bgm = null; pending = null; }
  function suspend() { if (ctx && ctx.state === 'running') ctx.suspend().catch(() => {}); }
  function resume() { if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {}); }
  return { ensure, unlock, configure, play, startBgm, stopBgm, suspend, resume, get current() { return bgm && bgm.name; } };
})();
