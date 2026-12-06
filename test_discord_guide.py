"""📖 利用方法パネル（discord_free/guide.py）と、その置き場所づくり。"""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import core, guide
from discord_free import support as S


def finder(ids: dict):
    def find(kind):
        cid = ids.get(kind)
        return SimpleNamespace(id=cid, mention=f"<#{cid}>") if cid else None
    return find


class Embed(unittest.TestCase):
    def test_links_to_placed_channels_only(self):
        e = guide.embed(finder({"nyanko": 1, "tsum": 2, "record": 3, "qa": 4, "verify": 5}))
        text = "\n".join(f.name + f.value for f in e.fields)
        for want in ("<#1>", "<#2>", "<#3>", "<#4>", "<#5>", "注文する", "星と感想", "Kyash", "PayPay"):
            self.assertIn(want, text)
        flow = next(f.value for f in e.fields if f.name.startswith("②"))
        self.assertNotIn("👻", flow)                             # 置いていないチャンネル（ぷにぷに）のリンクは出さない
        self.assertIn("確かめる画面", flow)                       # 入力の確認がある
        self.assertIn("ハート無制限", text)
        self.assertNotIn("③ そのほかの商品", text)              # 中身が無い項目ごと出さない
        self.assertNotIn("None", text)

    def test_size_limits_with_everything(self):
        kinds = ("verify", "news", "status", "nyanko", "tsum", "puni", "psp", "record", "shop", "ai", "kuji", "vend", "qa",
                 "ticket", "intro", "market", "wanted", "invite")
        e = guide.embed(finder({k: 10**18 + i for i, k in enumerate(kinds)}))
        self.assertTrue(all(0 < len(f.value) <= 1024 for f in e.fields))
        self.assertLessEqual(len(e), 6000)
        self.assertEqual(len(e.fields), 6)                        # ①〜⑤＋注意

    def test_empty_server_still_valid(self):
        e = guide.embed(finder({}))
        self.assertTrue(all(f.value for f in e.fields))

    def test_buttons_and_registration(self):
        from discord_free import bot as B
        v = guide.GuidePanel()
        ids = [c.custom_id for c in v.children]
        self.assertEqual(len(ids), 4)
        self.assertTrue(all(i.startswith("free:guide:") for i in ids))
        self.assertIn("guide", core.PANEL_KINDS)
        self.assertIn("guide", B.SETUP_LABELS)
        self.assertNotIn("guide", B.PRIVATE_KINDS)               # みんなが見るパネル

    def test_buttons_call_bot(self):
        v = guide.GuidePanel()
        client = SimpleNamespace(show_mypage=AsyncMock(), show_my_status=AsyncMock(), ticket_begin=AsyncMock())
        ia = SimpleNamespace(client=client, response=SimpleNamespace(send_modal=AsyncMock()))
        by = {c.custom_id.split(":")[-1]: c for c in v.children}

        async def run():
            await by["mypage"].callback(ia)
            await by["status"].callback(ia)
            await by["qa"].callback(ia)
            await by["ticket"].callback(ia)
        asyncio.run(run())
        client.show_mypage.assert_awaited_once()
        client.show_my_status.assert_awaited_once()
        client.ticket_begin.assert_awaited_once()
        self.assertEqual(type(ia.response.send_modal.await_args.args[0]).__name__, "QuestionModal")


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _bot(self):
        from discord_free import bot as B
        bot = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")), cfg=SimpleNamespace(owners={1}),
                              _place=AsyncMock(return_value="placed"))
        bot.guide_install = B.FreeBot.guide_install.__get__(bot)
        return bot

    def test_creates_channel_at_top_of_hajimeni_and_locks(self):
        bot = self._bot()
        bot.settings.set("lock_public", True)
        ch = SimpleNamespace(id=55, move=AsyncMock())
        cat = SimpleNamespace(name="📌 はじめに")
        guild = SimpleNamespace(categories=[SimpleNamespace(name="📣 お店の情報"), cat], get_channel=lambda i: None,
                                create_text_channel=AsyncMock(return_value=ch))
        with patch.object(S, "lock_channel", AsyncMock(return_value=True)) as lock, patch.object(S, "keep_list", AsyncMock(return_value=[])):
            out = asyncio.run(bot.guide_install(guild))
        self.assertIn("<#55>", out)
        self.assertIs(guild.create_text_channel.await_args.kwargs["category"], cat)
        self.assertNotIn("overwrites", guild.create_text_channel.await_args.kwargs)   # 見え方はカテゴリと同じ
        self.assertTrue(ch.move.await_args.kwargs["beginning"])
        lock.assert_awaited_once()
        self.assertEqual(bot.settings.get("guide_channel"), 55)
        bot._place.assert_awaited_with(ch, "guide")

    def test_second_time_only_refreshes(self):
        bot = self._bot()
        bot.settings.set("guide_channel", 55)
        ch = SimpleNamespace(id=55)
        guild = SimpleNamespace(categories=[], get_channel=lambda i: ch if i == 55 else None, create_text_channel=AsyncMock())
        asyncio.run(bot.guide_install(guild))
        guild.create_text_channel.assert_not_awaited()

    def test_no_category(self):
        bot = self._bot()
        guild = SimpleNamespace(categories=[], get_channel=lambda i: None)
        with self.assertRaises(ValueError):
            asyncio.run(bot.guide_install(guild))


if __name__ == "__main__":
    unittest.main()
