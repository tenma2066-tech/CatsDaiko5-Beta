# AGENTS.md — Codex（クラウドのコンテナ）向けの作業ルール

> **Muse（リモートの AI）も、このルールのとおりに作業する**（2026-12-07〜。PR の向き先は `discord-free`・マージはオーナー）。
> 運用（状態・ログ・再起動・反映など）は、非公開の連絡口 `tenma2066-tech/muse-bridge` の MUSE.md のとおりに頼む（このリポジトリからは何も動かせない）。

このリポジトリは、自宅Macで動いている Discord のお店「TN SHOP」のボット（にゃんこ大戦争／ツムツム／ぷにぷに の代行など）です。
オーナー（依頼主）はスマホから日本語の短い文で頼みます。**返答・コミット・PR・画面の文言は日本語。結論を先に、短く。**

## 作業を始める前に：環境の準備（毎回・最初に）
依存は、オーナーが Codex の環境に入れたセットアップスクリプトで入っている（2026-12-02〜）。**作業の最初に確かめる**：
```
python3 -c "import flask, discord, aiohttp, pytest" && echo 準備OK
```
- 「準備OK」なら、セットアップは不要。そのまま作業へ（最後に `bash tools/run_tests.sh` を全部通す）。
- 失敗したら（入っていない）、自分で `bash tools/codex_setup.sh` を実行する。成功したら作業へ。
- **インターネットが無くて入れられなかったら**（pip が接続エラーになる）：何度もやり直さない。代わりに
  1. `python3 -m compileall -q discord_free *.py`（構文の確認）
  2. 入っているものだけで動くテストがあれば回す（`python3 -m pytest -q test_discord_free.py` など。動かなければ無理に回さない）
  3. PR の説明に「**コンテナでは依存を入れられず、全部のテストは回せなかった。GitHub の CI の結果を見てください**」とはっきり書く
  - テストを回せなかったのに「通った」と書かない。CI（PR を出すと自動で全部のテストが走る）が最後の確認になる。
- いまのブランチが `discord-free` でなければ（`git branch --show-current`）、`git checkout discord-free` してから作業ブランチを切る。
  `discord-free` が無い・取れないときは、作業を止めて「discord-free ブランチを選んで頼み直してください」と返す（`main` で作業しない）。

## 最初に読むもの
1. この AGENTS.md（全部）
2. `CLAUDE.md` の「いまの状態」と「いちばん大事な3つ」（※ Mac 専用の話＝`.venv`・sandbox・`touch ~/catsdaiko-host/restart.request`・
   `~/.catsdaiko5.env` などは、このコンテナには関係ない。読み飛ばしてよい）
3. 触る場所に応じて：`docs/DISCORD_FREE.md`（お店の中身）・`docs/PLAN_PANELS_VPS.md`（管理パネルと VPS の管理画面）
4. 変更の経緯：`docs/PAYPAY_RECEIVE_MIGRATION.md` の §16（新しいものが上）

## ブランチと PR
- **作業の元は `discord-free`**（本番の Mac が動かしているブランチ）。そこから作業ブランチを切り、**PR の向き先も `discord-free`**。
- `main` は VPS（閉店中のお店と管理画面）。**`main` には触らない・PR も出さない**（`main` への push＝本番の VPS に自動デプロイ）。
  VPS の作業を頼まれたときだけ、`main` から切って `main` 向けの PR にする。
- PR を出すと GitHub の CI（`tools/run_tests.sh`）が走る。**本番の Mac への反映は、マージのあとオーナー側（Mac の Claude）がする**。
  ここからデプロイ・再起動はしない（できない）。
- 同じブランチで Mac の Claude も作業する。PR は小さく、1つの PR に1つの話。

## 絶対に守ること
- **リポジトリは Public**。トークン・鍵・パスワード・電話番号・お客さんの情報（Discord の ID・名前・取引番号など）を、コード・テスト・ドキュメント・
  コミット・PR に書かない。このコンテナに秘密は置いていない（環境変数・シークレットも無し）。足りなくても、秘密を作り話で埋めない。
- **Discord の招待 URL（Discord のドメイン）をコード・ドキュメントに書かない**（販売用ソースの検査 `test_source.py` に引っかかり、ソース購入のダウンロードが壊れる）。
- **本物の PayPay・Kyash・Discord・ゲームのサーバーに接続しない**。テストは偽物（patch）で書く。
- **料金（`PRICES`）をコードで変えない**。古い注文用のメニュー名・データを消さない。
- **お金が動く処理（PayPay の送金・出金・支払いリンク、Kyash、注文の入金）は特に慎重に**。挙動を変えるときは、PR の説明に「お金への影響」を必ず書く。
- 依存（`requirements.txt`）を足さない（どうしても要るときは、PR で理由を説明）。

## 作りのきまり（よく触る所）
- 管理者の操作は **`discord_free/opsreg.py`（操作の台帳）に登録**する。Discord のボタンも VPS の管理画面も、ここを `opsreg.call()` で呼ぶ。
  種類 `money`（お金が出ていく）・`console`（Mac の遠隔操作）は台帳が二段構え（暗証番号＋iPhone の6桁）を確かめる。この守りを外さない。
- Discord の画面（ボタン・フォーム）は `discord_free/admin.py`・`bot.py`。画面から直接お金の処理を呼ばず、台帳を通す。
- PayPay の操作は `discord_free/ppops.py`、PayPay の通信は `paypay_gateway.py`。お店の本体は `app.py`。
- VPS の管理画面とのやり取りは `discord_free/vpslink.py`（Mac 側）。署名の決まりは `main` の `admin_link.py` と同じにする（両方のテストに同じ例がある）。
- ボタンの `custom_id` はなるべく変えない（置いてあるパネルが反応しなくなる）。

## テスト（PR の前に必ず）
```
bash tools/run_tests.sh                       # ruff ＋ smoke ＋ selftest ＋ test_*.py 全部（数分）
bash tools/run_tests.sh test_discord_free.py  # 1ファイルだけ
```
- テスト自体はネットが要らない（偽物で書いてある）。ただし依存を入れる `tools/codex_setup.sh` にはネットが要る。
  入れられなかったときの進め方は「作業を始める前に」のとおり。ブラウザのテストは Playwright が無いので飛ばされる（それでよい）。
- 新しい処理には、テストを足す（`test_discord_free.py` に、近いテストの書き方をまねて）。
- 全部通ってから PR。通らないものを「たぶん大丈夫」で出さない。回せなかったときは、回せなかったと書く。

## 記録（毎回）
- 変更を入れたら、`docs/PAYPAY_RECEIVE_MIGRATION.md` の **§16 変更履歴のいちばん上に1件**足す（依頼主の指示）。
  書き方は既存の項目と同じ：`### 日付（題）` → 依頼・やったこと・理由・主なファイル。機密は書かない。

## PR の説明（日本語）
- 何をしたか（オーナーがスマホで読んで分かる言葉で）
- なぜ
- お金・お客さんへの影響（無ければ「なし」）
- テスト：`bash tools/run_tests.sh` の結果（最後の行）と、足したテスト
- 実機で確かめてほしいこと（あれば）
