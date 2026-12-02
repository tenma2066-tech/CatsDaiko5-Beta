# CLAUDE.md — Claude Code 作業ガイド（このリポジトリ）

このファイルは Claude Code セッション開始時に自動で読まれる。作業を始める前にここと、PayPay 関連なら
`docs/PAYPAY_RECEIVE_MIGRATION.md` を読むこと。補足ルールは `docs/CLAUDE_GUIDE.md` にもある
（※そこが参照する `AGENTS.md` は削除済み。rootには無い）。

## いまの状態（2026-11-30）
- **お店は Discord に移転済み**。本番は自宅Macの Discord ボットで、コードは**ブランチ `discord-free`**（`main` には入れていない）。
  作業するなら `discord-free` の CLAUDE.md と `docs/DISCORD_FREE.md` を読むこと。
- この `main`（VPS）は**閉店中**（`deploy/vps/docker-compose.yml` の `SHOP_CLOSED: "1"`）。お店のページは移転のお知らせだけで、
  新しい注文・支払いは 410。支払い済み注文の処理・管理画面・ミニゲームは動く。VPS は止めない方針。
- **管理画面は 2026-12-02 に作り直した**：`/admin` は売上表と、Discord と同じ操作（Mac のボットに heartbeat で頼む）だけ。
  古い管理メニュー（約60の操作・`templates/admin.html`・`static/admin.js`）は全部削除。戻すときはタグ `vps-old-admin-2026-12-02`。
  中身は `admin_v2.py`（画面）・`admin_link.py`（Mac とのやり取り）・`templates/admin2.html`。計画は discord-free の `docs/PLAN_PANELS_VPS.md`。
- テストはこの Mac では `tools/run_tests.sh`（一時フォルダに写して sandbox で回す。pytest を直接回さない）。
- 移転のお知らせの文言・リンク先は `site_config.MOVED_*`。招待URL（Discord のドメイン）を docs・コードに直接書かない
  （販売用ソースの検査に引っかかり、ソース購入のダウンロードが 503 になる）。

## これは何か
TN SHOP（にゃんこ大戦争／ツムツム／ぷにぷに の代行、チケット、支援BOX、ミニゲーム）の Flask アプリ。
お客さんが PayPay で払うと自動で処理して納品する。本番は VPS（`nyanko-daiko-tnshop.duckdns.org`）で 1 コンテナ。

## いちばん大事な3つ
- **`main` への push ＝ 本番反映**（利用者がいる）。下のテストを通してから push する。
- **リポジトリは Public**。トークン・電話番号・パスワード・顧客情報を、コミットにも Actions のログにも
  コードにも出さない。秘密は GitHub Secrets だけ。（`puni_engine/ywp_auto.py` にゲームのキーがあるため Private 推奨。）
- **返答・コミット・画面の文言は日本語**。依頼主はスマホで読む。結論を先に、短く。

## 開発環境（この作業機に常設済み）
- `uv` + Python 3.12 + venv が `.venv/` にある（依存・pytest・ruff 入り）。`.venv` は git 無視。
- テスト：`.venv/bin/python -m pytest test_paypay_billing.py test_paypay_mobile.py`（関連する `test_paypay_*.py` も）。
  - **全体を回すときは `-s` を付ける**（付けないと pytest のキャプチャとログの相互作用で
    `ValueError: I/O operation on closed file` が多発し連鎖失敗する。CIは別実行で通る）。`exchange` と `xbot` は別物なので
    `--ignore=exchange --ignore=xbot`。
- lint：`.venv/bin/ruff check .`（設定は `ruff.toml`。見るのは構文・未定義名・未使用importだけ）。
- 依存を入れ直すなら `uv pip install -r requirements.txt -c constraints.txt pytest ruff`。
- ブラウザ：Playwright の chromium はこの環境のCDN不通で入らない。**WAF通過やUI確認はシステムの
  Google Chrome（Playwright `channel="chrome"`）で代替**できる。

## デプロイと確認
- push すると `.github/workflows/vps-deploy.yml`（Deploy to VPS）と CI が走る。
- 確認：`gh run list --repo tenma2066-tech/CatsDaiko5-Beta` で最新 run が success か見る。
  `curl -s -o /dev/null -w "%{http_code}" https://nyanko-daiko-tnshop.duckdns.org/health` が 200。
- `docs/**`・`**.md`・`exchange/**`・`xbot/**` だけの変更はデプロイをスキップする（paths-ignore）。
- デプロイが異様に長いときは撤去済みの `waf` コンテナが復活していないか見る（pypi不通で延々再試行する）。

## PayPay 受け取り（最重要・経緯は docs/PAYPAY_RECEIVE_MIGRATION.md）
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
- （上の PayPay の節は、VPS のお店だったころの記録。VPS での PayPay の取り込み・残高の画面は管理画面の作り直しで消した。）

## 依頼主側の制約（設計で効く）
- **Mac を直接操作できない**（GUI・ファイルを開く等）。Mac作業は Claude がこのセッション経由で CLI で行う。
- **SMSログイン（トークン発行）を頻繁にできない**。「切れるたび再発行」は不可。1回で長持ちさせる方針。
- **VPS に SSH できない**。ただし git push でデプロイ、GitHub Secrets は web で編集できる。
- Mac は 24時間つけっぱなしにできる。

## 作業のやり方
- 変更は小さく。お客さんの決済に関わる所は特に慎重に（本番1コンテナ）。
- 請求式スイッチは実地確認が取れるまで本番オフのまま。
- **変更を加えたら毎回 `docs/PAYPAY_RECEIVE_MIGRATION.md` の §16 変更履歴に1件追記する**（依頼主の指示）。
- PR は頼まれたときだけ作る。料金（`PRICES`）はコードで変えない。古い注文用のメニュー名・データを消さない。

## 主なファイル
- `paypay_gateway.py`：PayPayモバイルAPI一式・請求式（`create_billing_link`/`verify_by_history`/
  `record_billing_paid`）・残高/履歴（`mobile_balance`/`mobile_recent_payments`）・トークン寿命。
- `app.py`：注文フロー・各エンドポイント（`/pay`・`/api/orders/<id>/billing`・`/api/mac/*`）。管理画面は `admin_v2.py`。
- `payments.py`：PayPay/Kyash の振り分け・スイッチ。
- `static/billing.js`：請求式のお客さん側UI。`admin_v2.py`＋`templates/admin2.html`＋`admin_link.py`：管理画面。
- `tools/mint_paypay_token.py`：Mac用トークン発行ツール。
