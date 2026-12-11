// タイピングエンジン（ローマ字入力 / 英語入力）
// 依存なし・ブラウザと Node の両方で動く ES module。
//
// 仕組み: かな文字列の各位置について「その位置から打てる綴りの候補」
// （1〜2文字のかな、っ＋子音重ね、ん＋次の音 など）を作り、
// いま生きている状態 (位置, 打ちかけのキー) をすべて保持する NFA で照合する。
// そのため si → shi のように途中で表記を切り替えられる。

// ---------------------------------------------------------------- 表記表
// 各かなの綴り。先頭がヘボン式寄りの「おすすめ」。
const TABLE = {
  'あ': ['a'], 'い': ['i', 'yi'], 'う': ['u', 'wu', 'whu'], 'え': ['e'], 'お': ['o'],
  'か': ['ka', 'ca'], 'き': ['ki'], 'く': ['ku', 'cu', 'qu'], 'け': ['ke'], 'こ': ['ko', 'co'],
  'さ': ['sa'], 'し': ['shi', 'si', 'ci'], 'す': ['su'], 'せ': ['se', 'ce'], 'そ': ['so'],
  'た': ['ta'], 'ち': ['chi', 'ti'], 'つ': ['tsu', 'tu'], 'て': ['te'], 'と': ['to'],
  'な': ['na'], 'に': ['ni'], 'ぬ': ['nu'], 'ね': ['ne'], 'の': ['no'],
  'は': ['ha'], 'ひ': ['hi'], 'ふ': ['fu', 'hu'], 'へ': ['he'], 'ほ': ['ho'],
  'ま': ['ma'], 'み': ['mi'], 'む': ['mu'], 'め': ['me'], 'も': ['mo'],
  'や': ['ya'], 'ゆ': ['yu'], 'よ': ['yo'],
  'ら': ['ra'], 'り': ['ri'], 'る': ['ru'], 'れ': ['re'], 'ろ': ['ro'],
  'わ': ['wa'], 'ゐ': ['wyi'], 'ゑ': ['wye'], 'を': ['wo'],
  'が': ['ga'], 'ぎ': ['gi'], 'ぐ': ['gu'], 'げ': ['ge'], 'ご': ['go'],
  'ざ': ['za'], 'じ': ['ji', 'zi'], 'ず': ['zu'], 'ぜ': ['ze'], 'ぞ': ['zo'],
  'だ': ['da'], 'ぢ': ['di'], 'づ': ['du'], 'で': ['de'], 'ど': ['do'],
  'ば': ['ba'], 'び': ['bi'], 'ぶ': ['bu'], 'べ': ['be'], 'ぼ': ['bo'],
  'ぱ': ['pa'], 'ぴ': ['pi'], 'ぷ': ['pu'], 'ぺ': ['pe'], 'ぽ': ['po'],
  'ゔ': ['vu'],
  // 小さい字
  'ぁ': ['xa', 'la'], 'ぃ': ['xi', 'li', 'xyi', 'lyi'], 'ぅ': ['xu', 'lu'],
  'ぇ': ['xe', 'le', 'xye', 'lye'], 'ぉ': ['xo', 'lo'],
  'ゃ': ['xya', 'lya'], 'ゅ': ['xyu', 'lyu'], 'ょ': ['xyo', 'lyo'], 'ゎ': ['xwa', 'lwa'],
  'ゕ': ['xka', 'lka'], 'ゖ': ['xke', 'lke'],
  // っ 単独（子音重ねは別途生成）
  'っ': ['xtu', 'ltu', 'xtsu', 'ltsu'],
  // 記号
  'ー': ['-'], '、': [','], '。': ['.'], '・': ['/'], '「': ['['], '」': [']'],
  '〜': ['~'], '～': ['~'], '　': [' '],
};

