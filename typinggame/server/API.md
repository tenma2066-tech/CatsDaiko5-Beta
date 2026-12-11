# タイピングゲーム サーバー API（契約）

画面（`typinggame/web/`）は Caddy が静的に配る。同じホスト名の `/api/*` と `/ws` だけ `typing-api` コンテナ（Node 20・依存なし・`typinggame/server/`）へ渡す。
同一オリジンなので CORS は不要。CSP は Caddy がヘッダーで付ける（`connect-src 'self' wss://<host>` を含む。deploy/vps/remote-setup.sh の 4.97）。

## 共通
- すべて JSON。リクエストは `Content-Type: application/json`、本文 16KB まで。
- 認証は Cookie `tg_sid`（HttpOnly・Secure・SameSite=Lax・Path=/・30日）。
- 状態を変える POST は `Origin` がホスト自身でなければ 403（CSRF 対策）。
- 失敗は `{ "ok": false, "error": "<code>", "message": "<子ども向け日本語>" }`。成功は `{ "ok": true, ... }`。
  - error の種類: `bad-request`(400) `origin`(403) `rate`(429) `login`(401・要ログイン) `bad-login`(401) `bad-recovery`(401) `bad-pass`(400・いまのパスワード違い) `pass` `pass-weak` `pass-id` `id-format` `id-private` `id-ng`(400) `id-taken`(409) `grade` `nick` `nick-empty` `nick-long` `nick-chars` `nick-private`(400) `conflict`(409) `too-large`(413) `invalid`(400・スコア) `passkey` `passkey-limit` `passkey-used`(400) `not-found`(404) `server`(500)、学校まわり（下の節）: `forbidden`(403) `not-member`(403) `class-name` `class-limit` `class-full` `join-limit` `own-class` `task-limit` `task-words` `daily-date` `daily-limit`(400) `bad-code`(404)。画面は message をそのまま出してよい。
- `GET /api/health` → `{ ok: true }`（デプロイの確認用）。
- 頻度制限：IP ごと（ログイン系は厳しめ）。超えたら 429 / error=`rate`。
- 集める個人情報はニックネームだけ（ユーザーID はログイン用で、ほかの人には見せない）。IP はメモリ上の頻度制限にだけ使い、保存しない。

## アカウント
ユーザー: `{ uid: "u_<16hex>", loginId: "ユーザーID", nick: "1〜12文字", grade: 0〜7（0=未設定,1〜6=小学,7=中学以上）, created }`

| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| GET | /api/me | – | `{ user|null }` |
| POST | /api/signup | `{ loginId, nick, grade, pass }` | `{ user, recovery }` recovery=復活用コード（16文字・`A-Z`/`2-9` から 0 O 1 I を除く・一度だけ表示。パスワードを忘れたとき用）。ログイン状態になる |
| POST | /api/login | `{ loginId, pass }` | `{ user }` |
| POST | /api/login/recover | `{ loginId, recovery, newPass }` | `{ user, recovery }`（新しい復活用コード）。ほかの端末のログインはすべて切れる |
| POST | /api/password | `{ pass, newPass }`（要ログイン・pass=いまのパスワード） | `{ user }`。この端末以外のログインは切れる。復活用コードは変わらない |
| POST | /api/logout | – | `{}` |
| POST | /api/profile | `{ nick?, grade? }` | `{ user }` |

