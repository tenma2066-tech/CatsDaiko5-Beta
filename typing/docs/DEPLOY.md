# VPS への公開手順

ゲーム本体は `index.html` 1ファイルです。ビルド不要・バックエンド不要で、静的ファイルとして置くだけで動きます。

## 1. 最小構成（ソロプレイ・CPU対戦のみ）

```bash
sudo mkdir -p /var/www/keypon
sudo cp index.html /var/www/keypon/
```

HTTPS で配信してください（Let's Encrypt 等）。`crypto.subtle`（先生PINのハッシュ）や永続ストレージ要求は安全なコンテキスト（HTTPS）が前提です。

## 2. オンライン対戦を使う場合（推奨構成）

オンライン対戦は PeerJS 1.5.4（WebRTC）を、**オンライン画面を開いたときだけ** 読み込みます。読み込み順は次のとおりです。

1. 同一オリジンの `./vendor/peerjs.min.js`（推奨）
2. 見つからなければ固定バージョンの CDN `https://unpkg.com/peerjs@1.5.4/dist/peerjs.min.js`

外部CDNへの依存をなくすため、**同一オリジンに置くことを推奨**します。

```bash
sudo mkdir -p /var/www/keypon/vendor
curl -fsSLo /var/www/keypon/vendor/peerjs.min.js https://unpkg.com/peerjs@1.5.4/dist/peerjs.min.js
# 改ざん検知用に SRI 値を計算し、記録しておく
openssl dgst -sha384 -binary /var/www/keypon/vendor/peerjs.min.js | openssl base64 -A
```

CDN を使い続ける場合は、上の値を `src/js/50-net.js` の `NET_CONFIG.peerjsSri` に `sha384-…` として設定し、`node tools/build.js` で再ビルドしてください（この開発環境はネットワークに出られなかったため、SRI値は未設定です）。

### 外部依存（オンライン対戦時のみ）

| 依存先 | 用途 | 使えないとき |
|---|---|---|
| `0.peerjs.com`（PeerJS 公開シグナリングサーバー） | 接続相手の発見・仲介 | 「サーバーに つながらなかった」と案内し、ソロ/CPUは利用可 |
| `stun.l.google.com:19302`（STUN） | NAT越しの直接接続 | 学校のネットワーク等で直接接続できない場合あり → TURNの追加を推奨 |
| TURN（未設定） | 直接つながらない環境での中継 | 必要なら `NET_CONFIG.ice` に追加 |

自前の PeerServer（`npm i peer` → `peerjs --port 9000`）を使う場合は、`NET_CONFIG.server` を変更し、CSPの `connect-src` も合わせて変更して再ビルドしてください。IPアドレスの露出を減らしたい場合は、TURN を設定して `relayOnly: true` にします。

## 3. 推奨 HTTP セキュリティヘッダー

HTML内の `<meta>` CSP に加え、`<meta>` では設定できないヘッダーをサーバー側で付けてください。

### nginx

```nginx
server {
  listen 443 ssl http2;
  server_name typing.example.jp;
  root /var/www/keypon;
  index index.html;

  # ※ CSP は index.html 内の meta と同じ内容（インラインスクリプトのハッシュを含む）にすること。
  #   再ビルドするとハッシュが変わるため、ヘッダーで重ねる場合は build 出力から値をコピーする。
  add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
  add_header X-Content-Type-Options "nosniff" always;
  add_header X-Frame-Options "DENY" always;
  add_header Referrer-Policy "no-referrer" always;
  add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()" always;
  add_header Cross-Origin-Opener-Policy "same-origin" always;
  add_header Cross-Origin-Resource-Policy "same-origin" always;
  add_header Content-Security-Policy "frame-ancestors 'none'" always;   # meta では効かない項目

  location = /index.html { add_header Cache-Control "no-cache" always; }
  location /vendor/ { add_header Cache-Control "public, max-age=31536000, immutable" always; }
  location / { try_files $uri $uri/ =404; }
}
```

nginx の `add_header` は `location` ブロックに同名指定があると上位の指定を引き継がないので、上記のように `always` 付きで必要な場所に書いてください。

### Apache（.htaccess）

```apache
Header always set Strict-Transport-Security "max-age=31536000; includeSubDomains"
Header always set X-Content-Type-Options "nosniff"
Header always set X-Frame-Options "DENY"
Header always set Referrer-Policy "no-referrer"
Header always set Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
Header always set Cross-Origin-Opener-Policy "same-origin"
Header always set Content-Security-Policy "frame-ancestors 'none'"
<Files "index.html">
  Header set Cache-Control "no-cache"
</Files>
```

## 4. 語彙やコードを変更したとき（開発者向け）

```bash
node tools/build.js          # src/ → index.html（CSPハッシュ再計算・禁止API検出・語彙検証）
node --test tests/*.test.js  # ユニットテスト
node tests/e2e-modes.js      # ブラウザテスト（Playwright + Chrome）
```

ゲーム本体の配布に必要なのは `index.html` だけです（オンライン用に `vendor/peerjs.min.js` を任意で追加）。
