"""WAF 突破だけをする小さなサービス（ブラウザ入りの別コンテナ）。お店の本体から、内部ネットワークでだけ呼ぶ。
標準ライブラリだけで動く＝pip 不要（ビルド時に pypi へ繋ぎにいかない。Playwright 公式イメージに入っている
python と Chromium だけを使う）。

  POST /waf  body {"proxy": "<任意>"}  →  {"ok": true, "cookies": {...}} / {"ok": false, "reason": "..."}
  GET  /health  →  {"ok": true}

外には出さない（docker の内部ネットワークだけ）。合言葉（WAF_SERVICE_SECRET）があれば、それも確かめる。"""
from __future__ import annotations

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

BASE_PORTAL = "https://www.paypay.ne.jp"
CLIENT_ID = "pay2-mobile-app-client"
UA = ("Mozilla/5.0 (Linux; Android 16; Pixel 6a Build/CP1A.260305.018; wv) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Version/4.0 Chrome/147.0.7727.138 Mobile Safari/537.36 jp.pay2.app.android/5.50.0")
SECRET = os.environ.get("WAF_SERVICE_SECRET", "")
NAV_TIMEOUT_MS = 45000


def _pw_proxy(proxy: str | None):
    if not proxy:
        return None
    u = urlsplit(proxy)
    if not u.hostname or not u.port:
        return None
    out = {"server": f"{u.scheme or 'http'}://{u.hostname}:{u.port}"}
    if u.username:
        out["username"] = u.username
    if u.password:
        out["password"] = u.password
    return out


def _get_waf(proxy: str | None) -> dict:
    """ヘッドレス Chromium でサインイン画面を開き、WAF の Cookie を集めて返す。"""
    from playwright.sync_api import sync_playwright
    cookies: dict = {}
    pw_proxy = _pw_proxy(proxy)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(user_agent=UA, **({"proxy": pw_proxy} if pw_proxy else {}))
            page = ctx.new_page()
            page.goto(f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}",
                      wait_until="networkidle", timeout=NAV_TIMEOUT_MS)
            page.wait_for_timeout(3000)
            for c in ctx.cookies():
                cookies[c["name"]] = c["value"]
        finally:
            browser.close()
    return cookies


def _solve(proxy) -> dict:
    """1リクエスト分の処理。例外は {ok:false} に包んで返す（サービスは落とさない）。"""
    try:
        cookies = _get_waf(proxy if isinstance(proxy, str) and proxy.strip() else None)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"browser:{type(exc).__name__}"}
    if not cookies.get("aws-waf-token"):
        return {"ok": False, "reason": "waf_blocked", "cookies": {}}
    cookies["OA2_last_method"] = "mobile"
    cookies["Lang"] = "ja"
    return {"ok": True, "cookies": cookies}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"ok": False, "reason": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/waf":
            self._send(404, {"ok": False, "reason": "not_found"})
            return
        if SECRET and not hmac.compare_digest(self.headers.get("X-Waf-Secret", ""), SECRET):
            self._send(403, {"ok": False, "reason": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if 0 < length <= 1_000_000 else b""
        try:
            data = json.loads(raw or b"{}")
        except Exception:  # noqa: BLE001
            data = {}
        proxy = data.get("proxy") if isinstance(data, dict) else None
        self._send(200, _solve(proxy))

    def log_message(self, *args) -> None:  # 余計なアクセスログは出さない（内部サービスなので静かに）
        pass


def main() -> None:
    port = int(os.environ.get("PORT", "8099"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
