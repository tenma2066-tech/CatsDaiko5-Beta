# CLAUDE.md — Claude Code 作業ガイド（このリポジトリ）

このファイルは Claude Code セッション開始時に自動で読まれる。作業を始める前にここと、PayPay 関連なら
`docs/PAYPAY_RECEIVE_MIGRATION.md` を読むこと。補足は `docs/CLAUDE_GUIDE.md`。

## 作業開始の早見
- **Codex（クラウドのコンテナ）も、このブランチに PR で作業する**（2026-12-02〜）。Codex 向けのルールは `AGENTS.md`、環境づくりは `tools/codex_setup.sh`。
  Codex の PR（向き先 `discord-free`）は CI を通ってからマージ → この Mac で `git pull --ff-only` → テスト → 安全再起動。Codex に秘密は渡していない。
- **この作業フォルダ（`~/ClaudeProjects/catsdaiko5-beta`）は本番がそのまま動かしている**。ブランチは `discord-free` から切り替えない。
  `docs/` の編集も、販売用ソースの zip（`source_pack.py`）にすぐ反映される（編集後は `tools/run_tests.sh test_source.py`）。
- 同期：`git fetch --all --prune` → `git status -sb` → `git pull --ff-only`。`main` 用の作業場所は `../catsdaiko-vps-notice`。
  取得設定に `main` と `discord-free` の両方があること（`git config --get-all remote.origin.fetch`。無ければ
  `git config --add remote.origin.fetch '+refs/heads/discord-free:refs/remotes/origin/discord-free'`）。
- テスト：**`tools/run_tests.sh` だけを使う**（下の「開発環境」）。
- 再起動：`touch ~/catsdaiko-host/restart.request`。記録：`docs/PAYPAY_RECEIVE_MIGRATION.md` §16。
- 読む順：下の「いまの状態」→ `docs/DISCORD_FREE.md`（お店の中身）→ `docs/MAC_HOST.md`（Mac の運用・障害対応）。
  `docs/SETUP.md`・`docs/VPS_DEPLOY.md`・`README.md` は主に Web のお店（VPS）の説明。

