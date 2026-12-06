"""にゃんこのイベステ（イベントステージ）を Discord のメニューから頼める（2026-12-07・ウェブ版と同じ一覧と決まり）。"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
import pricing
import site_config
from discord_free import bot as B
from discord_free import core

U1, OWNER = 111111111111111111, 333333333333333333
SHIN = [m["id"] for m in core.event_filter("狂乱の")]          # 狂乱（前提なし）
DAI = [m["id"] for m in core.event_filter("大狂乱")]          # 大狂乱（前提：狂乱9種）


def wizard():
    bot = SimpleNamespace(free=SimpleNamespace(A=A))
    return B.build_wizard(bot, "nyanko")


class Core(unittest.TestCase):
    def test_list_and_filters(self):
        self.assertEqual(len(core.event_maps()), len(pricing.EVENT_MAPS))
        self.assertFalse(any(m.get("cat") == "コラボ" for m in core.event_maps()))   # ウェブ版と同じくコラボは選べない
        for name, q in core.EVENT_PRESETS.items():
            self.assertTrue(core.event_filter(q), name)                             # どの絞り込みも空にならない
        self.assertTrue(all("大狂乱" not in m["name"] for m in core.event_filter("狂乱の")))
        self.assertTrue(all(m.get("drops") for m in core.event_filter("@drops")))
        self.assertEqual(core.event_filter("ｸﾘｽﾏｽ"), core.event_filter("クリスマス"))   # 半角カナでも探せる
        d = core.event_option_desc(pricing.EVENT_BY_ID[DAI[0]])
        self.assertIn("25円", d)
        self.assertIn("前提", d)

    def test_body_price_and_summary(self):
        body = core.nyanko_body([], [], [], "abc", "1234", events=DAI[:2], events_pre_done=True)
        self.assertEqual((body["events"], body["events_pre_done"]), (DAI[:2], True))
        free = core.Free.__new__(core.Free)
        free.A = A
        self.assertEqual(core.Free.price(free, body), 2 * pricing.PRICES["other"])   # 1マップ = その他1件分
        self.assertNotIn("events", core.nyanko_body([], [], []))
        self.assertIn("イベステ：2マップ", core.nyanko_summary([], {}, [], [], [], DAI[:2]))

    def test_missing_prereqs(self):
        self.assertEqual(core.event_missing(SHIN), [])
        miss = core.event_missing([DAI[0]])
        self.assertEqual(miss[0][0], DAI[0])
        self.assertTrue(miss[0][1])
        self.assertEqual(core.event_missing(SHIN + [DAI[0]]), [])                    # 狂乱を全部いっしょに選べば足りる


class Picker(unittest.TestCase):
    def _ia(self):
        return SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()))

    def test_wizard_has_button_and_order_carries_events(self):
        v = wizard()
        self.assertIn("② イベステを選ぶ", [getattr(c, "label", None) for c in v.children])
        v.events, v.events_pre = DAI[:1], True
        body = B.nyanko_order(v, "abc", "1234")
        self.assertEqual((body["events"], body["events_pre_done"]), (DAI[:1], True))

    def test_pages_select_keep_other_pages_and_toggle(self):
        v = wizard()
        p = B.EventPicker(v)
        sel = p.children[0]
        self.assertEqual(len(sel.options), core.EVENT_PAGE)
        self.assertTrue(all(o.description.startswith("25円") for o in sel.options))
        first = int(sel.options[0].value)
        sel._values = [str(first)]
        asyncio.run(sel.callback(self._ia()))
        self.assertEqual(v.events, [first])
        nxt = next(c for c in p.children if getattr(c, "label", "") == "次 ▶")
        asyncio.run(nxt.callback(self._ia()))
        self.assertEqual(p.page, 1)
        sel2 = p.children[0]
        self.assertNotIn(str(first), [o.value for o in sel2.options])
        sel2._values = [sel2.options[0].value]
        asyncio.run(sel2.callback(self._ia()))
        self.assertEqual(len(v.events), 2)                                            # 前のページの分は残る
        pre = next(c for c in p.children if "前提" in getattr(c, "label", ""))
        asyncio.run(pre.callback(self._ia()))
        self.assertTrue(v.events_pre)

    def test_every_option_is_valid_for_discord(self):
        """選択肢の値・ラベルが1〜100文字（空の値があると Discord が画面ごと断り、ボタンが応答しなくなる・2026-12-07 の不具合）。"""
        v = wizard()
        p = B.EventPicker(v)
        for q in ["", *core.EVENT_PRESETS.values()]:
            p.query, p.page = q, 0
            p._build()
            for row in p.to_components():
                for c in row["components"]:
                    for o in c.get("options", []):
                        self.assertTrue(1 <= len(o["value"]) <= 100 and 1 <= len(o["label"]) <= 100, (q, o))
                        self.assertLessEqual(len(o.get("description") or ""), 100)
        preset = p.children[1]
        preset._values = [B.ALL_MAPS]
        asyncio.run(preset.callback(self._ia()))
        self.assertEqual((p.query, len(p._maps())), ("", len(core.event_maps())))   # 「すべて」で絞り込みを外せる

    def test_discord_errors_are_logged(self):
        import logging
        B.discord_log_to_stderr()
        B.discord_log_to_stderr()                                          # 2回呼んでも1つだけ
        hs = [h for h in logging.getLogger("discord").handlers if getattr(h, "_tnshop", False)]
        self.assertEqual(len(hs), 1)
        self.assertEqual(hs[0].level, logging.WARNING)

    def test_preset_filter_and_text(self):
        v = wizard()
        p = B.EventPicker(v)
        preset = p.children[1]
        preset._values = ["大狂乱"]
        ia = self._ia()
        asyncio.run(preset.callback(ia))
        self.assertEqual(len(p.children[0].options), len(DAI))
        v.events = DAI[:1]
        self.assertIn("前のステージのクリアが必要", p.text())
        v.events_pre = True
        self.assertNotIn("前のステージのクリアが必要", p.text())
        self.assertIn("「大狂乱」で絞り込み", p.text())


class ThroughApp(unittest.TestCase):
    """お店の本体（/run）が、Discord から送った形のイベステを受け付けて、前提も確かめる。"""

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

    def test_order_amount_and_prereq(self):
        body = core.nyanko_body([], [], [], "abcdefghi", "1234", events=SHIN[:3])
        q = self.free.quote(U1, body)
        self.assertTrue(q.order, q.error)
        self.assertEqual(q.amount, 3 * pricing.PRICES["other"])
        bad = self.free.quote(U1, core.nyanko_body([], [], [], "abcdefghi", "1234", events=DAI[:1]))
        self.assertFalse(bad.order)
        self.assertIn("前提のステージはクリア済み", bad.error)                         # Discord のボタンと同じ言葉
        ok = self.free.quote(U1, core.nyanko_body([], [], [], "abcdefghi", "1234", events=DAI[:1], events_pre_done=True))
        self.assertTrue(ok.order, ok.error)


if __name__ == "__main__":
    unittest.main()