- **ユーザーID（loginId）**: 本人が決める。NFKC・前後の空白を取り・小文字にそろえてから扱う（大文字小文字は区別しない）。`^[a-z0-9_]{3,16}$`（`id-format`）、6けた以上の数字の並び（`_` を除いて数える）は電話番号らしいので不可（`id-private`）、NG 語（ニックネームと同じ server/ngwords.js）は不可（`id-ng`）、使用中は 409 `id-taken`。ランキング・対戦には出さない。
- **パスワード**: NFKC でそろえる（全角数字＝半角数字）。8〜64文字（`pass`）、ユーザーID と同じ（大文字小文字を無視）は不可（`pass-id`）、よくあるもの（12345678・password・qwerty123 など server.js の `COMMON_PASS`）と同じ字だけの並びは不可（`pass-weak`）。この決まりは新しく決めるとき（signup・recover・password）だけ。ログインは 64 文字までなら何でも照合する。
- nick は NG 語フィルター（server/ngwords.js）と記号制限。重複は可（ID で区別）。
- パスワード・復活用コードは scrypt でハッシュ保存。ログイン・復活の失敗は ID ごとに 10 回/時まで（無い ID も同じに数える。超えたら 429 `rate`）、パスワード変更の「いまのパスワード」違いはユーザーごとに 10 回/時まで。IP ごとの制限（ログイン系 60 回/10分）もそのまま。
- ログイン失敗は ID が無いのか パスワードが違うのか 分からない同じ返事（401 `bad-login`「IDか パスワードが ちがうよ」）。
- 復活用コードは大文字にし、英数字以外（空白・`-`）を無視するので `ABCD-EFGH-…` と区切って入力してよい。
- **移行（2026-12-11）**: 前の版の「6けたのログインコード＋合言葉」の人は、起動時に一度だけ `loginId = 前のログインコード` にして保存し直す（`code` は消す）。前の合言葉がそのままパスワード、前の復活用コードもそのまま使える。新しい ID は 6けたの数字を含められないので重ならない。旧 `/api/login/code` は無い（404）。

## パスキー（WebAuthn）
RP ID = ホスト名（環境変数 `TYPING_HOST`）。attestation は `none`、アルゴリズムは ES256(-7) と RS256(-257)。

| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/passkey/register/options | –（要ログイン） | `{ options }` PublicKeyCredentialCreationOptions（バイナリは base64url 文字列） |
| POST | /api/passkey/register/verify | `{ id, rawId, type, response: { clientDataJSON, attestationObject, transports? } }` | `{ count }` |
| POST | /api/passkey/login/options | – | `{ options }`（allowCredentials 空＝discoverable） |
| POST | /api/passkey/login/verify | `{ id, rawId, type, response: { clientDataJSON, authenticatorData, signature, userHandle } }` | `{ user }` |
| GET | /api/passkey/list | – | `{ keys: [{ id, created, lastUsed }] }` |
| POST | /api/passkey/delete | `{ id }` | `{}` |

- チャレンジは 32 バイト乱数・5 分有効・一回限り（register は uid、login は短期 Cookie `tg_pk`（Path=/api/passkey）で結びつける）。
- 1 人 10 本まで。attestation の形式（fmt）は問わず、attStmt は検証しない。
- user.id（userHandle）は uid のバイト列。user.name はユーザーID、displayName はニックネーム。signCount は記録するが 0 のままの認証器も許す。

## 記録
| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| GET | /api/save | – | `{ save: object|null, rev }` |
| POST | /api/save | `{ save, rev }` save=端末のプロフィール一式（オブジェクト・JSON 1MB まで。この API だけ本文 1MB＋16KB まで） | `{ rev }`。rev が古ければ 409 error=`conflict`、本文に今の `rev` も入る（クライアントは GET して新しい方を選ぶ） |
| POST | /api/score | `{ mode, grade, lang:"ja"|"en", chars, keys, miss, ms }` | `{ best: bool, rank: number|null }` |
| GET | /api/ranking?mode=&grade=&lang=&period=week|all | – | `{ rows: [{ nick, grade, score, cpm, acc, at }], me: { rank, score }|null }` |

