// 学年配当の誤りを自動で正しい学年へ移す（配当外の漢字を含む語は削除）。対象ファイルを指定
'use strict';
const fs = require('fs'), path = require('path');
const load = require('./load');
const file = process.argv[2];
const X = load(['01-', '02-', '03-', '04-', '10-', '11-', '12-', '13-', '14-', '15-', '16-', '17-', '18-', '19-', '20-vocab']);
X.Vocab.build(X.VOCAB_SOURCES);
const moves = {}; let removed = 0, moved = 0;
let src = fs.readFileSync(file, 'utf8');
for (const it of X.Vocab.items) {
  for (const gid of it.g) {
    const g = X.Vocab.genre(gid);
    if (!g || !g.kanjiGrade || it.kg <= g.kanjiGrade) continue;
    const tok = `${it.d}|${it.r}`;
    const re = new RegExp(`(^|[ \\n])${tok.replace(/[|()]/g, '\\$&')}(?=[ \\n\`])`);
    if (!re.test(src)) continue;
    src = src.replace(re, '$1');
    if (it.kg >= 7) removed++; else { (moves[it.kg] = moves[it.kg] || []).push(tok); moved++; }
  }
}
for (const g of Object.keys(moves)) src += `\nVOCAB_SOURCES.push({ id: 'kanji${g}', name: '${g}ねんの漢字', icon: '${'①②③④⑤⑥'[g - 1]}', grade: ${g}, kanjiGrade: ${g}, data: \`\n${moves[g].join(' ')}\n\` });\n`;
fs.writeFileSync(file, src);
console.log(`moved ${moved}, removed ${removed}`);
