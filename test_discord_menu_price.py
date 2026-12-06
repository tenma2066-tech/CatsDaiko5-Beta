"""プルダウンの各メニューの下に出す値段が、実際の注文の金額と同じか（2026-12-07）。"""
import unittest
from unittest.mock import patch

import app as A
import pricing
import puni_service
from discord_free import bot as B
from discord_free import core


class MenuPrice(unittest.TestCase):
    def test_nyanko_matches_order_amount(self):
        for k in A.ITEMS + A.SUBS + A.OTHERS:
            items = [k] if k in A.ITEMS else []
            subs = [k] if k in A.SUBS else []
            others = [k] if k in A.OTHERS else []
            want = pricing.compute_amount(items, subs, others, {}, [], False, False)[0]
            self.assertEqual(core.menu_price("nyanko", k), f"{want:,}円", k)

    def test_tsum_matches_order_amount(self):
        for k in core.TSUM_MENUS:
            want = pricing.compute_tsum_amount([k])[0]
            self.assertEqual(core.menu_price("tsum", k), f"{want:,}円", k)

    def test_puni_shows_unit(self):
        for k in core.PUNI_MENUS:
            pk = puni_service.MENUS[k]["price"]
            self.assertTrue(core.menu_price("puni", k).startswith(f"{pricing.PRICES[pk]:,}円"), k)
        self.assertIn("10周ごと", core.menu_price("puni", "puni_farm"))
        self.assertIn("1時間ごと", core.menu_price("puni", "puni_unlimited"))

    def test_follows_price_changes(self):
        with patch.dict(pricing.PRICES, {"other": 30, "tsum_coin": 70}):   # 管理パネルで料金を変えたら、表示も変わる
            self.assertEqual(core.menu_price("nyanko", A.ITEMS[0]), "30円")
            self.assertEqual(core.menu_price("tsum", "tsum_coin"), "70円")
        self.assertEqual(core.menu_price("nyanko", "ないメニュー"), "25円")
        self.assertEqual(core.menu_price("tsum", "ないメニュー"), "")

    def test_wizard_selects_have_prices(self):
        for game in ("nyanko", "tsum", "puni"):
            v = B.build_wizard(type("Bot", (), {"free": type("F", (), {"A": A})()})(), game)
            menus = [c for c in v.children if getattr(c, "options", None) and c.placeholder and not c.placeholder.startswith("アカウント")]   # ツムツムのアカウントの種類は値段なし
            self.assertTrue(menus, game)
            for sel in menus:
                self.assertTrue(all(o.description and o.description.endswith(("円", "円〜", "）")) for o in sel.options),
                                (game, sel.placeholder))


if __name__ == "__main__":
    unittest.main()
