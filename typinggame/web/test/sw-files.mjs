// sw.js の FILES（オフライン用に先に入れておくファイルの一覧）を、web/ の中身から作り直す。
//   node typinggame/web/test/sw-files.mjs          … 書きかえる
//   node typinggame/web/test/sw-files.mjs --check  … ずれていたら 1 で終わる
// 本番ではデプロイ（deploy/vps/remote-setup.sh 4.97）が同じことをして、版（VERSION）も中身から決める。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const WEB = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
// ゲームとは別の単独ページ（/adhd・/bench）。オフライン用の一覧には入れない（sw.js もさわらない）
const SEPARATE = new Set(['adhd', 'bench']);
const EXT = /\.(js|mjs|css|html|svg|png|webmanifest|json|woff2)$/;

export function listFiles() {
  const out = [];
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (e.name.startsWith('.') || e.name === 'test' || e.name === 'node_modules' || (d === WEB && SEPARATE.has(e.name))) continue;
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (EXT.test(e.name) && e.name !== 'sw.js') out.push(path.relative(WEB, p).split(path.sep).join('/'));
    }
  };
  walk(WEB);
  return ['./', ...out.sort()];
}

/** sw.js の中身の FILES を いまの一覧に差しかえた文字列（E2E のサーバーも使う） */
export function swWithFiles(src) {
  return src.replace(/\/\*FILES\*\/.*?\/\*END\*\//s, '/*FILES*/' + JSON.stringify(listFiles()) + '/*END*/');
}

const swPath = path.join(WEB, 'sw.js');
const main = process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;
const src = main ? fs.readFileSync(swPath, 'utf8') : '';
const next = main ? swWithFiles(src) : '';
if (!main) { /* 読みこまれただけ */ } else if (process.argv.includes('--check')) {
  if (next !== src) { console.error('sw.js の FILES が古い（node typinggame/web/test/sw-files.mjs で直す）'); process.exit(1); }
  console.log('sw.js FILES ok');
} else if (next !== src) { fs.writeFileSync(swPath, next); console.log('sw.js FILES updated'); }
else console.log('sw.js FILES unchanged');
