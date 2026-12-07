"""📢 お知らせを1件ずつの投稿にする（2026-12-07）：新しいお知らせ・前からの分の移しかえ・消す。"""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from discord_free import bot as B
from discord_free import opsreg
from discord_free import support as S

CH = 1576936079003746426


class Chan:
    def __init__(self):
        self.sent, self.deleted, self._n = [], [], 100

    async def send(self, content=None, **kw):
        self._n += 1
        self.sent.append((content, kw))
        return SimpleNamespace(id=self._n)

    def get_partial_message(self, mid):
        return SimpleNamespace(delete=AsyncMock(side_effect=lambda: self.deleted.append(mid)))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ch = Chan()
        bot = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")),
                              panels=SimpleNamespace(all=lambda: [(CH, 9, "news")]),
                              get_channel=lambda cid: self.ch if cid == CH else None, fetch_channel=AsyncMock())
        for name in ("news_channel_ids", "news_post", "news_unpost", "news_split"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        self.bot = bot

    def tearDown(self):
        self.tmp.cleanup()


class Split(Base):
    def test_old_list_becomes_posts_oldest_first_without_ping(self):
        items = [{"at": 300.0, "title": "石垢入荷", "body": "買えます"},
                 {"at": 200.0, "title": "PayPay", "body": "1円から"}, {"at": 199.0, "title": "PayPay", "body": "1円から"},   # 二重
                 {"at": 100.0, "title": "管理者募集", "body": "@everyone 募集中"}]
        self.bot.settings.set("news", items)
        self.bot.settings.set("news_ping", {str(CH): 555})
        self.assertEqual(asyncio.run(self.bot.news_split()), 3)
        titles = [kw["embed"].title for _c, kw in self.ch.sent]
        self.assertEqual(titles, ["📢 管理者募集", "📢 PayPay", "📢 石垢入荷"])          # 古い順（新しいものが下）
        self.assertTrue(all(c is None for c, _kw in self.ch.sent))                     # 移すときは通知しない
        self.assertTrue(all(kw["allowed_mentions"].everyone is False for _c, kw in self.ch.sent))   # 本文の @everyone でも飛ばない
        self.assertIn(555, self.ch.deleted)                                            # 前の通知だけのメッセージは消す
        saved = self.bot.settings.get("news")
        self.assertEqual(len(saved), 3)
        self.assertTrue(all(x["msgs"] for x in saved))
        self.assertEqual(asyncio.run(self.bot.news_split()), 0)                        # 2回目は何もしない
        self.assertEqual(len(self.ch.sent), 3)

    def test_no_news_channel(self):
        self.bot.panels = SimpleNamespace(all=lambda: [])
        self.bot.settings.set("news", [{"at": 1.0, "title": "a", "body": "b"}])
        self.assertEqual(asyncio.run(self.bot.news_split()), 0)


class Ops(Base):
    def test_add_posts_one_message_with_ping_and_delete_removes_it(self):
        out = asyncio.run(opsreg.REG["news_add"].run(self.bot, {"title": "新メニュー", "body": "イベステを追加しました"}))
        self.assertIn("全員に通知", out)
        content, kw = self.ch.sent[-1]
        self.assertEqual(content, "@everyone")
        self.assertTrue(kw["allowed_mentions"].everyone)
        self.assertEqual(kw["embed"].title, "📢 新メニュー")
        self.assertEqual(kw["embed"].description, "イベステを追加しました")
        item = self.bot.settings.get("news")[0]
        mid = item["msgs"][str(CH)]
        out = asyncio.run(opsreg.REG["news_del"].run(self.bot, {"id": str(item["at"])}))
        self.assertIn("投稿も消しました", out)
        self.assertIn(mid, self.ch.deleted)
        self.assertEqual(self.bot.settings.get("news"), [])

    def test_add_without_channel_only_saves(self):
        self.bot.panels = SimpleNamespace(all=lambda: [])
        out = asyncio.run(opsreg.REG["news_add"].run(self.bot, {"title": "a", "body": "b"}))
        self.assertIn("まだお知らせパネルがありません", out)
        self.assertEqual(len(self.bot.settings.get("news")), 1)


class Texts(unittest.TestCase):
    def test_dedupe_and_embeds(self):
        items = [{"at": 2000.0, "title": "a", "body": "x"}, {"at": 1990.0, "title": "a", "body": "x"},
                 {"at": 10.0, "title": "a", "body": "x"}]                              # 10分以上あいた同じ文は別のお知らせ
        self.assertEqual([x["at"] for x in S.news_dedupe(items)], [2000.0, 10.0])
        e = S.news_item_embed({"at": 1796000000.0, "title": "t", "body": "b" * 5000})
        self.assertLessEqual(len(e.description), 4000)
        self.assertIsNotNone(e.timestamp)
        self.assertIn("1件ずつ", S.news_header_embed().description)
        self.assertGreaterEqual(S.NEWS_KEEP, 20)


if __name__ == "__main__":
    unittest.main()
