"""お店を閉じる（SHOP_CLOSED=1。VPS）のテスト。新しい注文・支払いだけ止め、支払い済みの注文の処理は止めない。"""
import unittest
from unittest.mock import patch

import app as A
import site_config

URL = "https://example.com/invite/AbC"   # テスト用（本物の招待URLは書かない＝販売用ソースの検査に引っかかる）


class Closed(unittest.TestCase):
    def setUp(self):
        self.p = [patch.object(site_config, "SHOP_CLOSED", True), patch.object(site_config, "MOVED_URL", URL),
                  patch.dict(A._orders, {}, clear=True), patch.object(A, "_persist_orders")]
        for x in self.p:
            x.start()
        self.c = A.app.test_client()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()

    def test_every_shop_page_is_the_moved_page(self):
        for path in A.PAGE_SHOP:
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            html = r.get_data(as_text=True)
            self.assertIn(f'href="{URL}"', html, path)
            self.assertIn("受け付けは終了しました", html, path)
            self.assertNotIn("gamecard", html, path)           # お店のメニューは出ない
            self.assertNotIn('id="tn-moved-x"', html, path)    # ポップアップは重ねない
            self.assertNotIn("<script", html, path)

    def test_new_orders_are_refused(self):
        for path in A._CLOSED_POSTS:
            r = self.c.post(path, json={})
            self.assertEqual(r.status_code, 410, path)
            self.assertEqual(r.get_json()["code"], "moved", path)

    def test_only_new_payments_are_refused(self):
        A._orders["U1"] = {"owner": "x", "state": "unpaid", "amount": 100, "created": A.time.time()}
        A._orders["H1"] = {"owner": "x", "state": "hold", "amount": 100, "created": A.time.time()}
        for kind in ("pay", "billing"):
            self.assertEqual(self.c.post(f"/api/orders/U1/{kind}", json={}).status_code, 410)       # 未払いの新しい支払い
            self.assertNotEqual(self.c.post(f"/api/orders/H1/{kind}", json={}).status_code, 410)    # 保留の確認は通す

    def test_other_things_keep_working(self):
        self.assertEqual(self.c.get("/health").status_code, 200)
        self.assertNotEqual(self.c.get("/admin").status_code, 410)
        self.assertEqual(self.c.get("/status/nonexistent").status_code, 404)    # 実行中の状況は見られる（無いので404）
        self.assertNotEqual(self.c.post("/api/reviews", json={}).status_code, 410)   # 実績は結果の受け渡しに使う

    def test_background_jobs_start_before_closing(self):
        """閉店の判定は、支払い済み注文の自動確認などを起動する _ensure_cleanup より後でないといけない。"""
        names = [f.__name__ for f in A.app.before_request_funcs[None]]
        self.assertLess(names.index("_ensure_cleanup"), names.index("_shop_closed"))

    def test_open_shop_is_unchanged(self):
        with patch.object(site_config, "SHOP_CLOSED", False):
            html = self.c.get("/").get_data(as_text=True)
            self.assertIn("gamecard", html)
            self.assertNotEqual(self.c.post("/run", json={}).status_code, 410)

    def test_env(self):
        import importlib
        import os
        try:
            with patch.dict(os.environ, {"SHOP_CLOSED": "1"}):
                self.assertTrue(importlib.reload(site_config).SHOP_CLOSED)
            with patch.dict(os.environ, {"SHOP_CLOSED": ""}):
                self.assertFalse(importlib.reload(site_config).SHOP_CLOSED)   # 既定は営業
        finally:
            importlib.reload(site_config)
            for x in self.p[:2]:   # reload で消えた差し替えを戻す
                x.stop()
                x.start()


if __name__ == "__main__":
    unittest.main()
