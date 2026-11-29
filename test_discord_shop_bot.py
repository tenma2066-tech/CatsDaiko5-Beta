"""Discord 注文ボットのテスト。お店の本体は本物、Discord と PayPay だけ偽物。"""
import asyncio
import importlib.util
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import app as A
import paypay_gateway as G
from discord_shop import events
from discord_shop.shop import Shop
from discord_shop.store import Store

HAS_DISCORD = bool(importlib.util.find_spec("discord"))
U1, U2, STAFF = 111111111111111111, 222222222222222222, 999999999999999999
LINK = "https://pay.paypay.ne.jp/abcDEF123456"


class Events(unittest.TestCase):
    def snap(self, **kw):
        return dict({"state": "hold", "wait": "manual", "amount": 1000, "summary": "チケット", "result": {}, "product": "ticket_once"}, **kw)

    def kinds(self, acts):
        return [a[0] for a in acts]

    def test_hold_manual_says_once_and_notifies_staff_once(self):
        acts = events.plan(self.snap(), {})
        self.assertEqual(self.kinds(acts), ["say", "staff"])
        self.assertIn("お店で入金を確認", acts[0][1])
        self.assertEqual(acts[0][2], {"last_wait": "manual"})
        self.assertEqual(events.plan(self.snap(), {"last_wait": "manual", "staff_msg": 5}), [])        # 同じ通知は出さない
        self.assertEqual(self.kinds(events.plan(self.snap(wait="hold"), {"last_wait": "manual", "staff_msg": 5})), ["say"])   # 種類が変わったら案内を変える
        self.assertEqual(self.kinds(events.plan(self.snap(wait="check"), {})), ["say"])                # 操作不要の待ちは、スタッフを呼ばない

    def test_done_delivers_once_then_closes(self):
        res = {"coupon": "ABCD-1234", "expires": time.time() + 86400}
        acts = events.plan(self.snap(state="done", result=res), {})
        self.assertEqual(self.kinds(acts), ["deliver", "close"])
        self.assertIn("ABCD-1234", acts[0][1])
        self.assertIn("クーポン", acts[0][1])
        self.assertEqual(self.kinds(events.plan(self.snap(state="done", result=res), {"delivered": True})), ["close"])
        self.assertIn("ダウンロード", events.delivery_text(self.snap(state="done", product="source", result={"download": True})))
        self.assertIn("無制限", events.delivery_text(self.snap(state="done", product="ticket_period", result={"coupon": "Z", "unlimited": True})))

    def test_dead_and_expired(self):
        acts = events.plan(self.snap(state="dead", wait=None), {})
        self.assertEqual(self.kinds(acts), ["say", "staff_dead"])
        self.assertEqual(events.plan(self.snap(state="dead", wait=None), {"dead_notice": True}), [])
        self.assertEqual(self.kinds(events.plan(None, {})), ["say", "close"])
        self.assertEqual(self.kinds(events.plan(None, {"notified_expired": True})), ["close"])
        self.assertEqual(events.plan(self.snap(state="unpaid", wait=None), {}), [])


class StoreTests(unittest.TestCase):
    def test_persist_and_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            s = Store(path)
            s.add("ORD1", 10, U1, "ticket_once")
            s.update("ORD1", staff_msg=77)
            s2 = Store(path)                                           # 再起動しても残る
            self.assertEqual(s2.by_thread(10)[0], "ORD1")
            self.assertEqual(s2.by_staff_message(77)[0], "ORD1")
            self.assertEqual([o for o, _ in s2.open_orders()], ["ORD1"])
            s2.update("ORD1", closed=True, closed_at=time.time() - 90 * 86400)
            self.assertEqual(s2.open_orders(), [])
            s2.forget_old(60)
            self.assertIsNone(s2.get("ORD1"))
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")


def fake_thread(tid=555):
    t = MagicMock()
    t.id = tid
    t.mention = f"<#{tid}>"
    t.send, t.add_user, t.edit = AsyncMock(), AsyncMock(), AsyncMock()
    return t


