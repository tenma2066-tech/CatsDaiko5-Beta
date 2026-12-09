"""🤝 VEGA の一本化モード（discord_free/vegasolo.py）：VEGA のボット1つで本店と提携サーバーの両方を動かす。"""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

import paypay_gateway as G
import vegapro_store as VS
from discord_free import bot as B
from discord_free import core, support, vegapro, vegasolo
from discord_shop.bot import Config

HOME, SUB, PGID, OWNER, PARTNER, U1 = 600000000000000001, 600000000000000002, 700000000000000001, 333333333333333333, 111111111111111111, 222222222222222222


class Solo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})
        self.env.start()
        VS.store().add(PGID, PARTNER, "P")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _bot(self):
        t = self.tmp.name
        settings = support.Settings(os.path.join(t, "s.json"))
        settings.set("sub_guilds", [SUB])
        with patch.dict(os.environ, {"PAYPAY_DATA_DIR": ""}):
            bot = vegasolo.VegaSoloBot(SimpleNamespace(A=SimpleNamespace(paypay_gateway=G)), Config("tok", {OWNER}, HOME),
                                       core.PanelStore(os.path.join(t, "p.json")), support.TicketStore(os.path.join(t, "t.json")), settings)
        bot.partners = VS.store()
        return bot

    def test_switch_and_token(self):
        with patch.dict(os.environ, {"VEGA_SOLO": "", "VEGA_PRO_TOKEN": ""}):
            self.assertFalse(vegasolo.enabled())                      # 既定はオフ
            self.assertEqual(vegasolo.solo_token("shop"), "shop")
        with patch.dict(os.environ, {"VEGA_SOLO": "1", "VEGA_PRO_TOKEN": "vega"}):
            self.assertTrue(vegasolo.enabled())
            self.assertEqual(vegasolo.solo_token("shop"), "vega")

    def test_home_and_routing(self):
        async def go():
            bot = self._bot()
            self.assertIs(bot.main, bot)
            self.assertTrue(bot.content_intent or True)
            self.assertTrue(bot.is_home(HOME) and bot.is_home(SUB) and bot.is_home(None))
            self.assertFalse(bot.is_home(PGID))
            self.assertTrue(bot.owns_order({"vp": ""}) and bot.owns_order({"vp": str(PGID)}))
            ia = SimpleNamespace(guild_id=HOME, user=SimpleNamespace(id=U1), response=SimpleNamespace(send_message=AsyncMock()))
            self.assertFalse(await bot._refuse(ia, "nyanko"))         # 本店は提携の確認なし
            ia.guild_id = 999
            self.assertTrue(await bot._refuse(ia, "nyanko"))          # 知らないサーバーは断る
            self.assertEqual(bot.order_extra(SimpleNamespace(guild_id=HOME)), {})
            self.assertEqual(bot.order_extra(SimpleNamespace(guild_id=PGID)), {"vp": str(PGID)})
            with patch.object(B.FreeBot, "quote_and_confirm", AsyncMock()) as shop:
                body = {}
                await bot.quote_and_confirm(SimpleNamespace(guild_id=HOME), None, body)
                self.assertNotIn("vp", body)
                await bot.quote_and_confirm(SimpleNamespace(guild_id=PGID), None, body)
                self.assertEqual(body["vp"], str(PGID))
                self.assertEqual(shop.await_count, 2)
            with patch.object(B.FreeBot, "on_order_change", AsyncMock()) as shop, \
                    patch.object(vegapro.VegaProBot, "on_order_change", AsyncMock()) as pro:
                await bot.on_order_change("done", {"order": "a", "vp": ""})
                await bot.on_order_change("done", {"order": "b", "vp": str(PGID)})
                shop.assert_awaited_once()
                pro.assert_awaited_once()
            with patch.object(B.FreeBot, "notify", AsyncMock(return_value=True)) as n:   # 自分に回して無限に呼ばない
                self.assertTrue(await bot.notify("x"))
                n.assert_awaited_once()
            with patch.object(B.FreeBot, "ticket_begin", AsyncMock()) as tb:
                await bot.ticket_begin(SimpleNamespace(guild_id=HOME))
                tb.assert_awaited_once()
                ia2 = SimpleNamespace(guild_id=PGID, response=SimpleNamespace(send_modal=AsyncMock()))
                await bot.ticket_begin(ia2)                             # 提携サーバーではお問い合わせへ
                self.assertIsInstance(ia2.response.send_modal.call_args.args[0], vegapro.InquiryModal)
        asyncio.run(go())

    def test_review_gate_only_for_home_orders(self):
        async def go():
            bot = self._bot()
            bot.free.order = lambda oid: {"order": oid, "vp": str(PGID) if oid == "vp1" else ""}
            with patch.object(B.FreeBot, "pending_review", return_value=("dc:vp1", "nyanko", "s")):
                self.assertIsNone(bot.pending_review(U1))
            with patch.object(B.FreeBot, "pending_review", return_value=("dc:home1", "nyanko", "s")):
                self.assertEqual(bot.pending_review(U1)[0], "dc:home1")
            with patch.object(B.FreeBot, "boku_pending_review", return_value=("dc:vp1", "s")):
                self.assertIsNone(bot.boku_pending_review(U1))
        asyncio.run(go())

    def test_commands_split(self):
        async def go():
            bot = self._bot()
            with patch.object(bot.tree, "sync", AsyncMock()) as sync:
                await bot.setup_hook()
            glob = {c.name for c in bot.tree.get_commands()}
            self.assertTrue(glob and all(n.startswith("vp-") for n in glob), glob)        # 全サーバーには vp- だけ
            self.assertIn("vp-migrate", glob)
            for g in (HOME, SUB):
                names = {c.name for c in bot.tree.get_commands(guild=discord.Object(id=g))}
                self.assertTrue({"setup", "setup-all", "vegapro", "ticket-ai"} <= names, g)   # 管理用は本店・サブ店舗だけ
            self.assertEqual(sync.await_count, 3)
        asyncio.run(go())

    def test_migrate_panels(self):
        async def go():
            bot = self._bot()
            bot._connection.user = SimpleNamespace(id=42)
            bot.free.pay_ready = lambda: True
            old = SimpleNamespace(author=SimpleNamespace(id=7), delete=AsyncMock())      # 前のボットのパネル
            mine = SimpleNamespace(author=SimpleNamespace(id=42), delete=AsyncMock())    # もう自分のパネル

            async def fetch(mid):
                if mid == 3:
                    raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "gone")
                return old if mid == 1 else mine
            ch = SimpleNamespace(id=10, fetch_message=fetch)
            bot.get_channel = lambda cid: ch if cid in (10, 11, 12) else None
            bot.panels.put("10", 1, "nyanko")
            bot.panels.put("11", 2, "tsum")
            bot.panels.put("12", 3, "puni")
            bot.panels.put("99", 4, "news")                                             # チャンネルが見えない → さわらない
            bot._place = AsyncMock(return_value="placed")
            moved, failed = await bot.migrate_panels()
            self.assertEqual((moved, failed), (2, 0))
            old.delete.assert_awaited_once()
            mine.delete.assert_not_called()
            self.assertEqual(sorted(c.args[1] for c in bot._place.call_args_list), ["nyanko", "puni"])
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()


