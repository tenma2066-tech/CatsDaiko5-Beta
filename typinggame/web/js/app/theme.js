// テーマ：学年で自動（小1〜3 ポップ・小4〜6 スタンダード・中学〜 スタイリッシュ）＋設定で上書き。
import { get, subscribe } from './store.js';
import { applyGlass } from './glass.js';

export const THEMES = [
  { id: 'auto', kana: 'じどう', normal: '自動' },
  { id: 'pop', kana: 'ポップ', normal: 'ポップ' },
  { id: 'std', kana: 'スタンダード', normal: 'スタンダード' },
  { id: 'sty', kana: 'スタイリッシュ', normal: 'スタイリッシュ' },
];

export function themeForGrade(g) {
  if (g >= 1 && g <= 3) return 'pop';
  if (g >= 4 && g <= 6) return 'std';
  if (g >= 7) return 'sty';
  return 'std';
}

const mq = (() => { try { return matchMedia('(prefers-color-scheme: dark)'); } catch { return null; } })();

export function resolve(save = get()) {
  const st = save.settings;
  const theme = st.theme === 'auto' ? themeForGrade(save.profile.grade) : st.theme;
  let scheme = st.scheme;
  if (scheme === 'auto') {
    // スタイリッシュはもともと暗い。それ以外は端末の設定に合わせる。
    scheme = theme === 'sty' ? 'dark' : (mq && mq.matches ? 'dark' : 'light');
  }
  return { theme, scheme };
}

export function apply(save = get()) {
  const root = document.documentElement;
  const { theme, scheme } = resolve(save);
  const st = save.settings;
  root.dataset.theme = theme;
  root.dataset.scheme = scheme;
  root.dataset.fs = st.fontSize || 'm';
  root.dataset.contrast = st.contrast ? 'high' : 'normal';
  root.dataset.motion = st.motion === false ? 'off' : 'on';
  root.dataset.kid = save.profile.grade >= 1 && save.profile.grade <= 3 ? '1' : '0';
  root.style.colorScheme = scheme;
  applyGlass(save);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = getComputedStyle(root).getPropertyValue('--bg').trim() || '#fff';
}

export function initTheme() {
  apply();
  subscribe(apply);
  if (mq) mq.addEventListener?.('change', () => apply());
}
