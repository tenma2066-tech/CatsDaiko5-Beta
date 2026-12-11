// タイピングRPG・しりとりの計算とデータのテスト（node --test）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CHAPTERS, ENEMIES, findStage, stageId } from '../js/app/rpg/story.js';
import { normRpg, gainExp, expNext, maxHp, unlocked, currentChapter, makeEnemy, damage, starsFor, barrierTime, baseInterval } from '../js/app/rpg/core.js';
import { lastKana, endsN, canStart, turnSeconds } from '../js/app/shiritori-rules.js';
import { isTypeable } from '../js/engine/romaji.js';

test('章とステージ：5章・4〜6ステージ・最後はボス・てきは全部ある', () => {
  assert.equal(CHAPTERS.length, 5);
  for (const ch of CHAPTERS) {
    assert.ok(ch.stages.length >= 4 && ch.stages.length <= 6, ch.id + ' stages');
    ch.stages.forEach((st, i) => {
      for (const e of st.enemies) assert.ok(ENEMIES[e], `${ch.id}-${i + 1} ${e}`);
      const last = i === ch.stages.length - 1;
      assert.equal(st.enemies.some(e => ENEMIES[e].boss), last, `${ch.id}-${i + 1} boss`);
      assert.ok(st.name[0] && st.name[1]);
    });
    assert.ok(ch.intro.length && ch.outro.length);
  }
  for (const [id, e] of Object.entries(ENEMIES)) {
    assert.ok(e.name[0] && e.name[1] && e.art.shape && e.art.c1, id);
    if (e.boss) assert.ok(e.patterns.length && e.lines.length === 2, id);
  }
  assert.equal(findStage('1-4').boss, true);
  assert.equal(findStage('9-1'), null);
  assert.equal(findStage('1-9'), null);
  assert.equal(stageId(2, 0), '2-1');
});

test('セーブの整え方：こわれた値でも動く', () => {
  const r = normRpg({ lv: 999, exp: -5, items: { heal: 50 }, stars: { '1-1': 9, bad: 1, '__proto__': 1 }, seen: { in1: true, x: 1 } });
  assert.equal(r.lv, 30); assert.equal(r.exp, 0); assert.equal(r.items.heal, 9); assert.equal(r.items.shield, 1);
  assert.deepEqual(r.stars, { '1-1': 3 }); assert.deepEqual(r.seen, { in1: 1 });
  assert.deepEqual(normRpg(null).lv, 1);
  assert.deepEqual(normRpg([1, 2]).items, { heal: 1, shield: 1 });
});

test('EXP とレベルアップ', () => {
  const r = normRpg({});
  assert.equal(gainExp(r, expNext(1) - 1), 0);
  assert.equal(r.lv, 1);
  assert.equal(gainExp(r, 1 + expNext(2)), 2);
  assert.equal(r.lv, 3); assert.equal(r.exp, 0);
  assert.ok(maxHp(3) > maxHp(1));
});

test('ステージの解放：前のステージ・前の章のボス', () => {
  const r = normRpg({});
  assert.ok(unlocked(r, 1, 0)); assert.ok(!unlocked(r, 1, 1)); assert.ok(!unlocked(r, 2, 0));
  r.stars['1-1'] = 1; assert.ok(unlocked(r, 1, 1));
  r.stars['1-2'] = 1; r.stars['1-3'] = 1; r.stars['1-4'] = 2;
  assert.ok(unlocked(r, 2, 0)); assert.equal(currentChapter(r), 2);
});

test('ダメージ：長い・ノーミス・コンボで強く、ミスで弱く', () => {
  const base = damage({ lv: 1, keys: 6, avgKeys: 6, miss: 1, combo: 0 }).dmg;
  assert.ok(damage({ lv: 1, keys: 12, avgKeys: 6, miss: 1, combo: 0 }).dmg > base);
  assert.ok(damage({ lv: 1, keys: 6, avgKeys: 6, miss: 0, combo: 0 }).dmg > base);
  assert.ok(damage({ lv: 1, keys: 6, avgKeys: 6, miss: 4, combo: 0 }).dmg < base);
  assert.ok(damage({ lv: 1, keys: 6, avgKeys: 6, miss: 1, combo: 40 }).dmg > base);
  assert.ok(damage({ lv: 10, keys: 6, avgKeys: 6, miss: 1, combo: 0 }).dmg > base);
  assert.equal(damage({ lv: 1, keys: 6, avgKeys: 6, miss: 0, combo: 30 }).crit, true);
  assert.ok(damage({ lv: 1, keys: 1, avgKeys: 20, miss: 20, combo: 0 }).dmg >= 1);
});

test('学年で むずかしさが かわる', () => {
  assert.ok(baseInterval(1) > baseInterval(7));
  assert.ok(barrierTime(1, 6) > barrierTime(7, 6));
  assert.ok(barrierTime(4, 12) > barrierTime(4, 4));
  const ch = CHAPTERS[0];
  assert.ok(makeEnemy('pochi', ch, 1).interval > makeEnemy('pochi', ch, 7).interval);
  const b5 = makeEnemy('zazaan', CHAPTERS[4], 4), b1 = makeEnemy('mogura', ch, 4);
  assert.ok(b5.hp > b1.hp && b5.atk > b1.atk && b5.exp > b1.exp);
  assert.equal(starsFor({ acc: 0.95, hpLeft: 30, hpMax: 40 }), 3);
  assert.equal(starsFor({ acc: 0.5, hpLeft: 1, hpMax: 40 }), 1);
});

test('しりとりの さいごの もじ', () => {
  assert.equal(lastKana('しりとり'), 'り');
  assert.equal(lastKana('すーぱー'), 'ぱ');
  assert.equal(lastKana('きしゃ'), 'や');
  assert.equal(lastKana('きって'), 'て');
  assert.equal(lastKana('がっこう'), 'う');
  assert.ok(endsN('りんご') === false && endsN('みかん') === true);
  assert.ok(canStart('りす') && !canStart('んじゃめな') && !canStart('ーあ'));
  assert.ok(turnSeconds(1) > turnSeconds(7));
});

test('しりとり：どの学年でも「しりとり」の つぎ（り）から つづけられる', async () => {
  for (let g = 1; g <= 7; g++) {
    const words = [];
    for (let i = 1; i <= Math.max(2, g); i++) words.push(...(await import(`../js/data/ja-g${i}.js`)).default);
    const ri = words.filter(x => /^[ぁ-ゖー]{2,}$/.test(x.k) && x.k[0] === 'り' && !endsN(x.k) && isTypeable(x.k));
    assert.ok(ri.length >= 2, `小${g}: り ${ri.length}`);
  }
});
