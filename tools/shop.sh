#!/bin/sh
# 🛠 お店の Mac のよく使う作業を、1回のコマンドで（2026-12-12・Muse が SSH で使う。行き来の回数を減らして速くする）。
#   使い方：ssh mac '~/ClaudeProjects/catsdaiko5-beta/tools/shop.sh <コマンド> [引数]'
#     status            いまの状態（ボット・コード・再起動の予約・最近のエラー）を1画面で
#     logs [行数] [語]   ログの最後（語を渡すとその語を含む行だけ）。既定 80行
#     test <ファイル…>   テスト（tools/run_tests.sh）。ファイルを省くと全部
#     deploy            discord-free を取り込み（fast-forward のみ）→ 全テスト → 通ったら安全再起動 → 起動を待って結果
#     restart           安全再起動して、起動を待つ
#     all               status と logs 40 をまとめて
# 秘密（~/.catsdaiko5.env・鍵・トークン）は出さない。ブランチは discord-free から変えない。
set -u
REPO="$HOME/ClaudeProjects/catsdaiko5-beta"
LOG="$HOME/catsdaiko-host/logs/app.log"
REQ="$HOME/catsdaiko-host/restart.request"
cd "$REPO" || exit 1

bot_pid() { pgrep -f "^$REPO/.venv/bin/python app.py" | head -1; }

status() {
  p=$(bot_pid)
  echo "## ボット"
  if [ -n "$p" ]; then echo "動いている（起動 $(ps -o lstart= -p "$p")）"; else echo "⚠️ 動いていない"; fi
  tail -300 "$LOG" | grep "ready as" | tail -1
  echo "## コード"
  git log --oneline -1
  git status -sb | head -3
  echo "## 再起動の予約"
  if [ -e "$REQ" ]; then echo "予約あり（実行中の注文が終わるのを待っている）"; else echo "なし"; fi
  echo "## 最近の例外（最後の300行）"
  n=$(tail -300 "$LOG" | grep -c "^Traceback")
  echo "Traceback ${n}件"
  [ "$n" -gt 0 ] && tail -300 "$LOG" | grep -A3 "^Traceback" | tail -8
}

logs() {
  lines=${1:-80}; pat=${2:-}
  if [ -n "$pat" ]; then tail -2000 "$LOG" | grep -v "rate limited" | grep -- "$pat" | tail -"$lines"
  else tail -"$lines" "$LOG" | grep -v "rate limited"; fi
}

log_lines() { wc -l < "$LOG" 2>/dev/null | tr -d ' '; }

wait_restart() {
  base=${1:-0}   # 再起動を頼む前のログの行数。これより後の行だけを見る（古い "ready as" を拾わない）
  i=0
  while [ -e "$REQ" ] && [ $i -lt 150 ]; do sleep 4; i=$((i+1)); done
  [ -e "$REQ" ] && { echo "⏳ まだ再起動していません（実行中の注文を待っています）"; return 0; }
  i=0
  while [ $i -lt 30 ]; do
    tail -n +"$((base+1))" "$LOG" | grep -q "ready as" && break
    sleep 3; i=$((i+1))
  done
  tail -n +"$((base+1))" "$LOG" | grep -E "ready as|Traceback" | tail -3
  tail -n +"$((base+1))" "$LOG" | grep -q "ready as" || { echo "⚠️ 再起動後の起動を確認できませんでした"; return 1; }
}

case "${1:-status}" in
  status) status ;;
  logs) shift; logs "$@" ;;
  test) shift
    out=$(tools/run_tests.sh "$@" 2>&1); rc=$?   # パイプの末尾の終了コードにならないよう、先に受ける
    echo "$out" | grep -v "^OK " | tail -40
    exit $rc ;;
  deploy)
    [ "$(git branch --show-current)" = "discord-free" ] || { echo "⚠️ ブランチが discord-free ではありません。止めました。"; exit 1; }
    before=$(git rev-parse --short HEAD)
    git fetch -q origin discord-free && git merge -q --ff-only origin/discord-free || { echo "⚠️ 取り込めませんでした（fast-forward できない）"; exit 1; }
    after=$(git rev-parse --short HEAD)
    [ "$before" = "$after" ] && { echo "新しいコミットはありません（$after）。"; exit 0; }
    git log --oneline "$before..$after"
    out=$(tools/run_tests.sh 2>&1); trc=$?; echo "$out" | grep -v "^OK " | tail -20
    [ $trc -eq 0 ] && echo "$out" | grep -q "すべて成功" || { echo "⚠️ テストが通らなかったので再起動していません。"; exit 1; }
    b=$(log_lines); touch "$REQ"; wait_restart "$b" ;;
  restart) b=$(log_lines); touch "$REQ"; wait_restart "$b" ;;
  all) status; echo; echo "## ログ（最後の40行）"; logs 40 ;;
  *) sed -n '2,12p' "$0" ;;
esac
