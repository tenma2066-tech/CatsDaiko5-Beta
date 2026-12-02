#!/bin/bash
# Codex（クラウドのコンテナ）の環境づくり。作業の最初に Codex 自身が
#   bash tools/codex_setup.sh
# を実行する（AGENTS.md）。Codex の環境設定のセットアップスクリプトに書いてもよい。
# 依存を入れるのにだけインターネットが要る（テスト自体はネットなしで通る。2026-12-02 確認）。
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
  echo "Python 3.12 以上が見つかりません（このお店のコードは 3.12 が要ります）。" >&2
  echo "AGENTS.md の「インターネットが無くて入れられなかったら」と同じ手順で進め、PR にその旨を書いてください。" >&2
  exit 1
fi
echo "使う Python: $($PY --version)"

if ! "$PY" -m pip install -r requirements.txt -c constraints.txt pytest ruff; then
  echo "" >&2
  echo "依存を入れられませんでした（多くはインターネットが使えないため）。何度もやり直さないでください。" >&2
  echo "AGENTS.md の「インターネットが無くて入れられなかったら」の手順で進め、PR にその旨を書いてください。" >&2
  exit 2
fi

# tools/run_tests.sh は $PY が無ければ "python" を使う。python が 3.12 を指していない環境のために、ここで決めておく。
if ! command -v python >/dev/null 2>&1 || ! python -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)'; then
  echo "export PY=$(command -v "$PY")" >> "$HOME/.bashrc"
  echo "python が 3.12 ではないので、~/.bashrc に PY=$(command -v "$PY") を足しました。"
fi

echo "準備できました。テストは: bash tools/run_tests.sh"