// 拗音: 子音 + y + 母音
const YOON = { 'き': 'k', 'ぎ': 'g', 'に': 'n', 'ひ': 'h', 'み': 'm', 'り': 'r', 'び': 'b', 'ぴ': 'p', 'ぢ': 'd' };
const SMALL_Y = { 'ゃ': 'a', 'ぃ': 'i', 'ゅ': 'u', 'ぇ': 'e', 'ょ': 'o' };
for (const [k, c] of Object.entries(YOON)) {
  for (const [s, v] of Object.entries(SMALL_Y)) TABLE[k + s] = [c + 'y' + v];
}
Object.assign(TABLE, {
  'しゃ': ['sha', 'sya'], 'しぃ': ['syi'], 'しゅ': ['shu', 'syu'], 'しぇ': ['she', 'sye'], 'しょ': ['sho', 'syo'],
  'じゃ': ['ja', 'zya', 'jya'], 'じぃ': ['zyi', 'jyi'], 'じゅ': ['ju', 'zyu', 'jyu'], 'じぇ': ['je', 'zye', 'jye'], 'じょ': ['jo', 'zyo', 'jyo'],
  'ちゃ': ['cha', 'tya', 'cya'], 'ちぃ': ['tyi', 'cyi'], 'ちゅ': ['chu', 'tyu', 'cyu'], 'ちぇ': ['che', 'tye', 'cye'], 'ちょ': ['cho', 'tyo', 'cyo'],
  'てゃ': ['tha'], 'てぃ': ['thi'], 'てゅ': ['thu'], 'てぇ': ['the'], 'てょ': ['tho'],
  'でゃ': ['dha'], 'でぃ': ['dhi'], 'でゅ': ['dhu'], 'でぇ': ['dhe'], 'でょ': ['dho'],
  'とぁ': ['twa'], 'とぃ': ['twi'], 'とぅ': ['twu'], 'とぇ': ['twe'], 'とぉ': ['two'],
  'どぁ': ['dwa'], 'どぃ': ['dwi'], 'どぅ': ['dwu'], 'どぇ': ['dwe'], 'どぉ': ['dwo'],
  'ふぁ': ['fa', 'fwa'], 'ふぃ': ['fi', 'fwi', 'fyi'], 'ふぅ': ['fwu'], 'ふぇ': ['fe', 'fwe', 'fye'], 'ふぉ': ['fo', 'fwo'],
  'ふゃ': ['fya'], 'ふゅ': ['fyu'], 'ふょ': ['fyo'],
  'うぁ': ['wha'], 'うぃ': ['wi', 'whi'], 'うぇ': ['we', 'whe'], 'うぉ': ['who'],
  'いぇ': ['ye'],
  'ゔぁ': ['va'], 'ゔぃ': ['vi', 'vyi'], 'ゔぇ': ['ve', 'vye'], 'ゔぉ': ['vo'],
  'ゔゃ': ['vya'], 'ゔゅ': ['vyu'], 'ゔょ': ['vyo'],
  'くぁ': ['qa', 'kwa', 'qwa'], 'くぃ': ['qi', 'qwi', 'qyi'], 'くぅ': ['qwu'], 'くぇ': ['qe', 'qwe', 'qye'], 'くぉ': ['qo', 'qwo'],
  'くゃ': ['qya'], 'くゅ': ['qyu'], 'くょ': ['qyo'],
  'ぐぁ': ['gwa'], 'ぐぃ': ['gwi'], 'ぐぅ': ['gwu'], 'ぐぇ': ['gwe'], 'ぐぉ': ['gwo'],
  'つぁ': ['tsa'], 'つぃ': ['tsi'], 'つぇ': ['tse'], 'つぉ': ['tso'],
  'すぁ': ['swa'], 'すぃ': ['swi'], 'すぅ': ['swu'], 'すぇ': ['swe'], 'すぉ': ['swo'],
});

// 訓令式を選んだときに先頭に出す綴り
const KUNREI = {
  'し': 'si', 'ち': 'ti', 'つ': 'tu', 'ふ': 'hu', 'じ': 'zi',
  'しゃ': 'sya', 'しゅ': 'syu', 'しぇ': 'sye', 'しょ': 'syo',
  'じゃ': 'zya', 'じゅ': 'zyu', 'じぇ': 'zye', 'じょ': 'zyo',
  'ちゃ': 'tya', 'ちゅ': 'tyu', 'ちぇ': 'tye', 'ちょ': 'tyo',
};