## いまの状態（2026-12-02）— まずここを読む
- **お店は Discord に移転済み**。本番は**自宅Mac**で動く Discord ボット（このブランチ `discord-free`。`main` には入れていない）。
  - 中身：`discord_free/`（bot.py・core.py・support.py・records.py・qa.py・terms.py）。お店の本体（app.py）を同じプロセスで動かし、
    `/run` などを中から呼ぶ。詳しくは **`docs/DISCORD_FREE.md`**、経緯は `docs/PAYPAY_RECEIVE_MIGRATION.md` §16。
  - 中身の追加モジュール：代行3種のほか `aichat.py`（AIに相談・有料）・`kuji.py`（TNくじ）・`psp.py`（プロスピ代行の受付＋リセマラ垢販売）・
    `ops.py`（安全再起動・日報・購入履歴）。パネル設置コマンドは `/free-setup /ai-setup /kuji-setup /psp-setup /buy-setup /recruit-setup` など（全16個）。
  - **プロスピA代行**：受付と垢販売だけ実装。購入エンジン本体は**リポジトリ外** `~/catsdaiko-host/purosupi/`（まだ完成していない）。
    **Vロード周回の代行**はエンジンを統合（2026-12-06・`~/catsdaiko-host/purosupi/`＋`discord_free/psp_engine.py`・`PSP_ENGINE_ON=1`で有効・既定オフ・管理者のみ）。自動アカ作成（量産/複製）は規約・BANのため入れない。
    詳細は §16 と、この Mac の Claude の記憶 project-prospi-daiko。
  - お金：無料期間は終了（`free_max=0`・すべて有料）。支払いは **Kyash**（Mac 接続済み）。
    **PayPay（請求リンク方式）も導入済み**：管理パネル「🟥 PayPay」でログイン・受付オン/オフ（接続済み・受付はオーナーの判断）。残高はポイント抜き表示。
    **💠 支払いリンク・請求リンクで払う**（お店の PayPay 支払いリンク・個人の請求リンク `p2p01_…` を Discord から払う・管理者専用・上限なし・
    スイッチは `pp_scan`）。お店の支払いリンクは実機で成功済み、請求リンクは未確認。送金リンクの「保留解除」は PayPay の手順が不明で未実装（オーナー：また後で）。
  - **管理の操作は「操作の台帳」`discord_free/opsreg.py` に集めた**（2026-12-02・約70）。Discord の管理パネルも VPS の管理画面も `opsreg.call()` を通す。
    お金（money）・遠隔操作（console）は台帳が二段構え（暗証番号＋iPhone の6桁）を確かめる。新しい管理の操作はここに登録する。
  - 管理パネル（`/admin-setup`・`/setup`）：🧾注文・売上／👥お客さん／🛡サーバー／📡状態／💴料金・割引／🟥PayPay／🎌プロスピ／🛟緊急用。
    注文→お客さん・返金、お客さん→その人の注文・ブロック、チケット→お客さんの情報、とつながっている。パネルの設置は `/setup` 1つでもできる。
  - **VPS の管理画面**（`main` の `/admin`）は 売上表＋Discord と同じ操作 だけ（2026-12-02 に作り直し、古い管理メニューは全部削除）。
    Mac とは1分ごとの heartbeat でやり取り（Mac 側 `discord_free/vpslink.py`・VPS 側 `admin_link.py`）。スイッチは設定 `vps_admin`（オン）。
    計画と経緯は **`docs/PLAN_PANELS_VPS.md`**。
    **🖥 ターミナル**（`/admin/term`・2026-12-03）：Mac の本物の端末（`discord_free/webterm.py`）を xterm.js で操作。開くのは台帳の `con_web_open`（二段構え）。
    開いているあいだだけ Mac → VPS `/api/mac/term` を直接やり取り（heartbeat とは別・往復0.1秒ほど）。打った文字・画面は保存しない。
  - **PayPay ウェブログイン**（2026-12-04）：「🔑 PayPayに接続（ログイン）」で、モバイルのトークンに加え**連携用のウェブセッション（Cookie）**も保存（`paypay_gateway.web_session`・`web.enc`）。連携（OPA decision）を本人として通すため。
  - **🔗 外部サービスとの連携**（2026-12-04・OPA user_authorization）：連携リンクを貼ると、連携先・権限を表示 → 二段構え → 承認（アプリ用トークンで承認・SMS不要）。
    `paypay_gateway.opa_*`・`discord_free/opa.py`・台帳 `opa_preview`/`opa_list`/`opa_link`（money）。PayPay 操作パネルの「🔗」。経緯は §16。
  - **👤 マイページ・クーポンを選ぶ・失敗時の案内**（2026-12-04・`discord_free/mypage.py`）：客向けパネルの「👤 マイページ」に注文・クーポン・AI・招待・チケットを集約。
    支払い画面の「🎟 クーポンを使う」は持っているクーポンから選ぶ。支払い済みで失敗した注文は、直して注文し直すと支払いが引き継がれる（`bot.show_quote`）。経緯は §16。
  - **🤖 管理AI**（2026-12-06・`discord_free/adminai.py`）：管理パネル「📡」から Claude Sonnet 5.5 / Opus 5.5 とスレッドで話す。見るだけ（状態・ログ・コード・git・テスト）は AI が自分で、状態変更・Mac のコマンド・ファイルの書きかえ・コミットは AI のお願い→オーナーが ✅（Mac の作業は30分以内の暗証番号も）。お金・ログインは不可。
  - **🐦 X自動化（xbot）**（2026-12-06 に VPS から Mac へ・`discord_free/xbotmac.py`）：X の予約投稿・DM自動返信。常駐はボットが起動・見張る（設定 `xbot_on`）。操作は専用チャンネル「🐦｜x自動化」のパネル。Claude Haiku で DM の返信・ふつうの投稿（`xbot/xbot/ai.py`）。データ `~/catsdaiko-host/xbot/data`・ログ `~/catsdaiko-host/logs/xbot.log`。VPS の xbot は停止済み（戻すなら xbot/deploy/run.txt に `start`）。
  - **🤖 チケットの AI 自動返信**（2026-12-09・12/9 17:11 反映）：チケットを作られたら Haiku がまず答える（`qa.ticket_reply`・`/ticket-ai` でオン／オフ・既定オン）。VEGA Pro の📩お問い合わせにも。
  - **🥤 ソースコード自販機**（2026-12-06・`discord_free/vend.py`）：管理パネル「🥤 自販機」でファイル（Mac の data/vend/ に保存）かリンクを並べ、💻 ソースコードのパネルで買う（注文 type=vend）。
  - **🤝 VEGA Pro**（2026-12-09・`discord_free/vegapro.py`＋`vegapro_store.py`）：ほかの人のサーバーに貸す代行の自販機ボット（トークン `VEGA_PRO_TOKEN`・同じプロセスで動く）。代行3種＋プロスピ（新）＋ボク殺3。**いまの状態・料金プラン（先払い・買い切りはメニューごと）・残りの作業は `docs/VEGA_PRO.md` の先頭**。
    支払いはお店に入り、提携サーバーは料金に上乗せできる（app.py `_place_order` が `vp` から計算）。上乗せの取り分が1,000円以上で持ち主が出金を申請→TN SHOP 側のボタンでオーナーが「送金済み」（送金は手で）。
    導入は「🚀 はじめる」→オーナー承認→チャンネルと持ち主だけの管理メニューを自動で作る。オーナー用は TN SHOP 側の `/vegapro`。提携サーバーの注文の DM は VEGA Pro が送る（`owns_order`）。手順は `docs/VEGA_PRO.md`。
    **一本化モード**（`discord_free/vegasolo.py`・`VEGA_SOLO=1`）：VEGA のボット1つで本店（TN SHOP の全部）と提携サーバーの両方を動かす。**2026-12-09 19:00 から本番は一本化で動いている**（TN SHOP Bot は起動しない・パネル57枚はすべて VEGA が置き直し済み）。戻すときは `~/.catsdaiko5.env` の `VEGA_SOLO` を消して安全再起動（元の env は `~/.catsdaiko5.env.before-solo`）。
    **2026-12-09 17:11 に push・再起動で反映済み。12/9 17:50 トークンを入れて VEGA Pro も起動**。再開するときは `docs/VEGA_PRO.md` の先頭「いまの状態と、続きのやり方」。TN SHOP 本体の `/setup-all`（一括パネル設置）も同じ変更に入っている。
  - **💬 コミュニティ**（2026-12-06・`discord_free/community.py`）：雑談・スクショは**書き込めるチャンネル**（設定 `open_channels` が書き込み禁止の例外）。自己紹介・売りたいもの（出品）はパネル。
  - **📣 相互宣伝・有料宣伝・🛡 サブ管理者**（2026-12-06）：`discord_free/promo.py`（カテゴリ「相互宣伝」の3パネル・掲載はオーナーの承認後）・`discord_free/subadmin.py`（`/subadmin`・チケット対応だけ）。認証は任意（隠していない）。
    **起動時の操作**：`~/catsdaiko-host/boot_ops.json` に `[{"op": "台帳の操作名", "args": {}}]` を置いて安全再起動すると、起動時に1回だけ実行（お金・遠隔操作は不可）。Claude が管理の操作を頼むときに使う。経緯は §16。
  - **🤝 招待キャンペーン**（2026-12-03・`discord_free/invite.py`）：招待で入った人が合計200円以上買うと、2人に10%引き（IV-）。既定はお休み・パネルの 🔛 で開始。
  - サーバーの締め付け（公開チャンネルの書き込み禁止・未認証の人に隠す）は、管理者と**ボットのロール**を例外にしている（あとから入れたボットも動けるように）。
    起動時・ボットが入ったときの自動の処理は例外を足すだけ（`support.allow_bots`。だれかから隠す・止める変更はボタンを押したときだけ）。
  - **セキュリティ修正5件（2026-12-03・Codex の指摘）**：①PayPay の送金・出金・送金リンクは上限を予約してから送る（`ppops.reserve`）
    ②管理パネル・遠隔操作は非公開のチャンネルにしか置かない・更新しない（許可はお店の管理者・サーバーの持ち主・このボット・
    設定 `private_panel_roles`/`private_panel_bots`。いまは「俺」ロールと3つのボットを許可。足す・外すは `/panel-access`）
    ③監査ログ・通知は許可した項目だけ ④VPS の操作は `vpslink_ops.json` で2回実行しない ⑤支払いリンクは確認コードで支払い先を照合。経緯は §16。
  - 常駐：**無人起動**（2026-11-30〜。ログインしなくても動く）。LaunchDaemon `com.tnshop.boot.{netguard,tor,shop,claude}`。
    **ボットの再起動は `touch ~/catsdaiko-host/restart.request`**（安全再起動：実行中・入金確認中の注文が終わるのを待ち、ボットが
    `os._exit` で自分を終了→launchd が15秒で起動し直す。2026-12-01 実地確認済み。pkill で自分を殺すと取りこぼすため自己終了方式）。
    緊急で即時なら `pkill -f '^/Users/nakayamatoshirou/ClaudeProjects/catsdaiko5-beta/.venv/bin/python app.py'`（先頭一致 ^ 必須・実行中注文は中断）。
    ログは `~/catsdaiko-host/logs/app.log`。スラッシュコマンドは `DISCORD_SHOP_GUILD_ID`（設定済み）でギルド即同期。
    Mac の起動・見張り・遠隔操作・バックアップ・障害時の手順は **`docs/MAC_HOST.md`**。Claude は sudo を使えない（root が要る操作はオーナーがコンソールから）。
  - 設定・秘密：**リポジトリ外**の `~/.catsdaiko5.env`（権限600。Discord トークン・Kyash 用の暗号鍵・ANTHROPIC_API_KEY など）。
    データ：`~/catsdaiko-host/data/`（注文台帳・クーポン・実績・無料の記録・パネルの記録）。
  - パネルは Bot 起動のたびに自動で最新になる（置き直し不要）。コードを直したら、テスト → コミット → **このブランチに push** → 再起動。
