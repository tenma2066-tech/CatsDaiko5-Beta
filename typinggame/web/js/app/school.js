// 学校まわりの共通処理：れんしゅうの記録の送信・おだい／かだいの送信（結果画面から呼ぶ）・ファイルの書き出し。
import { h, fmtInt } from './dom.js';
import { post, currentUser } from './api.js';
import { t } from './text.js';
import { icon } from './mascot.js';
import { noteLocal, DAILY_TRIES } from './daily.js';

/** その回の にがてキー（ミスの多い順に 5 つまで・印字キーだけ） */
export function topMissKeys(missMap, n = 5) {
  return Object.entries(missMap || {}).filter(([k]) => /^[!-~]$/.test(k)).sort((a, b) => b[1] - a[1]).slice(0, n).map(([k]) => k);
}

/** 1 回分のれんしゅうを送る（ログイン中だけ・失敗しても黙る）。先生のダッシュボードに使う */
export async function reportPractice(r) {
  if (!currentUser() || !r || !(r.ms >= 1000)) return false;
  const keys = Math.max(0, Math.round(r.keys || 0)), ms = Math.round(r.ms);
  if (keys > ms / 25) return false;
  try {
    await post('practice', {
      mode: /^[a-z0-9][a-z0-9_-]{0,23}$/.test(r.mode) ? r.mode : 'practice', lang: r.lang === 'en' ? 'en' : 'ja',
      ms, keys, miss: Math.max(0, Math.round(r.miss || 0)), chars: Math.min(keys, Math.max(0, Math.round(r.chars || 0))),
      weakKeys: topMissKeys(r.missMap),
    });
    return true;
  } catch { return false; }
}

const line = (...kids) => h('p.school-line.small', ...kids);

/**
 * 結果画面から呼ぶ。おだい・かだいの送信と、その知らせを box に出す。
 * r.daily = { date, lang, band, counted } / r.task = { id, role }
 */
export async function afterResult(r, box) {
  reportPractice(r);
  if (r.daily) {
    const d = r.daily;
    if (!d.counted) {
      box.replaceChildren(line(icon('star', 16), ' ', t(`きょうの おだいは ${DAILY_TRIES}かい おわったよ。いまのは れんしゅう だよ`, `今日のおだいは${DAILY_TRIES}回終わりました（今回は練習）`)));
      return;
    }
    if (!currentUser()) {
      const x = noteLocal(d.lang, r.score, d.date);
      box.replaceChildren(line(icon('star', 16), ' ', t(`きょうの おだい あと ${DAILY_TRIES - x.tries}かい`, `今日のおだい 残り${DAILY_TRIES - x.tries}回`), '　',
        t('ログインすると みんなと くらべられるよ', 'ログインするとランキングに参加できます'), ' ', h('a', { href: '#/account' }, t('ログイン', 'ログイン'))));
      return;
    }
    box.replaceChildren(line(t('おだいの きろくを おくっているよ…', 'おだいの記録を送信中…')));
    try {
      const x = await post('daily', { date: d.date, lang: d.lang, band: d.band, chars: r.chars, keys: r.keys, miss: r.miss, ms: Math.round(r.ms) });
      noteLocal(d.lang, x.score, d.date, x.tries);
      box.replaceChildren(line(icon('trophy', 16), ' ',
        t(`きょうの おだい ${x.rank}い（${x.total}にん）`, `今日のおだい ${x.rank}位（${x.total}人中）`),
        x.best && x.tries > 1 ? t('　ベスト こうしん！', '　ベスト更新！') : '',
        '　', t(`あと ${x.left}かい`, `残り${x.left}回`), ' ',
        h('a', { href: '#/daily' }, t('ランキングを みる', 'ランキングを見る'))));
    } catch (e) {
      if (e.code === 'daily-limit') noteLocal(d.lang, 0, d.date, DAILY_TRIES);
      else if (e.code === 'offline' || e.status === 0) noteLocal(d.lang, r.score, d.date);
      box.replaceChildren(line(e.message));
    }
    return;
  }
  if (r.task) {
    const tk = r.task;
    if (tk.role !== 'member' || !currentUser()) {
      box.replaceChildren(line(icon('book', 16), ' ', tk.role === 'teacher'
        ? t('せんせいの ためしプレイだよ（きろくは のこらないよ）', '先生の試しプレイです（記録はされません）')
        : t('れんしゅう だけだよ。ログインして クラスに はいると せんせいに とどくよ', '練習のみ。ログインしてクラスに参加すると先生に届きます')));
      return;
    }
    box.replaceChildren(line(t('せんせいに おくっているよ…', '先生に送信中…')));
    try {
      const x = await post('task/submit', { id: tk.id, chars: r.chars, keys: r.keys, miss: r.miss, ms: Math.round(r.ms) });
      box.replaceChildren(line(icon('check', 16), ' ', t('せんせいに とどいたよ！', '先生に届きました'), '　',
        t(`スコア ${fmtInt(x.score)}`, `スコア ${fmtInt(x.score)}`), x.tries > 1 ? (x.best ? t('（ベスト こうしん）', '（ベスト更新）') : t('（まえの ほうが よかったよ）', '（前回の方が高いです）')) : ''));
    } catch (e) { box.replaceChildren(line(e.message)); }
  }
}

/** 文字列やオブジェクトをファイルとして保存させる（Blob の URL。CSP の connect-src に関係しない） */
export function download(name, data, type = 'application/json') {
  const blob = data instanceof Blob ? data : new Blob([typeof data === 'string' ? data : JSON.stringify(data, null, 2)], { type });
  const url = URL.createObjectURL(blob);
  const a = h('a', { href: url, download: name, hidden: true });
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 2000);
}

/** CSV（Excel で文字化けしないよう BOM つき・式として読まれないよう先頭の = + - @ を ' で無害化） */
export function toCsv(rows) {
  const cell = (v) => {
    let s = v == null ? '' : String(v);
    if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  return '﻿' + rows.map(r => r.map(cell).join(',')).join('\r\n') + '\r\n';
}

export const minutes = (ms) => Math.round((ms || 0) / 6000) / 10;
export function fmtDate(ts) {
  if (!ts) return '―';
  const d = new Date(ts);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
