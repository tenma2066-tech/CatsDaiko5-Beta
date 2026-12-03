"""管理画面の 🖥 ターミナル（term_link.py・admin_v2.py の /admin/term・/api/mac/term）のテスト。"""
import base64
import os
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import admin_link as L
import app as A
import term_link as T

TOKEN = "t" * 40


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class Relay(unittest.TestCase):
    def setUp(self):
        T._reset()

    def test_output_to_browser_and_input_to_mac(self):
        T.mac_exchange({"sid": "s1", "out": b64(b"hello\r\n"), "alive": True}, wait=0)
        r = T.browser_poll(0, wait=0)
        self.assertEqual((r["sid"], r["alive"], r["next"]), ("s1", True, 1))
        self.assertEqual(base64.b64decode(r["chunks"][0]), b"hello\r\n")
        self.assertEqual(T.browser_poll(1, wait=0)["chunks"], [])                 # 次からは新しいものだけ
        self.assertTrue(T.browser_input("ls -la\r".encode()))
        T.browser_resize(40, 120)
        res = T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)
        self.assertEqual(base64.b64decode(res["in"]), b"ls -la\r")
        self.assertEqual(res["resize"], [40, 120])
        res = T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)
        self.assertEqual((res["in"], res["resize"]), ("", None))                 # 1回渡したら消す

    def test_waiting_mac_gets_input_immediately(self):
        T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)
        got = {}

        def mac():
            t = time.time()
            got["res"] = T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=5)
            got["took"] = time.time() - t
        th = threading.Thread(target=mac)
        th.start()
        time.sleep(0.2)
        T.browser_input(b"a")
        th.join(3)
        self.assertEqual(base64.b64decode(got["res"]["in"]), b"a")
        self.assertLess(got["took"], 2)                                          # 5秒待たずに、すぐ返る

    def test_close_new_session_and_caps(self):
        T.mac_exchange({"sid": "s1", "out": b64(b"x"), "alive": True}, wait=0)
        T.browser_close()
        self.assertTrue(T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)["close"])
        T.mac_exchange({"sid": "s2", "out": b64(b"new"), "alive": True}, wait=0)  # 新しいターミナル → まっさらに
        r = T.browser_poll(0, wait=0)
        self.assertEqual((r["sid"], len(r["chunks"])), ("s2", 1))
        self.assertFalse(T.browser_input(b"y" * (T.IN_MAX + 1)))                  # 入力は上限まで
        for _ in range(5):
            T.mac_exchange({"sid": "s2", "out": b64(b"z" * (T.OUT_KEEP // 2)), "alive": True}, wait=0)
        self.assertLessEqual(T._s["size"], T.OUT_KEEP)                           # 出力も上限まで（古いものから捨てる）
        self.assertTrue(T.browser_poll(0, wait=0)["gap"])
        self.assertFalse(T.status(now=time.time() + T.MAC_ALIVE + 1)["alive"])   # Mac から来なくなったら「閉じている」

    def test_nothing_written_to_disk(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"PAYPAY_DATA_DIR": d}):
            T.mac_exchange({"sid": "s1", "out": b64(b"secret-output"), "alive": True}, wait=0)
            T.browser_input(b"secret-input")
            self.assertEqual(os.listdir(d), [])


class Pages(unittest.TestCase):
    def setUp(self):
        T._reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name, "MAC_LINK_TOKEN": TOKEN}),
                        patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.dict(A._fail, {}, clear=True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _login(self):
        c = A.app.test_client()
        c.get("/admin")
        with c.session_transaction() as s:
            csrf = s["admin_csrf"]
        c.post("/admin", data={"csrf": csrf, "action": "unlock", "passcode": "pass-1234"})
        with c.session_transaction() as s:
            return c, s["admin_csrf"]

    def test_mac_endpoint_needs_token(self):
        c = A.app.test_client()
        self.assertIn(c.post("/api/mac/term", json={"sid": "s", "out": "", "alive": True}).status_code, (403, 404))
        r = c.post("/api/mac/term", json={"sid": "s", "out": b64(b"hi"), "alive": True}, headers={"X-Mac-Token": TOKEN})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(T.status()["sid"], "s")

    def test_browser_endpoints_need_login_and_csrf(self):
        anon = A.app.test_client()
        self.assertEqual(anon.get("/admin/api/term").status_code, 403)
        self.assertEqual(anon.get("/admin/term").status_code, 302)               # ログイン前は管理画面へ
        T.mac_exchange({"sid": "s1", "out": b64(b"prompt$ "), "alive": True}, wait=0)
        c, csrf = self._login()
        with patch.object(T, "BROWSER_WAIT", 0):
            j = c.get("/admin/api/term?since=0").get_json()
        self.assertEqual(base64.b64decode(j["chunks"][0]), b"prompt$ ")
        self.assertEqual(c.post("/admin/api/term/in", json={"data": "x"}).status_code, 403)   # 合言葉（CSRF）が無い
        self.assertTrue(c.post("/admin/api/term/in", json={"data": "ls\r"}, headers={"X-CSRF": csrf}).get_json()["ok"])
        self.assertTrue(c.post("/admin/api/term/resize", json={"rows": 30, "cols": 90}, headers={"X-CSRF": csrf}).get_json()["ok"])
        res = T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)
        self.assertEqual((base64.b64decode(res["in"]), res["resize"]), (b"ls\r", [30, 90]))
        c.post("/admin/api/term/close", headers={"X-CSRF": csrf})
        self.assertTrue(T.mac_exchange({"sid": "s1", "out": "", "alive": True}, wait=0)["close"])

    def test_page_and_open_request(self):
        L.receive({"on": True, "catalog": [{"name": "con_web_open", "label": "🖥 ターミナルを開く", "group": "console",
                                            "group_label": "🖥 遠隔操作", "kind": "console", "auth": True,
                                            "args": [{"name": "rows", "label": "行", "kind": "int", "required": False, "choices": []},
                                                     {"name": "cols", "label": "列", "kind": "int", "required": False, "choices": []}]}]})
        c, csrf = self._login()
        html = c.get("/admin/term").get_data(as_text=True)
        self.assertIn("/static/vendor/xterm/xterm.js", html)
        self.assertNotIn("onclick=", html)                                       # CSP：HTML にスクリプトを書かない
        self.assertFalse(re.search(r"<script(?![^>]*src=)[^>]*>", html))          # 中身のある script タグも無い
        r = c.post("/admin", data={"csrf": csrf, "action": "term_open", "rows": "999", "cols": "80", "pin": "1234", "code": "123456"})
        self.assertIn("/admin/term?cmd=", r.headers["Location"])
        sent = L.receive({"on": True})["commands"][0]
        self.assertEqual((sent["op"], sent["args"]), ("con_web_open", {"rows": "200", "cols": "80"}))   # 大きさは上限に丸める
        self.assertEqual((sent["pin"], sent["code"]), ("1234", "123456"))        # 二段構えは Mac で確かめる
        self.assertEqual(c.get("/static/vendor/xterm/xterm.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
