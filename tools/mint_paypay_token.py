#!/usr/bin/env python3
"""Mac（自宅の回線）で PayPay モバイルのトークンを作り、画面に表示する道具。

VPS の IP は PayPay の保護（WAF）に弾かれやすい。Mac には本物のブラウザと自宅のIPがあるので、
ここでログインしてトークンだけ作り、TN SHOP の管理画面「決済」タブの『取り込み』に貼る。
これで VPS 側のブラウザや住宅用プロキシは要らなくなる（受け取りはお店が、取り込んだトークンでやる）。

使い方（Mac のターミナル）:
    pip3 install requests playwright
    python3 -m playwright install chromium
    python3 mint_paypay_token.py

電話番号・パスワード・SMSコードを順に入れると、最後に3つ表示する:
    Device-UUID / accessToken / refreshToken
それを管理画面の『取り込み』の3欄に貼って「このトークンを取り込んで接続を確認する」。

このファイルは TN SHOP の paypay_mobile_login.py と同じ手順を1ファイルにまとめたもの。
トークンは画面に出すだけで、どこにも送らない・保存しない（貼り付けはあなたの手で）。
PayPay の作りは変わることがあるので、途中で失敗したら最初からやり直す（お金は動かない）。
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import os
import re
import secrets
import sys
import time
import uuid

import requests

BASE_PORTAL = "https://www.paypay.ne.jp"
BASE_APP4 = "https://app4.paypay.ne.jp"
CLIENT_ID = "pay2-mobile-app-client"
HTTP_TIMEOUT = 30
WAF_TIMEOUT_MS = 45000

# アプリのバージョンは「現行の最低版」にする。PayPay は 2026-11-11 から Android 版 5.72.2 未満を
# 使用禁止にした。これより古い版（5.49.0 や 5.55.0 など）で par を叩くと、サーバーが
# 「ストアで更新しろ」= S1000「Need setting App Store Url」を返す。だから最低版以上にする。
# OSバージョンは Android の「公開版」（13 など。最低は Android 9）。API レベル（36 など）ではない。
APP_VERSION = "5.72.2"
OS_RELEASE = "13"
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ja-JP,ja;q=0.9",
    "Client-OS-Type": "ANDROID",
    "Client-OS-Version": f"{OS_RELEASE}.0.0",
    "Client-OS-Release-Version": OS_RELEASE,
    "Client-Type": "PAYPAYAPP",
    "Client-Version": APP_VERSION,
    "Client-Mode": "NORMAL",
    "Client-UUID": "15b77638-e9e9-4354-b43e-1c40fcf3bef0",
    "Device-Name": "Pixel 7",
    "Device-Hardware-Name": "panther",
    "Device-Manufacturer-Name": "Google",
    "Device-Brand-Name": "google",
    "Is-Emulator": "false",
    "Network-Status": "WIFI",
    "System-Locale": "ja",
    "Timezone": "Asia/Tokyo",
    "User-Agent": f"PaypayApp/{APP_VERSION} Android{OS_RELEASE}",
    "Accept-Charset": "UTF-8",
    "Accept-Encoding": "gzip",
}
BROWSER_UA = ("Mozilla/5.0 (Linux; Android 16; Pixel 6a Build/CP1A.260305.018; wv) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Version/4.0 Chrome/147.0.7727.138 Mobile Safari/537.36 jp.pay2.app.android/5.50.0")


class LoginError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _cookie_str(cookies: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items() if v)


def _update_cookies(cookies: dict, resp) -> None:
    for name, val in resp.cookies.items():
        if val:
            cookies[name] = val


def _deep_find(d, *keys):
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d:
            return d[k]
    for v in d.values():
        if isinstance(v, dict):
            r = _deep_find(v, *keys)
            if r is not None:
                return r
    return None


def _code_from_url(url: str):
    if not url or "code=" not in url:
        return None
    return url.split("code=", 1)[1].split("&", 1)[0] or None


def _otl_id_from_input(s: str) -> str:
    """SMSに届くのは数字コードではなく「ワンタイムリンク」。まるごと貼られても、id= の値を取り出す。
    例: https://www.paypay.ne.jp/portal/oauth2/l?id=AbCd1234...  → AbCd1234..."""
    s = (s or "").strip().strip("<>\"'　 ")
    if not s:
        return ""
    if "id=" in s:
        s = s.split("id=", 1)[1]
    s = s.split("&", 1)[0].split("#", 1)[0].strip()
    if "/" in s:                      # まるごとURLだが id= が無い形への保険（末尾を使う）
        s = s.rsplit("/", 1)[-1]
    return s if re.fullmatch(r"[A-Za-z0-9_\-]{4,}", s) else ""


