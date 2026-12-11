// マイページの追加の欄：クラス・データの書き出し／読み込み・アカウントを けす。
import { h } from './dom.js';
import { get, update } from './store.js';
import { t } from './text.js';
import { api, post, setUser } from './api.js';
import { button, toast, dialog } from './ui.js';
import { icon } from './mascot.js';
import { joinedPanel } from './screens/classes.js';
import { download } from './school.js';

export const IMPORT_MAX = 300 * 1024;
const FORMAT = 'typinggame-export';

/* ---------- 読み込みの確かめ（知らない形・大きすぎ・おかしな値は 全部 断る） ---------- */
const isObj = (v) => v && typeof v === 'object' && !Array.isArray(v);
const num = (v, max = 1e12) => typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= max;
const safeKey = (k) => k !== '__proto__' && k !== 'constructor' && k !== 'prototype';

/**
 * 書き出したファイル（または端末のセーブそのもの）から、記録の部分だけを取り出す。
 * だめなら Error（message は画面にそのまま出せる）。
 */
export function sanitizeImport(raw) {
  const bad = (why) => { const e = new Error(t('この ファイルは よみこめないよ', 'このファイルは読み込めません') + (why ? `（${why}）` : '')); e.code = 'import'; return e; };
  if (typeof raw !== 'string') throw bad();
  if (raw.length > IMPORT_MAX) throw bad(t('おおきすぎる', '大きすぎます'));
  let obj; try { obj = JSON.parse(raw); } catch { throw bad('JSON'); }
  if (!isObj(obj)) throw bad();
  const save = obj.format === FORMAT ? obj.local : obj;
  if (!isObj(save) || save.v !== 1 || !isObj(save.stats) || !isObj(save.profile)) throw bad(t('かたちが ちがう', '形式が違います'));
  const st = save.stats, out = { profile: {}, stats: { best: {}, keyStat: {}, modes: {}, lessons: {}, battle: { plays: 0, wins: 0 } }, stamps: [], badges: {} };
  for (const k of ['plays', 'keys', 'miss', 'ms', 'maxCombo']) { if (st[k] === undefined) continue; if (!num(st[k])) throw bad(k); out.stats[k] = Math.round(st[k]); }
  if (st.best !== undefined) {
    if (!isObj(st.best)) throw bad('best');
    for (const [k, v] of Object.entries(st.best)) {
      if (!safeKey(k) || !/^[a-z0-9][a-z0-9_-]{0,23}:(ja|en)$/.test(k) || !isObj(v) || !num(v.score, 1e7) || !num(v.cpm ?? 0, 5000) || !num(v.acc ?? 0, 100) || !num(v.at ?? 0)) throw bad('best');
      out.stats.best[k] = { score: Math.round(v.score), cpm: Math.round(v.cpm || 0), acc: v.acc || 0, at: v.at || 0 };
    }
  }
  if (st.keyStat !== undefined) {
    if (!isObj(st.keyStat)) throw bad('keyStat');
    for (const [k, v] of Object.entries(st.keyStat)) {
      if (!/^[ -~]$/.test(k) || !isObj(v) || !num(v.n) || !num(v.miss) || !num(v.lat)) throw bad('keyStat');
      out.stats.keyStat[k] = { n: Math.round(v.n), miss: Math.round(v.miss), lat: Math.round(v.lat) };
    }
  }
  for (const [name, max] of [['modes', 1e9], ['lessons', 3]]) {
    if (st[name] === undefined) continue;
    if (!isObj(st[name])) throw bad(name);
    for (const [k, v] of Object.entries(st[name])) {
      if (!safeKey(k) || !/^[A-Za-z0-9_-]{1,40}$/.test(k) || !num(v, max)) throw bad(name);
      out.stats[name][k] = Math.round(v);
    }
  }
  if (st.battle !== undefined) {
    if (!isObj(st.battle) || !num(st.battle.plays ?? 0) || !num(st.battle.wins ?? 0)) throw bad('battle');
    out.stats.battle = { plays: Math.round(st.battle.plays || 0), wins: Math.round(st.battle.wins || 0) };
  }
  if (save.stamps !== undefined) {
    if (!Array.isArray(save.stamps) || save.stamps.length > 400 || !save.stamps.every(x => typeof x === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(x))) throw bad('stamps');
    out.stamps = save.stamps.slice();
  }
  if (save.badges !== undefined) {
    if (!isObj(save.badges)) throw bad('badges');
    for (const [k, v] of Object.entries(save.badges)) { if (!safeKey(k) || !/^[a-z0-9_-]{1,32}$/.test(k) || !num(v)) throw bad('badges'); out.badges[k] = v; }
  }
  const p = save.profile;
  if (typeof p.name === 'string') out.profile.name = p.name.normalize('NFKC').replace(/[^\p{L}\p{N}ー・ ]/gu, '').slice(0, 12);
  if (Number.isInteger(p.grade) && p.grade >= 1 && p.grade <= 7) out.profile.grade = p.grade;
  return out;
}

