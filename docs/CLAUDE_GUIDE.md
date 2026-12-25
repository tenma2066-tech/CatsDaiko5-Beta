# Claude 向けの補足（Claude Code で作業するとき）

説明とルールの正本は、リポジトリ直下の **`CLAUDE.md`**。先にそれを全部読むこと。このファイルは補足だけで、食い違うときは `CLAUDE.md` が優先。

## 返答
- **返答・コミットメッセージ・画面の文言は日本語**。依頼主はスマホで読むので、結論を先に、短く、かみくだいて。

## よく使う手順
- **Mac（`discord-free`）**：テストは `tools/run_tests.sh`。反映は `CLAUDE.md`「いまの状態」の手順（再起動は `touch ~/catsdaiko-host/restart.request`）。
- **CI を確かめる**：`gh run list --branch discord-free`。ログは `gh run view <番号> --log-failed`。
- **`main` に入れる**（＝VPS に反映）：Mac の作業ツリーは切り替えず、`git worktree`（`../catsdaiko-vps-notice`）で作業する。
  `git fetch origin main` → `origin/main` の上に変更を載せる → `git push origin HEAD:main`。ほかのコミットが `main` に入っていることがあるので、作業ブランチをそのまま `main` に push しない。
- **VPS の反映を確かめる**：`Deploy to VPS`・`CI` が成功したか見る → `/health` が 200（URL は `CLAUDE.md`「デプロイと確認」）。
  終わるのを待つときは、短い `sleep` を何度もつなげず、条件がそろうまで待つループ（`until ...; do sleep 20; done`）にする。
- **xbot**（X の自動化）：`docs/XBOT_NOTES.md`。Mac で動く（入れ替えは `tools/xbot_release.sh`）。`main` の `xbot/deploy/run.txt` を変えて push すると VPS で実行されるので、触らない。
- **画面を確かめる**：Playwright で `app.py` をローカル起動して開く。スマホ幅（390×844）で見る。決済なしなら `PAYMENTS_ENABLED=0`。
  本番の Mac では、本番と別のポート・一時のデータ置き場を使い、本番の env を読み込まないこと（`/tmp/bcsfe*` は本番と共用になる点にも注意）。

## してはいけないこと
- 依頼主の OK なしに、本番の X で投稿・DM 送信をする／本番で決済を試す。
- 料金（`PRICES`）をコードで変える。
- 古い注文のためのメニュー名・データを消す。
- 秘密情報をチャットで受け取る・コードやログに書く（置き場所は `CLAUDE.md`「いちばん大事な3つ」）。
- PR を頼まれていないのに作る。
