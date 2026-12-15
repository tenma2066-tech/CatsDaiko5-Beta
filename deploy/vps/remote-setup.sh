#!/usr/bin/env bash
# サーバー上で root 権限で実行される（GitHub Actions から）。何度実行しても安全。
# 引数: $1 = SITE_HOST, $2 = 新しいソースを展開したディレクトリ, $3 = 管理者パスワードを書いたファイル（読んだら削除）,
#       $4 = ANTHROPIC_API_KEY を書いたファイル（任意・読んだら削除。空なら .env は変更しない）
#       $5 = TURNSTILE_SITE_KEY / TURNSTILE_SECRET_KEY を書いたファイル（任意・読んだら削除。空なら .env は変更しない）
#       $6 = ミニゲーム（ダイナマイト野球）の暗証番号を書いたファイル（任意・読んだら削除。空なら .env は変更しない）
#       $7 = タイピングを出すホスト名（任意。空なら typing.<SITE_HOST>）
#       $8 = Discord ボットの設定（DISCORD_SHOP_TOKEN / DISCORD_BOT_TOKEN / DISCORD_OWNER_IDS など）を書いたファイル（任意・読んだら削除）
set -euo pipefail
SITE_HOST="$1"
NEW_SRC="$2"
ADMIN_FILE="${3:-}"
APP_DIR=/opt/catsdaiko
ADMIN_PASSWORD=""
if [ -n "$ADMIN_FILE" ] && [ -f "$ADMIN_FILE" ]; then ADMIN_PASSWORD="$(cat "$ADMIN_FILE")"; shred -u "$ADMIN_FILE" 2>/dev/null || rm -f "$ADMIN_FILE"; fi

export DEBIAN_FRONTEND=noninteractive
# 1) Docker（未導入なら）
if ! command -v docker >/dev/null 2>&1; then
  apt-get update -y >/dev/null 2>&1 || true
  apt-get install -y curl ca-certificates openssl >/dev/null 2>&1 || true
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null 2>&1 || true
docker compose version >/dev/null 2>&1 || { apt-get install -y docker-compose-plugin >/dev/null 2>&1 || true; }

# 2) OS 側のファイアウォールで 22/80/443 を開ける（有効な場合のみ）
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "^Status: active"; then
  ufw allow 22/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
fi
if command -v iptables >/dev/null 2>&1; then
  for p in 22 80 443; do
    iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport "$p" -j ACCEPT 2>/dev/null || true
  done
fi

# 2.5) SSH の総当たり対策（fail2ban：同じ相手が5回まちがえたら、しばらく接続を断る）。入っていなければ入れる
if ! command -v fail2ban-client >/dev/null 2>&1; then
  apt-get -o DPkg::Lock::Timeout=120 install -y fail2ban python3-systemd >/dev/null 2>&1 || true
fi
if command -v fail2ban-client >/dev/null 2>&1; then
  mkdir -p /etc/fail2ban/jail.d
  [ -f /etc/fail2ban/jail.d/catsdaiko-sshd.local ] || printf '[sshd]\nenabled = true\nbackend = systemd\nmaxretry = 5\nfindtime = 10m\nbantime = 1h\n' > /etc/fail2ban/jail.d/catsdaiko-sshd.local
  systemctl enable --now fail2ban >/dev/null 2>&1 || true
  fail2ban-client reload >/dev/null 2>&1 || true
  echo "fail2ban: $(systemctl is-active fail2ban 2>/dev/null) / $(fail2ban-client status sshd 2>/dev/null | grep -E 'Total banned' | tr -s ' \t' ' ' | sed 's/^[ |`-]*//')"
fi

# 3) 配置
mkdir -p "$APP_DIR/data"
chmod 700 "$APP_DIR" "$APP_DIR/data"
rm -rf "$APP_DIR/src"
mv "$NEW_SRC" "$APP_DIR/src"
cp "$APP_DIR/src/deploy/vps/docker-compose.yml" "$APP_DIR/docker-compose.yml"
cp "$APP_DIR/src/deploy/vps/Caddyfile" "$APP_DIR/Caddyfile"
mkdir -p "$APP_DIR/caddy-sites"   # 別サイト（xbot など）の追加設定。お店の更新では中身を消さない
[ -e "$APP_DIR/caddy-sites/00-placeholder.caddy" ] || echo "# 追加のサイト設定（xbot など）を置く場所" > "$APP_DIR/caddy-sites/00-placeholder.caddy"

# 4) 秘密情報（初回だけ生成。以後は上書きしない＝保存済みPayPay情報を読めなくしないため）
cd "$APP_DIR"
touch .env && chmod 600 .env
# 手で書き足した最後の行に改行が無いと、下の追記がその行につながって両方とも壊れる → 必ず改行で終わるようにしておく
if [ -s .env ] && [ -n "$(tail -c1 .env)" ]; then echo >> .env; fi
grep -q '^SECRET_KEY=' .env || echo "SECRET_KEY=$(openssl rand -hex 32)" >> .env
grep -q '^PAYPAY_ENCRYPTION_KEY=' .env || echo "PAYPAY_ENCRYPTION_KEY=$(openssl rand 32 | base64 | tr '+/' '-_')" >> .env
sed -i '/^SITE_HOST=/d' .env
echo "SITE_HOST=$SITE_HOST" >> .env
# Q&AチャットのAI回答キー。第4引数にキーを書いた一時ファイルのパスがあれば .env に反映する。
# 無い・空のときは何もしない＝手動で .env に書いた値を消さない。
ANTHROPIC_KEY_FILE="${4:-}"
if [ -n "$ANTHROPIC_KEY_FILE" ] && [ -s "$ANTHROPIC_KEY_FILE" ]; then
  sed -i '/^ANTHROPIC_API_KEY=/d' .env
  printf 'ANTHROPIC_API_KEY=%s\n' "$(cat "$ANTHROPIC_KEY_FILE")" >> .env
  shred -u "$ANTHROPIC_KEY_FILE" 2>/dev/null || rm -f "$ANTHROPIC_KEY_FILE"
