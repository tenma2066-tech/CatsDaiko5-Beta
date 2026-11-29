'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const R = require('../src/js/01-romaji.js');

/** keys を順に入力し、全て正解で完了するか */
function typeAll(reading, keys, opts) {
  const s = new R.Session(reading, opts);
  let t = 0;
  for (const k of keys) {
    const r = s.input(k, (t += 100));
    if (!r.ok) return { ok: false, at: k, s };
  }
  return { ok: s.done, s };
}
const accepts = (reading, keys, opts) => {
  const r = typeAll(reading, keys, opts);
  assert.ok(r.ok, `「${reading}」に "${keys}" が受理されるべき (失敗: ${r.at ?? '未完了'}, 残り ${r.s.remaining()})`);
};
const rejects = (reading, keys) => {
  const r = typeAll(reading, keys);
  assert.ok(!r.ok, `「${reading}」に "${keys}" は受理されないべき`);
};

test('基本の母音・清音', () => {
  accepts('あいうえお', 'aiueo');
  accepts('かきくけこ', 'kakikukeko');
  accepts('かきくけこ', 'cakicukeco');
  accepts('く', 'qu');
});

test('し・ち・つ・ふ・じ の複数表記', () => {
  for (const k of ['si', 'shi', 'ci']) accepts('し', k);
  for (const k of ['ti', 'chi']) accepts('ち', k);
  for (const k of ['tu', 'tsu']) accepts('つ', k);
  for (const k of ['hu', 'fu']) accepts('ふ', k);
  for (const k of ['zi', 'ji']) accepts('じ', k);
});

test('拗音', () => {
  for (const k of ['sya', 'sha', 'silya', 'sixya', 'shixya']) accepts('しゃ', k);
  for (const k of ['tya', 'cha', 'cya', 'tixya', 'chilya']) accepts('ちゃ', k);
  for (const k of ['zya', 'ja', 'jya', 'jilya']) accepts('じゃ', k);
  accepts('きょう', 'kyou');
  accepts('りゅう', 'ryuu');
  accepts('ぎゅうにゅう', 'gyuunyuu');
  accepts('ひゃく', 'hyaku');
});

test('小さい文字 x系・l系', () => {
  for (const k of ['xa', 'la']) accepts('ぁ', k);
  for (const k of ['xya', 'lya']) accepts('ゃ', k);
  accepts('ゎ', 'xwa');
  accepts('っ', 'xtu'); accepts('っ', 'ltsu');
});

test('促音の複数パターン', () => {
  for (const k of ['kitte', 'kixtute', 'kiltute', 'kixtsute', 'kiltsute']) accepts('きって', k);
  accepts('がっこう', 'gakkou');
  accepts('まっちゃ', 'maccha');
  accepts('まっちゃ', 'mattya');
  accepts('まっちゃ', 'matcha');
  accepts('ざっし', 'zasshi');
  accepts('ざっし', 'zassi');
  accepts('いっぱい', 'ippai');
  rejects('きって', 'kite');
});

test('「ん」の文脈判定', () => {
  accepts('かんじ', 'kanji');      // 子音の前は n 1回でOK
  accepts('かんじ', 'kannji');
  accepts('かんじ', "kan'ji");
  accepts('かんじ', 'kaxnji');
  accepts('ほん', 'honn');          // 語末は nn
  rejects('ほん', 'hon');           // 語末の n だけでは未確定
  accepts('こんにちは', 'konnnitiha'); // な行の前は nn が必要
  rejects('こんにちは', 'konnitiha'); // konni = こんい ではなく こに…にならない
  accepts('きんようび', 'kinnyoubi'); // や行の前
  rejects('きんようび', 'kinyoubi');  // kinyo = きにょ
  accepts('れんあい', "ren'ai");
  accepts('れんあい', 'rennai');
  accepts('しんぶん', 'shinbunn');
  accepts('みかん。', 'mikann.');
  accepts('てんき', 'tenki');
});

test('外来語特有の音', () => {
  accepts('ふぁいる', 'fairu');
  accepts('ふぁいる', 'fuxairu');
  accepts('てぃっしゅ', 'thisshu');
  accepts('てぃっしゅ', 'texissyu');
  accepts('ゔぁいおりん', 'vaiorinn');
  accepts('うぃんどう', 'uxinndou');
  accepts('うぃんどう', 'windou');
  accepts('でぃなー', 'dhina-');
  accepts('とぅ', 'twu');
  accepts('じぇっと', 'jetto');
  accepts('ちぇっく', 'chekku');
});

test('カタカナはひらがなとして判定', () => {
  accepts('コンピューター', 'konpyu-ta-');
  accepts('ヴァイオリン', 'vaiorinn');
  accepts('チョコレート', 'chokore-to');
});

test('入力途中で表記を切り替え', () => {
  // s → h（shi へ）も s → i（si）も受理
  const a = new R.Session('しか');
  assert.ok(a.input('s').ok); assert.ok(a.input('h').ok); assert.ok(a.input('i').ok);
  const b = new R.Session('しか');
  assert.ok(b.input('s').ok); assert.ok(b.input('i').ok);
  // t → s （tsu）
  const c = new R.Session('つき');
  assert.ok(c.input('t').ok); assert.ok(c.input('s').ok); assert.ok(c.input('u').ok);
  assert.equal(c.pos, 1);
});

