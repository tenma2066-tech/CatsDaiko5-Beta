// データ検査（node --test からも CLI からも使う）
//   node test/validate-data.mjs            … 全ファイル
//   node test/validate-data.mjs ja-g3      … 1ファイル
import { isTypeable, normalizeKana } from '../js/engine/romaji.js';
import KANJI from '../js/data/kanji-grades.js';

const DATA = new URL('../js/data/', import.meta.url);

export const SIZE_TARGETS = {
  'ja-g1': 300, 'ja-g2': 300, 'ja-g3': 500, 'ja-g4': 500, 'ja-g5': 500, 'ja-g6': 500, 'ja-g7': 600,
  'ja-sentences': 300, 'en-words-e': 600, 'en-words-j': 1200, 'en-sentences': 150, 'en-letters': 26,
};
export const FILES = Object.keys(SIZE_TARGETS).concat(['drills']);

const HAN = /[\p{Script=Han}々]/u;
const READING_RE = /^[ぁ-ゖー、。！？・0-9]+$/;
const DISPLAY_RE = /^[\p{Script=Han}々ぁ-ゖァ-ヺー、。！？・「」0-9０-９ 　]+$/u;

// よみ（k）に完全一致したらダメな語
const NG_EXACT = new Set(['しね', 'ばか', 'あほ', 'くそ', 'きもい', 'うざい', 'ぶす', 'でぶ', 'ころす', 'しんでしまえ', 'くたばれ', 'うんこ', 'ちんこ']);
// どこに入っていてもダメな並び
const NG_SUB = ['ころす', 'ころせ', 'しねよ', 'ばかやろう', 'きもちわるいやつ'];
const NG_EN = new Set(['kill', 'killer', 'stupid', 'idiot', 'damn', 'hell', 'sex', 'sexy', 'drug', 'drugs', 'gun', 'guns', 'beer', 'wine', 'cigarette', 'suicide', 'shit', 'fuck', 'ass', 'dumb', 'ugly', 'fat']);

export function allowedKanji(grade) {
  let s = '';
  for (let g = 1; g <= Math.min(grade, 6); g++) s += KANJI[g];
  return new Set([...s, '々']);
}
const ALL_KANJI = allowedKanji(6);

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** 表示 t とよみ k が食い違っていないか（かなの部分が順番どおり k に入っているか） */
export function consistent(t, k) {
  const tt = normalizeKana(t.replace(/[ 　]/g, '')).replace(/[「」]/g, '');
  const parts = tt.split(/([\p{Script=Han}々]+)/u).filter((x) => x !== '');
  const re = new RegExp('^' + parts.map((p) => (HAN.test(p) ? '(.+)' : esc(p))).join('') + '$');
  return re.test(normalizeKana(k));
}

function checkKanji(t, grade, where, errs) {
  const allow = grade >= 7 ? null : allowedKanji(grade);
  for (const ch of t) {
    if (!HAN.test(ch)) continue;
    if (allow && !allow.has(ch)) errs.push(`${where}: 「${ch}」は小${grade}までに習わない漢字 (${t})`);
    if (!allow && grade >= 7 && !ALL_KANJI.has(ch) && /[㐀-䶿]/.test(ch)) errs.push(`${where}: 珍しい漢字「${ch}」(${t})`);
  }
}

