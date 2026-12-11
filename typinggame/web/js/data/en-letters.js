// アルファベットと数字（1文字ずつ）。c: 'lower' | 'upper' | 'digit'
const NAMES = ['エー', 'ビー', 'シー', 'ディー', 'イー', 'エフ', 'ジー', 'エイチ', 'アイ', 'ジェー', 'ケー', 'エル', 'エム',
  'エヌ', 'オー', 'ピー', 'キュー', 'アール', 'エス', 'ティー', 'ユー', 'ブイ', 'ダブリュー', 'エックス', 'ワイ', 'ゼット'];
const DIGITS = ['ゼロ', 'いち', 'に', 'さん', 'よん', 'ご', 'ろく', 'なな', 'はち', 'きゅう'];
const letters = [];
NAMES.forEach((m, i) => letters.push({ w: String.fromCharCode(97 + i), m: m + '（小文字）', c: 'lower', d: 1 }));
NAMES.forEach((m, i) => letters.push({ w: String.fromCharCode(65 + i), m: m + '（大文字）', c: 'upper', d: 2 }));
DIGITS.forEach((m, i) => letters.push({ w: String(i), m, c: 'digit', d: 1 }));
export default letters;
