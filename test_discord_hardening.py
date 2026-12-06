"""レビューで見つけた細かい点の修正（お客さんの使い方は変えない）：
コンソールの出力上限・iPhone の記号直し・ウェブ端末の後始末・書き込み禁止の対象・AI チャットの見張り。"""
import asyncio
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from discord_free import aichat, console, shell, support
from discord_free import bot as B

U1, OWNER = 111111111111111111, 333333333333333333


class ConsoleOutput(unittest.TestCase):
    def test_huge_output_is_bounded_and_shows_the_end(self):
        code, out = asyncio.run(console.run_shell("i=0; while [ $i -lt 40000 ]; do echo line$i; i=$((i+1)); done; echo LAST_LINE", 30))
        self.assertEqual(code, 0)
        self.assertLessEqual(len(out.encode()), console.KEEP_BYTES + 200)       # 全部はメモリに溜めない
        self.assertIn("LAST_LINE", out)                                         # 最後（見せる部分）は残る
        self.assertIn("前を省きました", out)

    def test_small_output_unchanged(self):
        code, out = asyncio.run(console.run_shell("echo hello", 10))
        self.assertEqual((code, out.strip()), (0, "hello"))

    def test_timeout_still_stops(self):
        code, out = asyncio.run(console.run_shell("sleep 5", 1))
        self.assertIsNone(code)
        self.assertIn("打ち切りました", out)


class IphoneFix(unittest.TestCase):
    def test_japanese_words_keep_fullwidth_symbols(self):
        self.assertEqual(shell.iphone_fix("cat 売上＞先月.csv"), "cat 売上＞先月.csv")     # > にすると先月.csv が空になる
        self.assertEqual(shell.iphone_fix("rm メモ（旧）.txt"), "rm メモ（旧）.txt")

    def test_command_parts_are_still_fixed(self):
        self.assertEqual(shell.iphone_fix("ｌｓ －ｌａ ＞ ｏｕｔ．ｔｘｔ"), "ls -la > out.txt")
        self.assertEqual(shell.iphone_fix("echo “hi”"), 'echo "hi"')
        self.assertEqual(shell.iphone_fix("Ls -la"), "ls -la")


class WebTermReopen(unittest.TestCase):
    def test_old_term_never_touches_the_new_one(self):
        from discord_free import webterm as W
        env = {"PATH": "/usr/bin:/bin"}
        t1 = W.WebTerm(argv=["/bin/sh"], env=env)
        t1.close()
        t2 = W.WebTerm(argv=["/bin/sh"], env=env)
        try:
            t1.close()
            t1.write(b"echo OLD\n")                     # 閉じた端末への操作は何もしない（番号が使い回されていても）
            t1.set_size(20, 80)
            time.sleep(1.3)                             # 古い読む係が終わる時間
            t2.write(b"echo NEW_OK\n")
            out = b""
            for _ in range(10):
                out += t2.take(wait=0.3)
                if b"NEW_OK" in out:
                    break
            self.assertTrue(t2.alive())
            self.assertIn(b"NEW_OK", out)
        finally:
            t2.close()

    def test_loop_survives_odd_replies(self):
        from discord_free import webterm as W
        term = SimpleNamespace(take=lambda wait=0: b"", alive=lambda: True, idle=lambda: False,
                               write=MagicMock(), set_size=MagicMock(side_effect=TypeError("bad")), close=MagicMock())
        replies = iter([["配列"], {"in": "!!!notbase64", "resize": [None, 80]}, {"close": True}])

        class Link:
            def post(self, body):
                return next(replies, {"close": True})
        stop = __import__("threading").Event()
        W._loop(term, "sid", stop, link_factory=Link)   # 例外で落ちずに、close まで進む
        term.close.assert_called()


class LockKinds(unittest.TestCase):
    def _ch(self, cls, visible=True):
        ch = MagicMock(spec=cls)
        ch.permissions_for = lambda role: SimpleNamespace(view_channel=visible)
        return ch

    def test_forum_and_voice_are_public_too(self):
        for cls in (discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel):
            self.assertTrue(support.is_public(self._ch(cls), "everyone"), cls.__name__)
        self.assertFalse(support.is_public(self._ch(discord.VoiceChannel, visible=False), "everyone"))
        self.assertFalse(support.is_public(MagicMock(spec=discord.CategoryChannel), "everyone"))

    def test_lock_all_covers_all_kinds_but_skips_open_channels(self):
        text, voice, chat = (self._ch(discord.TextChannel), self._ch(discord.VoiceChannel), self._ch(discord.TextChannel))
        text.id, voice.id, chat.id = 1, 2, 3
        guild = SimpleNamespace(channels=[text, voice, chat], default_role="everyone")
        locked = []

        async def fake_lock(ch, g, keep, threads_ok=False):
            locked.append(ch.id)
            return True
        orig_lock, orig_keep = support.lock_channel, support.keep_list
        support.lock_channel, support.keep_list = fake_lock, AsyncMock(return_value=[])
        try:
            res = asyncio.run(support.lock_all(guild, skip_ids={3}))
        finally:
            support.lock_channel, support.keep_list = orig_lock, orig_keep
        self.assertEqual(sorted(locked), [1, 2])                                 # VC も締める・雑談（3）は締めない
        self.assertEqual(res[0], 2)


class AIWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _fake(self):
        store = aichat.Store(None)
        fake = SimpleNamespace(ai_store=store, _ai_refusals={}, alert=AsyncMock(),
                               settings=support.Settings(os.path.join(self.tmp.name, "s.json")))
        fake.ai_watch = B.FreeBot.ai_watch.__get__(fake)
        return fake, store

    def test_refunded_answers_are_not_revenue(self):
        store = aichat.Store(None)
        store.add_cost("haiku", 1.0, paid=True)
        store.add_cost("haiku", 1.0, paid=False)                                 # 回数を返した分
        c = store.cost_day(aichat.today())
        self.assertEqual((c["n"], c["cost"]), (2, 2.0))
        self.assertEqual(c["rev"], aichat.PLANS["haiku"][3])                     # 売上は1回分だけ

    def test_repeated_refusals_alert_owner_but_do_not_block(self):
        fake, _store = self._fake()
        for _ in range(aichat.REFUSE_ALERT - 1):
            asyncio.run(fake.ai_watch(U1, False))
        fake.alert.assert_not_awaited()
        asyncio.run(fake.ai_watch(U1, False))
        self.assertTrue(fake.alert.await_args.args[0].startswith("airefuse:"))
        asyncio.run(fake.ai_watch(U1, True))                                     # ちゃんと答えられたら数え直す
        self.assertNotIn(U1, fake._ai_refusals)

    def test_daily_cost_alert(self):
        fake, store = self._fake()
        fake.settings.set("ai_cost_alert", 5)
        store.add_cost("opus", 3.0)
        asyncio.run(fake.ai_watch(U1, True))
        fake.alert.assert_not_awaited()
        store.add_cost("opus", 3.0)
        asyncio.run(fake.ai_watch(U1, True))
        self.assertTrue(fake.alert.await_args.args[0].startswith("aicost:"))
        self.assertIn("止めていません", fake.alert.await_args.args[1])           # お客さんは止めない


if __name__ == "__main__":
    unittest.main()
