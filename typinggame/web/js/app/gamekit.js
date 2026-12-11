// ゲーム画面で共通の部品：カウントダウン・一時停止・IME のおしらせ・HUD の数字。
import { h, sleep, reducedMotion } from './dom.js';
import { sfx } from './audio.js';
import { t } from './text.js';
import { icon } from './mascot.js';
import { button } from './ui.js';

/** 3・2・1・スタート！ */
export async function countdown(stage, { from = 3 } = {}) {
  const ov = h('div.overlay.overlay-count', { 'aria-live': 'assertive' });
  stage.appendChild(ov);
  for (let i = from; i >= 1; i--) {
    ov.replaceChildren(h('span.count-num', String(i)));
    sfx.count(false);
    await sleep(reducedMotion() ? 500 : 700);
  }
  ov.replaceChildren(h('span.count-num.count-go', t('スタート！', 'スタート！')));
  sfx.count(true);
  await sleep(380);
  ov.remove();
}

/** IME（日本語入力）オンのおしらせ */
export function createImeHint() {
  const el = h('div.ime-hint', { role: 'alert', hidden: true },
    icon('key', 22),
    h('div',
      h('strong', t('えいすう にゅうりょく に してね', '英数入力に切り替えてください')),
      h('span', t('「英数」キー か「半角/全角」キーを おしてね', '「英数」キー または「半角/全角」キーを押してください')),
    ),
  );
  let timer = 0;
  return {
    el,
    show() { el.hidden = false; clearTimeout(timer); timer = setTimeout(() => { el.hidden = true; }, 4500); },
    hide() { el.hidden = true; },
  };
}

/** 一時停止の画面 */
export function createPause({ onResume, onQuit }) {
  const el = h('div.overlay.overlay-pause', { hidden: true, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'pause-title' },
    h('div.pause-card',
      h('h2#pause-title', t('ひとやすみ', '一時停止')),
      h('p.muted', t('スペースキーで つづきから あそべるよ', 'スペースキーで再開できます')),
      h('div.row.center-row',
        button(t('つづける', '再開する'), { kind: 'primary', icon: 'play', onclick: () => onResume() }),
        button(t('やめる', 'やめる'), { kind: 'ghost', onclick: () => onQuit() }),
      ),
    ),
  );
  return {
    el,
    get open() { return !el.hidden; },
    show() { el.hidden = false; el.querySelector('.btn-primary')?.focus(); },
    hide() { el.hidden = true; },
  };
}

/** HUD の数字の箱 */
export function stat(label, value = '0', cls = '') {
  const v = h('span.hud-v.num', value);
  const el = h('div.hud-stat' + (cls ? '.' + cls : ''), h('span.hud-l', label), v);
  return { el, set(x) { if (v.textContent !== String(x)) v.textContent = String(x); } };
}

/** 画面がかくれたら止める */
export function watchBlur(onBlur) {
  const vis = () => { if (document.hidden) onBlur(); };
  addEventListener('blur', onBlur);
  document.addEventListener('visibilitychange', vis);
  return () => { removeEventListener('blur', onBlur); document.removeEventListener('visibilitychange', vis); };
}

/** ゲーム中は印字キーでスクロール等をさせない */
export function swallow(e) {
  if (e.key === ' ' || e.key === "'" || e.key === '/' || e.key === 'Backspace') e.preventDefault();
}
