"""実績チャンネルへの1件ずつの投稿（星・だれが・いつ・何を頼んだか）と、プロスピ・ソスコの感想（2026-12-06）。"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import app as A
import paypay_gateway as G
from discord_free import bot as B
from discord_free import core, records

U1, OWNER = 111111111111111111, 333333333333333333
GOOD = "とても丁寧で早く、また使いたいと思いました。"


class Feed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")
        self.p.start()
        self.ch = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=555)))
        self.fake = SimpleNamespace(free=core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER}),
                                    _review_fails={}, REVIEW_SAVE_TRIES=2, refresh_panels=AsyncMock(),
                                    _review_rejects={}, REVIEW_REJECT_TRIES=3, _panel_channel=lambda k: self.ch)
        for name in ("reviewed", "review_item"):
            setattr(self.fake, name, getattr(B.FreeBot, name).__get__(self.fake))
        self.fake.post_review = B.FreeBot.post_review.__get__(self.fake)

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def _ia(self, name="たろう", handle="taro"):
        return SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()),
                               user=SimpleNamespace(id=U1, display_name=name, name=handle))

    def _submit(self, ia, key, shop, star="5"):
        with patch.object(B.records, "check", lambda _A, n, body: (True, "", body)):   # AI の確認は呼ばない
            asyncio.run(B.FreeBot.review_submit(self.fake, ia, key, shop, star, GOOD))

    def test_new_review_is_posted_with_who_when_what(self):
        with patch.dict(A._orders, {"ORD1": {"owner": "x", "state": "done", "job_id": "JOB1", "amount": 0, "created": 1,
                                             "summary": "【管理者・無料】猫缶 50000"}}, clear=True):
            ia = self._ia()
            self._submit(ia, "dc:JOB1", "nyanko")
        self.assertIn("ありがとうございます", ia.followup.send.await_args.args[0])
        self.ch.send.assert_awaited_once()
        e = self.ch.send.await_args.kwargs["embed"]
        self.assertTrue(e.description.startswith("# ★★★★★"))                    # いちばん上に大きく星
        fields = {f.name: f.value for f in e.fields}
        self.assertEqual(fields["👤 ご依頼者"], "たろう（@taro）")
        self.assertEqual(fields["🛒 ご依頼内容"], "猫缶 50000")                    # 管理者の印は外す
        self.assertRegex(fields["🕒 日時"], r"\d{4}/\d\d/\d\d \d\d:\d\d")
        self.assertIn("にゃんこ", e.author.name)
        self.assertEqual(records.meta("dc:JOB1")["posted"], 555)
        self.fake.refresh_panels.assert_awaited_with({"record"})

    def test_always_named_and_no_double_post(self):
        records.note_item("dc:pspREF1", "Vロード 5周")
        self._submit(self._ia(), "dc:pspREF1", "psp")
        e = self.ch.send.await_args.kwargs["embed"]
        fields = {f.name: f.value for f in e.fields}
        self.assertEqual(fields["👤 ご依頼者"], "たろう（@taro）")                      # 匿名にはできない
        self.assertFalse(any("匿名" in getattr(c, "label", "") for c in B.ReviewModal("dc:x", "nyanko").children))
        self.assertEqual(fields["🛒 ご依頼内容"], "Vロード 5周")                   # 受け渡しのときの控え
        self.assertIn("プロスピ", e.author.name)
        self.assertFalse(asyncio.run(self.fake.post_review("dc:pspREF1")))       # 同じ感想は2回投稿しない
        self.assertEqual(self.ch.send.await_count, 1)

    def test_no_channel_still_saves(self):
        self.fake._panel_channel = lambda k: None
        self._submit(self._ia(), "dc:vendORD", "vend")
        self.assertTrue(records.has("dc:vendORD"))                              # チャンネルが無くても感想は保存

    def test_button_codes_for_new_shops(self):
        for shop in ("psp", "vend"):
            b = B.review_button("dc:pspABC-_1", shop)
            m = B.ReviewButton.__discord_ui_compiled_template__.fullmatch(b.item.custom_id)
            self.assertIsNotNone(m, shop)
            self.assertEqual(B._CODE_SHOP[m["s"]], shop)
        self.assertIn("psp", records.LABELS)
        self.assertIn("vend", records.LABELS)


class Delivery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_optional_review_view(self):
        fake = SimpleNamespace()
        v = asyncio.run(B.FreeBot.optional_review_view(fake, U1, "dc:X1", "vend"))
        self.assertEqual([c.label for c in v.children], ["⭐ 感想を書く"])
        self.assertIsNone(asyncio.run(B.FreeBot.optional_review_view(fake, None, "dc:X1", "vend")))
        records.add("dc:X1", "vend", 5, GOOD)
        self.assertIsNone(asyncio.run(B.FreeBot.optional_review_view(fake, U1, "dc:X1", "vend")))   # 書いた人には出さない

    def test_psp_done_sends_review_button_and_notes_item(self):
        from discord_free import opsreg
        creds = SimpleNamespace(get=lambda ref: {"uid": U1, "product": "vroad", "laps": 5}, forget=MagicMock())
        bot = SimpleNamespace(psp_creds=creds, dm=AsyncMock(return_value=True))
        bot.optional_review_view = B.FreeBot.optional_review_view.__get__(bot)
        out = asyncio.run(opsreg.REG["psp_done"].run(bot, {"ref": "pspREF9"}))
        self.assertIn("完了DMを送りました", out)
        view = bot.dm.await_args.args[2]
        self.assertEqual(view.children[0].item.custom_id, "rv:n:b:pspREF9")
        self.assertTrue(records.meta("dc:pspREF9")["item"])
        creds.forget.assert_called_once()


if __name__ == "__main__":
    unittest.main()
