import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  createJaMatcher, createEnMatcher, setPreferredStyle, ROMAJI_TABLE, normalizeKana, toRomaji, isTypeable,
} from '../js/engine/romaji.js';

/** 全キーを打って最後まで行けたか（途中で弾かれたら false） */
function typeAll(kana, keys) {
  const m = createJaMatcher(kana);
  for (const c of keys) {
    const r = m.input(c);
    if (!r.ok) return false;
  }
  return m.done;
}
const accepts = (kana, keys) => assert.ok(typeAll(kana, keys), `${kana} は "${keys}" で打てるはず`);
const rejects = (kana, keys) => assert.ok(!typeAll(kana, keys), `${kana} は "${keys}" で打てないはず`);

test('表のすべてのかなが、すべての綴りで打てる', () => {
  let n = 0;
  for (const [kana, list] of Object.entries(ROMAJI_TABLE)) {
    for (const r of list) { accepts(kana, r); n++; }
  }
  assert.ok(n > 250, `綴りの数 ${n}`);
});

test('カタカナ・全角も打てる', () => {
  accepts('カタカナ', 'katakana');
  accepts('ヴァイオリン', 'vaiorinn');
  accepts('ＡＢＣ', 'abc');
  accepts('１２３', '123');
  accepts('ﾊﾟﾝ', 'pann');
  assert.equal(normalizeKana('ガッコウ'), 'がっこう');
  assert.equal(normalizeKana('ＡＢＣ１'), 'ABC1');
});

test('かなを1文字ずつ: 清音・濁音・半濁音・小さい字', () => {
  accepts('あいうえお', 'aiueo');
  accepts('かきくけこ', 'kakikukeko');
  accepts('かきくけこ', 'cakicukeco');
  accepts('さしすせそ', 'sasisuseso');
  accepts('さしすせそ', 'sacisuceso');
  accepts('たちつてと', 'tatituteto');
  accepts('たちつてと', 'tachitsuteto');
  accepts('はひふへほ', 'hahihuheho');
  accepts('はひふへほ', 'hahifuheho');
  accepts('ざじずぜぞ', 'zazizuzezo');
  accepts('ざじずぜぞ', 'zajizuzezo');
  accepts('だぢづでど', 'dadidudedo');
  accepts('ぁぃぅぇぉ', 'xalixulexo');
  accepts('ゃゅょゎ', 'xyalyuxyoxwa');
});

test('ん', () => {
  accepts('しんや', 'shinnya');
  accepts('しんや', 'sinnya');
  accepts('しんや', 'shixnya');
  accepts('しんや', "shin'ya");
  rejects('しんや', 'shinya');
  accepts('きんえん', 'kinnenn');
  accepts('きんえん', "kin'enn");
  rejects('きんえん', 'kinenn');
  rejects('きんえん', 'kinnen'); // 最後の ん は n 1つでは終わらない
  accepts('おんなのこ', 'onnnanoko');
  rejects('おんなのこ', 'onnanoko');
  accepts('せんせい', 'sensei');
  accepts('せんせい', 'sennsei');
  accepts('せんせい', 'cencei');
  accepts('かんじ', 'kanji');
  accepts('かんじ', 'kanzi');
  accepts('かんじ', 'kannji');
  accepts('かんじ', 'kannzi');
  accepts('かんじ', 'kaxnji');
  accepts('3ねん', '3nenn');
  accepts('３ねん', '3nenn');
  accepts('ほんを', 'honnwo');
  accepts('ほんを', 'honwo');
  accepts('ん', 'nn');
  accepts('ん', 'xn');
  rejects('ん', 'n');
  accepts('こんにちは', 'konnnichiha');
  accepts('こんにちは', 'konnnitiha');
  rejects('こんにちは', 'konnichiha');
  accepts('てんき', 'tenki');
  accepts('みんな', 'minnna');
  rejects('みんな', 'minna');
});

test('っ', () => {
  accepts('がっこう', 'gakkou');
  accepts('がっこう', 'gaccou');
  accepts('がっこう', 'gaxtukou');
  accepts('がっこう', 'galtukou');
  accepts('がっこう', 'gaxtsukou');
  accepts('がっこう', 'galtsukou');
  rejects('がっこう', 'gakou');
  accepts('まっちゃ', 'maccha');
  accepts('まっちゃ', 'mattya');
  accepts('まっちゃ', 'matcha');
  accepts('まっちゃ', 'maccya');
  accepts('まっちゃ', 'macchixya');
  accepts('まっちゃ', 'maxtucha');
  accepts('ちょっと', 'chotto');
  accepts('ちょっと', 'tyotto');
  accepts('ちょっと', 'cyotto');
  accepts('ちょっと', 'chixyotto');
  accepts('ちょっと', 'tilyoltuto');
  accepts('きって', 'kitte');
  accepts('しっぽ', 'shippo');
  accepts('ざっし', 'zassi');
  accepts('ざっし', 'zasshi');
  accepts('ざっし', 'zacci');
  accepts('あっ', 'axtu');
  rejects('あっ', 'att');
  rejects('あっあ', 'aaa');
});

