"""WAF 突破だけをする小さなサービス（ブラウザ入りの別コンテナ）。お店の本体から、内部ネットワークでだけ呼ぶ。
POST /waf  body {"proxy": "<任意>"}  →  {"ok": true, "cookies": {...}} / {"ok": false, "reason": "..."}
外には出さない（docker の内部ネットワークだけ）。合言葉（WAF_SERVICE_SECRET）があれば、それも確かめる。"""
from __future__ import annotations

import hmac
import os

from flask import Flask, jsonify, request

BASE_PORTAL = "https://www.paypay.ne.jp"
CLIENT_ID = "pay2-mobile-app-client"
UA = ("Mozilla/5.0 (Linux; Android 16; Pixel 6a Build/CP1A.260305.018; wv) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Version/4.0 Chrome/147.0.7727.138 Mobile Safari/537.36 jp.pay2.app.android/5.50.0")
SECRET = os.environ.get("WAF_SERVICE_SECRET", "")
app = Flask(__name__)


def _pw_proxy(proxy: str | None):
    if not proxy:
        return None
    from urllib.parse import urlsplit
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
    from playwright.sync_api import sync_playwright
    cookies: dict = {}
    pw_proxy = _pw_proxy(proxy)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(user_agent=UA, **({"proxy": pw_proxy} if pw_proxy else {}))
            page = ctx.new_page()
            page.goto(f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}", wait_until="networkidle", timeout=45000)
            page.wait_for_timeout(3000)
            for c in ctx.cookies():
                cookies[c["name"]] = c["value"]
        finally:
            browser.close()
    return cookies


@app.get("/health")
def health():
    return "ok"


@app.post("/waf")
def waf():
    if SECRET and not hmac.compare_digest(request.headers.get("X-Waf-Secret", ""), SECRET):
        return jsonify(ok=False, reason="forbidden"), 403
    proxy = (request.get_json(silent=True) or {}).get("proxy") if request.is_json else None
    try:
        cookies = _get_waf(proxy if isinstance(proxy, str) and proxy.strip() else None)
    except Exception as exc:  # noqa: BLE001
        return jsonify(ok=False, reason=f"browser:{type(exc).__name__}"), 200
    if not cookies.get("aws-waf-token"):
        return jsonify(ok=False, reason="waf_blocked", cookies={}), 200
    cookies["OA2_last_method"] = "mobile"
    cookies["Lang"] = "ja"
    return jsonify(ok=True, cookies=cookies), 200
