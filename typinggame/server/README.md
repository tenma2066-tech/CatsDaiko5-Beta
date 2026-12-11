# タイピングゲームのサーバー（typing-api）

Node 20 の標準モジュールだけで動きます（npm の依存なし）。API の約束ごとは [API.md](API.md)。

| ファイル | 中身 |
|---|---|
| server.js | HTTP（`/api/*`）と WebSocket 中継（`/ws`）。頻度制限はメモリだけ |
| store.js | JSON ファイルへの保存（一時ファイル → 置き換え） |
| webauthn.js | パスキーの検証（CBOR・ES256/RS256・node:crypto） |
| ngwords.js | ニックネームの NG 語と形の確かめ |
| classroom.js | 毎日のおだい・れんしゅうの記録・クラス（先生モード）・授業用リンク・クラス対抗・アカウント削除と書き出し・ランダム対戦の待ち行列 |
| test.js | テスト |

## 動かす・試す

```sh
node --test typinggame/server/test.js            # テスト（リポジトリの一番上で）
TYPING_HOST=localhost PORT=8080 node typinggame/server/server.js
```

環境変数: `PORT`（既定 8080）・`TYPING_HOST`（ホスト名。パスキーの RP ID と Origin の確かめに使う）・
`TYPING_DATA_DIR`（保存先）・`TYPING_TRUST_PROXY=1`（Caddy の X-Forwarded-For を使う）。

## 本番

VPS の docker compose の `typing-api`（profile `typing`）。`deploy/vps/remote-setup.sh` が、ソースがあれば自動で起動し、
Caddy が TYPING_HOST の `/api/*` と `/ws` をここへ回します。手作業はありません。

保存先は VPS の `/opt/catsdaiko/typing-data`（毎日のバックアップに入ります）。

- `typing.json` … アカウント（ユーザーID・ニックネーム・学年・パスワードのハッシュ）・パスキーの公開鍵・スコア・おだい・クラス・かだい・れんしゅうの日ごとの合計
- `saves/<uid>.json` … 記録

## 子どもの個人情報

- 集めるのはニックネームと学年だけ。IP アドレスは頻度制限のためにメモリで使うだけで、保存もログもしません。
- パスワードと復活用コードは scrypt、ログイン中のしるしは sha256 のハッシュだけを保存します。
- ランキングに出るのはニックネーム・学年・成績だけです（ユーザーID や uid は出しません）。
