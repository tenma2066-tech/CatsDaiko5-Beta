"""PayPay の手動受け取り（管理画面のスイッチ・未完了の注文にリンクを出す）のテスト。"""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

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
                  patch.object(G, "status", return_value={"connected": True, "ready": True, "expires_at": 0})]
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


if __name__ == "__main__":
    unittest.main()
