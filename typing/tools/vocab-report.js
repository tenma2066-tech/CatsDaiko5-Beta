'use strict';
const load = require('./load');
const X = load(['01-', '02-', '03-', '04-', '10-', '11-', '12-', '13-', '14-', '15-', '16-', '17-', '18-', '19-', '20-vocab']);
const n = X.Vocab.build(X.VOCAB_SOURCES);
const issues = X.Vocab.validate();
const st = X.Vocab.stats();
console.log('ユニーク問題数:', n);
console.log(st.perGenre.map(g => `${g.name}:${g.count}`).join('  '));
for (const k of Object.keys(issues)) {
  console.log(`\n[${k}] ${issues[k].length}件`);
  issues[k].slice(0, 60).forEach(s => console.log('  ' + s));
}
const diffs = {}; X.Vocab.items.forEach(i => diffs[i.diff] = (diffs[i.diff] || 0) + 1);
console.log('\n難易度分布', JSON.stringify(diffs));
process.exitCode = (issues.badReading.length || issues.mismatch.length || issues.grade.length) ? 1 : 0;
