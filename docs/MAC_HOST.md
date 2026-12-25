# 自宅Mac（本番ホスト）の運用手順

TN SHOP の本番は自宅の MacBook Air（M2・macOS 15.4）で動いている。この文書は、その Mac の **起動のしかた・見張り・遠隔操作・バックアップ・
障害時の手順** をまとめたもの（2026-11-30 時点）。変更の経緯は `docs/PAYPAY_RECEIVE_MIGRATION.md` §16。

> 前提：オーナーは Mac を直接触れない（スマホの Discord と Claude アプリだけ）。Claude（Remote Control）は **sudo を使えない**。
> root が要る操作は、オーナーが Discord の遠隔操作コンソールから `sudo …` を打つ。

---

## 1. いまの起動のしかた（無人起動・2026-11-30 23:31 に切り替え）

再起動後、**だれもログインしなくても**次の4つが動く。自動ログインは使っていない。Mac のログインパスワードは変えていない。

| LaunchDaemon（`/Library/LaunchDaemons/`） | 中身 | 動くユーザー | ログ |
|---|---|---|---|
| `com.tnshop.boot.netguard` | ネットの見張り（`/Library/Application Support/TNShop/netguard.sh`） | root | `/var/log/tnshop-netguard.log` |
| `com.tnshop.boot.tor` | Tor（ツムツムのログイン用 SOCKS 127.0.0.1:9050） | nakayamatoshirou | `~/catsdaiko-host/logs/boot-tor.log` |
| `com.tnshop.boot.shop` | お店（Flask＋Discord ボット。`~/catsdaiko-host/run.sh`） | nakayamatoshirou | `~/catsdaiko-host/logs/app.log` |
| `com.tnshop.boot.claude` | Claude Code Remote Control（`claude remote-control --name MacBook-Air`） | nakayamatoshirou | `~/Library/Logs/ClaudeRemote/output.log` |
| `com.tnshop.boot.codex` | Codex のリモート操作の見張り（iPhone の Codex アプリから使う・`~/catsdaiko-host/unattended/start-codex.sh`→`codex-loop.sh`・30秒ごとに起こす・2026-12-12） | nakayamatoshirou | `~/Library/Logs/CodexRemote/output.log` |

- どれも `KeepAlive`（落ちたら15秒後に起動し直す。ネットの見張りは30秒）。
- 起動スクリプトは `~/catsdaiko-host/unattended/start-{tor,shop,claude}.sh`。共通部品 `common.sh`：
  - **二重起動の防止**：同じものが動いていたら起動せず60秒待って終わる（`pgrep -f '^実行ファイルの絶対パス'`）＋`lockf` のロック。
    型はコマンドの**先頭**だけを見る（2026-12-01：型の文字を含むだけの別のシェル＝`pkill …` を打った Claude のシェルを数えてしまい、
    ボットの再起動が最大60秒遅れた）。Claude は `^/usr/bin/caffeinate -i -s …/claude remote-control`（claude 本体はプロセス名を書き換えるため）。
  - **ネット待ち**：最大2分待ってから起動（つながらなくても先へ進む。各サービスは自分で再接続する）。
  - スリープ防止：お店は `caffeinate -ims`、Claude は `caffeinate -i -s`（切り替え前と同じ）。`pmset` の SleepDisabled=1 も維持。
- 元の LaunchAgent 3つ（`local.claude.remote`・`com.tnshop.discordfree`・`sh.brew.tor`）は止めて `~/catsdaiko-host/unattended/backup/agents/` に退避
  （二重起動しないよう `~/Library/LaunchAgents/` からは外してある）。切り替え前の控えは `unattended/backup/original-20261130/`（plist・run.sh・pmset）。

### 状態の確かめ方（sudo なしでよい）
```sh
for l in netguard tor shop claude; do launchctl print system/com.tnshop.boot.$l | grep -E "state|pid ="; done
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:10055/health   # 200
nc -z 127.0.0.1 9050 && echo tor-ok
```

