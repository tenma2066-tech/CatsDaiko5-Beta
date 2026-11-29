"""対応中（対応可・対応不可を大きく表示する）のテスト。"""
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
        later = admin_ops.duty(now=time.time() + 3 * 3600)          # 時間が来たら自動で対応不可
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
            self.assertNotIn("ただいま対応", self.c.get(path).get_data(as_text=True), path)
        admin_ops.set_duty("on", "<b>すぐ対応</b>")
        for path in ("/", "/nyanko", "/tsum", "/puni"):
            page = self.c.get(path).get_data(as_text=True)
            self.assertIn("🟢 ただいま対応中です", page, path)
        self.assertIn("&lt;b&gt;すぐ対応&lt;/b&gt;", page)          # 文字はエスケープする
        admin_ops.set_duty("off", "明日10時から")
        page = self.c.get("/nyanko").get_data(as_text=True)
        self.assertIn("🔴 ただいま対応時間外です", page)
        self.assertIn("明日10時から", page)
        self.assertNotIn("PayPayのお支払いは、対応を再開してから", page)
        self.assertEqual(self.c.get("/api/state").get_json()["duty"], "off")      # にゃんこ画面の「営業中」表示も切り替える
        P.set_switches({"paypay": True, "kyash": True}, paypay_manual_on=True)   # 手動受け取りのときは一言添える
        self.assertIn("PayPayのお支払いは、対応を再開してから", self.c.get("/nyanko").get_data(as_text=True))

    def test_admin_tab(self):
        c = A.app.test_client()
        self.post(c, "unlock", passcode="pass-1234")
        page = c.get("/admin").get_data(as_text=True)
        self.assertIn('data-sec="duty"', page)
        self.assertIn("表示していません", page)
        page = self.post(c, "duty_set", state="on", message="22時まで", hours="3")
        self.assertIn("対応可にしました", page)
        self.assertIn("🟢 対応可", page)
        self.assertIn("に自動で対応不可になります", page)
        page = self.post(c, "duty_set", state="off", message="", hours="3")
        self.assertIn("🔴 対応不可", page)
        self.assertNotIn("に自動で対応不可になります", page)
        self.assertIn("表示を消しました", self.post(c, "duty_set", state="hide"))
        self.assertIsNone(admin_ops.duty())
        self.assertIn("正しくありません", self.post(c, "duty_set", state="x"))


if __name__ == "__main__":
    unittest.main()