- **VPS のお店は閉店**（`main` の `SHOP_CLOSED=1`。お店のページは移転のお知らせだけ・新しい注文と支払いは 410）。
  支払い済み注文の処理・管理画面・ミニゲームは動いたまま。VPS は止めない方針（オーナーの指示）。
- `main` を変える（＝VPS に反映する）ときは、Mac の作業ツリーを切り替えず、`git worktree` で別の作業場所を作る
  （`../catsdaiko-vps-notice` を使った）。Mac のボットは作業ツリーのコードをそのまま動かしているため。
- テスト：`tools/run_tests.sh test_discord_free.py`（台帳はテストごとに `G._LEDGER_FILE` を差し替える）。くわしくは下の「開発環境」。
- **Codex（クラウド）も PR で作業する**：ルールは `AGENTS.md`。Codex の環境のセットアップスクリプトはオーナーが設定済み（依存を入れるだけ・秘密なし）。
  入っていないときだけ、Codex が自分で `tools/codex_setup.sh` を実行する（AGENTS.md の手順。2026-12-02 の初回の確認でテスト全部成功）。
- 招待URL（Discord のドメイン）はコード・ドキュメントに書かない（販売用ソースの検査に引っかかり、ソース購入のダウンロードが壊れる）。

## これは何か
TN SHOP（にゃんこ大戦争／ツムツム／ぷにぷに の代行、チケット、支援BOX、ミニゲーム）の Flask アプリ。
もとは、お客さんが PayPay で払うと自動で処理して納品する Web のお店（VPS `nyanko-daiko-tnshop.duckdns.org` で 1 コンテナ）。
いまは上の「いまの状態」のとおり、Discord（自宅Mac）に移っている。以下の PayPay・VPS の節は、移転前の記録として残している。