fi
# 購入時の人間確認（Cloudflare Turnstile）の鍵。第5引数のファイル（KEY=値 が2行）があれば .env に反映する。
# 無い・空のときは何もしない＝手動で .env に書いた値を消さない。
TURNSTILE_FILE="${5:-}"
if [ -n "$TURNSTILE_FILE" ] && [ -s "$TURNSTILE_FILE" ]; then
  # 先に形を確かめる（確かめる前に古い鍵を消すと、貼り付けの空白や改行コード1つで、人間確認が黙って無効になる）
  TS_LINES="$(tr -d '\r ' < "$TURNSTILE_FILE" | grep -E '^TURNSTILE_(SITE|SECRET)_KEY=[A-Za-z0-9_.-]+$' || true)"
  if [ "$(printf '%s\n' "$TS_LINES" | grep -c 'KEY=' || true)" = "2" ]; then
    sed -i '/^TURNSTILE_SITE_KEY=/d; /^TURNSTILE_SECRET_KEY=/d' .env
    printf '%s\n' "$TS_LINES" >> .env
  else
    echo "::warning::Turnstile の鍵の形が正しくないため、.env は変更しませんでした（これまでの設定のまま動きます）。"
  fi
  shred -u "$TURNSTILE_FILE" 2>/dev/null || rm -f "$TURNSTILE_FILE"
fi
# Discord ボットの設定。第8引数のファイル（KEY=値）があれば .env に反映する。
#   DISCORD_SHOP_TOKEN … 注文を Discord で受けるボット（お店の本体の中で動く）。DISCORD_SHOP_GUILD_ID / DISCORD_STAFF_CHANNEL_ID は任意
#   DISCORD_BOT_TOKEN  … PayPay ログイン用ボット（別コンテナ。下の「ボットの起動」）。DISCORD_GUILD_ID は任意
#   DISCORD_OWNER_IDS  … 管理者の Discord ユーザーID（どちらのボットにも必要）
# 形が正しいキーだけを、そのキーの分だけ置き換える（無いキーは、手で書いた .env の値のまま）。
DISCORD_FILE="${8:-}"
if [ -n "$DISCORD_FILE" ] && [ -s "$DISCORD_FILE" ]; then
  DC_LINES="$(tr -d '\r ' < "$DISCORD_FILE" | grep -E '^DISCORD_((BOT|SHOP)_TOKEN=[A-Za-z0-9._-]{20,200}|OWNER_IDS=[0-9,]{15,300}|(SHOP_)?GUILD_ID=[0-9]{15,22}|STAFF_CHANNEL_ID=[0-9]{15,22})$' || true)"
  if printf '%s\n' "$DC_LINES" | grep -q '^DISCORD_OWNER_IDS=' && printf '%s\n' "$DC_LINES" | grep -Eq '^DISCORD_(BOT|SHOP)_TOKEN='; then
    for DC_KEY in $(printf '%s\n' "$DC_LINES" | cut -d= -f1); do sed -i "/^${DC_KEY}=/d" .env; done
    printf '%s\n' "$DC_LINES" >> .env
  elif [ -n "$DC_LINES" ]; then
    echo "::warning::Discord ボットの設定の形が正しくない（または管理者IDが無い）ため、.env は変更しませんでした。"
  fi
  # 自宅Macの見張り（mac_watch.py）。MAC_WATCH_BOT_TOKEN は REST で DM を送るだけ（ここでボットは起動しない）。
  MAC_LINES="$(tr -d '\r ' < "$DISCORD_FILE" | grep -E '^MAC_(LINK_TOKEN=[A-Za-z0-9_-]{32,128}|WATCH_BOT_TOKEN=[A-Za-z0-9._-]{20,200}|WATCH_OWNER_IDS=[0-9,]{15,300})$' || true)"
  if [ -n "$MAC_LINES" ]; then
    for MK in $(printf '%s\n' "$MAC_LINES" | cut -d= -f1); do sed -i "/^${MK}=/d" .env; done
    printf '%s\n' "$MAC_LINES" >> .env
  fi
  shred -u "$DISCORD_FILE" 2>/dev/null || rm -f "$DISCORD_FILE"