### ⚠️ 切り替えで変わったこと
- **ボットの再起動**：`launchctl kickstart -k gui/$(id -u)/com.tnshop.discordfree` は**もう使えない**。
  代わりに **`touch ~/catsdaiko-host/restart.request`**（安全な再起動：実行中・入金確認中の注文が終わるのを待ってボットが自分で再起動。
  待つあいだは新しい実行を始めない。管理パネル「🛟 安全に再起動」も同じ）。どうしてもすぐ止めるときだけ
  `pkill -f "^$HOME/ClaudeProjects/catsdaiko5-beta/.venv/bin/python app.py"`
  （**先頭一致 `^` 必須**。launchd が15秒で起動し直す。sudo 不要。実行中の注文は中断される）。
  遠隔操作パネルの「🔄 ボットを再起動」も、安全な再起動の予約になる。
- **Mac の再起動**：遠隔操作パネルの「🔁 Mac を再起動」（osascript）はログイン前は効かない。コンソールで `sudo shutdown -r now`。
- **Mac の画面で直接 `claude` を動かさない**（認証の保存先が食い違うおそれ。§2）。

---

## 2. Claude Code の認証（ログイン前のキーチェーン問題）

- Claude Code は認証（Max 5x の OAuth）を **ログインキーチェーン**（サービス名 `Claude Code-credentials`）に置き、`security` コマンドで読む。
  **ログイン前はログインキーチェーンが開かない**ので、そのままでは無人起動で認証できない。
- 調べた結果：キーチェーンが読めないとき、Claude Code は `~/.claude/.credentials.json` を使う（保存方式に keychain-with-plaintext-fallback がある）。
  偽の `security`・偽の認証ファイルで確かめた。
- 対策：無人起動の claude の PATH の先頭に、**必ず失敗する代役** `~/catsdaiko-host/unattended/bin/security` を置く → 認証は**いつもファイル**を使う
  （ログイン前後で保存先が変わって、更新済みの認証を失うのを防ぐ）。ファイルは権限600。
- 写し替え：`unattended/creds.py export`（キーチェーン→ファイル）・`import`（ファイル→キーチェーン）・`check`。中身は表示しない。
  切り替え（cutover）が自動で export、元に戻す（rollback）が自動で import する。
- 代償：認証がディスクに平文で置かれる。FileVault は無効なので、Mac 本体を盗まれると読める。ログイン前に起動する以上、避けられない。
- iPhone からの使い方：Remote Control は「MacBook-Air という作業場所」を登録する形。**iPhone の Claude アプリで MacBook-Air を選び、新しい会話を
  始める**と Mac 側で会話が立ち上がる。作業場所の ID は切り替え前後で同じだった。

### GitHub の鍵（同じ問題）
- `gh`・`git push` の鍵もログインキーチェーンにあったため、無人起動の Claude からは push できなくなった。
- `sudo sh ~/catsdaiko-host/unattended/github-auth.sh`（**Mac にログインしているあいだに**）で `~/.config/gh/hosts.yml`（600）に写し、
  `gh auth setup-git` で git も gh 経由にした（2026-11-30 実施・push できることを確認）。gh のトークンを入れ替えたら、もう一度これを実行する。

---

## 3. ネットの見張り（netguard）

- root で動く（Wi-Fi の入れ直しに root が要る）。書き換えられないよう `/Library/Application Support/TNShop/` に置く（root 所有）。
- 30秒ごとに既定の経路を確認。**3分つながらない**とき：Wi-Fi の電源を入れる → 保存済みの SSID（`wifi-ssid`。いまは `nakayamasyouji-5G`）に、
  システムのキーチェーンのパスワードでつなぎ直す（表示・保存しない）。3回に1回は Wi-Fi の電源を入れ直す。つながっているあいだは何もしない。再起動はしない。
