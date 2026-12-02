#!/bin/bash
# Codex（クラウドのコンテナ）の環境づくり。Codex の「環境」の設定で、セットアップスクリプトに
#   bash tools/codex_setup.sh
# と書く。インターネットが使えるのはこのセットアップの間だけでよい（テストはネットなしで通る。2026-12-02 確認）。
# - 入れるのは CI（.github/workflows/discord-free-ci.yml）と同じ依存。ブラウザ（Playwright）は入れない
#   （ブラウザのテストは、無ければ自動で飛ばされる）。
# - トークン・鍵などの秘密は、この環境には一切置かない（Codex の環境変数・シークレットにも入れない）。
set -euo pipefail

cd "$(dirname "$0")/.."

PY=""
for c in python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)'; then
    PY="$c"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.12 以上が見つかりません。Codex の環境設定で Python 3.12 を選んでください。" >&2
  exit 1
fi
echo "使う Python: $($PY --version)"

"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements.txt -c constraints.txt pytest ruff

# tools/run_tests.sh は $PY が無ければ "python" を使う。python が 3.12 を指していない環境のために、ここで決めておく。
if ! command -v python >/dev/null 2>&1 || ! python -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)'; then
  echo "export PY=$(command -v "$PY")" >> "$HOME/.bashrc"
  echo "python が 3.12 ではないので、~/.bashrc に PY=$(command -v "$PY") を足しました。"
fi

echo "準備できました。テストは: bash tools/run_tests.sh"
