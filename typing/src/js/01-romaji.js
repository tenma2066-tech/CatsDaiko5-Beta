/* ==========================================================================
 * Romaji — 日本語ローマ字入力判定エンジン（独自実装・外部依存なし）
 *  - 複数のローマ字表記を同時に受理（si/shi/ci, tu/tsu, hu/fu ...）
 *  - 入力途中での表記切り替え（「し」を s→h→i でも s→i でも可）
 *  - 促音（子音重ね・xtu/ltu/xtsu/ltsu）、「ん」の文脈判定（n / nn / xn / n'）
 *  - 拗音・外来語（ふぁ、てぃ、ゔぁ 等）、記号・数字・英字
 *  - かな直接入力（フリック入力など）
 * ========================================================================== */
const Romaji = (() => {
  'use strict';

  // 単独かな → 受理するローマ字（先頭が訓令式寄りの既定表記）
  const SINGLE = {
    'あ': ['a'], 'い': ['i', 'yi'], 'う': ['u', 'wu', 'whu'], 'え': ['e'], 'お': ['o'],
    'か': ['ka', 'ca'], 'き': ['ki'], 'く': ['ku', 'cu', 'qu'], 'け': ['ke'], 'こ': ['ko', 'co'],
    'さ': ['sa'], 'し': ['si', 'shi', 'ci'], 'す': ['su'], 'せ': ['se', 'ce'], 'そ': ['so'],
    'た': ['ta'], 'ち': ['ti', 'chi'], 'つ': ['tu', 'tsu'], 'て': ['te'], 'と': ['to'],
    'な': ['na'], 'に': ['ni'], 'ぬ': ['nu'], 'ね': ['ne'], 'の': ['no'],
    'は': ['ha'], 'ひ': ['hi'], 'ふ': ['hu', 'fu'], 'へ': ['he'], 'ほ': ['ho'],
    'ま': ['ma'], 'み': ['mi'], 'む': ['mu'], 'め': ['me'], 'も': ['mo'],
    'や': ['ya'], 'ゆ': ['yu'], 'よ': ['yo'],
    'ら': ['ra'], 'り': ['ri'], 'る': ['ru'], 'れ': ['re'], 'ろ': ['ro'],
    'わ': ['wa'], 'ゐ': ['wyi'], 'ゑ': ['wye'], 'を': ['wo'],
    'が': ['ga'], 'ぎ': ['gi'], 'ぐ': ['gu'], 'げ': ['ge'], 'ご': ['go'],
    'ざ': ['za'], 'じ': ['zi', 'ji'], 'ず': ['zu'], 'ぜ': ['ze'], 'ぞ': ['zo'],
    'だ': ['da'], 'ぢ': ['di'], 'づ': ['du'], 'で': ['de'], 'ど': ['do'],
    'ば': ['ba'], 'び': ['bi'], 'ぶ': ['bu'], 'べ': ['be'], 'ぼ': ['bo'],
    'ぱ': ['pa'], 'ぴ': ['pi'], 'ぷ': ['pu'], 'ぺ': ['pe'], 'ぽ': ['po'],
    'ぁ': ['xa', 'la'], 'ぃ': ['xi', 'li', 'xyi', 'lyi'], 'ぅ': ['xu', 'lu'],
    'ぇ': ['xe', 'le', 'xye', 'lye'], 'ぉ': ['xo', 'lo'],
    'ゃ': ['xya', 'lya'], 'ゅ': ['xyu', 'lyu'], 'ょ': ['xyo', 'lyo'], 'ゎ': ['xwa', 'lwa'],
    'ゕ': ['xka', 'lka'], 'ゖ': ['xke', 'lke'],
    'ゔ': ['vu'], 'ー': ['-'],
    '、': [','], '。': ['.'], '，': [','], '．': ['.'], '！': ['!'], '？': ['?'],
    '「': ['['], '」': [']'], '・': ['/'], '〜': ['~'], '～': ['~'], '：': [':'],
    '（': ['('], '）': [')'], '　': [' '], '＝': ['='], '＋': ['+'],
  };

  // 2文字かな（拗音・外来語音）
  const DOUBLE = {};
  const yo = (base, heads) => {
    const vs = { 'ゃ': 'a', 'ぃ': 'i', 'ゅ': 'u', 'ぇ': 'e', 'ょ': 'o' };
    for (const small of Object.keys(vs)) {
      DOUBLE[base + small] = heads.map(h => h + vs[small]);
    }
  };
  yo('き', ['ky']); yo('ぎ', ['gy']); yo('に', ['ny']); yo('ひ', ['hy']); yo('び', ['by']);
  yo('ぴ', ['py']); yo('み', ['my']); yo('り', ['ry']); yo('ぢ', ['dy']);
  yo('し', ['sy']); yo('じ', ['zy', 'jy']); yo('ち', ['ty', 'cy']);
  Object.assign(DOUBLE, {
    'しゃ': ['sya', 'sha'], 'しゅ': ['syu', 'shu'], 'しぇ': ['sye', 'she'], 'しょ': ['syo', 'sho'],
    'じゃ': ['zya', 'ja', 'jya'], 'じゅ': ['zyu', 'ju', 'jyu'], 'じぇ': ['zye', 'je', 'jye'], 'じょ': ['zyo', 'jo', 'jyo'],
    'ちゃ': ['tya', 'cha', 'cya'], 'ちゅ': ['tyu', 'chu', 'cyu'], 'ちぇ': ['tye', 'che', 'cye'], 'ちょ': ['tyo', 'cho', 'cyo'],
    'てゃ': ['tha'], 'てぃ': ['thi'], 'てゅ': ['thu'], 'てぇ': ['the'], 'てょ': ['tho'],
    'でゃ': ['dha'], 'でぃ': ['dhi'], 'でゅ': ['dhu'], 'でぇ': ['dhe'], 'でょ': ['dho'],
    'とぁ': ['twa'], 'とぃ': ['twi'], 'とぅ': ['twu'], 'とぇ': ['twe'], 'とぉ': ['two'],
    'どぁ': ['dwa'], 'どぃ': ['dwi'], 'どぅ': ['dwu'], 'どぇ': ['dwe'], 'どぉ': ['dwo'],
    'ふぁ': ['fa', 'fwa'], 'ふぃ': ['fi', 'fwi', 'fyi'], 'ふぇ': ['fe', 'fwe', 'fye'], 'ふぉ': ['fo', 'fwo'],
    'ふゃ': ['fya'], 'ふゅ': ['fyu'], 'ふょ': ['fyo'],
    'うぁ': ['wha'], 'うぃ': ['wi', 'whi'], 'うぇ': ['we', 'whe'], 'うぉ': ['who'], 'いぇ': ['ye'],
    'ゔぁ': ['va'], 'ゔぃ': ['vi', 'vyi'], 'ゔぇ': ['ve', 'vye'], 'ゔぉ': ['vo'], 'ゔゃ': ['vya'], 'ゔゅ': ['vyu'], 'ゔょ': ['vyo'],
    'くぁ': ['qa', 'kwa', 'qwa'], 'くぃ': ['qi', 'qwi', 'qyi'], 'くぇ': ['qe', 'qwe', 'qye'], 'くぉ': ['qo', 'qwo'],
    'ぐぁ': ['gwa'], 'ぐぃ': ['gwi'], 'ぐぇ': ['gwe'], 'ぐぉ': ['gwo'],
    'つぁ': ['tsa'], 'つぃ': ['tsi'], 'つぇ': ['tse'], 'つぉ': ['tso'],
    'すぃ': ['swi'], 'ずぃ': ['zwi'],
  });

  // ヘボン式を優先表示する際の既定表記
  const HEPBURN = {
    'し': 'shi', 'ち': 'chi', 'つ': 'tsu', 'ふ': 'fu', 'じ': 'ji',
    'しゃ': 'sha', 'しゅ': 'shu', 'しぇ': 'she', 'しょ': 'sho',
    'じゃ': 'ja', 'じゅ': 'ju', 'じぇ': 'je', 'じょ': 'jo',
    'ちゃ': 'cha', 'ちゅ': 'chu', 'ちぇ': 'che', 'ちょ': 'cho',
  };

  const XTU = ['xtu', 'ltu', 'xtsu', 'ltsu'];
  const N_ALWAYS = ['nn', 'xn', "n'"];
  const VOWELS = 'aiueo';

  /** カタカナ→ひらがな（長音・記号はそのまま） */
  function toHira(str) {
    let out = '';
    for (const ch of String(str)) {
      const c = ch.codePointAt(0);
      if (c >= 0x30A1 && c <= 0x30F6) out += String.fromCodePoint(c - 0x60);
      else out += ch;
    }
    return out;
  }

  /** 全角英数→半角、英大文字→小文字 */
  function asciiFold(ch) {
    const c = ch.codePointAt(0);
    if (c >= 0xFF01 && c <= 0xFF5E && !SINGLE[ch]) return String.fromCodePoint(c - 0xFEE0).toLowerCase();
    return ch.toLowerCase();
  }

  function isAsciiTypable(ch) {
    return /^[a-z0-9 \-.,!?'"#$%&()*+/:;<=>@\[\]^_`{|}~]$/.test(ch);
  }

  /** 1文字に対する受理候補（そのまま入力する英数記号を含む） */
  function singleOptions(ch) {
    if (SINGLE[ch]) return SINGLE[ch];
    const f = asciiFold(ch);
    if (isAsciiTypable(f)) return [f];
    return null;
  }

  /**
   * 読み文字列 text のある位置から入力できる候補一覧を返す。
   * 戻り値: [{ r: 'shi', len: 1, key: 'し' }, ...]（優先度順）
   */
  function buildOptionsFn(text, pref) {
    const memo = new Map();
    const prefer = (key, list) => {
      const want = pref(key);
      if (!want) return list;
      const i = list.findIndex(o => o.r === want);
      if (i <= 0) return list;
      const copy = list.slice();
      const [it] = copy.splice(i, 1);
      copy.unshift(it);
      return copy;
    };
    const opts = (pos) => {
      if (pos >= text.length) return [];
      if (memo.has(pos)) return memo.get(pos);
      memo.set(pos, []); // 再帰ガード
      const ch = text[pos];
      let list = [];
      if (ch === 'ん') {
        const next = pos + 1 < text.length ? opts(pos + 1) : null;
        list = N_ALWAYS.map(r => ({ r, len: 1, key: 'ん' }));
        const nextCh = text[pos + 1];
        const blocked = !next || next.length === 0 || nextCh === 'ん' ||
          next.some(o => VOWELS.includes(o.r[0]) || o.r[0] === 'y' || o.r[0] === 'n' || o.r[0] === "'");
        if (!blocked) list.push({ r: 'n', len: 1, key: 'ん' });
      } else if (ch === 'っ') {
        const nextCh = text[pos + 1];
        const combos = [];
        if (nextCh && nextCh !== 'っ' && nextCh !== 'ん') {
          for (const o of opts(pos + 1)) {
            const h = o.r[0];
            if (/[a-z]/.test(h) && !VOWELS.includes(h) && h !== 'n') {
              combos.push({ r: h + o.r, len: 1 + o.len, key: 'っ' + o.key });
              if (o.r.startsWith('ch')) combos.push({ r: 't' + o.r, len: 1 + o.len, key: 'っ' + o.key });
            }
          }
        }
        list = combos.concat(XTU.map(r => ({ r, len: 1, key: 'っ' })));
      } else {
        const two = text.substr(pos, 2);
        if (two.length === 2 && DOUBLE[two]) {
          list = list.concat(prefer(two, DOUBLE[two].map(r => ({ r, len: 2, key: two }))));
        }
        const s = singleOptions(ch);
        if (s) list = list.concat(prefer(ch, s.map(r => ({ r, len: 1, key: ch }))));
      }
      // 同一ローマ字の重複を除去（長いlenを優先）
      const seen = new Set();
      list = list.filter(o => { const k = o.r + '|' + o.len; if (seen.has(k)) return false; seen.add(k); return true; });
      memo.set(pos, list);
      return list;
    };
    return opts;
  }

  function makePref(style, personal) {
    return (key) => {
      if (personal && Object.prototype.hasOwnProperty.call(personal, key)) return personal[key];
      if (style === 'hepburn' && HEPBURN[key]) return HEPBURN[key];
      return null;
    };
  }

  /** 表示用の推奨ローマ字（buf で始まる候補を優先して残り全体を組み立て） */
  function planFrom(opts, text, pos, buf) {
    let out = '';
    let p = pos;
    let first = true;
    let guard = 0;
    while (p < text.length && guard++ < 10000) {
      const cands = opts(p);
      if (!cands.length) return null;
      let pick;
      if (first && buf) pick = cands.find(o => o.r.startsWith(buf));
      if (!pick) {
        // 「ん」は誤解のない nn を表示、促音は子音重ねを優先、拗音は2文字候補を優先
        pick = cands.find(o => !(o.key === 'ん' && o.r === 'n')) || cands[0];
      }
      out += first && buf ? pick.r.slice(buf.length) : pick.r;
      p += pick.len;
      first = false;
    }
    return out;
  }

  /** 表示用: 残りをかな単位の区切り [{from, len, r}] で返す（先頭は buf で始まる候補） */
  function planChunks(opts, text, pos, buf) {
    const out = [];
    let p = pos, first = true, guard = 0;
    while (p < text.length && guard++ < 10000) {
      const cands = opts(p);
      if (!cands.length) return out;
      let pick;
      if (first && buf) pick = cands.find(o => o.r.startsWith(buf));
      if (!pick) pick = cands.find(o => !(o.key === 'ん' && o.r === 'n')) || cands[0];
      // 促音の子音重ね（っか→kka）は「っ」と「か」を1つの区切りとして表示
      out.push({ from: p, len: pick.len, r: pick.r });
      p += pick.len; first = false;
    }
    return out;
  }

  /** 最短打鍵数（不正検出・評価に使用） */
  function minKeys(reading) {
    const text = toHira(reading);
    const opts = buildOptionsFn(text, () => null);
    const best = new Array(text.length + 1).fill(Infinity);
    best[text.length] = 0;
    for (let p = text.length - 1; p >= 0; p--) {
      for (const o of opts(p)) {
        const v = o.r.length + best[p + o.len];
        if (v < best[p]) best[p] = v;
      }
    }
    return best[0];
  }

  /** 全文が入力可能か検証し、入力できない文字を返す */
  function validate(reading) {
    const text = toHira(reading);
    const opts = buildOptionsFn(text, () => null);
    const bad = [];
    // 到達可能な位置からの候補を確認
    const reach = new Array(text.length + 1).fill(false);
    reach[0] = true;
    for (let p = 0; p < text.length; p++) {
      if (!reach[p]) continue;
      const c = opts(p);
      if (!c.length) bad.push(text[p]);
      for (const o of c) reach[p + o.len] = true;
    }
    if (!reach[text.length] && !bad.length) bad.push('(終端に到達できない)');
    return { ok: bad.length === 0, bad };
  }

  function romanize(reading, style = 'hepburn') {
    const text = toHira(reading);
    return planFrom(buildOptionsFn(text, makePref(style, null)), text, 0, '') || '';
  }

  /**
   * 1問分の入力セッション
   *  opts.style: 'hepburn' | 'kunrei'
   *  opts.personal: { かな: 'ローマ字' } 個人の好みの表記（学習で更新）
   */
  class Session {
    constructor(reading, opts = {}) {
      this.original = String(reading);
      this.text = toHira(this.original);
      this.opts = buildOptionsFn(this.text, makePref(opts.style || 'hepburn', opts.personal || null));
      this.pos = 0;          // 確定済みかな位置
      this.buf = '';         // 現在のかなに対する入力途中ローマ字
      this.typed = '';       // 正しく入力されたキー列
      this.unitStart = 0;    // 現在ユニットの入力開始時刻
      this.unitMiss = 0;
      this.commits = [];     // { key, r, ms, miss }
      this.missCount = 0;
      this.keyCount = 0;
    }
    get done() { return this.pos >= this.text.length; }

    /** 次に押すべきキー（表示中の推奨表記の先頭） */
    expectedKey() {
      const plan = this.remaining();
      return plan ? plan[0] : '';
    }
    /** 次に受理されるキーの集合 */
    acceptableKeys() {
      const set = new Set();
      const cands = this.opts(this.pos);
      for (const o of cands) if (o.r.startsWith(this.buf) && o.r.length > this.buf.length) set.add(o.r[this.buf.length]);
      if (this.buf && cands.some(o => o.r === this.buf)) {
        for (const o of this.opts(this.pos + (cands.find(c => c.r === this.buf).len))) set.add(o.r[0]);
      }
      return set;
    }
    remaining() { return planFrom(this.opts, this.text, this.pos, this.buf) || ''; }

    /**
     * かな⇔ローマ字の対応表示用。[{ k: 表示かな, r: ローマ字, typed: 入力済み文字数, state: 'done'|'cur'|'todo' }]
     * 入力済みは実際に打った表記、未入力はおすすめ表記で表す。
     */
    segments() {
      const segs = [];
      for (const c of this.commits) segs.push({ k: this.original.substr(c.from, c.len), r: c.r, typed: c.r.length, state: 'done' });
      const rest = planChunks(this.opts, this.text, this.pos, this.buf);
      rest.forEach((c, i) => segs.push({ k: this.original.substr(c.from, c.len), r: c.r, typed: i === 0 ? this.buf.length : 0, state: i === 0 ? 'cur' : 'todo' }));
      return segs;
    }

    _commit(o, now) {
      this.commits.push({ key: o.key, r: o.r, ms: Math.max(0, now - this.unitStart), miss: this.unitMiss, from: this.pos, len: o.len });
      this.pos += o.len;
      this.buf = '';
      this.unitMiss = 0;
      this.unitStart = now;
    }

    /**
     * 1キー入力。戻り値 { ok, done, expected, committed: [{key, r}] }
     */
    input(rawCh, now = 0) {
      const res = { ok: false, done: this.done, expected: '', committed: [] };
      if (this.done || typeof rawCh !== 'string' || rawCh.length !== 1) return res;
      const ch = asciiFold(rawCh);
      res.expected = this.expectedKey();
      if (!this.typed) this.unitStart = now;
      this.keyCount++;
      const before = this.commits.length;
      const step = (depth) => {
        const cands = this.opts(this.pos);
        const nb = this.buf + ch;
        const ext = cands.filter(o => o.r.startsWith(nb));
        if (ext.length) {
          this.buf = nb;
          const exact = ext.find(o => o.r === nb);
          if (exact && !ext.some(o => o.r.length > nb.length)) this._commit(exact, now);
          return true;
        }
        if (this.buf && depth === 0) {
          const exact = cands.find(o => o.r === this.buf);
          if (exact) {
            // 例: 「かんじ」で n の後に j → 「ん」を n で確定してから j を処理
            const savedPos = this.pos, savedBuf = this.buf, savedLen = this.commits.length, savedStart = this.unitStart, savedMiss = this.unitMiss;
            this._commit(exact, now);
            if (step(1)) return true;
            this.pos = savedPos; this.buf = savedBuf; this.commits.length = savedLen; this.unitStart = savedStart; this.unitMiss = savedMiss;
          }
        }
        return false;
      };
      if (step(0)) {
        this.typed += ch;
        res.ok = true;
      } else {
        this.missCount++;
        this.unitMiss++;
      }
      res.committed = this.commits.slice(before);
      res.done = this.done;
      return res;
    }

    /** かな直接入力（フリック/かな入力）。1文字ずつ照合 */
    inputKana(rawCh, now = 0) {
      const res = { ok: false, done: this.done, expected: this.text[this.pos] || '', committed: [] };
      if (this.done || this.buf) return res;
      const ch = toHira(rawCh);
      const target = this.text[this.pos];
      this.keyCount++;
      if (!this.typed && !this.commits.length) this.unitStart = now;
      const same = ch === target || asciiFold(ch) === asciiFold(target) ||
        (ch === '-' && target === 'ー') || (ch === '~' && (target === '〜' || target === '～'));
      if (same) {
        const o = { key: target, r: ch, len: 1 };
        this._commit(o, now);
        res.ok = true;
        res.committed = [this.commits[this.commits.length - 1]];
      } else {
        this.missCount++;
        this.unitMiss++;
      }
      res.done = this.done;
      return res;
    }
  }

  return { Session, toHira, romanize, minKeys, validate, SINGLE, DOUBLE };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Romaji;