@unittest.skipUnless(HAS_DISCORD, "discord.py が無い環境では、Discord 側のテストは飛ばす")
class BotFlow(unittest.TestCase):
    def setUp(self):
        import discord
        import discord_shop.bot as B
        self.discord, self.B = discord, B
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._orders, {}, clear=True), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._hits, {}, clear=True), patch.object(G, "history_upsert"), patch.object(A, "_persist_orders"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.cfg = B.Config("tok", {STAFF}, None, 4242)
        self.shop = Shop(A)
        self.store = Store(os.path.join(self.tmp.name, "s.json"))

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def bot(self):
        b = self.B.ShopBot(self.shop, self.store, self.cfg)
        self.staff_ch = MagicMock()
        self.staff_ch.send = AsyncMock(return_value=SimpleNamespace(id=8888))
        self.thread = fake_thread()
        b.get_channel = lambda cid: self.staff_ch if cid == 4242 else self.thread if cid == self.thread.id else None
        return b

    def interaction(self, bot, uid, channel=None):
        ch = channel if channel is not None else MagicMock(spec=self.discord.TextChannel)
        if channel is None:
            ch.create_thread = AsyncMock(return_value=self.thread)
        return SimpleNamespace(
            client=bot, user=SimpleNamespace(id=uid, mention=f"<@{uid}>"), channel=ch, channel_id=self.thread.id, guild=None,
            message=SimpleNamespace(id=8888, content="通知", edit=AsyncMock()),
            response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()))

    def test_full_flow_ticket_manual_receive(self):
        async def run():
            bot = self.bot()
            # ① お客さんがパネルのボタンを押す → 注文ができて、非公開スレッドが作られる
            it = self.interaction(bot, U1)
            await self.B.PanelView().ticket_once.callback(it)
            it.channel.create_thread.assert_awaited_once()
            self.assertEqual(it.channel.create_thread.await_args.kwargs["type"], self.discord.ChannelType.private_thread)
            self.assertFalse(it.channel.create_thread.await_args.kwargs["invitable"])
            self.thread.add_user.assert_awaited_with(it.user)
            order, rec = self.store.by_thread(self.thread.id)
            self.assertEqual((rec["user"], rec["kind"]), (U1, "ticket_once"))
            self.assertEqual(A._orders[order]["owner"], self.shop.owner_of(U1))
            self.assertIn("1,000円", self.thread.send.await_args.args[0])
            # ② 他人はリンクを貼れない
            other = self.interaction(bot, U2)
            await self.B.OrderView().link.callback(other)
            other.response.send_modal.assert_not_called()
            # ③ 本人がリンクを貼る → お店は受け取らず「確認中」（手動受け取り）
            it2 = self.interaction(bot, U1)
            await self.B.OrderView().link.callback(it2)
            it2.response.send_modal.assert_awaited_once()
            modal = it2.response.send_modal.await_args.args[0]
            modal.link._value = LINK
            it3 = self.interaction(bot, U1)
            with patch.object(G, "receive_payment", AsyncMock(side_effect=G.PayPayError("manual_wait", "確認中"))):
                await modal.on_submit(it3)
            self.assertTrue(any("お店で入金を確認" in c.args[0] for c in self.thread.send.await_args_list))
            self.staff_ch.send.assert_awaited_once()                             # スタッフに通知
            self.assertIn("入金の確認待ち", self.staff_ch.send.await_args.args[0])
            self.assertEqual(self.store.get(order)["staff_msg"], 8888)
            # ④ もう一度見張りが回っても、同じ通知は出ない
            n_thread, n_staff = len(self.thread.send.await_args_list), len(self.staff_ch.send.await_args_list)
            await bot.process_order(order)
            self.assertEqual((len(self.thread.send.await_args_list), len(self.staff_ch.send.await_args_list)), (n_thread, n_staff))
            # ⑤ 管理者以外は、スタッフのボタンを押せない
            denied = self.interaction(bot, U1)
            await self.B.StaffView().paid.callback(denied)
            denied.response.send_message.assert_awaited_once()
            self.assertEqual(A._orders[order]["state"], "hold")
            # ⑥ 管理者が「入金を確認した」→ クーポンが渡って、スレッドが閉じる
            ok = self.interaction(bot, STAFF)
            await self.B.StaffView().paid.callback(ok)
            self.assertEqual(A._orders[order]["state"], "done")
            sent = " ".join(str(c.args[0]) for c in self.thread.send.await_args_list)
            code = A._orders[order]["result"]["coupon"]
            self.assertIn(code, sent)
            self.thread.edit.assert_awaited_with(archived=True, locked=True)
            self.assertTrue(self.store.get(order)["closed"])
        asyncio.run(run())

    def test_support_via_modal_and_error_paths(self):
        async def run():
            bot = self.bot()
            m = self.B.AmountModal()
            m.amount._value = "abc"
            it = self.interaction(bot, U1)
            await m.on_submit(it)
            it.response.send_message.assert_awaited_once()                       # 数字でなければ、注文を作らない
            self.assertEqual(self.store.open_orders(), [])
            m.amount._value = "50"                                               # 100円未満は、お店が断る
            it2 = self.interaction(bot, U1)
            await m.on_submit(it2)
            self.assertIn("円", it2.followup.send.await_args.args[0])
            self.assertEqual(self.store.open_orders(), [])
            m.amount._value = "300"
            it3 = self.interaction(bot, U1)
            await m.on_submit(it3)
            order, _ = self.store.by_thread(self.thread.id)
            self.assertEqual(A._orders[order]["amount"], 300)
            # 支払いエラーは本人にだけ見える形で返し、スレッドには出さない
            lm = self.B.LinkModal(order)
            lm.link._value = LINK
            it4 = self.interaction(bot, U1)
            with patch.object(G, "receive_payment", AsyncMock(side_effect=G.PayPayError("amount_mismatch", "金額が違います"))):
                await lm.on_submit(it4)
            self.assertIn("金額が違います", it4.followup.send.await_args.args[0])
            self.assertTrue(it4.followup.send.await_args.kwargs["ephemeral"])
        asyncio.run(run())

    def test_open_limit_and_cancel(self):
        async def run():
            bot = self.bot()
            for i in range(self.B.MAX_OPEN_PER_USER):
                self.thread = fake_thread(600 + i)
                await self.B.PanelView().ticket_once.callback(self.interaction(bot, U1))
            self.assertEqual(len(self.store.open_orders()), self.B.MAX_OPEN_PER_USER)
            it = self.interaction(bot, U1)
            await self.B.PanelView().ticket_once.callback(it)                    # 上限を超えたら作らない（スレッドも作らない）
            it.channel.create_thread.assert_not_called()
            self.assertIn("同時に開ける注文", it.followup.send.await_args.args[0])
            self.assertEqual(len(self.store.open_orders()), self.B.MAX_OPEN_PER_USER)
            # 「注文をやめる」
            order, rec = self.store.open_orders()[0]
            c = self.interaction(bot, U1)
            c.channel_id = rec["thread"]
            await self.B.OrderView().cancel.callback(c)
            self.assertTrue(self.store.get(order)["closed"])
            self.assertTrue(A._orders[order].get("hidden_by_owner"))            # お店の「やめる」と同じ（本人が隠した印。30分で自然に消える）
            hidden = [o for o in A._orders.values() if o.get("hidden_by_owner")]
            self.assertEqual(len(hidden), 2)                                    # やめた1件 ＋ 上限を超えて作りかけて取り消した1件
        asyncio.run(run())

    def test_expired_order_is_closed(self):
        async def run():
            bot = self.bot()
            await self.B.PanelView().ticket_once.callback(self.interaction(bot, U1))
            order, _ = self.store.by_thread(self.thread.id)
            A._orders.pop(order)                                                 # 30分で消えた
            await bot.process_order(order)
            self.assertTrue(self.store.get(order)["closed"])
            self.assertIn("期限切れ", self.thread.send.await_args.args[0])
        asyncio.run(run())

    def test_config(self):
        self.assertIsNone(self.B.load_config({}))
        cfg = self.B.load_config({"DISCORD_SHOP_TOKEN": "t", "DISCORD_OWNER_IDS": "123456789012345678, x", "DISCORD_STAFF_CHANNEL_ID": "4242",
                                  "DISCORD_SHOP_GUILD_ID": "555555555555555555"})
        self.assertEqual((cfg.owners, cfg.staff_channel, cfg.guild_id), ({123456789012345678}, 4242, 555555555555555555))
        self.assertIsNone(self.B.start(A) if not os.environ.get("DISCORD_SHOP_TOKEN") else None)     # トークンが無ければ何も起動しない


if __name__ == "__main__":
    unittest.main()
