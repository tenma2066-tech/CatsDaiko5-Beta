#!/usr/bin/env node
/* 開発用ビルド: src/ を 1つの index.html にまとめる（公開側はビルド不要・index.html をそのまま置くだけ）
 *  - インラインの <script>/<style> の SHA-256 を計算して CSP に埋め込む
 *  - 危険なAPIの使用を検出したら失敗させる
 *  - 語彙データを検証し、重大な問題があれば失敗させる */
'use strict';
const fs = require('fs'), path = require('path'), crypto = require('crypto');
const root = path.join(__dirname, '..');
const src = path.join(root, 'src');
const jsDir = path.join(src, 'js');
const files = fs.readdirSync(jsDir).filter(f => f.endsWith('.js')).sort();
let js = '"use strict";\n' + files.map(f => `/* ---- ${f} ---- */\n` + fs.readFileSync(path.join(jsDir, f), 'utf8').replace(/^if \(typeof module !== 'undefined'.*$/gm, '')).join('\n');
const css = fs.readFileSync(path.join(src, 'style.css'), 'utf8');

// 1) 禁止パターン
const banned = [/\beval\s*\(/, /new\s+Function\s*\(/, /\.innerHTML\s*=/, /\.outerHTML\s*=/, /insertAdjacentHTML/, /document\.write/, /setTimeout\(\s*['"`]/, /setInterval\(\s*['"`]/, /<\/script/i];
const bad = [];
js.split('\n').forEach((line, i) => banned.forEach(re => { if (re.test(line)) bad.push(`${i + 1}: ${re} → ${line.trim().slice(0, 100)}`); }));
if (bad.length) { console.error('禁止パターンを検出:\n' + bad.join('\n')); process.exit(1); }

// 2) 語彙検証
const load = require('./load');
const X = load(['01-romaji', '02-kanji', '03-util', '04-guard', '10-', '11-', '12-', '13-', '14-', '15-', '16-', '17-', '18-', '19-', '20-vocab']);
const total = X.Vocab.build(X.VOCAB_SOURCES);
const issues = X.Vocab.validate();
const critical = issues.badReading.length + issues.mismatch.length + issues.grade.length + issues.ng.length;
if (critical) { console.error('語彙データに問題:', JSON.stringify({ badReading: issues.badReading.slice(0, 10), mismatch: issues.mismatch.slice(0, 10), grade: issues.grade.slice(0, 10), ng: issues.ng.slice(0, 10) }, null, 1)); process.exit(1); }

// 3) CSP
const sha = (s) => "'sha256-" + crypto.createHash('sha256').update(s, 'utf8').digest('base64') + "'";
const csp = [
  "default-src 'none'",
  `script-src ${sha(js)} 'self' https://unpkg.com/peerjs@1.5.4/`,
  `style-src ${sha(css)}`,
  "img-src 'self' data:",
  "connect-src 'self' https://0.peerjs.com wss://0.peerjs.com",
  "font-src 'none'", "media-src 'none'", "object-src 'none'", "frame-src 'none'", "worker-src 'none'", "manifest-src 'none'",
  "base-uri 'none'", "form-action 'none'",
].join('; ');
let html = fs.readFileSync(path.join(src, 'shell.html'), 'utf8');
html = html.replace('__CSP__', csp).replace('<style>__CSS__</style>', () => '<style>' + css + '</style>').replace('<script>__JS__</script>', () => '<script>' + js + '</script>');
fs.writeFileSync(path.join(root, 'index.html'), html);
const kb = (n) => (n / 1024).toFixed(0) + 'KB';
console.log(`index.html を生成: ${kb(Buffer.byteLength(html))}（JS ${kb(Buffer.byteLength(js))} / CSS ${kb(Buffer.byteLength(css))}）`);
console.log(`語彙: ${total}問（同ジャンル内の重複 ${issues.dupes.length}件は自動統合）`);
