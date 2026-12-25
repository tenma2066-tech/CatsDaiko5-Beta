#!/bin/sh
# 🐦 X の常駐（xbot）の入れ替え。作業フォルダとは別の、専用の置き場から動かす（作業中の枝や書きかけに左右されないように）。
#   tools/xbot_release.sh setup          部品（venv）とブラウザ本体を専用の置き場に用意する（はじめと、版を上げたとき）
#   tools/xbot_release.sh make [コミット]  コミットの xbot/ を releases/<日時-番号>/ に置く（まだ切り替えない）。出た名前を use に渡す
#   tools/xbot_release.sh use <名前>      その版に切り替える（常駐は、お店のボットが区切りで入れ替える）
#   tools/xbot_release.sh back           1 つ前の版に戻す
#   tools/xbot_release.sh status         いまの版と、置いてある版
# 書きかけは入らない（コミットした物だけ）。台帳・ログイン情報（data/）には触らない。
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
HOME_DIR="${XBOT_HOME:-$HOME/catsdaiko-host/xbot}"
REL="$HOME_DIR/releases"
PY="$HOME_DIR/venv/bin/python"

point() {     # current を、すき間なく切り替える
  [ -f "$REL/$1/xbot/xbot/worker.py" ] || { echo "⚠️ その版はありません：$1" >&2; exit 1; }
  old=$(readlink "$HOME_DIR/current" 2>/dev/null || true)
  [ "$old" = "releases/$1" ] && { echo "もう $1 です"; return 0; }
  [ -n "$old" ] && echo "${old#releases/}" > "$HOME_DIR/previous"
  ln -s "releases/$1" "$HOME_DIR/current.new"
  "${SYSPY:-/usr/bin/python3}" -c 'import os,sys; os.replace(sys.argv[1], sys.argv[2])' "$HOME_DIR/current.new" "$HOME_DIR/current"
  echo "✅ $1 に切り替えました"
}

case "${1:-status}" in
  setup)
    mkdir -p "$REL" "$HOME_DIR/browsers"; chmod 700 "$HOME_DIR"
    [ -x "$PY" ] || uv venv -q --python 3.12 "$HOME_DIR/venv"
    uv pip install -q --python "$PY" -r "$REPO/xbot/requirements-mac.txt"
    PLAYWRIGHT_BROWSERS_PATH="$HOME_DIR/browsers" "$PY" -m playwright install webkit
    echo "✅ 用意できました" ;;
  make)
    sha=$(git -C "$REPO" rev-parse --short "${2:-HEAD}")
    name="$(/bin/date +%Y%m%d-%H%M)-$sha"
    mkdir -p "$REL/$name.tmp"
    git -C "$REPO" archive "$sha" xbot | tar -x -C "$REL/$name.tmp"
    PYTHONPATH="$REL/$name.tmp/xbot" PYTHONDONTWRITEBYTECODE=1 XBOT_DATA_DIR="$REL/$name.tmp/.check" "$PY" -c "import xbot.worker, xbot.browser, anthropic, playwright" \
      || { echo "⚠️ 読みこめないので、置きませんでした" >&2; /bin/rm -r "$REL/$name.tmp"; exit 1; }
    mv "$REL/$name.tmp" "$REL/$name"
    echo "$name" ;;
  use) point "${2:?版の名前がいります}" ;;
  back) point "$(cat "$HOME_DIR/previous")" ;;
  status)
    echo "いま：$(readlink "$HOME_DIR/current" 2>/dev/null || echo なし)"
    ls -1 "$REL" 2>/dev/null | tail -8 ;;
  *) sed -n '2,8p' "$0" ;;
esac
