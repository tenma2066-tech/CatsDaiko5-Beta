"""VPS の新しい管理画面（admin_v2.py）と、Mac とのやり取り（admin_link.py）のテスト。"""
import json
import os
import re
import tempfile
import time
import unittest
from unittest.mock import patch

import admin_link as L
import app as A
import mac_watch

TOKEN = "t" * 40
CATALOG = [
    {"name": "sales", "label": "💰 売上", "group": "orders", "group_label": "📋 注文・売上", "kind": "view", "auth": False, "args": []},
    {"name": "pause_set", "label": "⏸ 受付の停止・再開", "group": "orders", "group_label": "📋 注文・売上", "kind": "change", "auth": False,
     "args": [{"name": "game", "label": "ゲーム", "kind": "choice", "required": True, "choices": [["tsum", "ツム"]], "lo": None, "hi": None},
              {"name": "state", "label": "どうする", "kind": "choice", "required": True, "choices": [["stop", "止める"]], "lo": None, "hi": None}]},
    {"name": "pp_send", "label": "👤 PayPay ID に送金", "group": "paypay", "group_label": "🟥 PayPay", "kind": "money", "auth": True,
     "args": [{"name": "paypay_id", "label": "相手", "kind": "text", "required": True, "choices": [], "lo": None, "hi": None},
              {"name": "yen", "label": "金額", "kind": "int", "required": True, "choices": [], "lo": 1, "hi": 1000000}]},
    {"name": "pp_login_start", "label": "🔑 ログイン", "group": "paypay", "group_label": "🟥 PayPay", "kind": "change", "auth": True,
     "args": [{"name": "password", "label": "パスワード", "kind": "text", "required": True, "choices": [], "lo": None, "hi": None}]},
]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name, "MAC_LINK_TOKEN": TOKEN}),
                        patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.dict(A._fail, {}, clear=True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _mac_sends(self, **kw):
        return L.receive({"v": 1, "on": True, "catalog": CATALOG, "catalog_hash": "h", **kw})


class Link(Base):
    def test_signature_matches_mac_side(self):
        # Mac 側（discord-free の vpslink.sign）と同じ値になること。両方のテストに同じ例を置いている。
        c = {"id": "abc", "op": "pp_send", "args": {"paypay_id": "tanaka", "yen": "300"}, "ts": 1700000000.0, "pin": "1234", "code": "567890"}
        self.assertEqual(L.sign(TOKEN, c), "189e10b8955d41310f2e9d45aa3b66c0c9415c69bd0a55c88048fbe9f0d3b75c")

    def test_enqueue_checks_and_hides_secrets(self):
        self.assertIn("一覧", L.enqueue("sales", {})[1])                         # 一覧がまだ届いていない
        self._mac_sends()
        cid, err = L.enqueue("pp_send", {"paypay_id": "tanaka", "yen": "300", "extra": "x"}, pin="1234", code="567890")
        self.assertEqual(err, "")
        out = L.receive({"on": True})["commands"]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["args"], {"paypay_id": "tanaka", "yen": "300"})  # 一覧に無い引数は送らない
        self.assertEqual(out[0]["sig"], L.sign(TOKEN, out[0]))
        self.assertEqual((out[0]["pin"], out[0]["code"]), ("1234", "567890"))
        pub = L.command(cid)
        self.assertNotIn("pin", pub)                                             # 画面には暗証番号・6桁・署名を出さない
        self.assertNotIn("sig", pub)
        cid2, _ = L.enqueue("sales", {}, pin="1234", code="567890")
        self.assertEqual([c for c in L.receive({})["commands"] if c["id"] == cid2][0]["pin"], "")   # 二段構えの要らない操作には送らない
        cid3, _ = L.enqueue("pp_login_start", {"password": "himitsu"}, pin="1", code="2")
        self.assertIn("＊＊＊", L.command(cid3)["shown"])                          # 履歴にパスワードを出さない
        self.assertNotIn("himitsu", L.command(cid3)["shown"])
        with patch.dict(os.environ, {"MAC_LINK_TOKEN": "short"}):
            self.assertIn("合言葉", L.enqueue("sales", {})[1])

    def test_ack_results_and_expiry(self):
        self._mac_sends()
        cid, _ = L.enqueue("pp_send", {"paypay_id": "a", "yen": "1"}, pin="1234", code="567890")
        self.assertEqual(len(L.receive({})["commands"]), 1)
        self.assertEqual(len(L.receive({})["commands"]), 1)                      # ack が来るまで送り直す
        L.receive({"ack": [cid]})
        self.assertEqual(L.command(cid)["status"], "running")
        self.assertEqual(L.receive({})["commands"], [])
        raw = [x for x in L._read("cmds.json", []) if x["id"] == cid][0]
        self.assertEqual((raw["pin"], raw["code"]), ("", ""))                     # 受け取られたら秘密を消す
        res = L.receive({"results": [{"id": cid, "ok": True, "title": "送金", "text": "送りました"}]})
        self.assertEqual(res["results_ok"], [cid])                                # 受け取ったと Mac に返す
        self.assertEqual((L.command(cid)["status"], L.command(cid)["result"]), ("done", "送りました"))
        old, _ = L.enqueue("sales", {}, now=time.time() - L.CMD_TTL - 5)
        L.receive({})
        self.assertEqual(L.command(old)["status"], "lost")                        # 10分届かなければ取り消し

    def test_secret_args_cleared_and_results_expire(self):
        """届けたあとは引数（パスワード等）を消す。結果の本文は30分で消す。以前の版の古い記録も消える（2026-12-06）。"""
        self._mac_sends()
        cid, _ = L.enqueue("pp_login_start", {"password": "himitsu"}, pin="1", code="2")
        out = L.receive({})["commands"]
        self.assertEqual(out[0]["args"], {"password": "himitsu"})               # 届けるまでは送る
        L.receive({"ack": [cid]})
        raw = [x for x in L._read("cmds.json", []) if x["id"] == cid][0]
        self.assertEqual(raw["args"], {})                                        # 受け取られたら引数も消す
        self.assertNotIn("himitsu", json.dumps(L._read("cmds.json", []), ensure_ascii=False))
        L.receive({"results": [{"id": cid, "ok": True, "title": "ログイン", "text": "秘密っぽい結果"}]})
        self.assertEqual(L.command(cid)["result"], "秘密っぽい結果")
        L.receive({}, now=time.time() + L.RESULT_TTL + 5)
        self.assertEqual(L.command(cid)["result"], "（表示期限切れ）")            # 30分で本文を消す
        self.assertEqual(L.command(cid)["ok"], True)                              # 成否は残す
        # 以前の版で残っていた古い記録（running なのに args が残っている）も消える
        cmds = L._read("cmds.json", [])
        cmds.append({"id": "old1", "op": "pp_login_start", "args": {"password": "oldpw"}, "status": "running", "ts": 1.0,
                     "pin": "9", "code": "9", "label": "x", "shown": ""})
        L._write("cmds.json", cmds)
        L.receive({})
        self.assertNotIn("oldpw", json.dumps(L._read("cmds.json", []), ensure_ascii=False))

    def test_secrets_expire_even_when_mac_is_offline(self):
        """Mac が heartbeat を送ってこなくても、画面を開けば 10分で取り消し・秘密を消す（2026-12-06 レビュー）。"""
        self._mac_sends()
        cid, _ = L.enqueue("pp_login_start", {"password": "offlinepw"}, pin="1", code="2", now=time.time() - L.CMD_TTL - 5)
        self.assertEqual(L.command(cid)["status"], "lost")                       # receive を呼ばずに、見るだけで期限切れに
        self.assertNotIn("offlinepw", json.dumps(L._read("cmds.json", []), ensure_ascii=False))

    def test_shown_masks_new_secret_args(self):
        o = {"args": [{"name": "request_token", "label": "連携トークン"}, {"name": "email", "label": "メール"},
                      {"name": "code", "label": "数字コード"}, {"name": "yen", "label": "金額"}]}
        shown = L._shown(o, {"request_token": "eyJSECRET", "email": "a@b.co", "code": "1234", "yen": "300"})
        for secret in ("eyJSECRET", "a@b.co", "1234"):
            self.assertNotIn(secret, shown)
        self.assertIn("300", shown)

    def test_mac_watch_passes_admin_through(self):
        self._mac_sends()
        L.enqueue("sales", {})
        with patch.object(mac_watch, "_emergency_running", return_value=False), patch.object(mac_watch, "_emergency_stop"):
            res = mac_watch.heartbeat({"bot": "ok", "admin": {"on": True, "sales": {"at": 1.0, "days": {}, "orders": []}}})
        self.assertEqual(len(res["admin"]["commands"]), 1)
        self.assertNotIn("admin", mac_watch.state().get("info", {}))              # 200文字に切る「状態」には入れない
        self.assertEqual(L.cache()["sales"]["at"], 1.0)

    def test_sales_view(self):
        today = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))
        self._mac_sends(sales={"at": 5.0, "days": {today: {"yen": 1200, "paid": 1, "free": 2, "shop": {"ツム": 1200}, "method": {"Kyash": 1200}}},
                               "orders": [{"order": "A1", "at": time.time(), "amount": 1200, "sender": "たなか", "method": "Kyash"}]})
        v = L.sales_view()
        self.assertEqual((v["today"]["yen"], v["week"]["yen"], v["month"]["paid"]), (1200, 1200, 1))
        self.assertEqual(v["orders"][0]["sender"], "たなか")


