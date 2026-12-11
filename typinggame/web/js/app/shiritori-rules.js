// しりとりの きまり（画面に依存しない。node のテストからも読める）。
export const SMALL = { ぁ: 'あ', ぃ: 'い', ぅ: 'う', ぇ: 'え', ぉ: 'お', ゃ: 'や', ゅ: 'ゆ', ょ: 'よ', っ: 'つ', ゎ: 'わ', ゕ: 'か', ゖ: 'け' };

/** しりとりの「さいごの もじ」（小さい字は大きく・のばす音「ー」は前の字） */
export function lastKana(k) {
  const a = [...String(k)].filter(c => c !== 'ー');
  const c = a[a.length - 1] || '';
  return SMALL[c] || c;
}
export const firstKana = (k) => [...String(k)][0] || '';
export const endsN = (k) => lastKana(k) === 'ん';

/** はじめの もじに なれるか（小さい字・ー・ん・を は だめ） */
export function canStart(k) {
  const f = firstKana(k);
  return !!f && !SMALL[f] && f !== 'ー' && f !== 'ん' && f !== 'を';
}

/** 学年ごとの 1 ターンの じかん（秒） */
export function turnSeconds(grade) {
  const g = Math.max(1, Math.min(7, Number(grade) || 1));
  return [25, 20, 18, 15, 13, 12, 10][g - 1];
}