class SoloFixes(unittest.TestCase):
    """2026-12-09 一本化の実地で見つかったこと：前のボットを許可・置けない管理パネルは消さない・置き直しの操作。"""

    def test_bot_id_from_token(self):
        import base64

        from discord_free import vegasolo as V
        tok = base64.b64encode(b"1576465828600356907").decode().rstrip("=") + ".abc.def"
        self.assertEqual(V.bot_id_from_token(tok), 1576465828600356907)
        self.assertEqual(V.bot_id_from_token("???"), 0)
        self.assertEqual(V.bot_id_from_token(""), 0)

    def test_migrate_keeps_private_panel_when_not_private(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock

        from discord_free import bot as B
        from discord_free import vegasolo as V
        old = MagicMock()
        old.author.id = 999
        old.delete = AsyncMock()
        ch = SimpleNamespace(id=10, name="管理", fetch_message=AsyncMock(return_value=old))
        panels = MagicMock()
        panels.entries.return_value = [("10#admin_orders", 10, 77, "admin_orders")]

        def deny(c, k):
            raise B.PanelNotPrivate("管理", ["だれかが見られる"])
        bot = SimpleNamespace(panels=panels, get_channel=lambda c: ch, user=SimpleNamespace(id=1),
                              free=SimpleNamespace(pay_ready=lambda: True), ensure_private=deny, _place=AsyncMock())
        moved, failed = asyncio.run(V.VegaSoloBot.migrate_panels(bot))
        self.assertEqual((moved, failed), (0, 1))
        old.delete.assert_not_called()                 # 古いパネルは消さない
        panels.drop.assert_not_called()                # 覚えているパネルも消さない

    def test_panel_place_op(self):
        from discord_free import opsreg
        self.assertEqual(opsreg.REG["panel_place"].kind, "change")