fi
# ミニゲームの暗証番号（数字4〜12桁）。第6引数のファイルがあれば .env の DYA_PIN に反映する。
DYA_PIN_FILE="${6:-}"
if [ -n "$DYA_PIN_FILE" ] && [ -s "$DYA_PIN_FILE" ]; then
  DYA_PIN_VAL="$(tr -d '\r\n ' < "$DYA_PIN_FILE")"
  if printf '%s' "$DYA_PIN_VAL" | grep -Eq '^[0-9]{4,12}$'; then
    sed -i '/^DYA_PIN=/d' .env
    printf 'DYA_PIN=%s\n' "$DYA_PIN_VAL" >> .env
  else
    echo "::warning::DYA_PIN は数字4〜12桁にしてください。.env は変更しませんでした。"
  fi
  shred -u "$DYA_PIN_FILE" 2>/dev/null || rm -f "$DYA_PIN_FILE"
fi
OLD_PW_SUM="$(sha256sum admin_password 2>/dev/null | cut -d' ' -f1 || true)"
if [ -n "$ADMIN_PASSWORD" ]; then
  (umask 077; printf '%s' "$ADMIN_PASSWORD" > admin_password)
fi
[ -f admin_password ] || (umask 077; : > admin_password)
chmod 600 admin_password
# 管理者パスワードは、アプリが起動のときに読む。変わったのにコンテナが作り直されないと、古いパスワードのまま動き続ける（下の 7 で作り直す）
PW_CHANGED=0
if [ "$OLD_PW_SUM" != "$(sha256sum admin_password | cut -d' ' -f1)" ]; then PW_CHANGED=1; fi

