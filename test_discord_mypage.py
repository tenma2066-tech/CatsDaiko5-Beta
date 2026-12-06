"""👤 マイページ・🎟 クーポンを選ぶ・前の支払いを充てる・失敗したときのボタン（discord_free/mypage.py と bot.py）のテスト。"""
import asyncio
import os
import re
import stat
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
import site_config
from discord_free import aichat, core, invite as I, mypage as M, support

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333
TSUM300 = core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw")      # 300円
TSUM100 = core.tsum_body("line", ["tsum_box"], "a@example.com", "pw")         # 100円


class Base(unittest.TestCase):
    """お店の /run を本物で通す（決済オン）。実行（別プロセス）だけ偽物。"""

    def setUp(self):
        from discord_free import bot as B
        self.B = B
        self.tmp = tempfile.TemporaryDirectory()

        def fake_launch(job_id, job, arguments, slot, transfer_key):
            job.update(status="done", finished=A.time.time(), result={"transfer": "NEWCODE", "confirm": "1234"})
            A._set_slot_locked(slot, None)
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._orders, {}, clear=True), patch.dict(A._hits, {}, clear=True),
                  patch.object(A, "_launch_job", fake_launch), patch.object(A, "_persist_orders"),
                  patch.object(A, "_active_transfers", set()), patch.object(site_config, "REVIEWS_ENABLED", False),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})
        t = self.tmp.name
        self.bot = SimpleNamespace(
            free=self.free, wallet=M.Wallet(os.path.join(t, "wallet.json")), invites=I.Store(os.path.join(t, "inv.json")),
            ai_store=aichat.Store(None), ai_sync=lambda uid: [], tickets=support.TicketStore(os.path.join(t, "tk.json")),
            active={}, cfg=SimpleNamespace(owners={OWNER}), retry_order=AsyncMock(), invite_mine=AsyncMock(),
            ticket_begin=AsyncMock(), panels=SimpleNamespace(all=lambda: []), notify=AsyncMock(), _guild=lambda: None)

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def ia(self, uid=U1):
        return SimpleNamespace(user=SimpleNamespace(id=uid, display_name="客", mention=f"<@{uid}>"), guild=None, channel=None, client=self.bot,
                               response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock(),
                                                        edit_message=AsyncMock(), is_done=lambda: True),
                               followup=SimpleNamespace(send=AsyncMock()))

    def failed_paid(self, body=TSUM300, uid=U1, **more) -> str:
        """支払い済みで、実行に失敗して「やり直せる」状態の注文。"""
        q = self.free.quote(uid, body)
        self.assertTrue(q.ok and q.order, q)
        A._orders[q.order].update(state="paid", retry=True, **more)
        return q.order

    def done_order(self, uid=U1, **fields) -> str:
        oid = "D" + str(len(A._orders))
        A._orders[oid] = {"owner": self.free.shop.owner_of(uid), "state": "done", "amount": 200, "created": time.time(),
                          "summary": "テスト", **fields}
        return oid