test('外来音', () => {
  accepts('ふぁいる', 'fairu');
  accepts('ふぁいる', 'fwairu');
  accepts('ふぁいる', 'fuxairu');
  accepts('ふぁいる', 'hulairu');
  accepts('ぱーてぃー', 'pa-thi-');
  accepts('ぱーてぃー', 'pa-texi-');
  accepts('ぱーてぃー', 'pa-teli-');
  rejects('ぱーてぃー', 'pa-ti-');
  accepts('ゔぁいおりん', 'vaiorinn');
  accepts('ゔぁいおりん', 'vuxaiorinn');
  accepts('でゅえっと', 'dhuetto');
  accepts('うぃんたー', 'winnta-');
  accepts('うぃんたー', 'whinta-');
  accepts('うぃんたー', 'uxinta-');
  accepts('くぁ', 'qa');
  accepts('くぁ', 'kwa');
  accepts('いぇい', 'yei');
  accepts('ちぇっく', 'chekku');
  accepts('じぇっと', 'jetto');
  accepts('てぃっしゅ', 'thisshu');
});

test('拗音', () => {
  accepts('しゃしん', 'shashinn');
  accepts('しゃしん', 'syasinn');
  accepts('しゃしん', 'sixyasinn');
  accepts('しゃしん', 'shilyasinn');
  accepts('じゅう', 'juu');
  accepts('じゅう', 'zyuu');
  accepts('じゅう', 'jyuu');
  accepts('じゅう', 'jixyuu');
  accepts('きょう', 'kyou');
  accepts('きょう', 'kixyou');
  accepts('りょこう', 'ryokou');
  accepts('ぎゅうにゅう', 'gyuunyuu');
  accepts('ちゃ', 'cha');
  accepts('ちゃ', 'tya');
  accepts('ちゃ', 'cya');
});

test('こ・ん・に・ち・は（表記をまぜて）', () => {
  for (const s of ['konnnitiha', 'konnnichiha', 'coxnnichiha', "kon'nitiha", 'konnnichiha']) {
    accepts('こんにちは', s);
  }
  accepts('こ・ん・に・ち・は', 'ko/nn/ni/ti/ha');
  accepts('こ・ん・に・ち・は', 'co/n/ni/chi/ha'); // ・の前の ん は n 1つでよい
});

test('記号', () => {
  accepts('はい、そうです。', 'hai,soudesu.');
  accepts('すごい！', 'sugoi!');
  accepts('なに？', 'nani?');
  accepts('けーき', 'ke-ki');
  accepts('あ い', 'a i');
});

test('まちがったキーは受け付けず miss が増える', () => {
  const m = createJaMatcher('ねこ');
  assert.deepEqual(m.input('m'), { ok: false, done: false });
  assert.equal(m.miss, 1);
  assert.equal(m.keys, 0);
  assert.equal(m.typed, '');
  assert.deepEqual(m.input('n'), { ok: true, done: false });
  assert.deepEqual(m.input('o'), { ok: false, done: false });
  assert.deepEqual(m.input('e'), { ok: true, done: false });
  m.input('k');
  assert.deepEqual(m.input('o'), { ok: true, done: true });
  assert.equal(m.done, true);
  assert.equal(m.keys, 4);
  assert.equal(m.miss, 2);
  assert.equal(m.typed, 'neko');
  assert.equal(m.rest, '');
  assert.equal(m.progress, 1);
  assert.deepEqual(m.nextKeys, []);
  // 終わったあとの入力は ok:false・miss は増えない
  assert.deepEqual(m.input('a'), { ok: false, done: true });
  assert.equal(m.miss, 2);
});

test('大文字・CapsLock でも打てる。修飾キー名は無視', () => {
  const m = createJaMatcher('か');
  const r = m.input('Shift');
  assert.equal(r.ok, false);
  assert.equal(r.ignored, true);
  assert.equal(m.miss, 0);
  assert.equal(m.input('K').ok, true);
  assert.equal(m.input('Ａ').ok, true);
  assert.equal(m.done, true);
});

