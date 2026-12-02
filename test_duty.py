"""入金確認（できる・できないを大きく表示する）のテスト。"""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import admin_ops
import app as A
import payments as P


class Duty(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
                  patch.object(P, "_FILE", os.path.join(self.tmp.name, "pay_methods.json")),
                  patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True)]
        for p in self.p:
            p.start()
        self.c = A.app.test_client()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def post(self, c, action, **data):
        c.get("/admin")
        with c.session_transaction() as s:
            token = s["admin_csrf"]
        return c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True).get_data(as_text=True)

    def test_settings(self):
        self.assertIsNone(admin_ops.duty())                         # 既定は表示しない
        admin_ops.set_duty("on", "21時まで", "2")
        d = admin_ops.duty()
        self.assertEqual((d["on"], d["message"]), (True, "21時まで"))
        self.assertGreater(d["until"], time.time() + 7000)
        later = admin_ops.duty(now=time.time() + 3 * 3600)          # 時間が来たら自動で「できない」
        self.assertEqual((later["on"], later["auto_off"], later["message"]), (False, True, ""))
        admin_ops.set_duty("off", "", "5")
        self.assertEqual((admin_ops.duty()["on"], admin_ops.duty()["until"]), (False, 0))
        admin_ops.set_duty("")
        self.assertIsNone(admin_ops.duty())
        with self.assertRaises(ValueError):
            admin_ops.set_duty("maybe")
        with self.assertRaises(ValueError):
            admin_ops.set_duty("on", "", "abc")

    def test_banner_on_customer_pages(self):
        for path in ("/", "/nyanko", "/tsum", "/puni"):
            self.assertNotIn("ただいま入金確認", self.c.get(path).get_data(as_text=True), path)
        admin_ops.set_duty("on", "<b>すぐ対応</b>")
        for path in ("/", "/nyanko", "/tsum", "/puni"):
            page = self.c.get(path).get_data(as_text=True)
            self.assertIn("🟢 ただいま入金確認中です", page, path)
        self.assertIn("&lt;b&gt;すぐ対応&lt;/b&gt;", page)          # 文字はエスケープする
        admin_ops.set_duty("off", "明日10時から")
        page = self.c.get("/nyanko").get_data(as_text=True)
        self.assertIn("🔴 ただいま入金確認の時間外です", page)
        self.assertIn("明日10時から", page)
        self.assertEqual(self.c.get("/api/state").get_json()["duty"], "off")      # にゃんこ画面の「営業中」表示も切り替える
        self.assertIn("確認を再開してから順番に実行します", page)


if __name__ == "__main__":
    unittest.main()
