#!/bin/bash
# xbot を Mac に移すための書き出し（VPS で root が実行。xbot-deploy.yml の step=export から呼ぶ）。
#  1. 常駐と管理サイトを止める（Mac と二重に投稿しないため。戻すときは step=start）
#  2. 予約・ルール・記録（SQLite）・画像・X のログイン情報（Cookie）をまとめる
#  3. Mac の公開鍵で暗号化して /tmp/xbot-export/ に置く（data.enc と key.enc）。開けるのは Mac の秘密鍵だけ
# ログ（Actions のログは公開）には件数と大きさしか出さない。
set -euo pipefail
PUB=${1:?公開鍵のパス}
APP=/opt/xbot
DATA=/var/lib/xbot/data
ENVF=/etc/xbot/env
OUT=/tmp/xbot-export
umask 077
WORK=$(mktemp -d /tmp/xbot-exp.XXXXXX)
chmod 711 "$WORK"   # 中は見せない（名前を知っている b・s にだけ xbot が入れる）。鍵 k は root だけ
trap 'rm -rf "$WORK"' EXIT
rm -rf "$OUT"; install -d -m 700 "$OUT"

echo "== 1. 止める"
systemctl stop xbot-worker xbot-web || true
for i in $(seq 1 30); do systemctl is-active --quiet xbot-worker || break; sleep 1; done
systemctl is-active xbot-worker xbot-web || true

echo "== 2. まとめる"
install -d -o xbot -g xbot -m 700 "$WORK/b" "$WORK/s"
cat > "$WORK/s/dump.py" <<'PY'
import json, os, sqlite3, sys
from playwright.sync_api import sync_playwright
data, out = sys.argv[1], sys.argv[2]
src = sqlite3.connect(os.path.join(data, "xbot.sqlite3"))
dst = sqlite3.connect(os.path.join(out, "xbot.sqlite3"))
src.backup(dst)                      # 書き込み途中でも壊れない写し
dst.close()
cur = src.cursor()
n = {t: cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("posts", "rules", "replied", "events")}
n["scheduled"] = cur.execute("SELECT COUNT(*) FROM posts WHERE state='scheduled'").fetchone()[0]
src.close()
cookies = {}
with sync_playwright() as p:
    for name, kind, prof in (("pc", "chromium", os.path.join(data, "profile")),
                             ("iphone", "webkit", os.path.join(data, "profile-iphone"))):
        if not os.path.isdir(prof):
            continue
        try:
            ctx = getattr(p, kind).launch_persistent_context(prof, headless=True)
            cookies[name] = [c for c in ctx.cookies() if "x.com" in c["domain"] or "twitter.com" in c["domain"]]
            ctx.close()
        except Exception as e:  # noqa: BLE001
            print(f"cookie {name}: 読めませんでした（{type(e).__name__}）")
with open(os.path.join(out, "cookies.json"), "w") as f:
    json.dump(cookies, f)
print("件数:", json.dumps(n), "cookie:", {k: len(v) for k, v in cookies.items()},
      "auth_token:", {k: any(c["name"] == "auth_token" for c in v) for k, v in cookies.items()})
PY
chown xbot:xbot "$WORK/s/dump.py"
sudo -u xbot bash -c "set -a; . $ENVF; set +a; cd /tmp && $APP/venv/bin/python $WORK/s/dump.py $DATA $WORK/b"
if [ -d "$DATA/uploads" ]; then cp -a "$DATA/uploads" "$WORK/b/uploads"; fi
echo "画像: $(ls "$WORK/b/uploads" 2>/dev/null | wc -l)件"

echo "== 3. 暗号化"
openssl rand -hex 32 > "$WORK/k"
tar czf - -C "$WORK/b" . | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:$WORK/k" -out "$OUT/data.enc"
openssl pkeyutl -encrypt -pubin -inkey "$PUB" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -in "$WORK/k" -out "$OUT/key.enc"
sha256sum "$OUT/data.enc" | cut -c1-16
ls -la "$OUT" | tail -n +2 | awk '{print $5, $9}'
echo "書き出しました（VPS の xbot は止めたままです。データは $DATA に残っています）"