def _headers(device_uuid: str) -> dict:
    h = dict(HEADERS)
    h["Device-UUID"] = device_uuid
    return h


def _pw_proxy(proxy: str | None):
    if not proxy:
        return None
    u = requests.utils.urlparse(proxy)
    if not u.hostname or not u.port:
        return None
    out = {"server": f"{u.scheme or 'http'}://{u.hostname}:{u.port}"}
    if u.username:
        out["username"] = u.username
    if u.password:
        out["password"] = u.password
    return out


def _waf_cookies(proxy: str | None) -> dict:
    """自宅のブラウザ（ローカルの Chromium）でサインイン画面を開き、WAF の Cookie を集めて返す。
    まずブラウザなしで試し（自宅IPなら素で返ることもある）、ダメならブラウザで開く。"""
    sign_in = f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}"
    try:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        r = requests.get(sign_in, headers={"User-Agent": BROWSER_UA, "Accept-Language": "ja"},
                         proxies=proxies, timeout=HTTP_TIMEOUT)
        cookies = {k: v for k, v in r.cookies.items() if v}
        if cookies.get("aws-waf-token"):
            cookies["OA2_last_method"] = "mobile"
            cookies["Lang"] = "ja"
            return cookies
    except Exception:  # noqa: BLE001
        pass
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        raise LoginError("no_browser", "Playwright が入っていません。先に次を実行してください:\n"
                         "    pip3 install playwright\n    python3 -m playwright install chromium") from None
    pw_proxy = _pw_proxy(proxy)
    cookies = {}
    print("ブラウザを開いて PayPay の保護（WAF）を通過しています…（数秒）")
    try:
        with sync_playwright() as pw:
            channel = os.environ.get("MINT_BROWSER_CHANNEL", "").strip()   # 例 "chrome"：Mac の Google Chrome を使う
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox"], **({"channel": channel} if channel else {}))
            ctx = browser.new_context(user_agent=BROWSER_UA, **({"proxy": pw_proxy} if pw_proxy else {}))
            page = ctx.new_page()
            page.goto(sign_in, wait_until="networkidle", timeout=WAF_TIMEOUT_MS)
            page.wait_for_timeout(3000)
            for c in ctx.cookies():
                cookies[c["name"]] = c["value"]
            browser.close()
    except LoginError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise LoginError("waf_failed", f"サインイン画面を開けませんでした（{type(exc).__name__}）。"
                         "ネット接続を確かめて、もう一度お試しください。") from None
    if not cookies.get("aws-waf-token"):
        raise LoginError("waf_blocked", "PayPayの保護（WAF）を通過できませんでした。"
                         "別の回線（自宅Wi-Fiやテザリング）でもう一度お試しください。")
    cookies["OA2_last_method"] = "mobile"
    cookies["Lang"] = "ja"
    return cookies


DEBUG = os.environ.get("PP_DEBUG", "").strip() not in ("", "0", "false", "False")


def _json(resp):
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return None


def _result_code(data) -> str:
    return (data or {}).get("header", {}).get("resultCode", "") if isinstance(data, dict) else ""


def _snippet(resp, n: int = 220) -> str:
    """応答の中身を短く（トークンらしき長い文字列は伏せる）。原因切り分け用。"""
    try:
        text = resp.text or ""
    except Exception:  # noqa: BLE001
        return "(本文を読めません)"
    text = re.sub(r"[A-Za-z0-9_\-]{40,}", "…(省略)…", text).replace("\n", " ").strip()
    return text[:n]


