// 画面の文言。小1〜3 はひらがな中心、小4 以上はふつうの表記。
import { get } from './store.js';

export const GRADES = [
  { g: 1, label: '小1', kid: 'しょう1', long: '小学1年生', kidLong: 'しょうがく 1ねんせい' },
  { g: 2, label: '小2', kid: 'しょう2', long: '小学2年生', kidLong: 'しょうがく 2ねんせい' },
  { g: 3, label: '小3', kid: 'しょう3', long: '小学3年生', kidLong: 'しょうがく 3ねんせい' },
  { g: 4, label: '小4', kid: '小4', long: '小学4年生', kidLong: '小学4年生' },
  { g: 5, label: '小5', kid: '小5', long: '小学5年生', kidLong: '小学5年生' },
  { g: 6, label: '小6', kid: '小6', long: '小学6年生', kidLong: '小学6年生' },
  { g: 7, label: '中学〜', kid: '中学〜', long: '中学生以上', kidLong: '中学生以上' },
];

export function gradeLabel(g, long = false) {
  const x = GRADES.find(v => v.g === Number(g));
  if (!x) return long ? '学年なし' : '―';
  return long ? x.long : x.label;
}

export function isKid(grade) {
  const g = grade ?? get().profile.grade;
  return g >= 1 && g <= 3;
}

/** t('ひらがな', '漢字まじり') — 学年に合わせて選ぶ */
export function t(kana, normal) {
  return isKid() || normal == null ? kana : normal;
}

export const MODES = {
  practice: { icon: 'leaf', kana: 'れんしゅう', normal: '練習', desc: ['じかん せいげん なし。ゆびの ガイドつき', '時間制限なし。指のガイドつき'] },
  timeattack: { icon: 'clock', kana: 'タイムアタック', normal: 'タイムアタック', desc: ['60びょうで なんもじ うてるかな？', '60秒で何文字打てるか挑戦'] },
  falling: { icon: 'drop', kana: 'おちもの', normal: 'おちもの', desc: ['おちてくる ことばを うって けそう', '落ちてくる言葉を打って消そう'] },
  weak: { icon: 'target', kana: 'にがてキー とっくん', normal: '苦手キー特訓', desc: ['まちがえやすい キーを とっくん', 'ミスしやすいキーを集中練習'] },
  lesson: { icon: 'book', kana: 'レッスン', normal: 'レッスン', desc: ['ホームポジションから じゅんばんに', 'ホームポジションから順番に'] },
  battle: { icon: 'flag', kana: 'たいせん', normal: '対戦', desc: ['ともだちや CPU と きょうそう', '友だちや CPU と競争'] },
  rpg: { icon: 'sword', kana: 'タイピングRPG', normal: 'タイピングRPG', desc: ['ことばで こうげき！ ぼうけんの たび', '言葉で攻撃！ 冒険の旅'] },
  shiritori: { icon: 'chain', kana: 'しりとり', normal: 'しりとりタイピング', desc: ['3つから えらんで つなげよう', '3つの候補から選んでつなげる'] },
};

export function modeName(id) { const m = MODES[id]; return m ? t(m.kana, m.normal) : id; }
export function modeDesc(id) { const m = MODES[id]; return m ? t(m.desc[0], m.desc[1]) : ''; }