/** 表の読み取り用コピー（テスト・表示用）。{ かな: [綴り...] } */
export const ROMAJI_TABLE = Object.freeze(Object.fromEntries(
  Object.entries(TABLE).map(([k, v]) => [k, Object.freeze([...v])])));

let preferredStyle = 'hepburn';
/** rest（おすすめ表示）に使う表記。'hepburn' | 'kunrei' */
export function setPreferredStyle(style) {
  if (style !== 'hepburn' && style !== 'kunrei') throw new Error('unknown style: ' + style);
  preferredStyle = style;
}
export function getPreferredStyle() { return preferredStyle; }

function spellings(kana, style) {
  const list = TABLE[kana];
  if (!list) return null;
  if (style === 'kunrei' && KUNREI[kana]) {
    const k = KUNREI[kana];
    return [k, ...list.filter((s) => s !== k)];
  }
  return list;
}

// ---------------------------------------------------------------- 正規化
/** 全角英数→半角、半角カナ→全角、濁点結合、カタカナ→ひらがな。ー・、。 などはそのまま。 */
export function normalizeKana(s) {
  let out = '';
  for (const ch of String(s).normalize('NFKC')) {
    const c = ch.codePointAt(0);
    if (c >= 0x30a1 && c <= 0x30f6) out += String.fromCodePoint(c - 0x60); // ァ..ヶ → ぁ..ゖ
    else if (ch === 'ヷ') out += 'ゔぁ';
    else out += ch;
  }
  return out;
}

function normalizeKey(ch) {
  if (typeof ch !== 'string') return null;
  let s = ch.normalize('NFKC');
  if (s === '’' || s === '‘') s = "'";
  if (s === '”' || s === '“') s = '"';
  if ([...s].length !== 1) return null;
  return s;
}

const isAsciiPrintable = (ch) => ch.length === 1 && ch >= ' ' && ch <= '~';

// ---------------------------------------------------------------- 候補生成
// 候補 = { len: 消費するかな数, r: 綴り, parts: [{len, r}] }（parts は表示用の分割）
const NO_DOUBLE = new Set(['a', 'i', 'u', 'e', 'o', 'n', 'x', 'l', 'y']);
const NO_SINGLE_N = new Set(['a', 'i', 'u', 'e', 'o', 'y', 'n', "'"]);

