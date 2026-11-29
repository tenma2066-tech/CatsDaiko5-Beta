'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const load = require('../tools/load');
function mkLS(init = {}) { const m = new Map(Object.entries(init)); return { getItem: k => m.has(k) ? m.get(k) : null, setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k), _m: m }; }
const ALL = ['01-', '02-', '03-', '04-', '05-', '06-', '10-', '11-', '12-', '13-', '14-', '15-', '16-', '17-', '18-', '19-', '20-', '22-', '24-', '50-'];

test('Guard: 不正キーは捨て、型違いは拒否', () => {
  const { Guard } = load(['03-', '04-']);
  const { V } = Guard;
  const sc = V.obj({ a: V.int(0, 9), m: V.map(/^[a-z]+$/, V.int(0, 9), 5) });
  const bad = JSON.parse('{"a":1,"m":{"__proto__":{"x":1},"ok":2,"Bad":3}}');
  const out = Guard.check(sc, bad);
  assert.equal(out.a, 1); assert.equal(out.m.ok, 2); assert.equal(out.m.Bad, undefined);
  assert.equal(({}).x, undefined, 'Object.prototype が汚染されていない');
  assert.equal(Guard.check(sc, { a: '1', m: {} }), null);
  assert.equal(Guard.check(sc, { a: 1.5, m: {} }), null);
  assert.equal(Guard.check(sc, [1]), null);
});
test('Guard: URLハッシュは許可リストのみ', () => {
  const { Guard } = load(['03-', '04-']);
  const h = Guard.parseHash('#m=time&g=<script>&evil=1&t=60&gr=9', { m: /^[a-z]+$/, g: /^[a-z]+$/, t: /^[0-9]+$/, gr: /^[1-6]$/ });
  assert.deepEqual({ ...h }, { m: 'time', t: '60' });
  assert.deepEqual({ ...Guard.parseHash('#join=' + '%E0%A4%A'.repeat(3), { join: /./ }) }, {});
});
test('Util.safeParse: __proto__ を除去', () => {
  const { Util } = load(['03-']);
  const o = Util.safeParse('{"__proto__":{"polluted":1},"a":{"constructor":{"prototype":{"p":2}}}}');
  assert.equal(({}).polluted, undefined); assert.equal(Object.prototype.hasOwnProperty.call(o.a, 'constructor'), false, 'constructor キーは捨てられる');
  assert.equal(Util.safeParse('{bad json'), undefined);
  assert.equal(Util.safeParse('x'.repeat(10), 5), undefined);
});
test('Util.secureToken: 文字種と長さ・偏りなし', () => {
  const { Util } = load(['03-']);
  const seen = new Set();
  for (let i = 0; i < 200; i++) { const t = Util.secureToken(10); assert.match(t, /^[a-hj-km-np-z2-9]{10}$/); seen.add(t); }
  assert.equal(seen.size, 200);
});

