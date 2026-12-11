# タイピングゲーム（新規）— 画面側の約束ごと

旧 `typing/`（キーポン）は一切使わない・参照しない。ここはゼロから作る。
ビルドなし。`index.html` + `css/` + `js/`（ES modules、`<script type="module">`）+ `assets/`。外部 CDN・外部フォントなし（CSP: script-src 'self'、style-src 'self' 'unsafe-inline'、connect-src 'self' wss://host）。
サーバー API は `typinggame/server/API.md`（`/api/*`・`/ws`）。

## 1. エンジン `js/engine/romaji.js`（担当: エンジン班）
```js
export function createJaMatcher(kana, opts?)  // kana: ひらがな/カタカナ/ー/記号/数字/英字の文字列
export function createEnMatcher(text, opts?)  // opts.caseSensitive (既定 false)
// どちらも同じ形のオブジェクトを返す:
m.input(ch)        // ch: 1文字（KeyboardEvent.key の印字文字）。戻り値 { ok: bool, done: bool }
m.done             // 全部打ち終えたか
m.typed            // これまでに正しく打ったキー列（表示用・文字列）
m.rest             // 残りの「おすすめ」キー列（いま選んでいる表記に追従して変わる）
m.nextKeys         // 次に受け付けるキー（配列、表示ガイドの先頭が [0]）
m.units            // [{ kana:'しゃ', typed:'sh', rest:'a', state:'done'|'cur'|'todo' }] かな単位の進み具合（英語は1文字単位）
m.progress         // 0..1
m.keys, m.miss     // 正打鍵数・ミス数
export function setPreferredStyle(style)       // 'hepburn' | 'kunrei' — rest の表示に使う表記
```
受理する表記：si/shi/ci、ti/chi、tu/tsu、hu/fu、zi/ji、di、sya/sha/sixya…、tya/cha/cya、ja/zya/jya、促音（子音重ね・xtu・ltu・xtsu・ltsu）、ん（n・nn・xn・n'；次が母音/な行/や行/ん のときは n 単独を受けない）、小文字 x/l、外来音（ふぁ・てぃ・でゅ・うぃ・ゔ 等）、ー は -、、。は , .、全角英数記号は半角で。入力の途中で表記を切り替えられること（例 "si" と打ちかけて "shi" にも行ける：s→h→i）。

## 2. データ `js/data/*.js`（担当: エンジン班）
すべてオリジナル。各ファイル `export default [...]`。
```js
// 日本語: js/data/ja-g1.js 〜 ja-g6.js（小1〜小6）、ja-g7.js（中学以上）
{ t: '表示（その学年までに習う漢字だけ。未習の漢字はひらがな）', k: 'よみ（ひらがな）', c: 'ジャンル', d: 1..5 難しさ }
// 文章: js/data/ja-sentences.js  { t, k, g: 学年1..7, c }
// 英語: js/data/en-letters.js（不要なら生成でも可）, en-words-e.js（小学校 ~600語）, en-words-j.js（中学 ~1200語）, en-sentences.js
{ w: 'apple', m: 'りんご', c: 'food', d: 1..5 }   // 文: { w: 'I like cats.', m: 'わたしは ねこが すき。', g: 5..7 }
// 練習用: js/data/drills.js — ホームポジション・段ごと・あ行〜わ行 のレッスン定義
{ id, title, grade, items: ['asdf', ...] or kana列 }
// 漢字配当: js/data/kanji-grades.js  export default { 1:'一右雨…', 2:'…', … 6:'…' }（学年別漢字配当表 1026字）
```
目安: 小1・小2 各300語以上（ひらがな中心）、小3〜小6 各500語以上、中学以上 600語以上、文章 300以上。

## 3. 画面 `index.html` `css/` `js/app/*`（担当: 画面班）
ゲーム本体・見た目・アカウント・ランキング・対戦。エンジンとデータは import して使うだけ。
