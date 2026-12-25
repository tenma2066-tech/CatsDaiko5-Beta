"""X自動化のアップデート（2026-12-07）：お店の出来事の自動投稿・X限定クーポン・招待リンク。
X と Claude にはつながない（偽の相手）。言い換えは test_xbot_ai.py、見回りは test_xbot_checks.py、DM は test_xbot_dm.py。"""
import asyncio
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
import site_config
from discord_free import core
from discord_free import support as S
from discord_free import xbotmac as X
from discord_free import xpromo

U1, OWNER = 111111111111111111, 333333333333333333


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.dict(os.environ, {"XBOT_DATA_DIR": str(Path(self.tmp.name) / "x"), "ANTHROPIC_API_KEY": "test"}),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")]
        for x in self.p:
            x.start()
        self.store, self.ai, self.w = X.load("store"), X.load("ai"), X.load("worker")
        X.load("store")
        with self.store.db():
            pass

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()


class Coupon(Base):
    def setUp(self):
        super().setUp()
        self.settings = S.Settings(os.path.join(self.tmp.name, "s.json"))

    def test_shared_code_becomes_personal_once(self):
        c = xpromo.coupon_create(self.settings, 30)
        self.assertTrue(c["code"].startswith("XC-"))
        self.assertTrue(xpromo.is_shared(self.settings, c["code"].lower()))
        mine, err = xpromo.claim(self.settings, U1)
        self.assertEqual(err, "")
        self.assertTrue(mine.startswith("XU-"))
        self.assertEqual(G.coupon_kind(mine), "x5")
        again, err = xpromo.claim(self.settings, U1)
        self.assertEqual(again, mine)                                                 # まだ使っていなければ同じものを返す
        self.assertTrue(G.coupon_consume(mine, "ORDER1"))
        _none, err = xpromo.claim(self.settings, U1)
        self.assertIn("1人1回", err)                                                  # 使ったら2枚目は無い
        st = xpromo.coupon_stats(self.settings)
        self.assertEqual((st["claims"], st["used"]), (1, 1))
        xpromo.coupon_stop(self.settings)
        _none, err = xpromo.claim(self.settings, 222)
        self.assertIn("もう使えません", err)
        with self.assertRaises(ValueError):
            xpromo.coupon_create(self.settings, 0)

    def test_post_texts(self):
        c = xpromo.coupon_create(self.settings, 30)
        t = xpromo.coupon_post_text(c, "https://inv.example/abc")
        self.assertIn(c["code"], t)
        self.assertIn("5%引き", t)
        self.assertIn("https://inv.example/abc", t)
        self.assertIn("#TNSHOP実績", xpromo.review_text("★★★★★", 5, "良かった", "たろう（@taro）", "猫缶", "2026/12/07 10:00"))
        self.assertIn("たろう（@taro）", xpromo.review_text("★★★★★", 5, "良かった", "たろう（@taro）", "猫缶", "x"))   # 名前は Discord と同じ
        self.assertIn("一時停止", xpromo.pause_text(["🐱 にゃんこ大戦争"]))
        self.assertIn("再開", xpromo.pause_text([]))


class CouponThroughApp(unittest.TestCase):
    """お店の本体：X限定の個別クーポン（x5）で 5%引きになる（最低金額なし）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True),
                  patch.dict(A._hits, {}, clear=True), patch.object(A, "_persist_orders"),
                  patch.object(site_config, "REVIEWS_ENABLED", False),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_five_percent(self):
        code, _ = G.coupon_issue_kind("x5", 30, "xcoupon:XC-TEST")
        body = core.with_coupon(core.nyanko_body(list(A.ITEMS[:8]), [], [], "abcdefghi", "1234"), code)
        q = self.free.quote(U1, body)
        self.assertTrue(q.order, q.error)
        self.assertEqual(q.amount, 200 * 95 // 100)                                   # 8件×25円＝200円 → 5%引き
        q2 = self.free.quote(222, body)
        self.assertFalse(q2.order)                                                    # 同じ個別コードは、ほかの注文で使えない


class BotHooks(Base):
    def test_coupon_apply_exchanges_shared_code(self):
        from discord_free import bot as B
        settings = S.Settings(os.path.join(self.tmp.name, "s.json"))
        c = xpromo.coupon_create(settings, 30)
        bot = SimpleNamespace(settings=settings, wallet=SimpleNamespace(add=lambda uid, codes: added.extend(codes)),
                              free=SimpleNamespace(quote=lambda uid, body: core.Quote(False, error="テスト")))
        added = []
        ia = SimpleNamespace(user=SimpleNamespace(id=U1), followup=SimpleNamespace(send=AsyncMock()))
        seen = {}
        with patch.object(B.core, "with_coupon", side_effect=lambda body, code: seen.setdefault("code", code) and body), \
                patch.object(B, "PayView", lambda *a, **k: None):
            asyncio.run(B.coupon_apply(bot, ia, "ORD", 300, {"x": 1}, c["code"]))
        self.assertTrue(seen["code"].startswith("XU-"))                               # お店には個別コードで頼む
        self.assertEqual(added, [seen["code"]])                                       # 👤 マイページにも入る

    def test_queue_shop_post_respects_switch(self):
        r = X.queue_shop_post("review", "★★★★★ テスト")
        self.assertEqual(X.post(r["id"])["source"], "shop:review")
        X.set_shop("review", False)
        self.assertIsNone(X.queue_shop_post("review", "★★★★★ テスト"))
        with self.assertRaises(ValueError):
            X.set_shop("nope", True)

    def test_news_and_pause_ops_post_to_x(self):
        from discord_free import opsreg
        bot = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")), news_channel_ids=lambda: [1],
                              news_post=AsyncMock(return_value=1), x_shop_post=AsyncMock(), x_invite_url=lambda: "")
        asyncio.run(opsreg.REG["news_add"].run(bot, {"title": "新メニュー", "body": "イベステ"}))
        self.assertEqual(bot.x_shop_post.await_args.args[0], "news")
        self.assertIn("新メニュー", bot.x_shop_post.await_args.args[1])
        import admin_ops
        with patch.object(admin_ops, "set_paused"), patch.object(admin_ops, "paused_shop", return_value=False), \
                patch.object(admin_ops, "paused_menus", return_value=[]), patch.object(admin_ops, "paused_message", return_value=""):
            asyncio.run(opsreg.REG["pause_set"].run(bot, {"game": "nyanko", "state": "stop"}))
        self.assertEqual(bot.x_shop_post.await_args.args[0], "pause")

    def test_panel_buttons_and_texts(self):
        from discord_free import admin
        v = admin.VIEWS["xbot"]()
        for c in v.children:
            self.assertIn("x_" + c.custom_id.split(":")[-1], admin.ACTIONS)
        self.assertLessEqual(max(c.row for c in v.children), 4)
        with patch.object(X, "worker_pid", return_value=1):
            self.assertIn("シャドウバン", X.panel_text(True))
        self.assertIn("お店の自動投稿", X.panel_text(True))
        self.assertTrue(X.worth_notifying({"kind": "shadow", "level": "error"}))
        self.assertFalse(X.worth_notifying({"kind": "mention", "level": "info"}))
        self.assertIn("check_mentions", X.REQUESTS)


if __name__ == "__main__":
    unittest.main()