test('途中で表記を切り替えられる（s→h→i）', () => {
  setPreferredStyle('kunrei');
  try {
    const m = createJaMatcher('し');
    assert.equal(m.rest, 'si');
    m.input('s');
    assert.equal(m.rest, 'i');
    assert.ok(m.nextKeys.includes('i') && m.nextKeys.includes('h'));
    assert.equal(m.nextKeys[0], 'i');
    assert.equal(m.input('h').ok, true);
    assert.equal(m.rest, 'i');
    assert.deepEqual(m.nextKeys, ['i']);
    assert.equal(m.input('i').ok, true);
    assert.equal(m.done, true);
    assert.equal(m.typed, 'shi');
  } finally {
    setPreferredStyle('hepburn');
  }
  const m2 = createJaMatcher('しゃしん');
  assert.equal(m2.rest, 'shashinn');
  m2.input('s');
  assert.equal(m2.rest, 'hashinn');
  m2.input('y');
  assert.equal(m2.rest, 'ashinn');
  m2.input('a');
  assert.equal(m2.rest, 'shinn');
  m2.input('s'); m2.input('i');
  assert.equal(m2.rest, 'nn');
  // ち: t → (ti) / c → (chi)
  const m3 = createJaMatcher('ち');
  m3.input('t');
  assert.equal(m3.rest, 'i');
  assert.ok(m3.nextKeys.includes('i'));
  const m4 = createJaMatcher('ち');
  m4.input('c');
  assert.equal(m4.rest, 'hi');
});

test('setPreferredStyle で rest の表記が変わる', () => {
  assert.equal(createJaMatcher('しんぶん').rest, 'shinbunn');
  assert.equal(toRomaji('ちょっと'), 'chotto');
  assert.equal(toRomaji('ふじさん'), 'fujisann');
  setPreferredStyle('kunrei');
  try {
    assert.equal(createJaMatcher('しんぶん').rest, 'sinbunn');
    assert.equal(toRomaji('ちょっと'), 'tyotto');
    assert.equal(toRomaji('ふじさん'), 'huzisann');
    assert.equal(toRomaji('しゃしん'), 'syasinn');
  } finally {
    setPreferredStyle('hepburn');
  }
  assert.throws(() => setPreferredStyle('nihon'));
});

test('nextKeys と rest', () => {
  const m = createJaMatcher('かんじ');
  assert.equal(m.rest, 'kanji');
  assert.deepEqual(m.nextKeys, ['k', 'c']);
  m.input('k'); m.input('a');
  assert.equal(m.rest, 'nji');
  assert.deepEqual(m.nextKeys.slice(0, 1), ['n']);
  assert.ok(m.nextKeys.includes('x'));
  m.input('n');
  assert.equal(m.rest, 'ji');
  assert.ok(['j', 'z', 'n', "'"].every((k) => m.nextKeys.includes(k)));
  m.input('n');
  assert.equal(m.rest, 'ji');
  assert.ok(m.nextKeys.includes('j') && m.nextKeys.includes('z'));
  assert.ok(!m.nextKeys.includes('n'));

  const y = createJaMatcher('しんや');
  y.input('s'); y.input('h'); y.input('i'); y.input('n');
  assert.equal(y.rest, 'nya');
  assert.equal(y.nextKeys[0], 'n');
  assert.ok(!y.nextKeys.includes('y'));

  const g = createJaMatcher('がっこう');
  assert.equal(g.rest, 'gakkou');
  g.input('g'); g.input('a');
  assert.equal(g.rest, 'kkou');
  assert.ok(['k', 'c', 'x', 'l'].every((k) => g.nextKeys.includes(k)));
  g.input('x');
  assert.equal(g.rest, 'tukou');
});

test('units（かな単位の進み具合）', () => {
  const m = createJaMatcher('しゃしん');
  let u = m.units;
  assert.deepEqual(u.map((x) => x.kana), ['しゃ', 'し', 'ん']);
  assert.deepEqual(u.map((x) => x.state), ['cur', 'todo', 'todo']);
  m.input('s'); m.input('h');
  u = m.units;
  assert.deepEqual(u[0], { kana: 'しゃ', typed: 'sh', rest: 'a', state: 'cur' });
  m.input('a');
  u = m.units;
  assert.deepEqual(u[0], { kana: 'しゃ', typed: 'sha', rest: '', state: 'done' });
  assert.equal(u[1].state, 'cur');

  // っ は次の子音と組で打つが、units ではかなごとに分かれる
  const g = createJaMatcher('がっこう');
  assert.deepEqual(g.units.map((x) => [x.kana, x.rest]), [['が', 'ga'], ['っ', 'k'], ['こ', 'ko'], ['う', 'u']]);
  g.input('g'); g.input('a'); g.input('k');
  assert.deepEqual(g.units.map((x) => x.state), ['done', 'done', 'cur', 'todo']);

  // ん + 子音
  const k = createJaMatcher('かんじ');
  k.input('k'); k.input('a'); k.input('n');
  assert.deepEqual(k.units.map((x) => [x.kana, x.typed, x.rest, x.state]),
    [['か', 'ka', '', 'done'], ['ん', 'n', '', 'done'], ['じ', '', 'ji', 'cur']]);

  // き + ゃ に分けて打ったとき
  const c = createJaMatcher('きゃ');
  c.input('k'); c.input('i');
  assert.deepEqual(c.units.map((x) => [x.kana, x.state]), [['き', 'done'], ['ゃ', 'cur']]);
  assert.equal(c.rest, 'xya');
});