/** 端末の記録に まぜる。合計は大きいほう（同じファイルを 2 回 読んでも 増えない）・ベストは高いほう・スタンプとバッジは あわせる */
export function mergeImport(s, imp) {
  const st = s.stats, is = imp.stats;
  for (const k of ['plays', 'keys', 'miss', 'ms', 'maxCombo']) if (is[k] !== undefined) st[k] = Math.max(st[k] || 0, is[k]);
  for (const [k, v] of Object.entries(is.best)) if (!st.best[k] || v.score > st.best[k].score) st.best[k] = v;
  for (const [k, v] of Object.entries(is.keyStat)) if (!st.keyStat[k] || v.n + v.miss > st.keyStat[k].n + st.keyStat[k].miss) st.keyStat[k] = v;
  for (const [k, v] of Object.entries(is.modes)) st.modes[k] = Math.max(st.modes[k] || 0, v);
  for (const [k, v] of Object.entries(is.lessons)) st.lessons[k] = Math.max(st.lessons[k] || 0, v);
  st.battle = { plays: Math.max(st.battle?.plays || 0, is.battle.plays), wins: Math.max(st.battle?.wins || 0, is.battle.wins) };
  s.stamps = [...new Set([...s.stamps, ...imp.stamps])].sort().slice(-400);
  for (const [k, v] of Object.entries(imp.badges)) if (!s.badges[k] || v < s.badges[k]) s.badges[k] = v;
  if (!s.profile.name && imp.profile.name) s.profile.name = imp.profile.name;
  if (!s.profile.grade && imp.profile.grade) s.profile.grade = imp.profile.grade;
}

/** 読み込み（ファイルをえらぶ → 確かめる → まぜる） */
export function importPanelButton() {
  const input = h('input#import-file', { type: 'file', accept: 'application/json,.json', hidden: true });
  input.addEventListener('change', async () => {
    const f = input.files && input.files[0];
    input.value = '';
    if (!f) return;
    try {
      if (f.size > IMPORT_MAX) throw new Error(t('ファイルが おおきすぎるよ', 'ファイルが大きすぎます'));
      const imp = sanitizeImport(await f.text());
      const ok = await dialog({ title: t('きろくを よみこむ？', '記録を読み込みますか？'), body: t('いまの きろくに まぜるよ（いい ほうが のこるよ）', '今の記録に統合します（良い方が残ります）'), actions: [{ label: t('やめる', 'キャンセル'), value: false }, { label: t('よみこむ', '読み込む'), kind: 'primary', value: true }] });
      if (!ok) return;
      update(s => mergeImport(s, imp));
      toast(t('よみこんだよ！', '読み込みました'), 'good');
    } catch (e) { toast(e.message || t('よみこめなかったよ', '読み込めませんでした'), 'bad', 5000); }
  });
  return [input, button(t('データを よみこむ', 'データを読み込む'), { kind: 'ghost', icon: 'book', attrs: { id: 'import-data' }, onclick: () => input.click() })];
}

