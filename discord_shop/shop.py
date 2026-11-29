"""お店の入口（既存の注文・支払い・実行の処理）を、Discord ユーザーごとの固定セッションで呼ぶ層。Discord には依存しない。

- Discord ユーザー1人 = お店の「利用者」1人（セッションの持ち主を固定）。再起動しても同じ持ち主になる。
- 人間確認（Turnstile）は Discord の本人確認の代わりに通す。回数制限はユーザーごとの枠（共有IPで止まらないように）。
- 料金・クーポン・最低購入額・停止・メンテ・支払い・実行は、ウェブと同じ処理（同じ関数）を通る。ここでは何も作り直さない。
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import dataclass, field


@dataclass
class Created:
    ok: bool
    order: str = ""
    amount: int = 0
    summary: str = ""
    error: str = ""


@dataclass
class PayResult:
    kind: str                 # done（入金確認・受け渡し済み）／waiting（確認中・保留）／error
    message: str = ""
    wait: str | None = None   # waiting のとき：hold（送金者が解除）／check（操作不要）／manual（お店が受け取る）
    data: dict = field(default_factory=dict)


class Shop:
    def __init__(self, app_module):
        self.A = app_module

    # ---- 利用者の同一性
    def owner_of(self, user_id: int) -> str:
        key = (self.A.app.secret_key or "").encode() if isinstance(self.A.app.secret_key, str) else (self.A.app.secret_key or b"")
        return "dc-" + hmac.new(key, f"discord:{int(user_id)}".encode(), hashlib.sha256).hexdigest()[:40]

    def _client(self, user_id: int):
        c = self.A.app.test_client()
        c.environ_base = {**c.environ_base, "REMOTE_ADDR": f"discord:{int(user_id)}"}   # ユーザーごとの回数制限の枠
        with c.session_transaction() as s:
            s["job_owner"] = self.owner_of(user_id)
            s["human_at"] = time.time()                                                    # 人間確認は Discord が代わり
            s.permanent = True
        return c

    def _call(self, user_id: int, method: str, path: str, payload=None):
        c = self._client(user_id)
        r = getattr(c, method)(path, json=payload) if payload is not None else getattr(c, method)(path)
        try:
            data = r.get_json(silent=True) or {}
        except Exception:  # noqa: BLE001
            data = {}
        return r.status_code, data, r

    # ---- 商品の注文
    def _created(self, status: int, data: dict, summary: str = "") -> Created:
        if status == 200 and data.get("order"):
            return Created(True, data["order"], int(data.get("amount") or 0), summary)
        return Created(False, error=str(data.get("error") or "注文を作れませんでした。少し待ってからお試しください。"))

    def ticket_once(self, user_id: int) -> Created:
        s, d, _ = self._call(user_id, "post", "/api/ticket/order", {"plan": "once"})
        return self._created(s, d, "チケット（1回なんでも無料）")

    def ticket_period(self, user_id: int, days: int) -> Created:
        s, d, _ = self._call(user_id, "post", "/api/ticket/order", {"plan": "period", "days": int(days)})
        return self._created(s, d, "期間チケット")

    def support(self, user_id: int, amount: int) -> Created:
        s, d, _ = self._call(user_id, "post", "/api/support/order", {"amount": int(amount)})
        return self._created(s, d, "支援BOX")

    def source(self, user_id: int) -> Created:
        s, d, _ = self._call(user_id, "post", "/api/source/order", {})
        return self._created(s, d, "ソースコード購入")

    # ---- 支払い（PayPay の送金リンク）
    def submit_link(self, user_id: int, order: str, link: str) -> PayResult:
        s, d, _ = self._call(user_id, "post", f"/api/orders/{order}/pay", {"link": str(link or "")[:300]})
        if s == 200:
            return PayResult("done", data=d)
        if s == 402 and d.get("hold"):
            return PayResult("waiting", str(d.get("error") or ""), d.get("wait") or "hold", d)
        return PayResult("error", str(d.get("error") or "お支払いを確認できませんでした。"), data=d)

    # ---- 状態（同じプロセスなので、注文の一覧を直接読む）
    def snapshot(self, order: str) -> dict | None:
        A = self.A
        with A._orders_lock:
            o = A._orders.get(order)
            if not o:
                return None
            code = o.get("link_code")
            product = (o.get("product") or {}).get("type")
            snap = {"state": o["state"], "wait": A._wait_of(o), "amount": o["amount"], "summary": o.get("summary", ""),
                    "result": dict(o.get("result") or {}), "owner": o["owner"], "product": product,
                    "diag": o.get("diag", ""), "created": o["created"]}
        snap["link_url"] = (f"https://pay.paypay.ne.jp/{code}" if code and re.fullmatch(r"[A-Za-z0-9]{6,128}", code) else "")
        return snap

    def forget(self, user_id: int, order: str) -> bool:
        """利用者が、まだ支払っていない注文をやめる（お店の「消す」と同じ）。"""
        s, _d, _r = self._call(user_id, "post", f"/api/orders/{order}/forget")
        return s == 200

    def download_source(self, user_id: int, order: str) -> bytes | None:
        s, _d, r = self._call(user_id, "get", f"/api/source/download/{order}")
        return r.get_data() if s == 200 else None

    # ---- 管理者の操作（Discord のスタッフ用ボタン）
    def mark_paid(self, order: str) -> str:
        with self.A.app.app_context():
            return self.A._admin_change_order("order_paid", order)

    def stop_order(self, order: str) -> str:
        with self.A.app.app_context():
            return self.A._admin_change_order("order_dead", order)
