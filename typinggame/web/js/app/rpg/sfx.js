// RPG とミニゲーム用の効果音（WebAudio でその場で合成。音声ファイル・既存の曲は使わない）。
import { get } from '../store.js';

let ctx = null, master = null;
function ac() {
  if (!get().settings.sound) return null;
  try {
    if (!ctx) {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return null;
      ctx = new C(); master = ctx.createGain(); master.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') ctx.resume();
    master.gain.value = 0.35 * (get().settings.volume ?? 0.7);
    return ctx;
  } catch { return null; }
}
function tone(freq, { at = 0, dur = 0.1, type = 'sine', vol = 0.3, slide = 0 } = {}) {
  const c = ac(); if (!c) return;
  const t0 = c.currentTime + at;
  const o = c.createOscillator(), g = c.createGain();
  o.type = type; o.frequency.setValueAtTime(freq, t0);
  if (slide) o.frequency.exponentialRampToValueAtTime(Math.max(30, freq * slide), t0 + dur);
  g.gain.setValueAtTime(0.0001, t0);
  g.gain.exponentialRampToValueAtTime(vol, t0 + 0.005);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g); g.connect(master); o.start(t0); o.stop(t0 + dur + 0.02);
}
function noise({ at = 0, dur = 0.12, vol = 0.3, hp = 600, lp = 0 } = {}) {
  const c = ac(); if (!c) return;
  const t0 = c.currentTime + at;
  const len = Math.max(1, Math.floor(c.sampleRate * dur));
  const buf = c.createBuffer(1, len, c.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len) ** 1.5;
  const src = c.createBufferSource(); src.buffer = buf;
  let node = src;
  const f = c.createBiquadFilter(); f.type = 'highpass'; f.frequency.value = hp; node.connect(f); node = f;
  if (lp) { const l = c.createBiquadFilter(); l.type = 'lowpass'; l.frequency.value = lp; node.connect(l); node = l; }
  const g = c.createGain(); g.gain.value = vol; node.connect(g); g.connect(master);
  src.start(t0);
}
const note = (n) => 523.25 * 2 ** (n / 12);

export const rsfx = {
  slash(power = 1) { noise({ dur: 0.12, vol: 0.25, hp: 1800 }); tone(880 * power, { dur: 0.12, type: 'triangle', vol: 0.16, slide: 0.5 }); },
  crit() { noise({ dur: 0.18, vol: 0.3, hp: 1200 }); [12, 16, 19].forEach((n, i) => tone(note(n), { at: i * 0.04, dur: 0.12, type: 'square', vol: 0.07 })); },
  hurt() { noise({ dur: 0.2, vol: 0.35, hp: 120, lp: 900 }); tone(200, { dur: 0.22, type: 'sawtooth', vol: 0.08, slide: 0.5 }); },
  block() { tone(1200, { dur: 0.15, type: 'sine', vol: 0.2 }); tone(1800, { at: 0.03, dur: 0.2, type: 'sine', vol: 0.12 }); },
  heal() { [0, 4, 7, 12].forEach((n, i) => tone(note(n + 7), { at: i * 0.06, dur: 0.2, type: 'sine', vol: 0.16 })); },
  barrier() { tone(300, { dur: 0.35, type: 'triangle', vol: 0.14, slide: 2 }); tone(450, { at: 0.08, dur: 0.3, type: 'sine', vol: 0.1, slide: 2 }); },
  breakIt() { noise({ dur: 0.3, vol: 0.35, hp: 2500 }); [19, 16, 12, 7].forEach((n, i) => tone(note(n), { at: i * 0.04, dur: 0.1, type: 'triangle', vol: 0.12 })); },
  charge() { tone(140, { dur: 0.6, type: 'sawtooth', vol: 0.06, slide: 2.2 }); },
  defeat() { [12, 7, 4, 0, -5].forEach((n, i) => tone(note(n), { at: i * 0.06, dur: 0.12, type: 'square', vol: 0.06 })); noise({ at: 0.1, dur: 0.3, vol: 0.15, hp: 400 }); },
  levelUp() { [0, 4, 7, 12, 7, 12, 16].forEach((n, i) => tone(note(n), { at: i * 0.07, dur: 0.16, type: 'square', vol: 0.07 })); },
  win() { [0, 4, 7, 12, 16, 19, 24].forEach((n, i) => tone(note(n), { at: i * 0.08, dur: 0.25, type: 'triangle', vol: 0.18 })); },
  lose() { [7, 5, 3, 0].forEach((n, i) => tone(note(n - 12), { at: i * 0.18, dur: 0.3, type: 'triangle', vol: 0.15 })); },
  item() { tone(note(12), { dur: 0.08, type: 'square', vol: 0.08 }); tone(note(19), { at: 0.07, dur: 0.14, type: 'square', vol: 0.08 }); },
  cpu() { tone(note(-5), { dur: 0.05, type: 'sine', vol: 0.08 }); },
  chain(n) { tone(note(Math.min(24, n)), { dur: 0.1, type: 'triangle', vol: 0.15 }); tone(note(Math.min(24, n) + 7), { at: 0.06, dur: 0.12, type: 'triangle', vol: 0.12 }); },
  tick() { tone(1000, { dur: 0.03, type: 'sine', vol: 0.08 }); },
};