test('Store: 既定・破損からの復旧・移行・未知キー除去', () => {
  const good = { v: 1, xp: 50, level: 3, stars: 9, evil: '<img onerror=alert(1)>', nick: 'ゆうしゃ', history: [{ t: 1, mode: 'time', genre: '', ms: 1000, correct: 10, miss: 1, words: 2, acc: 90.9, kpm: 600, wpm: 120, combo: 5, input: 'kbd' }] };
  let X = load(ALL, { localStorage: mkLS({ 'keypon.profile': JSON.stringify(good) }) });
  let p = X.Store.loadProfile();
  assert.equal(p.v, X.Store.VERSION); assert.equal(p.level, 3); assert.equal(p.evil, undefined); assert.equal(Object.keys(p.ghost).length, 0); assert.equal(p.history.length, 1);
  // 破損 → バックアップ
  X = load(ALL, { localStorage: mkLS({ 'keypon.profile': '{broken', 'keypon.profile.bak': JSON.stringify({ v: 3, level: 7 }) }) });
  p = X.Store.loadProfile(); assert.equal(p.level, 7); assert.equal(X.Store.status.reason, 'backup');
  // 両方破損 → 初期化
  X = load(ALL, { localStorage: mkLS({ 'keypon.profile': 'null', 'keypon.profile.bak': '[]' }) });
  p = X.Store.loadProfile(); assert.equal(p.level, 1); assert.equal(X.Store.status.reason, 'reset');
  // 型が違う部分だけ既定値へ
  X = load(ALL, { localStorage: mkLS({ 'keypon.profile': JSON.stringify({ v: 3, level: 'x', stars: -5, xp: 10 }) }) });
  p = X.Store.loadProfile(); assert.equal(p.level, 1); assert.equal(p.stars, 0); assert.equal(p.xp, 10);
});
test('Store: localStorage が使えない環境（プライベートモード等）', () => {
  const broken = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('quota'); }, removeItem() {} };
  const X = load(ALL, { localStorage: broken });
  const p = X.Store.loadProfile();
  assert.equal(p.level, 1);
  X.Store.saveProfile(p, true);
  assert.equal(X.Store.lsOk, false);
});
test('Store: インポートの厳密検証', () => {
  const X = load(ALL, { localStorage: mkLS() });
  assert.ok(X.Store.importJSON('{"app":"other"}').error);
  assert.ok(X.Store.importJSON('not json').error);
  assert.ok(X.Store.importJSON('x'.repeat(3_100_000)).error);
  const exp = X.Store.exportJSON(X.Store.DEFAULT_PROFILE(), X.Store.DEFAULT_SETTINGS());
  const r = X.Store.importJSON(exp);
  assert.ok(r.profile && r.settings);
  const evil = JSON.parse(exp); evil.profile.__proto__ = { hacked: true }; evil.profile.items = ['<script>'];
  const r2 = X.Store.importJSON(JSON.stringify(evil).replace('"items":["<script>"]', '"items":["<script>"],"__proto__":{"h":1}'));
  assert.ok(r2.profile); assert.equal(JSON.stringify(r2.profile.items), '[]', '不正なIDを含む配列は既定値へ'); assert.equal(({}).h, undefined);
});
test('Store: CSVインジェクション対策', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const csv = X.Store.toCSV([{ a: '=1+2', b: 'x,"y"' }], [['a', 'A'], ['b', 'B']]);
  assert.ok(csv.includes("'=1+2")); assert.ok(csv.includes('"x,""y"""'));
});

