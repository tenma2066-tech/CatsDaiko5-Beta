"""🏬 サブ店舗（2026-12-08）：同じボットで2つ目のサーバーにもパネルを置く・認証ロールはサーバーごと。"""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from discord_free import core
from discord_free import support as S

MAIN, SUB = 100, 200


class FakeGuild:
    def __init__(self, gid, roles=(), channels=()):
        self.id, self.name = gid, f"g{gid}"
        self._roles = {r: SimpleNamespace(id=r) for r in roles}
        self.text_channels = list(channels)

    def get_role(self, rid):
        return self._roles.get(int(rid or 0))

    def get_channel(self, cid):
        return next((c for c in self.text_channels if c.id == cid), None)


def chan(cid, name, cat):
    return SimpleNamespace(id=cid, name=name, category=SimpleNamespace(name=cat) if cat else None)


class VerifyRole(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = S.Settings(os.path.join(self.tmp.name, "s.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_per_guild(self):
        main, sub = FakeGuild(MAIN, roles=[11]), FakeGuild(SUB, roles=[22])
        self.s.set("verify_role", 11)                                   # 前からの本店の記録
        self.assertEqual(S.verify_role_id(main, self.s), 11)
        self.assertEqual(S.verify_role_id(sub, self.s), 0)              # 本店のロールはサブには無い
        S.set_verify_role(sub, self.s, 22)
        self.assertEqual(S.verify_role_id(sub, self.s), 22)
        self.assertEqual(self.s.get("verify_role"), 11)                 # サブで認証しても本店の記録は上書きしない
        self.assertEqual(S.verify_role_id(main, self.s), 11)


class Clone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _bot(self):
        from discord_free import bot as B
        panels = core.PanelStore(os.path.join(self.tmp.name, "p.json"))
        src = FakeGuild(MAIN, channels=[chan(1, "🐱｜にゃんこ代行", "代行"), chan(2, "🎫｜お問い合わせ", "サポート"),
                                        chan(3, "管理", "管理"), chan(4, "🆕｜新しい", "代行")])
        dst = FakeGuild(SUB, channels=[chan(51, "🐱｜にゃんこ代行", "代行"), chan(52, "🎫｜お問い合わせ", "サポート"),
                                       chan(53, "管理", "管理")])
        for cid, kind in ((1, "nyanko"), (2, "ticket"), (4, "news")):
            panels.put(str(cid), 900 + cid, kind)
        panels.put(core.PanelStore.key_for(3, "admin_orders"), 903, "admin_orders")
        settings = S.Settings(os.path.join(self.tmp.name, "s.json"))
        bot = SimpleNamespace(cfg=SimpleNamespace(guild_id=MAIN), panels=panels, settings=settings,
                              free=SimpleNamespace(pay_ready=lambda: True),
                              get_guild=lambda g: {MAIN: src, SUB: dst}.get(int(g)),
                              _place=AsyncMock(return_value="placed"),
                              tree=SimpleNamespace(copy_global_to=lambda guild: None, sync=AsyncMock()))
        for name in ("clone_panels", "sub_guild_ids"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        bot._norm_name = B.FreeBot._norm_name
        return bot

    def test_clone(self):
        bot = self._bot()
        out = asyncio.run(bot.clone_panels(SUB))
        targets = sorted((c.args[0].id, c.args[1]) for c in bot._place.await_args_list)
        self.assertEqual(targets, [(51, "nyanko"), (52, "ticket")])     # 管理パネルは置かない
        self.assertIn("🆕｜新しい", out)                                  # 見つからないチャンネルは知らせる
        self.assertEqual(bot.sub_guild_ids(), [SUB])
        bot.tree.sync.assert_awaited()

    def test_refuse(self):
        bot = self._bot()
        with self.assertRaises(ValueError):
            asyncio.run(bot.clone_panels(MAIN))
        with self.assertRaises(ValueError):
            asyncio.run(bot.clone_panels(999))


class SubNote(unittest.TestCase):
    def test_note_only_in_sub(self):
        from discord_free import bot as B
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = S.Settings(os.path.join(tmp.name, "s.json"))
        settings.set("sub_guilds", [SUB])
        settings.set("main_invite_url", "https://example.invalid/x")
        bot = SimpleNamespace(cfg=SimpleNamespace(guild_id=MAIN), settings=settings, SUB_NOTE=B.FreeBot.SUB_NOTE)
        for name in ("_with_sub_note", "sub_guild_ids"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        main_ch, sub_ch = SimpleNamespace(guild=SimpleNamespace(id=MAIN)), SimpleNamespace(guild=SimpleNamespace(id=SUB))
        self.assertEqual(bot._with_sub_note(main_ch, "本文"), "本文")
        t = bot._with_sub_note(sub_ch, "本文")
        self.assertIn("サブ店舗", t)
        self.assertIn("本店はこちら", t)
        self.assertTrue(t.endswith("本文"))
        self.assertEqual(bot._with_sub_note(sub_ch, t), t)                 # 二重に足さない
        self.assertIn("サブ店舗", bot._with_sub_note(sub_ch, None))        # 埋め込みだけのパネルにも


if __name__ == "__main__":
    unittest.main()