## いちばん大事な3つ
- **`main` への push ＝ 本番反映**（利用者がいる）。下のテストを通してから push する。
- **リポジトリは Public**。トークン・電話番号・パスワード・顧客情報を、コミットにも Actions のログにも
  コードにも出さない。秘密は GitHub Secrets（VPS）と、リポジトリ外の `~/.catsdaiko5.env`（Mac）だけに置く。（`puni_engine/ywp_auto.py` にゲームのキーがあるため Private 推奨。）
- **返答・コミット・画面の文言は日本語**。依頼主はスマホで読む。結論を先に、短く。

## 開発環境（この作業機に常設済み）
- `uv` + Python 3.12 + venv が `.venv/` にある（依存・pytest・ruff 入り）。`.venv` は git 無視。
- テスト：`tools/run_tests.sh`（ruff ＋ smoke ＋ selftest ＋ `test_*.py` 全部）。一部だけは `tools/run_tests.sh test_paypay_billing.py`。
  - **この Mac で `pytest`・`selftest.py` を直接回さない**。本番と同じ `/tmp/bcsfe*` を読み書き・削除するテストがある。
    スクリプトは作業ツリーを一時フォルダに写し、`sandbox-exec` で本番の場所への書き込み・秘密の読み取りを禁じて回す。
  - ファイルごとに別々に回す（まとめて回すと連鎖して失敗する）。`exchange` と `xbot` は別物で対象外。
  - ブラウザのテストは Playwright と Chrome が無ければ飛ばされる。Playwright の入った環境では
    `XBOT_CHROMIUM="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"` を付けて回す（この Mac の `.venv` には未導入。CI では実行される）。
- lint だけなら `.venv/bin/ruff check .`（設定は `ruff.toml`。見るのは構文・未定義名・未使用importだけ）。
- CI：`discord-free` への push と PR で `.github/workflows/discord-free-ci.yml`（中身は `tools/run_tests.sh`。デプロイはしない）。
- 依存を入れ直すなら `uv pip install -r requirements.txt -c constraints.txt pytest ruff`。
- ブラウザ：Playwright の chromium はこの環境のCDN不通で入らない。**WAF通過やUI確認はシステムの
  Google Chrome（Playwright `channel="chrome"`）で代替**できる。

