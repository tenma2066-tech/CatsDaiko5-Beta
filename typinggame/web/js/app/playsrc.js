// play.js に「外から決まる出題」を渡す：毎日のおだい（mode=daily）と 授業用リンクのかだい（mode=task&id=…）。
// 戻り値 null＝ふつうのモード。{ redirect } ＝別の画面へ。
// { mode, title, lang, items, limitMs?, decorate(r) → 結果に足すもの, retry }
import { api } from './api.js';
import { t } from './text.js';
import { pool, pick, lessons, maxLenForGrade } from './words.js';
import { dailyItems, gradeBand, jstToday, localStatus, dailyScore } from './daily.js';

let taskCache = null;   // 画面 task.js で読んだものを使い回す
export function rememberTask(x) { taskCache = x; }

export async function loadTask(id) {
  const key = String(id || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (taskCache && taskCache.task.id === key) return taskCache;
  const r = await api('task?id=' + encodeURIComponent(key));
  taskCache = { task: r.task, role: r.role, mine: r.mine };
  return taskCache;
}

export const TASK_MODES = {
  practice: ['れんしゅう', '練習'],
  timeattack: ['タイムアタック', 'タイムアタック'],
  lesson: ['レッスン', 'レッスン'],
  custom: ['せんせいの ことば', '先生の単語リスト'],
  daily: ['まいにちの おだい', '毎日のおだい'],
};
export const taskModeName = (m) => { const x = TASK_MODES[m]; return x ? t(x[0], x[1]) : m; };

/** かだいの出題（ログインなし・オフラインのときは呼ぶ側で失敗を扱う） */
export async function taskItems(task) {
  if (task.mode === 'custom') return (task.words || []).map(w => ({ t: w.t || w.k, k: w.k }));
  if (task.mode === 'daily') return dailyItems({ date: jstToday(), lang: task.lang, band: gradeBand(task.grade) });
  if (task.mode === 'lesson') {
    const ls = await lessons();
    const l = ls.find(x => x.id === task.lesson);
    if (!l) return [];
    return l.items.map(x => (typeof x === 'string' ? x : (x.k || x.t || ''))).filter(Boolean).map(x => ({ t: x, k: x }));
  }
  const p = await pool({ lang: task.lang, grade: task.grade, kind: 'words' });
  return pick(p, 200, { maxLen: maxLenForGrade(task.grade) + (task.mode === 'practice' ? 2 : 0), preferShort: task.grade <= 2 });
}

export async function extSource(params, s) {
  if (params.mode === 'daily') {
    const lang = params.lang === 'en' || params.lang === 'ja' ? params.lang : s.profile.lang;
    const band = gradeBand(s.profile.grade);
    const date = jstToday();
    const items = await dailyItems({ date, lang, band });
    const counted = localStatus(lang, date).left > 0;
    return {
      mode: 'daily', lang, items,
      title: t('まいにちの おだい', '毎日のおだい') + (counted ? '' : t('（れんしゅう）', '（練習）')),
      decorate: (r) => ({ score: dailyScore(r), daily: { date, lang, band, counted } }),
      retry: { name: 'daily', params: {} },
    };
  }
  if (params.mode === 'task') {
    let x;
    try { x = await loadTask(params.id); } catch { return { redirect: { name: 'task', params: { id: params.id } } }; }
    const tk = x.task;
    const items = await taskItems(tk);
    if (!items.length) return { redirect: { name: 'task', params: { id: tk.id } } };
    const lang = tk.mode === 'lesson' && items.every(i => /^[\x20-\x7e]+$/.test(i.k)) ? 'en' : tk.lang;
    return {
      mode: 'task', lang, items, limitMs: tk.minutes * 60000,
      title: tk.title || taskModeName(tk.mode),
      decorate: () => ({ task: { id: tk.id, role: x.role } }),
      retry: { name: 'task', params: { id: tk.id } },
    };
  }
  return null;
}
