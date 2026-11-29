"""Discord 注文の入口（discord_shop.shop）のテスト。本物のお店のアプリを通し、PayPay だけを偽物にする。"""
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
from discord_shop.shop import Shop

U1, U2 = 111111111111111111, 222222222222222222
LINK = "https://pay.paypay.ne.jp/abcDEF123456"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._hits, {}, clear=True),                       # 回数制限の記録もテストごとに空にする
                  patch.object(G, "history_upsert"), patch.object(A, "_persist_orders"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.shop = Shop(A)

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()


class Identity(Base):
    def test_owner_is_stable_and_separate(self):
        self.assertEqual(self.shop.owner_of(U1), self.shop.owner_of(U1))
        self.assertNotEqual(self.shop.owner_of(U1), self.shop.owner_of(U2))
        self.assertTrue(self.shop.owner_of(U1).startswith("dc-"))
        c = self.shop.ticket_once(U1)
        self.assertTrue(c.ok)
        self.assertEqual(A._orders[c.order]["owner"], self.shop.owner_of(U1))      # その人の注文になる
        # 別のユーザーは、その注文を支払えない（持ち主が違う）
        r = self.shop.submit_link(U2, c.order, LINK)
        self.assertEqual(r.kind, "error")

    def test_turnstile_does_not_block_and_rate_limits_are_per_user(self):
        with patch.object(A.human, "enabled", return_value=True):              # 人間確認がオンでも、Discord は通る
            self.assertTrue(self.shop.ticket_once(U1).ok)
        for _ in range(10):                                                    # 1ユーザーの上限（10回/10分）
            self.shop.support(U1, 100)
        self.assertFalse(self.shop.support(U1, 100).ok)
        self.assertTrue(self.shop.support(U2, 100).ok)                         # ほかのユーザーには影響しない


class Products(Base):
    def test_ticket_and_support_amounts_come_from_the_shop(self):
        c = self.shop.ticket_once(U1)
        self.assertEqual((c.ok, c.amount), (True, int(A.PRICES["ticket_once"])))
        s = self.shop.support(U1, 300)
        self.assertEqual((s.ok, s.amount), (True, 300))
        bad = self.shop.support(U1, 1)
        self.assertFalse(bad.ok)
        self.assertIn("円", bad.error)
        p = self.shop.ticket_period(U1, 7)
        self.assertTrue(p.ok)
        self.assertFalse(self.shop.ticket_period(U1, -5).ok)

    def test_maintenance_blocks_orders(self):
        with patch.object(A, "_maint", return_value={"on": True, "message": "", "url": ""}):
            r = self.shop.ticket_once(U1)
        self.assertFalse(r.ok)

    def test_pay_waiting_then_admin_marks_paid_delivers_coupon(self):
        c = self.shop.ticket_once(U1)
        with patch.object(G, "receive_payment", AsyncMock(side_effect=G.PayPayError("manual_wait", "確認中"))):
            r = self.shop.submit_link(U1, c.order, LINK)
        self.assertEqual((r.kind, r.wait), ("waiting", "manual"))
        snap = self.shop.snapshot(c.order)
        self.assertEqual((snap["state"], snap["wait"], snap["owner"]), ("hold", "manual", self.shop.owner_of(U1)))
        self.assertEqual(snap["link_url"], LINK)
        self.shop.mark_paid(c.order)
        done = self.shop.snapshot(c.order)
        self.assertEqual(done["state"], "done")
        self.assertTrue(done["result"]["coupon"])                              # チケットのクーポンが出る
        self.assertEqual(done["product"], "ticket_once")

    def test_pay_success_delivers_immediately(self):
        c = self.shop.support(U1, 200)
        with patch.object(G, "receive_payment", AsyncMock(return_value="ok")):
            r = self.shop.submit_link(U1, c.order, LINK)
        self.assertEqual(r.kind, "done")
        snap = self.shop.snapshot(c.order)
        self.assertEqual(snap["state"], "done")
        self.assertTrue(snap["result"]["coupon"])

    def test_pay_error_message_is_passed_through(self):
        c = self.shop.support(U1, 200)
        with patch.object(G, "receive_payment", AsyncMock(side_effect=G.PayPayError("amount_mismatch", "金額が違います"))):
            r = self.shop.submit_link(U1, c.order, LINK)
        self.assertEqual((r.kind, r.message), ("error", "金額が違います"))
        self.assertEqual(self.shop.snapshot(c.order)["state"], "unpaid")

    def test_source_download_only_for_buyer_after_done(self):
        c = self.shop.source(U1)
        self.assertTrue(c.ok)
        self.assertIsNone(self.shop.download_source(U1, c.order))              # 支払い前は渡さない
        with patch.object(G, "receive_payment", AsyncMock(return_value="ok")):
            self.shop.submit_link(U1, c.order, LINK)
        with patch.object(A.source_pack, "cached", return_value=b"PK\x03\x04zipdata"):
            self.assertEqual(self.shop.download_source(U1, c.order), b"PK\x03\x04zipdata")
            self.assertIsNone(self.shop.download_source(U2, c.order))          # 買った人以外には渡さない

    def test_snapshot_missing_and_stop(self):
        self.assertIsNone(self.shop.snapshot("nope"))
        c = self.shop.support(U1, 100)
        self.shop.stop_order(c.order)
        self.assertEqual(self.shop.snapshot(c.order)["state"], "dead")

    def test_unpaid_orders_are_listed_for_the_user_only(self):
        c = self.shop.support(U1, 100)
        mine = self.shop._client(U1).get("/api/orders/mine").get_json()["orders"]
        other = self.shop._client(U2).get("/api/orders/mine").get_json()["orders"]
        self.assertIn(c.order, [o["order"] for o in mine])
        self.assertNotIn(c.order, [o["order"] for o in other])
        self.assertLess(time.time() - A._orders[c.order]["created"], 60)


if __name__ == "__main__":
    unittest.main()