class Credit(Base):
    def test_quote_reports_prepaid_and_credit(self):
        old = self.failed_paid()
        same = self.free.quote(U1, core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw2"))   # ログイン情報を直した
        self.assertEqual((same.ok, same.order, same.prepaid, same.amount), (True, old, True, 300))
        ask = self.free.quote(U1, TSUM100)                                         # 今回のほうが安い → 聞く
        self.assertEqual((ask.ok, ask.credit), (False, {"paid": 300, "amount": 100}))
        no = self.free.quote(U1, {**TSUM100, "use_credit": False})
        self.assertTrue(no.ok and no.order != old and not no.prepaid)
        yes = self.free.quote(U1, {**TSUM100, "use_credit": True})
        self.assertEqual((yes.order, yes.prepaid), (old, True))

    def test_reorder_after_failure_does_not_ask_to_pay_again(self):
        old = self.failed_paid()

        async def run():
            x = self.ia()
            wiz = None
            self.bot.free.pay_ready = lambda: True
            await self.B.FreeBot.quote_and_confirm(self.bot, x, wiz, core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw2"))
            self.assertEqual(x.followup.send.await_count, 1)                       # 「お支払いの手順」は出さない
            text, view = x.followup.send.await_args.args[0], x.followup.send.await_args.kwargs["view"]
            self.assertIn("追加のお支払いは要りません", text)
            self.assertIsInstance(view, self.B.PrepaidView)
            self.assertEqual(self.bot.active[U1], ("order", old))
            y = self.ia()
            await view.go.callback(y)
            self.bot.retry_order.assert_awaited_with(y, old)
        asyncio.run(run())

    def test_cheaper_reorder_asks_then_uses_or_pays_new(self):
        old = self.failed_paid()

        async def run():
            x = self.ia()
            q = self.free.quote(U1, TSUM100)
            self.assertFalse(await self.B.show_quote(self.bot, x, TSUM100, q))
            view = x.followup.send.await_args.kwargs["view"]
            self.assertIsInstance(view, self.B.CreditView)
            self.assertIn("300円", x.followup.send.await_args.args[0])
            y = self.ia()
            await view.new.callback(y)                                             # 充てない → 新しく支払う
            v2 = y.followup.send.await_args.kwargs["view"]
            self.assertIsInstance(v2, self.B.PayView)
            self.assertNotEqual(v2.order, old)
            self.assertEqual((v2.amount, v2.body["use_credit"]), (100, False))     # このあとクーポンを使っても、もう聞かれない
            z = self.ia()
            await view.use.callback(z)                                             # 充てる → 払い直しなし
            self.assertIsInstance(z.followup.send.await_args.kwargs["view"], self.B.PrepaidView)
        asyncio.run(run())


class Coupons(Base):
    def test_free_run_uses_or_keeps_an_earlier_paid_order(self):
        """管理者の無料実行：同じ金額の「払って実行できなかった注文」があれば、それを始める。金額がちがえば、その注文は残して無料で実行。"""
        old = self.failed_paid(uid=OWNER)
        job, err = self.free.run_free(OWNER, core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw2"))
        self.assertTrue(job, err)
        self.assertNotEqual(A._orders[old]["state"], "paid")                       # 前の注文が今回の内容で始まった
        old2 = self.failed_paid(uid=OWNER)
        job2, err2 = self.free.run_free(OWNER, TSUM100)                            # 安い内容：聞かずに、無料で別に実行
        self.assertTrue(job2, err2)
        self.assertEqual(A._orders[old2]["state"], "paid")

    def test_stale_ai_plan_does_not_break_mypage(self):
        self.bot.ai_store._d["users"][str(U1)] = {"turns": {"gone": 3}, "files": 1, "bought": {}}
        text, _ = M.page_text(self.bot, U1, self.B.ORDER_STATE_JA)
        self.assertIn("ファイル 1個", text)

    def test_wallet_collects_from_orders_history_and_invite(self):
        kuji_oid = self.done_order(product={"type": "kuji"})
        k, _ = G.coupon_issue_kind("kuji10", 30, "kuji:" + kuji_oid, "t")
        A._orders[kuji_oid]["result"] = {"product": "kuji", "coupon": k}
        nk = G.coupon_issue("X1")                                                  # 完了時の10%引き
        self.done_order(coupon_issued=nk)
        hist_uid = A._uid(self.free.shop.owner_of(U1))                             # 注文は消えたが、履歴に残っている
        G.history_upsert([{"order_id": "OLD1", "created": time.time() - 9 * 86400, "user_id": hist_uid, "amount": 1000, "state": "done",
                           "summary": "", "diag": "", "shop": "ticket", "base": 1000, "lines": "[]", "coupon_kind": None}])
        ps, _ = G.coupon_issue_kind("period", 0 or G.UNLIMITED_DAYS, "ticket:OLD1", "t")
        self.bot.invites.link_manual(U2, U1)
        iv, _ = G.coupon_issue_kind("inv10", 30, f"invite:{U2}:by", "t")
        self.bot.invites.mark_done(U2, {"new": "IV-OTHER", "by": iv})
        other_oid = self.done_order(uid=U2)                                        # ほかの人のクーポンは出さない
        other, _ = G.coupon_issue_kind("kuji5", 30, "kuji:" + other_oid, "t")
        A._orders[other_oid]["result"] = {"product": "kuji", "coupon": other}
        used, _ = G.coupon_issue_kind("kuji5", 30, "kuji:USED", "t")               # 使用済み・期限切れは出さない
        self.bot.wallet.add(U1, [used, "NK-NOPE-NOPE"])
        G.coupon_revoke(used)

        got = M.coupons(self.bot, U1)
        self.assertEqual([c["code"] for c in got], [ps, k, iv, nk])               # 得なものから
        self.assertEqual(M.until(got[0]), "無制限")
        self.assertEqual({c["code"] for c in M.coupons(self.bot, U2)}, {other})
        with patch.dict(A._orders, {}, clear=True):                                # 注文が消えたあとも覚えている
            self.assertEqual({c["code"] for c in M.coupons(self.bot, U1)}, {ps, k, iv, nk})
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.tmp.name, "wallet.json")).st_mode), 0o600)
        self.assertEqual(M.coupons(self.bot, U1, now=time.time() + 40 * 86400), [c for c in got if c["code"] == ps])   # 期限切れ

    def test_history_is_skipped_when_user_code_collides(self):
        hist_uid = A._uid(self.free.shop.owner_of(U1))
        G.history_upsert([{"order_id": "OLD1", "created": time.time(), "user_id": hist_uid, "amount": 1000, "state": "done",
                           "summary": "", "diag": "", "shop": "ticket", "base": 1000, "lines": "[]", "coupon_kind": None}])
        G.coupon_issue_kind("free", 30, "ticket:OLD1", "t")
        self.free.remember(U1)
        self.free.users.put("someone-else", U2)
        with patch.object(A, "_uid", lambda owner: hist_uid):                      # 記号が重なった → 履歴は使わない
            self.assertEqual(M.coupons(self.bot, U1), [])
        self.assertEqual(len(M.coupons(self.bot, U1)), 1)

    def test_pick_coupon_instead_of_typing(self):
        code, _ = G.coupon_issue_kind("kuji10", 30, "kuji:" + self.done_order(), "t")
        self.bot.wallet.add(U1, [code])

        async def run():
            q = self.free.quote(U1, TSUM300)
            pay = self.B.PayView(self.bot, q.order, q.amount, TSUM300)
            btn = next(c for c in pay.children if c.label == "🎟 クーポンを使う")
            x = self.ia()
            await btn.callback(x)
            x.response.send_modal.assert_not_awaited()                             # 持っている → 選ぶ画面
            pick = x.response.send_message.await_args.kwargs["view"]
            sel = next(c for c in pick.children if isinstance(c, self.B.discord.ui.Select))
            self.assertEqual([c.label for c in pick.children if c is not sel], ["✏️ コードを入力", "クーポンを使わない"])
            self.assertEqual([o.value for o in sel.options], [code])
            self.assertIn("10%引き", sel.options[0].label)
            y = self.ia()
            await self.B.coupon_apply(self.bot, y, q.order, q.amount, TSUM300, code.lower())
            text, v = y.followup.send.await_args.args[0], y.followup.send.await_args.kwargs["view"]
            self.assertIn("**270円**（300円から）", text)
            self.assertEqual(v.amount, 270)
            self.assertNotIn(q.order, {o["order"] for o in self.free.recent_orders(U1, 20)})   # クーポンなしの注文は片づけた
            self.assertEqual([c["code"] for c in M.coupons(self.bot, U1)], [code])   # 払わずにやめても、クーポンは一覧に残る（次の注文で選べる）
            again = self.ia()                                                      # 同じ「選ぶ画面」は1回だけ
            pick.used = False
            self.assertFalse(await pick._once(again))
            self.assertTrue(await pick._once(again))
            self.assertIn("もう使いました", again.response.send_message.await_args.args[0])
            late = self.free.quote(U1, core.tsum_body("line", ["tsum_all_lv"], "c@example.com", "pw"))   # 次の注文で、同じクーポンを選び直せる
            w = self.ia()
            await self.B.coupon_apply(self.bot, w, late.order, late.amount, TSUM300, code)
            self.assertEqual(w.followup.send.await_args.kwargs["view"].amount, 270)
            G.coupon_consume(code, w.followup.send.await_args.kwargs["view"].order)
            self.assertEqual(M.coupons(self.bot, U1), [])                          # 使い終わったクーポンは出さない
            z = self.ia(U2)                                                        # 持っていない人 → コードを入れるフォーム
            q2 = self.free.quote(U2, TSUM300)
            pay2 = self.B.PayView(self.bot, q2.order, q2.amount, TSUM300)
            await next(c for c in pay2.children if c.label == "🎟 クーポンを使う").callback(z)
            z.response.send_modal.assert_awaited()
            bad = self.ia(U2)                                                      # 使えないコード → 前の注文のまま払える
            await self.B.coupon_apply(self.bot, bad, q2.order, q2.amount, TSUM300, "NK-NOPE-NOPE")
            self.assertEqual(bad.followup.send.await_args.kwargs["view"].order, q2.order)
        asyncio.run(run())

    def test_free_coupon_of_failed_order_can_be_picked_again(self):
        code = G.coupon_issue_free(7, "t")
        q = self.free.quote(U1, core.with_coupon(TSUM300, code))                   # 0円で実行に入った
        self.assertTrue(q.ok and q.job, q)
        oid = next(k for k, o in A._orders.items() if o.get("coupon") == code)
        A._orders[oid].update(state="paid", retry=True)                            # 実行に失敗した
        got = M.coupons(self.bot, U1)
        self.assertEqual([(c["code"], c["again"]) for c in got], [(code, True)])
        self.assertIn("もう一度使えます", M.coupon_label(got[0]))

        async def run():
            x = self.ia()
            new_body = core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw2")
            q2 = self.free.quote(U1, new_body)                                     # 直した内容で注文し直し → 支払い画面
            await self.B.coupon_apply(self.bot, x, q2.order, q2.amount, new_body, code)
            self.assertIn("追加の料金はかかりません", x.followup.send.await_args.args[0])
            self.assertIsInstance(x.followup.send.await_args.kwargs["view"], self.B.PrepaidView)
        asyncio.run(run())


