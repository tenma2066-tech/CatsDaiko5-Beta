#!/bin/bash
# lint とテストをまとめて実行する（CI と手元で共通）。
#   tools/run_tests.sh                      # ruff ＋ smoke ＋ selftest ＋ test_*.py 全部
#   tools/run_tests.sh test_discord_free.py # 指定したテストだけ
#
# 本番の Mac では、テストを直接（pytest などで）回さないこと。本番と同じ /tmp/bcsfe* を読み書き・削除する
# テストがあるため。このスクリプトは macOS では、作業ツリーを一時フォルダに写し、sandbox-exec で
# 本番の場所（/tmp、ホーム配下への書き込み、データ・秘密の読み取り、外のプロセスへのシグナル）を禁じて実行する。
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"

if [ "$(uname -s)" = "Darwin" ] && [ -z "${TNSHOP_SANDBOXED:-}" ]; then
  PY="$REPO/.venv/bin/python"
  [ -x "$PY" ] || { echo "$PY がありません（CLAUDE.md の「開発環境」を参照）" >&2; exit 2; }
  H="$(cd "$HOME" && pwd -P)"
  W="$(cd "$(mktemp -d)" && pwd -P)" || exit 2
  trap 'rm -rf "$W"' EXIT
  mkdir "$W/home" "$W/tmp" "$W/repo"
  rsync -a --exclude .git --exclude .venv --exclude instance --exclude __pycache__ \
    --exclude '*.log' --exclude tsum_gs_fulldump.json "$REPO/" "$W/repo/" || exit 2
  # コードに直接書かれた /tmp/bcsfe… は、写した側だけ一時フォルダに差し替える（本番の作業ツリーは変えない）。
  sed -i '' "s#/tmp/bcsfe#$W/tmp/bcsfe#g" "$W"/repo/*.py || exit 2
  # /bin/ps は、囲いの中では起動できない（特権つきのため）。常駐の番号を確かめる試験で使う。見るだけなので外で動かす。
  cat > "$W/profile.sb" <<SB
(version 1)
(allow default)
(deny file-write* (subpath "/private/tmp") (subpath "$H"))
(deny file-read* file-write*
  (regex #"^/private/tmp/bcsfe")
  (literal "$H/.catsdaiko5.env")
  (subpath "$H/catsdaiko-host")
  (subpath "$H/.config/gh"))
(deny network-outbound (remote ip "localhost:10055"))
(allow process-exec (literal "/bin/ps") (with no-sandbox))
(deny signal)
(allow signal (target same-sandbox))
SB
  # env -i：本番の環境変数（トークンや鍵）を引き継がない。
  sandbox-exec -f "$W/profile.sb" env -i \
    HOME="$W/home" TMPDIR="$W/tmp" PATH="/usr/bin:/bin" LANG=ja_JP.UTF-8 \
    BCSFE_PARALLEL_ROOT="$W/tmp/parallel" PUNI_DATA_DIR="$W/tmp/puni" \
    PYTHONDONTWRITEBYTECODE=1 TNSHOP_SANDBOXED=1 PY="$PY" XBOT_CHROMIUM="${XBOT_CHROMIUM:-}" \
    XBOT_REQUIRE_BROWSER="${XBOT_REQUIRE_BROWSER:-1}" \
    nice /bin/bash "$W/repo/tools/run_tests.sh" "$@"
  exit $?
fi

cd "$REPO" || exit 2
PY="${PY:-python}"
export XBOT_REQUIRE_BROWSER="${XBOT_REQUIRE_BROWSER:-1}"      # X の画面の試験を、ブラウザが無いときに黙って飛ばさない
failed=()

run() {  # run <名前> <コマンド...>
  local name="$1" out; shift
  if out="$("$@" 2>&1)"; then
    printf 'OK   %s  %s\n' "$name" "$(printf '%s\n' "$out" | tail -n 1)"
  else
    printf 'NG   %s\n%s\n' "$name" "$out"
    failed+=("$name")
  fi
}

if [ $# -eq 0 ]; then
  run ruff "$PY" -m ruff check --no-cache .
  run smoke_bcsfe.py "$PY" smoke_bcsfe.py
  run selftest.py "$PY" selftest.py
  set -- test_*.py xbot/test_logic.py
fi
# ファイルごとに別のプロセスで回す（まとめて回すと、テスト同士が状態を持ち越して失敗する）。
for t in "$@"; do
  run "$t" "$PY" -m pytest -q -s -p no:cacheprovider "$t"
done

if [ ${#failed[@]} -gt 0 ]; then
  echo "失敗: ${failed[*]}"
  exit 1
fi
echo "すべて成功"
