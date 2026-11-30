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

log = logging.getLogger("discord_free.paypay_login")
SMS_WAIT = 600   # SMS のリンクを待つ秒数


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


def store(out: dict) -> dict:
    """発行したトークンを取り込んで確かめる。戻り値 {ok, balance, reason}。
    PayPay の受付がオフのあいだは、お店の「PayPay」スイッチも切っておく（接続しただけで Kyash 払いの割引が止まらないように）。"""
    import payments
    import paypay_gateway as G
    if not payments.paypay_billing():
        payments.set_switches({**payments.switches(), "paypay": False})
    G.set_mobile_account(out["access_token"], out["refresh_token"], out["device_uuid"])
    res = asyncio.run(G.mobile_verify())
    if not res.get("ok"):
        G.clear_mobile_account()
    payments.forget()
    return res


class Flow:
    """1回のログイン。state: idle → starting →（sms →）done / failed。"""

    def __init__(self, mint=None, store_fn=None):
        self._mint, self._store = mint, store_fn or store
        self.state, self.message, self.balance = "idle", "", None
        self._lock = threading.Lock()
        self._got = threading.Event()
        self._link = ""

    def busy(self) -> bool:
        return self.state in ("starting", "sms")

    def start(self, phone: str, password: str) -> bool:
        with self._lock:
            if self.busy():
                return False
            self.state, self.message, self.balance, self._link = "starting", "", None, ""
            self._got.clear()
        threading.Thread(target=self._run, args=(phone, password), daemon=True, name="paypay-login").start()
        return True

    def give(self, link: str) -> bool:
        if self.state != "sms":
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
            res = self._store(out)
            if res.get("ok"):
                self.balance = res.get("balance")
                self.state = "done"
            else:
                self.message = f"ログインはできましたが、接続の確認に失敗しました：{res.get('reason')}"
                self.state = "failed"
        except TimeoutError:
            self.message, self.state = "SMS のリンクを10分待ちましたが、入力がありませんでした。最初からやり直してください。", "failed"
        except Exception as exc:  # noqa: BLE001  LoginError は message を持つ。中身（番号など）はログに出さない
            self.message = getattr(exc, "message", "") or f"ログインの途中でエラーになりました（{type(exc).__name__}）。"
            log.warning("paypay login failed: %s", type(exc).__name__)
            self.state = "failed"

    async def wait(self, timeout: float) -> str:
        """starting のあいだ待つ。戻り値は、その後の state。"""
        end = asyncio.get_running_loop().time() + timeout
        while self.state == "starting" and asyncio.get_running_loop().time() < end:
            await asyncio.sleep(1)
        return self.state


FLOW = Flow()