class Page(Base):
    def test_page_text_and_view(self):
        old = self.failed_paid()
        code, _ = G.coupon_issue_kind("inv10", 30, f"invite:{U1}:new", "t")
        self.bot.invites.set_on(True)
        self.bot.invites.link_manual(U1, U2)
        self.bot.invites.mark_done(U1, {"new": code, "by": None})
        text, orders = M.page_text(self.bot, U1, self.B.ORDER_STATE_JA)
        for word in ("👤 マイページ", "まだ実行できていない注文が 1件", code, "10%引き（招待）", f"<@{U2}>"):
            self.assertIn(word, text)
        self.assertEqual([o["order"] for o in orders], [old])
        empty, none = M.page_text(self.bot, U2, self.B.ORDER_STATE_JA)
        self.assertIn("最近の注文はありません", empty)
        self.assertIn("なし", empty)

        async def run():
            v = self.B.MyPageView(self.bot, orders)
            self.assertEqual(v.children[0].options[0].value, old)                  # 注文を選ぶ
            self.assertEqual([c.label for c in v.children[1:]], ["🧾 購入履歴", "🔗 自分の招待リンク", "🎫 人に相談（チケット）"])
            v2 = self.B.MyPageView(self.bot, none)                                 # 注文が無い人：プルダウンなし
            self.assertEqual([c.label for c in v2.children], ["🧾 購入履歴", "🔗 自分の招待リンク", "🎫 人に相談（チケット）"])
            x = self.ia()
            x.response.is_done = lambda: False
            await self.B.FreeBot.show_mypage(self.bot, x)
            self.assertIn("👤 マイページ", x.followup.send.await_args.args[0])
        asyncio.run(run())

    def test_every_customer_panel_has_mypage(self):
        async def run():
            views = [self.B.panel_view("tsum"), self.B.PersistentPanel(), self.B.BuyPanel(), self.B.AIPanel(), self.B.KujiPanel(),
                     self.B.PspPanel(), I.InvitePanel()]
            for v in views:
                self.assertIn("free:mypage", [getattr(c, "custom_id", None) for c in v.children], type(v).__name__)
                rows = {}
                for c in v.children:                                               # 1段に5個まで（Discord の決まり）
                    rows[c.row] = rows.get(c.row, 0) + (5 if isinstance(c, self.B.discord.ui.Select) else 1)
                self.assertTrue(all(n <= 5 for r, n in rows.items() if r is not None), type(v).__name__)
                self.assertLessEqual(len(v.children), 25)
        asyncio.run(run())
        text = self.B.panel_text("nyanko", True)
        self.assertLess(len(text), 330)
        for word in ("🎮 注文する", "🔄 自分の状況", "👤 マイページ", "📜 利用規約", "🎟 クーポンを使う"):
            self.assertIn(word, text)


