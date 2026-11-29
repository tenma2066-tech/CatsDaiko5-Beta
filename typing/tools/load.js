// 開発用: src/js の各ファイルを1つの vm コンテキストに読み込む（テスト・検証専用。ゲーム本体では eval を使わない）
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm');
module.exports = function load(names, extra = {}) {
  const ctx = vm.createContext({ console, performance, crypto: globalThis.crypto, setTimeout, clearTimeout, setInterval, clearInterval, ...extra });
  const dir = path.join(__dirname, '..', 'src', 'js');
  const files = fs.readdirSync(dir).filter(f => f.endsWith('.js')).sort().filter(f => names.some(n => f.includes(n)));
  let code = files.map(f => fs.readFileSync(path.join(dir, f), 'utf8')).join('\n;\n');
  const exportNames = ['Romaji','KanjiGrades','Util','Errors','Guard','Vocab','VOCAB_SOURCES','Picker','Analysis','Progress','Store','Net','Proto','STORY'];
  code += '\n;globalThis.__x = {' + exportNames.map(n => `${n}: typeof ${n}!=='undefined'?${n}:undefined`).join(',') + '};';
  vm.runInContext(code.replace(/if \(typeof module[^\n]*\n/g, '\n'), ctx, { filename: 'bundle.js' });
  return ctx.__x;
};
