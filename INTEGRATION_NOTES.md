# プロセカ TN SHOP 統合メモ（PR 作成前の成果報告）

- 作業日: 2026-12-08
- ブランチ: `feat/proseka-integration`。当初は `discord-free` の `f9e91ac` 基点で作ったが、その後リモートの `discord-free` が11コミット先行した（ぷにぷに改善・ボク殺3統合PR #13・ボク殺3自動実行開始など）ため、**現行 head `baab13ae`（当初基点 `7a424f21` からさらに1コミット先行した分も含む）へリベース済み**（Mac 側の変更は一切巻き戻さず、プロセカ分だけを重ねた。旧基点のコミットは保全ブランチ `feat/proseka-integration-base-f9e91ac` に残してある）。オーナーの明示指示（2026-12-08「こっちがPR承認すればいいだけにして」）により push と PR 作成まで実施。**マージはオーナー判断**。
- 方針: ボク殺3統合（`feat/bokukoro3-integration` の差分）と同じ流儀。素材は `~/workspace/proseka-bot/`（試作）と `~/workspace/proseka-analysis/REPORT.md / REPORT2.md`。
- 実ゲームサーバーへの通信は一切行っていない（エンジンはモックのみで検証）。

## 変更ファイル一覧

### 新規
| ファイル | 内容 |
|---|---|
| `discord_free/proseka_engine.py` | 試作 engine.py + master.py + mockdata.py を1ファイルに移植＋お店向け窓口（`run_existing_job` / `run_new_job`）。実通信は `PROSEKA_LIVE=1` のときだけ |
| `discord_free/proseka.py` | メニュー定義（8種）・注文チェック・引き継ぎ情報の暗号化預かり（CredStore、鍵は `proseka.key` 権限600・リポジトリ外）・表示の文 |
| `test_discord_proseka.py` | 新規テスト30件（下記） |
| `INTEGRATION_NOTES.md` | 本メモ |

### 変更
| ファイル | 内容 |
|---|---|
| `pricing.py` | `PRICES` に `proseka_*` 8キーを **全て0円（未設定）** で追加（既存キーの金額は変更なし）、`PRICE_LABELS` 追加、`compute_proseka_amount()` 追加 |
| `app.py` | `PRODUCT_LABELS` に proseka、PayPay全品割引の対象外リストに proseka を追加、`_deliver_product` に proseka 分岐（受け付けて作業待ちにするだけ）、`POST /api/proseka/order` 追加（金額はサーバー計算が正・0円の間は `price_unset` で拒否・FC受付OFFも `fc_disabled` で拒否） |
| `discord_free/bot.py` | ProsekaPanel/メニュー選択/種類選択/引き継ぎモーダル/管理者用ボタン類（引き継ぎ情報・完了・結果登録・WAFトークン入力・再開）、`proseka_begin/kind/create/deliver/run_job/waf_token/resume/manual_done/register_result/tidy`、感想ボタンの shop code に `proseka: "s"` を追加、`/proseka-setup` 専用コマンドと `/free-setup` の選択肢への追加（`/setup` には入れない。下記「/setup の選択肢上限」参照）、起動時の `proseka_tidy` |
| `discord_free/core.py` | `PANEL_KINDS` に `proseka`、`result_text` に proseka 分岐 |
| `discord_free/records.py` | `LABELS` と `RECENT_PER` に `proseka`（🎵 プロセカ） |
| `discord_free/admin.py` | 料金グループに `proseka`（🎵 プロセカ）を追加し、`price_group("proseka_*")` を振り分け |
| `test_discord_free.py` | 実績部門が増えた分の期待値を更新（リベース後の基点ではボク殺3追加で8回だったものに proseka を足して9回、部門リストに boku と proseka の両方を追加）の2か所だけ |
| `docs/PAYPAY_RECEIVE_MIGRATION.md` | §16 変更履歴に1件追加 |

## メニューと料金

メニューID（`proseka_*`、全て PRICES は 0円＝未設定。オーナーが price_set で決める。0円の間は注文不可）:

| ID | 内容 | 初期状態 |
|---|---|---|
| proseka_story_all | ストーリー完読 | 受付可（実行は下記の検証ゲート次第） |
| proseka_crystal_collect | クリスタル回収（**報酬回収型・直接追加ではない**と明記） | 受付可 |
| proseka_live_clear_all | 全曲クリア | 受付可（実行はスコア根拠が要る） |
| proseka_live_fc_all | 全曲FC | **受付OFF**（`PROSEKA_FC_ON=1` で初めて受付可） |
| proseka_music_purchase_all | 楽曲全購入 | 受付可 |
| proseka_reward_collect | 報酬一括回収 | 受付可 |
| proseka_pool_check | 残りプール確認 | 受付可 |
| proseka_new_account | 新規アカウント作成 | 受付可（kind=new のとき必須のメニュー） |