def _dbg(label: str, resp) -> None:
    if DEBUG:
        rc = _result_code(_json(resp))
        print(f"[debug] {label}: HTTP {resp.status_code}"
              + (f" resultCode={rc}" if rc else "") + f" body={_snippet(resp)}")


def _do_par(session, cookies, headers):
    cv = _b64url(secrets.token_bytes(32))
    cc = _b64url(hashlib.sha256(cv.encode()).digest())
    state = _b64url(secrets.token_bytes(32))
    # aws-waf-token は .paypay.ne.jp 全体の Cookie。app4 側の呼び出しにも付ける（本物のアプリは自動で送っている）。
    r = session.post(f"{BASE_APP4}/bff/v2/oauth2/par", params={"payPayLang": "ja"},
                     data={"clientId": CLIENT_ID, "clientAppVersion": APP_VERSION, "clientOsVersion": OS_RELEASE,
                           "clientOsType": "ANDROID", "redirectUri": "paypay://oauth2/callback", "responseType": "code",
                           "state": state, "codeChallenge": cc, "codeChallengeMethod": "S256", "scope": "REGULAR",
                           "tokenVersion": "v2", "prompt": "login", "uiLocales": "ja"},
                     headers={**headers, "Cookie": _cookie_str(cookies)}, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, r)
    _dbg("par", r)
    data = _json(r)
    request_uri = _deep_find(data, "requestUri") if isinstance(data, dict) else None
    if not request_uri:
        rc = _result_code(data)
        raise LoginError("par_failed", "PayPayのログイン開始（par）に失敗しました。"
                         f"（HTTP {r.status_code}" + (f" / resultCode={rc}" if rc else "") + "）"
                         f" 応答: {_snippet(r)}  ｜ 詳しく見るには PP_DEBUG=1 を付けて実行してください。")
    return cv, request_uri


def _do_authorize(session, cookies, request_uri, headers):
    r = session.get(f"{BASE_PORTAL}/portal/api/v2/oauth2/authorize",
                    params={"client_id": CLIENT_ID, "request_uri": request_uri},
                    headers={**headers, "Cookie": _cookie_str(cookies)}, allow_redirects=False, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, r)
    if r.status_code in (301, 302, 303, 307, 308):
        loc = r.headers.get("location", "")
        if loc.startswith("/"):
            loc = BASE_PORTAL + loc
        if loc:
            rp = session.get(loc, headers={**headers, "Cookie": _cookie_str(cookies)}, allow_redirects=False, timeout=HTTP_TIMEOUT)
            _update_cookies(cookies, rp)
    rc = session.get(f"{BASE_PORTAL}/portal/api/v2/oauth2/par/check",
                     headers={**headers, "Cookie": _cookie_str(cookies)}, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, rc)


def _do_password(session, cookies, phone, password, headers):
    r = session.post(f"{BASE_PORTAL}/portal/api/v2/oauth2/sign-in/password",
                     json={"username": phone, "password": password, "signInAttemptCount": 1},
                     headers={**headers, "Content-Type": "application/json", "Origin": BASE_PORTAL, "Cookie": _cookie_str(cookies),
                              "Referer": f"{BASE_PORTAL}/portal/oauth2/sign-in-with-password?client_id={CLIENT_ID}&mode=navigation-notitle"},
                     timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, r)
    _dbg("password", r)
    data = _json(r)
    if _result_code(data) != "S0000":
        msg = (data or {}).get("header", {}).get("resultMessage", "") if isinstance(data, dict) else ""
        raise LoginError("bad_credentials", "電話番号またはパスワードが違います。" + (f"（{msg}）" if msg else ""))
    payload = data.get("payload") if isinstance(data, dict) else {}
    redirect_url = (payload.get("redirectUrl") if isinstance(payload, dict) else None) or _deep_find(data, "redirectUrl", "redirect_url")
    if redirect_url:
        code = _code_from_url(redirect_url)
        if code:
            return {"otp_required": False, "code": code}
    return {"otp_required": True,
            "otp_ref": _deep_find(data, "otpReferenceId", "otp_reference_id", "otpId", "referenceId"),
            "otp_prefix": _deep_find(data, "otpPrefix", "otp_prefix", "prefix")}


