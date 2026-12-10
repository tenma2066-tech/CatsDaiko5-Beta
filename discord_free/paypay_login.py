"""PayPay へのログイン（電話番号＋パスワード → SMS のリンク → トークン取り込み）を、Discord の管理パネルから行う。

- 本体は tools/mint_paypay_token.py の mint（Mac の Google Chrome で WAF を通す）。時間がかかるので別スレッドで動かし、
  SMS のリンクが要る所で止まって待つ（Flow.give で渡す）。
- 電話番号・パスワード・トークンは、ログにも画面にも出さない・保存しない（トークンだけ、台帳に暗号化して保存）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
import unicodedata

log = logging.getLogger("discord_free.paypay_login")
SMS_WAIT = 600   # SMS のリンクを待つ秒数
BAD_LIMIT, BAD_WINDOW = 3, 3600   # パスワード違いがこの回数続いたら、しばらく止める（PayPay 側でアカウントがロックされないように）
VERIFY_TRIES = 3


def clean_phone(text: str) -> str:
    """電話番号を 0 から始まる数字だけに整える（全角・ハイフン・空白・+81 を直す）。"""
    t = unicodedata.normalize("NFKC", text or "")
    t = "".join(ch for ch in t if ch.isdigit() or ch == "+")
    if t.startswith("+81"):
        t = "0" + t[3:]
    return t.replace("+", "")


def _mint_module():
    tools = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import mint_paypay_token
    return mint_paypay_token


def link_ok(text: str) -> bool:
    """SMS に届くリンクの形か（送る前に確かめる。違うものを渡すと最初からやり直しになるため）。"""
    text = (text or "").strip()
    return text.startswith("http") and "paypay" in text.lower() and bool(_mint_module()._otl_id_from_input(text))


def _saved_web_token(G) -> bool:
    """連携用のウェブログイン（access_token つき）が保存済みか。モバイルのログインで、それを token 無しの Cookie で上書きしないため。"""
    try:
        return bool((G.web_session() or {}).get("access_token"))
    except Exception:  # noqa: BLE001
        return False


def store(out: dict, account: str = "") -> dict:
    """発行したトークンを取り込んで確かめる。戻り値 {ok, balance, reason}。account を渡すと、その口座
    （提携サーバーの持ち主の PayPay）に取り込む＝お店（オーナー）の受付スイッチ・連携用ログインには触れない。
    account が空のときは、お店の「PayPay」スイッチも切っておく（接続しただけで Kyash 払いの割引が止まらないように）。"""
    import payments
    import paypay_gateway as G
    if not account and not payments.paypay_billing():
        payments.set_switches({**payments.switches(), "paypay": False})
    with G.use_account(account):
        try:
            before = G.mobile_account()
        except Exception:  # noqa: BLE001  前の接続が読めない（鍵が違う等）→ 無かったものとして進める
            before = None
        G.set_mobile_account(out["access_token"], out["refresh_token"], out["device_uuid"], account=account)
        res = {"ok": False, "reason": "確認できませんでした"}
        for i in range(VERIFY_TRIES):   # 発行した直後の一時的な通信エラーで、せっかくのトークンを捨てない
            res = asyncio.run(G.mobile_verify(account=account))
            if res.get("ok"):
                break
            if i + 1 < VERIFY_TRIES:
                time.sleep(3)
        if not res.get("ok"):   # 新しいトークンが使えない → 前の接続に戻す（前も無ければ空にする）
            G._write_mobile(before) if before else G.clear_mobile_account(account=account)
    if account:   # 提携サーバーの持ち主の口座：お店の受付・連携用ログインは変えない
        return res
    if res.get("ok") and out.get("web_cookies") and not (_saved_web_token(G)):   # モバイルが使えたときだけ（連携用ログインのトークンがあるときは上書きしない）
        try:
            wv = asyncio.run(G.web_verify(out["web_cookies"]))   # 保存の前に、その場で「本人ログイン」か検証（一発を無駄にしない）
            res["web"] = bool(wv.get("ok"))
            if wv.get("ok"):
                G.set_web_session(out["web_cookies"])
            else:
                res["web_reason"] = wv.get("reason") or ""
        except Exception:  # noqa: BLE001  Web ログインの検証・保存に失敗しても、モバイルの取り込みは成功として扱う
            log.exception("paypay_login: web session store failed")
            res["web"] = False
    payments.forget()
    return res


class Flow:
    """1回のログイン。state: idle → starting →（sms →）done / failed。"""

    def __init__(self, mint=None, store_fn=None):
        self._mint, self._store = mint, store_fn or store
        self.state, self.message, self.balance, self.account = "idle", "", None, ""
        self._lock = threading.Lock()
        self._got = threading.Event()
        self._link = ""
        self._bad: list[float] = []   # パスワード違いの時刻

    def busy(self) -> bool:
        return self.state in ("starting", "sms")

    def locked_minutes(self) -> int:
        """パスワード違いが続いて止めているなら、あと何分か（止めていなければ 0）。"""
        now = time.time()
        self._bad = [t for t in self._bad if now - t < BAD_WINDOW]
        return 0 if len(self._bad) < BAD_LIMIT else max(1, int((self._bad[0] + BAD_WINDOW - now) // 60) + 1)

    def cancel(self, account: str | None = None) -> bool:
        """SMS 待ちをやめる（番号を間違えた・SMS が来ない）。account を渡すと、その口座のログインのときだけ。"""
        return self.give("", account)

    def mine(self, account: str) -> bool:
        """いまのログインが、その口座（空＝お店）のものか。"""
        return self.account == account

    def start(self, phone: str, password: str, account: str = "") -> bool:
        with self._lock:
            if self.busy() or self.locked_minutes():
                return False
            self.state, self.message, self.balance, self._link, self.account = "starting", "", None, "", account
            self._got.clear()
        threading.Thread(target=self._run, args=(phone, password), daemon=True, name="paypay-login").start()
        return True

    def give(self, link: str, account: str | None = None) -> bool:
        """SMS のリンクを渡す。account を渡すと、その口座のログインのときだけ（ほかの人のログインに入れない・止めない）。"""
        if self.state != "sms" or (account is not None and account != self.account):
            return False
        self._link = link
        self.state = "starting"
        self._got.set()
        return True

    def _ask(self) -> str:
        self.state = "sms"
        if not self._got.wait(SMS_WAIT):
            raise TimeoutError
        return self._link

    def _run(self, phone: str, password: str) -> None:
        os.environ.setdefault("MINT_BROWSER_CHANNEL", "chrome")
        try:
            mint = self._mint or _mint_module().mint
            out = mint(phone, password, self._ask)
            res = self._store(out, self.account) if self.account else self._store(out)
            if res.get("ok"):
                self.balance = res.get("balance")
                self.state = "done"
            else:
                self.message = f"ログインはできましたが、接続の確認に失敗しました：{res.get('reason')}"
                self.state = "failed"
        except TimeoutError:
            self.message, self.state = "SMS のリンクを10分待ちましたが、入力がありませんでした。最初からやり直してください。", "failed"
        except Exception as exc:  # noqa: BLE001  LoginError は message を持つ。中身（番号など）はログに出さない
            code = getattr(exc, "code", "")
            self.message = getattr(exc, "message", "") or f"ログインの途中でエラーになりました（{type(exc).__name__}）。"
            if code == "bad_credentials":
                self._bad.append(time.time())
            if code == "bad_otp" and not self._link:
                self.message = "ログインをやめました。"
            log.warning("paypay login failed: %s %s", type(exc).__name__, code)
            self.state = "failed"

    async def wait(self, timeout: float) -> str:
        """starting のあいだ待つ。戻り値は、その後の state。"""
        end = asyncio.get_running_loop().time() + timeout
        while self.state == "starting" and asyncio.get_running_loop().time() < end:
            await asyncio.sleep(1)
        return self.state


FLOW = Flow()


# ---------------------------------------------------------------- Web ログイン（連携用・別クライアント。SMS は数字コード）
def store_web(out: dict) -> dict:
    """Web ログインで得た Cookie / access_token を、本人として有効か確かめてから保存する。戻り値 {ok, reason}。"""
    import paypay_gateway as G
    cookies = out.get("web_cookies") or {}
    token = out.get("access_token") or ""
    if not cookies:
        return {"ok": False, "reason": "ウェブのログイン情報が取れませんでした。"}
    try:
        wv = asyncio.run(G.web_verify(cookies, token))
    except Exception as exc:  # noqa: BLE001
        log.exception("paypay_login: web verify failed")
        return {"ok": False, "reason": getattr(exc, "message", "") or "確認できませんでした"}
    if wv.get("ok"):
        G.set_web_session(cookies, token)
    return {"ok": bool(wv.get("ok")), "reason": wv.get("reason", "")}


def otp_ok(text: str) -> bool:
    """SMS の数字コードの形か（4〜8桁の数字）。"""
    digits = "".join(ch for ch in (text or "") if ch.isdigit())
    return 4 <= len(digits) <= 8


def _web_mint():
    return _mint_module().mint_web


WEBFLOW = Flow(mint=lambda phone, pw, ask: _web_mint()(phone, pw, ask), store_fn=store_web)