test('units の かな をつなげると元の文字列・typed + rest の整合（大量ランダム）', () => {
  const words = ['がっこう', 'こんにちは', 'まっちゃ', 'ちょっと', 'ふぁいる', 'ぱーてぃー', 'ゔぁいおりん', 'かんじ', 'おんなのこ', 'せんせい',
    '3ねん', 'しんや', 'きんえん', 'じゅんばん', 'ぎゅうにゅう', 'きっぷ', 'ほっかいどう', 'でんしゃ', 'うぃんどう', 'しゅっぱつ'];
  for (const w of words) {
    const m = createJaMatcher(w);
    let guard = 0;
    while (!m.done && guard++ < 200) {
      assert.equal(m.units.map((x) => x.kana).join(''), m.kana);
      assert.equal(m.units.map((x) => x.rest).join(''), m.rest);
      // nextKeys のどれを押しても受け付ける
      const nk = m.nextKeys;
      assert.ok(nk.length > 0);
      for (const key of nk) {
        const probe = createJaMatcher(w);
        for (const c of m.typed) probe.input(c);
        assert.equal(probe.input(key).ok, true, `${w} ${m.typed}+${key}`);
      }
      // ランダムな nextKeys を選んで進む（rest の先頭なら必ず最後まで行ける）
      const pick = nk[Math.floor(Math.random() * nk.length)];
      const r = m.input(pick);
      assert.equal(r.ok, true);
    }
    assert.ok(m.done || guard < 200);
  }
});

test('rest どおりに打てば必ず終わる（いろいろな語）', () => {
  const words = ['あいうえお', 'きゃきゅきょ', 'っぽ', 'んー', 'ほっかいどう', 'まっちゃ', 'こ・ん・に・ち・は', 'ヴァイオリン', 'ティッシュ', 'すごい！'];
  for (const style of ['hepburn', 'kunrei']) {
    setPreferredStyle(style);
    for (const w of words) {
      const m = createJaMatcher(w);
      let n = 0;
      while (!m.done && n++ < 100) assert.equal(m.input(m.rest[0]).ok, true, `${w} ${style}`);
      assert.ok(m.done, `${w} ${style}`);
    }
  }
  setPreferredStyle('hepburn');
});

test('progress', () => {
  const m = createJaMatcher('いぬ');
  assert.equal(m.progress, 0);
  m.input('i');
  assert.ok(Math.abs(m.progress - 1 / 3) < 1e-9);
});

test('isTypeable / toRomaji', () => {
  assert.equal(isTypeable('ねこ'), true);
  assert.equal(isTypeable('猫'), false);
  assert.equal(isTypeable(''), false);
  assert.equal(toRomaji('猫'), null);
});

test('英語マッチャ', () => {
  const m = createEnMatcher('I like Cats.');
  assert.equal(m.rest, 'I like Cats.');
  assert.deepEqual(m.nextKeys, ['I', 'i']);
  assert.equal(m.input('i').ok, true); // 既定は大文字小文字を区別しない
  assert.equal(m.input('x').ok, false);
  assert.equal(m.miss, 1);
  for (const c of ' like cats.') assert.equal(m.input(c).ok, true);
  assert.equal(m.done, true);
  assert.equal(m.typed, 'I like Cats.');
  assert.equal(m.keys, 12);
  assert.equal(m.progress, 1);

  const s = createEnMatcher('Tom', { caseSensitive: true });
  assert.equal(s.input('t').ok, false);
  assert.deepEqual(s.nextKeys, ['T']);
  assert.equal(s.input('T').ok, true);
  assert.deepEqual(s.units.map((u) => u.state), ['done', 'cur', 'todo']);
  assert.deepEqual(s.units[0], { kana: 'T', typed: 'T', rest: '', state: 'done' });

  const q = createEnMatcher('it’s');
  for (const c of "it's") assert.equal(q.input(c).ok, true);
  assert.equal(q.done, true);
  assert.equal(createEnMatcher('ＡＢ').rest, 'AB');
  assert.equal(createEnMatcher('a').input('Shift').ignored, true);
});

test('1キーあたりの速さ', () => {
  const long = 'きょうは、がっこうで ともだちと いっしょに ぱーてぃーの じゅんびを しました。'.repeat(3);
  const m = createJaMatcher(long);
  const t0 = performance.now();
  let n = 0;
  while (!m.done) { m.input(m.rest[0]); n++; }
  const per = (performance.now() - t0) / n;
  assert.ok(per < 2, `1キー ${per.toFixed(3)}ms`);
});
