// ローマ字エンジン（js/engine/romaji.js）の窓口。表記の好み（ヘボン式／訓令式）を設定から反映する。
import * as romaji from '../engine/romaji.js';
import { get, subscribe } from './store.js';

const ASCII = /^[\x20-\x7e]+$/;
export const isAscii = (s) => ASCII.test(s);

export async function loadEngine() {
  const apply = () => { try { romaji.setPreferredStyle(get().settings.style === 'kunrei' ? 'kunrei' : 'hepburn'); } catch { /* 古いエンジン */ } };
  apply();
  subscribe(apply);
  return romaji;
}

export function engine() { return romaji; }

/** 出題を matcher にする。英字だけならそのまま英語として扱う */
export function matcherFor(item, lang) {
  if (lang === 'en' || ASCII.test(item.k)) return romaji.createEnMatcher(item.k);
  return romaji.createJaMatcher(item.k);
}

/** かな → ローマ字（おすすめ表記）。打てない文字が入っていれば null */
export function toRomaji(kana) {
  try { return romaji.toRomaji ? romaji.toRomaji(kana) : romaji.createJaMatcher(kana).rest; } catch { return null; }
}
