"""🤝 取引（deals.py / deals_web.py）のテスト。お金は動かない。コードは暗号化保存・相手リンクは鍵つき。"""
import os
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import app as A
import deals


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name, "MAC_LINK_TOKEN": "m" * 40,
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()}),
                  patch.object(deals, "_FILE", os.path.join(self.tmp.name, "deals.json")),
                  patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.dict(A._hits, {}, clear=True)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()


class Store(Base):
    def test_full_flow(self):
        d = deals.create(note="テスト取引")
        self.assertTrue(d["id"] and d["key"])
        self.assertEqual(deals.owner_view(d["id"])["state"], "open")
        # 鍵が違えば見えない
        self.assertIsNone(deals.seller_view(d["id"], "wrong"))
        self.assertFalse(deals.seller_ok(d["id"], "wrong"))
        self.assertTrue(deals.seller_ok(d["id"], d["key"]))
        # まだ ready でないので払えない
        with self.assertRaises(ValueError):
            deals.mark_paid(d["id"])
        # 相手が入力
        r = deals.seller_submit(d["id"], d["key"], 1500, "https://qr.paypay.ne.jp/xxx", "ACCOUNT-SECRET-123")
        self.assertEqual((r["state"], r["price"], r["has_code"]), ("ready", 1500, True))
        self.assertNotIn("code", r)                                 # 相手ビューにコードは出さない
        # 2回目の入力は拒否
        with self.assertRaises(ValueError):
            deals.seller_submit(d["id"], d["key"], 999, "", "OTHER")
        # 自分が払った → コードが出る
        paid = deals.mark_paid(d["id"])
        self.assertEqual(paid["state"], "done")
        self.assertEqual(paid["code"], "ACCOUNT-SECRET-123")
        self.assertEqual(deals.mark_paid(d["id"])["code"], "ACCOUNT-SECRET-123")   # done でももう一度見られる

    def test_code_encrypted_on_disk(self):
        d = deals.create()
        deals.seller_submit(d["id"], d["key"], 500, "", "PLAINSECRET")
        with open(deals._FILE, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("PLAINSECRET", raw)                        # 平文で保存しない
        self.assertIn("ready", raw)

    def test_validation_and_void(self):
        d = deals.create()
        for bad in [(0, "x"), (deals.PRICE_MAX + 1, "x"), (100, "")]:
            with self.assertRaises(ValueError):
                deals.seller_submit(d["id"], d["key"], bad[0], "", bad[1])
        self.assertTrue(deals.void(d["id"]))
        self.assertEqual(deals.owner_view(d["id"])["state"], "void")
        with self.assertRaises(ValueError):                         # 取り消し後は入力できない
            deals.seller_submit(d["id"], d["key"], 100, "", "x")
        d2 = deals.create()
        deals.seller_submit(d2["id"], d2["key"], 100, "", "x")
        deals.mark_paid(d2["id"])
        self.assertFalse(deals.void(d2["id"]))                      # 受け取り済みは取り消せない


class Web(Base):
    def _login(self):
        c = A.app.test_client()
        c.get("/admin")
        with c.session_transaction() as s:
            csrf = s["admin_csrf"]
        c.post("/admin", data={"csrf": csrf, "action": "unlock", "passcode": "pass-1234"})
        with c.session_transaction() as s:
            return c, s["admin_csrf"]

    def test_admin_requires_login(self):
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/deals").status_code, 302)    # 未ログインは管理画面へ
        self.assertEqual(c.post("/admin/deals/new", data={}).status_code, 302)

    def test_seller_page_key_gated_and_submit(self):
        d = deals.create()
        anon = A.app.test_client()
        self.assertEqual(anon.get(f"/deal/{d['id']}").status_code, 404)             # 鍵なし
        self.assertEqual(anon.get(f"/deal/{d['id']}?k=wrong").status_code, 404)      # 鍵ちがい
        ok = anon.get(f"/deal/{d['id']}?k={d['key']}")
        self.assertEqual(ok.status_code, 200)
        self.assertIn("価格", ok.get_data(as_text=True))
        r = anon.post(f"/deal/{d['id']}?k={d['key']}", data={"price": "1500", "pay_to": "pp", "code": "SELLERCODE"})
        self.assertIn("送信しました", r.get_data(as_text=True))
        self.assertNotIn("SELLERCODE", r.get_data(as_text=True))                    # 相手にコードは返さない
        self.assertEqual(deals.owner_view(d["id"])["state"], "ready")

    def test_seller_page_rate_limited(self):
        d = deals.create()
        c = A.app.test_client()
        codes = [c.get(f"/deal/{d['id']}?k=wrong").status_code for _ in range(31)]
        self.assertEqual(codes[:30], [404] * 30)                                  # 鍵まちがいは 404
        self.assertEqual(codes[30], 429)                                          # 30回を超えたら止める

    def test_admin_create_and_reveal(self):
        c, csrf = self._login()
        c.post("/admin/deals/new", data={"csrf": csrf, "note": "n"})
        did = deals.listing()[0]["id"]
        # 相手が入力
        key = deals._load()[did]["key"]
        deals.seller_submit(did, key, 800, "pp", "REVEALME")
        # CSRF なしは不可
        self.assertEqual(c.post(f"/admin/deals/{did}/paid", data={}).status_code, 302)
        self.assertEqual(deals.owner_view(did)["state"], "ready")
        # 払った → コード表示（Cookie には入れず、?show= でサーバーから読む）
        r = c.post(f"/admin/deals/{did}/paid", data={"csrf": csrf})
        self.assertIn(f"/admin/deals?show={did}", r.headers["Location"])
        self.assertEqual(deals.owner_view(did)["state"], "done")
        with c.session_transaction() as sess:
            self.assertNotIn("REVEALME", str(dict(sess)))                            # コードは Cookie に入らない
        page = c.get(f"/admin/deals?show={did}")
        self.assertIn("REVEALME", page.get_data(as_text=True))                       # 自分には出る
        self.assertEqual(page.headers.get("Cache-Control"), "no-store")
        anon = A.app.test_client()
        self.assertNotIn("REVEALME", anon.get(f"/admin/deals?show={did}").get_data(as_text=True))   # 未ログインは見えない
        # 作成直後のリンクも、Cookie に鍵を入れずに表示できる
        c.post("/admin/deals/new", data={"csrf": csrf, "note": "n2"})
        with c.session_transaction() as sess:
            new_id = sess.get("deal_new")
        self.assertIsInstance(new_id, str)
        self.assertIn(deals._load()[new_id]["key"], c.get("/admin/deals").get_data(as_text=True))


class MacApi(Base):
    H = {"X-Mac-Token": "m" * 40}

    def test_needs_token(self):
        c = A.app.test_client()
        self.assertEqual(c.post("/api/mac/deals", json={"action": "list"}).status_code, 404)

    def test_list_and_reveal_over_mac_token(self):
        d = deals.create()
        deals.seller_submit(d["id"], d["key"], 1200, "pp", "MACSECRET")
        c = A.app.test_client()
        j = c.post("/api/mac/deals", json={"action": "list"}, headers=self.H).get_json()
        self.assertTrue(j["ok"])
        row = next(r for r in j["deals"] if r["id"] == d["id"])
        self.assertEqual((row["state"], row["price"], row["has_code"]), ("ready", 1200, True))
        self.assertNotIn("code", row)                                   # 一覧ではコードを出さない
        rv = c.post("/api/mac/deals", json={"action": "reveal", "id": d["id"]}, headers=self.H).get_json()
        self.assertEqual(rv["deal"]["code"], "MACSECRET")               # reveal で払った扱い＋コード
        self.assertEqual(deals.owner_view(d["id"])["state"], "done")
        bad = c.post("/api/mac/deals", json={"action": "reveal", "id": "nope"}, headers=self.H)
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