export async function exportData() {
  let server = null;
  try { server = await api('account/export'); delete server.ok; } catch { /* ログインなし・オフライン：端末のぶんだけ */ }
  const d = new Date();
  const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;
  const data = { format: FORMAT, v: 1, exportedAt: Date.now(), local: get(), server };
  download(`typing-data-${stamp}.json`, data);
  return data;
}

/** マイページに足す欄 */
export function myPagePanels(u, { onDeleted } = {}) {
  const pass = h('input.input#del-pass', { type: 'password', autocomplete: 'current-password', maxlength: 64 });
  const sure = h('input#del-sure', { type: 'checkbox' });
  const err = h('p.form-error', { role: 'alert' });
  const del = button(t('アカウントを けす', 'アカウントを削除'), { kind: 'danger', type: 'submit', attrs: { id: 'del-go' } });
  const delForm = h('form.stack', {
    onsubmit: async (e) => {
      e.preventDefault(); err.textContent = '';
      if (!pass.value) { err.textContent = t('パスワードを いれてね', 'パスワードを入力してください'); pass.focus(); return; }
      if (!sure.checked) { err.textContent = t('「ほんとうに けす」に チェックしてね', '「本当に削除する」にチェックしてください'); return; }
      del.disabled = true;
      try {
        await post('account/delete', { pass: pass.value });
        setUser(null);
        toast(t('アカウントを けしたよ。この きかいの きろくは のこっているよ', 'アカウントを削除しました。この端末の記録は残っています'), 'good', 5000);
        onDeleted?.();
      } catch (x) { err.textContent = x.message; }
      finally { del.disabled = false; }
    },
  },
  h('input', { type: 'text', autocomplete: 'username', value: u.loginId, hidden: true, readonly: true, 'aria-hidden': 'true', tabindex: '-1' }),
  h('p.small', t('ユーザーID・パスキー・サーバーの きろく・ランキング・クラスが ぜんぶ きえるよ。せんせいの クラスも きえるよ。もとに もどせないよ。', 'ユーザーID・パスキー・サーバー上の記録・ランキング・クラスの参加情報がすべて消えます。作ったクラスと課題も消えます。元に戻せません。')),
  h('label.field', h('span.field-label', t('パスワード（たしかめ）', 'パスワード（確認）')), pass),
  h('label.row', sure, h('span', t('ほんとうに けす', '本当に削除する'))),
  err, del);

  return [
    joinedPanel(),
    h('div.menu-sub', h('a.sublink#to-classes', { href: '#/classes' }, icon('user', 20), t('せんせいモード（クラスを つくる）', '先生モード（クラスを作る）')),
      h('a.sublink', { href: '#/classrank' }, icon('trophy', 20), t('クラスたいこう', 'クラス対抗'))),
    h('div.panel.stack', h('h2.panel-title', icon('copy', 20), t('データ', 'データ')),
      h('p.small.muted', t('じぶんの きろくを ファイルに して ダウンロードしたり、まえに ダウンロードした ファイルを よみこんだり できるよ。', '自分の記録をファイルでダウンロードしたり、以前ダウンロードしたファイルを読み込んだりできます。')),
      h('div.row', button(t('データを ダウンロード', 'データをダウンロード'), { kind: 'soft', icon: 'copy', attrs: { id: 'export-data' }, onclick: () => exportData().then(() => toast(t('ダウンロードしたよ', 'ダウンロードしました'), 'good')) }), ...importPanelButton())),
    h('details.panel.danger-zone', h('summary.panel-title', icon('x', 20), t('アカウントを けす', 'アカウントの削除')), delForm),
  ];
}
