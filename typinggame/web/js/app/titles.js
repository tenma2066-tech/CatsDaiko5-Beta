// しょうごう（称号）。はやさだけでなく、こつこつ・ていねい・早起き などの がんばりも みとめる。
//   save.titles = { id: とった時刻 }、save.titleSel = 'えらんだ id'（'' はなし）
import { get } from './store.js';
import { t } from './text.js';
import { prog, streaks, totalMinutes } from './progress.js';

const bestCpm = (s) => Math.max(0, ...Object.values(s.stats?.best || {}).map(v => Number(v?.cpm) || 0));

// tier: 1 ふつう / 2 すごい / 3 とても すごい（色だけに使う）
export const TITLES = [
  { id: 'hello', tier: 1, kana: 'はじめの いっぽ', normal: 'はじめの一歩', how: ['はじめて あそぶ', '初めて遊ぶ'], ok: (s) => s.stats.plays >= 1 },
  { id: 'steady', tier: 1, kana: 'こつこつ', normal: 'こつこつ', how: ['5にち あそぶ', '5日遊ぶ'], ok: (s, c) => c.st.total >= 5 },
  { id: 'streak3', tier: 1, kana: 'まいにち タイパー', normal: '毎日タイパー', how: ['3にち つづけて あそぶ', '3日続けて遊ぶ'], ok: (s, c) => c.st.best >= 3 },
  { id: 'streak7', tier: 2, kana: 'いっしゅうかん マスター', normal: '1週間マスター', how: ['7にち つづけて あそぶ', '7日続けて遊ぶ'], ok: (s, c) => c.st.best >= 7 },
  { id: 'streak30', tier: 3, kana: 'つづける てんさい', normal: '継続の天才', how: ['30にち つづけて あそぶ', '30日続けて遊ぶ'], ok: (s, c) => c.st.best >= 30 },
  { id: 'nomiss', tier: 2, kana: 'ミスなし めいじん', normal: 'ミスなし名人', how: ['ミス 0 で 5かい おわる', 'ミス0を5回'], ok: (s, c) => c.p.perfect >= 5 },
  { id: 'careful', tier: 1, kana: 'ていねい さん', normal: 'ていねいさん', how: ['せいかく 98% いじょうを 10かい', '正確さ98%以上を10回'], ok: (s, c) => c.p.acc98 >= 10 },
  { id: 'early', tier: 1, kana: 'はやおき', normal: '早起き', how: ['あさ 8じ までに 3かい あそぶ', '朝8時までに3回遊ぶ'], ok: (s, c) => c.p.early >= 3 },
  { id: 'english', tier: 1, kana: 'えいご ファン', normal: '英語ファン', how: ['えいごで 10かい あそぶ', '英語で10回遊ぶ'], ok: (s, c) => c.p.en >= 10 },
  { id: 'ears', tier: 2, kana: 'きく ちから', normal: 'リスニング名人', how: ['リスニングを 5かい', 'リスニングを5回'], ok: (s, c) => c.p.listen >= 5 },
  { id: 'weak', tier: 2, kana: 'にがて こくふく', normal: '苦手克服', how: ['にがてキー とっくんを 5かい', '苦手キー特訓を5回'], ok: (s) => (s.stats.modes?.weak || 0) >= 5 },
  { id: 'lesson', tier: 2, kana: 'レッスン はかせ', normal: 'レッスン博士', how: ['レッスンを 10こ クリア', 'レッスンを10個クリア'], ok: (s) => Object.keys(s.stats.lessons || {}).length >= 10 },
  { id: 'romaji', tier: 1, kana: 'ローマじ たんけんか', normal: 'ローマ字探検家', how: ['ローマじひょうから 3かい れんしゅう', 'ローマ字表から3回練習'], ok: (s, c) => c.p.row >= 3 },
  { id: 'maker', tier: 1, kana: 'もんだい クリエイター', normal: '問題クリエイター', how: ['じぶんの もんだいで 3かい あそぶ', '自分の問題で3回遊ぶ'], ok: (s, c) => c.p.mine >= 3 },
  { id: 'falling', tier: 1, kana: 'おちもの キャッチャー', normal: 'おちものキャッチャー', how: ['おちものを 10かい', 'おちものを10回'], ok: (s) => (s.stats.modes?.falling || 0) >= 10 },
  { id: 'combo', tier: 2, kana: 'コンボ キング', normal: 'コンボキング', how: ['100 コンボ', '100コンボ'], ok: (s) => s.stats.maxCombo >= 100 },
  { id: 'k1', tier: 1, kana: '1000 うち', normal: '1000打', how: ['ぜんぶで 1000かい うつ', '合計1000打'], ok: (s) => s.stats.keys >= 1000 },
  { id: 'k10', tier: 2, kana: '1まん うち', normal: '1万打', how: ['ぜんぶで 10000かい うつ', '合計1万打'], ok: (s) => s.stats.keys >= 10000 },
  { id: 'k100', tier: 3, kana: '10まん うち', normal: '10万打', how: ['ぜんぶで 100000かい うつ', '合計10万打'], ok: (s) => s.stats.keys >= 100000 },
  { id: 'min60', tier: 1, kana: 'がんばりや', normal: 'がんばり屋', how: ['ぜんぶで 60ぷん れんしゅう', '合計60分練習'], ok: (s, c) => c.min >= 60 },
  { id: 'min600', tier: 3, kana: 'れんしゅうの おに', normal: '練習の鬼', how: ['ぜんぶで 10じかん れんしゅう', '合計10時間練習'], ok: (s, c) => c.min >= 600 },
  { id: 'fast', tier: 2, kana: 'はやうち', normal: '速打ち', how: ['1ぷん 100うち いじょう', '1分100打以上'], ok: (s) => bestCpm(s) >= 100 },
  { id: 'thunder', tier: 3, kana: 'いなずま', normal: '稲妻', how: ['1ぷん 200うち いじょう', '1分200打以上'], ok: (s) => bestCpm(s) >= 200 },
  { id: 'friend', tier: 1, kana: 'たいせん なかま', normal: '対戦仲間', how: ['たいせんを 5かい', '対戦を5回'], ok: (s) => (s.stats.battle?.plays || 0) >= 5 },
  { id: 'champ', tier: 3, kana: 'チャンピオン', normal: 'チャンピオン', how: ['たいせんで 3かい 1い', '対戦で3回1位'], ok: (s) => (s.stats.battle?.wins || 0) >= 3 },
  { id: 'fashion', tier: 1, kana: 'おしゃれさん', normal: 'おしゃれさん', how: ['キーピーを きせかえる', 'キーピーを着せ替える'], ok: (s) => !!(s.look && Object.values(s.look).some(Boolean)) },
];
const BY_ID = new Map(TITLES.map(x => [x.id, x]));
export const titleById = (id) => BY_ID.get(id) || null;
export const titleName = (x) => (x ? t(x.kana, x.normal) : '');

export function ownedTitles(s = get()) {
  const o = s.titles && typeof s.titles === 'object' && !Array.isArray(s.titles) ? s.titles : {};
  return TITLES.filter(x => o[x.id]);
}

/** えらんでいる しょうごう（もっていないものは出さない） */
export function selectedTitle(s = get()) {
  const x = titleById(s.titleSel);
  const o = s.titles && typeof s.titles === 'object' ? s.titles : {};
  return x && o[x.id] ? x : null;
}

/** 条件をみたした新しい しょうごうを s.titles に入れる。戻り値は新しい id の配列 */
export function grantTitles(s) {
  if (!s.titles || typeof s.titles !== 'object' || Array.isArray(s.titles)) s.titles = {};
  const c = { p: prog(s), st: streaks(s), min: totalMinutes(s) };
  const out = [];
  for (const x of TITLES) {
    if (s.titles[x.id]) continue;
    let ok = false;
    try { ok = !!x.ok(s, c); } catch { ok = false; }
    if (ok) { s.titles[x.id] = Date.now(); out.push(x.id); }
  }
  // はじめての しょうごうは じどうで えらぶ
  if (out.length && !titleById(s.titleSel)) s.titleSel = out[0];
  return out;
}
