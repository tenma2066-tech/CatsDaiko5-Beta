// ランク・バッジ・スタンプ。結果の記録もここ。
import { update, get } from './store.js';
import { todayKey } from './dom.js';
import { t } from './text.js';
import { trackRun } from './progress.js';
import { grantTitles } from './titles.js';
import { newlyUnlocked, stageFor } from './looks.js';

// 1分あたりの正打鍵（cpm）で決まるランク（名前はオリジナル）
export const RANKS = [
  { min: 0, id: 'seed', kana: 'たねっこ', normal: 'たねっこ', color: '#8BC34A' },
  { min: 30, id: 'sprout', kana: 'めばえ', normal: 'めばえ', color: '#4CAF50' },
  { min: 60, id: 'leaf', kana: 'ふたば ランナー', normal: 'ふたばランナー', color: '#26A69A' },
  { min: 100, id: 'wind', kana: 'かぜの キーライダー', normal: '風のキーライダー', color: '#29B6F6' },
  { min: 150, id: 'comet', kana: 'すいせい タイパー', normal: '彗星タイパー', color: '#5C6BC0' },
  { min: 210, id: 'thunder', kana: 'いなずま マエストロ', normal: '稲妻マエストロ', color: '#AB47BC' },
  { min: 280, id: 'galaxy', kana: 'ぎんがの キーマスター', normal: '銀河のキーマスター', color: '#EC407A' },
  { min: 360, id: 'legend', kana: 'でんせつの ゆびさき', normal: '伝説の指先', color: '#FFB300' },
];

export function rankFor(cpm) {
  let r = RANKS[0];
  for (const x of RANKS) if (cpm >= x.min) r = x;
  return r;
}
export const rankName = (r) => t(r.kana, r.normal);

export const BADGES = [
  { id: 'first', icon: 'star', kana: 'はじめの いっぽ', normal: 'はじめの一歩', how: ['はじめて あそぶ', '初めて遊ぶ'] },
  { id: 'combo30', icon: 'bolt', kana: 'コンボ 30', normal: 'コンボ30', how: ['30かい れんぞく せいかい', '30回連続正解'] },
  { id: 'combo100', icon: 'bolt', kana: 'コンボ 100', normal: 'コンボ100', how: ['100かい れんぞく せいかい', '100回連続正解'] },
  { id: 'perfect', icon: 'check', kana: 'ノーミス', normal: 'ノーミス', how: ['ミス 0 で 20もじ いじょう', 'ミス0で20文字以上'] },
  { id: 'cpm100', icon: 'medal', kana: 'はやうち 100', normal: '速打ち100', how: ['1ぷん 100うち', '1分100打'] },
  { id: 'cpm200', icon: 'medal', kana: 'はやうち 200', normal: '速打ち200', how: ['1ぷん 200うち', '1分200打'] },
  { id: 'cpm300', icon: 'trophy', kana: 'はやうち 300', normal: '速打ち300', how: ['1ぷん 300うち', '1分300打'] },
  { id: 'english', icon: 'globe', kana: 'えいごで GO', normal: '英語でGO', how: ['えいごで あそぶ', '英語で遊ぶ'] },
  { id: 'falling', icon: 'drop', kana: 'おちもの ハンター', normal: 'おちものハンター', how: ['おちもので 20こ けす', 'おちもので20個消す'] },
  { id: 'weak', icon: 'target', kana: 'にがて こくふく', normal: '苦手克服', how: ['にがてキー とっくんを する', '苦手キー特訓をする'] },
  { id: 'lesson5', icon: 'book', kana: 'レッスン 5こ', normal: 'レッスン5個', how: ['レッスンを 5つ クリア', 'レッスンを5つクリア'] },
  { id: 'battle', icon: 'flag', kana: 'たいせん デビュー', normal: '対戦デビュー', how: ['たいせんを する', '対戦する'] },
  { id: 'win', icon: 'trophy', kana: 'はじめての 1い', normal: '初めての1位', how: ['たいせんで 1いに なる', '対戦で1位になる'] },
  { id: 'stamp7', icon: 'heart', kana: 'スタンプ 7こ', normal: 'スタンプ7個', how: ['7にち あそぶ', '7日遊ぶ'] },
  { id: 'stamp30', icon: 'heart', kana: 'スタンプ 30こ', normal: 'スタンプ30個', how: ['30にち あそぶ', '30日遊ぶ'] },
  { id: 'keys10k', icon: 'key', kana: '1まん うち', normal: '1万打', how: ['ぜんぶで 10000かい うつ', '合計10000打'] },
];

