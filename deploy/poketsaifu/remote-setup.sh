#!/bin/bash
# VPS の上で root で動く（.github/workflows/poketsaifu-deploy.yml が SSH で呼ぶ）。
# PoketSaifu を /opt/poketsaifu に置いて起動し、お店の Caddy に「ホスト名 → poketsaifu-upstream:8080」の
# 1 ファイル（caddy-sites/poketsaifu.caddy）を足して読み直させる。
#   $1 = 作業フォルダ（Actions が mktemp -d で作った 700 のフォルダ。src.tgz・remote-setup.sh・任意で secrets.env）
#   $2 = 出すホスト名
#   $3 = 運営の人にする利用者（id か ID・任意）
# 決まり：お店のコンテナ・データ・設定には、caddy-sites/poketsaifu.caddy 以外に触れない。
#         どこかで失敗したら、PoketSaifu を前の版（イメージ・設定・Caddy のファイル）に戻す。
#         ログには秘密もアプリのログも出さない（決まった文だけ）。
set -euo pipefail
WORK="$1"; HOST="$2"; ADMIN="${3:-}"
APP=/opt/poketsaifu
SHOP=/opt/catsdaiko
SITE="$SHOP/caddy-sites/poketsaifu.caddy"
fail() { echo "::error::$*"; exit 1; }
# --- 入力の確かめ（文字列全体を [[ =~ ]] で。改行は通さない）。作業フォルダを確かめてから、消す処理を付ける ---
[[ "$WORK" =~ ^/tmp/ps-deploy\.[A-Za-z0-9]{10}$ ]] && [ -d "$WORK" ] && [ ! -L "$WORK" ] || fail "作業フォルダが正しくありません"
cleanup() { rm -rf -- "$WORK"; }
trap cleanup EXIT
[[ "$HOST" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || fail "ホスト名が正しくありません"
[ ${#HOST} -le 200 ] || fail "ホスト名が長すぎます"
[[ "$ADMIN" =~ ^([A-Za-z0-9_-]{1,20})?$ ]] || fail "運営の人の指定が正しくありません"
[ -f "$WORK/src.tgz" ] || fail "ソースがありません"
[ -d "$SHOP/caddy-sites" ] || fail "お店の Caddy の設定の場所が見つかりません"

# --- 同時に 2 つ動かさない（手作業のデプロイとも） ---
exec 9>/run/poketsaifu-deploy.lock
flock -w 600 9 || fail "ほかのデプロイが終わりません"

# --- お店の Caddy（お店の compose の caddy サービスだけ）と、そのネットワーク ---
CADDY="$(docker ps -q --filter label=com.docker.compose.service=caddy --filter "label=com.docker.compose.project.working_dir=$SHOP")"
[ "$(printf '%s\n' "$CADDY" | grep -c .)" = 1 ] || fail "お店の Caddy が 1 つに決まりません"
PROJ="$(docker inspect "$CADDY" --format '{{index .Config.Labels "com.docker.compose.project"}}')"
NET="${PROJ}_default"
docker inspect "$CADDY" --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' | grep -qx "$NET" || fail "お店のネットワーク（$NET）が見つかりません"

# --- 置き場所 ---
mkdir -p "$APP/data" "$APP/releases"
chmod 700 "$APP" "$APP/data" "$APP/releases"
chown 1000:1000 "$APP/data"
VER="$(date +%Y%m%d%H%M%S)"
REL="$APP/releases/$VER"
mkdir -p "$REL"
tar xzf "$WORK/src.tgz" -C "$REL"
cp "$WORK/Dockerfile" "$REL/.ps-Dockerfile"

# --- 前の版を覚える（戻すため） ---
PREV_TAG=""; [ -f "$APP/compose.env" ] && PREV_TAG="$(sed -n 's/^PS_IMAGE_TAG=//p' "$APP/compose.env")"
[ -f "$APP/app.env" ] && cp -p "$APP/app.env" "$APP/app.env.prev"
[ -f "$APP/compose.env" ] && cp -p "$APP/compose.env" "$APP/compose.env.prev"
OLD_SITE=""; HAD_SITE=""; if [ -f "$SITE" ]; then HAD_SITE=1; OLD_SITE="$(cat "$SITE")"; fi

rollback() {
  echo "::warning::PoketSaifu を前の版に戻します"
  # 失敗した版のソースとイメージは残さない（失敗を繰り返してもディスクを使い切らない）
  rm -rf -- "$REL"; docker rmi "poketsaifu:$VER" >/dev/null 2>&1 || true
  if [ -n "$HAD_SITE" ]; then printf '%s\n' "$OLD_SITE" > "$SITE.tmp" && mv -f "$SITE.tmp" "$SITE"; else rm -f "$SITE"; fi
  docker exec "$CADDY" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 \
    || echo "::error::Caddy を元に戻す読み直しにも失敗しました。お店を確かめてください"
  [ -f "$APP/app.env.prev" ] && cp -p "$APP/app.env.prev" "$APP/app.env"
  if [ -f "$APP/compose.env.prev" ] && [ -n "$PREV_TAG" ]; then
    cp -p "$APP/compose.env.prev" "$APP/compose.env"
    (cd "$APP" && docker compose -p poketsaifu --env-file compose.env up -d >/dev/null 2>&1) || echo "::error::前の版を起動できません"
  else
    (cd "$APP" && docker compose -p poketsaifu --env-file compose.env down >/dev/null 2>&1) || true
    rm -f "$SITE"
  fi
}

# --- 組み立て（お店のイメージには触れない） ---
docker build -q -t "poketsaifu:$VER" -f "$REL/.ps-Dockerfile" "$REL" >/dev/null || { rm -rf -- "$REL"; fail "イメージを組み立てられません"; }

# --- 設定。compose.env（compose が読む）と app.env（アプリだけが読む・600）を分ける ---
umask 077
touch "$APP/app.env"
setkv() { # $1 file $2 key $3 value（値は決まった字だけ）
  [[ "$3" =~ ^[A-Za-z0-9._~+/=:@-]{1,512}$ ]] || fail "設定 $2 の値に使えない字があります"
  grep -v "^$2=" "$1" > "$1.tmp" || true
  printf '%s=%s\n' "$2" "$3" >> "$1.tmp"
  mv -f "$1.tmp" "$1"
}
setkv "$APP/app.env" PS_PUBLIC_URL "https://$HOST"
if [ -f "$WORK/secrets.env" ]; then
  while IFS='=' read -r k v; do
    case "$k" in GOOGLE_CLIENT_ID|GOOGLE_CLIENT_SECRET|MS_CLIENT_ID|MS_CLIENT_SECRET|PS_GEMINI_API_KEY|PS_GROQ_API_KEY|PS_CF_ACCOUNT_ID|PS_CF_API_TOKEN) [ -z "$v" ] || setkv "$APP/app.env" "$k" "$v";; esac
  done < "$WORK/secrets.env"
fi
printf 'PS_IMAGE_TAG=%s\nSHOP_NETWORK=%s\n' "$VER" "$NET" > "$APP/compose.env.tmp" && mv -f "$APP/compose.env.tmp" "$APP/compose.env"
cp "$WORK/docker-compose.yml" "$APP/docker-compose.yml"
chmod 600 "$APP/app.env" "$APP/compose.env"

# --- 起動して、箱の健康を待つ（最大 90 秒） ---
cd "$APP"
if ! docker compose -p poketsaifu --env-file compose.env up -d --remove-orphans >/dev/null 2>&1; then rollback; fail "起動できません"; fi
st=""
for i in $(seq 1 45); do
  st="$(docker inspect poketsaifu-app --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' 2>/dev/null || echo missing)"
  [ "$st" = healthy ] && break
  sleep 2
done
if [ "$st" != healthy ]; then rollback; fail "PoketSaifu が健康になりません（$st）"; fi
echo "app: healthy ($VER)"

# --- Caddy に 1 ファイル足して読み直す（書きかけを残さない＝tmp から mv） ---
cat > "$SITE.tmp" <<EOF
# PoketSaifu（/opt/poketsaifu）。CatsDaiko5-Beta の deploy/poketsaifu/remote-setup.sh が書く。お店とは別のホスト名。
$HOST {
	encode gzip
	reverse_proxy poketsaifu-upstream:8080
}
EOF
chmod 644 "$SITE.tmp"
mv -f "$SITE.tmp" "$SITE"
if ! docker exec "$CADDY" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
  rollback; fail "Caddy の読み直しに失敗したので、PoketSaifu の設定を元に戻しました"
fi
if ! docker exec "$CADDY" wget -q -T 5 -O /dev/null http://poketsaifu-upstream:8080/api/health; then
  rollback; fail "Caddy から PoketSaifu に届きません"
fi
echo "caddy: ok"

# --- 運営の人にする（指定したときだけ。失敗したら失敗として返す） ---
if [ -n "$ADMIN" ]; then
  docker exec poketsaifu-app node scripts/admin.ts grant "$ADMIN" >/dev/null 2>&1 || fail "運営の人にできませんでした（その利用者がいるか確かめてください）"
  echo "admin: granted"
fi

# --- 古い版の片づけ（PoketSaifu のイメージとソースだけ・新しい 3 つを残す） ---
ls -1 "$APP/releases" | sort | head -n -3 | while read -r old; do rm -rf "$APP/releases/$old"; done
docker images poketsaifu --format '{{.Tag}}' | sort | head -n -3 | while read -r t; do
  [ "$t" = "$VER" ] || [ "$t" = "$PREV_TAG" ] || docker rmi "poketsaifu:$t" >/dev/null 2>&1 || true
done
echo "done"
