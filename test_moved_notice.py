"""お店の移転のお知らせ（帯＋ポップアップ）のテスト。"""
import unittest
from unittest.mock import patch

import app as A
import site_config

URL = "https://example.com/invite/AbC"   # テスト用（本物の招待URLはここに書かない＝販売用コピーの検査に引っかかる）


class MovedNotice(unittest.TestCase):
    def setUp(self):
        self.c = A.app.test_client()
        self.p = patch.object(site_config, "MOVED_URL", URL)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_shown_on_every_shop_page_with_link(self):
        for path in ("/", "/nyanko", "/tsum", "/puni", "/ticket", "/support"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            html = r.get_data(as_text=True)
            self.assertIn(f'href="{URL}"', html, path)                  # 押せるリンク
            self.assertIn("tn-moved-bar", html, path)                    # いちばん上の帯
            self.assertIn('id="tn-moved-x"', html, path)                 # 閉じられるポップアップ
            self.assertIn("Discord でご注文を受け付けます", html, path)
            self.assertNotIn("無料です", html, path)                      # 無料の案内は出さない（2026-12-01 オーナーの指示）
            self.assertLess(html.index("tn-moved-bar"), html.index("</body>"))
            self.assertNotIn("<script>", html.split("tn-moved-bar", 1)[1].split("</style>", 1)[0])   # スクリプトは使わない

    def test_not_on_api_or_admin(self):
        self.assertNotIn("tn-moved", self.c.get("/health").get_data(as_text=True))
        self.assertNotIn("tn-moved", self.c.get("/api/state").get_data(as_text=True))

    def test_off_and_bad_urls_hide_it(self):
        for bad in ("", "javascript:alert(1)", "http://example.com/x", 'https://x.example/"><script>'):
            with patch.object(site_config, "MOVED_URL", bad):
                self.assertEqual(A._moved_notice(), "", bad)

    def test_text_is_escaped(self):
        with patch.object(site_config, "MOVED_TITLE", "<b>移行</b>"), patch.object(site_config, "MOVED_BODY", "1行目\n<i>2</i>"):
            html = A._moved_notice()
        self.assertIn("&lt;b&gt;移行&lt;/b&gt;", html)
        self.assertNotIn("<b>移行", html)
        self.assertIn("1行目<br>&lt;i&gt;2&lt;/i&gt;", html)

    def test_env_off(self):
        import importlib
        import os
        self.p.stop()
        try:
            with patch.dict(os.environ, {"MOVED_URL": "off"}):
                self.assertEqual(importlib.reload(site_config).MOVED_URL, "")
            with patch.dict(os.environ, {"MOVED_URL": URL}):
                self.assertEqual(importlib.reload(site_config).MOVED_URL, URL)
        finally:
            importlib.reload(site_config)
            self.p.start()
        self.assertTrue(site_config.MOVED_URL.startswith("https://"))   # 既定でお知らせが出る


if __name__ == "__main__":
    unittest.main()
