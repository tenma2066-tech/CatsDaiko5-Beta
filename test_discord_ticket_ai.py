"""🎫 チケット・📩 お問い合わせへの AI（Haiku）の最初の返事（discord_free/qa.ticket_reply）。本物の API は呼ばない。"""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic

from discord_free import qa


def _resp(text="ご注文はパネルからどうぞ。", stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


class Reply(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"})
        self.env.start()
        self.client = MagicMock()
        self.client.messages.create.return_value = _resp()
        self.mk = patch.object(qa, "make_client", return_value=self.client)
        self.mk.start()
        self.sp = patch.object(qa, "system_prompt", return_value="SYS")
        self.sp.start()
        self.free = SimpleNamespace(unlimited=lambda u: False)

    def tearDown(self):
        self.sp.stop()
        self.mk.stop()
        self.env.stop()

    def test_masks_secrets(self):
        t = qa.mask_secrets("コードは abc12345xyz で、メールは a.b@example.com です。注文は 300円")
        self.assertNotIn("abc12345xyz", t)
        self.assertNotIn("example.com", t)
        self.assertIn("300円", t)                                 # ふつうの数字・文は残す
        self.assertIn("［伏せ字］", t)

    def test_reply_uses_haiku_and_masks(self):
        with patch.object(qa, "status_text", return_value="状況"):
            text = qa.ticket_reply(None, self.free, 1, "届かない", "引継ぎコード zz99aa88bb です", None)
        self.assertEqual(text, "ご注文はパネルからどうぞ。")
        kw = self.client.messages.create.call_args.kwargs
        self.assertEqual(kw["model"], "claude-haiku-5-5")
        self.assertEqual(kw["output_config"], {"effort": "low"})
        self.assertNotIn("zz99aa88bb", kw["messages"][0]["content"])   # 秘密らしいものは送らない
        self.assertIn("チケット", kw["system"])
        self.assertIn("管理者が確認してお返事します", kw["system"])

    def test_partner_context(self):
        with patch.object(qa, "status_text", return_value="状況"):
            qa.ticket_reply(None, self.free, 1, "お問い合わせ", "値段は？", None, "partner", "トミヤ店")
        system = self.client.messages.create.call_args.kwargs["system"]
        self.assertIn("トミヤ店", system)
        self.assertIn("手数料", system)
        self.assertIn("このサーバーにチケットはありません", system)

    def test_no_reply_when_unavailable(self):
        with patch.object(qa, "status_text", return_value="状況"):
            self.client.messages.create.return_value = _resp(stop="refusal")
            self.assertIsNone(qa.ticket_reply(None, self.free, 1, "a", "b"))
            self.client.messages.create.return_value = _resp(text="  ")
            self.assertIsNone(qa.ticket_reply(None, self.free, 1, "a", "b"))
            self.client.messages.create.side_effect = anthropic.APIConnectionError(request=MagicMock())
            self.assertIsNone(qa.ticket_reply(None, self.free, 1, "a", "b"))
            self.client.messages.create.side_effect = None
            self.client.messages.create.return_value = _resp(stop="max_tokens")
            self.assertTrue(qa.ticket_reply(None, self.free, 1, "a", "b").endswith("…"))
            with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
                self.assertIsNone(qa.ticket_reply(None, self.free, 1, "a", "b"))   # 鍵が無ければ何も書かない


class MainBot(unittest.TestCase):
    def test_ticket_ai_reply_posts(self):
        from discord_free import bot as B

        async def go():
            ch = SimpleNamespace(send=AsyncMock(), typing=lambda: _Typing())
            fake = SimpleNamespace(free=SimpleNamespace(A=None), active={}, settings=SimpleNamespace(get=lambda k: None))
            fake.ticket_ai_on = B.FreeBot.ticket_ai_on.__get__(fake)
            self.assertTrue(fake.ticket_ai_on())                     # 既定はオン
            with patch.object(qa, "ticket_reply", return_value="AIの答え"):
                text = await B.FreeBot.ticket_ai_reply(fake, ch, 1, "件名", "本文")
            self.assertEqual(text, "AIの答え")
            self.assertIn(qa.TICKET_HEAD, ch.send.call_args.args[0])
            ch.send.reset_mock()
            with patch.object(qa, "ticket_reply", return_value=None):
                self.assertIsNone(await B.FreeBot.ticket_ai_reply(fake, ch, 1, "件名", "本文"))
            ch.send.assert_not_called()                              # 答えられないときは何も書かない
            fake.settings = SimpleNamespace(get=lambda k: False)
            self.assertFalse(fake.ticket_ai_on())
        asyncio.run(go())


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


if __name__ == "__main__":
    unittest.main()