- Wi-Fi の事前調査：WPA2 のパスワード式（企業向けの 802.1X ではない）・パスワードは**システムのキーチェーン**にある（ログイン前でも使える場所）・
  ログインキーチェーンには Wi-Fi のパスワードが1つも無い → ログイン前の自動接続の条件はそろっている。
  ただし**実際にログイン画面のままつながった記録は無い**（前回の起動は 2026-10-09 で、当時のログは消えていた）。

### 未実施のテスト
- **Wi-Fi の見張りのテスト**：`sudo sh ~/catsdaiko-host/unattended/wifitest.sh`（準備済み・オーナーが「今はいい」で保留）。
  Wi-Fi を切り、見張りが戻すかを測る。最大10分ほどボット・コンソール・Claude が切れる。7分たっても戻らなければテスト自身がつなぎ直す安全装置つき
  （20分まで）。結果はオーナーに DM。4分を過ぎると VPS の緊急用ボットが入ることがある（戻れば自動で交代）。
- **再起動テスト**（ログインせずに全部動くか）：Mac のそばに人がいる日に。`sudo shutdown -r now` → 数分後、Discord のボットと iPhone の Claude が
  つながるかを見る。Wi-Fi がつながらなかったときに備え、ログイン画面を触れる人がいること。

---

## 4. 切り替え・元に戻す

| やること | コマンド（コンソールで） | 中身 |
|---|---|---|
| 無人起動にする | `sudo sh ~/catsdaiko-host/unattended/install.sh` | `cutover.sh` を1回きりのシステムの仕事として実行（画面が切れても続く）。ネットの見張り→Tor→お店→Claude の順に切り替え、動かなければ1つずつ自動で元に戻す。結果はオーナーに DM |
| 元に戻す | `sudo sh ~/catsdaiko-host/unattended/rollback.sh` | `rollback-run.sh`：デーモンを外し、退避した LaunchAgent を戻し、認証をキーチェーンに書き戻す。**だれもログインしていないときに戻すと、次にログインするまで止まったまま** |
| GitHub の鍵を写す | `sudo sh ~/catsdaiko-host/unattended/github-auth.sh` | §2 |
| Wi-Fi のテスト | `sudo sh ~/catsdaiko-host/unattended/wifitest.sh` | §3 |

- 実行の記録：`~/catsdaiko-host/logs/unattended-cutover.log`。
- 2026-11-30 の経過：23:26 に誤って rollback.sh を実行（切り替え前だったので何も起きず）→ 23:29 install.sh で4つとも ✅ → GitHub の鍵を写した。
- 道具一式（`~/catsdaiko-host/unattended/`）は**リポジトリの外**。Mac が壊れたときは、バックアップ（§6）の env から作り直すか、この文書から作り直す。

---

## 5. 見張り・遠隔操作（Discord）

- **Mac の健康診断**（10分ごと・`discord_free/machealth.py`）：電池・電源・スリープ設定・CPU・メモリ・ディスク・熱・Tor・VPS。
  電池だけで残り15%以下／ディスク1GB未満 → 3ゲームの新規注文を自動で一時停止、直ったら自動で再開。ほかは管理者に知らせるだけ。
  **MacBook は停電後の自動起動（autorestart）の設定が無い**（電池があるため）。電池まで切れたら、だれかが電源ボタンを押す必要がある。
- **VPS の見張り**（main の `mac_watch.py`）：Mac から1分ごとの heartbeat が5分途切れたらオーナーに DM し、**緊急用ボット**（`emergency_bot.py`）が
  同じボットで代わりに入る（メンテ表示・お客さんへの案内・チケット・`/emergency`）。Mac が戻ると自動で交代。
- **遠隔操作パネル**（`/console-setup` で置いた専用チャンネル・`discord_free/console.py`・`shell.py`）：
  対話できるコンソール（pty の bash。チャンネルに打つと入力・iPhone の自動変換を戻す・sudo 可＝パスワードの1行はすぐ消して記録しない）、
  操作メニュー（ログ・ディスク・重いプログラム・Tor 再起動・ログ整理・ボット再起動・Mac 再起動）。
  守り：管理者だけ・**暗証番号＋iPhone の6桁（TOTP）の二段構え**・3回まちがえると1時間ロック・操作は `~/catsdaiko-host/logs/console_audit.log`
  と通知チャンネルに残す。iPhone をなくして6桁が使えないときは、Claude に頼んで設定 `console_totp` を空にする。
