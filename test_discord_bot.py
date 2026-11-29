"""Discord ボット（PayPay ログイン）のテスト。本物の Discord・PayPay・ブラウザにはつながない。"""
import asyncio
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

import paypay_gateway as G
import paypay_mobile_login as M
from discord_bot import logic

OWNER = 123456789012345678
STRANGER = 987654321098765432


class Permissions(unittest.TestCase):
    def test_parse_and_check(self):
        self.assertEqual(logic.parse_owner_ids("123456789012345678, 987654321098765432 ,abc,12"), {OWNER, STRANGER})
        self.assertEqual(logic.parse_owner_ids(""), set())
        self.assertEqual(logic.parse_owner_ids(None), set())
        self.assertTrue(logic.is_owner(OWNER, {OWNER}))
        self.assertFalse(logic.is_owner(STRANGER, {OWNER}))
        self.assertFalse(logic.is_owner(OWNER, set()))          # 許可リストが空なら、だれも使えない


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_MOBILE_FILE", Path(self.tmp.name) / "mobile.enc"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "",
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_login_messages_never_contain_secrets(self):
        phone, pw, otp = "09012345678", "S3cretPass!", "123456"
        with patch.object(M, "begin_login", return_value={"connected": False, "sms_sent": True}):
            text, sms = asyncio.run(logic.start_login(phone, pw))
        self.assertTrue(sms)
        self.assertNotIn(pw, text)
        self.assertNotIn(phone, text)
        with patch.object(M, "begin_login", side_effect=M.LoginError("bad_credentials", "電話番号またはパスワードが違います。")):
            text, sms = asyncio.run(logic.start_login(phone, pw))
        self.assertFalse(sms)
        self.assertIn("違います", text)
        with patch.object(M, "begin_login", side_effect=RuntimeError("boom " + pw)):   # 想定外の例外でも中身を出さない
            text, sms = asyncio.run(logic.start_login(phone, pw))
        self.assertNotIn(pw, text)
        with patch.object(M, "finish_login", side_effect=M.LoginError("otp_failed", "SMSコードの確認に失敗しました。")):
            self.assertIn("失敗", asyncio.run(logic.finish_login(otp)))
        with patch.object(M, "finish_login", return_value={"connected": True}):
            out = asyncio.run(logic.finish_login(otp))
        self.assertIn("ログインできました", out)
        self.assertNotIn(otp, out)

    def test_status_and_verify(self):
        self.assertIn("未接続", logic.status_text())
        G.set_mobile_account("a" * 40, "b" * 40, "b57f484e-893d-3cdb-bf3f-831525685afc")
        st = logic.status_text()
        self.assertIn("接続済み", st)
        self.assertNotIn("a" * 40, st)
        with patch.object(G, "mobile_verify", AsyncMock(return_value={"ok": True, "balance": 1500})):
            self.assertIn("1,500円", asyncio.run(logic.verify()))
        with patch.object(G, "mobile_verify", AsyncMock(return_value={"ok": False, "reason": "切れています"})):
            self.assertIn("切れています", asyncio.run(logic.verify()))

    def test_token_saved_by_bot_is_what_the_shop_reads(self):
        # ボットが取ったトークンは、お店の本体が読む同じ暗号化ファイル（mobile.enc）に入る
        with patch.object(M, "_waf_cookies", return_value={"aws-waf-token": "x"}), patch.object(M, "_new_session", return_value=object()), \
             patch.object(M, "_do_par", return_value=("CV", "uri")), patch.object(M, "_do_authorize"), \
             patch.object(M, "_do_password", return_value={"otp_required": True, "otp_ref": "R", "otp_prefix": "EA"}), \
             patch.object(M, "_trigger_sms"):
            asyncio.run(logic.start_login("09012345678", "pw"))
        with patch.object(M, "_verify_otp_get_code", return_value="CODE"), \
             patch.object(M, "_exchange_token", return_value=("ACCESS" + "x" * 30, "REFRESH" + "y" * 30)):
            asyncio.run(logic.finish_login("123456"))
        acc = G.mobile_account()
        self.assertEqual(acc["access_token"], "ACCESS" + "x" * 30)
        self.assertTrue(G.mobile_status()["connected"])


@unittest.skipUnless(importlib.util.find_spec("discord"), "discord.py が無い環境（お店の本体）では、Discord 側のテストは飛ばす")
class DiscordLayer(unittest.TestCase):
    def setUp(self):
        import discord_bot.bot as B
        self.B = B

    def interaction(self, uid):
        resp = SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock())
        return SimpleNamespace(user=SimpleNamespace(id=uid), response=resp, followup=SimpleNamespace(send=AsyncMock()))

    def test_stranger_is_refused_everywhere(self):
        async def run():
            with patch.object(self.B, "OWNERS", {OWNER}):
                panel = self.B.Panel()
                it = self.interaction(STRANGER)
                self.assertFalse(await panel._guard(it))
                it.response.send_message.assert_awaited_once()
                self.assertTrue(it.response.send_message.await_args.kwargs["ephemeral"])
                # ボタンを直接押しても、モーダルは開かない
                it2 = self.interaction(STRANGER)
                await panel.login.callback(it2)
                it2.response.send_modal.assert_not_called()
                # モーダルの送信も、許可していないユーザーなら何もしない
                modal = self.B.PhoneModal()
                it3 = self.interaction(STRANGER)
                with patch.object(self.B.logic, "start_login", AsyncMock()) as start:
                    await modal.on_submit(it3)
                start.assert_not_called()
        asyncio.run(run())

    def test_owner_flow_replies_ephemeral(self):
        async def run():
            with patch.object(self.B, "OWNERS", {OWNER}):
                panel = self.B.Panel()
                it = self.interaction(OWNER)
                await panel.login.callback(it)
                it.response.send_modal.assert_awaited_once()
                modal = self.B.PhoneModal()
                modal.phone._value = "09012345678"
                modal.password._value = "pw"
                it2 = self.interaction(OWNER)
                with patch.object(self.B.logic, "start_login", AsyncMock(return_value=("📩 SMS", True))) as start:
                    await modal.on_submit(it2)
                start.assert_awaited_once_with("09012345678", "pw")
                it2.response.defer.assert_awaited_once()
                self.assertTrue(it2.followup.send.await_args.kwargs["ephemeral"])     # 返事は本人だけに見える
                self.assertIsNotNone(it2.followup.send.await_args.kwargs["view"])     # SMSが要るときはボタンを付ける
        asyncio.run(run())

    def test_main_requires_token(self):
        with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": ""}), self.assertRaises(SystemExit):
            self.B.main()


if __name__ == "__main__":
    unittest.main()
