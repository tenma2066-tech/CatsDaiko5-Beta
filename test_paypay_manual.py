"""PayPay の手動受け取り（管理画面のスイッチ・未完了の注文にリンクを出す）のテスト。"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import app as A
import payments as P
import paypay_gateway as G


class ManualAdmin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(P, "_FILE", os.path.join(self.tmp.name, "pay_methods.json")),
                  patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True),
                  patch.object(A, "_persist_orders"), patch.object(A, "ADMIN_PASSWORD", "pass-1234"),
                  patch.object(A, "_rate_ok", return_value=True),
                  patch.object(G, "status", return_value={"connected": True, "ready": True, "expires_at": 0}),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for p in self.p:
            p.start()
        self.c = A.app.test_client()
        self.post("unlock", passcode="pass-1234")

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def post(self, action, **data):
        self.c.get("/admin")
        with self.c.session_transaction() as s:
            token = s["admin_csrf"]
        return self.c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True).get_data(as_text=True)

    def test_switch_saves_and_keeps_other_settings(self):
        self.assertFalse(P.paypay_manual())                       # 既定は自動
        page = self.post("paymethods_save", paypay="1", kyash="1", paypay_manual="1")
        self.assertIn("PayPay（手動受け取り）", page)
        self.assertTrue(P.paypay_manual())
        self.assertEqual(P.switches(), {"paypay": True, "kyash": True})
        P.set_switches({"paypay": True, "kyash": False})          # 手動の設定は、ほかの保存で消えない
        self.assertTrue(P.paypay_manual())
        self.post("paymethods_save", paypay="1", kyash="1")
        self.assertFalse(P.paypay_manual())

    def test_manual_order_shows_link_and_paid_button(self):
        A._orders["M1"] = {"owner": "o", "uid": "U1", "state": "hold", "wait": "manual", "link_code": "abcDEF123456",
                           "amount": 300, "created": time.time(), "summary": "テスト", "arguments": [], "job": {"mode": "nyanko"}}
        page = self.c.get("/admin").get_data(as_text=True)
        self.assertIn("手動受け取り待ち", page)
        self.assertIn('href="https://pay.paypay.ne.jp/abcDEF123456"', page)
        self.assertIn("PayPayで開く", page)
        self.assertIn('value="order_paid"', page)

    def ledger(self, code, order_id, state, **cols):
        import hashlib
        with G._ledger() as db:
            db.execute("INSERT INTO links(digest,order_id,state,created,amount) VALUES(?,?,?,?,?)",
                       (hashlib.sha256(code.encode()).hexdigest(), order_id, "attempted", time.time(), 300))
            for k, v in dict(cols, state=state).items():
                db.execute(f"UPDATE links SET {k}=? WHERE order_id=?", (v, order_id))
        return hashlib.sha256(code.encode()).hexdigest()

    def test_held_links_tab(self):
        # 保留になって、まだ注文が残っているもの（リンクは注文から台帳へ写す）
        self.ledger("holdAAA11111", "H1", "pending", last_status="blocked_at_paste")
        A._orders["H1"] = {"owner": "o", "state": "hold", "link_code": "holdAAA11111", "amount": 300, "created": time.time(),
                           "summary": "", "arguments": [], "job": {"mode": "nyanko"}}
        # S9999 で断られたあと、支払い済みになったもの（注文はもう無いが、受け取りでリンクを残していた）
        d = self.ledger("doneBBB22222", "H2", "review", accept_status="200/S9999/-", accept_message="時間をおいてお試しください")
        with G._ledger() as db:
            G._remember_link(db, d, "doneBBB22222")
            db.execute("UPDATE links SET state='paid' WHERE order_id='H2'")
        # 一度も保留にならず支払い済み → 出さない
        self.ledger("okCCC3333333", "H3", "paid", accept_status="200/S0000/-")
        page = self.c.get("/admin").get_data(as_text=True)
        self.assertIn("保留リンク", page)
        self.assertIn("https://pay.paypay.ne.jp/holdAAA11111", page)
        self.assertNotIn("doneBBB22222", page)                    # 既定は未払いだけ
        page = self.c.get("/admin?held=all").get_data(as_text=True)
        self.assertIn("https://pay.paypay.ne.jp/doneBBB22222", page)
        self.assertIn("時間をおいてお試しください", page)
        self.assertNotIn("okCCC3333333", page)
        rows = {h["order_id"]: h for h in G.held_links(open_only=False)}
        self.assertEqual(set(rows), {"H1", "H2"})
        with G._ledger() as db:                                     # リンクは暗号化して残す
            raw = db.execute("SELECT link_enc FROM links WHERE order_id='H1'").fetchone()[0]
        self.assertNotIn("holdAAA11111", raw)


    def test_held_links_tab_shows_first_post_and_latest_check(self):
        import json
        first = {"at": int(time.time()) - 600, "n": 1, "http": 200, "rc": "S9999", "msg": "Specific Error with half sheet",
                 "backend": "42007011", "disp_backend": "42007011", "title": "処理に失敗しました", "desc": "再度お試しください",
                 "login_age_min": 12, "error": ""}
        last = dict(first, n=3, backend="P2P_RECEIVER_ABNORMALLY_BLOCKING", title="詐欺にご注意ください", login_age_min=None)
        self.ledger("diagDDD44444", "D1", "review", accept_count=3, accept_first=json.dumps(first, ensure_ascii=False),
                    accept_last=json.dumps(last, ensure_ascii=False), check_status="S0000/PENDING", check_at=time.time())
        page = self.c.get("/admin").get_data(as_text=True)
        self.assertIn("初回の受け取りPOST", page)
        self.assertIn("1回目", page)
        self.assertIn("backendResultCode 42007011", page)
        self.assertIn("ログインから12分", page)
        self.assertIn("処理に失敗しました ／ 再度お試しください", page)
        self.assertIn("最新の受け取りPOST", page)
        self.assertIn("3回目", page)
        self.assertIn("P2P_RECEIVER_ABNORMALLY_BLOCKING", page)
        self.assertIn("最新の照会</b>：S0000/PENDING", page)
        self.assertIn("受け取りPOST 3回", page)


if __name__ == "__main__":
    unittest.main()