# 4.5) バックアップ（毎日自動＋入れ替えの前）。注文・台帳・設定・暗号鍵を /opt/catsdaiko/backups に残す（root だけが読める）
cat > "$APP_DIR/backup.sh" <<'SH'
#!/bin/sh
# 使い方: backup.sh [daily|predeploy]   daily は14個、predeploy は10個まで残す
set -eu
D=/opt/catsdaiko; B=$D/backups; KIND=${1:-daily}
umask 077; mkdir -p "$B"; chmod 700 "$B"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/data"
cp -a "$D/data/." "$T/data/" 2>/dev/null || true
# ミニゲームの戦績（osero の stats.json）も残す
[ -d "$D/osero-data" ] && cp -a "$D/osero-data" "$T/" 2>/dev/null || true
# ミニゲーム（彩狩）のアカウントと戦績も残す
[ -d "$D/hunt-data" ] && cp -a "$D/hunt-data" "$T/" 2>/dev/null || true
# タイピングゲームのアカウント・記録・スコアも残す
[ -d "$D/typing-data" ] && cp -a "$D/typing-data" "$T/" 2>/dev/null || true
# 台帳（SQLite）は使用中でも壊れない写し方で取り直す
for f in $(find "$D/data" -name '*.sqlite3' 2>/dev/null); do
  rel=${f#"$D/data/"}
  python3 -c 'import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()' "$f" "$T/data/$rel" 2>/dev/null || true
done
for f in .env admin_password; do [ -f "$D/$f" ] && cp -a "$D/$f" "$T/"; done
OUT="$B/$(date +%Y%m%d-%H%M%S)-$KIND.tar.gz"
tar czf "$OUT" -C "$T" . && chmod 600 "$OUT"
KEEP=14; [ "$KIND" = predeploy ] && KEEP=10
ls -1t "$B"/*-"$KIND".tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
# 管理画面の「サーバーの点検」に、最後に保存した時刻を出す（アプリからは /data/last_backup として見える）
date +%s > "$D/data/last_backup" 2>/dev/null || true
echo "backup: $OUT"
SH
chmod 700 "$APP_DIR/backup.sh"
cat > /etc/systemd/system/catsdaiko-backup.service <<'UNIT'
[Unit]
Description=にゃんこ代行のバックアップ（注文・台帳・設定）
[Service]
Type=oneshot
ExecStart=/opt/catsdaiko/backup.sh daily
UNIT
cat > /etc/systemd/system/catsdaiko-backup.timer <<'UNIT'
[Unit]
Description=にゃんこ代行のバックアップを毎日行う
[Timer]
OnCalendar=*-*-* 04:20:00
Persistent=true
RandomizedDelaySec=600
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now catsdaiko-backup.timer >/dev/null 2>&1 || true
[ -d "$APP_DIR/data" ] && "$APP_DIR/backup.sh" predeploy || true

# 4.7) Tor（LINEログインのIPローテーション用）。
#      ビルド中のコンテナからは Debian のミラー(deb.debian.org)へ繋がらず apt が失敗するため、
#      apt が通るホスト(Ubuntu)側に入れる。app コンテナからは host.docker.internal 経由で使う。
if ! command -v tor >/dev/null 2>&1; then
  apt-get update -y >/dev/null 2>&1 || true
  apt-get -o DPkg::Lock::Timeout=120 install -y tor >/dev/null 2>&1 || true
fi
if command -v tor >/dev/null 2>&1; then
  # SOCKS は localhost と docker のホストゲートウェイ（app コンテナが host.docker.internal で
  # 解決する先。この環境では docker0=192.168.0.1）だけで待ち受け、公開インターフェースには出さない。
  # ゲートウェイIPは環境ごとに違うので自動検出する。検出できないときだけ 0.0.0.0 に退避
  # （特定IPが無くて tor が起動失敗し、回線の回転が黙って消えるのを避けるため）。
  # さらに SocksPolicy で private レンジのみ許可（二重の防御）。IsolateSOCKSAuth により、
  # SOCKS の user:pass が違うと別の出口回線(別IP)になる（tsum_login.fresh_socks_identity が利用）。
  DOCKER_GW="$(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}' | cut -d/ -f1)"
  if [ -n "$DOCKER_GW" ]; then
    SOCKS_LINES=$(printf '%s\n' \
      'SocksPort 127.0.0.1:9050 IsolateSOCKSAuth KeepAliveIsolateSOCKSAuth' \
      "SocksPort ${DOCKER_GW}:9050 IsolateSOCKSAuth KeepAliveIsolateSOCKSAuth")
  else
    SOCKS_LINES='SocksPort 0.0.0.0:9050 IsolateSOCKSAuth KeepAliveIsolateSOCKSAuth'
  fi
  NEW_TORRC=$(printf '%s\n%s\n%s\n' \
    '# managed by catsdaiko (LINEログインのIPローテーション)。編集しても次のデプロイで上書きされる。' \
    "$SOCKS_LINES" \
    "$(printf '%s\n' \
      'SocksPolicy accept 127.0.0.0/8' \
      'SocksPolicy accept 10.0.0.0/8' \
      'SocksPolicy accept 172.16.0.0/12' \
      'SocksPolicy accept 192.168.0.0/16' \
      'SocksPolicy reject *')")
  TOR_CHANGED=0
  if [ "$(cat /etc/tor/catsdaiko.conf 2>/dev/null || true)" != "$NEW_TORRC" ]; then
    printf '%s\n' "$NEW_TORRC" > /etc/tor/catsdaiko.conf
    TOR_CHANGED=1
  fi
  grep -qxF '%include /etc/tor/catsdaiko.conf' /etc/tor/torrc 2>/dev/null \
    || { echo '%include /etc/tor/catsdaiko.conf' >> /etc/tor/torrc; TOR_CHANGED=1; }
  # tor は docker の後に起動させる（systemd のテンプレ単位 tor@default と、まとめ単位 tor の両方に効かせる）
  for unit in tor@default tor; do
    mkdir -p "/etc/systemd/system/${unit}.service.d"
    DROPIN=$(printf '%s\n' '[Unit]' 'After=docker.service' 'Wants=docker.service' '[Service]' 'Restart=on-failure' 'RestartSec=5')
    if [ "$(cat "/etc/systemd/system/${unit}.service.d/catsdaiko.conf" 2>/dev/null || true)" != "$DROPIN" ]; then
      printf '%s\n' "$DROPIN" > "/etc/systemd/system/${unit}.service.d/catsdaiko.conf"
      TOR_CHANGED=1
    fi
  done
  systemctl daemon-reload >/dev/null 2>&1 || true
  systemctl enable tor@default >/dev/null 2>&1 || systemctl enable tor >/dev/null 2>&1 || true
  # 設定を反映させる（tor@default を優先。無ければ tor）。確実に効かせるため restart する。
  systemctl restart tor@default >/dev/null 2>&1 || systemctl restart tor >/dev/null 2>&1 || true
  sleep 2
  TOR_ACT="$(systemctl is-active tor@default 2>/dev/null || true)"
  [ "$TOR_ACT" = active ] || TOR_ACT="$(systemctl is-active tor 2>/dev/null || echo inactive)"
  echo "tor: ${TOR_ACT}  listen=[$(ss -ltn 2>/dev/null | grep ':9050' | awk '{print $4}' | tr '\n' ' ')]"
else
  echo "::warning::tor をホストに入れられませんでした。TSUM_SOCKS_URL は無効になり、LINEログインは直接接続のまま動きます。"
fi

# 4.8) （撤去）PayPay の追加IP用の中継とネットワーク設定。以前のデプロイで入れたものを外して、元の状態に戻す。
#      ネットワークは主の経路（enp3s0）だけに戻す。2枚目のカードは設定を外して止める（XServer 側の割り当てはそのまま）。
if [ -f /etc/systemd/system/catsdaiko-paypay-egress.service ]; then
  systemctl disable --now catsdaiko-paypay-egress >/dev/null 2>&1 || true
  rm -f /etc/systemd/system/catsdaiko-paypay-egress.service
  systemctl daemon-reload >/dev/null 2>&1 || true
fi
rm -f /usr/local/lib/catsdaiko/paypay_egress_proxy.py
if [ -f /etc/systemd/network/60-catsdaiko-sub.network ]; then
  SUB_IF=$( { ip -4 -o addr show 2>/dev/null || true; } | awk '$4 ~ /^192\.168\.200\./ {print $2; exit}')
  rm -f /etc/systemd/network/60-catsdaiko-sub.network
  networkctl reload >/dev/null 2>&1 || true
  for _ in 1 2 3 4; do ip rule del from 192.168.200.0/24 table 200 >/dev/null 2>&1 || break; done
  ip route flush table 200 >/dev/null 2>&1 || true
  if [ -n "$SUB_IF" ]; then
    ip addr flush dev "$SUB_IF" >/dev/null 2>&1 || true
    ip link set "$SUB_IF" down >/dev/null 2>&1 || true
  fi
  echo "PayPay 追加IP用のネットワーク設定を外しました（${SUB_IF:-?}）"
fi
# 診断：docker のネットワークの範囲（追加IP用の 192.168.200.0/24 と重なっていたか）と、経路のルール
{ docker network ls -q 2>/dev/null || true; } | while read -r NID; do
  echo "  docker-net: $(docker network inspect "$NID" --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null || true)"
done
{ ip rule show 2>/dev/null || true; } | { grep -v -E 'lookup (local|main|default)$' || true; } | sed 's/^/  rule: /'

# 4.9) ミニゲーム。ソースがそろったものだけ起動する（COMPOSE_PROFILES に足す）。
#      dya は暗証番号（.env の DYA_PIN）も必要。osero は外部通信なしのため暗証番号なしで公開してよい。
sed -i '/^COMPOSE_PROFILES=/d; /^DYA_ENABLED=/d; /^OSERO_ENABLED=/d; /^HUNT_ENABLED=/d' .env
PROFILES=""
# --- ダイナマイト野球（dya）---
if [ -f "$APP_DIR/src/dya/proxy.js" ] && [ -f "$APP_DIR/src/dya/Dockerfile" ] && grep -Eq '^DYA_PIN=[0-9]{4,12}$' .env; then
  PROFILES="${PROFILES:+$PROFILES,}dya"
  echo "DYA_ENABLED=1" >> .env
  echo "dya: enabled (/dya/)"
else
  echo "DYA_ENABLED=0" >> .env
  docker compose --profile dya rm -sf dya >/dev/null 2>&1 || true
  if [ -f "$APP_DIR/src/dya/proxy.js" ]; then
    echo "::warning::ミニゲーム（dya）のソースはありますが、暗証番号（シークレット DYA_PIN）が未設定のため動かしません。"
  else
    echo "dya: disabled (no source)"
  fi
fi
# --- UltraOSERO（osero）---
if [ -f "$APP_DIR/src/osero/server.js" ] && [ -f "$APP_DIR/src/osero/Dockerfile" ]; then
  PROFILES="${PROFILES:+$PROFILES,}osero"
  echo "OSERO_ENABLED=1" >> .env
  echo "osero: enabled (/osero/)"
else
  echo "OSERO_ENABLED=0" >> .env
  docker compose --profile osero rm -sf osero >/dev/null 2>&1 || true
  echo "osero: disabled (no source)"
fi
# --- 彩狩（hunt）---
if [ -f "$APP_DIR/src/hunt/server.js" ] && [ -f "$APP_DIR/src/hunt/Dockerfile" ]; then
  PROFILES="${PROFILES:+$PROFILES,}hunt"
  echo "HUNT_ENABLED=1" >> .env
  echo "hunt: enabled (/hunt/)"
else
  docker compose --profile hunt rm -sf hunt >/dev/null 2>&1 || true
  echo "HUNT_ENABLED=0" >> .env
  echo "hunt: disabled (no source)"
fi
# --- チンチロのオンライン対戦（chinchiro）---
if [ -f "$APP_DIR/src/chinchiro/server.js" ] && [ -f "$APP_DIR/src/chinchiro/Dockerfile" ]; then
  PROFILES="${PROFILES:+$PROFILES,}chinchiro"
  echo "chinchiro: online enabled (/chinchiro/ws)"
else
  docker compose --profile chinchiro rm -sf chinchiro >/dev/null 2>&1 || true
  echo "chinchiro: online disabled (no source)"
fi
# --- タイピングゲームのサーバー（typing-api。画面は下の 4.97 で Caddy が配る）---
if [ -f "$APP_DIR/src/typinggame/server/server.js" ] && [ -f "$APP_DIR/src/typinggame/server/Dockerfile" ]; then
  PROFILES="${PROFILES:+$PROFILES,}typing"
  echo "typing-api: enabled (/api/* /ws on the typing host)"
else
  docker compose --profile typing rm -sf typing-api >/dev/null 2>&1 || true
  echo "typing-api: disabled (no source)"
fi
[ -n "$PROFILES" ] && echo "COMPOSE_PROFILES=$PROFILES" >> .env

# 4.93)（撤去）WAF 突破用のブラウザサービス（waf）は廃止。VPS のビルド環境が pypi に繋がらず
#       ブラウザを箱に入れられなかったため。モバイルのトークンは Mac で作って取り込む方式に切替。
#       古い設定が残っていれば掃除する（残っていたコンテナは下の up -d --remove-orphans で片付く）。
sed -i '/^WAF_SERVICE_URL=/d; /^WAF_SERVICE_SECRET=/d' .env
docker compose --profile waf rm -sf waf >/dev/null 2>&1 || true

# 4.95) ミニゲームが書き込む場所。コンテナは node ユーザ（uid 1000）で動くので、持ち主を合わせておく
#       （root のままだと書き込めず、戦績や採取ファイルが保存されない）
mkdir -p "$APP_DIR/osero-data" "$APP_DIR/dya-data" "$APP_DIR/hunt-data" "$APP_DIR/typing-data"
chown 1000:1000 "$APP_DIR/osero-data" "$APP_DIR/dya-data" "$APP_DIR/hunt-data" "$APP_DIR/typing-data" 2>/dev/null || true
chmod 700 "$APP_DIR/hunt-data" "$APP_DIR/typing-data" 2>/dev/null || true

# 4.97) タイピングゲーム（このリポジトリの typinggame/）。
#       お店とは別のホスト名（既定 typing.<IP>.sslip.io）で、画面（typinggame/web/ の中身）は Caddy が静的ファイルとして直接配る。
#       同じホスト名の /api/* と /ws だけ typing-api コンテナ（typinggame/server/）へ回す。
#       オリジンが別なので、お店の Cookie・localStorage とは共有しない。
TYPING_HOST="${7:-}"
# Secret に https:// ・末尾の / ・大文字・空白・ポートが付いていても、ホスト名だけにそろえる
TYPING_HOST="$(printf '%s' "$TYPING_HOST" | tr -d '[:space:]' | tr 'A-Z' 'a-z' | sed -E 's#^[a-z]+://##; s#[/?\#].*$##; s#:[0-9]+$##; s#\.$##')"
if ! printf '%s' "$TYPING_HOST" | grep -Eq '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$'; then
  [ -z "$TYPING_HOST" ] || echo "::warning::タイピングのホスト名（TYPING_DOMAIN）が正しくないので、既定の typing.$SITE_HOST で配ります"
  TYPING_HOST="typing.$SITE_HOST"
fi
# typing-api はこのホスト名でパスキーの RP ID と Origin を確かめる（compose が .env から読む）
sed -i '/^TYPING_HOST=/d' .env
echo "TYPING_HOST=$TYPING_HOST" >> .env
mkdir -p "$APP_DIR/typing-www"
TYPING_WEB="$APP_DIR/src/typinggame/web"
if [ -f "$TYPING_WEB/index.html" ]; then
  # Caddy はこのフォルダをマウントしているので、フォルダごと作り直さず中身だけ入れ替える（作り直すと古い方を見続ける）
  find "$APP_DIR/typing-www" -mindepth 1 -delete
  cp -R "$TYPING_WEB/." "$APP_DIR/typing-www/"
  # 公開フォルダに紛れ込んだ隠しファイル・説明書きは配らない
  find "$APP_DIR/typing-www" \( -name '.*' -o -name '*.md' -o -name test \) -prune -exec rm -rf {} + 2>/dev/null || true
  # オフライン用の Service Worker（sw.js）に、配るファイルの一覧と版（中身のハッシュ）を書き込む。
  # 版が変わると、端末は新しいファイルをまとめて取り直す（古い JS と新しい JS が混ざらない）。
  if [ -f "$APP_DIR/typing-www/sw.js" ]; then
    TYPING_FILES="$(cd "$APP_DIR/typing-www" && find . -type f ! -name sw.js ! -path './adhd/*' ! -path './bench/*' \( -name '*.js' -o -name '*.mjs' -o -name '*.css' -o -name '*.html' -o -name '*.svg' -o -name '*.png' -o -name '*.webmanifest' -o -name '*.json' -o -name '*.woff2' \) | sed 's#^\./##' | LC_ALL=C sort | awk 'BEGIN { printf "[\"./\"" } { printf ",\"%s\"", $0 } END { printf "]" }')"
    TYPING_VER="$(cd "$APP_DIR/typing-www" && find . -type f ! -name sw.js | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -c1-12)"
    sed -i "s#/\*FILES\*/.*/\*END\*/#/*FILES*/$TYPING_FILES/*END*/#; s#^const VERSION = '[^']*';#const VERSION = '$TYPING_VER';#" "$APP_DIR/typing-www/sw.js"
    echo "typing: sw.js version $TYPING_VER"
  fi
  chmod -R a+rX "$APP_DIR/typing-www"
  TYPING_API_ROUTE=""
  if printf '%s' "$PROFILES" | tr ',' '\n' | grep -qx typing; then
    TYPING_API_ROUTE="	# サーバー（typing-api）。reverse_proxy は WebSocket（/ws）もそのまま通す
	@typingapi path /api/* /ws
	handle @typingapi {
		reverse_proxy typing-api:8080
	}"
  fi
  cat > "$APP_DIR/caddy-sites/typing.caddy" <<CADDY
# remote-setup.sh が毎回書き直す（手で直しても次のデプロイで戻る）
$TYPING_HOST {
	encode gzip
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "no-referrer"
		Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
		Cross-Origin-Opener-Policy "same-origin"
		Cross-Origin-Resource-Policy "same-origin"
		-Server
	}
	# ゲームとは別の単独ページ（typinggame/web/adhd・bench）。中に書いたスクリプトと Google Fonts を使うので CSP を分ける
	@tools path /adhd /adhd/* /bench /bench/*
	@game not path /adhd /adhd/* /bench /bench/*
	header @game Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' wss://$TYPING_HOST; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
	header @tools {
		Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self' blob: data:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
		Cache-Control "no-cache"
	}
	# ベンチマークは SharedArrayBuffer（マルチスレッド計測）のためにクロスオリジン分離する
	@bench path /bench /bench/*
	header @bench Cross-Origin-Embedder-Policy "credentialless"
$TYPING_API_ROUTE
	handle {
		root * /srv/typing
		@page path / /index.html
		header @page Cache-Control "no-cache"
		@code {
			path *.js *.mjs *.css
			not path /sw.js
		}
		header @code Cache-Control "public, max-age=600"
		# Service Worker は毎回確かめる（新しい版にすぐ気づけるように）
		@sw path /sw.js
		header @sw Cache-Control "no-cache"
		@manifest path *.webmanifest
		header @manifest Content-Type "application/manifest+json"
		@media path *.png *.jpg *.jpeg *.webp *.gif *.svg *.ico *.woff2 *.woff *.mp3 *.ogg *.wav
		header @media Cache-Control "public, max-age=86400"
		file_server
	}
}
CADDY
  echo "typing: enabled (https://$TYPING_HOST/)"
else
  rm -f "$APP_DIR/caddy-sites/typing.caddy"
  find "$APP_DIR/typing-www" -mindepth 1 -delete
  echo "typing: disabled (no source)"
fi

# 5) 先にビルド（今のサイトは動いたまま）
docker compose build

# 5.5) 入れ替える前に、新しい版がアプリとして読み込めて、ページを返せるかを確かめる。
#      読み込めない版に入れ替えると、直した版がもう一度届くまでサイトが落ちたままになる。
#      確かめるのは使い捨てのコンテナで、データの置き場所は中の一時フォルダーに向ける（本物の注文・台帳には触れない）。
SMOKE='import app
c = app.app.test_client()
assert c.get("/health").status_code == 200
assert c.get("/").status_code == 200
print("smoke ok")'
if ! docker compose run --rm --no-deps -T \
     -e PAYPAY_DATA_DIR=/tmp/smoke -e PAYPAY_LEDGER_PATH=/tmp/smoke/l.sqlite3 -e PUNI_DATA_DIR=/tmp/smoke/puni -e TSUM_DATA_DIR=/tmp/smoke/tsum \
     app sh -c 'mkdir -p /tmp/smoke/puni /tmp/smoke/tsum && exec python3 -c "$0"' "$SMOKE" > /tmp/catsdaiko-smoke.log 2>&1; then
  echo "::error::新しい版が起動できませんでした。入れ替えを中止しました（サイトは今の版のまま動いています）。"
  tail -25 /tmp/catsdaiko-smoke.log | cut -c1-300 || true
  exit 4
fi
echo "smoke test: OK"

# 6) 実行中・決済確認中の処理がなくなるまで待つ（最大12分）。新しい実行の開始は一時的に待たせる。
APP_PY='import json,sys,urllib.request as u
t=open("/run/admin/admin_password").read()
def get(p): return json.load(u.urlopen("http://127.0.0.1:8080"+p,timeout=5))
mode=sys.argv[1]
if mode=="drain":
    import urllib.parse as q
    u.urlopen(u.Request("http://127.0.0.1:8080/api/drain",data=q.urlencode({"token":t,"off":sys.argv[2]} if sys.argv[2] else {"token":t}).encode()),timeout=5)
else:
    d=get("/api/state"); print(int(d.get("running_jobs",0))+int(d.get("queued_jobs",0))+int(d.get("paying_orders",0)))'
if docker compose ps --status running --services 2>/dev/null | grep -qx app; then
  docker compose exec -T app python3 -c "$APP_PY" drain "" >/dev/null 2>&1 || true
  N=1
  ALLOW="${ALLOW_RUNNING:-0}"   # 止まったまま終わらない実行がある場合だけ、その件数を許して入れ替える（手動実行時のみ）
  for i in $(seq 1 48); do
    # 1回聞けなかっただけで「何も動いていない」と決めない（4つの受付がたまたま全部ふさがっていると、5秒で返事が来ない）。
    # 3回続けて聞けなければ、アプリ自体が応答していないとみなして入れ替える（壊れた版を直す入れ替えは止めない）。
    N=""
    for t in 1 2 3; do
      if N=$(docker compose exec -T app python3 -c "$APP_PY" state 2>/dev/null); then break; fi
      N=""; sleep 4
    done
    [ -n "$N" ] || { N=0; break; }
    [ "$N" -le "$ALLOW" ] 2>/dev/null && { N=0; break; }
    echo "busy ($N) - waiting... ($i/48)"; sleep 15
  done
  if [ "$N" != "0" ] && [ "${FORCE_DEPLOY:-}" != "1" ]; then
    # 処理中のまま入れ替えると、利用者の実行が途中で止まる。入れ替えずに中止して、受付を再開する。
    docker compose exec -T app python3 -c "$APP_PY" drain 1 >/dev/null 2>&1 || true
    echo "::error::12分待っても処理中（$N 件）のため、入れ替えを中止しました（利用者の実行を守るため）。あとでもう一度デプロイしてください。"
    exit 3
  fi
fi

# 7) 入れ替え
# ネットワークの設定（MTU）が変わった場合は、作り直しが必要（コンテナを一度止める。処理中がないことは上で確認済み）
CUR_MTU=$(docker network inspect catsdaiko_default --format '{{index .Options "com.docker.network.driver.mtu"}}' 2>/dev/null || true)
if [ -n "$(docker network ls -q -f name=^catsdaiko_default$)" ] && [ "$CUR_MTU" != "1400" ]; then
  echo "network MTU '$CUR_MTU' -> 1400 (recreate)"
  docker compose down --remove-orphans
fi
APP_BEFORE="$(docker compose ps -q app 2>/dev/null || true)"
docker compose up -d --remove-orphans
if [ "$PW_CHANGED" = "1" ] && [ -n "$APP_BEFORE" ] && [ "$APP_BEFORE" = "$(docker compose ps -q app 2>/dev/null || true)" ]; then
  # 管理者パスワードだけが変わった（プログラムは同じ）→ コンテナが作り直されていないので、読み直させるために作り直す
  echo "admin password changed -> recreate app"
  docker compose up -d --no-deps --force-recreate app
fi
# ボットの起動（PayPay ログイン用 Discord ボット）。お店の本体とは別に build・起動し、失敗してもお店のデプロイは止めない。
# 初回はブラウザ入りの大きなイメージ（約2GB）を取るので時間がかかる。
if [ -f "$APP_DIR/src/discord_bot/bot.py" ] && grep -q '^DISCORD_BOT_TOKEN=' .env && grep -q '^DISCORD_OWNER_IDS=' .env; then
  if docker compose --profile discordbot build discordbot && docker compose --profile discordbot up -d discordbot; then
    echo "discordbot: enabled"
  else
    echo "::warning::PayPay ログイン用の Discord ボットを起動できませんでした（お店の本体は動いています）。イメージの取得・ビルドに失敗した可能性があります。"
  fi
else
  docker compose --profile discordbot rm -sf discordbot >/dev/null 2>&1 || true
  echo "discordbot: disabled (DISCORD_BOT_TOKEN / DISCORD_OWNER_IDS が未設定)"
fi
# （撤去）WAF 突破用のブラウザサービス（waf）は廃止したので、ここでは何もしない。
# 残っていたコンテナは、上の docker compose up -d --remove-orphans が片付ける。
# Caddy はバインドマウントの Caddyfile を自動で読み直さない（compose up -d ではファイル変更だけでは作り直さない）。
# ルーティングを変えるデプロイ（/dya/ の追加など）が無反応にならないよう、毎回 reload で反映する。
# reload は無停止。失敗した場合だけ restart（こちらは数秒の瞬断）でフォールバック。
if [ -n "$(docker compose ps -q caddy 2>/dev/null || true)" ]; then
  if docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
    echo "caddy: reloaded Caddyfile"
  else
    docker compose restart caddy >/dev/null 2>&1 || true
    echo "caddy: restarted (reload unavailable)"
  fi
fi
# タイピングが別ホストで開けるか（初回は証明書の取得に少しかかる。届かなくてもデプロイは止めない）
if [ -f "$APP_DIR/caddy-sites/typing.caddy" ]; then
  TY=""
  for i in $(seq 1 12); do
    TY=$(curl -s -m 5 -o /dev/null -w '%{http_code}' --resolve "$TYPING_HOST:443:127.0.0.1" "https://$TYPING_HOST/" 2>/dev/null || true)
    [ "$TY" = "200" ] && break
    sleep 5
  done
  if [ "$TY" = "200" ]; then echo "typing: OK https://$TYPING_HOST/"; else echo "::warning::タイピング（https://$TYPING_HOST/）をサーバー内から確認できません（HTTP ${TY:-?}）。証明書の取得待ちか、DNS がこの VPS を向いていない可能性があります。"; fi
  # サーバー（typing-api）が Caddy の先で応えるか（初回はビルドと起動に少しかかる。届かなくてもデプロイは止めない）
  if grep -q '@typingapi' "$APP_DIR/caddy-sites/typing.caddy"; then
    TA=""
    for i in $(seq 1 12); do
      TA=$(curl -s -m 5 -o /dev/null -w '%{http_code}' --resolve "$TYPING_HOST:443:127.0.0.1" "https://$TYPING_HOST/api/health" 2>/dev/null || true)
      [ "$TA" = "200" ] && break
      sleep 5
    done
    if [ "$TA" = "200" ]; then echo "typing-api: OK"; else echo "::warning::タイピングのサーバー（/api/health）が応えません（HTTP ${TA:-?}）。docker compose logs typing-api を確認してください。"; fi
  fi
fi
# 新しいコンテナ（または変更なしで動き続けたコンテナ）で、実行の開始を再び受け付ける
for i in $(seq 1 30); do
  if docker compose exec -T app python3 -c "$APP_PY" drain 1 >/dev/null 2>&1; then break; fi
  sleep 2
done
# app コンテナからホストの Tor(SOCKS 9050)へ届くか確認し、届かなければ原因切り分け用の情報を出す
# （届かなくてもアプリは直接接続で動く＝サービスは止まらず、回線の回転だけ無効）
echo "--- tor 到達診断 ---"
echo "host docker0: $(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}')"
docker compose exec -T app python3 - <<'PY' 2>&1 | sed 's/^/app: /' || true
import socket, subprocess
try:
    gw = subprocess.run(["getent","hosts","host.docker.internal"],capture_output=True,text=True,timeout=5).stdout.strip()
    print("host.docker.internal ->", gw or "(未解決)")
except Exception as e:
    print("getent 失敗", type(e).__name__)
for host in ("host.docker.internal", "172.17.0.1"):
    try:
        socket.create_connection((host, 9050), timeout=4)
        print(host, "9050 OK")
    except Exception as e:
        print(host, "9050 FAIL", type(e).__name__)
PY
if docker compose exec -T app python3 -c "import socket; socket.create_connection(('host.docker.internal',9050),timeout=4)" >/dev/null 2>&1; then
  echo "tor reachable from app: OK"
else
  echo "::warning::app コンテナからホストの Tor(9050)へ届きません。LINEログインは直接接続のまま動きます（回線の回転は無効）。上の診断を参照。"
fi

docker image prune -f >/dev/null 2>&1 || true
docker compose ps
