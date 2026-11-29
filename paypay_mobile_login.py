"""PayPay モバイル（アプリ）ログイン：電話番号＋パスワード＋SMS でモバイルのトークンを作る。
TN SHOP の管理画面から2段階で呼ぶ（begin_login → finish_login）。本物の PayPay につなぐのはここだけ。

- WAF 突破にヘッドレス Chromium（Playwright）を使う。VPS のIPだと WAF に弾かれやすいので、
  管理画面の「通信の出口（IP）」に住宅用プロキシを設定しておくと通りやすい。
- 取得したトークンは paypay_gateway.set_mobile_account() に保存する（暗号化）。
- この経路は reverse-engineered で壊れやすい。失敗したら理由を返す（二重送金などお金は動かない）。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import time
import uuid

import requests

import paypay_gateway as G

BASE_PORTAL = "https://www.paypay.ne.jp"
BASE_APP4 = "https://app4.paypay.ne.jp"
CLIENT_ID = G.MOBILE_CLIENT_ID
WAF_TIMEOUT_MS = 30000
HTTP_TIMEOUT = 30
_PENDING: dict = {}   # 2段階ログインの途中状態（1ワーカー・メモリ保持。SMS入力までの短時間だけ）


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


def _headers(device_uuid: str) -> dict:
    h = dict(G.MOBILE_HEADERS)
    h["Device-UUID"] = device_uuid
    return h


def _proxies():
    try:
        proxy = G.egress()
    except Exception:  # noqa: BLE001
        proxy = None
    return ({"http": proxy, "https": proxy}, proxy) if proxy else (None, None)


def _waf_via_service(proxy: str | None) -> dict:
    """お店の本体にはブラウザが無いので、ブラウザ入りの別コンテナ（waf サービス）に WAF 突破だけを頼む。
    原因を切り分けられるように、結果を区別して返す：
      成功           -> {"cookies": {...}}
      WAF未設定      -> {"off": True}            （WAF_SERVICE_URL が空。開発用の分岐へ）
      弾かれ         -> {"error": "waf_blocked"} （箱は開いたが aws-waf-token が取れない＝IPが弾かれた見込み）
      箱側の不具合   -> {"error": "browser:..."} （Chromium が起動・遷移できない）
      箱に繋がらない -> {"error": "unreachable:..."} / {"error": "bad_response:<code>"} / {"error": "forbidden"}
    """
    base = os.environ.get("WAF_SERVICE_URL", "").strip()
    if not base:
        return {"off": True}
    secret = os.environ.get("WAF_SERVICE_SECRET", "").strip()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Waf-Secret"] = secret
    try:
        r = requests.post(base.rstrip("/") + "/waf", json={"proxy": proxy or ""},
                          headers=headers, timeout=90)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"unreachable:{type(exc).__name__}"}
    if r.status_code == 403:
        return {"error": "forbidden"}
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        return {"error": f"bad_response:{r.status_code}"}
    if isinstance(data, dict) and data.get("ok"):
        cookies = data.get("cookies") or {}
        if isinstance(cookies, dict) and cookies.get("aws-waf-token"):
            return {"cookies": cookies}
        return {"error": "waf_blocked"}
    reason = (data.get("reason") if isinstance(data, dict) else None) or f"http_{r.status_code}"
    return {"error": reason}


def _raise_waf_service_error(err: str) -> None:
    """waf サービスが返した失敗理由を、原因別のメッセージに変えて投げる。"""
    if err in ("waf_blocked", "no_token"):
        raise LoginError("waf_blocked", "PayPayの保護（WAF）を通過できませんでした。このサーバーのIPが弾かれています。"
                         "管理画面の「通信の出口（IP）」に住宅用プロキシを設定してから、もう一度お試しください。")
    if err.startswith("browser"):
        raise LoginError("waf_browser", f"WAF突破用のブラウザでサインイン画面を開けませんでした（{err}）。"
                         "サーバー側の問題の可能性があります。少し待ってからやり直してください。")
    raise LoginError("waf_unreachable", f"WAF突破用のブラウザサービスに接続できませんでした（{err}）。"
                     "ブラウザのコンテナが起動しているか、サーバー側をご確認ください。")


def _waf_cookies(proxy: str | None) -> dict:
    """WAF の Cookie を取る。まずブラウザなしで試し（きれいなIPなら素で返ることがある）、
    ダメならブラウザ入りの別コンテナ（waf サービス）に頼む。サービスが未設定（開発）のときだけ、
    このプロセス内の Playwright を試す。原因別のメッセージで止める。"""
    sign_in = f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}"
    try:   # ブラウザなし（住宅用IPなら WAF がトークンを素で返すことがある）
        proxies = {"http": proxy, "https": proxy} if proxy else None
        r = requests.get(sign_in, headers={"User-Agent": G.MOBILE_HEADERS["User-Agent"], "Accept-Language": "ja"},
                         proxies=proxies, timeout=HTTP_TIMEOUT)
        cookies = {k: v for k, v in r.cookies.items() if v}
        if cookies.get("aws-waf-token"):
            cookies["OA2_last_method"] = "mobile"
            cookies["Lang"] = "ja"
            return cookies
    except Exception:  # noqa: BLE001
        pass
    via = _waf_via_service(proxy)   # ブラウザ入りの別コンテナ（本番はこれが本線）
    if "cookies" in via:
        return via["cookies"]
    if not via.get("off"):          # サービスは設定されている＝原因別に止める（開発用 Playwright へは落ちない）
        _raise_waf_service_error(via.get("error", "unknown"))
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        raise LoginError("no_browser", "このサーバーにはブラウザが入っていないため、PayPayの保護（WAF）を通過できませんでした。"
                         "管理画面の「通信の出口（IP）」に住宅用プロキシを設定してから、もう一度お試しください。") from None
    pw_proxy = None
    if proxy:
        u = requests.utils.urlparse(proxy)
        pw_proxy = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
        if u.username:
            pw_proxy["username"] = u.username
        if u.password:
            pw_proxy["password"] = u.password
    cookies = {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
            ctx = browser.new_context(user_agent=G.MOBILE_HEADERS["User-Agent"], **({"proxy": pw_proxy} if pw_proxy else {}))
            page = ctx.new_page()
            page.goto(f"{BASE_PORTAL}/portal/oauth2/sign-in?client_id={CLIENT_ID}", wait_until="networkidle", timeout=WAF_TIMEOUT_MS)
            page.wait_for_timeout(3000)
            for c in ctx.cookies():
                cookies[c["name"]] = c["value"]
            browser.close()
    except LoginError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise LoginError("waf_failed", f"PayPayのサインイン画面を開けませんでした（{type(exc).__name__}）。出口のIPを住宅用プロキシにすると通ることがあります。") from None
    if not cookies.get("aws-waf-token"):
        raise LoginError("waf_blocked", "PayPayの保護（WAF）を通過できませんでした。出口のIPを住宅用プロキシに設定してから、もう一度お試しください。")
    cookies["OA2_last_method"] = "mobile"
    cookies["Lang"] = "ja"
    return cookies


def _json(resp):
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return None


def _result_code(data) -> str:
    return (data or {}).get("header", {}).get("resultCode", "") if isinstance(data, dict) else ""


def _do_par(session, cookies, headers):
    cv = _b64url(secrets.token_bytes(32))
    cc = _b64url(hashlib.sha256(cv.encode()).digest())
    state = _b64url(secrets.token_bytes(32))
    r = session.post(f"{BASE_APP4}/bff/v2/oauth2/par", params={"payPayLang": "ja"},
                     data={"clientId": CLIENT_ID, "clientAppVersion": G.MOBILE_APP_VERSION, "clientOsVersion": "13",
                           "clientOsType": "ANDROID", "redirectUri": "paypay://oauth2/callback", "responseType": "code",
                           "state": state, "codeChallenge": cc, "codeChallengeMethod": "S256", "scope": "REGULAR",
                           "tokenVersion": "v2", "prompt": "login", "uiLocales": "ja"},
                     headers=headers, timeout=HTTP_TIMEOUT)
    _update_cookies(cookies, r)
    data = _json(r)
    request_uri = _deep_find(data, "requestUri") if isinstance(data, dict) else None
    if not request_uri:
        raise LoginError("par_failed", "PayPayのログイン開始に失敗しました。少し待ってからお試しください。")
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
        payload = data.get("payload") if isinstance(data, dict) else {}
        code = (payload.get("code") if isinstance(payload, dict) else None) or _deep_find(data, "code")
        if code:
            return code
        redirect = (payload.get("redirectUrl") or payload.get("redirect_uri")) if isinstance(payload, dict) else None
        if redirect and _code_from_url(redirect):
            return _code_from_url(redirect)
        time.sleep(1)
    raise LoginError("otp_failed", "SMSコードの確認に失敗しました。コードを確かめて、最初からやり直してください。")


def _exchange_token(session, cv, code, headers):
    r = session.post(f"{BASE_APP4}/bff/v2/oauth2/token", params={"payPayLang": "ja"},
                     data={"clientId": CLIENT_ID, "grantType": "authorization_code", "code": code,
                           "codeVerifier": cv, "redirectUri": "paypay://oauth2/callback"},
                     headers=headers, timeout=HTTP_TIMEOUT)
    data = _json(r)
    payload = data.get("payload") if isinstance(data, dict) else {}
    at = (payload.get("accessToken") if isinstance(payload, dict) else None) or _deep_find(data, "access_token")
    rt = (payload.get("refreshToken") if isinstance(payload, dict) else None) or _deep_find(data, "refresh_token")
    if not at or not rt:
        raise LoginError("token_failed", "トークンの取得に失敗しました。最初からやり直してください。")
    return at, rt


def _new_session(proxies):
    s = requests.Session()
    if proxies:
        s.proxies.update(proxies)
    return s


def begin_login(phone: str, password: str) -> dict:
    """1段階目：電話番号＋パスワード。SMSを送るか、デバイス既知ならそのまま取得する。"""
    phone, password = (phone or "").strip(), password or ""
    if not re.fullmatch(r"0[0-9]{9,10}", phone):
        raise LoginError("bad_phone", "電話番号は 0 から始まる10〜11桁で入れてください。")
    if not 1 <= len(password) <= 256:
        raise LoginError("bad_password", "パスワードを入れてください。")
    proxies, _ = _proxies()
    device_uuid = str(uuid.uuid4())
    headers = _headers(device_uuid)
    cookies = _waf_cookies(proxies["https"] if proxies else None)
    session = _new_session(proxies)
    cv, request_uri = _do_par(session, cookies, headers)
    _do_authorize(session, cookies, request_uri, headers)
    res = _do_password(session, cookies, phone, password, headers)
    if not res["otp_required"]:
        at, rt = _exchange_token(session, cv, res["code"], headers)
        G.set_mobile_account(at, rt, device_uuid)
        _PENDING.clear()
        return {"connected": True, "sms_sent": False}
    _trigger_sms(session, cookies, headers)
    _PENDING.clear()
    _PENDING.update(session=session, cookies=cookies, headers=headers, cv=cv, device_uuid=device_uuid,
                    otp_info={"otp_ref": res.get("otp_ref"), "otp_prefix": res.get("otp_prefix")}, at=time.time())
    return {"connected": False, "sms_sent": True}


def finish_login(otp: str) -> dict:
    """2段階目：SMSのコードを入れてトークンを取り、保存する。"""
    p = dict(_PENDING)
    if not p:
        raise LoginError("expired", "ログインの有効期限が切れました。最初からやり直してください。")
    otp = (otp or "").strip()
    if not re.fullmatch(r"[0-9]{4,8}", otp):
        raise LoginError("bad_otp", "SMSのコード（数字）を入れてください。")
    code = _verify_otp_get_code(p["session"], p["cookies"], otp, p["otp_info"], p["headers"])
    at, rt = _exchange_token(p["session"], p["cv"], code, p["headers"])
    G.set_mobile_account(at, rt, p["device_uuid"])
    _PENDING.clear()
    return {"connected": True}