- 入力の意味: `chars`=正しく打った文字数（かな・英字）、`keys`=正しく打ったキー数（ミスは含まない）、`miss`=打ちまちがいのキー数、`ms`=プレイ時間（ミリ秒）。すべて整数。
- score = サーバーで計算: `round(chars × acc²)`、acc = keys / (keys + miss)、cpm = keys ÷ 分。
- 拒否（400 `invalid`）: ms が 3000 未満か 30 分超、keys < 1、chars < 1、chars > keys、cpm > 1200、keys > ms/25、miss > keys×10、mode が `^[a-z0-9][a-z0-9_-]{0,23}$` でない、grade が 0〜7 でない、lang が ja/en でない。要ログイン。1 人 30 回/分。
- `grade` はゲームで選んだ学年の区分（ランキングの表を分ける）。ランキングの行の `grade` はその人のプロフィールの学年。
- `best` = 全期間の自己ベスト更新。`rank` = 全期間ランキングでの順位（1 から）。
- ランキングは上位 50 件、ニックネームと学年だけ表示（uid・ユーザーID は出さない）。`cpm` は整数、`acc` は百分率（小数 1 桁）、`at` は記録した時刻（ms）。同点は先に出した人が上。
- 週は日本時間の月曜 0 時に切りかわる。period を省くと all。

## 毎日のおだい
みんな同じことばのセットで 1 日 3 回まで挑戦し、いちばん良い回がその日のランキングに残る。
- 日付は **日本時間** の `YYYY-MM-DD`。学年帯 `band`: 1=小1・2、2=小3・4、3=小5・6、4=中学以上（`grade` 1〜7 から `g<=2?1:g<=4?2:g<=6?3:4`）。
- ことばのセットは画面が決める（`web/js/app/daily.js`：`日付|lang|band` の FNV-1a を種にした並べかえで、データファイルから 10〜15 語）。サーバーは日付だけ確かめる。

| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/daily | `{ date, lang, band, chars, keys, miss, ms }`（要ログイン） | `{ score, best, tries, left, rank, total }` |
| GET | /api/daily?date=&lang=&band= | date を省くと今日 | `{ date, today, tries:3, rows:[{ nick, grade, score, cpm, acc, at }], total, me:{ rank, score, tries, left }|null }` |

- score = `round(chars ÷ 分 × acc²)`（打ちおわるまでの時間で決まる）。そのほかの確かめは /api/score と同じ（ms 3 秒〜30 分・cpm ≤ 1200・keys ≤ ms/25 など。だめなら 400 `invalid`）。
- date は「今日」か「日付が変わって 10 分以内のきのう」だけ（ほかは 400 `daily-date`）。4 回目は 400 `daily-limit`。良くない回も回数には数える。
- 14 日より古い日の表は消す。1 人 20 回/分。

## れんしゅうの記録（先生のダッシュボード用）
| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/practice | `{ mode, lang, ms, keys, miss, chars, weakKeys? }`（要ログイン。遊びおわるたびに画面が送る） | `{}` |

- 生の記録は残さず、人ごとに **日ごとの合計**（`[ms, 回数, keys, miss]`・60 日分）と全体の合計・最終練習時刻・最高 cpm（20 秒以上・20 打以上の回だけ）・にがてキーの重み（送られた上位 5 キーを 5..1 点で足し、毎回 0.9 倍に薄める。上位 12 まで）だけ持つ。
- 確かめ: mode は /api/score と同じ形、ms 1 秒〜2 時間、chars ≤ keys、keys ≤ ms/25、weakKeys は印字できる 1 文字の配列で 5 つまで。1 人 60 回/分。

## クラス（先生モード）
ログインしていれば誰でもクラスを作れて、その先生になる。先生は 5 クラスまで、1 クラス 60 人まで、生徒は 3 クラスまで（`class-limit` `class-full` `join-limit`）。

| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/class/create | `{ name, grade }` name=1〜20 文字（文字・数字・空白・ー・_-、NG 語・6 けた以上の数字は不可＝`class-name`） | `{ class: { id, name, grade, code, created, count } }` |
| GET | /api/class/mine | – | `{ teaching:[class…], joined:[{ id, name, grade, teacher(ニックネーム), count }] }`（生徒側に参加コードは返さない） |
| POST | /api/class/join | `{ code }` | `{ class }`。もう入っていればそのまま成功。自分のクラスは 400 `own-class` |
| POST | /api/class/leave | `{ id }` | `{}` |
| POST | /api/class/remove | `{ id, uid }`（先生だけ） | `{ class }` |
| POST | /api/class/code | `{ id }`（先生だけ）参加コードを作り直す | `{ class }` |
| POST | /api/class/delete | `{ id }`（先生だけ）かだいも消える | `{}` |
| GET | /api/class/dashboard?id= | （先生だけ。ほかの人は 403 `forbidden`） | 下 |
| GET | /api/class/ranking?lang= | クラス対抗 | 下 |