アカウントの種類は boku と同じ2種（existing=既存 / new=新規作成）。組み合わせの不整合（existing で new_account、new で new_account 無し）は注文チェックと /api/proseka/order の両方で断る。

## 実績（感想）ゲートの扱いと判断根拠

DESIGN.md §4 は「既存ゲームの records の扱いに合わせる。最終的な必須/任意の線引きはオーナー判断（統合PRでは既存ゲーム側の扱いを起点に実装）」としており、proseka 固有の指定は無い。そこで、直近の同型統合である **ボク殺3の扱いをそのまま踏襲** した:

- 既存アカウント: 代行しても引き継ぎID・パスワードは変わらない（顧客が設定したものを使う）ため、結果にゲートは付けず、完了DMには任意の感想ボタンを添える。代わりに **2回目以降ゲート**（いちばん新しい完了済み proseka 注文の感想が無いと、次の proseka 注文を受け付けない。管理者と REVIEW_GATE_DAYS=30日より前の注文は対象外）を `proseka_pending_review` として実装。
- 新規作成: 結果（新しいユーザーID等）は **結果ゲート**（感想を書くまで見せない、`result_view` 経由）。感想ボタンの lookup（`secret_for`）も台帳ではなく暗号化ストアから結果を出すよう分岐を追加。
- records 部門として `proseka` を追加したので、実績パネルの部門別表示・最近の感想にも載る。

プロスピAは「受付のみでゲートの形が違う」ため前例にしなかった（代行しても引き継ぎ情報が変わらない点がボク殺3と同型のため）。

## /setup の選択肢上限（25）への対応

統合前の時点で `/setup` の選択肢は `len(GAMES) + len(SETUP_LABELS)` = 25 で Discord の上限ちょうどだった。プロセカを足すと26になり上限超過（既存テスト3件＋`test_setup_registers_and_dispatches` が実際に落ちた）ため、**プロセカは `/setup` の統合選択肢には入れず、専用コマンド `/proseka-setup` だけで設置**する形にした（コード内にもコメントあり）。パネル自体は `PANEL_KINDS` に登録済みなので、設置後の保持・再表示は他のパネルと同じ。将来、古い種類が整理されて枠が空けば `SETUP_LABELS` と `setup_table` に1行ずつ足すだけで `/setup` にも載せられる。

## 実行の守り（安全側に倒れる設計）

| ゲート/状態 | 既定 | 挙動 |
|---|---|---|
| `PROSEKA_LIVE` | OFF | OFF の間エンジンは必ずモック。注文フロー（注文→支払い→受付→実行→結果DM）はモックで最後まで回り、結果には必ず `dry_run` 表示が付く（本物と誤認させない） |
| `PROSEKA_ENGINE_ON` | OFF | 入金後の自動実行スイッチ。OFF の間は「オーナー作業待ち」として管理者に届き、手作業の完了/結果登録ボタンで進める（boku と同じ） |
| `PROSEKA_FC_ON` | OFF | 全曲FCの受付スイッチ。OFF の間はパネル表示に「受付停止中」と出し、注文チェック・/api/proseka/order・エンジンの3か所で断る |
| CAPTCHA (needs_human) | — | ジョブは「要人間対応」で停止。お客さんには自動突破しない旨の案内、管理者には WAFトークン入力モーダル＋再開ボタン。トークンはジョブ記録・台帳に保存せず、受け渡しファイル（`PROSEKA_WAF_TOKEN_FILE`、既定はデータ用フォルダ、権限600）にだけ置く |
| 引き継ぎ 24時間失効 | — | パネルと入力モーダルで「注文直前に発行」を案内。預かった時刻を `issued_at` として控え、管理者の引き継ぎ情報表示に残り時間の目安を出す |

## 未確定パラメータ（Mac 実測待ち）と、その間の挙動