function ngJa(k) {
  return NG_EXACT.has(k) || NG_SUB.some((s) => k.includes(s));
}
function ngEn(w) {
  return w.toLowerCase().split(/[^a-z']+/).some((x) => NG_EN.has(x));
}

async function load(name) {
  const mod = await import(new URL(name + '.js', DATA).href);
  return mod.default;
}

export async function validate(name) {
  const errs = [];
  let data;
  try { data = await load(name); } catch (e) { return { count: 0, errs: [`${name}: 読み込めない ${e.message}`] }; }
  if (!Array.isArray(data)) return { count: 0, errs: [`${name}: 配列ではない`] };
  const seen = new Set();
  const dup = (key, where) => { if (seen.has(key)) errs.push(`${where}: 重複 ${key}`); seen.add(key); };

  const m = name.match(/^ja-g(\d)$/);
  if (m || name === 'ja-sentences') {
    const fileGrade = m ? Number(m[1]) : null;
    data.forEach((it, i) => {
      const where = `${name}[${i}]`;
      if (!it || typeof it.t !== 'string' || typeof it.k !== 'string') { errs.push(`${where}: t/k がない`); return; }
      const g = fileGrade ?? it.g;
      if (!Number.isInteger(g) || g < 1 || g > 7) errs.push(`${where}: g は 1..7`);
      if (typeof it.c !== 'string' || !it.c) errs.push(`${where}: c がない`);
      if (fileGrade && !(Number.isInteger(it.d) && it.d >= 1 && it.d <= 5)) errs.push(`${where}: d は 1..5`);
      if (!READING_RE.test(it.k)) errs.push(`${where}: よみにひらがな以外 (${it.k})`);
      if (!DISPLAY_RE.test(it.t)) errs.push(`${where}: 表示に使えない文字 (${it.t})`);
      checkKanji(it.t, g, where, errs);
      if (!consistent(it.t, it.k)) errs.push(`${where}: 表示とよみが合わない (${it.t} / ${it.k})`);
      if (!isTypeable(it.k)) errs.push(`${where}: 打てない (${it.k})`);
      if (ngJa(it.k)) errs.push(`${where}: NG語 (${it.k})`);
      dup(it.t, where);
    });
  } else if (name.startsWith('en-')) {
    const sentences = name === 'en-sentences';
    data.forEach((it, i) => {
      const where = `${name}[${i}]`;
      if (!it || typeof it.w !== 'string' || !it.w) { errs.push(`${where}: w がない`); return; }
      if (!/^[\x20-\x7e]+$/.test(it.w)) errs.push(`${where}: ASCII 以外 (${it.w})`);
      if (it.w !== it.w.trim() || /  /.test(it.w)) errs.push(`${where}: 余分な空白 (${it.w})`);
      if (typeof it.m !== 'string' || !it.m.trim()) errs.push(`${where}: m（意味）がない`);
      if (sentences) {
        if (!(Number.isInteger(it.g) && it.g >= 5 && it.g <= 7)) errs.push(`${where}: g は 5..7`);
      } else {
        if (typeof it.c !== 'string' || !it.c) errs.push(`${where}: c がない`);
        if (!(Number.isInteger(it.d) && it.d >= 1 && it.d <= 5)) errs.push(`${where}: d は 1..5`);
      }
      if (ngEn(it.w)) errs.push(`${where}: NG語 (${it.w})`);
      dup(sentences || name === 'en-letters' ? it.w : it.w.toLowerCase(), where);
    });
  } else if (name === 'drills') {
    data.forEach((it, i) => {
      const where = `drills[${i}]`;
      if (!it || typeof it.id !== 'string' || !it.id) { errs.push(`${where}: id がない`); return; }
      if (typeof it.title !== 'string' || !it.title) errs.push(`${where}: title がない`);
      if (!Number.isInteger(it.grade) || it.grade < 1 || it.grade > 7) errs.push(`${where}: grade は 1..7`);
      if (it.mode !== 'en' && it.mode !== 'ja') errs.push(`${where}: mode は en|ja`);
      if (!Array.isArray(it.items) || !it.items.length) errs.push(`${where}: items が空`);
      else for (const s of it.items) {
        if (typeof s !== 'string' || !s) errs.push(`${where}: 空の item`);
        else if (it.mode === 'en' && !/^[\x20-\x7e]+$/.test(s)) errs.push(`${where}: ASCII 以外 (${s})`);
        else if (it.mode === 'ja' && !isTypeable(s)) errs.push(`${where}: 打てない (${s})`);
      }
      dup(it.id, where);
    });
  }
  const target = SIZE_TARGETS[name];
  if (target && data.length < target) errs.push(`${name}: ${data.length} 件（目標 ${target} 以上）`);
  return { count: data.length, errs };
}

/** en-words-j が en-words-e と重なっていないか */
export async function crossCheck() {
  const errs = [];
  try {
    const e = new Set((await load('en-words-e')).map((x) => x.w.toLowerCase()));
    for (const x of await load('en-words-j')) if (e.has(x.w.toLowerCase())) errs.push(`en-words-j: 小学校の語と重複 ${x.w}`);
  } catch (err) { errs.push('crossCheck: ' + err.message); }
  return errs;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const names = process.argv.slice(2).length ? process.argv.slice(2) : FILES;
  let bad = 0;
  for (const n of names) {
    const { count, errs } = await validate(n);
    console.log(`${n}: ${count} 件, エラー ${errs.length}`);
    for (const e of errs.slice(0, 200)) console.log('  ' + e);
    bad += errs.length;
  }
  if (!process.argv.slice(2).length) {
    const c = await crossCheck();
    for (const e of c) console.log('  ' + e);
    bad += c.length;
  }
  process.exit(bad ? 1 : 0);
}