- 参加コード: 8 文字・`A-Z`/`2-9` から 0 O 1 I を除く。大文字にし英数字以外を無視するので `abcd-efgh` でもよい。まちがいは 1 人 20 回/時（超えたら 429）。無いコードは 404 `bad-code`。
- dashboard: `{ class, days:[14 日分の日付], week(月曜の日付), students:[{ uid, nick, loginId, grade, joined, last, totalMs, plays, keys, miss, bestCpm, acc(%|null), weekMs, days:[14 日分の ms], weak:[上位 5 キー] }], tasks:[{ …かだい, results:[{ uid, nick, score, cpm, acc, ms, tries, at }] }] }`。
  先生にはクラスの生徒のユーザーID も見せる（名簿づくりのため）。CSV は画面が Blob で作る（BOM つき UTF-8・先頭の `= + - @` は `'` を付けて式にしない）。

### 授業用リンク（かだい）
| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/task/create | `{ cls, mode, lang, grade, minutes, title?, lesson?, words? }`（先生だけ・本文 32KB まで） | `{ task: { id, title, mode, lang, grade, lesson, words, minutes, created } }` |
| GET | /api/task?id= | ログインなしでも読める | `{ task:{ …, cls:{ name, grade } }, role:"teacher"|"member"|"other"|"guest", mine:{ score, cpm, acc, tries, at }|null }` |
| POST | /api/task/submit | `{ id, chars, keys, miss, ms }`（クラスの生徒だけ。ほかは 403 `not-member`） | `{ score, best, tries }` |
| POST | /api/task/delete | `{ id }`（先生だけ） | `{}` |

- mode: `practice`（学年のことば）・`timeattack`・`lesson`（lesson=drills.js の id）・`custom`（words）・`daily`（その日のおだいのことば）。minutes 1〜45。どれも画面は minutes 分のタイマーで自動で終わる。
- words（custom）: 1〜100 個。`"よみ"` か `{ t:表示, k:よみ }`。それぞれ 40 文字まで、日本語のよみは ひらがな・カタカナ・ー・句読点・英数字、英語は印字できる ASCII。NG 語は不可（`task-words`）。
- id は 10 文字（参加コードと同じ文字）。URL は `/#/task?id=XXXXXXXXXX`。1 クラス 30 こまで（`task-limit`）。
- score = `round(chars × acc²)`（タイムアタックと同じ）。ms はかだいの長さ＋10 秒まで。いちばん良い回が残り、tries は全部数える。作成・送信は 1 人 30 回/分。

### クラス対抗
`GET /api/class/ranking?lang=ja|en` → `{ week, min:3, rows:[{ name, grade, score, players }], mine:[{ name, grade, rank|null, players }] }`
- 今週（月曜 0 時・日本時間から）のタイムアタック（/api/score の mode=timeattack、学年の区分は問わない）で、1 人の点 = その週の上位 3 回の平均、クラスの点 = 遊んだ生徒の平均。遊んだ生徒が 3 人以上のクラスだけ。上位 50。表示はクラス名と学年だけ（先生・生徒の名前は出さない）。30 秒キャッシュ。

## アカウントを消す・データの書き出し
| メソッド | パス | 入力 | 出力 |
|---|---|---|---|
| POST | /api/account/delete | `{ pass }`（要ログイン・いまのパスワード） | `{}`。Cookie も消す |
| GET | /api/account/export | （要ログイン） | `{ exportedAt, user, passkeys:[{ created, lastUsed }], save, practice, scores:[…], daily:[…], tasks:[…], classes:{ teaching, joined } }` |