/**
 * 1 回分の結果を記録する。戻り値 { best, newBadges, stamp }
 * r: Session.result() に mode, lang, extra を足したもの
 */
export function record(r) {
  const out = { best: false, prevBest: null, newBadges: [], stamp: false };
  update(s => {
    const st = s.stats;
    st.plays++; st.keys += r.keys; st.miss += r.miss; st.ms += r.ms;
    st.maxCombo = Math.max(st.maxCombo, r.maxCombo || 0);
    st.modes[r.mode] = (st.modes[r.mode] || 0) + 1;
    for (const [k, v] of Object.entries(r.keyStat || {})) {
      if (!/^[ -~]$/.test(k)) continue;
      const o = st.keyStat[k] || (st.keyStat[k] = { n: 0, miss: 0, lat: 0 });
      // 古い記録は少しずつ薄める（最近のくせを重く見る）
      const decay = o.n + o.miss > 400 ? 0.8 : 1;
      o.n = Math.round(o.n * decay) + v.n; o.miss = Math.round(o.miss * decay) + v.miss; o.lat = Math.round(o.lat * decay) + Math.round(v.lat);
    }
    if (r.ranked) {
      const key = `${r.mode}:${r.lang}`;
      const prev = st.best[key];
      out.prevBest = prev || null;
      if (!prev || r.score > prev.score) {
        st.best[key] = { score: r.score, cpm: Math.round(r.cpm), acc: Math.round(r.acc * 1000) / 10, at: Date.now() };
        out.best = !!prev || r.score > 0;
      }
    }
    const day = todayKey();
    if (!s.stamps.includes(day)) { s.stamps.push(day); out.stamp = true; }
    const give = (id) => { if (!s.badges[id]) { s.badges[id] = Date.now(); out.newBadges.push(id); } };
    give('first');
    if (r.maxCombo >= 30) give('combo30');
    if (r.maxCombo >= 100) give('combo100');
    if (r.miss === 0 && r.keys >= 20) give('perfect');
    const timed = r.ms >= 20000;
    if (timed && r.cpm >= 100) give('cpm100');
    if (timed && r.cpm >= 200) give('cpm200');
    if (timed && r.cpm >= 300) give('cpm300');
    if (r.lang === 'en') give('english');
    if (r.mode === 'falling' && r.words >= 20) give('falling');
    if (r.mode === 'weak') give('weak');
    if (r.lessonId && r.stars) {
      st.lessons[r.lessonId] = Math.max(st.lessons[r.lessonId] || 0, r.stars);
      if (Object.keys(st.lessons).length >= 5) give('lesson5');
    }
    if (r.mode === 'battle') { st.battle.plays++; give('battle'); if (r.place === 1) { st.battle.wins++; give('win'); } }
    if (s.stamps.length >= 7) give('stamp7');
    if (s.stamps.length >= 30) give('stamp30');
    if (st.keys >= 10000) give('keys10k');
    // れんしゅうカレンダー・せいちょうグラフ・しょうごう・きせかえ（progress.js / titles.js / looks.js）
    const before = Math.max(0, st.keys - (r.keys || 0));
    trackRun(s, r);
    out.newTitles = grantTitles(s);
    out.newItems = newlyUnlocked(before, st.keys).map(x => x.id);
    out.stageUp = stageFor(st.keys) > stageFor(before) ? stageFor(st.keys) : 0;
  });
  return out;
}

/** にがてキー：ミス率と遅さから上位 n 個 */
export function weakKeys(n = 5) {
  const ks = get().stats.keyStat;
  const rows = Object.entries(ks)
    .filter(([k, v]) => /^[a-z0-9;,.\-]$/.test(k) && v.n + v.miss >= 4)
    .map(([k, v]) => {
      const tries = v.n + v.miss;
      const missRate = v.miss / tries;
      const lat = v.n ? v.lat / v.n : 800;
      return { k, missRate, lat, tries, score: missRate * 0.7 + Math.min(1, lat / 1200) * 0.3 };
    })
    .sort((a, b) => b.score - a.score);
  return rows.slice(0, n);
}
