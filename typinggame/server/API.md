# タイピングゲーム サーバー API（契約）

画面（`typinggame/web/`）は Caddy が静的に配る。同じホスト名の `/api/*` と `/ws` だけ `typing-api` コンテナ（Node 20・依存なし・`typinggame/server/`）へ渡す。
同一オリジンなので CORS は不要。CSP は Caddy がヘッダーで付ける（`connect-src 'self' wss://<host>` を含む。deploy/vps/remote-setup.sh の 4.97）。

## 共通
- すべて JSON。リクエストは `Content-Type: application/json`、本文 16KB まで。
- 認証は Cookie `tg_sid`（HttpOnly・Secure・SameSite=Lax・Path=/・30日）。
- 状態を変える POST は `Origin` がホスト自身でなければ 403（CSRF 対策）。
- 失敗は `{ "ok": false, "error": "<code>", "message": "<子ども向け日本語>" }`。成功は `{ "ok": true, ... }`。
  - error の種類: `bad-request`(400) `origin`(403) `rate`(429) `login`(401・要ログイン) `bad-login`(401) `bad-recovery`(401) `bad-pass`(400・いまのパスワード違い) `pass` `pass-weak` `pass-id` `id-format` `id-private` `id-ng`(400) `id-taken`(409) `grade` `nick` `nick-empty` `nick-long` `nick-chars` `nick-private`(400) `conflict`(409) `too-large`(413) `invalid`(400・スコア) `passkey` `passkey-limit` `passkey-used`(400) `not-found`(404) `server`(500)。画面は message をそのまま出してよい。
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
| POST | /api/save | `{ save, rev }` save=端末のプロフィール一式（オブジェクト・JSON 256KB まで。この API だけ本文 272KB まで） | `{ rev }`。rev が古ければ 409 error=`conflict`、本文に今の `rev` も入る（クライアントは GET して新しい方を選ぶ） |
| POST | /api/score | `{ mode, grade, lang:"ja"|"en", chars, keys, miss, ms }` | `{ best: bool, rank: number|null }` |
| GET | /api/ranking?mode=&grade=&lang=&period=week|all | – | `{ rows: [{ nick, grade, score, cpm, acc, at }], me: { rank, score }|null }` |

- 入力の意味: `chars`=正しく打った文字数（かな・英字）、`keys`=正しく打ったキー数（ミスは含まない）、`miss`=打ちまちがいのキー数、`ms`=プレイ時間（ミリ秒）。すべて整数。
- score = サーバーで計算: `round(chars × acc²)`、acc = keys / (keys + miss)、cpm = keys ÷ 分。
- 拒否（400 `invalid`）: ms が 3000 未満か 30 分超、keys < 1、chars < 1、chars > keys、cpm > 1200、keys > ms/25、miss > keys×10、mode が `^[a-z0-9][a-z0-9_-]{0,23}$` でない、grade が 0〜7 でない、lang が ja/en でない。要ログイン。1 人 30 回/分。
- `grade` はゲームで選んだ学年の区分（ランキングの表を分ける）。ランキングの行の `grade` はその人のプロフィールの学年。
- `best` = 全期間の自己ベスト更新。`rank` = 全期間ランキングでの順位（1 から）。
- ランキングは上位 50 件、ニックネームと学年だけ表示（uid・ユーザーID は出さない）。`cpm` は整数、`acc` は百分率（小数 1 桁）、`at` は記録した時刻（ms）。同点は先に出した人が上。
- 週は日本時間の月曜 0 時に切りかわる。period を省くと all。

## 対戦（WebSocket リレー） `/ws`
画面側の部屋の約束（typinggame/web/js/app/room.js の先頭）をそのまま運ぶ「中継」。サーバーは中身を解釈しない（サイズ・頻度だけ見る）。

クライアント → サーバー（JSON テキスト）
- `{ k:"open", id }` … この接続を id（`kp-` で始まる 6〜40 文字）として登録。返事 `{ k:"opened", id }`、使用中なら `{ k:"err", e:"unavailable-id" }`
- `{ k:"connect", to, cid }` … 相手 id へ仮想接続を開く。届けば相手に `{ k:"conn", from, cid }`、自分に `{ k:"ack", cid }`。いなければ `{ k:"err", e:"peer-unavailable", cid }`
- `{ k:"data", cid, d }` … d は 4096 文字まで
- `{ k:"close", cid }`
サーバー → クライアント：上記に加えて `{ k:"data", cid, d }`・`{ k:"close", cid }`。相手の WebSocket が切れたら、その相手との cid 全部に close。
- 制限：1 接続 40 msg/秒（超えた分は黙って捨てる）、id は 1 接続 1 つ、仮想接続 12 本まで（自分・相手どちらかが上限なら `peer-unavailable`）、全体 2000 接続まで・同じ IP から 64 接続まで（超えたら 503 で断る）。ping/pong は WebSocket 標準（サーバーから 25 秒ごとに ping、75 秒無音で切る）。
- 補足：`/ws` も `Origin` がホスト自身でなければ 403。id の形が違えば `{ k:"err", e:"bad-id" }`。cid は 1〜64 文字の文字列（接続を開く側が決める。どちらかで使用中なら `peer-unavailable`）。知らない cid への data/close は捨てる。分割フレームは使わない（1 メッセージ 32KB まで）。