def _trigger_sms(session, cookies, headers):
    base = {**headers, "Content-Type": "application/json", "Origin": BASE_PORTAL, "Cookie": _cookie_str(cookies),
            "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin",
            "X-Requested-With": "jp.ne.paypay.android.app"}

    def step(referer, body, name):
        r = session.post(f"{BASE_PORTAL}/portal/api/v2/oauth2/extension/code-grant/update" if "polling" not in name
                         else f"{BASE_PORTAL}/portal/api/v2/oauth2/extension/code-grant/side-channel/next-action-polling",
                         json=body, headers={**base, "Referer": referer}, timeout=HTTP_TIMEOUT)
        _update_cookies(cookies, r)
        data = _json(r)
        if _result_code(data) != "S0000":
            raise LoginError("sms_failed", "SMSの送信に失敗しました。少し待ってからお試しください。")
        return data
    step(f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}&mode=landing", {}, "update")
    step(f"{BASE_PORTAL}/portal/oauth2/verification-method?client_id={CLIENT_ID}&mode=navigation-2fa",
         {"params": {"extension_id": "user-main-2fa-v1", "data": {"type": "SELECT_FLOW",
          "payload": {"flow": "OTL", "sign_in_method": "MOBILE", "base_url": f"{BASE_PORTAL}/portal/oauth2/l"}}}}, "update")
    step(f"{BASE_PORTAL}/portal/oauth2/otl-request?client_id={CLIENT_ID}&mode=navigation-2fa", {"waitUntil": "PT5S"}, "polling")


def _verify_otp_get_code(session, cookies, otp, otp_info, headers):
    hdrs = {**headers, "Content-Type": "application/json", "Origin": BASE_PORTAL, "Cookie": _cookie_str(cookies),
            "Referer": f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}",
            "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin",
            "X-Requested-With": "jp.ne.paypay.android.app"}
    otp_ref = otp_info.get("otp_ref") or ""
    otp_prefix = str(otp_info.get("otp_prefix") or "")
    rg = session.get(f"{BASE_PORTAL}/portal/oauth2/l?id={otp}",
                     headers={**headers, "Cookie": _cookie_str(cookies),
                              "Referer": f"{BASE_PORTAL}/portal/oauth2/otl-request?client_id={CLIENT_ID}&mode=navigation-2fa"},
                     allow_redirects=False, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, rg)
    _dbg("otl-link", rg)
    if rg.status_code in (301, 302, 303, 307, 308):
        loc = rg.headers.get("location", "")
        if loc.startswith("/"):
            loc = BASE_PORTAL + loc
        if loc:
            _update_cookies(cookies, session.get(loc, headers={**headers, "Cookie": _cookie_str(cookies)}, allow_redirects=False, timeout=HTTP_TIMEOUT))
    for body in ({"code": otp}, {"otp": otp}, {"code": otp, "otpReferenceId": otp_ref},
                 {"otp": otp, "otpReferenceId": otp_ref, "otpPrefix": otp_prefix}):
        r = session.post(f"{BASE_PORTAL}/portal/api/v2/oauth2/extension/sign-in/2fa/otl/verify", json=body, headers=hdrs, timeout=HTTP_TIMEOUT)
        _update_cookies(cookies, r)
        if _result_code(_json(r)) == "S0000":
            break
    completes = (
        {"type": "COMPLETE_OTL", "payload": {"code": otp}},
        {"type": "COMPLETE_OTL", "payload": {"otlId": otp, "code": otp}},
        {"type": "COMPLETE_OTL", "payload": None},
        {"type": "COMPLETE_OTL", "payload": {}},
        {"type": "COMPLETE_OTL", "payload": {"linkId": otp}},
        {"type": "COMPLETE", "payload": {"code": otp}},
        {"type": "OTL_COMPLETE", "payload": {"code": otp}},
    )
    for data_body in completes:
        r = session.post(f"{BASE_PORTAL}/portal/api/v2/oauth2/extension/code-grant/update",
                         json={"params": {"extension_id": "user-main-2fa-v1", "data": data_body}}, headers=hdrs, timeout=HTTP_TIMEOUT)
        data = _json(r)
        _update_cookies(cookies, r)
        _dbg(f"otl-complete({data_body.get('type')})", r)
        payload = data.get("payload") if isinstance(data, dict) else {}
        code = (payload.get("code") if isinstance(payload, dict) else None) or _deep_find(data, "code")
        if code:
            return code
        redirect = (payload.get("redirect_uri") or payload.get("redirectUri")) if isinstance(payload, dict) else None
        if redirect and _code_from_url(redirect):
            return _code_from_url(redirect)
        if _result_code(data) == "S0000":
            break
        time.sleep(0.3)
    for _ in range(10):
        r = session.post(f"{BASE_PORTAL}/portal/api/v2/oauth2/extension/code-grant/side-channel/next-action-polling",
                         json={"waitUntil": "PT5S"}, headers=hdrs, timeout=HTTP_TIMEOUT)
        data = _json(r)
        _update_cookies(cookies, r)
        _dbg("otl-poll", r)
        payload = data.get("payload") if isinstance(data, dict) else {}
        code = (payload.get("code") if isinstance(payload, dict) else None) or _deep_find(data, "code")
        if code:
            return code
        redirect = (payload.get("redirectUrl") or payload.get("redirect_uri")) if isinstance(payload, dict) else None
        if redirect and _code_from_url(redirect):
            return _code_from_url(redirect)
        time.sleep(1)
    raise LoginError("otp_failed", "SMSコードの確認に失敗しました。コードを確かめて、最初からやり直してください。")