class Page(Base):
    def _login(self):
        c = A.app.test_client()
        c.get("/admin")
        with c.session_transaction() as s:
            csrf = s["admin_csrf"]
        c.post("/admin", data={"csrf": csrf, "action": "unlock", "passcode": "pass-1234"})
        with c.session_transaction() as s:   # ログインすると合言葉（CSRF）は作り直される
            self.assertNotEqual(s["admin_csrf"], csrf)
            return c, s["admin_csrf"]

    def test_login_required_and_csrf(self):
        c = A.app.test_client()
        r = c.get("/admin")
        self.assertIn("管理者パスコード", r.get_data(as_text=True))
        self.assertEqual(c.get("/admin/sales.csv").status_code, 403)
        self.assertEqual(c.post("/admin", data={"action": "op", "op": "sales"}).status_code, 403)   # 合言葉（CSRF）が無い
        c2, csrf = self._login()
        with c2.session_transaction() as s:
            self.assertTrue(s.get("admin"))

    def test_pages_and_op_flow(self):
        today = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))
        self._mac_sends(sales={"at": time.time(), "days": {today: {"yen": 1200, "paid": 1, "free": 0, "shop": {}, "method": {}}},
                               "orders": [{"order": "ORD-1", "at": time.time(), "amount": 1200, "shop": "ツム", "summary": "コイン",
                                           "method": "Kyash", "sender": "たなか", "state": "done", "state_ja": "完了"}]})
        c, csrf = self._login()
        html = c.get("/admin?tab=sales").get_data(as_text=True)
        self.assertIn("ORD-1", html)
        self.assertIn("たなか", html)                                              # 注文番号と送金者
        self.assertIn("つながっています", html)
        ops = c.get("/admin?tab=ops").get_data(as_text=True)
        self.assertIn("PayPay ID に送金", ops)
        self.assertIn('name="pin"', ops)                                         # 二段構えの欄
        nonce = re.search(r'<script nonce="([^"]+)"', ops)
        self.assertIsNotNone(nonce)                                              # CSP のため nonce つきのスクリプトだけ
        r = c.post("/admin", data={"csrf": csrf, "action": "op", "op": "pause_set", "arg_game": "tsum", "arg_state": "stop"})
        self.assertIn("tab=log&cmd=", r.headers["Location"])
        cid = r.headers["Location"].split("cmd=")[1]
        self.assertEqual(c.get(f"/admin/api/cmd/{cid}").get_json()["status"], "queued")
        L.receive({"ack": [cid], "results": [{"id": cid, "ok": True, "title": "受付", "text": "ツムツム：停止中"}]})
        log = c.get("/admin?tab=log").get_data(as_text=True)
        self.assertIn("ツムツム：停止中", log)
        csv = c.get("/admin/sales.csv")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("ORD-1", csv.get_data(as_text=True))
        self.assertIn("たなか", csv.get_data(as_text=True))

    def test_old_path_redirects(self):
        r = A.app.test_client().get("/admin2?tab=sales")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/admin?tab=sales"))   # 1回目のブックマークも使える

    def test_mac_off_message(self):
        L.receive({"on": False})
        c, _ = self._login()
        self.assertIn("オフ", c.get("/admin").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