## デプロイと確認（`main`＝VPS）
- `main` に push すると `.github/workflows/vps-deploy.yml`（Deploy to VPS）と CI が走る。
- 確認：`gh run list --repo tenma2066-tech/CatsDaiko5-Beta` で最新 run が success か見る。
  `curl -s -o /dev/null -w "%{http_code}" https://nyanko-daiko-tnshop.duckdns.org/health` が 200。
- `docs/**`・`**.md`・`exchange/**`・`xbot/**` だけの変更はデプロイをスキップする（paths-ignore）。
- デプロイが異様に長いときは撤去済みの `waf` コンテナが復活していないか見る（pypi不通で延々再試行する）。

## PayPay 受け取り（移転前の VPS の記録。Mac の現状は「いまの状態」・経緯は docs/PAYPAY_RECEIVE_MIGRATION.md）
- 受け取りは**モバイルアプリAPI（app4 BFF・Bearer）**。トークンは**自宅Macで発行**して管理画面に取り込む方式。
  VPSはWAFに弾かれて発行できない。アプリ版は 5.72.2 を名乗る（PayPayが古い版を禁止したため）。
- **請求リンク方式**（お店が請求リンクを作り→お客さんが払い→取引履歴で照合。受け取りPOST=S9999 を使わない）を
  実装済み。管理スイッチは**既定オフ**。請求式コードは `bill:取引番号`、送金リンク経路に流してはいけない
  （`_is_billing_code` でガード済み）。
- **未解決の運用問題**：発行したトークンが**1〜2時間でPayPayに無効化される**。原因は **VPSのデータセンターIP**
  （iPhone同時ログイン競合は否定済み。§14・§17）。恒久対策（住宅IP経由）は判断待ち。
- **トークン再発行の代行手順**（§16 のセッション記録に詳細）：Macで `tools/mint_paypay_token.py` 相当を
  Google Chrome 経由で実行→SMSリンクと2FAはオーナーに貰う→発行トークンはファイルに書く→管理サイトの
  web API（ログイン→2段階認証6桁→`pp_mobile_import`）で本番に取り込む。トークンは画面・ログに出さない。
- 残高・取引は**管理画面の決済タブ「PayPay 残高・取引」**で見られる（アプリを開かずに。読み取りのみ）。

## 依頼主側の制約（設計で効く）
- **Mac を直接操作できない**（GUI・ファイルを開く等）。Mac作業は Claude がこのセッション経由で CLI で行う。
  Discord の操作（コマンドを打つ・ボタンを押す）はオーナーがスマホでする。手順はできるだけ少なく・自動に（「毎回やるのはだるい」）。
- **SMSログイン（トークン発行）を頻繁にできない**。「切れるたび再発行」は不可。1回で長持ちさせる方針。
- **VPS に SSH できない**。ただし git push でデプロイ、GitHub Secrets は web で編集できる。
- Mac は 24時間つけっぱなしにできる。

## 作業のやり方
- 変更は小さく。お客さんの決済に関わる所は特に慎重に（本番1コンテナ）。
- （VPS 時代の決まり）VPS の請求式スイッチは実地確認が取れるまでオフのまま。※ Discord（Mac）の PayPay 受付のオン/オフはオーナーの判断（「いまの状態」のとおり）。
- **変更を加えたら毎回 `docs/PAYPAY_RECEIVE_MIGRATION.md` の §16 変更履歴に1件追記する**（依頼主の指示）。
- PR は頼まれたときだけ作る。料金（`PRICES`）はコードで変えない。古い注文用のメニュー名・データを消さない。

## 主なファイル
- `paypay_gateway.py`：PayPayモバイルAPI一式・請求式（`create_billing_link`/`verify_by_history`/
  `record_billing_paid`）・残高/履歴（`mobile_balance`/`mobile_recent_payments`）・トークン寿命。
- `app.py`：注文フロー・管理画面・各エンドポイント（`/pay`・`/api/orders/<id>/billing`・`/admin/...`）。
- `payments.py`：PayPay/Kyash の振り分け・スイッチ。
- `static/billing.js`：請求式のお客さん側UI。`templates/admin.html`＋`static/admin.js`：管理画面。
- `tools/mint_paypay_token.py`：Mac用トークン発行ツール。
