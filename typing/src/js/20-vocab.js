/* ==========================================================================
 * Vocab — 語彙の構築・正規化・重複排除・学年/難易度判定・検証
 * ========================================================================== */
const Vocab = (() => {
  'use strict';
  let items = [];
  let genres = [];
  const byGenre = new Map();
  let built = false;
  let report = null;

  // 要確認語（子ども向けに不適切な可能性がある表現）。自動削除はせず検証レポートに出す
  const NG = ['しね', 'ころす', 'ころせ', 'ばか', 'あほ', 'きもい', 'うざい', 'ぶす', 'でぶ', 'くず', 'かす', 'ざこ', 'きえろ'];
  const NG_ALLOW = ['ばかり', 'かすてら', 'くずもち', 'かすたねっと', 'くずれ', 'かすみ', 'いかす', 'あほうどり', 'ろぶすた', 'くろっかす', 'はいびすかす', 'ふじばかま', 'まらかす', 'とうざい', 'ければかける', 'うすばか', 'こうざい', 'きょうざい', 'なかす', 'ればかな', 'ばかま', 'びすかす'];

  // 漢字表記で意味が明らかに別語のもの（例: 貸す・縮図）は除外
  const NG_DISP_OK = ['貸', '縮'];

  function parseSource(src) {
    const out = [];
    const raw = src.sep === 'line' ? src.data.split('\n') : src.data.split(/\s+/);
    for (let token of raw) {
      token = token.trim();
      if (!token) continue;
      const parts = token.split('|');
      let d = parts[0], r = parts[1] || '', m = parts[2] || '';
      if (src.en) {
        d = d.replace(/_/g, ' ');
        out.push({ d, r: d.toLowerCase(), m: r, en: true });
        continue;
      }
      if (!r) r = Romaji.toHira(d);
      out.push({ d, r, m, en: false });
    }
    return out;
  }

  function difficulty(keys, it) {
    let d = keys <= 4 ? 1 : keys <= 8 ? 2 : keys <= 13 ? 3 : keys <= 22 ? 4 : 5;
    if (keys > 45) d = 6; // 長文
    const special = (it.r.match(/[ゃゅょぁぃぅぇぉっゎ]/g) || []).length;
    if (special >= 2 && d < 5) d++;
    return d;
  }

  function build(sources) {
    items = []; genres = []; byGenre.clear();
    const index = new Map();
    const dupes = [];
    for (const src of sources) {
      // 同じIDのジャンルが複数ファイルにあれば1つにまとめる（語彙の追加が簡単になるように）
      const existing = genres.find(g => g.id === src.id);
      if (!existing) genres.push({ id: src.id, name: src.name, icon: src.icon, grade: src.grade, en: !!src.en, kanjiGrade: src.kanjiGrade || 0, sentence: src.sep === 'line' });
      const ids = existing ? (byGenre.get(src.id) || []).slice() : [];
      for (const e of parseSource(src)) {
        const key = e.d + '\u0000' + e.r;
        if (index.has(key)) {
          const it = items[index.get(key)];
          if (!it.g.includes(src.id)) it.g.push(src.id); else dupes.push(`${src.id}: ${e.d}`);
          ids.push(index.get(key));
          continue;
        }
        const kg = KanjiGrades.gradeOf(e.d);
        const keys = Romaji.minKeys(e.r);
        const it = { i: items.length, d: e.d, r: e.r, m: e.m, en: e.en, g: [src.id], kg, keys, grade: Math.max(src.grade, kg >= 7 ? 6 : kg), diff: 1 };
        it.diff = difficulty(keys, it);
        index.set(key, it.i);
        items.push(it);
        ids.push(it.i);
      }
      byGenre.set(src.id, [...new Set(ids)]);
    }
    built = true;
    report = { dupes };
    return items.length;
  }

  /** 読み・表示の整合、入力可能性、NG語、学年配当を検証 */
  function validate() {
    const issues = { badReading: [], mismatch: [], ng: [], grade: [], dupes: report ? report.dupes.slice() : [], sameReading: [] };
    const readingSeen = new Map();
    for (const it of items) {
      const v = Romaji.validate(it.r);
      if (!v.ok) issues.badReading.push(`${it.d}（${it.r}）: ${v.bad.join('')}`);
      if (!it.en) {
        if (!/^[ぁ-ゖー、。！？「」・〜0-9a-zA-Z ，．：（）＝＋!?,.\-]+$/.test(it.r)) issues.badReading.push(`${it.d}: 読みに使えない文字 ${it.r}`);
        // 表示中のかな部分が、順番どおり読みに含まれるか（誤字・脱字の検出）
        const disp = Romaji.toHira(it.d.replace(/[ヶヵ]/g, '・'));  // 「ヶ」は地名などで「が」と読むため照合から外す
        const runs = disp.match(/[ぁ-ゖー]+/g) || [];
        let at = 0, ok = true;
        for (const run of runs) { const j = it.r.indexOf(run, at); if (j < 0) { ok = false; break; } at = j + run.length; }
        if (!ok) issues.mismatch.push(`${it.d}｜${it.r}`);
        if (!KanjiGrades.hasKanji(it.d) && disp.replace(/[、。！？…\s　]/g, '') !== it.r.replace(/[、。！？\s　]/g, '') && !/[A-Za-z0-9]/.test(it.d)) issues.mismatch.push(`${it.d}｜${it.r}（かなの不一致）`);
      }
      const plain = it.r.replace(/[^ぁ-ゖa-z]/g, '');
      for (const w of NG) {
        const hit = w.length <= 2 ? (plain === w || plain === w + 'め' || plain === w + 'やろう') : plain.includes(w);
        if (hit && !NG_ALLOW.some(a => a.includes(w) && plain.includes(a)) && !NG_DISP_OK.some(k => it.d.includes(k))) issues.ng.push(`${it.d}（${w}）`);
      }
      for (const gid of it.g) {
        const g = genres.find(x => x.id === gid);
        if (g && g.kanjiGrade && it.kg > g.kanjiGrade) issues.grade.push(`${g.name}: ${it.d}（${it.kg >= 7 ? '配当外' : it.kg + '年'}の漢字）`);
      }
      const rk = it.r + '|' + it.g[0];
      if (readingSeen.has(rk) && !it.en) issues.sameReading.push(`${readingSeen.get(rk)} / ${it.d}`);
      readingSeen.set(rk, it.d);
    }
    return issues;
  }

  function stats() {
    const perGenre = genres.map(g => ({ id: g.id, name: g.name, count: (byGenre.get(g.id) || []).length }));
    return { total: items.length, perGenre };
  }

  /** 条件で抽出。genres: 配列 / grade: 学年上限 / diff: [min,max] / keys: [min,max] */
  function query(q = {}) {
    let pool;
    if (q.genres && q.genres.length) {
      const s = new Set();
      for (const g of q.genres) for (const i of (byGenre.get(g) || [])) s.add(i);
      pool = [...s].map(i => items[i]);
    } else pool = items.filter(it => !it.g.includes('romaji') && !it.g.includes('story') && !it.g.includes('riddle'));
    if (!q.includeEnglish && !(q.genres && q.genres.includes('english'))) pool = pool.filter(it => !it.en);
    if (q.grade) pool = pool.filter(it => it.grade <= q.grade);
    if (q.diff) pool = pool.filter(it => it.diff >= q.diff[0] && it.diff <= q.diff[1]);
    if (q.keys) pool = pool.filter(it => it.keys >= q.keys[0] && it.keys <= q.keys[1]);
    if (q.sentence === false) pool = pool.filter(it => !genres.find(g => g.id === it.g[0]).sentence);
    if (q.sentence === true) pool = pool.filter(it => genres.find(g => g.id === it.g[0]).sentence);
    return pool;
  }

  const get = (i) => items[i];
  const genre = (id) => genres.find(g => g.id === id);
  return { build, validate, stats, query, get, genre, get genres() { return genres; }, get items() { return items; }, get built() { return built; } };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = Vocab;