def _exchange_token(session, cookies, cv, code, headers):
    r = session.post(f"{BASE_APP4}/bff/v2/oauth2/token", params={"payPayLang": "ja"},
                     data={"clientId": CLIENT_ID, "grantType": "authorization_code", "code": code,
                           "codeVerifier": cv, "redirectUri": "paypay://oauth2/callback"},
                     headers={**headers, "Cookie": _cookie_str(cookies)}, timeout=HTTP_TIMEOUT)
    _dbg("token", r)
    data = _json(r)
    payload = data.get("payload") if isinstance(data, dict) else {}
    at = (payload.get("accessToken") if isinstance(payload, dict) else None) or _deep_find(data, "access_token")
    rt = (payload.get("refreshToken") if isinstance(payload, dict) else None) or _deep_find(data, "refresh_token")
    if not at or not rt:
        raise LoginError("token_failed", "トークンの取得に失敗しました。最初からやり直してください。")
    return at, rt


# ---------------------------------------------------------------- Web ログイン（連携＝OPA の承認など、本人ログインが要る操作のため）
# モバイルとは別クライアント（consumer-web）。口は /app/v1/oauth/token（grant_type=password→otp・SMS は数字コード）。
# これで www.paypay.ne.jp に本人としてログインしたセッション（Cookie）＋ access_token を得る。
WEB_CLIENT_ID = "pay2-consumer-web-client"
WEB_TOKEN_URL = f"{BASE_PORTAL}/app/v1/oauth/token"
WEB_CHECK_TOKEN_URL = f"{BASE_PORTAL}/app/v1/oauth/check_token"