test('ミスは位置を進めない・ミス数を数える', () => {
  const s = new R.Session('ねこ');
  assert.equal(s.input('m').ok, false);
  assert.equal(s.missCount, 1);
  assert.equal(s.pos, 0);
  assert.ok(s.input('n').ok);
  assert.ok(s.input('e').ok);
  assert.equal(s.pos, 1);
});

test('記号・数字・英字', () => {
  accepts('はい、そうです。', 'hai,soudesu.');
  accepts('すごい！', 'sugoi!');
  accepts('apple', 'apple');
  accepts('Apple', 'apple');      // 大文字小文字は区別しない
  accepts('2026ねん', '2026nenn');
  accepts('ラーメン', 'ra-menn');
  accepts('「はい」', '[hai]');
});

test('推奨表記（表示用）', () => {
  assert.equal(R.romanize('しんぶん', 'hepburn'), 'shinnbunn');
  assert.equal(R.romanize('しんぶん', 'kunrei'), 'sinnbunn');
  assert.equal(R.romanize('がっこう'), 'gakkou');
  assert.equal(R.romanize('ちゃ', 'hepburn'), 'cha');
  // 入力途中の表記に追従する
  const s = new R.Session('しゃしん', { style: 'kunrei' });
  s.input('s'); s.input('h');
  assert.ok(s.remaining().startsWith('a'), s.remaining());
});

test('個人の好み表記を優先表示', () => {
  const s = new R.Session('ち', { style: 'kunrei', personal: { 'ち': 'chi' } });
  assert.equal(s.remaining(), 'chi');
});

test('expectedKey と acceptableKeys', () => {
  const s = new R.Session('し', { style: 'hepburn' });
  assert.equal(s.expectedKey(), 's');
  s.input('s');
  const acc = s.acceptableKeys();
  assert.ok(acc.has('h') && acc.has('i'));
  const n = new R.Session('かんき');
  for (const k of 'kan') n.input(k);
  const acc2 = n.acceptableKeys();
  assert.ok(acc2.has('n') && acc2.has('k') && acc2.has("'"), [...acc2].join());
});

test('最短打鍵数', () => {
  assert.equal(R.minKeys('かんじ'), 5);   // ka n ji
  assert.equal(R.minKeys('ほん'), 4);     // ho nn
  assert.equal(R.minKeys('しゃしん'), 7); // sya si nn
  assert.equal(R.minKeys('がっこう'), 6);
});

test('入力可能性の検証', () => {
  assert.ok(R.validate('りんご').ok);
  assert.ok(!R.validate('林檎').ok);
  assert.ok(!R.validate('ゞ').ok);
});

test('かな直接入力（フリック）', () => {
  const s = new R.Session('ネコ');
  assert.ok(s.inputKana('ね').ok);
  assert.equal(s.inputKana('か').ok, false);
  assert.ok(s.inputKana('コ').ok);
  assert.ok(s.done);
});

test('不正入力への耐性', () => {
  const s = new R.Session('あ');
  assert.equal(s.input('').ok, false);
  assert.equal(s.input('ab').ok, false);
  assert.equal(s.input(null).ok, false);
  assert.equal(s.input(undefined).ok, false);
  assert.ok(s.input('a').ok);
  assert.equal(s.input('a').ok, false); // 完了後は受け付けない
});

test('ランダム化テスト: 推奨表記は必ず受理される', () => {
  const kana = 'あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをんがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽっー'.split('');
  const small = ['ゃ', 'ゅ', 'ょ'];
  const yoBase = 'きしちにひみりぎじびぴ'.split('');
  let seed = 12345;
  const rnd = (n) => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed % n; };
  for (let i = 0; i < 3000; i++) {
    let w = '';
    const len = 1 + rnd(8);
    for (let j = 0; j < len; j++) {
      if (rnd(6) === 0) w += yoBase[rnd(yoBase.length)] + small[rnd(3)];
      else w += kana[rnd(kana.length)];
    }
    if (w.startsWith('っ') || w.startsWith('ー')) w = 'あ' + w;
    for (const style of ['hepburn', 'kunrei']) {
      const plan = R.romanize(w, style);
      const r = typeAll(w, plan, { style });
      assert.ok(r.ok, `「${w}」推奨表記 ${plan} が受理されない (${style})`);
      assert.ok(plan.length >= R.minKeys(w));
    }
  }
});

test('かな⇔ローマ字の区切り表示', () => {
  const s = new R.Session('きって', { style: 'hepburn' });
  let seg = s.segments();
  assert.deepEqual(seg.map(x => x.k + ':' + x.r), ['き:ki', 'って:tte']);
  s.input('k'); s.input('i'); s.input('t');
  seg = s.segments();
  assert.equal(seg[0].state, 'done'); assert.equal(seg[1].state, 'cur'); assert.equal(seg[1].typed, 1);
  const c = new R.Session('チョコ', { style: 'hepburn' });
  for (const k of 'tyo') c.input(k);
  assert.deepEqual(c.segments().map(x => x.k + ':' + x.r + ':' + x.state), ['チョ:tyo:done', 'コ:ko:cur']);
  const n = new R.Session('かんじ'); for (const k of 'kanj') n.input(k);
  assert.deepEqual(n.segments().map(x => x.k + ':' + x.r), ['か:ka', 'ん:n', 'じ:ji']);
});
