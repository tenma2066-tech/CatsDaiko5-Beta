// 効果音は WebAudio でその場で合成（音声ファイルなし）。
import { get } from './store.js';

let ctx = null, master = null;

function ac() {
  if (!get().settings.sound) return null;
  try {
    if (!ctx) {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return null;
      ctx = new C();
      master = ctx.createGain();
      master.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') ctx.resume();
    master.gain.value = 0.35 * (get().settings.volume ?? 0.7);
    return ctx;
  } catch { return null; }
}

function tone(freq, { at = 0, dur = 0.08, type = 'sine', vol = 0.5, slide = 0, attack = 0.004 } = {}) {
  const c = ac(); if (!c) return;
  const t0 = c.currentTime + at;
  const o = c.createOscillator(), g = c.createGain();
  o.type = type;
  o.frequency.setValueAtTime(freq, t0);
  if (slide) o.frequency.exponentialRampToValueAtTime(Math.max(30, freq * slide), t0 + dur);
  g.gain.setValueAtTime(0.0001, t0);
  g.gain.exponentialRampToValueAtTime(vol, t0 + attack);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g); g.connect(master);
  o.start(t0); o.stop(t0 + dur + 0.02);
}

function noise({ at = 0, dur = 0.03, vol = 0.25, hp = 2500 } = {}) {
  const c = ac(); if (!c) return;
  const t0 = c.currentTime + at;
  const len = Math.max(1, Math.floor(c.sampleRate * dur));
  const buf = c.createBuffer(1, len, c.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len) ** 2;
  const src = c.createBufferSource(); src.buffer = buf;
  const f = c.createBiquadFilter(); f.type = 'highpass'; f.frequency.value = hp;
  const g = c.createGain(); g.gain.value = vol;
  src.connect(f); f.connect(g); g.connect(master);
  src.start(t0);
}

// ドレミ（ペンタトニック）でコンボが上がるほど音が上がる
const PENTA = [0, 2, 4, 7, 9];
const note = (n) => 523.25 * 2 ** (n / 12);

export const sfx = {
  /** 正しいキー */
  key(combo = 0) {
    const step = Math.min(combo, 24);
    const n = PENTA[step % 5] + 12 * Math.floor(step / 5) * 0.5;
    noise({ dur: 0.018, vol: 0.12, hp: 3500 });
    tone(note(n), { dur: 0.06, type: 'triangle', vol: 0.18 });
  },
  miss() {
    tone(180, { dur: 0.14, type: 'square', vol: 0.08, slide: 0.7 });
  },
  word() {
    tone(note(7), { dur: 0.09, type: 'triangle', vol: 0.22 });
    tone(note(12), { at: 0.07, dur: 0.16, type: 'triangle', vol: 0.22 });
  },
  combo(level) {
    [0, 4, 7, 12].forEach((n, i) => tone(note(n + level), { at: i * 0.05, dur: 0.12, type: 'sine', vol: 0.18 }));
  },
  count(last = false) { tone(last ? 880 : 440, { dur: last ? 0.3 : 0.12, type: 'sine', vol: 0.3 }); },
  lose() { tone(330, { dur: 0.25, type: 'sawtooth', vol: 0.08, slide: 0.5 }); },
  finish() {
    [0, 4, 7, 12, 16].forEach((n, i) => tone(note(n), { at: i * 0.08, dur: 0.22, type: 'triangle', vol: 0.22 }));
  },
  best() {
    [0, 7, 12, 16, 19, 24].forEach((n, i) => tone(note(n), { at: i * 0.07, dur: 0.3, type: 'sine', vol: 0.2 }));
  },
  stamp() { tone(note(12), { dur: 0.08, type: 'square', vol: 0.08 }); noise({ at: 0.02, dur: 0.06, vol: 0.2, hp: 800 }); },
  click() { tone(note(9), { dur: 0.04, type: 'sine', vol: 0.12 }); },
};

/** 最初の操作で AudioContext を起こす（自動再生ポリシー対策） */
export function unlockAudio() {
  const go = () => { ac(); removeEventListener('pointerdown', go); removeEventListener('keydown', go); };
  addEventListener('pointerdown', go, { once: true });
  addEventListener('keydown', go, { once: true });
}