- Mac が止まっているときは遠隔操作パネルは使えない（VPS からは Mac に届かない）。「🛟 緊急用」パネルを使う。

---

## 6. バックアップ

- 1日1回、データ（作り直せないもの）と `~/.catsdaiko5.env` を暗号化して VPS に送る（`discord_free/maclink.py`）。最新30日分。
- 鍵 `MAC_BACKUP_KEY` は Mac の env と GitHub Secrets にある。戻し方：Mac に鍵があれば `tools/mac_restore.py --to <新フォルダ>`、
  Mac ごと失ったら `tools/mac_restore_github.py --to <新フォルダ>`（Actions `mac-restore.yml` が新しい Mac の公開鍵で包み直す）。どちらも本番で確認済み。
- `~/catsdaiko-host/unattended/` 自体はバックアップに入っていない（この文書から作り直せる）。
- 上限は暗号化前 1.9MB（`maclink.BACKUP_MAX`）。超えると毎回「バックアップが大きすぎて送れません」になり送られない。
  2026-12-06 に自販機の商品ファイル（1.1MB の zip）で超えた → **自販機の商品ファイル `data/paypay/vend/` は入れない**（商品の一覧は入れる。元はオーナーが持っている）。
  いまは約 0.96MB。大きいファイルを data/paypay に置く機能を足すときは、ここに入るかを考える。
- **X自動化**：台帳（予約・ルール・設定・結果）と予約の画像も入れる（2026-12-25〜）。入りきらないときは、結果の日数 → 画像の順に減らし、わけと大きさを知らせる。お店のデータが先。
  画像は全部だと約 25MB あり、上限（約 1.9MB）を超えるので、一部しか入らない。戻したら `~/catsdaiko-host/xbot/data/` に置く。
  入っていないもの：X のログイン（Cookie）とチャットの暗証番号 → 戻したあとにパネルから入れ直す。移行用の鍵 `~/catsdaiko-host/xbot-migrate/priv.pem`（移行のときだけ使う）。

---

## 7. 障害時の早見表

| 症状 | まずやること |
|---|---|
| ボットが反応しない・Mac は動いている | 遠隔操作パネル →「🧰 操作メニュー」→「🔄 ボットを再起動」 |
| iPhone の Claude から MacBook-Air につながらない | Discord のコンソールで `launchctl print system/com.tnshop.boot.claude \| grep state` と `tail ~/Library/Logs/ClaudeRemote/output.log`。認証切れなら（Mac にログインできる人が）`claude` でログインし直し → `creds.py export` |
| 「Mac が止まっています」の DM（VPS から） | 緊急用ボットが代わりに入っている。Mac の電源・Wi-Fi・電池を確かめる（そばの人） |
| 新しい方式がおかしい | コンソールで `sudo sh ~/catsdaiko-host/unattended/rollback.sh`（ログインしたままのときに） |
| Claude から push できない | §2 の github-auth.sh を、Mac にログインしているあいだに |
| X自動化が動いていない・通知に「起動してもすぐ止まります」 | `tail -50 ~/catsdaiko-host/logs/xbot.log`。ボットは30秒ごとに起動し直す（設定 `xbot_on`）。下の §8 |
| `playwright install` が何も出さずに止まる | `~/Library/Caches/ms-playwright/.links/` に `~/Downloads` の中を指す記録があると macOS の保護で読めずに固まる → その記録を `~/catsdaiko-host/pw-links-backup/` に移す（2026-12-06 にやった） |


---

## 8. X自動化（xbot）を Mac で動かす（2026-12-06〜）