def _web_headers() -> dict:
    return {"Accept": "application/json, text/plain, */*", "Accept-Language": "ja-JP,ja;q=0.9",
            "Content-Type": "application/json", "Origin": BASE_PORTAL,
            "Referer": f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={WEB_CLIENT_ID}",
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile Safari/604.1"}


# デバッグ用の足あと：各ステップの HTTP 状態・結果コード・メッセージ**だけ**を残す（トークン・Cookie・電話番号・パスワードは残さない）。
LAST_WEB_DIAG: list = []


def _diag_reset() -> None:
    LAST_WEB_DIAG.clear()


def _safe_codes(data) -> tuple:
    """応答から、秘密でない (resultCode, resultMessage) を取り出す（header / result_info の両対応）。"""
    if not isinstance(data, dict):
        return "", ""
    h = data.get("header") if isinstance(data.get("header"), dict) else {}
    ri = data.get("result_info") if isinstance(data.get("result_info"), dict) else {}
    code = h.get("resultCode") or ri.get("result_code") or ri.get("result_status") or ""
    msg = h.get("resultMessage") or ri.get("result_message") or ""
    return str(code)[:40], str(msg)[:120]


def _diag_add(step: str, status, data) -> None:
    code, msg = _safe_codes(data)
    has = bool(_deep_find(data, "access_token")) if isinstance(data, dict) else False
    needs_otp = bool(_deep_find(data, "otp_reference_id", "otpReferenceId", "referenceId")) if isinstance(data, dict) else False
    LAST_WEB_DIAG.append({"step": step, "http": status, "code": code, "msg": msg,
                          "token": has, "otp": needs_otp})


def _web_token_post(session, cookies, body: dict):
    step = str(body.get("grant_type") or "web")
    r = session.post(WEB_TOKEN_URL, params={"payPayLang": "ja"}, json=body,
                     headers={**_web_headers(), "Cookie": _cookie_str(cookies)}, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, r)
    _dbg("web-token", r)
    data = _json(r)
    _diag_add(step, r.status_code, data)
    if not isinstance(data, dict):   # JSON でない＝WAF などに弾かれた。パスワード違いと誤表示しないよう分けて知らせる
        raise LoginError("web_blocked", f"PayPay のウェブログインに接続できませんでした（HTTP {r.status_code}）。"
                         "時間をおくか、自宅のネットから試してください。" + (f" 応答: {_snippet(r)}" if os.environ.get("PP_DEBUG") else ""))
    return data


def _web_ok(data) -> bool:
    if not isinstance(data, dict):
        return False
    ri = data.get("result_info") or {}
    # access_token / otp_reference_id は入れ子のことがあるので深く探す（本物の YA と同じ「成功 or OTP要求」判定）
    return (ri.get("result_status") == "S" or bool(_deep_find(data, "access_token"))
            or bool(_deep_find(data, "otp_reference_id", "otpReferenceId", "referenceId")))


def mint_web(phone: str, password: str, ask_otp) -> dict:
    """Web（consumer-web）ログイン。電話番号＋パスワード→（必要なら）SMS の数字コード。戻り値 {web_cookies, access_token}。
    ask_otp() は数字コードを返す（SMS が要らなければ呼ばれない）。"""
    phone = (phone or "").strip()
    if not re.fullmatch(r"0[0-9]{9,10}", phone):
        raise LoginError("bad_phone", "電話番号は 0 から始まる10〜11桁で入れてください。")
    if not password:
        raise LoginError("bad_password", "パスワードを入れてください。")
    _diag_reset()
    proxy = os.environ.get("PAYPAY_PROXY", "").strip() or None
    client_uuid = str(uuid.uuid4())
    cookies = _waf_cookies(proxy)
    LAST_WEB_DIAG.append({"step": "waf", "http": "", "code": "ok" if cookies.get("aws-waf-token") else "no-waf", "msg": "", "token": False, "otp": False})
    session = requests.Session()
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    # client_id は本文に入れない（本物のウェブも入れていない。consumer-web は Origin/Cookie から判定される）。client_uuid だけ付ける。
    base = {"client_uuid": client_uuid, "scope": "SIGN_IN", "add_otp_prefix": True}
    data = _web_token_post(session, cookies, {**base, "grant_type": "password", "username": phone, "password": password})
    if not _web_ok(data):
        rc = _result_code(data)
        msg = (data or {}).get("result_info", {}).get("result_message", "") if isinstance(data, dict) else ""
        raise LoginError("bad_credentials", "電話番号またはパスワードが違います（ウェブ）。" + (f"（{msg or rc}）" if (msg or rc) else ""))
    access = _deep_find(data, "access_token")
    if not access:   # OTP（数字コード）が必要。password で SMS が送られ、reference / prefix が返る
        ref = _deep_find(data, "otp_reference_id", "otpReferenceId", "referenceId")
        prefix = _deep_find(data, "otp_prefix", "otpPrefix")
        otp = "".join(ch for ch in str(ask_otp() or "") if ch.isdigit())
        if not otp:
            raise LoginError("bad_otp", "SMS に届いた数字コードを入れてください。")
        body = {**base, "grant_type": "otp", "otp": otp, "username": phone}   # 本物の otp も同じ土台（reference/prefix があれば足す）
        if ref:
            body["otp_reference_id"] = ref
        if prefix:
            body["otp_prefix"] = prefix
        data = _web_token_post(session, cookies, body)
        access = _deep_find(data, "access_token")
        if not access:
            rc = _result_code(data)
            msg = (data or {}).get("result_info", {}).get("result_message", "") if isinstance(data, dict) else ""
            raise LoginError("bad_otp", "数字コードの確認に失敗しました。コードを確かめて、最初からやり直してください。" + (f"（{msg or rc}）" if (msg or rc) else ""))
    web_cookies = {}
    for name, value in {**cookies, **{c.name: c.value for c in session.cookies}}.items():
        if name and value and name.lower() != "aws-waf-token":
            web_cookies[name] = value
    return {"web_cookies": web_cookies, "access_token": access}


def mint(phone: str, password: str, ask_otp) -> dict:
    phone = (phone or "").strip()
    if not re.fullmatch(r"0[0-9]{9,10}", phone):
        raise LoginError("bad_phone", "電話番号は 0 から始まる10〜11桁で入れてください。")
    if not password:
        raise LoginError("bad_password", "パスワードを入れてください。")
    proxy = os.environ.get("PAYPAY_PROXY", "").strip() or None   # 任意：自宅IPで弾かれるとき用
    device_uuid = str(uuid.uuid4())
    headers = _headers(device_uuid)
    cookies = _waf_cookies(proxy)
    session = requests.Session()
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    cv, request_uri = _do_par(session, cookies, headers)
    _do_authorize(session, cookies, request_uri, headers)
    res = _do_password(session, cookies, phone, password, headers)
    if res["otp_required"]:
        _trigger_sms(session, cookies, headers)
        link_id = _otl_id_from_input(ask_otp())
        if not link_id:
            raise LoginError("bad_otp", "SMSに届いた「リンク」を、まるごと貼り付けてください（数字コードではありません）。")
        code = _verify_otp_get_code(session, cookies, link_id, {"otp_ref": res.get("otp_ref"), "otp_prefix": res.get("otp_prefix")}, headers)
    else:
        code = res["code"]
    at, rt = _exchange_token(session, cookies, cv, code, headers)
    # Web ログインのセッション（連携＝OPA の承認など、「本人ログイン」が要る操作のため）。
    # サインイン〜2FA で www.paypay.ne.jp にログイン済みの Cookie が付いている。それを控える（トークンとは別物）。
    web_cookies = {}
    for name, value in {**cookies, **{c.name: c.value for c in session.cookies}}.items():
        if name and value and name.lower() != "aws-waf-token":   # WAF の Cookie は本人情報ではないので除く
            web_cookies[name] = value
    return {"device_uuid": device_uuid, "access_token": at, "refresh_token": rt, "web_cookies": web_cookies}


def main() -> int:
    print("=" * 58)
    print(" PayPay モバイル トークン発行（この Mac で WAF を通します）")
    print("=" * 58)
    try:
        phone = input("PayPayの電話番号（例 09012345678）: ").strip()
        password = getpass.getpass("PayPayのパスワード（入力は表示されません）: ")
        print("※ SMSには「数字コード」ではなく「リンク」が届きます。そのリンクをまるごとコピーして貼り付けてください（タップして開かなくてOK）。")
        out = mint(phone, password, lambda: input("SMSに届いたリンクを貼り付け: "))
    except LoginError as exc:
        print("\n失敗:", exc.message)
        return 1
    except KeyboardInterrupt:
        print("\n中止しました。")
        return 1
    print("\n" + "=" * 58)
    print(" できました。下の3つを管理画面「決済」→『取り込み』に貼ってください。")
    print("=" * 58)
    print("Device-UUID    :", out["device_uuid"])
    print("accessToken    :", out["access_token"])
    print("refreshToken   :", out["refresh_token"])
    print("=" * 58)
    print("※ この3つは秘密です。人に見せない・貼ったらこの画面は閉じてください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