test('Picker: 直近3問を連続出題しない・最近の問題を下げる', () => {
  const X = load(ALL, { localStorage: mkLS() });
  X.Vocab.build(X.VOCAB_SOURCES);
  const pool = X.Vocab.query({ genres: ['animal'] });
  const pk = X.Picker.create({ pool, rnd: X.Util.seeded(1), adaptive: true, level: 2 });
  const seq = []; for (let i = 0; i < 400; i++) seq.push(pk.next().i);
  for (let i = 3; i < seq.length; i++) assert.ok(!seq.slice(i - 3, i).includes(seq[i]), '3問以内の重複なし');
  const distinct = new Set(seq.slice(0, 40)).size; assert.ok(distinct >= 36, '40問中の異なる問題数 ' + distinct);
});
test('Picker: 自動難易度調整', () => {
  const X = load(ALL, { localStorage: mkLS() });
  X.Vocab.build(X.VOCAB_SOURCES);
  const pk = X.Picker.create({ pool: X.Vocab.query({}), adaptive: true, level: 2 });
  for (let i = 0; i < 20; i++) pk.feedback({ correct: 20, miss: 0, ms: 5000, keys: 20 });
  assert.ok(pk.level > 4, '上手なら難しくなる ' + pk.level);
  for (let i = 0; i < 20; i++) pk.feedback({ correct: 5, miss: 5, ms: 9000, keys: 10 });
  assert.ok(pk.level < 2, 'ミスが多いとやさしくなる ' + pk.level);
});
test('Picker: 苦手文字を含む問題が増える', () => {
  const X = load(ALL, { localStorage: mkLS() });
  X.Vocab.build(X.VOCAB_SOURCES);
  const pool = X.Vocab.query({ grade: 6 });
  const count = (focus) => { const pk = X.Picker.create({ pool, rnd: X.Util.seeded(7), adaptive: false, weak: { kana: { 'ぬ': 1 }, keys: {} }, weakFocus: focus }); let n = 0; for (let i = 0; i < 600; i++) if (pk.next().r.includes('ぬ')) n++; return n; };
  assert.ok(count(1) > count(0) * 2, `${count(1)} vs ${count(0)}`);
});
test('Analysis: 記録・集計・苦手抽出・おすすめ', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const r = new X.Analysis.Recorder({ mode: 'time' });
  let t = 0;
  for (let i = 0; i < 50; i++) { r.key('a', 'a', true, t += 200); r.key('k', 'j', false, t += 200); }
  const s = r.summary(t);
  assert.equal(s.correct, 50); assert.equal(s.miss, 50); assert.equal(s.acc, 50);
  const st = X.Analysis.merge(X.Analysis.blank(), r.s);
  const w = X.Analysis.weakList(st.keys, 2);
  assert.equal(w[0].k, 'k');
  assert.ok(st.conf['k>j'] === 50);
  const p = X.Store.DEFAULT_PROFILE(); p.stats = st; p.history = [s, s, s];
  const rec = X.Analysis.recommend(p);
  assert.ok(rec.menu.some(m => m.mode === 'accuracy')); assert.ok(rec.menu.some(m => m.mode === 'weak'));
  assert.equal(X.Analysis.suspicious({ kpm: 1200, correct: 100 }), 'speed');
});
test('Progress: 報酬・レベル・実績・ミッション・ペット・おみせ', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const p = X.Store.DEFAULT_PROFILE();
  const s = { t: Date.now(), mode: 'time', genre: '', ms: 60000, correct: 200, miss: 2, words: 30, acc: 99, kpm: 200, wpm: 40, combo: 120, input: 'kbd' };
  const aw = X.Progress.award(p, { mode: 'time', cat: 'basic', summary: s, bestKey: 'time60:kbd' });
  assert.ok(aw.xp > 100 && aw.stars > 0);
  assert.ok(aw.ach.some(a => a.id === 'a_first'));
  assert.ok(aw.breakdown.some(b => b[0] === 'ていねいさ'), '正確さにも報酬');
  assert.ok(p.best['time60:kbd']);
  const aw2 = X.Progress.award(p, { mode: 'time', cat: 'basic', summary: { ...s, kpm: 250 }, bestKey: 'time60:kbd', score: 300 });
  assert.ok(aw2.breakdown.some(b => b[0] === 'じこベスト こうしん'), '上達にも報酬');
  p.stars = 100;
  assert.ok(X.Progress.buy(p, 'hat_cap').ok); assert.ok(!X.Progress.buy(p, 'hat_cap').ok, '二重購入不可');
  assert.ok(!X.Progress.buy(p, 'hat_crown').ok, '実績限定品は買えない');
  assert.ok(X.Progress.feedPet(p).ok);
  p.skillPts = 2; assert.ok(!X.Progress.learn(p, 's_hp'), '前提スキルが必要'); assert.ok(X.Progress.learn(p, 's_star')); assert.ok(X.Progress.learn(p, 's_hp'));
  // デイリーは日付で決まる（同じ日なら同じ）
  assert.deepEqual(X.Progress.todayMissions().map(m => m.id), X.Progress.todayMissions().map(m => m.id));
  // 保存・読み込みで壊れない
  const back = X.Store.sanitizeProfile(JSON.parse(JSON.stringify(p)));
  assert.equal(back.level, p.level); assert.equal(back.stars, p.stars); assert.equal(JSON.stringify(back.skills), JSON.stringify(p.skills)); assert.equal(back.season.feedCount, 1);
});