- 消すもの: アカウント・ログイン中のしるし・パスキー・記録（saves/<uid>.json）・スコア（全期間・今週）・おだい・クラスの参加・かだいの結果。先生だったクラスとそのかだいも消える。パスワード違いは 400 `bad-pass`（/api/password と同じく 1 時間 10 回まで）。
- 書き出しにハッシュ・セッション・公開鍵は入れない。画面は これと端末のセーブを合わせて JSON をダウンロードさせる（`{ format:"typinggame-export", v:1, exportedAt, local, server }`）。
- 読み込みは画面だけ（サーバーには送らない）：300KB まで・形を厳しく確かめ、記録（合計・ベスト・にがてキー・スタンプ・バッジ・レッスン）だけを端末のプロフィールにまぜる（合計は大きいほう・ベストは高いほう・スタンプとバッジはあわせる）。

## 対戦（WebSocket リレー） `/ws`
画面側の部屋の約束（typinggame/web/js/app/room.js の先頭）をそのまま運ぶ「中継」。サーバーは中身を解釈しない（サイズ・頻度だけ見る）。

クライアント → サーバー（JSON テキスト）
- `{ k:"open", id }` … この接続を id（`kp-` で始まる 6〜40 文字）として登録。返事 `{ k:"opened", id }`、使用中なら `{ k:"err", e:"unavailable-id" }`
- `{ k:"connect", to, cid }` … 相手 id へ仮想接続を開く。届けば相手に `{ k:"conn", from, cid }`、自分に `{ k:"ack", cid }`。いなければ `{ k:"err", e:"peer-unavailable", cid }`
- `{ k:"data", cid, d }` … d は 4096 文字まで
- `{ k:"close", cid }`
サーバー → クライアント：上記に加えて `{ k:"data", cid, d }`・`{ k:"close", cid }`。相手の WebSocket が切れたら、その相手との cid 全部に close。
- 制限：1 接続 40 msg/秒（超えた分は黙って捨てる）、id は 1 接続 1 つ、仮想接続 12 本まで（自分・相手どちらかが上限なら `peer-unavailable`）、全体 2000 接続まで・同じ IP から 64 接続まで（超えたら 503 で断る）。ping/pong は WebSocket 標準（サーバーから 25 秒ごとに ping、75 秒無音で切る）。
- **ランダム対戦**（待ち行列）:
  - `{ k:"queue", lang:"ja"|"en", band:1..4, nick? }` … 並ぶ。返事 `{ k:"queued", n }`（人数が変わるたびに並んでいる全員へ）。部屋の id を持っている・仮想接続がある・もう並んでいる・形が違う なら `{ k:"err", e:"queue" }`
  - `{ k:"unqueue" }` → `{ k:"unqueued" }`。切断・`open` でも列から抜ける。
  - 同じ lang・band で 4 人そろえばすぐ、2 人以上で先頭が 8 秒待ったらその人数（4 人まで）で組む。サーバー → 各自 `{ k:"match", host:bool, room:"kp-rm<12文字>", pin:"00"〜"99", n, nick }`。
    先頭の人が部屋主で、サーバーがその接続を room の id として登録する（`open` 不要）。ほかの人は自分の id を `open` してから room へ `connect` し、room.js の hello に pin を入れる。部屋主は n 人そろうか 12 秒で自動スタート（画面側）。
  - nick: ログイン中（WebSocket の Cookie）ならアカウントのニックネーム、そうでなければ送られた nick を checkNick にかけ、だめなら「プレイヤー」。画面は hello にこの nick を使う。チャットは無くスタンプだけ（room.js のまま）。
- 補足：`/ws` も `Origin` がホスト自身でなければ 403。id の形が違えば `{ k:"err", e:"bad-id" }`。cid は 1〜64 文字の文字列（接続を開く側が決める。どちらかで使用中なら `peer-unavailable`）。知らない cid への data/close は捨てる。分割フレームは使わない（1 メッセージ 32KB まで）。