| 未確定事項 | 現状の扱い（安全側） |
|---|---|
| 引き継ぎ実行の JWT 署名鍵（POST inherit/user/{id}） | 未実装のスタブ。LIVE で既存アカウントを実行すると `inherit_unconfirmed` で安全停止し、お客さんには「方法が未確定のため自動では進められない・セーブは元のまま」と案内 |
| ライブのスコア算出根拠（サーバー突合の有無・係数） | 係数未設定なら `score_basis_unset` で停止（推測で埋めない）。ただし MusicMeta（music_metas.json）がある譜面は sekai-calculator 式（公開コード由来）で base_score を使う経路を用意済み。環境変数 `PROSEKA_SCORE_DECK_FACTOR` / `PROSEKA_SCORE_PER_NOTE` で係数を注入可能 |
| 自宅回線で新規登録が CAPTCHA なしで通るか | Mac 再現キット（muse-bridge の proseka-mac-test）の結果待ち。登録が WAF で止まれば needs_human になる導線は実装済み |
| 楽曲購入の対応表 | **マスターから確定済み**（shops/shopItems/resourceBoxes で music→shopItem を一意解決。551件中550件がモック購入まで確認、music 241 のみ対応 item が無く対象外として数える）。ただし購入APIの実挙動（メソッド・コスト消費）は未検証なので LIVE では実測待ち |
| ミッション受取APIのメソッド、home/refresh の refreshableTypes の値 | パラメータ化済み（既定は仮置き）。LIVE 実行前に実測で見直すこと |
| jewel 保有の Suite 上の置き場所、storyId の対応（unit=章id 等） | engine 側で複数形式を許容／推定として明記。実測で確定させること |
| 新規作成後のお渡し（引き継ぎパスワード設定） | 作成はできても引き継ぎ設定が未確定のため、結果に `inherit_setup_pending` を付け、お渡し文面は「管理者から別途案内」としている |
| マスターJSONの配置 | リポジトリに同梱しない（resourceBoxes 等で約50MB）。探索順: `PROSEKA_MASTER_DIR` → `discord_free/proseka_master/` → `~/catsdaiko-host/proseka-master/` → 開発用 `~/workspace/proseka-analysis/master`。無い環境では `master_missing` で安全停止。本番では Mac の `~/catsdaiko-host/proseka-master/` にマスター一式を置くこと |
| 実クライアント（sekai_client.py）の配置 | LIVE 時のみ必要。探索: `PROSEKA_CLIENT_DIR` → `~/catsdaiko-host/proseka-client/` → 開発用 `~/workspace/proseka-analysis/client` |

## テスト結果

- 新規: `bash tools/run_tests.sh test_discord_proseka.py` → **30 passed**（メニューと料金・注文チェック・FC受付OFF・暗号化預かりと片づけ・/api/proseka/order の通し（price_unset 拒否・金額計算・組み合わせ違い・FC の二重ガード・管理者タダ）・実績ゲート（2回目以降/結果ゲート/lookup）・エンジンのモック実行（ストーリー+報酬+プール、全曲クリアの安全停止と係数ありでの完了、FC ゲート、楽曲購入、WAF シミュレーションでの needs_human、LIVE 引き継ぎの安全停止、マスター欠如、WAFトークンの権限600））。
- リベース後（基点 `baab13ae`）の全体: `bash tools/run_tests.sh` → **70ファイル成功・失敗は `test_discord_free.py` の1件のみ**。
  - その1件 `test_discord_free.py::QA::test_workspace_header` は **統合前からある環境要因の失敗**（本統合と無関係）。原因はこの作業環境の `no_proxy` 環境変数（`[::1]` 等を含む）を venv の httpx2 が解釈できず、anthropic クライアント生成時に `InvalidURL` になること。**基点（当初基点 `7a424f21` の worktree）でも同じテストが同じ理由で落ちることを確認済み**で、proxy 系環境変数を外すと passed になる。対象コード（`discord_free/qa.py`）は本統合で一切変更していない。Mac 本番環境では発生しない見込み。→ **リベースによる新規失敗はゼロ**。
  - リベース時のコンフリクト解消で見つけた「共通の末尾行が片方にだけ付く」型の取りこぼし（`compute_boku_amount` の return 行、`/api/boku/order` の継続行、`_deliver_product` の boku 分岐の末尾、bot.py の import 行重複、secret_for の boku 分岐の `return None`）は、ボク殺側テスト（test_discord_boku.py 30 passed）と ruff（All checks passed）で検出・修正済み。`/free-setup` の選択肢はボク殺・プロセカ両方を残す形に解消した。
- 環境メモ: この作業環境では system python に依存が無く PEP 668 でそのまま入れられなかったため、`~/workspace/.venv-shop`（venv）に CI と同じ依存を入れて `PY` を指定して実行した（AGENTS.md の「準備OK」相当を確認済み）。

## 次ステップ

1. 本 PR をオーナーが確認し、マージ判断（マージと本番反映はオーナー側。Mac 側で pull → テスト → 安全再起動）。
2. Mac 実測（登録CAPTCHA・ストーリー1話・ライブ1曲の段階検証）の結果を engine のパラメータへ反映（必要なら別PR）。
3. 本番配置の準備: Mac の `~/catsdaiko-host/proseka-master/` にマスターJSON一式、`~/catsdaiko-host/proseka-client/` に実クライアントを置く。
4. 料金はマージ後に price_set で設定し、パネル（`/proseka-setup` または `/free-setup`）は検証済みメニューから段階的に出す。
