# Discord 無料代行（自宅Macで常駐）

Discord のボタンだけで、にゃんこ大戦争・ツムツム・ぷにぷにの代行を**無料**で受けられる。
**1人1日1回**（日本時間の0時に戻る）。管理者（`DISCORD_OWNER_IDS`）は回数の制限なし。
お店のウェブ・VPS とは別に、自宅の Mac で動かす（ブランチ `discord-free`。`main` には入れない＝VPS は変わらない）。

## 使い方
1. 管理者が、パネルを置きたいテキストチャンネルで **`/free-setup`** を実行する。
2. 利用者はパネルのボタン（🐱／🟢／👻）を押す → 本人専用の非公開スレッドができる。
3. スレッドでメニューを選び、ボタンを押す。
   - にゃんこ：「🔑 引継ぎコードで実行」（引継ぎコード・暗証番号・任意のキャラ番号を入力）か「🆕 新しいアカウントで実行」
   - ツムツム：アカウントの種類（メール／引き継ぎ番号／新規）を選び、▶️ 実行 → ログイン情報を入力
   - ぷにぷに：▶️ 実行 → メールとパスワードを入力（アカウント作成・久垢作成は入力なし・1件）
4. 進み具合がスレッドに出る。ツムツムで画像認証が出たら、画像を見て「文字を入力」。
5. 終わったら「🔑 結果を見る」→ 引継ぎコードなどが**本人にだけ**見える形で出る。

実行がエラーで終わり、何も渡せなかったときは、その回を数えない（もう一度使える）。

## しくみ
- `discord_free/core.py`：1日1回の記録（`discord_free.json`・権限600。誰がいつ使ったかだけ）、注文内容の組み立て、
  お店の `/run`・`/status`・`/api/jobs/<id>/captcha` を同じプロセスから呼ぶ（ウェブと同じ検査・実行枠・順番待ち）。
- `discord_free/bot.py`：パネル・スレッド・メニュー・入力フォーム・進み具合・結果の表示。
- 支払いなしモード（`PAYMENTS_ENABLED=0`）で動かすので、`/run` はそのまま実行に進む。
- 引継ぎコード・パスワードはスレッドに書かない。ボットの再起動でスレッドの画面（選択途中・結果ボタン）は切れる。

## Mac の設定（リポジトリの外）
| もの | 場所 |
|---|---|
| 設定・秘密（トークン等） | `~/.catsdaiko5.env`（権限600） |
| 起動スクリプト | `~/catsdaiko-host/run.sh` |
| データ | `~/catsdaiko-host/data/` |
| ログ | `~/catsdaiko-host/logs/app.log` |
| 常駐（launchd） | `~/Library/LaunchAgents/com.tnshop.discordfree.plist` |

`~/.catsdaiko5.env` の中身（値は例）:
```
PAYMENTS_ENABLED=0
DISCORD_FREE_MODE=1
DISCORD_SHOP_TOKEN=（ボットのトークン）
DISCORD_OWNER_IDS=（管理者のユーザーID）
DISCORD_SHOP_GUILD_ID=（サーバーID）
PAYPAY_DATA_DIR=…/catsdaiko-host/data/paypay
TSUM_DATA_DIR=…/catsdaiko-host/data/tsum
PUNI_DATA_DIR=…/catsdaiko-host/data/puni
PORT=10055
```

よく使う操作:
```bash
launchctl kickstart -k gui/$(id -u)/com.tnshop.discordfree   # 再起動（コード更新のあと）
launchctl bootout gui/$(id -u)/com.tnshop.discordfree        # 止める
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.tnshop.discordfree.plist   # 動かす
tail -f ~/catsdaiko-host/logs/app.log                         # ログ
```

## 注意
- Mac がスリープすると止まる。caffeinate で自動スリープは防いでいるが、**蓋を閉じると止まる**（電源につないで蓋を開けておくか、
  `sudo pmset -a disablesleep 1` で蓋を閉じてもスリープしないようにする）。
- Mac の作業ツリーは `discord-free` ブランチのまま。`git checkout main` などで切り替えると、動いているコードも変わる。