function buildOptions(kana, style) {
  const N = kana.length;
  const memo = new Array(N + 1);
  const opts = (i) => {
    if (i >= N) return [];
    if (memo[i]) return memo[i];
    const out = [];
    const ch = kana[i];
    if (ch === 'っ') {
      const next = opts(i + 1);
      for (const o of next) {
        const c = o.r[0];
        if (c >= 'a' && c <= 'z' && !NO_DOUBLE.has(c)) {
          out.push({ len: 1 + o.len, r: c + o.r, parts: [{ len: 1, r: c }, ...o.parts] });
        }
      }
      for (const o of next) {
        if (o.r.startsWith('ch')) out.push({ len: 1 + o.len, r: 't' + o.r, parts: [{ len: 1, r: 't' }, ...o.parts] });
      }
      for (const r of TABLE['っ']) out.push({ len: 1, r, parts: [{ len: 1, r }] });
    } else if (ch === 'ん') {
      if (i + 1 < N) {
        for (const o of opts(i + 1)) {
          if (!NO_SINGLE_N.has(o.r[0])) out.push({ len: 1 + o.len, r: 'n' + o.r, parts: [{ len: 1, r: 'n' }, ...o.parts] });
        }
      }
      for (const r of ['nn', 'xn', "n'"]) out.push({ len: 1, r, parts: [{ len: 1, r }] });
    } else {
      for (const L of [2, 1]) {
        if (i + L > N) continue;
        const sp = spellings(kana.slice(i, i + L), style);
        if (sp) for (const r of sp) out.push({ len: L, r, parts: [{ len: L, r }] });
      }
      if (!out.length) {
        const lower = ch.toLowerCase();
        if (isAsciiPrintable(lower)) out.push({ len: 1, r: lower, parts: [{ len: 1, r: lower }] });
      }
    }
    // 同じ綴り・同じ長さの重複を除く
    const seen = new Set();
    memo[i] = out.filter((o) => {
      const key = o.len + '|' + o.r;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    return memo[i];
  };
  return opts;
}

/** かな文字列のおすすめ綴り（打てない文字を含むときは null） */
export function toRomaji(kana, style = preferredStyle) {
  const k = normalizeKana(kana);
  const opts = buildOptions(k, style);
  let i = 0, out = '';
  while (i < k.length) {
    const o = opts(i)[0];
    if (!o) return null;
    out += o.r;
    i += o.len;
  }
  return out;
}

/** エンジンで最後まで打てるか */
export function isTypeable(kana) {
  return typeof kana === 'string' && kana.length > 0 && toRomaji(kana, 'hepburn') !== null;
}

// ---------------------------------------------------------------- 日本語マッチャ
export function createJaMatcher(kanaInput, opts = {}) {
  const kana = normalizeKana(kanaInput);
  const N = kana.length;
  const optCache = {};
  const optionsFor = (style) => (optCache[style] ||= buildOptions(kana, style));
  const baseOpts = optionsFor('hepburn'); // 受理判定は表記に依存しない

  // 状態 = { i: かな位置, buf: 打ちかけ, hist: 確定した parts }
  let states = [{ i: 0, buf: '', hist: [] }];
  let typed = '';
  let keys = 0, miss = 0;
  let done = N === 0;
  let cacheView = null;

  function step(ch) {
    const next = [];
    const seen = new Set();
    let finished = false;
    for (const s of states) {
      const nb = s.buf + ch;
      for (const o of baseOpts(s.i)) {
        if (!o.r.startsWith(nb)) continue;
        let ns;
        if (o.r.length === nb.length) ns = { i: s.i + o.len, buf: '', hist: s.hist.concat(o.parts) };
        else ns = { i: s.i, buf: nb, hist: s.hist };
        const key = ns.i + '|' + ns.buf;
        if (seen.has(key)) continue;
        seen.add(key);
        if (ns.i >= N && ns.buf === '') finished = true;
        next.push(ns);
      }
    }
    return { next, finished };
  }

  function input(rawCh) {
    if (done) return { ok: false, done: true };
    const n = normalizeKey(rawCh);
    if (n === null) return { ok: false, done, ignored: true };
    const ch = n.toLowerCase();
    const { next, finished } = step(ch);
    if (!next.length) { miss++; return { ok: false, done: false }; }
    keys++;
    typed += ch;
    cacheView = null;
    if (finished) {
      states = next.filter((s) => s.i >= N && s.buf === '');
      done = true;
    } else {
      // 終わっていない状態だけ残す（i>=N かつ buf==='' は finished 側）
      states = next;
    }
    return { ok: true, done };
  }

  // 表示用: いまの代表的な道筋を決める
  function view() {
    if (cacheView && cacheView.style === preferredStyle) return cacheView;
    const style = preferredStyle;
    const sOpts = optionsFor(style);
    const restFrom = (j) => {
      const parts = [];
      while (j < N) {
        const o = sOpts(j)[0];
        if (!o) break;
        parts.push(...o.parts);
        j += o.len;
      }
      return parts;
    };
    let best = null;
    if (done) {
      best = { hist: states[0].hist, cur: null, buf: '', tail: [] };
    } else {
      // 進んでいる状態を優先。同じなら表記の好み順で最初に生きている候補。
      const sorted = [...states].sort((a, b) => b.i - a.i);
      for (const s of sorted) {
        const o = sOpts(s.i).find((x) => x.r.startsWith(s.buf) && x.r.length > s.buf.length);
        if (o) { best = { hist: s.hist, cur: o, buf: s.buf, tail: restFrom(s.i + o.len) }; break; }
      }
      if (!best) best = { hist: sorted[0].hist, cur: null, buf: '', tail: [] };
    }
    const units = [];
    let pos = 0;
    for (const p of best.hist) {
      units.push({ kana: kana.slice(pos, pos + p.len), typed: p.r, rest: '', state: 'done' });
      pos += p.len;
    }
    let rest = '';
    if (best.cur) {
      let b = best.buf;
      for (const p of best.cur.parts) {
        const t = b.slice(0, p.r.length);
        b = b.slice(t.length);
        const r = p.r.slice(t.length);
        rest += r;
        units.push({ kana: kana.slice(pos, pos + p.len), typed: t, rest: r, state: r ? 'todo' : 'done' });
        pos += p.len;
      }
    }
    for (const p of best.tail) {
      rest += p.r;
      units.push({ kana: kana.slice(pos, pos + p.len), typed: '', rest: p.r, state: 'todo' });
      pos += p.len;
    }
    const firstTodo = units.find((u) => u.state === 'todo');
    if (firstTodo) firstTodo.state = 'cur';

    const nk = [];
    if (!done) {
      if (rest) nk.push(rest[0]);
      for (const s of states) {
        for (const o of baseOpts(s.i)) {
          if (o.r.startsWith(s.buf) && o.r.length > s.buf.length) {
            const c = o.r[s.buf.length];
            if (!nk.includes(c)) nk.push(c);
          }
        }
      }
    }
    cacheView = { style, rest, units, nextKeys: nk };
    return cacheView;
  }

  return {
    kind: 'ja',
    kana,
    input,
    get done() { return done; },
    get typed() { return typed; },
    get rest() { return view().rest; },
    get nextKeys() { return [...view().nextKeys]; },
    get units() { return view().units.map((u) => ({ ...u })); },
    get progress() {
      if (done) return 1;
      const r = view().rest.length;
      return typed.length + r === 0 ? 0 : typed.length / (typed.length + r);
    },
    get keys() { return keys; },
    get miss() { return miss; },
  };
}

// ---------------------------------------------------------------- 英語マッチャ
export function createEnMatcher(textInput, opts = {}) {
  const caseSensitive = !!opts.caseSensitive;
  const text = String(textInput).normalize('NFKC').replace(/[’‘]/g, "'").replace(/[“”]/g, '"');
  const chars = [...text];
  let pos = 0, keys = 0, miss = 0;
  const same = (a, b) => (caseSensitive ? a === b : a.toLowerCase() === b.toLowerCase());

  function input(rawCh) {
    if (pos >= chars.length) return { ok: false, done: true };
    const ch = normalizeKey(rawCh);
    if (ch === null) return { ok: false, done: false, ignored: true };
    if (same(ch, chars[pos])) {
      pos++; keys++;
      return { ok: true, done: pos >= chars.length };
    }
    miss++;
    return { ok: false, done: false };
  }

  return {
    kind: 'en',
    text,
    input,
    get done() { return pos >= chars.length; },
    get typed() { return chars.slice(0, pos).join(''); },
    get rest() { return chars.slice(pos).join(''); },
    get nextKeys() {
      if (pos >= chars.length) return [];
      const c = chars[pos];
      if (caseSensitive) return [c];
      const lo = c.toLowerCase(), up = c.toUpperCase();
      return lo === up ? [c] : [c, c === lo ? up : lo];
    },
    get units() {
      return chars.map((c, i) => ({
        kana: c,
        typed: i < pos ? c : '',
        rest: i < pos ? '' : c,
        state: i < pos ? 'done' : i === pos ? 'cur' : 'todo',
      }));
    },
    get progress() { return chars.length ? pos / chars.length : 1; },
    get keys() { return keys; },
    get miss() { return miss; },
  };
}
