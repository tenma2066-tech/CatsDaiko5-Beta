/* ==========================================================================
 * FX — パーティクル・紙吹雪・浮き文字（入力の邪魔をしない軽量演出）
 *  低品質モード / アニメーション軽減 では自動的に抑制。画面非表示中は停止。
 * ========================================================================== */
const FX = (() => {
  'use strict';
  let canvas = null, g = null, parts = [], running = false, level = 'high', w = 0, h = 0, dpr = 1;
  const POOL = 220;
  function init(c) {
    canvas = c; g = c.getContext('2d');
    resize();
    window.addEventListener('resize', resize);
  }
  function resize() {
    if (!canvas) return;
    dpr = Math.min(2, window.devicePixelRatio || 1);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = Math.round(w * (level === 'low' ? 0.5 : dpr) * 1); canvas.height = Math.round(h * (level === 'low' ? 0.5 : dpr));
    g.setTransform(canvas.width / w, 0, 0, canvas.height / h, 0, 0);
  }
  /** level: 'high' | 'low' | 'off' */
  function setLevel(l) { level = l; resize(); if (l === 'off') parts.length = 0; }
  function loop() {
    if (!running) return;
    g.clearRect(0, 0, w, h);
    for (let i = parts.length - 1; i >= 0; i--) {
      const p = parts[i];
      p.life -= 1; p.x += p.vx; p.y += p.vy; p.vy += p.gr; p.vx *= 0.985; p.rot += p.vr;
      if (p.life <= 0 || p.y > h + 40) { parts[i] = parts[parts.length - 1]; parts.pop(); continue; }
      const a = Math.min(1, p.life / 25);
      g.globalAlpha = a; g.fillStyle = p.c;
      if (p.shape === 'rect') { g.save(); g.translate(p.x, p.y); g.rotate(p.rot); g.fillRect(-p.s, -p.s / 2, p.s * 2, p.s); g.restore(); }
      else if (p.shape === 'star') { drawStar(p.x, p.y, p.s, p.rot); }
      else { g.beginPath(); g.arc(p.x, p.y, p.s, 0, Math.PI * 2); g.fill(); }
    }
    g.globalAlpha = 1;
    if (parts.length) requestAnimationFrame(loop); else { running = false; g.clearRect(0, 0, w, h); }
  }
  function drawStar(x, y, r, rot) {
    g.beginPath();
    for (let i = 0; i < 10; i++) { const rr = i % 2 ? r * 0.45 : r; const a = rot + i * Math.PI / 5; g.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr); }
    g.closePath(); g.fill();
  }
  function add(p) { if (parts.length >= POOL) return; parts.push(p); if (!running && !document.hidden) { running = true; requestAnimationFrame(loop); } }
  const COLORS = ['#FF7A59', '#FFC93C', '#3CC8A8', '#5AA9FF', '#A98CF0', '#FF8FB1'];

  function burst(x, y, n = 10, colors = COLORS, shape = 'dot') {
    if (level === 'off' || !canvas) return;
    if (level === 'low') n = Math.ceil(n / 3);
    for (let i = 0; i < n; i++) {
      const a = Math.random() * Math.PI * 2, sp = 1.5 + Math.random() * 3.5;
      add({ x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp - 1.5, gr: 0.12, life: 30 + Math.random() * 20, s: 2 + Math.random() * 3.5, c: colors[i % colors.length], shape, rot: 0, vr: 0.1 });
    }
  }
  function confetti(n = 80) {
    if (level === 'off' || !canvas) return;
    if (level === 'low') n = 20;
    for (let i = 0; i < n; i++) add({ x: Math.random() * w, y: -20 - Math.random() * h * 0.3, vx: (Math.random() - 0.5) * 2, vy: 2 + Math.random() * 2.5, gr: 0.03, life: 140 + Math.random() * 60, s: 4 + Math.random() * 3, c: COLORS[i % COLORS.length], shape: 'rect', rot: Math.random() * 6, vr: (Math.random() - 0.5) * 0.2 });
  }
  function stars(x, y, n = 6) { burst(x, y, n, ['#FFD84D', '#FFF1A8'], 'star'); }
  /** 浮き上がる文字（「+10」「コンボ！」）。DOMで描画し 1秒後に削除 */
  function floatText(host, text, x, y, cls = '') {
    if (!host || level === 'off') return;
    const n = Util.el('div', { class: 'float-text ' + cls, text, 'aria-hidden': 'true' });
    n.style.left = x + 'px'; n.style.top = y + 'px';
    host.appendChild(n);
    setTimeout(() => n.remove(), 1000);
  }
  function shake(node) {
    if (!node || level === 'off') return;
    node.classList.remove('shake'); void node.offsetWidth; node.classList.add('shake');
  }
  function centerOf(node) { const r = node.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }
  return { init, setLevel, burst, confetti, stars, floatText, shake, centerOf, resize, get level() { return level; } };
})();
