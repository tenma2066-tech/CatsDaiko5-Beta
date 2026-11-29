# Discord 無料代行（自宅Macで常駐）

Discord のボタンだけで、にゃんこ大戦争・ツムツム・ぷにぷにの代行ができる。
**合計100円以内の注文は、1人1日1回まで無料**（日本時間0時に戻る。管理者は無制限）。
それを超える注文・その日2回目以降は **Kyash で支払い**（※Kyash 接続は第2段。それまで「準備中」と表示）。
お店のウェブ・VPS とは別に、自宅の Mac で動かす（ブランチ `discord-free`。`main` には入れない＝VPS は変わらない）。

## 置き方（ゲームごとにチャンネルを分ける）
各ゲームのチャンネルで、管理者が **`/free-setup game:<ゲーム>`** を実行 → そのチャンネルにパネルが置かれる。
例：#にゃんこ で `game: 🐱 にゃんこ大戦争`、#ツムツム で `game: 🟢 ツムツム`、#ぷにぷに で `game: 👻 ぷにぷに`。

## 使い方（お客さん）
1. パネルの「🎮 注文する（無料）」を押す → **自分にしか見えない画面**が開く（スレッドは作られない）。
2. メニューを選ぶ。
   - にゃんこ：アイテム（選ぶとMAX）・キャラ/ストーリー・レジェンド/ステージ・その他を選び、「🔑 引継ぎコードで」か「🆕 新規アカウントで」。
   - ツムツム：アカウントの種類（メール／引き継ぎ番号／新規）とメニューを選び「▶️ 次へ」→ 必要ならログイン情報を入力。
   - ぷにぷに：メニューを選び「▶️ 次へ」→ 必要ならメール・パスワードを入力（アカウント作成・久垢作成は入力なし・1件）。
3. 金額が出る。100円以内で今日まだ使っていなければ「✅ 無料で実行する」。
4. 「🔄 状況を見る」を押すと進み具合が出る。ツムツムで画像認証が出たら「文字を入力」。
5. 終わったら「🔑 結果を見る」→ 引継ぎコードなどが**本人にだけ**見える形で出る。

無料で実行に入れなかった（入力エラーなど）ときは、その日の1回は数えない。

## 管理（管理者）
**`/free-admin`** → 本人にしか見えない管理パネル：
- 📋 実行中の一覧（全員分の実行中・順番待ち）
- 📊 今日の無料利用（人数と誰が使ったか）
- ♻️ 無料をリセット（ユーザーIDを入れて、その人の今日の1回を戻す）

## しくみ
- `discord_free/core.py`：1日1回の記録（`discord_free.json`・権限600。誰がいつ使ったかだけ）、金額の直接計算（`pricing.compute_*`）、
  無料クーポン発行→お店の `/run` を同じプロセスから呼んで0円実行。超過は未払い注文の金額だけ出す（支払いは第2段）。
- `discord_free/bot.py`：ゲーム別パネル・エフェメラルの段階フロー・状況/結果・管理パネル。
- 金額・検査・実行枠・順番待ち・ゲーム処理は、すべてお店の本体に任せる（作り直していない）。
- 引継ぎコード・パスワードはチャンネルに残さない。Bot 再起動で、選択途中・状況ボタンは切れる（実行中ジョブも止まる）。

## Mac の設定（リポジトリの外）
| もの | 場所 |
|---|---|
| 設定・秘密 | `~/.catsdaiko5.env`（権限600） |
| 起動スクリプト | `~/catsdaiko-host/run.sh` |
| データ | `~/catsdaiko-host/data/`（注文台帳・無料の記録） |
| ログ | `~/catsdaiko-host/logs/app.log` |
| 常駐（launchd） | `~/Library/LaunchAgents/com.tnshop.discordfree.plist` |

`~/.catsdaiko5.env` の要点:
```
DISCORD_FREE_MODE=1        # 無料代行ボットを動かす
PAYMENTS_ENABLED=1         # 無料分はクーポンで0円・超過は金額提示（支払いは第2段）
REVIEWS_ENABLED=0          # これが無いと結果がレビュー待ちで渡らない
DISCORD_SHOP_TOKEN=…       # ボットのトークン
DISCORD_OWNER_IDS=…        # 管理者のユーザーID
DISCORD_SHOP_GUILD_ID=…    # サーバーID
PAYPAY_DATA_DIR / TSUM_DATA_DIR / PUNI_DATA_DIR / PORT=10055
```

よく使う操作:
```bash
launchctl kickstart -k gui/$(id -u)/com.tnshop.discordfree   # 再起動（コード更新のあと）
launchctl bootout   gui/$(id -u)/com.tnshop.discordfree      # 止める
tail -f ~/catsdaiko-host/logs/app.log                         # ログ
```

## Kyash で超過分を支払う（第2段・稼働中）
- 100円超・2回目以降の注文は、お客さんが Kyash リンク（`https://kyash.me/payments/…`）を**金額ちょうど**で作って貼る →
  確認 → 実行。仕組みは既存の `kyash_gateway.py`／`payments.py` をそのまま使う。
- **Kyash は Mac に接続済み**（住宅IP）。保存用の鍵 `PAYPAY_ENCRYPTION_KEY` を `~/.catsdaiko5.env` に設定済み。
- 再接続が必要になったら（トークン切れ等）：`kyash_gateway.begin_login(email, password)` → 確認リンク → `finish_login(link)`。
  管理画面（決済タブ）からも接続できる。
- **注意**：いまは VPS と同じ Kyash アカウント。VPS も Kyash 受け取りを続けると競合して不安定になる恐れがある
  （PayPay の IP/競合と同じ）。不安定なら Discord 用に別アカウントへ。

## 注意
- Mac がスリープすると止まる。`sudo pmset -a disablesleep 1` 済み（蓋を閉じても止まらない）。電源につないでおくこと。
- 作業ツリーは `discord-free` ブランチのまま。`main` に切り替えると動いているコードも変わる。
