"""最低購入額（管理画面で部門ごとに決める・クーポンを引く前の金額で比べる）のテスト（PayPay通信はモック）。"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import admin_ops
import app as A
import paypay_gateway as G


class MinOrder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(A, "PAYMENTS_ENABLED", True),
            patch.dict(A._orders, {}, clear=True),
            patch.dict(A._jobs, {}, clear=True),
            patch.object(G, "history_upsert"),
            patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
            patch.object(A, "_RESTART_FILE", os.path.join(self.tmp.name, "rp.json")),
            patch.object(A, "_persist_orders"),
            patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
        ]
        for p in self.patches:
            p.start()
        self.c = A.app.test_client()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def run_(self, body):
        return self.c.post("/run", json=body)

    def test_setting_and_validation(self):
        self.assertEqual(admin_ops.min_order("nyanko"), 0)   # 既定は「なし」
        v = admin_ops.set_min_order({"nyanko": "300", "tsum": "", "puni": "1,000"})
        self.assertEqual(v, {"nyanko": 300, "tsum": 0, "puni": 1000})
        self.assertEqual((admin_ops.min_order("nyanko"), admin_ops.min_order("tsum"), admin_ops.min_order("puni")), (300, 0, 1000))
        for bad in ("-1", "abc", "1.5", str(admin_ops.MIN_ORDER_MAX + 1)):
            with self.assertRaises(ValueError, msg=bad):
                admin_ops.set_min_order({"nyanko": bad})
        admin_ops.set_min_order({})
        self.assertEqual(admin_ops.min_order("puni"), 0)

    def test_order_below_minimum_is_refused(self):
        admin_ops.set_min_order({"nyanko": "100"})
        r = self.run_({"items": ["XP"]})   # 25円
        j = r.get_json()
        self.assertEqual((r.status_code, j["code"], j["min_amount"]), (400, "order_min", 100))
        self.assertIn("100円以上", j["error"])
        self.assertFalse(A._orders)   # 注文は作らない
        # 他の部門には効かない
        admin_ops.set_min_order({"tsum": "100"})
        self.assertEqual(self.run_({"items": ["XP"]}).get_json()["amount"], 25)

    def test_judged_before_coupon(self):
        admin_ops.set_min_order({"nyanko": "270"})
        body = {"chars": "1-5", "items": ["XP"]}   # 250+25=275円
        self.assertEqual(self.run_(body).get_json()["amount"], 275)
        # 10%引きクーポンで 247円 になっても、クーポン前の 275円 で数えるので通る
        A._orders.clear()
        code = G.coupon_issue("O1", 30)
        self.assertEqual(self.run_(dict(body, coupon=code)).get_json()["amount"], 247)
        # クーポン前が最低額より下なら、クーポンがあっても断る
        admin_ops.set_min_order({"nyanko": "300"})
        r = self.run_(dict(body, coupon=G.coupon_issue("O2", 30)))
        self.assertEqual((r.status_code, r.get_json()["code"]), (400, "order_min"))

    def test_free_ticket_and_admin_are_exempt(self):
        admin_ops.set_min_order({"nyanko": "1000"})
        code = G.coupon_issue_free(7, "test")
        with patch.object(A, "_start_paid_order", return_value=({"job": "J"}, 200)):
            r = self.run_({"items": ["XP"], "coupon": code})   # 無料クーポンは対象外（0円でそのまま始まる）
        self.assertEqual((r.status_code, r.get_json()), (200, {"job": "J"}))
        with patch.object(A, "_is_admin", return_value=True), patch.object(A, "_start_paid_order", return_value=({"job": "J"}, 200)):
            r = self.run_({"items": ["XP"]})
        self.assertEqual(r.status_code, 200)   # 管理者の無料実行も対象外

    def test_paid_retry_can_still_be_reused(self):
        admin_ops.set_min_order({"nyanko": "1000"})
        me = None
        with self.c.session_transaction() as s:
            s["owner"] = me = "owner-retry"
        with patch.object(A, "_owner", return_value=me):
            A._orders["P1"] = {"owner": me, "state": "paid", "retry": True, "amount": 25, "base_amount": 25, "created": time.time(),
                               "job": {"mode": "nyanko"}, "breakdown": []}
            r = self.run_({"items": ["XP"]})
        self.assertNotEqual(r.get_json().get("code"), "order_min")   # 支払い済みで実行できなかった注文の入れ直しは止めない

    def test_admin_save_and_form(self):
        with patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True):
            c = A.app.test_client()

            def post(action, **data):
                c.get("/admin")
                with c.session_transaction() as s:
                    token = s["admin_csrf"]
                return c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True)
            post("unlock", passcode="pass-1234")
            self.assertIn("最低購入額", c.get("/admin").get_data(as_text=True))
            r = post("min_order_save", min_nyanko="300", min_tsum="", min_puni="0")
            self.assertIn("にゃんこ 300円", r.get_data(as_text=True))
            r = post("min_order_save", min_nyanko="abc")
            self.assertIn("数字で入れてください", r.get_data(as_text=True))
        self.assertEqual((admin_ops.min_order("nyanko"), admin_ops.min_order("tsum")), (300, 0))

    def test_banner_and_admin_form(self):
        admin_ops.set_min_order({"puni": "500"})
        self.assertIn("500円以上から", self.c.get("/puni").get_data(as_text=True))
        self.assertNotIn("円以上から承っています", self.c.get("/tsum").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