class Failed(Base):
    def test_buttons_carry_order_and_game(self):
        async def run():
            v = self.B.failed_view(self.bot, "ORD-1_a", "tsum")
            self.assertEqual([c.custom_id for c in v.children], ["free:rt:ORD-1_a", "free:fix:tsum", "free:tk:ORD-1_a", "free:mystatus"])
            v = self.B.failed_view(self.bot, "ORD2", None, status=False)           # くじ・チケットなどの商品：注文し直す画面は無い
            self.assertEqual([c.custom_id for c in v.children], ["free:rt:ORD2", "free:tk:ORD2"])
            for cls, cid, attr, want in ((self.B.FixButton, "free:fix:puni", "game", "puni"),
                                         (self.B.OrderTicketButton, "free:tk:ORD-1_a", "order_id", "ORD-1_a")):
                m = re.fullmatch(cls.__discord_ui_compiled_template__, cid)       # 再起動のあとも、同じボタンから作り直せる
                self.assertEqual(getattr(await cls.from_custom_id(None, None, m), attr), want)
            self.assertIsNone(re.fullmatch(self.B.FixButton.__discord_ui_compiled_template__, "free:fix:other"))
        asyncio.run(run())
        self.assertEqual(self.B.order_game({"shop": "puni"}), "puni")
        self.assertEqual(self.B.order_game({"shop": "download"}), "nyanko")
        self.assertIsNone(self.B.order_game({"product": "kuji"}))
        self.assertIn("お支払いは引き継がれます", self.B.failed_help(300))
        self.assertIn("同じクーポン・チケットをもう一度選んで", self.B.failed_help(0))
        self.assertNotIn("注文し直す", self.B.failed_help(200, None))             # くじ・チケットなどの商品

    def test_failure_dm_has_all_next_steps(self):
        self.bot.dm = AsyncMock(return_value=True)
        self.bot.login_guard = SimpleNamespace(record=lambda uid: False, many_recent=lambda: False)

        async def run():
            r = {"order": "ORD9", "user": U1, "summary": "ツムツム代行", "amount": 300, "shop": "tsum", "diag": "失敗→再実行可: 理由"}
            await self.B.FreeBot.on_order_change(self.bot, "failed", r)
            uid, text, view = self.bot.dm.await_args.args
            self.assertEqual(uid, U1)
            self.assertIn("次にできること", text)
            self.assertEqual([c.custom_id for c in view.children], ["free:rt:ORD9", "free:fix:tsum", "free:tk:ORD9", "free:mystatus"])
        asyncio.run(run())

    def test_ticket_for_order_is_prefilled_only_for_owner(self):
        old = self.failed_paid(diag="失敗→再実行可: ログインできませんでした")
        self.free.remember(U1)

        async def run():
            x = self.ia()
            await self.B.FreeBot.ticket_begin(self.bot, x, old)
            modal = x.response.send_modal.await_args.args[0]
            self.assertIsInstance(modal, self.B.OrderTicketModal)
            for word in (old, "300円", "ログインできませんでした"):
                self.assertIn(word, modal.body.default)
            y = self.ia(U2)                                                        # ほかの人の注文番号 → 中身は入れない
            await self.B.FreeBot.ticket_begin(self.bot, y, old)
            other = y.response.send_modal.await_args.args[0].body.default
            self.assertIn(old, other)
            self.assertNotIn("ログインできませんでした", other)
            z = self.ia()                                                          # 注文なし → いつものフォーム
            await self.B.FreeBot.ticket_begin(self.bot, z)
            self.assertIsInstance(z.response.send_modal.await_args.args[0], support.TicketModal)
        asyncio.run(run())

    def test_ticket_from_dm_is_created_in_the_shop_server(self):
        class Thing:   # 権限の表のキーにするので、ハッシュできるもの
            def __init__(self, **kw):
                self.__dict__.update(kw)
        made = SimpleNamespace(id=555, mention="<#555>", send=AsyncMock())
        cat = Thing(id=9)
        panel_ch = SimpleNamespace(category=cat)
        guild = SimpleNamespace(id=1, default_role=Thing(id=1), me=Thing(id=2),
                                get_channel=lambda cid: panel_ch if cid == 77 else None,
                                create_text_channel=AsyncMock(return_value=made))
        self.bot._guild = lambda: guild
        self.bot.panels = SimpleNamespace(all=lambda: [(77, 1, "ticket")])
        self.bot.support_status = lambda: ("open", None)
        self.bot.settings = SimpleNamespace(get=lambda k, d=None: d)   # 本物のボットは設定を持つ（サブ管理者のロールを読む）

        async def run():
            x = self.ia()                                                          # DM：guild は無い
            await self.B.FreeBot.ticket_create(self.bot, x, "件名", "注文番号：ORD")
            self.assertIs(guild.create_text_channel.await_args.kwargs["category"], cat)
            self.assertEqual(self.bot.tickets.open_for(U1), 555)
            self.assertIn("<#555>", x.followup.send.await_args.args[0])
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
