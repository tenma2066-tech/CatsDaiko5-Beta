"""2026-12-10：お店とサーバー主の PayPay を切りかえて操作するとき、送金の上限は口座ごとに数える。"""
import os
import tempfile
import unittest

import paypay_gateway as G
from discord_free import ppops
from discord_free import support as S


class PerAccountLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = S.Settings(os.path.join(self.tmp.name, "s.json"))
        self.s.set("pp_limits", {"once": 5000, "day": 6000})

    def tearDown(self):
        self.tmp.cleanup()

    def test_limits_are_per_account(self):
        rid, why = ppops.reserve(self.s, "link", 5000)                      # お店の口座で 5,000円
        self.assertTrue(rid and not why)
        self.assertIn("今日の上限", ppops.check_limit(self.s, 2000))       # お店はあと 1,000円まで
        with G.use_account("vp:5"):
            self.assertEqual(ppops.spent_today(self.s), 0)                   # サーバー主の口座は別に数える
            rid2, why2 = ppops.reserve(self.s, "link", 5000)
            self.assertTrue(rid2 and not why2)
            self.assertEqual(ppops.spent_today(self.s), 5000)
        self.assertEqual(ppops.spent_today(self.s), 5000)                    # お店の分はお店の分だけ
        self.s.set("pp_spent", self.s.get("pp_spent") + [{"id": "old", "day": ppops._day(__import__("time").time()), "kind": "send", "yen": 100, "status": "done"}])
        self.assertEqual(ppops.spent_today(self.s), 5100)                    # 口座の印が無い古い記録はお店の分


if __name__ == "__main__":
    unittest.main()
