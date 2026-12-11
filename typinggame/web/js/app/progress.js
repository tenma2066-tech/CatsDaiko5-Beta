// れんしゅうの きろく（日ごとの時間・週ごとの伸び・れんぞく日数）。セーブの中に小さく持つ。
//
//   save.diary = { 'YYYY-MM-DD': [ms, keys, miss, plays] }   … 最近 400 日だけ
//   save.prog  = { perfect, acc98, early, en, listen, mine, row, mb: { 'mode:lang': { cpm, acc, at } } }
//
// どれも数字だけ。サーバーとの同期はセーブごと（sync.js）なので、ここで別に送ることはない。
import { todayKey } from './dom.js';

export const DIARY_KEEP = 400;
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const n0 = (v, max = 1e12) => (Number.isFinite(+v) && +v > 0 ? Math.min(max, +v) : 0);

export function parseDay(k) { const [y, m, d] = k.split('-').map(Number); return new Date(y, m - 1, d); }
export function addDays(k, n) { const d = parseDay(k); d.setDate(d.getDate() + n); return todayKey(d); }

/** 日記（日→{ms,keys,miss,plays}）を形を整えて返す */
export function diary(s) {
  const out = {};
  const src = s && s.diary && typeof s.diary === 'object' && !Array.isArray(s.diary) ? s.diary : {};
  for (const [k, v] of Object.entries(src)) {
    if (!DAY_RE.test(k) || !Array.isArray(v)) continue;
    out[k] = { ms: n0(v[0], 864e5), keys: n0(v[1], 1e7), miss: n0(v[2], 1e7), plays: n0(v[3], 1e5) };
  }
  return out;
}

export function prog(s) {
  const p = s && s.prog && typeof s.prog === 'object' && !Array.isArray(s.prog) ? s.prog : {};
  const mb = p.mb && typeof p.mb === 'object' && !Array.isArray(p.mb) ? p.mb : {};
  const out = { mb: {} };
  for (const k of ['perfect', 'acc98', 'early', 'en', 'listen', 'mine', 'row']) out[k] = Math.floor(n0(p[k], 1e7));
  for (const [k, v] of Object.entries(mb)) {
    if (!/^[a-z]{2,16}:(ja|en)$/.test(k) || !v || typeof v !== 'object') continue;
    out.mb[k] = { cpm: Math.round(n0(v.cpm, 3000)), acc: Math.min(100, n0(v.acc, 100)), at: n0(v.at) };
  }
  return out;
}

/** あそんだ日（スタンプ＋日記）の集合 */
export function playedDays(s) {
  const set = new Set(Object.keys(diary(s)));
  for (const d of (s.stamps || [])) if (typeof d === 'string' && DAY_RE.test(d)) set.add(d);
  return set;
}

/** れんぞく日数。きょうまだでも、きのうまで続いていれば数える（やさしく） */
export function streaks(s, today = todayKey()) {
  const set = playedDays(s);
  let cur = 0;
  let k = set.has(today) ? today : addDays(today, -1);
  while (set.has(k)) { cur++; k = addDays(k, -1); }
  let best = 0, run = 0, prev = null;
  for (const d of [...set].sort()) {
    run = prev && addDays(prev, 1) === d ? run + 1 : 1;
    best = Math.max(best, run); prev = d;
  }
  return { cur, best: Math.max(best, cur), today: set.has(today), total: set.size };
}

export function totalMinutes(s) {
  let ms = 0;
  for (const v of Object.values(diary(s))) ms += v.ms;
  return Math.floor(ms / 60000);
}

/** 月曜はじまりの週の初日 */
export function weekStart(k) {
  const d = parseDay(k);
  const wd = (d.getDay() + 6) % 7;
  d.setDate(d.getDate() - wd);
  return todayKey(d);
}

/**
 * 週ごとのまとめ（古い→新しい）。weeks 週ぶん、あそばなかった週は plays=0。
 * cpm = 正打鍵 / 分、acc = 正打鍵 / (正打鍵+ミス)
 */
export function weekly(s, weeks = 12, today = todayKey()) {
  const d = diary(s);
  const last = weekStart(today);
  const rows = [];
  for (let i = weeks - 1; i >= 0; i--) {
    const start = addDays(last, -7 * i);
    let ms = 0, keys = 0, miss = 0, plays = 0, daysOn = 0;
    for (let j = 0; j < 7; j++) {
      const v = d[addDays(start, j)];
      if (!v) continue;
      ms += v.ms; keys += v.keys; miss += v.miss; plays += v.plays; if (v.plays) daysOn++;
    }
    rows.push({
      start, ms, keys, miss, plays, days: daysOn,
      cpm: ms >= 5000 ? Math.round(keys / (ms / 60000)) : 0,
      acc: keys + miss ? Math.round(keys / (keys + miss) * 1000) / 10 : 0,
    });
  }
  return rows;
}

/** 先週とくらべる。{ cpmPct, accDiff } — くらべられないときは null */
export function compareWeeks(rows) {
  const cur = rows[rows.length - 1], prev = rows[rows.length - 2];
  if (!cur || !prev || !cur.plays || !prev.plays || !prev.cpm) return null;
  return { cpmPct: Math.round((cur.cpm - prev.cpm) / prev.cpm * 100), accDiff: Math.round((cur.acc - prev.acc) * 10) / 10, cur, prev };
}

/**
 * 1 回分を記録（ranks.js の record() の update の中から呼ぶ）。
 * s はセーブ（書きかえてよい）、r は結果。
 */
export function trackRun(s, r, now = new Date()) {
  const day = todayKey(now);
  const d = s.diary && typeof s.diary === 'object' && !Array.isArray(s.diary) ? s.diary : (s.diary = {});
  const v = Array.isArray(d[day]) ? d[day] : [0, 0, 0, 0];
  const ms = Math.min(n0(r.ms, 30 * 60000), 30 * 60000);
  d[day] = [Math.round(n0(v[0]) + ms), n0(v[1]) + n0(r.keys, 1e6), n0(v[2]) + n0(r.miss, 1e6), n0(v[3]) + 1];
  const keys = Object.keys(d);
  if (keys.length > DIARY_KEEP) {
    const cut = addDays(day, -DIARY_KEEP);
    for (const k of keys) if (!DAY_RE.test(k) || k < cut) delete d[k];
  }

  const p = prog(s);
  if (r.miss === 0 && r.keys >= 20) p.perfect++;
  if (r.keys >= 20 && r.keys / Math.max(1, r.keys + r.miss) >= 0.98) p.acc98++;
  const hr = now.getHours();
  if (hr >= 5 && hr < 8) p.early++;
  if (r.lang === 'en') p.en++;
  if (r.mode === 'listen') p.listen++;
  if (r.list && String(r.list).startsWith('row-')) p.row++;
  else if (r.list) p.mine++;
  if (r.ms >= 10000 && r.keys >= 20 && r.mode) {
    const key = `${r.mode}:${r.lang === 'en' ? 'en' : 'ja'}`;
    const cpm = Math.round(r.cpm || 0), acc = Math.round((r.acc || 0) * 1000) / 10;
    const b = p.mb[key];
    if (/^[a-z]{2,16}$/.test(r.mode) && (!b || cpm > b.cpm)) p.mb[key] = { cpm, acc, at: Date.now() };
  }
  s.prog = p;
}