- **何**：X の予約投稿・DM 自動返信（ブラウザの自動操作。X の API は使わない）＋ Claude Haiku の返信・ふつうの投稿。前は VPS、2026-12-06 に Mac へ移した。
- **いまの形・決まり・困ったとき**は `docs/XBOT_NOTES.md`。
- **場所**：プログラム `~/catsdaiko-host/xbot/current`（→ `releases/<版>`。`tools/xbot_release.sh` で入れ替える。**作業フォルダからは動かさない**）／部品 `~/catsdaiko-host/xbot/venv`／ブラウザの本体 `~/catsdaiko-host/xbot/browsers`（WebKit だけ）／データ `~/catsdaiko-host/xbot/data`（700）／ログ `~/catsdaiko-host/logs/xbot.log`。
- **動かし方**：お店のボットが子として起こす（設定 `xbot_on`。止めるのはパネルの「🔌」）。止まっていれば起こし、20 分動きが無ければ起こし直す（1 時間に 2 回まで）。版が替わったら、投稿の合間に入れ替える。ボットが再起動しても、常駐はそのまま。
  `current` が無いと起こさずに知らせる → `sh tools/xbot_release.sh setup`・`make`・`use <名前>`。常駐の中に 127.0.0.1:8091 の窓口（Cookie・暗証番号の受け渡し・合言葉つき）。
- **ブラウザ**：WebKit（iPhone の画面）1 つ。投稿も DM も同じ。ネットは家の回線。
- **鍵**：ボットが常駐に渡すのは `ANTHROPIC_API_KEY`・`ANTHROPIC_WORKSPACE_ID`・`AI_USD_JPY`・`XBOT_AI_MODEL` と PATH など決めたものだけ（ほかの秘密は渡さない）。
- **操作**：Discord の専用チャンネル「🐦｜x自動化」のパネル（くわしくは `docs/XBOT_NOTES.md`）。Claude が CLI で触るときは：
  - 状態：`.venv/bin/python -c "from discord_free import xbotmac as X; print(X.panel_text(True))"`
  - 止める・起動：`X.stop_worker()`（区切りまで最大90秒待つ）→ ボットが2分以内に起動し直す。コードを変えたら `tools/xbot_release.sh`（作業フォルダを直しても、本番は変わらない）。
  - 設定を直接：`X.load('store').put('paused', True)` など（常駐は20秒ごとに読み直す）。
- **ログインが切れたら**：パネル「🔑 ログイン（Cookie）」に iPhone の Orion＋Cookie-Editor の Export → JSON を貼る。新しい端末では DM に「🔢 チャットの暗証番号」（4桁）が1回要る（2026-12-06 に入力済み）。
- **VPS に戻すとき**：main の `xbot/deploy/run.txt` の1行目を `start` にして push（xbot-deploy.yml）→ VPS の xbot が動き出す。**先に Mac の「🔌」で止める**（二重投稿になる）。
  VPS のデータは 2026-12-06 23:00 ごろの写しのまま（その後の予約の変更は入っていない）。VPS の古い管理サイト（tnshop-xbot.duckdns.org）は止めた（`retire`）。
- **移行のやり方（もう一度やるとき）**：main の run.txt を `export` → VPS が xbot を止めて、予約・ルール・記録・画像・Cookie を **Mac の公開鍵（`xbot/deploy/migrate_pub.pem`）で暗号化**して Actions の成果物に（1日で消える）
  → Mac で `gh run download <run> -n xbot-export -D <一時フォルダ>` → `.venv/bin/python -m discord_free.xbotmac import <フォルダ>`（中身は画面に出さない・一時停止にしておく）
  → 常駐を起動 → `python -m discord_free.xbotmac login-import`（Cookie を常駐に渡して消す）→ `login-status` でログインを確かめる → 一時停止を元に戻す → 成果物を `gh api -X DELETE .../artifacts/<id>` で消す → run.txt を `retire`。
  秘密鍵は `~/catsdaiko-host/xbot-migrate/priv.pem`（Mac だけ・600）。
