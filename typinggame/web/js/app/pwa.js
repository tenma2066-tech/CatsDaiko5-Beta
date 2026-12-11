// オフライン対応（Service Worker）の登録と「あたらしい バージョンが あります」のおしらせ。
// https か localhost のときだけ動かす（それ以外ではブラウザが受け付けない）。
import { h } from './dom.js';
import { t } from './text.js';
import { icon } from './mascot.js';

let shown = false, requested = false;

export function canUseSW() {
  try {
    return 'serviceWorker' in navigator && (location.protocol === 'https:' || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname));
  } catch { return false; }
}

/** 新しい版の SW が待っているときに出すおしらせ（押すと切りかえて読みこみなおす） */
export function showUpdate(worker) {
  if (shown || !worker) return;
  shown = true;
  const bar = h('div.pwa-update', { role: 'status', 'aria-live': 'polite' },
    icon('star', 20),
    h('span.pwa-update-text', t('あたらしい バージョンが あります', '新しいバージョンがあります')),
    h('button.btn.btn-primary.btn-sm.pwa-update-go', {
      type: 'button',
      onclick: () => { requested = true; bar.querySelector('button').disabled = true; worker.postMessage({ type: 'skip-waiting' }); },
    }, t('こうしん', '更新')),
    h('button.btn-icon.pwa-update-x', { type: 'button', 'aria-label': t('とじる', '閉じる'), onclick: () => bar.remove() }, icon('x', 18)),
  );
  document.body.appendChild(bar);
}

export function initPWA() {
  if (!canUseSW()) return;
  let reloading = false;
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    // 「こうしん」を押したときだけ読みこみなおす（はじめて入ったときは そのまま）
    if (!requested || reloading) return;
    reloading = true;
    location.reload();
  });
  const start = async () => {
    try {
      const reg = await navigator.serviceWorker.register('sw.js', { scope: './' });
      if (reg.waiting && navigator.serviceWorker.controller) showUpdate(reg.waiting);
      reg.addEventListener('updatefound', () => {
        const w = reg.installing;
        if (!w) return;
        w.addEventListener('statechange', () => {
          if (w.state === 'installed' && navigator.serviceWorker.controller) showUpdate(w);
        });
      });
      // 開きっぱなしでも、ときどき新しい版を確かめる
      setInterval(() => { if (navigator.onLine !== false) reg.update().catch(() => {}); }, 60 * 60 * 1000);
    } catch (e) { console.warn('sw register failed', e?.message); }
  };
  if (document.readyState === 'complete') start(); else addEventListener('load', start, { once: true });
}
