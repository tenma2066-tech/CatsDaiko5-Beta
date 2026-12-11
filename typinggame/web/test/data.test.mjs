import { test } from 'node:test';
import assert from 'node:assert/strict';
import KANJI from '../js/data/kanji-grades.js';
import { validate, crossCheck, FILES, consistent, allowedKanji } from './validate-data.mjs';

test('学年別漢字配当表: 80/160/200/202/193/191 = 1026字・重複なし', () => {
  const counts = [1, 2, 3, 4, 5, 6].map((g) => [...KANJI[g]].length);
  assert.deepEqual(counts, [80, 160, 200, 202, 193, 191]);
  const all = [1, 2, 3, 4, 5, 6].flatMap((g) => [...KANJI[g]]);
  assert.equal(new Set(all).size, 1026);
  assert.ok(all.every((c) => /\p{Script=Han}/u.test(c)));
  // 2020年の都道府県漢字は4年
  for (const c of '茨媛岡潟岐熊香佐埼崎滋鹿縄井沖栃奈梨阪阜') assert.ok(KANJI[4].includes(c), c);
});

test('検査そのものの動作', () => {
  assert.ok(consistent('大きい木', 'おおきいき'));
  assert.ok(consistent('パン', 'ぱん'));
  assert.ok(!consistent('大きい', 'おおきな'));
  assert.ok(!consistent('ねこ', 'いぬ'));
  assert.ok(allowedKanji(1).has('山'));
  assert.ok(!allowedKanji(1).has('海'));
  assert.ok(allowedKanji(2).has('海'));
});

for (const name of FILES) {
  test(`データ ${name}`, async () => {
    const { count, errs } = await validate(name);
    assert.ok(count > 0, `${name} が空`);
    assert.deepEqual(errs.slice(0, 30), [], `${name}: ${errs.length} 件のエラー`);
  });
}

test('英語: 中学の語は小学校の語と重ならない', async () => {
  assert.deepEqual((await crossCheck()).slice(0, 30), []);
});
