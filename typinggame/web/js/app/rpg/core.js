// タイピングRPG の計算（画面に依存しない。node のテストからも読める）。
import { CHAPTERS, ENEMIES, stageId } from './story.js';

export const MAX_LV = 30;
export const MAX_ITEM = 9;

export const maxHp = (lv) => 40 + 8 * (lv - 1);
export const power = (lv) => 1 + 0.07 * (lv - 1);
export const expNext = (lv) => 20 + 12 * (lv - 1);

/** セーブの rpg 部分を整える（古い・壊れたセーブでも動くように） */
export function normRpg(r) {
  const o = r && typeof r === 'object' && !Array.isArray(r) ? r : {};
  const int = (v, lo, hi, d) => { const n = Math.floor(Number(v)); return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : d; };
  const stars = {};
  if (o.stars && typeof o.stars === 'object') for (const [k, v] of Object.entries(o.stars)) if (/^\d-\d$/.test(k)) stars[k] = int(v, 1, 3, 1);
  const seen = {};
  if (o.seen && typeof o.seen === 'object') for (const [k, v] of Object.entries(o.seen)) if (/^(in|out)\d$/.test(k) && v) seen[k] = 1;
  return {
    lv: int(o.lv, 1, MAX_LV, 1),
    exp: int(o.exp, 0, 1e7, 0),
    items: { heal: int(o.items?.heal, 0, MAX_ITEM, 1), shield: int(o.items?.shield, 0, MAX_ITEM, 1) },
    stars, seen,
    wins: int(o.wins, 0, 1e7, 0),
  };
}

/** EXP を足す。上がったレベルの数を返す */
export function gainExp(r, n) {
  let ups = 0;
  r.exp += Math.max(0, Math.round(n));
  while (r.lv < MAX_LV && r.exp >= expNext(r.lv)) { r.exp -= expNext(r.lv); r.lv++; ups++; }
  if (r.lv >= MAX_LV) r.exp = Math.min(r.exp, expNext(MAX_LV));
  return ups;
}

export const cleared = (r, id) => !!r.stars[id];

/** ステージに入れるか（前のステージ・前の章のボスをクリアしていれば） */
export function unlocked(r, chId, i) {
  if (i > 0) return cleared(r, stageId(chId, i - 1));
  if (chId === 1) return true;
  const prev = CHAPTERS.find(c => c.id === chId - 1);
  return !!prev && cleared(r, stageId(prev.id, prev.stages.length - 1));
}
export function chapterUnlocked(r, chId) { return unlocked(r, chId, 0); }
export function chapterDone(r, ch) { return cleared(r, stageId(ch.id, ch.stages.length - 1)); }

/** いま すすめる章（まだボスを たおしていない いちばん前の章） */
export function currentChapter(r) {
  for (const c of CHAPTERS) if (!chapterDone(r, c)) return chapterUnlocked(r, c.id) ? c.id : 1;
  return CHAPTERS[CHAPTERS.length - 1].id;
}

/** 学年ごとの てきの こうげき間隔（秒） */
export function baseInterval(grade) {
  const g = Math.max(1, Math.min(7, Number(grade) || 1));
  return [9, 8, 7, 6.5, 6, 5.5, 5][g - 1];
}

/** バリアことばの せいげん時間（秒）：学年＋ことばの長さ（打つキーの数） */
export function barrierTime(grade, keys) {
  const g = Math.max(1, Math.min(7, Number(grade) || 1));
  const perKey = [0.9, 0.75, 0.62, 0.52, 0.45, 0.4, 0.34][g - 1];
  return Math.round((2 + keys * perKey) * 10) / 10;
}

/** てきの つよさを作る */
export function makeEnemy(id, ch, grade) {
  const e = ENEMIES[id];
  const rec = ch.recLv;
  const boss = !!e.boss;
  const words = boss ? 8 + ch.id * 2 : 2 + Math.ceil(ch.id / 2);
  const hp = Math.round(words * 10 * power(rec));
  const interval = baseInterval(grade) * (1 - 0.05 * (ch.id - 1)) * (boss ? 0.95 : 1);
  const atk = Math.max(3, Math.round(maxHp(rec) * (boss ? 0.12 : 0.09)));
  const exp = boss ? 10 + ch.id * 20 : 5 + ch.id * 3;
  return { id, boss, name: e.name, art: e.art, lines: e.lines || null, patterns: e.patterns || [], hp, maxHp: hp, interval, atk, exp };
}

/**
 * 1 語うったときの ダメージ。
 * keys: その語で打ったキーの数 / avgKeys: 出題の平均 / miss: その語のミス / combo: いまのコンボ
 */
export function damage({ lv, keys, avgKeys, miss, combo }) {
  const lenF = Math.pow(Math.max(1, keys) / Math.max(1, avgKeys), 0.8);
  const accF = miss === 0 ? 1.2 : Math.max(0.5, 1 - 0.15 * miss);
  const comboF = 1 + Math.min(50, combo) / 100;
  const dmg = Math.max(1, Math.round(10 * power(lv) * lenF * accF * comboF));
  return { dmg, perfect: miss === 0, crit: miss === 0 && combo >= 30 };
}

/** ほし：クリア 1・正確さ 90% 以上で +1・HP を半分以上のこして +1 */
export function starsFor({ acc, hpLeft, hpMax }) {
  return 1 + (acc >= 0.9 ? 1 : 0) + (hpLeft / Math.max(1, hpMax) >= 0.5 ? 1 : 0);
}