test('Proto: 正しいメッセージだけを受理', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const { Proto } = X;
  const ok = JSON.stringify({ t: 'word', s: 1, r: 'kp-abc', i: 0, k: 5, m: 0, ms: 900 });
  assert.ok(Proto.decode(ok, Proto.FROM_CLIENT));
  const cases = [
    { t: 'word', s: 1, r: 'kp-abc', i: 0, k: 5, m: 0, ms: 900, extra: 1 },     // 余分なキー
    { t: 'word', s: 1, r: 'kp-abc', i: -1, k: 5, m: 0, ms: 900 },              // 範囲外
    { t: 'word', s: '1', r: 'kp-abc', i: 0, k: 5, m: 0, ms: 900 },             // 型違い
    { t: 'start', s: 1, r: 'kp-abc', mode: 'race', words: [], at: 0, limit: 90000, boss: 0 }, // ホスト専用
    { t: 'nope', s: 1, r: 'kp-abc' },
    { t: 'stamp', s: 1, r: 'kp-abc', id: '<b>hi</b>' },                        // 定型外スタンプ
    { t: 'hello', s: 1, r: 'kp-abc', code: 'x', tok: 'abcdefghijkl', nick: 0, av: { color: 'coral', hat: 'none' }, ver: 1 },
  ];
  for (const c of cases) assert.equal(Proto.decode(JSON.stringify(c), Proto.FROM_CLIENT), null, JSON.stringify(c));
  assert.equal(Proto.decode('{"t":"word","__proto__":{"x":1}}', Proto.FROM_CLIENT), null);
  assert.equal(Proto.decode('x'.repeat(5000), Proto.FROM_CLIENT), null);
  assert.equal(Proto.decode(42, Proto.FROM_CLIENT), null);
  // ホストからの単語に HTML が入っていたら拒否
  const st = { t: 'start', s: 1, r: 'kp-abc', mode: 'race', words: [['<img src=x onerror=alert(1)>', 'あ']], at: 0, limit: 90000, boss: 0 };
  assert.equal(Proto.decode(JSON.stringify(st), Proto.FROM_HOST), null);
});
test('Proto: リプレイ・重複・別ルーム・頻度制限', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const g = new X.Proto.Gate('kp-room');
  assert.ok(g.pass({ s: 1, r: 'kp-room' }));
  assert.ok(!g.pass({ s: 1, r: 'kp-room' }), '同じ連番は拒否');
  assert.ok(!g.pass({ s: 0, r: 'kp-room' }), '古い連番は拒否');
  assert.ok(!g.pass({ s: 5, r: 'kp-other' }), '別ルームは拒否');
  let passed = 0; for (let i = 10; i < 200; i++) if (g.pass({ s: i, r: 'kp-room' })) passed++;
  assert.ok(passed <= 45, '短時間の大量送信は制限 ' + passed);
});
test('Proto: 招待コード（高エントロピー・形式検証）', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const r = X.Proto.newRoom();
  const code = r.hostId.slice(3) + '-' + r.secret;
  const c = X.Proto.parseCode(code.toUpperCase());
  assert.equal(c.host, r.hostId); assert.equal(c.secret, r.secret);
  assert.equal(X.Proto.parseCode('abc'), null); assert.equal(X.Proto.parseCode('<script>-aaaaaaaa'), null);
  // エントロピー: 31^18 ≒ 2^89
  assert.ok(Math.log2(31) * 18 > 88);
});
test('Proto: 異常な入力速度の検出', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const item = ['きょうりゅう', 'きょうりゅう'];
  assert.equal(X.Proto.plausibleWord(item, 8, 2000, 10000, 0), '');
  assert.equal(X.Proto.plausibleWord(item, 3, 2000, 10000, 0), 'keys');
  assert.equal(X.Proto.plausibleWord(item, 8, 50, 10000, 0), 'fast');
  assert.equal(X.Proto.plausibleWord(item, 8, 1000, 3000, 60), 'rate');
});

test('語彙: 重複を除いて10,000問以上・重大な問題0件', () => {
  const X = load(ALL, { localStorage: mkLS() });
  const n = X.Vocab.build(X.VOCAB_SOURCES);
  assert.ok(n >= 10000, '問題数 ' + n);
  const v = X.Vocab.validate();
  for (const k of ['badReading', 'mismatch', 'ng', 'grade']) assert.equal(v[k].length, 0, k + ': ' + v[k].slice(0, 3).join(' / '));
});
test('語彙: NG語チェックは不適切な語をきちんと検出する', () => {
  const X = load(ALL, { localStorage: mkLS() });
  X.Vocab.build([{ id: 't', name: 't', icon: '', grade: 1, data: 'ばか しね ころすぞ うごかす ばかり' }]);
  const ng = X.Vocab.validate().ng.join(' ');
  assert.ok(ng.includes('ばか（') && ng.includes('しね') && ng.includes('ころすぞ'), ng);
  assert.ok(!ng.includes('うごかす') && !ng.includes('ばかり（'), ng);
});
test('Store: v3 → v4 の移行（実力テスト・RPGそうびの追加）', () => {
  const X = load(ALL, { localStorage: mkLS({ 'keypon.profile': JSON.stringify({ v: 3, level: 5, stars: 40 }) }) });
  const p = X.Store.loadProfile();
  assert.equal(p.v, 4); assert.equal(p.level, 5); assert.equal(p.gear.w, 0); assert.equal(p.placement.level, 0);
  const bad = X.Store.sanitizeProfile({ v: 4, gear: { w: 99, s: -1 }, placement: { t: 'x' } });
  assert.equal(bad.gear.w, 0, '範囲外の装備は既定値へ'); assert.equal(bad.placement.t, 0);
});
