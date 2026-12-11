// 見た目の気持ちよさ：はじける粒・コンボ表示。動きを減らす設定では出さない。
import { h, reducedMotion } from './dom.js';

let layer = null;
function getLayer() {
  if (!layer || !layer.isConnected) {
    layer = h('div.fx-layer', { 'aria-hidden': 'true' });
    document.body.appendChild(layer);
  }
  return layer;
}

/** el の中心（または x,y）から粒をはじけさせる */
export function burst(target, { n = 12, spread = 70, colors } = {}) {
  if (reducedMotion()) return;
  let x, y;
  if (target instanceof Element) {
    const r = target.getBoundingClientRect();
    x = r.left + r.width / 2; y = r.top + r.height / 2;
  } else ({ x, y } = target);
  const L = getLayer();
  const cs = colors || ['var(--accent)', 'var(--accent-2)', 'var(--accent-3)', 'var(--good)'];
  for (let i = 0; i < n; i++) {
    const a = (Math.PI * 2 * i) / n + Math.random() * 0.5;
    const d = spread * (0.55 + Math.random() * 0.6);
    const s = 5 + Math.random() * 7;
    const p = h('span.fx-p', {
      style: {
        left: x + 'px', top: y + 'px', width: s + 'px', height: s + 'px',
        background: cs[i % cs.length],
        borderRadius: i % 3 === 0 ? '2px' : '50%',
      },
    });
    p.style.setProperty('--dx', Math.cos(a) * d + 'px');
    p.style.setProperty('--dy', Math.sin(a) * d - 20 + 'px');
    p.style.setProperty('--rot', (Math.random() * 360 | 0) + 'deg');
    L.appendChild(p);
    setTimeout(() => p.remove(), 750);
  }
}

/** 「+10」「コンボ!」などの浮かぶ文字 */
export function floatText(target, text, cls = '') {
  if (reducedMotion()) return;
  const r = target.getBoundingClientRect();
  const el = h('span.fx-float' + (cls ? '.' + cls : ''), { style: { left: r.left + r.width / 2 + 'px', top: r.top + 'px' } }, text);
  getLayer().appendChild(el);
  setTimeout(() => el.remove(), 900);
}

/** 要素をぷるっとさせる */
export function bump(el, cls = 'is-bump') {
  if (!el || reducedMotion()) return;
  el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls);
}

/** 紙ふぶき（結果・新記録） */
export function confetti(n = 60) {
  if (reducedMotion()) return;
  const L = getLayer();
  const cs = ['var(--accent)', 'var(--accent-2)', 'var(--accent-3)', 'var(--good)', 'var(--warn)'];
  for (let i = 0; i < n; i++) {
    const p = h('span.fx-conf', {
      style: {
        left: Math.random() * 100 + 'vw', background: cs[i % cs.length],
        animationDelay: Math.random() * 0.6 + 's', animationDuration: 1.6 + Math.random() * 1.4 + 's',
      },
    });
    p.style.setProperty('--sway', (Math.random() * 120 - 60) + 'px');
    L.appendChild(p);
    setTimeout(() => p.remove(), 3800);
  }
}
