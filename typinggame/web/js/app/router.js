// 画面の切り替え（#/名前/引数）。各画面は { el, destroy?, onKey?, title? } を返す関数。
import { clear, reducedMotion } from './dom.js';

const routes = new Map();
let mount = null, cur = null, curName = '', building = '', pending = null, seq = 0;
const listeners = new Set();

export function route(name, loader) { routes.set(name, loader); }

export function current() { return curName; }
/** いま作っている（これから出る）画面の名前 */
export function buildingRoute() { return building || curName; }
export function onRoute(fn) { listeners.add(fn); return () => listeners.delete(fn); }

/** go('play', { mode: 'timeattack' }, state) — state はメモリだけで渡す（結果など） */
export function go(name, params = {}, state = null) {
  pending = state;
  const q = Object.entries(params).filter(([, v]) => v != null && v !== '').map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');
  const hash = '#/' + name + (q ? '?' + q : '');
  if (location.hash === hash) render(); else location.hash = hash;
}

export function back(fallback = 'menu') { go(fallback); }

function parse() {
  const m = /^#\/([\w-]+)(?:\?(.*))?$/.exec(location.hash || '');
  const params = {};
  if (m && m[2]) for (const part of m[2].split('&')) { const [k, v = ''] = part.split('='); params[decodeURIComponent(k)] = decodeURIComponent(v); }
  return { name: m ? m[1] : '', params };
}

export async function render() {
  const my = ++seq;
  let { name, params } = parse();
  if (!routes.has(name)) name = routes.has('_default') ? '_default' : [...routes.keys()][0];
  const state = pending; pending = null;
  let screen;
  try {
    const loader = routes.get(name);
    building = name;
    screen = await loader(params, state);
  } catch (e) {
    console.error(e);
    return;
  }
  if (my !== seq) { screen?.destroy?.(); return; }
  if (screen && screen.redirect) { go(screen.redirect.name, screen.redirect.params || {}, screen.redirect.state); return; }
  try { cur?.destroy?.(); } catch (e) { console.error(e); }
  cur = screen; curName = name;
  clear(mount);
  screen.el.classList.add('screen', 'screen-' + name);
  if (!reducedMotion()) screen.el.classList.add('screen-enter');
  mount.appendChild(screen.el);
  document.documentElement.dataset.screen = name;
  document.title = (screen.title ? screen.title + ' ｜ ' : '') + 'タイピングゲーム';
  window.scrollTo(0, 0);
  const focusTarget = screen.el.querySelector('[data-autofocus]') || screen.el.querySelector('h1, h2');
  if (focusTarget) { if (!focusTarget.hasAttribute('tabindex') && !/^(INPUT|BUTTON|SELECT|TEXTAREA)$/.test(focusTarget.tagName)) focusTarget.setAttribute('tabindex', '-1'); focusTarget.focus({ preventScroll: true }); }
  screen.onShow?.();
  listeners.forEach(f => f(name));
}

export function startRouter(el) {
  mount = el;
  addEventListener('hashchange', render);
  addEventListener('keydown', (e) => { if (cur?.onKey) cur.onKey(e); }, true);
  render();
}

export function currentScreen() { return cur; }
