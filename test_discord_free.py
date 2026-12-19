"""Discord の無料代行（discord_free.core）のテスト。お店のアプリの /run・/status を本物で通し、実行（別プロセス）だけ偽物にする。"""
import json
import os
import time
import stat
import tempfile
import unittest
from unittest.mock import patch

from pathlib import Path

import app as A
import paypay_gateway as G
import puni_service
import site_config
import tsum_service
from discord_free import core

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class Daily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "d", "discord_free.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_once_per_day_give_back_and_list(self):
        s = core.DailyStore(self.path)
        self.assertFalse(s.used_today(U1))
        self.assertTrue(s.take(U1))
        self.assertFalse(s.take(U1))
        self.assertTrue(s.take(U2))
        self.assertEqual(set(s.users_today()), {str(U1), str(U2)})
        self.assertTrue(core.DailyStore(self.path).used_today(U1))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        s.give_back(U1)
        self.assertTrue(s.take(U1))

    def test_panel_store_remembers_and_forgets(self):
        p = core.PanelStore(os.path.join(self.tmp.name, "p", "panels.json"))
        p.put(10, 100, "nyanko")
        p.put(20, 200, "tsum")
        p.put(10, 101, "nyanko")                                   # 同じチャンネルは上書き
        again = core.PanelStore(p.path)                            # 再起動しても残る
        self.assertEqual(sorted(again.all()), [(10, 101, "nyanko"), (20, 200, "tsum")])
        self.assertEqual(stat.S_IMODE(os.stat(p.path).st_mode), 0o600)
        again.drop(10)
        self.assertEqual(again.all(), [(20, 200, "tsum")])
        self.assertIsNone(again.get(10))

    def test_next_day_resets(self):
        s = core.DailyStore(self.path)
        with patch.object(core, "today", return_value="2026-01-01"):
            self.assertTrue(s.take(U1))
        with patch.object(core, "today", return_value="2026-01-02"):
            self.assertFalse(s.used_today(U1))
            self.assertTrue(s.take(U1))


class Bodies(unittest.TestCase):
    def test_tsum_guest_create_is_alone_and_new(self):
        b = core.tsum_body("line", ["tsum_coin_max", "tsum_guest_create"], "a@b.jp", "pw")["tsum"]
        self.assertEqual((b["mode"], b["menus"]), ("new", ["tsum_guest_create"]))
        self.assertFalse(core.tsum_needs_login("line", ["tsum_guest_create"]))

    def test_unknown_menus_dropped(self):
        self.assertEqual(core.tsum_body("line", ["tsum_score", "tsum_box"])["tsum"]["menus"], ["tsum_box"])
        self.assertEqual(core.puni_body(["puni_hitodama", "puni_deck"])["puni"]["menus"], ["puni_deck"])

    def test_puni_solo_is_one_account(self):
        b = core.puni_body(["puni_deck", "puni_account"], "x@y.jp", "pw")["puni"]
        self.assertEqual((b["mode"], b["menus"], b["qty"], b["login"]), ("new", ["puni_account"], {"puni_account": 1}, ""))
        self.assertFalse(core.puni_needs_login(["puni_account"]))
        self.assertTrue(core.puni_needs_login(["puni_deck"]))

    def test_tsum_coin(self):
        self.assertIn("tsum_coin", core.TSUM_MENUS)
        self.assertEqual(core.tsum_value_menus(["tsum_coin", "tsum_medal", "tsum_box"]), ["tsum_coin", "tsum_medal"])
        b = core.tsum_body("line", ["tsum_coin"], "a@b.jp", "p", {"tsum_coin": 0})["tsum"]
        self.assertEqual(b["qty"], {"tsum_coin": 0})                                     # 0枚にもできる
        self.assertTrue(core.tsum_clash(["tsum_coin", "tsum_coin_max"]))
        self.assertTrue(core.tsum_clash(["tsum_medal_max", "tsum_medal"]))
        self.assertEqual(core.tsum_clash(["tsum_coin", "tsum_medal_max"]), "")

    def test_puni_laps(self):
        b = core.puni_body(["puni_deck", "puni_farm"], "x@y.jp", "pw", {"puni_farm": (29704006, 20)})["puni"]
        self.assertEqual((b["qty"], b["stages"]), ({"puni_farm": 20}, {"puni_farm": 29704006}))
        self.assertEqual(core.puni_lap_menu(["puni_deck", "puni_unlimited"]), ("puni_unlimited", ""))
        self.assertIsNone(core.puni_lap_menu(["puni_farm", "puni_unlimited"])[0])          # 2つ同時は不可
        self.assertEqual(core.parse_stage("２９７０４００６")[0], 29704006)
        self.assertTrue(core.parse_stage("123")[1])

    def test_puni_farm_free_and_prices(self):
        """自動周回 20周（100円）までは1日1回無料の範囲・21周からは有料。回し放題1時間（100円）は無料の範囲。"""
        free = core.Free(A, core.DailyStore(os.path.join(tempfile.mkdtemp(), "f.json")), {OWNER})
        def price(m, n):
            return free.price(core.puni_body([m], "x@y.jp", "pw", {m: (29704006, n)}))
        self.assertEqual((price("puni_farm", 10), price("puni_farm", 20), price("puni_farm", 21)), (50, 100, 150))
        self.assertEqual(price("puni_unlimited", 1), 100)

    def test_with_coupon_is_top_level(self):
        self.assertEqual(core.with_coupon(core.tsum_body("line", ["tsum_box"], "a@b.jp", "p"), "FR-1")["coupon"], "FR-1")

    def test_result_text(self):
        t = core.result_text({"result": {"transfer": "abc123", "confirm": "9999"}})
        self.assertIn("abc123", t)
        self.assertIn("9999", t)
        t = core.result_text({"result": {"puni_account": [{"email": "m@x.jp", "password": "p"}]}, "puni": {"lines": ["OK"]}})
        self.assertIn("m@x.jp", t)
        self.assertFalse(core.has_delivery({"result": None}))
        self.assertTrue(core.has_delivery({"result": {"transfer": "a", "confirm": "b"}}))


class ThroughApp(unittest.TestCase):
    """お店の /run を本物で通す（決済オン）。無料はクーポンで0円実行、超過は未払い注文。実行（別プロセス）だけ偽物。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.launched = []

        def fake_launch(job_id, job, arguments, slot, transfer_key):
            self.launched.append((job.get("mode"), arguments))
            job.update(status="done", finished=A.time.time(), result={"transfer": "NEWCODE", "confirm": "1234"})
            A._set_slot_locked(slot, None)
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._orders, {}, clear=True), patch.dict(A._hits, {}, clear=True),
                  patch.object(A, "_launch_job", fake_launch), patch.object(A, "_persist_orders"),
                  patch.object(A, "_active_transfers", set()),            # 偽の実行はこれを解放しないので毎回空に
                  patch.object(site_config, "REVIEWS_ENABLED", False),   # Discord ではレビュー必須にしない
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),   # 台帳もテストごとに別
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    # ---- 直接計算した金額が、お店が未払い注文で付ける金額と一致する（100円の境目の正しさ）
    def test_price_matches_shop_amount(self):
        cases = [core.tsum_body("line", ["tsum_box"], "a@example.com", "pw"),           # 100
                 core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw"),        # 300
                 core.puni_body(["puni_account"]),                                       # 50
                 core.nyanko_body([], ["全キャラレベルMAX"], [])]                         # にゃんこ
        for body in cases:
            price = self.free.price(body)
            q = self.free.quote(99999999999999999 + cases.index(body), body)            # 毎回違う利用者で衝突回避
            self.assertTrue(q.ok, q.error)
            self.assertEqual(price, q.amount, body)
        self.assertTrue(self.free.price(core.tsum_body("line", ["tsum_box"], "a@b.jp", "p")) <= core.FREE_MAX)
        self.assertTrue(self.free.price(core.tsum_body("line", ["tsum_all_lv"], "a@b.jp", "p")) > core.FREE_MAX)

    def test_nyanko_amounts_reach_the_shop(self):
        """にゃんこのアイテムの個数：お店の /run まで届き、金額は個数に関係なく1件分（MAX と同じ）。"""
        mx = core.nyanko_body(["猫缶", "XP"], [], [])
        some = core.nyanko_body(["猫缶", "XP"], [], [], qty={"猫缶": 1234})
        self.assertEqual(some["items"], ["XP"])                          # 個数を決めたものは qty にだけ
        self.assertEqual(some["qty"], {"猫缶": "1234"})
        self.assertEqual(self.free.price(mx), self.free.price(some))
        q = self.free.quote(88888888888888888, some)
        self.assertTrue(q.ok, q.error)
        self.assertEqual(q.amount, self.free.price(some))
        args = A._orders[q.order]["arguments"]
        self.assertIn("1234", repr(args))                                 # 実行の引数に個数が入っている
        too = core.nyanko_body(["猫缶"], [], [], qty={"猫缶": core.item_limit("猫缶") + 1})
        self.assertFalse(self.free.quote(77777777777777777, too).ok)       # 上限を超えたらお店が断る

    def test_free_run_executes_zero_yen_and_counts_once(self):
        body = core.tsum_body("line", ["tsum_box"], "a@example.com", "pw")
        self.assertTrue(self.free.free_eligible(U1, self.free.price(body)))
        job, err = self.free.run_free(U1, body)
        self.assertTrue(job, err)
        self.assertEqual(self.launched[-1][0], "tsum")                 # 実行に入った
        st = self.free.status(U1, job)
        self.assertEqual(st["status"], "done")
        self.assertIn("NEWCODE", core.result_text(st))                 # レビュー無しで結果が渡る
        self.assertIsNone(self.free.status(U2, job))                   # 別の人からは見えない
        self.assertTrue(self.free.store.used_today(U1))                # 1回使った
        self.assertFalse(self.free.free_eligible(U1, 50))              # 同じ日の2回目は無料にならない

    def test_owner_is_unlimited(self):
        self.assertTrue(self.free.unlimited(OWNER))
        self.assertTrue(self.free.free_eligible(OWNER, 100))
        self.free.store.take(OWNER)
        self.assertTrue(self.free.free_eligible(OWNER, 100))           # 管理者は何度でも
        self.assertTrue(self.free.free_eligible(OWNER, 500))           # 管理者は金額にも関係なく無料
        self.assertFalse(self.free.free_eligible(U1, 101))             # ふつうの人は100円超は対象外

    def test_owner_runs_over_100_for_free(self):
        body = core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw")    # 300円
        job, err = self.free.run_free(OWNER, body)
        self.assertTrue(job, err)
        self.assertEqual(self.launched[-1][0], "tsum")
        self.assertFalse(self.free.store.used_today(OWNER))             # 管理者は回数を数えない

    def test_bad_input_is_rejected_by_shop(self):
        q = self.free.quote(U1, core.tsum_body("line", ["tsum_box"], "09012345678", "pw"))   # 電話番号はNG
        self.assertFalse(q.ok)
        self.assertIn("メールアドレス", q.error)
        q = self.free.quote(U1, core.nyanko_body([], [], []))                                 # 空
        self.assertFalse(q.ok)
        self.assertEqual(self.launched, [])

    def test_free_run_give_back_when_start_fails(self):
        bad = core.tsum_body("line", ["tsum_box"], "09012345678", "pw")   # クーポン付き再実行で弾かれる
        job, err = self.free.run_free(U1, bad)
        self.assertIsNone(job)
        self.assertFalse(self.free.store.used_today(U1))                  # 数えていない

    def test_kyash_pay_wraps_submit_link(self):
        from unittest.mock import MagicMock

        from discord_shop.shop import PayResult
        self.free.shop.submit_link = MagicMock(return_value=PayResult("done", data={"job": "J1"}))
        self.assertEqual(self.free.pay(U1, "o1", "https://kyash.me/payments/x")[:3], ("done", "J1", ""))
        self.free.shop.submit_link = MagicMock(return_value=PayResult("done", data={"result": {"coupon": "FR-AAAA-BBBB"}}))
        self.assertEqual(self.free.pay(U1, "o1", "x")[3]["result"]["coupon"], "FR-AAAA-BBBB")   # 商品はコードを返す
        self.free.shop.submit_link = MagicMock(return_value=PayResult("waiting", "入金確認中", "hold"))
        self.assertEqual(self.free.pay(U1, "o1", "x")[0], "waiting")
        self.free.shop.submit_link = MagicMock(return_value=PayResult("error", "リンクが違います"))
        self.assertEqual(self.free.pay(U1, "o1", "x")[:3], ("error", "", "リンクが違います"))

    def test_over_100_makes_unpaid_order_visible(self):
        q = self.free.quote(U1, core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw"))   # 300円
        self.assertTrue(q.ok and q.amount == 300 and q.order, q)
        self.assertFalse(self.free.free_eligible(U1, q.amount))
        o = self.free.my_order(U1, q.order)
        self.assertEqual((o["state"], o["amount"]), ("unpaid", 300))
        self.assertIsNone(self.free.my_order(U2, q.order))             # 別の人からは見えない

    def test_kyash_ready_reads_available(self):
        with patch.object(A.payments, "available", return_value={"kyash": True, "paypay": False}):
            self.assertTrue(self.free.kyash_ready())
        with patch.object(A.payments, "available", return_value={"kyash": False, "paypay": False}):
            self.assertFalse(self.free.kyash_ready())

    def test_every_offered_menu_prices_and_validates(self):
        for m in core.TSUM_MENUS:
            qty = {k: tsum_service.value_limits(k)[0] for k in core.tsum_value_menus([m])}   # 数量が要るメニューには最小値
            _menus, _q, err = tsum_service.validate_order([m], qty)
            self.assertFalse(err, (m, err))
            self.assertIsNotNone(self.free.price(core.tsum_body("line", [m], "a@b.jp", "p", qty)))
        for m in core.PUNI_MENUS:
            laps = {m: (29704006, puni_service.value_limits(m)[0])} if m in core.PUNI_LAP_MENUS else None
            b = core.puni_body([m], laps=laps)["puni"]
            _menus, _q, _s, err = puni_service.validate_order(b["menus"], b["qty"], b["stages"])
            self.assertFalse(err, (m, err))
            self.assertIsNotNone(self.free.price(core.puni_body([m], laps=laps)))


class PanelButtons(unittest.TestCase):
    """パネルのボタンを押すと、本当に処理が呼ばれる（処理の無いボタンだと「応答しませんでした」になる）。"""

    def test_panel_buttons_call_bot(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B

        async def run():
            for game in core.GAMES:
                client = SimpleNamespace(begin=AsyncMock(), show_my_status=AsyncMock(), show_terms=AsyncMock())
                ia = SimpleNamespace(client=client)
                views = [B.panel_view(game), B.PersistentPanel()]
                for v in views:
                    buttons = {b.custom_id: b for b in v.children}
                    await buttons[f"free:start:{game}"].callback(ia)
                    await buttons["free:mystatus"].callback(ia)
                    await buttons["free:terms"].callback(ia)
                self.assertEqual(client.show_terms.await_count, 2, game)
                self.assertEqual(client.begin.await_count, 2, game)
                self.assertEqual(client.begin.await_args.args[1], game)
                self.assertEqual(client.show_my_status.await_count, 2, game)
        asyncio.run(run())


class TermsAndSupport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_terms_fit_discord_embed_limits(self):
        from discord_free import terms
        parts = terms.chunks()
        self.assertTrue(all(len(p) <= 4096 for p in parts))                 # 説明欄の上限
        self.assertLessEqual(len(parts), 10)                                 # 1回に出せる埋め込みは10個まで
        self.assertLess(sum(map(len, parts)) + len(terms.TITLE) + len(terms.UPDATED), 6000)   # 合計6000文字まで
        self.assertEqual("\n\n".join(parts), terms.body())                   # 1文字も落とさない
        self.assertIn("チケット", terms.body())                                 # お問い合わせはチケットへ

    def test_ticket_store_and_settings(self):
        from discord_free import support
        t = support.TicketStore(os.path.join(self.tmp.name, "s", "t.json"))
        t.add(500, U1)
        self.assertEqual(support.TicketStore(t.path).open_for(U1), 500)     # 再起動しても残る
        self.assertEqual(t.owner_of(500), U1)
        self.assertIsNone(t.open_for(U2))
        self.assertEqual(stat.S_IMODE(os.stat(t.path).st_mode), 0o600)
        t.remove(500)
        self.assertIsNone(t.open_for(U1))
        st = support.Settings(os.path.join(self.tmp.name, "s", "set.json"))
        st.set("lock_public", True)
        self.assertTrue(support.Settings(st.path).get("lock_public"))
        p = core.PanelStore(os.path.join(self.tmp.name, "s", "p.json"))
        p.put(1, 2, "ticket")
        self.assertEqual(p.all(), [(1, 2, "ticket")])                        # チケットのパネルも自動更新の対象

    def test_ticket_name(self):
        from discord_free import support
        self.assertEqual(support.ticket_name("Tenma 太郎!!"), "チケット-tenma-太郎")
        self.assertTrue(support.ticket_name("").startswith("チケット-"))

    def test_ticket_buttons_call_bot(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import support

        async def run():
            client = SimpleNamespace(ticket_begin=AsyncMock(), ticket_close=AsyncMock(), ticket_seen_button=AsyncMock(),
                                     ticket_who=AsyncMock())
            ia = SimpleNamespace(client=client)
            await support.TicketPanel().children[0].callback(ia)
            for btn in support.TicketControls().children:          # 👀 既読にする・🔒 閉じる・🔎 お客さんの情報
                await btn.callback(ia)
            self.assertEqual((client.ticket_begin.await_count, client.ticket_close.await_count), (1, 1))
            self.assertEqual((client.ticket_seen_button.await_count, client.ticket_who.await_count), (1, 1))
        asyncio.run(run())

    def test_lock_keeps_bot_and_owner_writable(self):
        """@everyone を止めると、ボットも書けなくなる。ボット・管理者には送信OKを付けること。"""
        import asyncio

        import discord

        from discord_free import support

        class FakeChannel:
            def __init__(self):
                self.ow, self.calls = {}, []

            def overwrites_for(self, target):
                return discord.PermissionOverwrite(**dict(self.ow.get(target.id, {})))

            async def set_permissions(self, target, overwrite, reason=None):
                self.ow[target.id] = dict((k, v) for k, v in overwrite if v is not None)
                self.calls.append(target.id)

        everyone, me, owner = (discord.Object(id=1), discord.Object(id=2), discord.Object(id=3))
        guild = type("G", (), {"default_role": everyone, "me": me})()

        async def run():
            ch = FakeChannel()
            self.assertTrue(await support.lock_channel(ch, guild, [owner]))
            self.assertEqual({k: ch.ow[1][k] for k in support.LOCKED_FIELDS}, dict.fromkeys(support.LOCKED_FIELDS, False))
            self.assertTrue(ch.ow[2]["send_messages"])                       # ボットは書ける
            self.assertTrue(ch.ow[3]["send_messages"])                       # 管理者も書ける
            self.assertFalse(await support.lock_channel(ch, guild, [owner]))  # 2回目は何も変えない
        asyncio.run(run())


class BotsPassLockedChannels(unittest.TestCase):
    """あとから入れたボット（例：全自動石垢販売BOT）も、締めたチャンネルを見られて・書けること。"""

    def test_bot_roles_are_kept(self):
        import asyncio
        from types import SimpleNamespace

        import discord

        from discord_free import support

        class FakeChannel:
            def __init__(self):
                self.ow = {}

            def overwrites_for(self, target):
                return discord.PermissionOverwrite(**dict(self.ow.get(target.id, {})))

            async def set_permissions(self, target, overwrite, reason=None):
                self.ow[target.id] = dict((k, v) for k, v in overwrite if v is not None)

        bot_role = SimpleNamespace(id=50, is_bot_managed=lambda: True)
        normal = SimpleNamespace(id=51, is_bot_managed=lambda: False)
        everyone, me, verified = discord.Object(id=1), discord.Object(id=2), discord.Object(id=9)
        guild = SimpleNamespace(default_role=everyone, me=me, roles=[everyone, normal, bot_role], owner_id=0,
                                get_member=lambda i: None)

        async def run():
            self.assertEqual(support.bot_roles(guild), [bot_role])                # ふつうのロールは入れない
            keep = await support.keep_list(guild, [])
            self.assertEqual(keep, [bot_role])
            ch = FakeChannel()
            await support.lock_channel(ch, guild, keep)
            self.assertTrue(ch.ow[50]["send_messages"])                          # ボットは書ける
            ch2 = FakeChannel()
            await support.gate_channel(ch2, guild, verified, keep)
            self.assertTrue(ch2.overwrites_for(bot_role).view_channel)            # ボットは見える
            self.assertFalse(ch2.overwrites_for(everyone).view_channel)           # 未認証の人には見せないまま
            self.assertNotIn(51, ch2.ow)
        asyncio.run(run())

    def test_allow_bots_never_hides_or_locks(self):
        """起動時・ボットが入ったときの自動の処理は、ボットの例外を足すだけ。だれかから隠す・止める変更はしない（2026-12-03 の事故）。"""
        import asyncio
        from types import SimpleNamespace

        import discord

        from discord_free import support

        class Ch:
            def __init__(self, cid, ow):
                self.id, self.ow = cid, {k: dict(v) for k, v in ow.items()}

            def overwrites_for(self, t):
                return discord.PermissionOverwrite(**self.ow.get(t.id, {}))

            async def set_permissions(self, t, overwrite, reason=None):
                self.ow[t.id] = dict((k, v) for k, v in overwrite if v is not None)

        everyone, verified = SimpleNamespace(id=1), SimpleNamespace(id=9)
        bot_role = SimpleNamespace(id=50, is_bot_managed=lambda: True)
        verify_ch = Ch(10, {})                                                   # 認証チャンネル：だれでも見える・書ける
        gated = Ch(11, {1: {"view_channel": False}, 9: {"view_channel": True}})  # 認証で隠したチャンネル
        locked = Ch(12, {1: {"send_messages": False}})                          # 公開・書き込み禁止
        admin_only = Ch(13, {1: {"view_channel": False}})                       # 管理者だけ（認証済みにも見せていない）
        guild = SimpleNamespace(default_role=everyone, roles=[bot_role], channels=[verify_ch, gated, locked, admin_only])
        before = {c.id: dict(c.ow.get(1, {})) for c in guild.channels}

        async def run():
            n = await support.allow_bots(guild, verified, skip_ids=())
            self.assertEqual(n, 2)
            self.assertEqual({c.id: dict(c.ow.get(1, {})) for c in guild.channels}, before)   # @everyone は一切変えない
            self.assertTrue(gated.overwrites_for(bot_role).view_channel)
            self.assertTrue(locked.overwrites_for(bot_role).send_messages)
            self.assertNotIn(50, verify_ch.ow)                                   # 締めていないチャンネルは触らない
            self.assertNotIn(50, admin_only.ow)                                  # 管理者だけのチャンネルにボットを入れない
            self.assertEqual(await support.allow_bots(guild, verified, skip_ids=()), 0)   # 2回目は何も変えない
        asyncio.run(run())

    def test_new_bot_role_triggers_open(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        fake = SimpleNamespace(open_for_bots=AsyncMock())
        asyncio.run(B.FreeBot.on_guild_role_create(fake, SimpleNamespace(is_bot_managed=lambda: False, guild=None, name="x")))
        fake.open_for_bots.assert_not_awaited()
        asyncio.run(B.FreeBot.on_guild_role_create(fake, SimpleNamespace(is_bot_managed=lambda: True, guild="G", name="石垢BOT")))
        fake.open_for_bots.assert_awaited_once()


class StatusAndAdmin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_texts(self):
        from discord_free import support
        for key, (icon, label, _d) in support.STATUS.items():
            self.assertIn(f"{icon} **{label}**", support.status_text(key))
            self.assertIn(label, support.ticket_panel_text(key))
        self.assertIn("対応可能", support.status_text("nonexistent"))       # 不明な値は「対応可能」扱い

    def test_set_status_saves_and_refreshes_status_ticket_admin(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import support
        fake = SimpleNamespace(settings=support.Settings(os.path.join(self.tmp.name, "set.json")),
                               refresh_panels=AsyncMock(return_value=3))
        n = asyncio.run(B.FreeBot.set_support_status(fake, "closed"))
        self.assertEqual(n, 3)
        self.assertEqual(fake.refresh_panels.await_args.args[0], {"status", "ticket", "admin_info"})
        self.assertEqual(B.FreeBot.support_status(fake)[0], "closed")
        self.assertEqual(support.Settings(fake.settings.path).get("support_status"), "closed")   # 再起動しても残る

    def test_panel_content_for_each_kind(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B
        from discord_free import support
        st = support.Settings(os.path.join(self.tmp.name, "set.json"))
        st.set("support_status", "slow")
        fake = SimpleNamespace(settings=st, cfg=SimpleNamespace(owners={OWNER}),
                               free=SimpleNamespace(kyash_ready=lambda: True, pay_ready=lambda: True))
        fake.support_status = lambda: B.FreeBot.support_status(fake)

        async def run():
            text, view = await B.FreeBot.panel_content(fake, "status")
            self.assertIn("遅れます", text)
            self.assertIsNone(view)
            text, view = await B.FreeBot.panel_content(fake, "ticket")
            self.assertIn("遅れます", text)
            self.assertIsInstance(view, support.TicketPanel)
            text, view = await B.FreeBot.panel_content(fake, "verify")                 # ふつう：このBotの4桁の認証
            self.assertIsInstance(view, support.VerifyPanel)
            fake.settings.set("verify_external", True)                                   # ベッドロック：案内と利用規約だけ
            text, view = await B.FreeBot.panel_content(fake, "verify")
            self.assertIn("ベッドロック", text)
            self.assertEqual([c.custom_id for c in view.children], ["free:verify:terms"])
            fake.settings.set("verify_external", False)
            fake.settings.set("blocked", [])
            fake.free.store = SimpleNamespace(users_today=lambda: [])
            from discord_free import psp as P
            fake.psp_creds, fake.psp_stock = P.CredStore(None), P.StockStore(None)
            from discord_free import vend as V
            fake.vend = V.Store(None)                                                   # 🥤 自販機の中身
            from discord_free import phanpara as PP
            fake.phanpara_creds = PP.CredStore(None)                                    # 🌀 ファンパレの作業待ち
            ids, total = set(), 0
            for kind in core.ADMIN_KINDS:
                text, view = await B.FreeBot.panel_content(fake, kind)
                self.assertIn("管理者だけ", text)
                ids |= {c.custom_id for c in view.children}
                total += len(view.children)
            self.assertTrue({"free:admin:st:open", "free:admin:st:slow", "free:admin:st:closed", "free:admin:lock",
                             "free:admin:gate", "free:admin:ungate", "free:admin:jobs", "free:admin:today",
                             "free:admin:reset"} <= ids)                      # 前の1枚のボタンは全部4枚のどこかにある
            self.assertTrue({"free:adm:psp", "free:adm:psp:add", "free:adm:psp:stock", "free:adm:pp:min"} <= ids)   # 並べ直しても消えない
            self.assertEqual(len(ids), total)                                 # 同じボタンが2か所に無い
            text, view = await B.FreeBot.panel_content(fake, "tsum")
            self.assertIn("ツムツム", text)
        asyncio.run(run())
        p = core.PanelStore(os.path.join(self.tmp.name, "p.json"))
        p.put(1, 10, "admin")
        p.put(2, 20, "status")
        self.assertEqual(sorted(p.all()), [(1, 10, "admin"), (2, 20, "status")])   # 自動更新の対象

    def test_admin_status_buttons_are_owner_only(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import admin

        def ia(uid, client):
            return SimpleNamespace(user=SimpleNamespace(id=uid), client=client,
                                   response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), is_done=lambda: True),
                                   followup=SimpleNamespace(send=AsyncMock()))

        async def run():
            client = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}), set_support_status=AsyncMock(return_value=2))
            btn = {c.custom_id: c for c in admin.InfoView().children}
            stranger = ia(U1, client)
            await btn["free:admin:st:closed"].callback(stranger)
            self.assertEqual(stranger.response.send_message.await_args.args[0], admin.DENIED)   # 管理者以外は押せない
            client.set_support_status.assert_not_awaited()
            await btn["free:admin:st:closed"].callback(ia(OWNER, client))
            client.set_support_status.assert_awaited_once_with("closed")
        asyncio.run(run())

CATALOG = [{"n": 1, "name": "ネコ", "alt": "ネコビルダー / ネコモヒカン"}, {"n": 2, "name": "タンクネコ", "alt": "ネコカベ / ゴムネコ"},
           {"n": 3, "name": "バトルネコ", "alt": "勇者ネコ / 暗黒ネコ"}, {"n": 30, "name": "ネコ島", "alt": ""}]


class Cats(unittest.TestCase):
    def test_resolve_names_numbers_and_forms(self):
        nums, bad = core.resolve_cats("タンクネコ, 勇者ネコ, 10-12, ２５", CATALOG, A.parse_cat_numbers)
        self.assertEqual(bad, [])
        self.assertEqual(nums, [2, 3, 10, 11, 12, 25])               # 別形態の名前・全角数字・範囲も読む
        nums, bad = core.resolve_cats("ネコ", CATALOG, A.parse_cat_numbers)
        self.assertEqual(nums, [1])                                   # 完全一致を優先（「ネコ」を含むほかのキャラに化けない）
        nums, bad = core.resolve_cats("ネコ島, モヒカン", CATALOG, A.parse_cat_numbers)
        self.assertEqual(nums, [30, 1])                               # 部分一致は1体だけのとき採る
        nums, bad = core.resolve_cats("カベ, そんなキャラ", CATALOG, A.parse_cat_numbers)
        self.assertEqual(nums, [2])
        self.assertEqual(bad, ["そんなキャラ"])
        _nums, bad = core.resolve_cats("ネ", CATALOG, A.parse_cat_numbers)
        self.assertIn("候補が多すぎます", bad[0])                      # あいまいなら取り違えずに聞き返す
        self.assertEqual(core.resolve_cats("1, 1, ネコ", CATALOG, A.parse_cat_numbers)[0], [1])   # 重複は1つに


class ThroughAppMore(ThroughApp):
    def test_cat_settings_price_matches_shop(self):
        body = core.nyanko_body([], [], [], chars="1,2", cat_settings={1: {"base_level": 50, "form": 3, "talents_all": True},
                                                                       2: {"base_level": 50, "form": 3, "talents_all": True}})
        price = self.free.price(body)
        q = self.free.quote(U1, body)
        self.assertTrue(q.ok, q.error)
        self.assertEqual(price, q.amount)
        self.assertGreater(price, 0)

    def test_pct10_coupon_discounts(self):
        import paypay_gateway as G
        code = G.coupon_issue("old-order-1")                           # 10%引き（前のお店でもらったもの）
        body = core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw")   # 300円
        q = self.free.quote(U1, core.with_coupon(body, code))
        self.assertTrue(q.ok, q.error)
        self.assertEqual(q.amount, 270)

    def test_period_coupon_runs_for_zero_yen(self):
        import paypay_gateway as G
        code, _exp = G.coupon_issue_kind("period", 10, "ticket:x", "期間チケット")
        q = self.free.quote(U1, core.with_coupon(core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw"), code))
        self.assertTrue(q.ok and q.job, q)                             # 0円でそのまま実行に入る
        self.assertFalse(self.free.store.used_today(U1))               # 1日の無料は使わない

    def test_buy_ticket_creates_order_with_price(self):
        c = self.free.shop.ticket_once(U1)
        self.assertTrue(c.ok, c.error)
        self.assertEqual(c.amount, A.PRICES["ticket_once"])
        c = self.free.shop.support(U1, 500)
        self.assertTrue(c.ok and c.amount == 500, c)

    def test_product_result_text(self):
        t = core.result_text({"result": {"product": "ticket_once", "coupon": "FR-AAAA-BBBB", "expires": 1800000000}})
        self.assertIn("FR-AAAA-BBBB", t)
        self.assertIn("1回チケット", t)
        self.assertIn("無制限", core.result_text({"result": {"product": "ticket_period", "coupon": "PS-A", "unlimited": True}}))
        self.assertIn("ダウンロード", core.result_text({"result": {"product": "source", "download": True}}))


class BuyPanelButtons(unittest.TestCase):
    def test_buttons_call_bot_and_panel_kind(self):
        import asyncio
        import tempfile as _t
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B

        async def run():
            client = SimpleNamespace(buy=AsyncMock(), show_mypage=AsyncMock())
            v = B.BuyPanel()
            for c in v.children:
                await c.callback(SimpleNamespace(client=client))
            self.assertEqual([a.args[1] for a in client.buy.await_args_list], ["once", "period", "support", "source"])
            client.show_mypage.assert_awaited_once()                             # 👤 マイページ（購入履歴はこの中）
            self.assertIn("1回チケット", B.buy_text(A))
        asyncio.run(run())
        with _t.TemporaryDirectory() as d:
            p = core.PanelStore(d + "/p.json")
            p.put(5, 50, "shop")
            self.assertEqual(p.all(), [(5, 50, "shop")])


class Records(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_import_pages_in_order_without_duplicates(self):
        from discord_free import records
        pages = {None: {"more": True, "reviews": [
                     {"id": 3, "date": "2026/11/29 23:29", "shop": "にゃんこ代行", "stars": 5, "text": "とても早くて助かりました。また使います！"},
                     {"id": 2, "date": "2026/11/28 10:00", "shop": "ツムツム代行", "stars": 4, "text": "丁寧に対応していただきありがとうございます"}]},
                 2: {"more": False, "reviews": [
                     {"id": 1, "date": "2026/11/27 09:00", "shop": "ぷにぷに代行", "stars": 5, "text": "わかりやすくて最高でした。おすすめです！"}]}}

        def fetch(url):
            return pages[int(url.split("before=")[1]) if "before=" in url else None]
        self.assertEqual(records.import_from("https://example.com", fetch), (3, 3))
        self.assertEqual(records.import_from("https://example.com", fetch), (0, 3))        # 2回目は増えない
        import paypay_gateway as G
        rows = G.review_list(10)
        self.assertEqual([r["shop"] for r in rows], ["nyanko", "tsum", "puni"])          # 新しい順（古い順に入れた）
        self.assertEqual(G.review_stats()["count"], 3)
        text = records.panel_text()
        self.assertIn("評価 3件", text)
        self.assertIn("2026/11/29 23:29", text)                                         # 詳しい日時
        self.assertIn("2026/11/27 09:00", records.more_text())
        self.assertTrue(records.has("vps:1"))
        self.assertFalse(records.has("dc:nothing"))
        self.assertLessEqual(len(text), 1990)

    def test_empty_panel_and_check(self):
        from discord_free import records
        self.assertIn("まだ評価はありません", records.panel_text())
        ok, why, _ = records.check(A, 5, "短い")
        self.assertFalse(ok)
        self.assertIn("文字以上", why)
        ok, _why, _ = records.check(A, 6, "とても丁寧で早く、また使いたいと思いました。")
        self.assertFalse(ok)                                                                # 星は1〜5
        ok, why, body = records.check(A, 5, "とても丁寧で早く、また使いたいと思いました。")
        self.assertTrue(ok, why)
        self.assertTrue(records.add("dc:J1", "nyanko", 5, body))
        self.assertFalse(records.add("dc:J1", "nyanko", 5, body))                          # 1つの注文に1件だけ


class Verify(unittest.TestCase):
    def test_answer_accepts_fullwidth(self):
        from discord_free import support
        self.assertTrue(support.answer_ok("４８３２", "4832"))
        self.assertTrue(support.answer_ok(" 4832 ", "4832"))
        self.assertFalse(support.answer_ok("4833", "4832"))

    def _fake(self):
        import discord

        class FakeChannel:
            def __init__(self):
                self.ow, self.calls = {}, []

            def overwrites_for(self, target):
                return discord.PermissionOverwrite(**dict(self.ow.get(target.id, {})))

            async def set_permissions(self, target, overwrite, reason=None):
                self.ow[target.id] = {} if overwrite is None else dict((k, v) for k, v in overwrite if v is not None)
                self.calls.append(target.id)
        everyone, me, owner, role = (discord.Object(id=i) for i in (1, 2, 3, 4))
        guild = type("G", (), {"default_role": everyone, "me": me})()
        return FakeChannel(), guild, owner, role

    def test_gate_order_and_undo(self):
        import asyncio

        from discord_free import support
        ch, guild, owner, role = self._fake()

        async def run():
            self.assertTrue(await support.gate_channel(ch, guild, role, [owner]))
            self.assertEqual(ch.calls[-1], 1)                       # @everyone を隠すのは最後（先に隠すとボット自身が見えなくなる）
            seen = {i: ch.overwrites_for(o).view_channel for i, o in ((1, guild.default_role), (2, guild.me), (3, owner), (4, role))}
            self.assertEqual(seen, {1: False, 2: True, 3: True, 4: True})
            self.assertFalse(await support.gate_channel(ch, guild, role, [owner]))   # 2回目は何も変えない
            self.assertTrue(await support.ungate_channel(ch, guild, role))
            self.assertIsNone(ch.overwrites_for(guild.default_role).view_channel)   # だれでも見える状態に戻る
        asyncio.run(run())

    def test_gate_refuses_without_verify_panel(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B
        fake = SimpleNamespace(panels=SimpleNamespace(all=lambda: [(9, 90, "tsum")]))
        fake.verify_channels = lambda: B.FreeBot.verify_channels(fake)
        msg = asyncio.run(B.FreeBot.gate(fake, guild=None))
        self.assertIn("/setup", msg)                                 # 認証パネルが無いと隠さない（全員が何も見えなくなるため）

    def test_buttons_call_bot(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import support

        async def run():
            c = SimpleNamespace(verify_begin=AsyncMock(), show_terms=AsyncMock(), show_records=AsyncMock())
            ia = SimpleNamespace(client=c)
            for b in support.VerifyPanel().children + B.RecordPanel().children:
                await b.callback(ia)
            self.assertEqual((c.verify_begin.await_count, c.show_terms.await_count, c.show_records.await_count), (1, 1, 8))   # 実績はもっと見る＋7部門（AI 相談・プロスピ・ソスコ・ボク殺3を含む）
            from discord_free import admin
            ids = {x.custom_id for x in admin.ServerView().children}
            self.assertTrue({"free:admin:gate", "free:admin:ungate"} <= ids)
        asyncio.run(run())
        with tempfile.TemporaryDirectory() as d:
            p = core.PanelStore(d + "/p.json")
            p.put(1, 10, "record")
            p.put(2, 20, "verify")
            self.assertEqual(sorted(p.all()), [(1, 10, "record"), (2, 20, "verify")])


class QA(unittest.TestCase):
    """お問い合わせ（AI）。AI は呼ばずに、返事の形だけ偽物にする。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        self.tmp.cleanup()

    def _client(self, *, text="", stop="end_turn", exc=None):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        c = MagicMock()
        if exc is not None:
            c.messages.create.side_effect = exc
        else:
            c.messages.create.return_value = SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])
        return c

    def test_no_key_falls_back_to_ticket(self):
        from discord_free import qa
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertEqual(qa.answer(A, self.free, U1, "無料って何回？", []), qa.FALLBACK)
        self.assertEqual(qa.answer(A, self.free, U1, "   ", []), "質問を入力してください。")

    def test_answers_and_failures(self):
        import anthropic
        import httpx2

        from discord_free import qa
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}):
            c = self._client(text="100円以内なら1日1回無料です。")
            with patch.object(anthropic, "Anthropic", return_value=c):
                self.assertIn("1日1回無料", qa.answer(A, self.free, U1, "無料は？", [{"role": "user", "text": "こんにちは"},
                                                                                {"role": "assistant", "text": "どうぞ"}]))
                kw = c.messages.create.call_args.kwargs
                self.assertEqual(kw["model"], __import__("qa_bot").MODEL)
                self.assertEqual([m["role"] for m in kw["messages"]], ["user", "assistant", "user"])   # 会話の続き
                self.assertIn("今日の無料：まだ使える", kw["system"])                                      # 本人の状況
            with patch.object(anthropic, "Anthropic", return_value=self._client(stop="refusal", text="x")):
                self.assertEqual(qa.answer(A, self.free, U1, "q", []), qa.FALLBACK)                    # 断られたら人へ
            err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
            with patch.object(anthropic, "Anthropic", return_value=self._client(exc=err)):
                self.assertEqual(qa.answer(A, self.free, U1, "q", []), qa.FALLBACK)                    # 通信エラー
            with patch.object(anthropic, "Anthropic", return_value=self._client(text="途中まで", stop="max_tokens")):
                self.assertIn("続き", qa.answer(A, self.free, U1, "q", []))

    def test_workspace_header(self):
        from discord_free import qa
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test", "ANTHROPIC_WORKSPACE_ID": "wrkspc_abc"}):
            self.assertEqual(qa.make_client()._custom_headers.get("anthropic-workspace-id"), "wrkspc_abc")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test", "ANTHROPIC_WORKSPACE_ID": ""}):
            self.assertNotIn("anthropic-workspace-id", qa.make_client()._custom_headers)

    def test_prompt_is_for_discord_not_the_closed_web_shop(self):
        from discord_free import qa
        p = qa.system_prompt(A)
        for word in ("Kyash", "1日1回まで無料", "🎟 クーポンを使う", "🎫 人に相談", "コインMAX"):
            self.assertIn(word, p)
        for web in ("/nyanko", "PayPay の送金リンク", "注文番号で呼び戻"):
            self.assertNotIn(web, p)                                              # 閉じた Web のお店の手順は書かない
        self.assertIn("管理者", qa.status_text(self.free, OWNER, None))
        self.free.store.take(U1)
        self.assertIn("もう使った", qa.status_text(self.free, U1, None))

    def test_ask_keeps_history_and_limits_rate(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        fake = SimpleNamespace(_qa_hits={}, qa_hist={}, free=self.free, active={},
                               QA_LIMIT=2, QA_WINDOW=600, QA_KEEP=1800, is_blocked=lambda uid: False)

        def ia():
            return SimpleNamespace(user=SimpleNamespace(id=U1), response=SimpleNamespace(defer=AsyncMock()),
                                   followup=SimpleNamespace(send=AsyncMock()))

        async def run():
            with patch("discord_free.qa.answer", return_value="こたえ") as ans:
                for q in ("1つ目", "2つ目"):
                    await B.FreeBot.qa_ask(fake, ia(), q)
                self.assertEqual(len(ans.call_args.args[4]), 2)                    # 2問目には1問目の会話が付く
                third = ia()
                await B.FreeBot.qa_ask(fake, third, "3つ目")
                self.assertIn("続いています", third.followup.send.await_args.args[0])   # 連投は止める
                self.assertEqual(ans.call_count, 2)
        asyncio.run(run())

    def test_panel_buttons(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B

        async def run():
            ia = SimpleNamespace(client=SimpleNamespace(ticket_begin=AsyncMock()), response=SimpleNamespace(send_modal=AsyncMock()))
            ask, ticket = B.QAPanel().children
            await ask.callback(ia)
            await ticket.callback(ia)
            self.assertIsInstance(ia.response.send_modal.await_args.args[0], B.QuestionModal)
            ia.client.ticket_begin.assert_awaited_once()
        asyncio.run(run())
        with tempfile.TemporaryDirectory() as d:
            p = core.PanelStore(d + "/p.json")
            p.put(1, 10, "qa")
            self.assertEqual(p.all(), [(1, 10, "qa")])


class MedalAndKyashLink(unittest.TestCase):
    def test_parse_value(self):
        self.assertEqual(core.parse_value("１，０００，０００", 1, 100000000), (1000000, ""))
        self.assertEqual(core.parse_value(" 50000 ", 1, 100000000)[0], 50000)
        self.assertIsNone(core.parse_value("0", 1, 100000000)[0])                  # 範囲外
        self.assertIsNone(core.parse_value("1億", 1, 100000000)[0])                # 漢数字の単位は読まない
        self.assertIsNone(core.parse_value("", 1, 100000000)[0])

    def test_medal_body_and_value_menus(self):
        self.assertEqual(core.tsum_value_menus(["tsum_box", "tsum_medal"]), ["tsum_medal"])
        b = core.tsum_body("line", ["tsum_medal", "tsum_box"], "a@b.jp", "p", {"tsum_medal": 5000, "tsum_coin": 9})["tsum"]
        self.assertEqual(b["qty"], {"tsum_medal": 5000})                           # 選んでいないメニューの数量は捨てる
        _m, q, err = tsum_service.validate_order(b["menus"], b["qty"])
        self.assertEqual((q, err), ({"tsum_medal": 5000}, ""))

    def test_kyash_link_ok(self):
        self.assertTrue(core.kyash_link_ok("https://kyash.me/payments/AbCdEf123"))
        self.assertTrue(core.kyash_link_ok("送金します https://kyash.me/payments/AbCdEf123 よろしく"))
        for bad in ("https://kyash.co/v/QyqeTMNBj3jB", "https://kyash.me/modecomet23", "https://pay.paypay.ne.jp/abcdef123456",
                    "kyash.me/payments/AbCdEf123", ""):
            self.assertFalse(core.kyash_link_ok(bad), bad)

    def test_modals_have_value_boxes(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B

        async def run():
            v = SimpleNamespace(game="tsum", bot=None)
            m = B.LoginModal(v, "line", ["tsum_medal"])
            self.assertEqual(len(m.children), 3)                                   # メール・パスワード・メダルの枚数
            self.assertIn("メダル", m.children[2].label)
            self.assertEqual(len(B.ValueModal(v, "new", ["tsum_medal"]).children), 1)
            m.boxes["tsum_medal"]._value = "abc"
            self.assertIn("メダル指定", B._read_values(m.boxes)[1])
            m.boxes["tsum_medal"]._value = "３０００"
            self.assertEqual(B._read_values(m.boxes), ({"tsum_medal": 3000}, ""))
        asyncio.run(run())


class ThroughAppMedal(ThroughApp):
    def test_medal_order_prices_and_runs(self):
        body = core.tsum_body("line", ["tsum_medal"], "a@example.com", "pw", {"tsum_medal": 12345})
        self.assertEqual(self.free.price(body), A.PRICES["tsum_medal"])
        q = self.free.quote(U1, body)
        self.assertTrue(q.ok and q.amount == A.PRICES["tsum_medal"], q)
        job, err = self.free.run_free(U2, core.tsum_body("line", ["tsum_medal"], "b@example.com", "pw", {"tsum_medal": 12345}))
        self.assertTrue(job, err)
        self.assertEqual(self.launched[-1][1][0]["qty"], {"tsum_medal": 12345})   # 枚数が実行まで届く


class ReviewFirst(unittest.TestCase):
    """完了した代行は、感想を書いてから結果を渡す（管理者は不要）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")
        self.p.start()
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        self.B = B
        self.fake = SimpleNamespace(free=core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER}),
                                    _review_fails={}, REVIEW_SAVE_TRIES=2, refresh_panels=AsyncMock(),
                                    _review_rejects={}, REVIEW_REJECT_TRIES=3)
        self.fake.reviewed = lambda k: B.FreeBot.reviewed(self.fake, k)

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_review_counts_for_job_and_order_keys(self):
        """実行の番号で感想を書いた注文を、注文の番号の画面から開いても、もう一度書かせない（逆も）。"""
        from discord_free import records
        with patch.dict(A._orders, {"ORD1": {"owner": "x", "state": "done", "job_id": "JOB1", "amount": 0, "created": 1}}, clear=True):
            self.assertFalse(self.fake.reviewed("dc:ORD1"))
            records.add("dc:JOB1", "nyanko", 5, "とても丁寧で早く、また使いたいと思いました。")
            self.assertTrue(self.fake.reviewed("dc:ORD1"))
            self.assertTrue(self.fake.reviewed("dc:JOB1"))
            self.assertFalse(self.fake.reviewed("dc:OTHER"))

    def test_next_order_waits_for_review(self):
        """完了した代行の感想を書くまで、次の注文に進めない（受け取るものが無いツムツムも）。管理者・古い注文・商品は対象外。"""
        import time as _t
        from discord_free import records
        me = self.fake.free.shop.owner_of(U1)
        now = _t.time()
        orders = {"T1": {"owner": me, "state": "done", "job": {"mode": "tsum"}, "amount": 0, "created": now - 60, "summary": "ツムツム代行"},
                  "OLD": {"owner": me, "state": "done", "amount": 0, "created": now - 40 * 86400},
                  "TK": {"owner": me, "state": "done", "product": {"type": "once"}, "amount": 100, "created": now}}
        with patch.dict(A._orders, orders, clear=True):
            self.assertEqual(self.B.FreeBot.pending_review(self.fake, U1)[:2], ("dc:T1", "tsum"))
            self.assertIsNone(self.B.FreeBot.pending_review(self.fake, OWNER))          # 管理者は止めない
            records.add("dc:T1", "tsum", 5, "ツムツムの代行がとても早くて助かりました。")
            self.assertIsNone(self.B.FreeBot.pending_review(self.fake, U1))             # 書いたら進める（古い注文・商品は数えない）

    def _ia(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        return SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))

    def test_result_view(self):
        import asyncio

        async def run():
            head, v = await self.B.FreeBot.result_view(self.fake, OWNER, "dc:J1", "nyanko", "CODE")
            self.assertEqual(head, "✅ 完了しました！")
            self.assertIn("🔑 結果を見る", [c.label for c in v.children])              # 管理者はそのまま
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:J1", "nyanko", "CODE")
            self.assertEqual(head, self.B.REVIEW_FIRST)
            self.assertEqual([c.label for c in v.children], ["⭐ 感想を書いて結果を受け取る"])   # お客さんは感想が先
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:J1", "nyanko", "CODE", must_review=False)
            self.assertIn("🔑 結果を見る", [c.label for c in v.children])              # 途中で止まった注文などは不要
            from discord_free import records
            records.add("dc:J1", "nyanko", 5, "とても丁寧で早く、また使いたいと思いました。")
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:J1", "nyanko", "CODE")
            self.assertEqual([c.label for c in v.children], ["🔑 結果を見る"])         # もう書いた人はそのまま
        asyncio.run(run())

    def test_submit_reveals_and_retries(self):
        import asyncio

        async def run():
            bad = self._ia()
            await self.B.FreeBot.review_submit(self.fake, bad, "dc:J2", "tsum", "5", "短い", reveal="NEWCODE")
            msg = bad.followup.send.await_args
            self.assertNotIn("NEWCODE", msg.args[0])                                     # 検査に落ちたら結果は出さない
            self.assertEqual(msg.kwargs["view"].children[0].label, "⭐ もう一度書く")
            good = self._ia()
            await self.B.FreeBot.review_submit(self.fake, good, "dc:J2", "tsum", "5",
                                               "とても丁寧で早く、また使いたいと思いました。", reveal="NEWCODE")
            self.assertIn("NEWCODE", good.followup.send.await_args.args[0])              # 書いたらその場で結果
            self.fake.refresh_panels.assert_awaited_with({"record"})
            again = self._ia()
            await self.B.FreeBot.review_submit(self.fake, again, "dc:J2", "tsum", "4",
                                               "二回目もとても丁寧で早かったです。ありがとう。", reveal="NEWCODE")
            self.assertIn("もういただいています", again.followup.send.await_args.args[0])
            self.assertIn("NEWCODE", again.followup.send.await_args.args[0])             # 2回目でも結果は渡す

        asyncio.run(run())

    def test_review_button_survives_restart(self):
        """感想ボタンは番号をボタンに持つ → 再起動後も同じボタンから作り直せる。結果の文はボタンに入れない。"""
        import asyncio
        import re
        from types import SimpleNamespace
        b = self.B.review_button("dc:J1a-2", "tsum", reveal="SECRET", label="⭐ 感想を書いて結果を受け取る")
        cid = b.item.custom_id
        self.assertNotIn("SECRET", cid)
        self.assertLessEqual(len(cid), 100)
        m = re.fullmatch(self.B.ReviewButton.__discord_ui_compiled_template__, cid)
        again = asyncio.run(self.B.ReviewButton.from_custom_id(None, SimpleNamespace(label="x"), m))
        self.assertEqual((again.key, again.shop, again.must), ("dc:J1a-2", "tsum", True))

    def test_lookup_finds_result_at_submit(self):
        import asyncio
        from types import SimpleNamespace
        self.fake.secret_for = lambda uid, key: "LOOKED" if uid == U1 else None

        async def run():
            with patch("discord_free.records.check", return_value=(True, "", "とても丁寧で早く、また使いたいと思いました。")):
                ia = self._ia()
                ia.user = SimpleNamespace(id=U1)
                await self.B.FreeBot.review_submit(self.fake, ia, "dc:J7", "nyanko", "5", "x", lookup=True)
                self.assertIn("LOOKED", ia.followup.send.await_args.args[0])
        asyncio.run(run())

    def test_rejected_never_delivers_without_review(self):
        """感想は必須：何回弾かれても、感想が通るまで結果は渡さない（3回目からは書き方のコツとチケットの案内）。"""
        import asyncio

        async def run():
            sends = []
            for _ in range(5):
                ia = self._ia()
                await self.B.FreeBot.review_submit(self.fake, ia, "dc:J9", "nyanko", "5", "短い", reveal="NEWCODE")
                sends.append(ia.followup.send.await_args.args[0])
            self.assertTrue(all("NEWCODE" not in x for x in sends))
            self.assertNotIn("チケット", sends[0])
            self.assertIn("チケット", sends[2])
        asyncio.run(run())

    def test_save_failures_still_deliver(self):
        import asyncio
        from discord_free import records

        async def run():
            with patch.object(records, "add", side_effect=RuntimeError("db")):
                first = self._ia()
                await self.B.FreeBot.review_submit(self.fake, first, "dc:J3", "nyanko", "5",
                                                   "とても丁寧で早く、また使いたいと思いました。", reveal="NEWCODE")
                self.assertNotIn("NEWCODE", first.followup.send.await_args.args[0])
                second = self._ia()
                await self.B.FreeBot.review_submit(self.fake, second, "dc:J3", "nyanko", "5",
                                                   "とても丁寧で早く、また使いたいと思いました。", reveal="NEWCODE")
                self.assertIn("NEWCODE", second.followup.send.await_args.args[0])        # お店の不調でお客さんを止めない
        asyncio.run(run())


class RecordLook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    @staticmethod
    def _size(e):
        return len(e.title or "") + len(e.description or "") + len(e.footer.text or "") + sum(len(f.name) + len(f.value) for f in e.fields)

    def test_embed_fits_and_shows_everything(self):
        from discord_free import bot as B
        from discord_free import records
        self.assertIn("まだ評価はありません", B.record_embed().description)
        long = "とても丁寧で早く、また使いたいと思いました。" * 20                       # 長い感想（400文字）
        for i in range(30):
            records.add(f"dc:{i}", ("nyanko", "tsum", "puni")[i % 3], 5 - (i % 3), long[:400])
        e = B.record_embed()
        self.assertIn("評価 30件", e.description)
        self.assertIn("★5 ", e.description)                                             # 棒グラフ
        self.assertIn("部門ごと", [f.name for f in e.fields])
        self.assertLessEqual(len(e.fields), 25)
        self.assertTrue(all(len(f.value) <= 1024 for f in e.fields))
        self.assertLessEqual(self._size(e), 6000)                                       # 埋め込みの上限
        lst = B.record_list_embed()
        self.assertEqual(len(lst.fields), 20)
        self.assertLessEqual(self._size(lst), 6000)
        only = B.record_list_embed("tsum")
        self.assertTrue(only.fields and all("ツムツム" in f.name for f in only.fields))  # 部門で絞れる
        self.assertIn("🕒 ", only.fields[0].value)                                       # 詳しい日時

    def test_recent_shows_every_department(self):
        """にゃんこが大量でも、最近の感想にツムツム・ぷにぷにが出る。"""
        from discord_free import bot as B
        from discord_free import records
        records.add("dc:t", "tsum", 5, "ツムツムの代行がとても早くて助かりました。")
        records.add("dc:p", "puni", 5, "ぷにぷにの代行がとても丁寧で助かりました。")
        for i in range(20):
            records.add(f"dc:n{i}", "nyanko", 5, "にゃんこの代行がとても早くて助かりました。")
        shops = [r["shop"] for r in records.recent_mixed()]
        self.assertEqual((shops.count("nyanko"), shops.count("tsum"), shops.count("puni")), (2, 1, 1))
        per = " ".join(f.value for f in B.record_embed().fields if f.name == "部門ごと")   # パネルは合計だけ（感想は1件ずつ投稿）
        self.assertIn("ツムツム", per)
        self.assertIn("ぷにぷに", per)

    def test_bars(self):
        from discord_free import records
        b = records.bars({5: 10, 4: 5, 3: 0, 2: 0, 1: 1}).splitlines()
        self.assertEqual(len(b), 5)
        self.assertTrue(b[0].startswith("★5 ██████████████"))
        self.assertEqual(len({len(x) for x in b}), 1)                                  # 行の長さが揃う
        self.assertTrue(b[4].startswith("★1 █░"))                                      # 1件でも1マスは出る
        self.assertTrue(b[2].startswith("★3 ░"))                                       # 0件は空

    def test_buttons(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B

        async def run():
            c = SimpleNamespace(show_records=AsyncMock())
            for b in B.RecordPanel().children:
                await b.callback(SimpleNamespace(client=c))
            self.assertEqual([a.args[1] for a in c.show_records.await_args_list], [None, "nyanko", "tsum", "puni", "ai", "psp", "vend", "boku"])
        asyncio.run(run())


class AdminPanels(unittest.TestCase):
    """管理パネル（4枚）の中身。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        from types import SimpleNamespace

        from discord_free import support
        self.bot = SimpleNamespace(settings=support.Settings(os.path.join(self.tmp.name, "s.json")),
                                   free=core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER}),
                                   active={}, tickets=support.TicketStore(os.path.join(self.tmp.name, "t.json")),
                                   cfg=SimpleNamespace(owners={OWNER}))

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_panel_store_keeps_four_admin_panels_in_one_channel(self):
        p = core.PanelStore(os.path.join(self.tmp.name, "p.json"))
        for i, kind in enumerate(core.ADMIN_KINDS):
            p.put(p.key_for(7, kind), 100 + i, kind)
        p.put(p.key_for(7, "tsum"), 200, "tsum")                       # ほかの種類は1チャンネル1枚（キーはチャンネルID）
        self.assertEqual(sorted(k for _k, c, _m, k in p.entries() if c == 7), sorted(core.ADMIN_KINDS + ("tsum",)))
        self.assertEqual(p.key_for(7, "tsum"), "7")
        self.assertEqual(p.key_for(7, "admin_users"), "7#admin_users")

    def test_sales_counts_only_paid_and_free_runs(self):
        from discord_free import admin
        now = A.time.time()
        with G._ledger() as db:
            for oid, amount, state, shop, ago in (("a", 300, "done", "tsum", 60), ("b", 120, "paid", "nyanko", 120),
                                                  ("c", 0, "done", "nyanko", 30), ("d", 500, "unpaid", "puni", 10),
                                                  ("e", 1000, "done", "ticket", 3 * 86400)):
                db.execute("INSERT INTO history(order_id, created, updated, amount, state, shop) VALUES(?,?,?,?,?,?)",
                           (oid, now - ago, now, amount, state, shop))
        today = admin.sales(G, admin._day_start(0))
        week = admin.sales(G, admin._day_start(6))
        self.assertEqual((today["yen"], today["paid"], today["free"]), (420, 2, 1))   # 未払いは数えない
        self.assertEqual(week["yen"], 1420)
        self.assertIn("今日", admin.sales_text(G))

    def test_block_lookup_and_text(self):
        from discord_free import admin
        admin.set_blocked(self.bot, U1, True)
        self.assertEqual(admin.blocked_ids(self.bot), [U1])
        self.assertIn("ブロック中", admin.lookup_text(self.bot, U1))
        admin.set_blocked(self.bot, U1, False)
        self.assertEqual(admin.blocked_ids(self.bot), [])
        self.bot.free.store.take(U2)
        self.assertIn("使用済み", admin.lookup_text(self.bot, U2))
        self.assertIn("管理者", admin.lookup_text(self.bot, OWNER))
        self.assertIn("今日の無料利用：**1人**", admin.section_text("admin_users", self.bot))

    def test_pause_shows_on_panel_and_toggles(self):
        import admin_ops

        from discord_free import admin
        from discord_free import bot as B
        self.assertNotIn("一時停止", B.panel_text("tsum", True))
        admin_ops.set_paused(["tsum"], [], "", known_menus=[])
        self.assertIn("一時停止", B.panel_text("tsum", True))              # パネルに出る
        self.assertNotIn("一時停止", B.panel_text("nyanko", True))
        self.assertIn("⏸ 停止中", admin.pause_text())
        self.assertIn("受付停止中", admin.section_text("admin_orders", self.bot))

    def test_recent_and_jobs_text(self):
        from discord_free import admin
        with patch.dict(A._orders, {"x": {"created": A.time.time(), "state": "done", "amount": 0, "summary": "【無料クーポン】ツムツム代行／コインMAX"}},
                        clear=True), patch.dict(A._jobs, {}, clear=True):
            self.assertIn("無料", admin.recent_text(A))
            self.assertIn("ありません", admin.jobs_text(A))

    def test_every_admin_button_has_an_action(self):
        import asyncio

        from discord_free import admin

        async def run():
            for cls in admin.VIEWS.values():
                for b in cls().children:
                    self.assertTrue(b.custom_id.startswith(("free:adm", "emg:")), b.custom_id)   # emg:＝VPS の緊急用ボットと共通
                    self.assertIn("callback", b.__dict__)                  # 処理の無いボタンを置かない
        asyncio.run(run())
        self.assertEqual(len({b.custom_id for cls in admin.VIEWS.values() for b in cls().children}),
                         sum(len(cls().children) for cls in admin.VIEWS.values()))   # custom_id がかぶらない

    def test_begin_refuses_blocked_and_paused(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import admin_ops

        from discord_free import admin
        from discord_free import bot as B
        self.bot.is_blocked = lambda uid: B.FreeBot.is_blocked(self.bot, uid)
        from discord_free import watch
        self.bot.login_guard = watch.LoginGuard()
        self.bot.login_wait_text = lambda uid: B.FreeBot.login_wait_text(self.bot, uid)
        self.bot.pending_review = lambda uid: None   # 感想待ちの注文は無い（感想の確認は ReviewFirst で見る）

        def ia(uid):
            return SimpleNamespace(user=SimpleNamespace(id=uid), response=SimpleNamespace(send_message=AsyncMock()))

        async def run():
            admin.set_blocked(self.bot, U1, True)
            x = ia(U1)
            await B.FreeBot.begin(self.bot, x, "tsum")
            self.assertEqual(x.response.send_message.await_args.args[0], B.BLOCKED_MSG)
            admin_ops.set_paused(["tsum"], [], "", known_menus=[])
            y = ia(U2)
            await B.FreeBot.begin(self.bot, y, "tsum")
            self.assertIn("一時停止", y.response.send_message.await_args.args[0])
            admin_ops.set_paused([], [], "", known_menus=[])
            self.bot.login_guard.record(U2, now=time.time())                 # ログインの失敗が続いた人は、しばらくツム・ぷにを止める
            self.bot.login_guard.record(U2, now=time.time())
            z = ia(U2)
            await B.FreeBot.begin(self.bot, z, "tsum")
            self.assertIn("お待ちください", z.response.send_message.await_args.args[0])
        asyncio.run(run())


class PricesPanel(unittest.TestCase):
    """💴 料金・割引（管理パネル5枚目）。"""

    def setUp(self):
        import payments
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (dict(A.PRICES), core.FREE_MAX, payments.PAYPAY_OFF_PCT)
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.object(A, "_PRICES_FILE", os.path.join(self.tmp.name, "prices.json")),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()

    def tearDown(self):
        import payments
        for x in reversed(self.p):
            x.stop()
        A.PRICES.clear()
        A.PRICES.update(self.saved[0])
        core.FREE_MAX, payments.PAYPAY_OFF_PCT = self.saved[1], self.saved[2]
        self.tmp.cleanup()

    def _ia(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import support
        client = SimpleNamespace(settings=support.Settings(os.path.join(self.tmp.name, "s.json")), refresh_panels=AsyncMock(),
                                 free=SimpleNamespace(A=A), cfg=SimpleNamespace(owners={OWNER}))
        return SimpleNamespace(user=SimpleNamespace(id=OWNER), client=client,
                               response=SimpleNamespace(send_message=AsyncMock(), is_done=lambda: False))

    def test_price_change_uses_shop_save_and_validation(self):
        import asyncio

        from discord_free import admin

        async def run():
            m = admin.PriceModal(A, "tsum_box")
            m.yen._value = "150"
            ia = self._ia()
            await m.on_submit(ia)
            self.assertEqual(A.PRICES["tsum_box"], 150)
            self.assertIn("→ 150円", ia.response.send_message.await_args.args[0])
            self.assertTrue(os.path.exists(A._PRICES_FILE))                         # お店と同じ prices.json に保存
            m.yen._value = "0"
            bad = self._ia()
            await m.on_submit(bad)
            self.assertIn("1〜100,000", bad.response.send_message.await_args.args[0])  # お店と同じ検査
            self.assertEqual(A.PRICES["tsum_box"], 150)
        asyncio.run(run())
        self.assertEqual(core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json"))).price(
            core.tsum_body("line", ["tsum_box"], "a@b.jp", "p")), 150)              # 金額の計算にもすぐ効く

    def test_discount_free_rule_and_settings(self):
        import asyncio

        import payments

        from discord_free import admin, terms

        async def run():
            ia = self._ia()
            off = admin.OffModal()
            off.pct._value = "0"
            await off.on_submit(ia)
            self.assertEqual(payments.PAYPAY_OFF_PCT, 0)
            fr = admin.FreeRuleModal()
            fr.yen._value = "200"
            await fr.on_submit(ia)
            self.assertEqual(core.FREE_MAX, 200)
            self.assertIn("200円以内", terms.body())                                 # 規約も変わる
            core.FREE_MAX, payments.PAYPAY_OFF_PCT = 100, 20
            admin.apply_settings(ia.client.settings)                                 # 再起動しても戻る
            self.assertEqual((core.FREE_MAX, payments.PAYPAY_OFF_PCT), (200, 0))
            fr.yen._value = "0"
            await fr.on_submit(ia)
            self.assertIn("無料枠なし", core.free_rule())
            self.assertNotIn("無料枠", terms.body())                         # 無料をやめたら、規約から無料の条を外す
            f = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")))
            self.assertFalse(f.free_eligible(U1, 0))                                 # お休み中は無料にならない
        asyncio.run(run())

    def test_sale_and_min_order(self):
        import asyncio

        import admin_ops

        from discord_free import admin

        async def run():
            sm = admin.SaleModal()
            sm.pct._value, sm.hours._value, sm.shops._value, sm.label._value = "15", "24", "ツムツム、ぷに", "冬"
            await sm.on_submit(self._ia())
            self.assertEqual((admin_ops.sale_pct("tsum"), admin_ops.sale_pct("puni"), admin_ops.sale_pct("nyanko")), (15, 15, 0))
            mm = admin.MinOrderModal()
            mm.boxes["nyanko"]._value = "300"
            await mm.on_submit(self._ia())
            self.assertEqual(admin_ops.min_order("nyanko"), 300)
            s = admin.money_summary()
            self.assertIn("15%引き", s)
            self.assertIn("300円〜", s)
            sm.pct._value = "0"
            await sm.on_submit(self._ia())
            self.assertIsNone(admin_ops.sale())
        asyncio.run(run())

    def test_price_list_and_edit_view(self):
        import asyncio

        from discord_free import admin
        text = admin.prices_text(A)
        for label in admin.PRICE_GROUPS.values():
            self.assertIn(label, text)
        self.assertEqual({admin.price_group(k) for k in A.PRICES}, set(admin.PRICE_GROUPS))

        async def run():
            for g in admin.PRICE_GROUPS:
                opts = admin.PriceEditView(A, g).children[0].options
                self.assertTrue(1 <= len(opts) <= 25, g)                          # 選択肢は25個まで
        asyncio.run(run())


class OrdersRecallRetryAdmin(ThroughApp):
    """やり直し・クーポンの案内・最近の注文・管理者の注文操作（お店の /run・台帳を本物で通す）。"""

    def setUp(self):
        super().setUp()
        self.fail_next = False
        orig = A._launch_job

        def launch(job_id, job, arguments, slot, transfer_key):
            orig(job_id, job, arguments, slot, transfer_key)
            if self.fail_next:
                job.update(status="error", result=None, error="ログインできませんでした")
        self.p2 = patch.object(A, "_launch_job", launch)
        self.p2.start()
        self.free.users = core.UserIndex(os.path.join(self.tmp.name, "users.json"))

    def tearDown(self):
        self.p2.stop()
        super().tearDown()

    def _paid_order(self, uid, email):
        q = self.free.quote(uid, core.tsum_body("line", ["tsum_all_lv"], email, "pw"))   # 300円の未払い注文
        self.assertTrue(q.ok, q.error)
        with A._orders_lock:
            A._orders[q.order]["state"] = "paid"                                     # Kyash で払った扱い
        return q.order

    def test_retry_failed_paid_order_without_paying_again(self):
        oid = self._paid_order(U1, "a@example.com")
        self.fail_next = True
        kind, job, msg, _ = self.free.retry(U1, oid)                                  # 1回目：実行に入るが失敗
        self.assertEqual(kind, "done", msg)
        A._active_transfers.clear()                                                  # 本物の実行は終わると「実行中」の印を外す
        A._reconcile_orders()
        o = self.free.order(oid)
        self.assertEqual((o["state"], o["runnable"]), ("paid", True))                 # 支払いは有効のまま・やり直し可
        self.assertIsNone(A._orders[oid].get("job_id"))                              # お店は注文からジョブの番号を消す…
        self.assertEqual(self.free.order_of_job(job)["order"], oid)                   # …それでも、始めた時の控えから注文を探せる
        self.fail_next = False
        kind, job2, msg, _ = self.free.retry(U1, oid)                                 # 払い直さずにもう一度
        self.assertEqual(kind, "done", msg)
        self.assertTrue(job2 and job2 != job)
        self.assertEqual(self.free.retry(U2, oid)[0], "error")                         # ほかの人はやり直せない

    def test_recent_orders_are_per_user_and_users_are_remembered(self):
        self._paid_order(U1, "a@example.com")
        self._paid_order(U2, "b@example.com")
        mine = self.free.recent_orders(U1)
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["user"], U1)
        self.assertEqual(len(self.free.recent_orders(None)), 2)                       # 管理者用：全員分
        again = core.UserIndex(self.free.users.path)                                 # 再起動しても、だれの注文か分かる
        self.assertEqual(again.get(self.free.shop.owner_of(U2)), U2)

    def test_coupon_line(self):
        self.assertEqual(core.coupon_line(None), "")
        self.assertEqual(core.coupon_line({"coupon_issued": None}), "")
        line = core.coupon_line({"coupon_issued": "NK-AAAA-BBBB"})
        self.assertIn("NK-AAAA-BBBB", line)
        self.assertIn("10%引き", line)

    def test_admin_order_actions(self):
        from types import SimpleNamespace

        from discord_free import admin
        bot = SimpleNamespace(free=self.free)
        q = self.free.quote(U1, core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw"))
        detail = admin.order_detail(bot, q.order)
        self.assertIn(f"<@{U1}>", detail)                                              # だれの注文か
        self.assertIn("お支払い待ち", detail)
        msg = admin._do_order(bot, "paid", q.order)                                      # 着金を確認できた → 入金済みにして開始
        self.assertIn("実行を開始", msg)
        self.assertEqual(self.launched[-1][0], "tsum")
        q2 = self.free.quote(U2, core.tsum_body("line", ["tsum_all_lv"], "b@example.com", "pw"))
        self.assertIn("更新", admin._do_order(bot, "dead", q2.order))                    # 停止（要確認）
        self.assertEqual(self.free.order(q2.order)["state"], "dead")
        self.assertIn("支払い済みではありません", admin._do_order(bot, "start", q2.order))
        self.assertIn("確認し直せません", admin._do_order(bot, "recheck", q2.order))      # 送金リンクがない注文
        import asyncio

        async def views():
            labels = [b.label for b in admin.OrderActionsView(bot, q2.order).children]
            self.assertIn("✅ 入金済みにして開始", labels)
            self.assertNotIn("🔁 入金を確認し直す", labels)                               # 送金リンクがないので出さない
            self.assertTrue(admin.OrderPickView(bot).children[0].options)
        asyncio.run(views())


class ReviewAICheck(unittest.TestCase):
    """AI の確認が「ok」を返したら通す（2026-11-30 の不具合：ok を「弾く」と読んでいて、正常な感想が全部ダメになっていた）。"""

    def test_ai_ok_and_none_pass_others_reject(self):
        import review_ai

        from discord_free import records
        good = "とても早くて丁寧でした。また利用したいと思います！"
        with patch.object(review_ai, "judge", return_value=("ok", "")):
            self.assertTrue(records.check(A, 5, good)[0])
        with patch.object(review_ai, "judge", return_value=(None, "")):          # 判断できなかった → 通す
            self.assertTrue(records.check(A, 5, good)[0])
        with patch.object(review_ai, "judge", return_value=("gibberish", "意味の通る文章で")):
            ok, why, _ = records.check(A, 5, good)
            self.assertFalse(ok)
            self.assertIn("意味の通る", why)
        with patch.object(review_ai, "judge", return_value=("unsafe", "")):       # 理由が空でも、案内は出す
            ok, why, _ = records.check(A, 5, good)
            self.assertFalse(ok)
            self.assertTrue(why)


class PayPayBilling(unittest.TestCase):
    """PayPay（請求リンク方式）：受付オン＋接続ありのときだけ出す・請求リンク・取引番号の照合。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        self.tmp.cleanup()

    def test_ready_needs_switch_and_connection(self):
        import payments
        with patch.object(payments, "paypay_billing", return_value=True), \
                patch.object(payments, "available", return_value={"paypay": True, "kyash": False}):
            self.assertTrue(self.free.paypay_ready())
            self.assertTrue(self.free.pay_ready())
        with patch.object(payments, "paypay_billing", return_value=False), \
                patch.object(payments, "available", return_value={"paypay": True, "kyash": False}):
            self.assertFalse(self.free.paypay_ready())
        with patch.object(payments, "paypay_billing", return_value=True), \
                patch.object(payments, "available", return_value={"paypay": False, "kyash": True}):
            self.assertFalse(self.free.paypay_ready())
            self.assertTrue(self.free.pay_ready())

    def test_billing_link_and_txn(self):
        calls = []

        def fake(uid, method, path, body=None):
            calls.append((method, path, body))
            if path.endswith("/billing"):
                return 200, {"ok": True, "link": "https://qr.paypay.ne.jp/p2p01_X"}, None
            if body and body.get("order_no") == "GOOD123":
                return 200, {"job": "J5"}, None
            return 402, {"error": "まだ入金が確認できません"}, None
        with patch.object(self.free.shop, "_call", side_effect=fake):
            self.assertEqual(self.free.billing_link(U1, "O1"), ("https://qr.paypay.ne.jp/p2p01_X", ""))
            self.assertEqual(self.free.pay_billing(U1, "O1", " GOOD123 ")[:2], ("done", "J5"))
            kind, _j, msg, _d = self.free.pay_billing(U1, "O1", "BAD999")
            self.assertEqual(kind, "error")
            self.assertIn("入金", msg)
        self.assertEqual(calls[1], ("post", "/api/orders/O1/pay", {"order_no": "GOOD123"}))

    def test_txn_without_link_is_refused(self):
        """請求リンクを出していない注文に取引番号だけ入れても照合しない（昔の取引の番号の使い回し防止）。"""
        order = {"state": "paying", "amount": 300}
        with A.app.test_request_context(), patch.object(A.paypay_gateway, "verify_by_history") as verify:
            resp, status = A._pay_order_billing("O1", order, "PAY-OLD-00009", "unpaid")
        self.assertEqual((status, order["state"]), (400, "unpaid"))
        verify.assert_not_called()

    def test_error_hides_internal_keys(self):
        with patch.object(self.free.shop, "_call", return_value=(402, {"error": "まだ入金が確認できません（履歴3件を確認。項目キー: a, b）"}, None)):
            msg = self.free.pay_billing(U1, "O1", "PAY-000001")[2]
        self.assertNotIn("項目キー", msg)

    def test_pay_view_button_only_when_ready(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B

        async def labels(ready):
            fake = SimpleNamespace(free=SimpleNamespace(paypay_ready=lambda: ready))
            return [c.label for c in B.PayView(fake, "O1", 300).children]
        self.assertIn("🟥 PayPayで支払う", asyncio.run(labels(True)))
        self.assertNotIn("🟥 PayPayで支払う", asyncio.run(labels(False)))

    def test_paypay_minimum(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import admin
        from discord_free import bot as B
        fake = SimpleNamespace(free=SimpleNamespace(paypay_ready=lambda: True, kyash_ready=lambda: True))

        async def labels(amount):
            return [c.label for c in B.PayView(fake, "O1", amount).children]
        with patch.object(core, "PAYPAY_ON", True), patch.object(core, "PAYPAY_MIN", 300):
            self.assertNotIn("🟥 PayPayで支払う", asyncio.run(labels(299)))       # 最低額未満 → Kyash だけ
            self.assertIn("🟥 PayPayで支払う", asyncio.run(labels(300)))
            self.assertIn("300円以上", B.pay_steps(fake.free, 299, "x"))
            self.assertIn("PayPayで支払う", B.pay_steps(fake.free, 300, "x"))
            with patch.object(self.free, "my_order", return_value={"amount": 200}), patch.object(self.free.shop, "_call") as call:
                link, err = self.free.billing_link(U1, "O1")                       # 古い画面のボタンから来ても通さない
            self.assertEqual(link, "")
            self.assertIn("300円以上", err)
            call.assert_not_called()
        with patch.object(core, "PAYPAY_ON", True), patch.object(core, "PAYPAY_MIN", 0):
            self.assertIn("🟥 PayPayで支払う", asyncio.run(labels(1)))
        st = SimpleNamespace(get=lambda k, d=None: {"paypay_min": 500}.get(k, d))
        with patch.object(core, "PAYPAY_MIN", 0):
            admin.apply_settings(st)
            self.assertEqual(core.PAYPAY_MIN, 500)                                   # 再起動しても設定が戻る
        self.assertIn("pp_min", admin.ACTIONS)

    def test_admin_summary_never_shows_token(self):
        import paypay_gateway

        from discord_free import admin
        st = {"connected": True, "refreshed_at": 1700000000, "days_left": 80, "access_token": "SECRETTOKEN"}
        with patch.object(paypay_gateway, "mobile_status", return_value=st):
            text = admin.paypay_summary()
        self.assertIn("80日", text)
        self.assertNotIn("SECRETTOKEN", text)
        self.assertIn("admin_paypay", core.ADMIN_KINDS)


class PayPayLoginFlow(unittest.TestCase):
    """管理パネルからのログイン：SMS のリンクで止まり、渡すと取り込みまで進む。"""

    def _wait(self, flow, want, secs=3):
        end = time.time() + secs
        while flow.state not in want and time.time() < end:
            time.sleep(0.02)
        return flow.state

    def test_sms_then_done_and_failures(self):
        from discord_free import paypay_login as L
        seen = {}

        def mint(phone, password, ask):
            seen["link"] = ask()
            return {"access_token": "a", "refresh_token": "r", "device_uuid": "d"}
        flow = L.Flow(mint=mint, store_fn=lambda out: {"ok": True, "balance": 1234})
        self.assertFalse(flow.give("x"))                          # 始める前は受け取らない
        self.assertTrue(flow.start("09012345678", "pw"))
        self.assertEqual(self._wait(flow, ("sms",)), "sms")
        self.assertFalse(flow.start("09012345678", "pw"))         # 途中の二重開始はしない
        self.assertTrue(flow.give("LINK"))
        self.assertEqual(self._wait(flow, ("done", "failed")), "done")
        self.assertEqual((seen["link"], flow.balance), ("LINK", 1234))

        class Boom(Exception):
            message = "パスワードが違います。"

        def bad(phone, password, ask):
            raise Boom
        flow = L.Flow(mint=bad, store_fn=lambda out: {"ok": True})
        flow.start("09012345678", "pw")
        self.assertEqual(self._wait(flow, ("failed",)), "failed")
        self.assertIn("パスワード", flow.message)
        flow = L.Flow(mint=lambda p, w, ask: {}, store_fn=lambda out: {"ok": False, "reason": "S0001"})
        flow.start("09012345678", "pw")
        self.assertEqual(self._wait(flow, ("failed",)), "failed")
        self.assertIn("S0001", flow.message)

    def test_bad_password_lockout_cancel_and_phone(self):
        from discord_free import paypay_login as L

        class Bad(Exception):
            code, message = "bad_credentials", "電話番号またはパスワードが違います。"

        def bad(phone, password, ask):
            raise Bad
        flow = L.Flow(mint=bad, store_fn=lambda out: {"ok": True})
        for _ in range(L.BAD_LIMIT):
            self.assertTrue(flow.start("09012345678", "x"))
            self._wait(flow, ("failed",))
        self.assertFalse(flow.start("09012345678", "x"))            # 続けて間違えたら止める（アカウントのロック防止）
        self.assertGreater(flow.locked_minutes(), 0)

        class NoLink(Exception):
            code, message = "bad_otp", "リンクを貼ってください"

        def mint(phone, password, ask):
            if not ask():
                raise NoLink
            return {}
        flow = L.Flow(mint=mint, store_fn=lambda out: {"ok": True})
        flow.start("09012345678", "x")
        self._wait(flow, ("sms",))
        self.assertTrue(flow.cancel())
        self.assertEqual(self._wait(flow, ("failed",)), "failed")
        self.assertIn("やめました", flow.message)
        self.assertTrue(flow.start("09012345678", "x"))             # やめた後は、すぐやり直せる
        self.assertEqual(L.clean_phone("０９０-1234 5678"), "09012345678")
        self.assertEqual(L.clean_phone("+81 90 1234 5678"), "09012345678")

    def test_store_keeps_old_connection_when_new_token_fails(self):
        import payments
        import paypay_gateway as PG

        from discord_free import paypay_login as L
        old = {"access_token": "OLD", "refresh_token": "R", "device_uuid": "D"}
        written = []

        async def verify(*a, **k):
            return {"ok": False, "reason": "S0001"}
        with patch.object(PG, "mobile_account", return_value=old), patch.object(PG, "set_mobile_account"), \
                patch.object(PG, "mobile_verify", side_effect=verify), patch.object(PG, "_write_mobile", side_effect=written.append), \
                patch.object(payments, "paypay_billing", return_value=True), patch.object(L.time, "sleep"):
            res = L.store({"access_token": "a", "refresh_token": "r", "device_uuid": "d"})
        self.assertFalse(res["ok"])
        self.assertEqual(written, [old])                               # 前の接続に戻す

    def test_sms_link_shape(self):
        from discord_free import paypay_login as L
        self.assertFalse(L.link_ok("123456"))
        self.assertFalse(L.link_ok(""))
        self.assertTrue(L.link_ok("https://www.paypay.ne.jp/portal/oauth2/l?id=AbCd1234efgh"))


class PayWordingNewsTidy(unittest.TestCase):
    """支払い方法の表示（PayPay・Kyash の使える方）・お知らせパネル・管理パネルの並べ直し。"""

    def test_pay_label_follows_what_is_usable(self):
        from discord_free import bot as B
        from discord_free import terms
        with patch.object(core, "PAYPAY_ON", True), patch.object(core, "KYASH_ON", True):
            self.assertEqual(core.pay_label(), "PayPay・Kyash")
            self.assertIn("PayPay・Kyash でお支払い", B.panel_text("nyanko", True))
            self.assertIn("PayPay・Kyash でお支払い", B.buy_text(A))
            self.assertIn("PayPay（", terms.body())
            self.assertIn("Kyash（", terms.body())
        with patch.object(core, "PAYPAY_ON", True), patch.object(core, "KYASH_ON", False):
            self.assertEqual(core.pay_label(), "PayPay")
            self.assertNotIn("Kyash（", terms.body())
        with patch.object(core, "PAYPAY_ON", False), patch.object(core, "KYASH_ON", True):
            self.assertEqual(core.pay_label(), "Kyash")
            self.assertNotIn("PayPay", B.panel_text("nyanko", True))
        self.assertNotIn("{pay_rule}", terms.body())

    def test_news_keeps_latest_and_fits_embed(self):
        from discord_free import support
        items = []
        for i in range(support.NEWS_KEEP + 2):
            items = support.news_add(items, f"件名{i}", "本文" * 600, now=1764500000 + i)
        self.assertEqual(len(items), support.NEWS_KEEP)                                     # 新しい順に NEWS_KEEP 件（2026-12-07 から50）
        self.assertEqual(items[0]["title"], f"件名{support.NEWS_KEEP + 1}")
        e = support.news_embed(items)                                                         # 前の一覧の形（いまはパネルに使っていない）
        self.assertEqual(len(e.fields), 5)
        self.assertTrue(e.fields[0].name.startswith("🆕"))
        self.assertLessEqual(len(e), 6000)                                                    # 埋め込みの上限
        self.assertIn("ありません", support.news_embed([]).description)
        self.assertIn("news", core.PANEL_KINDS)

    def test_tidy_replaces_admin_panels_in_order(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        tmp = tempfile.mkdtemp()
        panels = core.PanelStore(os.path.join(tmp, "p.json"))
        deleted, placed = [], []
        ch = SimpleNamespace(id=55, get_partial_message=lambda mid: SimpleNamespace(delete=AsyncMock(side_effect=lambda: deleted.append(mid))))
        for i, kind in enumerate(reversed(core.ADMIN_KINDS)):          # わざと逆順に置いてある状態
            panels.put(panels.key_for(55, kind), 100 + i, kind)

        async def place(c, kind, ready=None):
            placed.append(kind)
            panels.put(panels.key_for(c.id, kind), 900 + len(placed), kind)
        fake = SimpleNamespace(panels=panels, _place=place, _drop_old_admin=AsyncMock(), ensure_private=lambda c, k: None)
        n = asyncio.run(B.FreeBot.tidy_admin(fake, ch))
        self.assertEqual((n, placed), (len(core.ADMIN_KINDS), list(core.ADMIN_KINDS)))
        self.assertEqual(len(deleted), len(core.ADMIN_KINDS))

    def test_new_admin_buttons_have_actions(self):
        from discord_free import admin
        for key in ("pp_try", "tidy", "news_add", "news_del"):
            self.assertIn(key, admin.ACTIONS)

    def test_edit_panel_reposts_on_edit_cap(self):
        """1時間より前のメッセージの編集上限(30046)で弾かれたら、消して貼り直す。他のエラーは投げ直す。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import discord

        from discord_free import bot as B

        class Boom(discord.HTTPException):
            def __init__(self, code):
                self.code = code
                self.status = 429
                self.text = ""

        # ① 30046 → 消して新しく貼る（新しい id を返す）
        deleted = []
        ch = SimpleNamespace(
            get_partial_message=lambda mid: SimpleNamespace(
                edit=AsyncMock(side_effect=Boom(30046)),
                delete=AsyncMock(side_effect=lambda: deleted.append(mid))),
            send=AsyncMock(return_value=SimpleNamespace(id=999)))
        new_mid = asyncio.run(B.FreeBot._edit_panel(SimpleNamespace(_with_sub_note=lambda c, t: t), ch, 100, "t", None, None))
        self.assertEqual((new_mid, deleted), (999, [100]))
        ch.send.assert_awaited_once()

        # ② 編集が通れば、同じ id のまま
        ch2 = SimpleNamespace(
            get_partial_message=lambda mid: SimpleNamespace(edit=AsyncMock()),
            send=AsyncMock())
        same = asyncio.run(B.FreeBot._edit_panel(SimpleNamespace(_with_sub_note=lambda c, t: t), ch2, 100, "t", None, None))
        self.assertEqual(same, 100)
        ch2.send.assert_not_awaited()

        # ③ 別のエラー（30046 以外）はそのまま投げ直す
        ch3 = SimpleNamespace(
            get_partial_message=lambda mid: SimpleNamespace(edit=AsyncMock(side_effect=Boom(50001))),
            send=AsyncMock())
        with self.assertRaises(discord.HTTPException):
            asyncio.run(B.FreeBot._edit_panel(SimpleNamespace(_with_sub_note=lambda c, t: t), ch3, 100, "t", None, None))
        ch3.send.assert_not_awaited()


class TicketReadMarks(unittest.TestCase):
    """チケットの未読・既読：書いたら 📩、相手が返事・入力・既読ボタンで ✅。"""

    def test_unread_bookkeeping(self):
        from discord_free import support as S
        d = S.unread_add({}, 10, "user", 1)
        d = S.unread_add(d, 10, "user", 2)
        d = S.unread_add(d, 10, "staff", 3)
        self.assertEqual(S.unread_for_staff(d), {10: 2})
        d2, ids = S.unread_take(d, 10, "staff")                    # 管理者が見た → お客さんの2件が既読に
        self.assertEqual((ids, S.unread_for_staff(d2)), ([1, 2], {}))
        d3, ids = S.unread_take(d2, 10, "user")                    # お客さんが見た → 管理者の1件が既読に
        self.assertEqual(ids, [3])
        self.assertEqual(S.unread_take(d3, 10, "user")[1], [])
        self.assertEqual(S.unread_for_staff(d), {10: 2})           # 元のデータは変えない
        for i in range(S.UNREAD_KEEP + 5):
            d = S.unread_add(d, 11, "user", 100 + i)
        self.assertEqual(len(d["11"]["user"]), S.UNREAD_KEEP)

    def test_message_marks_and_reply_reads(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import support as S
        tmp = tempfile.mkdtemp()
        st = S.Settings(os.path.join(tmp, "s.json"))
        tickets = S.TicketStore(os.path.join(tmp, "t.json"))
        tickets.add(10, U1)
        marks = {}

        def partial(mid):
            m = marks.setdefault(mid, [])
            return SimpleNamespace(remove_reaction=AsyncMock(side_effect=lambda e, _u: m.remove(e)),
                                   add_reaction=AsyncMock(side_effect=lambda e: m.append(e)))
        ch = SimpleNamespace(id=10, get_partial_message=partial)
        fake = SimpleNamespace(settings=st, tickets=tickets, cfg=SimpleNamespace(owners={OWNER}), user="bot",
                               console_live=lambda: False, open_channel_ids=lambda: set(), dm=AsyncMock(return_value=True),
                               admin_ai={})
        for name in ("_ticket_side", "ticket_mark_seen", "_drop_chat_invite"):
            setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))

        def msg(mid, uid):
            return SimpleNamespace(id=mid, author=SimpleNamespace(bot=False, id=uid), guild=object(), channel=ch, content="",
                                   add_reaction=AsyncMock(side_effect=lambda e: marks.setdefault(mid, []).append(e)))

        async def run():
            await B.FreeBot.on_message(fake, msg(1, U1))                        # お客さんが書く → 📩
            self.assertEqual(marks[1], [S.UNREAD])
            await B.FreeBot.on_typing(fake, ch, SimpleNamespace(bot=False, id=U1), None)   # 本人の入力では既読にならない
            self.assertEqual(marks[1], [S.UNREAD])
            await B.FreeBot.on_typing(fake, ch, SimpleNamespace(bot=False, id=OWNER), None)   # 管理者が入力を始めた → ✅
            self.assertEqual(marks[1], [S.READ])
            await B.FreeBot.on_message(fake, msg(2, OWNER))                     # 管理者の返事 → 📩（お客さんは未読）
            self.assertEqual(marks[2], [S.UNREAD])
            await B.FreeBot.on_message(fake, msg(3, U1))                        # お客さんが返事 → 管理者の返事は ✅
            self.assertEqual((marks[2], marks[3]), ([S.READ], [S.UNREAD]))
            await B.FreeBot.on_message(fake, msg(4, 999))                       # 関係ない人・ほかのチャンネルは何もしない
            self.assertNotIn(4, marks)
        asyncio.run(run())


class Watcher(unittest.TestCase):
    """見張り：注文の変化の見分け方・ログイン失敗の数え方・再起動の中断の見分け方。"""

    def test_changes(self):
        from discord_free import watch as W
        rows = [{"order": "A", "state": "done"}, {"order": "B", "state": "paid", "diag": "失敗→再実行可: x"},
                {"order": "C", "state": "started", "amount": 300}, {"order": "D", "state": "started", "amount": 0},
                {"order": "E", "state": "done"}]
        before = {"A": "started", "B": "started", "C": "unpaid", "D": "unpaid"}        # E は初めて見る → 何も知らせない
        got = [(k, r["order"]) for k, r in W.changes(before, rows)]
        self.assertEqual(got, [("done", "A"), ("failed", "B"), ("started", "C"), ("paid_new", "C"), ("started", "D")])
        self.assertEqual(W.changes({r["order"]: r["state"] for r in rows}, rows), [])     # 変わっていなければ何もしない
        buy = [{"order": "T", "state": "done", "amount": 500}]                    # チケットなどの購入は unpaid → done に一気に変わる
        self.assertEqual([k for k, _r in W.changes({"T": "unpaid"}, buy)], ["paid_new"])

    def test_purchase_alert_reaches_owner(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        fake = SimpleNamespace(notify=AsyncMock(return_value=False), dm=AsyncMock(return_value=True),
                               cfg=SimpleNamespace(owners={OWNER}))
        asyncio.run(B.FreeBot.purchase_alert(fake, {"order": "O9", "amount": 1550, "pay": "PayPay", "summary": "期間チケット",
                                                    "user": U1}))
        text = fake.dm.await_args.args[1]
        self.assertEqual(fake.dm.await_args.args[0], OWNER)                         # 通知チャンネルが無くても DM で届く
        self.assertIn("1,550円", text)
        self.assertIn("PayPay", text)

    def test_login_guard(self):
        from discord_free import watch as W
        g = W.LoginGuard()
        t = 1_000_000.0
        self.assertFalse(g.record(1, t))
        self.assertEqual(g.wait_minutes(1, t), 0)
        self.assertTrue(g.record(1, t + 60))                                     # 15分で2回 → 止める
        self.assertEqual(g.wait_minutes(1, t + 60), 15)
        self.assertEqual(g.wait_minutes(1, t + 60 + W.LOGIN_COOLDOWN), 0)        # 時間がたてば戻る
        self.assertFalse(g.record(2, t))
        self.assertFalse(g.record(2, t + W.LOGIN_FAIL_WINDOW + 1))              # 間があいていれば止めない
        self.assertTrue(g.many_recent(t + 70))                                   # 30分で3件 → 管理者に知らせる
        self.assertTrue(W.is_login_failure("失敗→再実行可: LINEの画像認証が繰り返し出て"))
        self.assertFalse(W.is_login_failure("ステージ ID が違います"))

    def test_restart_interrupt_and_texts(self):
        from discord_free import watch as W
        r = {"order": "X", "state": "paid", "diag": "中断（サーバー再起動など） 11/30 22:00", "summary": "ツム"}
        self.assertTrue(W.is_restart_interrupt(r))
        self.assertFalse(W.is_restart_interrupt({**r, "state": "done"}))
        self.assertIn("払い直しは不要", W.restart_text(r))
        self.assertIn("自分の状況", W.done_text(r))
        self.assertEqual(W.kyash_days_left({"expires_at": 1_000_000 + 3 * 86400 + 5}, 1_000_000), 3)
        self.assertIsNone(W.kyash_days_left({}))

    def test_retry_button_survives_restart(self):
        import asyncio
        import re
        from types import SimpleNamespace

        from discord_free import bot as B
        b = B.RetryButton("ORD-12_ab")
        m = re.fullmatch(B.RetryButton.__discord_ui_compiled_template__, b.item.custom_id)
        self.assertEqual(asyncio.run(B.RetryButton.from_custom_id(None, SimpleNamespace(), m)).order_id, "ORD-12_ab")
        self.assertEqual(B.status_button().custom_id, "free:mystatus")           # パネルの常駐ボタンと同じ＝再起動後も動く
        self.assertEqual([c.custom_id for c in B.StatusView(None).children], ["free:mystatus"])


class MacLinkBackup(unittest.TestCase):
    """VPS に預けるバックアップ：作り直せないものだけ入れて、暗号化して、戻せる。"""

    def test_archive_encrypt_restore(self):
        import io
        import tarfile
        from pathlib import Path

        from cryptography.fernet import Fernet

        from discord_free import maclink as M
        root = Path(tempfile.mkdtemp())
        for rel, body in (("paypay/payments.sqlite3", b"LEDGER"), ("paypay/orders.enc", b"ORD"),
                          ("puni/engine/udkeys.json", b"{}"), ("puni/engine/data/ywp_mst_youkai.txt", b"BIG"),
                          ("tsum/engine/tsum_debug.log", b"LOG"), ("tsum/engine/__pycache__/x.pyc", b"C"),
                          ("tsum/engine/tsum_guest_transfers.json", b"[]"), ("paypay/vend/vdX/source.zip", b"ZIP"),
                          ("paypay/discord_free_vend.json", b"{}")):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(body)
        env = root / "x.env"
        env.write_text("A=1\n")
        raw = M.build_archive(root, env)
        names = tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz").getnames()
        for want in ("data/paypay/payments.sqlite3", "data/paypay/orders.enc", "data/puni/engine/udkeys.json",
                     "data/tsum/engine/tsum_guest_transfers.json", "data/paypay/discord_free_vend.json", "catsdaiko5.env", "backup.json"):
            self.assertIn(want, names)
        for skip in ("ywp_mst_youkai.txt", "tsum_debug.log", ".pyc", "source.zip"):   # 自販機の商品ファイルは入れない（大きい）
            self.assertFalse(any(skip in n for n in names), skip)
        key = Fernet.generate_key().decode()
        blob = M.encrypt(raw, key)
        self.assertTrue(blob.startswith(b"gAAAA"))                     # VPS は暗号化したものしか受け取らない
        self.assertNotIn(b"LEDGER", blob)
        self.assertEqual(M.decrypt(blob, key), raw)
        with self.assertRaises(Exception):
            M.decrypt(blob, Fernet.generate_key().decode())            # 鍵が違えば開けない

    def test_not_ready_without_settings(self):
        from discord_free import maclink as M
        with patch.dict(os.environ, {"MAC_WATCH_URL": "", "MAC_LINK_TOKEN": ""}):
            self.assertFalse(M.ready())
            self.assertIn("未設定", M.status_text())
            self.assertIn("設定がありません", M.send_backup())


class EmergencyHandoffMac(unittest.TestCase):
    """Mac 側：見取り図に秘密を入れない・緊急用ボットのチケットを引き継ぐ・交代のときは待ってからつなぐ。"""

    def test_snapshot_and_handoff(self):
        from types import SimpleNamespace

        from discord_free import bot as B
        from discord_free import support as S
        tmp = tempfile.mkdtemp()
        panels = core.PanelStore(os.path.join(tmp, "p.json"))
        panels.put("100", 200, "nyanko")
        tickets = S.TicketStore(os.path.join(tmp, "t.json"))
        tickets.add(300, U1)
        fake = SimpleNamespace(guilds=[1], _started=5.0, cfg=SimpleNamespace(guild_id=77, owners={OWNER}, token="SECRET"),
                               panels=panels, tickets=tickets, health={}, get_guild=lambda gid: None)
        info = B.FreeBot.heartbeat_info(fake)
        self.assertEqual(info["admin"], {})                                  # VPS の管理画面が使えなくても、見張りの中身は送る
        self.assertEqual(info["snap"]["panels"], [[100, 200, "nyanko"]])
        self.assertEqual(info["snap"]["tickets"], {"300": U1})
        self.assertNotIn("SECRET", str(info))
        B.FreeBot.take_handoff(fake, [{"channel": 301, "user": U2}])
        self.assertEqual(tickets.owner_of(301), U2)

    def test_first_beat_waits_when_vps_was_covering(self):
        from discord_free import maclink as M
        with patch.object(M, "ready", return_value=True), patch.object(M, "send_heartbeat", return_value={"recovered": True}), \
                patch.object(M.time, "sleep") as sleep:
            M.first_beat({})
        sleep.assert_called_once()
        with patch.object(M, "ready", return_value=True), patch.object(M, "send_heartbeat", return_value={"recovered": False}), \
                patch.object(M.time, "sleep") as sleep:
            M.first_beat({})
        sleep.assert_not_called()
        got = []
        with patch.object(M, "_post", return_value={"handoff": {"tickets": [{"channel": 1, "user": 2}]}}), \
                patch.object(M, "_handoff_fn", got.extend):
            M.send_heartbeat({})
        self.assertEqual(got, [{"channel": 1, "user": 2}])


class EmergencyPanel(unittest.TestCase):
    def test_panel_ids_match_vps_bot(self):
        """緊急用パネルのボタンは、VPS の緊急用ボットが受ける custom_id と同じ（Mac が止まっても同じボタンが動く）。"""
        from discord_free import admin
        self.assertIn("admin_emergency", core.ADMIN_KINDS)
        ids = [b.custom_id for b in admin.EmergencyView().children]
        self.assertEqual(ids, ["emg:status", "emg:notice", "emg:red", "emg:tickets", "emg:health", "emg:menu", "emg:deals"])
        for key in ("emg_status", "emg_notice", "emg_red", "emg_tickets", "emg_health", "emg_menu", "emg_deals"):
            self.assertIn(key, admin.ACTIONS)


class MacHealth(unittest.TestCase):
    """Mac の健康診断：値の読み取り・判断・自動の一時停止と再開（自分で止めたものだけ戻す）。"""

    def test_parse(self):
        from discord_free import machealth as H
        b = H.parse_batt("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t12%; discharging; 0:40 remaining present: true")
        self.assertEqual((b["ac"], b["pct"], b["state"]), (False, 12, "discharging"))
        self.assertTrue(H.parse_batt("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00")["ac"])
        p = H.parse_pmset(" SleepDisabled\t\t1\n sleep                0 (sleep prevented by caffeinate)\n lowpowermode         1\n")
        self.assertEqual(p, {"sleep_disabled": 1, "sleep": 0, "lowpower": 1})
        self.assertEqual(H.parse_swap("total = 2048.00M  used = 527.25M  free = 1520.75M  (encrypted)"), 527.25)

    def test_judge(self):
        from discord_free import machealth as H
        ok = {"pct": 100, "ac": True, "disk_free_gb": 30, "load5": 1.0, "ncpu": 8, "mem_free_pct": 50, "sleep_disabled": 1, "tor": True,
              "vps_ok": True}
        self.assertEqual(H.judge(ok), [])
        self.assertFalse(H.should_pause(ok))
        low = {**ok, "ac": False, "pct": 10}
        self.assertTrue(H.should_pause(low))
        self.assertFalse(H.can_resume({**low, "pct": 20}))                          # 少し戻っただけでは再開しない
        self.assertTrue(H.can_resume({**low, "ac": True}))                          # 電源につながれば再開
        self.assertTrue(H.should_pause({**ok, "disk_free_gb": 0.5}))
        keys = {k for _l, k, _t in H.judge({**ok, "load5": 20, "mem_free_pct": 5, "sleep_disabled": 0, "tor": False,
                                             "thermal_warning": True, "vps_ok": False})}
        self.assertEqual(keys, {"cpu", "memory", "sleep", "tor", "thermal", "vps"})
        self.assertIn("電池100%", H.summary(ok))
        self.assertIn("問題は見つかりませんでした", H.report({**ok, "at": 0, "load1": 1, "load15": 1}, [], False))

    def test_auto_pause_and_resume_only_what_it_paused(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import admin_ops

        from discord_free import bot as B
        from discord_free import support as S
        admin_ops.set_paused(["tsum"], [], "管理者のメンテ", known_menus=[])        # 管理者が先にツムを止めている
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        fake = SimpleNamespace(settings=st, alert=AsyncMock(), refresh_panels=AsyncMock())
        low = {"pct": 8, "ac": False, "disk_free_gb": 30}

        async def run():
            await B.FreeBot.health_pause(fake, low)
            self.assertTrue(all(admin_ops.paused_shop(g) for g in ("nyanko", "tsum", "puni")))
            self.assertEqual(st.get("health_paused")["shops"], ["nyanko", "puni"])     # 自分で止めた分だけ覚える
            await B.FreeBot.health_pause(fake, {**low, "ac": True})
            self.assertFalse(admin_ops.paused_shop("nyanko"))
            self.assertTrue(admin_ops.paused_shop("tsum"))                             # 管理者が止めたものは残す
            self.assertEqual(admin_ops.paused_message(), "管理者のメンテ")
            self.assertEqual(st.get("health_paused"), {})
        try:
            asyncio.run(run())
        finally:
            admin_ops.set_paused([], [], "", known_menus=[])


def console_keys():
    from discord_free import console
    return list(console.FIXED)


class RemoteConsole(unittest.TestCase):
    """遠隔操作：暗証番号（ハッシュだけ保存・3回でロック）・コマンドの実行と打ち切り・ボタンに処理がある。"""

    def setUp(self):
        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))

    def test_pin(self):
        from discord_free import console as C
        self.assertFalse(C.pin_set(self.st))
        self.assertTrue(C.set_pin(self.st, "12345"))                       # 短すぎ
        self.assertTrue(C.set_pin(self.st, "111111"))                      # 同じ数字だけ
        self.assertEqual(C.set_pin(self.st, "tn-shop-2026"), "")
        self.assertNotIn("tn-shop-2026", json.dumps(self.st.get("console_pin")))    # 番号そのものは保存しない
        self.assertTrue(C.check_pin(self.st, "tn-shop-2026")[0])
        t = time.time()
        for i in range(3):
            self.assertFalse(C.check_pin(self.st, "wrong-pin", now=t + i)[0])
        ok, why = C.check_pin(self.st, "tn-shop-2026", now=t + 10)
        self.assertFalse(ok)                                                # ロック中は正しくても通さない
        self.assertIn("分", why)
        self.assertTrue(C.check_pin(self.st, "tn-shop-2026", now=t + C.LOCK_FOR + 5)[0])

    def test_run_and_timeout(self):
        import asyncio

        from discord_free import console as C
        code, out = asyncio.run(C.run_shell("echo hello"))
        self.assertEqual((code, out.strip()), (0, "hello"))
        code, out = asyncio.run(C.run_shell("sleep 5", timeout=1))
        self.assertIsNone(code)
        self.assertIn("打ち切り", out)
        self.assertTrue(C.clip("x" * 5000).startswith("…"))

    def test_panel_buttons_have_actions(self):
        from discord_free import admin
        self.assertIn("console", core.PANEL_KINDS)                         # 管理パネルとは別のパネル（専用チャンネルに置く）
        self.assertNotIn("admin_console", core.ADMIN_KINDS)
        ps = core.PanelStore(os.path.join(tempfile.mkdtemp(), "p.json"))
        ps.put("5#admin_console", 6, "admin_console")                     # 前に管理チャンネルに置いた分は「もう使わない」に入る
        ps.put("7", 8, "console")
        self.assertEqual([k for k, *_ in ps.stale()], ["5#admin_console"])
        for view in (admin.ConsoleView(False), admin.ConsoleView(True), admin.ScreenView()):
            for b in view.children:
                self.assertIn("callback", b.__dict__, b.custom_id)                     # 処理の無いボタンを置かない
        self.assertEqual(len(admin.ConsoleView(False).children), 5)                    # 開く・操作メニュー・暗証番号・片付け・ロック
        for key in console_keys():
            self.assertIn("con_" + key, admin.ACTIONS)
        self.assertEqual(len(admin.OpsMenu().children[0].options), len(console_keys()))


class InteractiveShell(unittest.TestCase):
    """対話できるコンソール：本物のシェルに入力し、対話するプログラムにも答えられる。秘密の環境変数は渡さない。"""

    def _wait_for(self, sess, want, secs=8):
        out, end = "", time.time() + secs
        while time.time() < end and want not in out:
            time.sleep(0.1)
            out += sess.take()
        return out

    def test_session_interactive(self):
        from discord_free import shell as SH
        with patch.dict(os.environ, {"DISCORD_SHOP_TOKEN": "SECRET-TOKEN-X", "MAC_BACKUP_KEY": "SECRET-KEY-Y"}):
            sess = SH.Session(1, 2)
        try:
            sess.write(SH.to_input("echo hel''lo-$((1+2))"))
            self.assertIn("hello-3", self._wait_for(sess, "hello-3"))
            sess.write(SH.to_input("env | grep -c SECRET- ; echo done-env"))
            out = self._wait_for(sess, "done-env")
            self.assertNotIn("SECRET-TOKEN-X", out)
            self.assertIn("0", out)                                                # 秘密の環境変数は渡っていない
            sess.write(SH.to_input("read -p 'name? ' n; echo got-$n"))               # 質問してくるプログラムに答える
            self._wait_for(sess, "name?")
            sess.write(SH.to_input("tanaka"))
            self.assertIn("got-tanaka", self._wait_for(sess, "got-tanaka"))
            sess.write(SH.to_input("sleep 30"))
            time.sleep(0.3)
            sess.write(SH.to_input("^C"))                                            # 中断できる
            sess.write(SH.to_input("echo after-ctrlc"))
            self.assertIn("after-ctrlc", self._wait_for(sess, "after-ctrlc"))
        finally:
            sess.close()
        self.assertFalse(sess.alive())

    def test_helpers(self):
        from discord_free import shell as SH
        self.assertEqual(SH.to_input("^C"), "\x03")
        self.assertEqual(SH.to_input("ls"), "ls\n")
        self.assertEqual(SH.clean("\x1b[31mred\x1b[0m ab\bc\r\n"), "red ac\n")
        sc = SH.Screen()
        self.assertEqual(sc.feed("a" * 10), "a" * 10)
        view = sc.feed("".join(f"line{i}\n" for i in range(100)))
        self.assertEqual(len(view.split("\n")), SH.SCREEN_LINES)                    # 画面は最後の行だけ（iPhone に収まる）
        self.assertIn("line0", sc.transcript)                                          # 全部は控えてある
        self.assertNotIn("```\n```", SH.Screen.render("x```y"))

    def test_iphone_fix(self):
        from discord_free import shell as SH
        self.assertEqual(SH.iphone_fix("echo “hi” ‘x’"), "echo \"hi\" 'x'")         # スマート引用符
        self.assertEqual(SH.iphone_fix("ls —help"), "ls --help")                      # -- が — に変わる
        self.assertEqual(SH.iphone_fix("ｌｓ　－ｌａ"), "ls -la")                       # 全角
        self.assertEqual(SH.iphone_fix("Ls -la"), "ls -la")                            # 先頭だけ大文字
        self.assertEqual(SH.iphone_fix("echo Hello"), "echo Hello")                    # 中身は変えない
        self.assertEqual(SH.to_input("Echo “a”"), 'echo "a"\n')


class ConsoleSudo(unittest.TestCase):
    """sudo：パスワードを聞かれたら、打った1行はそのまま渡し、チャンネルから消して記録しない。"""

    def test_prompt_detection(self):
        from discord_free import shell as SH
        self.assertTrue(SH.asks_password("ls\nfoo\nPassword:"))
        self.assertTrue(SH.asks_password("Password: "))
        self.assertTrue(SH.asks_password("[sudo] password for toshiro: "))
        self.assertFalse(SH.asks_password("Password: ok\n~ $ "))                 # 答えた後はもう聞かれていない
        self.assertFalse(SH.asks_password("~ $ "))

    def test_password_line_is_hidden(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        from discord_free import shell as SH
        written = []
        screen = SH.Screen()
        screen.feed("~ $ sudo ls\nPassword:")
        sess = SimpleNamespace(channel_id=10, owner=OWNER, alive=lambda: True, write=written.append,
                               take_into=lambda sc: None)
        fake = SimpleNamespace(console=sess, screen=screen, console_live=lambda: True,
                               cfg=SimpleNamespace(owners={OWNER}), open_channel_ids=lambda: set(),
                               admin_ai={}, settings=SimpleNamespace(get=lambda k, d=None: d))
        fake._drop_chat_invite = B.FreeBot._drop_chat_invite.__get__(fake)
        fake.console_send = B.FreeBot.console_send.__get__(fake)
        fake.console_tail = B.FreeBot.console_tail.__get__(fake)
        msg = SimpleNamespace(author=SimpleNamespace(bot=False, id=OWNER), guild=object(), channel=SimpleNamespace(id=10),
                              content="my-secret-pass", delete=AsyncMock(), add_reaction=AsyncMock())
        audits = []
        with patch("discord_free.console.audit", side_effect=lambda who, what: audits.append(what)):
            asyncio.run(B.FreeBot.on_message(fake, msg))
        self.assertEqual(written, ["my-secret-pass\n"])
        msg.delete.assert_awaited()                                                  # チャンネルからすぐ消す
        self.assertTrue(all("my-secret-pass" not in a for a in audits))             # 記録に中身を残さない
        self.assertFalse(screen.pushed_down)


class ConsoleTwoStep(unittest.TestCase):
    """遠隔操作の二段構え：暗証番号＋iPhone の6桁（TOTP）。"""

    def setUp(self):
        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))

    def test_rfc6238_vector(self):
        from discord_free import console as C
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"                      # RFC 6238 の SHA1 の例
        self.assertEqual(C.totp_code(secret, 59 // 30), "287082")
        self.assertEqual(C.totp_code(secret, 1111111109 // 30), "081804")

    def test_two_step_flow(self):
        from discord_free import console as C
        C.set_pin(self.st, "tn-shop-2026")
        self.assertTrue(C.check_auth(self.st, "tn-shop-2026")[0])           # 2段目を付ける前は暗証番号だけ
        secret = C.totp_begin(self.st)
        self.assertFalse(C.totp_on(self.st))                                # 確認するまで有効にしない
        t = float(int(time.time() // 30) * 30)                               # 登録は始めてから15分以内
        self.assertFalse(C.totp_activate(self.st, "000000", now=t))
        self.assertTrue(C.totp_activate(self.st, C.totp_code(secret, int(t // 30)), now=t))
        self.assertTrue(C.totp_on(self.st))
        self.assertFalse(C.check_auth(self.st, "tn-shop-2026", "", now=t + 60)[0])   # 6桁が無いと通さない
        good = C.totp_code(secret, int((t + 60) // 30))
        self.assertFalse(C.check_auth(self.st, "wrong-pin-x", good, now=t + 60)[0])   # 暗証番号がちがえば通さない
        self.assertTrue(C.check_auth(self.st, "tn-shop-2026", good, now=t + 60)[0])
        self.assertFalse(C.check_auth(self.st, "tn-shop-2026", good, now=t + 61)[0])  # 同じコードの使い回しは不可
        self.assertTrue(C.check_auth(self.st, "tn-shop-2026", C.totp_code(secret, int((t + 120) // 30)), now=t + 120)[0])
        for i in range(3):                                                  # 6桁のまちがいもロックに数える
            C.check_auth(self.st, "tn-shop-2026", "123456", now=t + 200 + i)
        self.assertGreater(C.locked_minutes(self.st, now=t + 210), 0)
        self.assertNotIn("tn-shop-2026", json.dumps(self.st.get("console_pin")))
        self.assertTrue(C.totp_uri(secret).startswith("otpauth://totp/"))
        png = C.totp_qr_png(secret)
        self.assertTrue(png is None or png[:4] == b"\x89PNG")


class PayPayOps(unittest.TestCase):
    """PayPay の操作（送金リンク・送金・出金・受け取り・明細）の守り。お金を動かす呼び出しは偽物で確かめる。"""

    def setUp(self):
        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))

    def test_limits(self):
        from discord_free import ppops as O
        t = time.time()
        self.assertEqual(O.check_limit(self.st, 3000, t), "")
        self.assertIn("1回の上限", O.check_limit(self.st, O.LIMIT_ONCE + 1, t))
        O.record_spend(self.st, "send", 5000, t)
        O.record_spend(self.st, "link", 4000, t, order_id="L1")
        self.assertIn("今日の上限", O.check_limit(self.st, 2000, t))
        self.assertEqual(O.spent_today(self.st, t), 9000)
        self.assertFalse(O.undo_spend(self.st, "link", 4000, now=t))      # 取引の番号が分からない取消では戻さない（2026-12-03）
        self.assertFalse(O.undo_spend(self.st, "link", 4000, "L9", now=t))  # 別のリンクの番号でも戻さない
        self.assertTrue(O.undo_spend(self.st, "link", 4000, "L1", now=t))  # そのリンクと確かめられた記録だけ戻す
        self.assertEqual(O.check_limit(self.st, 2000, t), "")
        self.assertEqual(O.spent_today(self.st, t + 86400), 0)            # 日が変われば0から
        self.assertIn("1円以上", O.check_limit(self.st, 0, t))

    def test_link_code(self):
        from discord_free import ppops as O
        self.assertEqual(O.link_code("受け取って https://pay.paypay.ne.jp/AbCd1234EfGh5678 よろしく"), "AbCd1234EfGh5678")
        self.assertEqual(O.link_code("AbCd1234EfGh"), "AbCd1234EfGh")
        self.assertEqual(O.link_code("https://example.com/x"), "")

    def test_risk_stop_is_not_forced(self):
        import asyncio

        from discord_free import ppops as O
        calls = []

        async def post(url, params, body):
            calls.append(body)
            return 200, {"header": {"resultCode": "S4002", "resultMessage": "詐欺の可能性"}}
        with patch.object(O.G, "_mobile_post", side_effect=post):
            with self.assertRaises(O.HalfSheetError) as e:                  # 踏んで進める余地あり（まだ送っていない）
                asyncio.run(O.send_money("ext-1", 100))
        self.assertTrue(e.exception.can_agree)
        self.assertIn("リスク確認", e.exception.message)
        self.assertEqual(len(calls), 1)                                    # 自動では押し切らない
        self.assertFalse(calls[0]["ackRiskError"])
        with patch.object(O.G, "_mobile_post", side_effect=post):          # 同意して送る → ackRiskError=True。それでも断られたら『止めました』
            with self.assertRaises(O.OpError) as e2:
                asyncio.run(O.send_money("ext-1", 100, ack=True))
        self.assertIn("安全のため止めました", e2.exception.message)
        self.assertTrue(calls[1]["ackRiskError"])

    def test_link_create_and_login_errors(self):
        import asyncio

        from discord_free import ppops as O

        async def ok(url, params, body):
            assert body["amount"] == 300 and body["passcode"] == "1234"
            return 200, {"header": {"resultCode": "S0000"}, "payload": {"link": "https://pay.paypay.ne.jp/Xyz123456", "orderId": "O1"}}
        with patch.object(O.G, "_mobile_post", side_effect=ok):
            self.assertEqual(asyncio.run(O.link_create(300, "1234"))["link"], "https://pay.paypay.ne.jp/Xyz123456")

        async def gone(url, params, body):
            return 401, {"header": {"resultCode": "S0001"}}
        with patch.object(O.G, "_mobile_post", side_effect=gone):
            with self.assertRaises(O.OpError) as e:
                asyncio.run(O.link_create(300))
        self.assertIn("接続が切れて", e.exception.message)

    def test_history_csv(self):
        from discord_free import ppops as O
        rows = [{"id": "0493", "amount": 300, "status": "SUCCESS", "kind": "P2PRECEIVE", "when": "12/01 10:00", "who": "たなか", "title": "x"}]
        data = O.history_csv(rows).decode("utf-8")
        self.assertTrue(data.startswith("\ufeff日時"))
        self.assertIn("受け取り", data)
        self.assertIn("たなか", O.history_text(rows))
        self.assertIn("取引の詳細", O.detail_text(rows, "0493"))

    def test_money_needs_two_step(self):
        from discord_free import admin
        from discord_free import console as C
        self.assertIn("二段構え", admin._ops_ready(self.st))
        C.set_pin(self.st, "tn-shop-2026")
        self.assertIn("二段構え", admin._ops_ready(self.st))              # 暗証番号だけでは不可
        secret = C.totp_begin(self.st)
        C.totp_activate(self.st, C.totp_code(secret, int(time.time() // 30)))
        self.assertEqual(admin._ops_ready(self.st), "")
        self.assertIn("pp_ops", admin.ACTIONS)

    def test_scan_code_url(self):
        from discord_free import ppops as O
        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"
        full = ("https://www.paypay.ne.jp/app/webcashier?code=" + qr
                + "&pid=QRCode&link_key=" + qr + "&af_dp=paypay://payment")
        self.assertEqual(O.scan_code_url(full), qr)                       # webcashier の code= を拾う
        self.assertEqual(O.scan_code_url("お店 " + qr + " です"), qr)       # 本文中のリンク
        self.assertEqual(O.scan_code_url("28180104qjn89iFRTANx7EmC"), qr)  # コードだけ
        self.assertEqual(O.scan_code_url("https://example.com/x"), "")     # 別のリンクは拾わない
        self.assertEqual(O.scan_code_url(""), "")
        # 符号化されたリンク（code=https%3A%2F%2Fqr.paypay.ne.jp%2F…）も、ほどいて拾う
        enc = "https://www.paypay.ne.jp/app/webcashier?code=https%3A%2F%2Fqr.paypay.ne.jp%2F28180104qjn89iFRTANx7EmC&pid=QRCode"
        self.assertEqual(O.scan_code_url(enc), qr)
        # paypay:// の deeplink の link_key= の中に入っていても拾う
        self.assertEqual(O.scan_code_url("paypay://payment?link_key=" + qr), qr)

    def test_scan_resolve_follows_redirect(self):
        import asyncio

        from discord_free import ppops as O
        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"
        # 文字列の中に qr が無い「購入後に飛ぶリンク」は、リダイレクトを辿って探す
        called = []

        async def follow(url, max_hops=6):
            called.append(url)
            return {"code": qr, "chain": ["302 https://pay.example.com/y"]}
        with patch.object(O.G, "resolve_payment_link", side_effect=follow):
            self.assertEqual(asyncio.run(O.scan_resolve("https://shop.example.com/buy/abc123")), qr)
            full = asyncio.run(O.scan_resolve_full("https://shop.example.com/buy/abc123"))
        self.assertEqual(called, ["https://shop.example.com/buy/abc123", "https://shop.example.com/buy/abc123"])
        self.assertEqual((full["code"], full["via"], full["chain"]), (qr, "リダイレクト", ["302 https://pay.example.com/y"]))
        # 文字列の中に直接あれば、ネットには行かない
        with patch.object(O.G, "resolve_payment_link", side_effect=AssertionError("辿ってはいけない")):
            self.assertEqual(asyncio.run(O.scan_resolve("お店 " + qr)), qr)
        # http や独自スキームだけで中に qr も無ければ、辿らず空
        with patch.object(O.G, "resolve_payment_link", side_effect=AssertionError("辿ってはいけない")):
            self.assertEqual(asyncio.run(O.scan_resolve("paypay://payment")), "")

    def test_resolve_payment_link_redirect_chain(self):
        import asyncio

        import paypay_gateway as G
        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"

        class _Resp:
            def __init__(self, location, url):
                self.headers = {"Location": location} if location else {}
                self.url = url
                self.status = 302 if location else 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class _Sess:
            def __init__(self, hops):
                self.hops = hops

            def get(self, url, allow_redirects=False, headers=None):
                loc, final = self.hops.get(url, (None, url))
                return _Resp(loc, final)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        # 2回リダイレクト → 最後は paypay:// の link_key の中に支払いリンク（paypay:// は GET せず拾う）
        hops = {"https://shop.example.com/x": ("https://pay.example.com/y", "https://shop.example.com/x"),
                "https://pay.example.com/y": ("paypay://payment?link_key=" + qr, "https://pay.example.com/y")}
        with patch.object(G, "_session", lambda *a, **k: _Sess(hops)):
            r = asyncio.run(G.resolve_payment_link("https://shop.example.com/x"))
        self.assertEqual(r["code"], qr)
        self.assertEqual(len(r["chain"]), 2)                                  # 2回ぶんの道のりを返す
        self.assertTrue(r["chain"][0].startswith("302 https://pay.example.com/y"))
        self.assertIn(qr, r["chain"][1])
        # リダイレクトせず、最終ページの URL に code= で入っている場合も拾う
        with patch.object(G, "_session", lambda *a, **k: _Sess({"https://redir.example.com/z": (None, "https://www.paypay.ne.jp/app/webcashier?code=" + qr)})):
            self.assertEqual(asyncio.run(G.resolve_payment_link("https://redir.example.com/z"))["code"], qr)
        # どこにも支払いリンクが無ければ空（辿り先が堂々巡りでも止まる）
        with patch.object(G, "_session", lambda *a, **k: _Sess({"https://a.example.com/": ("https://a.example.com/", "https://a.example.com/")})):
            self.assertEqual(asyncio.run(G.resolve_payment_link("https://a.example.com/"))["code"], "")
        # http（非https）や独自スキームは辿らない
        with patch.object(G, "_session", lambda *a, **k: _Sess({})):
            self.assertEqual(asyncio.run(G.resolve_payment_link("http://shop.example.com/x"))["code"], "")

    def test_scan_switch_and_guard(self):
        from discord_free import ppops as O
        self.assertEqual(O.scan(self.st), {"on": False, "dry": True})       # 既定は オフ＋確認だけ
        self.assertIn("いまオフ", O.scan_guard(self.st, 100))               # オフなら払えない
        O.set_scan(self.st, on=True)
        self.assertEqual(O.scan(self.st), {"on": True, "dry": True})
        self.assertEqual(O.scan_guard(self.st, 3000), "")                   # オンなら通る
        self.assertEqual(O.scan_guard(self.st, 10_000_000), "")             # 上限・天井なし（オーナーの指示）
        self.assertIn("読み取れ", O.scan_guard(self.st, 0))                 # 金額が読めないときだけ止める
        O.set_scan(self.st, dry=False)
        self.assertEqual(O.scan(self.st), {"on": True, "dry": False})
        from discord_free import admin
        with patch.object(admin.paypay_gateway, "mobile_status", return_value={"connected": False}):
            self.assertIn("支払いリンクで払う：💰 **本番**", admin.paypay_summary(self.st))   # 管理パネルの見出しにも状態を出す
            self.assertNotIn("支払いリンク", admin.paypay_summary())

    def test_scan_info_and_pay(self):
        import asyncio

        from discord_free import ppops as O
        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"
        info_res = {"header": {"resultCode": "S0000"}, "payload": {
            "codeInfo": {"dynamicCodeInfo": {"amount": 1200, "merchantOrderId": "MO-1", "code": "CODE-1",
                                             "merchantInfo": {"merchantId": "M-1", "name": "にゃんこ商店", "storeId": "S-1", "stickerId": "T-1"}}},
            "paymentMethodInfo": {"paymentMethodIdString": "PM-1",
                                  "walletInfo": {"walletSummary": {"totalBalanceInfo": {"balance": 3000}}}}}}

        async def get_raw(full):
            assert "code=" + qr in full and "isScannedFromFile=false" in full
            return 200, info_res
        with patch.object(O.G, "mobile_get_raw", side_effect=get_raw):
            info = asyncio.run(O.scan_info(qr))
        self.assertEqual(info["amount"], 1200)
        self.assertEqual(info["store"], "にゃんこ商店")
        self.assertEqual(info["balance"], 3000)                              # 残高は同じ応答から読む（別に問い合わせない）
        self.assertIn("足ります", O.scan_detail_text(info))
        self.assertEqual((info["merchant_id"], info["code"], info["payment_method_id"]), ("M-1", "CODE-1", "PM-1"))

        bodies = []

        async def post(url, params, body):
            bodies.append(body)
            return 200, {"header": {"resultCode": "S0000"}, "payload": {"paymentInfo": {
                "orderInfo": {"orderId": "ORD-9", "statusInfo": {"orderStatus": "COMPLETED"}},
                "participantDetails": {"title": "にゃんこ商店", "amountDetail": {"amount": {"value": 1200}}}}}}
        with patch.object(O.G, "_mobile_post", side_effect=post):
            r = asyncio.run(O.scan_pay(info))
        self.assertEqual((r["amount"], r["order_id"], r["merchant_name"]), (1200, "ORD-9", "にゃんこ商店"))
        b = bodies[0]
        self.assertEqual(b["mode"], "DYNAMIC_QR")
        self.assertEqual(b["paymentMethodType"], "WALLET")
        self.assertEqual((b["merchantId"], b["code"], b["paymentMethodId"], b["amount"]), ("M-1", "CODE-1", "PM-1", 1200))
        self.assertFalse(b["agreeSimilarTransactionFlag"])
        self.assertEqual((b["storeId"], b["stickerId"]), ("S-1", "T-1"))     # お店・ステッカーの ID は読んだ値を返す
        self.assertNotEqual(b["requestId"], "97e4b15d-2e8a-499d-8d21-78d8953cdced")  # 毎回あたらしい（ライブラリの固定値を使わない）

    def test_scan_return_url(self):
        import asyncio

        from discord_free import ppops as O
        # 元リンクのパラメータに戻り先URLがある場合
        self.assertEqual(O._return_url_in_text(
            "https://www.paypay.ne.jp/app/webcashier?code=x&redirect_uri=https%3A%2F%2Fshop.example.com%2Fdone%3Fid%3D9"),
            "https://shop.example.com/done?id=9")
        self.assertEqual(O._return_url_in_text("https://a/b?x=1"), "")
        # 応答の入れ子のどこかに戻り先っぽいキーのURLがある場合
        self.assertEqual(O._deep_return_url({"payload": {"codeInfo": {"dynamicCodeInfo": {
            "merchantInfo": {"callbackUrl": "https://shop.example.com/back"}}}}}), "https://shop.example.com/back")
        self.assertEqual(O._deep_return_url({"a": {"amount": 100}}), "")

        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"
        res = {"header": {"resultCode": "S0000"}, "payload": {
            "codeInfo": {"dynamicCodeInfo": {"amount": 500, "merchantOrderId": "O", "code": "C",
                                             "merchantInfo": {"merchantId": "M", "merchantName": "店", "redirectUrl": "https://shop.example.com/thanks"}}},
            "paymentMethodInfo": {"paymentMethodIdString": "P"}}}

        async def get_raw(full):
            return 200, res
        with patch.object(O.G, "mobile_get_raw", side_effect=get_raw):
            info = asyncio.run(O.scan_info(qr))
        self.assertEqual(info["return_url"], "https://shop.example.com/thanks")   # 戻り先を拾って持つ
        self.assertIn("購入後の戻り先", O.scan_detail_text(info))
        self.assertIn("https://shop.example.com/thanks", O.scan_detail_text(info))

    def test_scan_halfsheet_s9999(self):
        import asyncio

        from discord_free import ppops as O
        info = {"amount": 500, "merchant_id": "M", "merchant_order_id": "O", "code": "C", "payment_method_id": "P", "store": "店"}
        bodies = []

        async def sheet(url, params, body):
            bodies.append(body)
            return 200, {"header": {"resultCode": "S9999", "resultMessage": "Specific Error with half sheet"},
                         "payload": {"halfSheet": {"title": "同じようなお支払いが続いています",
                                                   "body": "よろしければ続けてください",
                                                   "buttonLabel": "続ける"}}}
        with patch.object(O.G, "_mobile_post", side_effect=sheet):
            with self.assertRaises(O.HalfSheetError) as e:
                asyncio.run(O.scan_pay(info))
        self.assertFalse(bodies[0]["agreeSimilarTransactionFlag"])          # 1回目は同意なし
        self.assertIn("追加の確認", e.exception.message)
        self.assertIn("同じようなお支払い", e.exception.detail)              # 文面を拾って見せる
        self.assertTrue(e.exception.can_agree)                              # 「同じ」系なので同意で再試行できる

        # 同意して再送すると agreeSimilarTransactionFlag が True
        with patch.object(O.G, "_mobile_post", side_effect=sheet):
            with self.assertRaises(O.HalfSheetError) as e2:
                asyncio.run(O.scan_pay(info, agree=True))
        self.assertTrue(bodies[1]["agreeSimilarTransactionFlag"])
        self.assertFalse(e2.exception.can_agree)                            # 同意後の再掲はもう同意ボタンを出さない

        # 同意では解けない種類のハーフシートは can_agree=False
        async def other(url, params, body):
            return 200, {"header": {"resultCode": "S9999", "resultMessage": "half sheet"},
                         "payload": {"halfSheet": {"title": "本人確認が必要です"}}}
        with patch.object(O.G, "_mobile_post", side_effect=other):
            with self.assertRaises(O.HalfSheetError) as e3:
                asyncio.run(O.scan_pay(info))
        self.assertFalse(e3.exception.can_agree)

        # 実機の形（2026-12-02）：error.displayErrorResponse に「支払いできませんでした」。断りなので同意ボタンは出さない
        async def refused(url, params, body):
            return 200, {"header": {"resultCode": "S9999", "resultMessage": "Specific Error with half sheet"},
                         "error": {"backendResultCode": "01652076", "displayErrorResponse": {
                             "title": "支払いできませんでした", "description": "時間を空けて再度お試しください",
                             "buttonList": [{"actionType": "CLOSE", "title": "閉じる"}]}}}
        with patch.object(O.G, "_mobile_post", side_effect=refused):
            with self.assertRaises(O.HalfSheetError) as e4:
                asyncio.run(O.scan_pay(info))
        self.assertFalse(e4.exception.can_agree)
        self.assertIn("断りました", e4.exception.message)
        self.assertIn("01652076", e4.exception.message)
        self.assertIn("支払いできませんでした", e4.exception.detail)
        self.assertIn("足りません", O.scan_detail_text({**info, "balance": 100}))   # 残高不足は払う前に見せる

    def test_scan_p2p_request_link(self):
        import asyncio

        from discord_free import ppops as O
        qr = "https://qr.paypay.ne.jp/p2p01_AbCdEfGhIjKl"
        self.assertEqual(O.scan_code_url("払ってね " + qr), qr)                  # 個人の請求リンクも拾う
        res = {"header": {"resultCode": "S0000"}, "payload": {
            "codeInfo": {"codeType": "P2P_CODE", "dynamicCodeInfo": None,
                         "userCodeInfo": {"amount": 800, "userInfo": {"displayName": "すずき", "externalUserId": "EXT-9"}}},
            "paymentMethodInfo": {"walletInfo": {"walletSummary": {"totalBalanceInfo": {"balance": 5000}}}}}}

        async def get_raw(full):
            return 200, res
        with patch.object(O.G, "mobile_get_raw", side_effect=get_raw):
            info = asyncio.run(O.scan_info(qr))
        self.assertEqual((info["kind"], info["amount"], info["receiver_id"], info["store"]), ("p2p", 800, "EXT-9", "すずき"))
        text = O.scan_detail_text(info)
        self.assertIn("請求した人", text)
        self.assertIn("足ります", text)
        sent = []

        async def send(ext, yen, ack=False):
            sent.append((ext, yen, ack))
            return {"order_id": "P2P-1"}
        with patch.object(O, "send_money", side_effect=send):
            r = asyncio.run(O.scan_pay(info))
            asyncio.run(O.scan_pay(info, agree=True))                            # 同意して送る → ack=True が渡る
        self.assertEqual(sent[0], ("EXT-9", 800, False))                         # その人に、その金額を送る
        self.assertEqual(sent[1], ("EXT-9", 800, True))
        self.assertEqual((r["order_id"], r["amount"], r["merchant_name"]), ("P2P-1", 800, "すずき"))

        res["payload"]["codeInfo"]["userCodeInfo"]["amount"] = None              # 金額の決まっていない請求は断る
        with patch.object(O.G, "mobile_get_raw", side_effect=get_raw):
            with self.assertRaises(O.OpError) as e:
                asyncio.run(O.scan_info(qr))
        self.assertIn("金額が決まっていません", e.exception.message)

        res["payload"]["codeInfo"] = {"codeType": "SOMETHING_NEW"}               # 知らない種類は、種類と項目名を出して断る
        with patch.object(O.G, "mobile_get_raw", side_effect=get_raw):
            with self.assertRaises(O.OpError) as e:
                asyncio.run(O.scan_info(qr))
        self.assertIn("SOMETHING_NEW", e.exception.message)

    def test_scan_bad_responses(self):
        import asyncio

        from discord_free import ppops as O
        qr = "https://qr.paypay.ne.jp/28180104qjn89iFRTANx7EmC"

        async def no_amount(full):   # 金額の決まっていないリンクは断る
            return 200, {"header": {"resultCode": "S0000"}, "payload": {"codeInfo": {"dynamicCodeInfo": {
                "merchantInfo": {"merchantId": "M-1"}, "code": "C", "merchantOrderId": "O"}},
                "paymentMethodInfo": {"paymentMethodIdString": "PM-1"}}}
        with patch.object(O.G, "mobile_get_raw", side_effect=no_amount):
            with self.assertRaises(O.OpError) as e:
                asyncio.run(O.scan_info(qr))
        self.assertIn("金額", e.exception.message)

        info = {"amount": 100, "merchant_id": "M", "merchant_order_id": "O", "code": "C", "payment_method_id": "P", "store": "店"}

        async def failed(url, params, body):   # 支払いが成立しなかった状態は失敗にする
            return 200, {"header": {"resultCode": "S0000"}, "payload": {"paymentInfo": {
                "orderInfo": {"orderId": "X", "statusInfo": {"orderStatus": "FAILED"}}, "participantDetails": {}}}}
        with patch.object(O.G, "_mobile_post", side_effect=failed):
            with self.assertRaises(O.OpError) as e:
                asyncio.run(O.scan_pay(info))
        self.assertIn("成立しません", e.exception.message)


class OpsRegistry(unittest.TestCase):
    """操作の台帳（opsreg）：Discord と VPS が同じ中身を呼ぶ。引数の確かめ・二段構え・監査・一覧。"""

    def setUp(self):
        from types import SimpleNamespace

        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        self.refreshed = []

        async def refresh(kinds=None):
            self.refreshed.append(kinds)
            return 1
        self.bot = SimpleNamespace(settings=self.st, refresh_panels=refresh)

    def test_catalog_is_plain_data(self):
        import json

        from discord_free import opsreg as R
        cat = R.catalog()
        names = {c["name"] for c in cat}
        self.assertTrue({"jobs", "recent", "sales", "report", "state", "pause_set", "support_status", "coupon_free"} <= names)
        json.dumps(cat)                                                    # VPS に送れる形（関数や秘密を含まない）
        pause = next(c for c in cat if c["name"] == "pause_set")
        self.assertEqual(pause["kind"], "change")
        self.assertEqual([x[0] for x in pause["args"][0]["choices"]], list(core.GAMES))

    def test_args_are_checked(self):
        import asyncio

        from discord_free import opsreg as R
        r = asyncio.run(R.call(self.bot, "coupon_free", {"days": "999"}))
        self.assertFalse(r["ok"])
        self.assertIn("1〜365", r["text"])
        r = asyncio.run(R.call(self.bot, "pause_set", {"game": "zzz", "state": "stop"}))
        self.assertIn("選び方", r["text"])
        r = asyncio.run(R.call(self.bot, "nope"))
        self.assertIn("ありません", r["text"])

    def test_money_and_console_need_two_step(self):
        import asyncio

        from discord_free import console as C
        from discord_free import opsreg as R
        ran = []

        async def run(bot, a):
            ran.append(a)
            return "送りました"
        R.op("t_money", "テスト送金", "paypay", "money")(run)
        try:
            r = asyncio.run(R.call(self.bot, "t_money"))
            self.assertFalse(r["ok"])
            self.assertIn("二段構え", r["text"])                             # 設定が無ければ実行しない
            C.set_pin(self.st, "tn-shop-2026")
            secret = C.totp_begin(self.st)
            C.totp_activate(self.st, C.totp_code(secret, int(time.time() // 30)))
            r = asyncio.run(R.call(self.bot, "t_money", pin="tn-shop-2026", code="000000"))
            self.assertFalse(r["ok"])                                       # 6桁がまちがい
            self.assertEqual(ran, [])
            with patch.object(C, "audit") as audit:
                r = asyncio.run(R.call(self.bot, "t_money", pin="tn-shop-2026",
                                       code=C.totp_code(secret, int(time.time() // 30) + 1), who=7, via="vps"))   # 登録に使ったコードは使い回せない
            self.assertTrue(r["ok"])
            self.assertEqual(len(ran), 1)
            self.assertIn("[vps]", audit.call_args[0][1])                     # どこから操作したかを監査に残す
        finally:
            R.REG.pop("t_money", None)

    def test_pause_set_and_refresh(self):
        import asyncio

        import admin_ops
        from discord_free import opsreg as R
        state = {"shops": []}

        def set_paused(shops, menus, message="", known_menus=()):
            state["shops"] = list(shops)
        with patch.object(admin_ops, "paused_shop", side_effect=lambda g: g in state["shops"]), \
                patch.object(admin_ops, "paused_menus", return_value=[]), \
                patch.object(admin_ops, "paused_message", return_value=""), \
                patch.object(admin_ops, "set_paused", side_effect=set_paused), \
                patch("discord_free.console.audit"):
            r = asyncio.run(R.call(self.bot, "pause_set", {"game": "tsum", "state": "stop"}))
            self.assertTrue(r["ok"])
            self.assertEqual(state["shops"], ["tsum"])
            asyncio.run(R.call(self.bot, "pause_set", {"game": "tsum", "state": "stop"}))
            self.assertEqual(state["shops"], ["tsum"])                     # 2回止めても1つ
            asyncio.run(R.call(self.bot, "pause_set", {"game": "tsum", "state": "open"}))
            self.assertEqual(state["shops"], [])
        self.assertIn("admin_orders", self.refreshed[0])                   # パネルも作り直す

    def _two_step(self):
        from discord_free import console as C
        C.set_pin(self.st, "tn-shop-2026")
        secret = C.totp_begin(self.st)
        C.totp_activate(self.st, C.totp_code(secret, int(time.time() // 30)))

    def _pp_bot(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        self.bot.notify, self.bot.dm = AsyncMock(), AsyncMock()
        self.bot.cfg = SimpleNamespace(owners={OWNER, 7})
        return self.bot

    def test_ticket_is_single_use_and_bound(self):
        from discord_free import opsreg as R
        t = R.grant(7, "pp_send", now=1000)
        self.assertFalse(R._take(t, 8, "pp_send", now=1001))                 # 別の人は使えない（使った扱いで消える）
        t = R.grant(7, "pp_send", now=1000)
        self.assertFalse(R._take(t, 7, "pp_payout", now=1001))               # 別の操作には使えない
        t = R.grant(7, "pp_send", now=1000)
        self.assertFalse(R._take(t, 7, "pp_send", now=1000 + R.TICKET_TTL + 1))   # 期限切れ
        t = R.grant(7, "pp_send", now=1000)
        self.assertTrue(R._take(t, 7, "pp_send", now=1001))
        self.assertFalse(R._take(t, 7, "pp_send", now=1002))                # 1回きり

    def test_money_via_ticket_from_discord_only(self):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import opsreg as R
        from discord_free import ppops
        self._two_step()
        bot = self._pp_bot()
        t = R.grant(7, "pp_link_create")
        with patch.object(ppops, "link_create", AsyncMock(return_value={"link": "https://pay.paypay.ne.jp/X", "order_id": "O1"})), \
                patch("discord_free.console.audit"):
            r = asyncio.run(R.call(bot, "pp_link_create", {"yen": "300"}, who=7, via="vps", ticket=t))
            self.assertFalse(r["ok"])                                          # VPS からは通行券では通らない（毎回 暗証番号＋6桁）
            r = asyncio.run(R.call(bot, "pp_link_create", {"yen": "300"}, who=7, ticket=R.grant(7, "pp_link_create")))
        self.assertTrue(r["ok"])
        self.assertIn("https://pay.paypay.ne.jp/X", r["text"])
        self.assertEqual(ppops.spent_today(self.st), 300)                      # 今日の合計に数える
        bot.notify.assert_awaited()                                            # 通知も残す

    def test_money_limits_and_unsure(self):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import opsreg as R
        from discord_free import ppops
        self._two_step()
        bot = self._pp_bot()
        with patch("discord_free.console.audit"):
            r = asyncio.run(R.call(bot, "pp_link_create", {"yen": str(ppops.LIMIT_ONCE + 1)}, who=7,
                                   ticket=R.grant(7, "pp_link_create")))
            self.assertFalse(r["ok"])
            self.assertIn("1回の上限", r["text"])
            with patch.object(ppops, "link_create", AsyncMock(side_effect=ppops.OpError("切れた", unsure=True))):
                r = asyncio.run(R.call(bot, "pp_link_create", {"yen": "400"}, who=7, ticket=R.grant(7, "pp_link_create")))
        self.assertFalse(r["ok"])
        self.assertEqual(ppops.spent_today(self.st), 400)                      # 結果不明は数えておく（二重に出ない）

    def test_scan_pay_rechecks_amount_and_mode(self):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import opsreg as R
        from discord_free import ppops
        self._two_step()
        bot = self._pp_bot()
        ppops.set_scan(self.st, on=True, dry=False)
        info = {"amount": 1200, "merchant_id": "M", "merchant_order_id": "O", "code": "C", "payment_method_id": "P",
                "store": "店", "store_id": "", "sticker_id": "", "resolved_url": "https://qr.paypay.ne.jp/AAAAAAA"}
        pay = AsyncMock(return_value={"order_id": "OR", "status": "COMPLETED", "amount": 1200, "merchant_name": "店", "return_url": ""})
        with patch.object(ppops, "scan_info", AsyncMock(return_value=info)), patch.object(ppops, "scan_pay", pay), \
                patch("discord_free.console.audit"):
            r = asyncio.run(R.call(bot, "pp_scan_pay", {"url": info["resolved_url"], "yen": "1000", "check": ppops.scan_fingerprint(info)}, who=7,
                                   ticket=R.grant(7, "pp_scan_pay")))
            self.assertFalse(r["ok"])
            self.assertIn("金額が変わっています", r["text"])                    # 確認した金額と違えば払わない
            pay.assert_not_awaited()
            ppops.set_scan(self.st, dry=True)
            r = asyncio.run(R.call(bot, "pp_scan_pay", {"url": info["resolved_url"], "yen": "1200", "check": ppops.scan_fingerprint(info)}, who=7,
                                   ticket=R.grant(7, "pp_scan_pay")))
            self.assertIn("確認だけ", r["text"])                                # 確認だけモードでは払わない
            pay.assert_not_awaited()
            ppops.set_scan(self.st, dry=False)
            r = asyncio.run(R.call(bot, "pp_scan_pay", {"url": info["resolved_url"], "yen": "1200", "check": ppops.scan_fingerprint(info)}, who=7,
                                   ticket=R.grant(7, "pp_scan_pay")))
            self.assertTrue(r["ok"])
            pay.assert_awaited_once()
            pay.side_effect = ppops.HalfSheetError("確認が要ります", detail="", can_agree=True, raw={"x": 1})
            r = asyncio.run(R.call(bot, "pp_scan_pay", {"url": info["resolved_url"], "yen": "1200", "check": ppops.scan_fingerprint(info)}, who=7,
                                   ticket=R.grant(7, "pp_scan_pay")))
        self.assertFalse(r["ok"])
        self.assertEqual((r["data"]["half"], r["data"]["can_agree"]), (True, True))   # 画面が「同意して払う」を出せる

    def test_login_needs_two_step_only_from_vps_and_hides_secrets(self):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import opsreg as R
        from discord_free import paypay_login
        self._two_step()
        bot = self._pp_bot()
        flow = type("F", (), {"start": lambda self, p, pw, account="": True, "wait": AsyncMock(return_value="sms"), "state": "sms",
                              "locked_minutes": lambda self: 0})()
        with patch.object(paypay_login, "FLOW", flow), patch("discord_free.console.audit") as audit:
            r = asyncio.run(R.call(bot, "pp_login_start", {"phone": "09012345678", "password": "himitsu"}, who=7, via="vps"))
            self.assertFalse(r["ok"])                                          # VPS からは二段構えが要る
            r = asyncio.run(R.call(bot, "pp_login_start", {"phone": "09012345678", "password": "himitsu"}, who=7))
        self.assertTrue(r["ok"])                                               # Discord からは今まで通り
        self.assertEqual(r["data"]["state"], "sms")
        logged = audit.call_args[0][1]
        self.assertNotIn("himitsu", logged)                                    # パスワード・電話番号は監査ログに出さない
        self.assertNotIn("09012345678", logged)
        cat = {c["name"]: c for c in R.catalog()}
        self.assertTrue(cat["pp_login_start"]["auth"])                         # VPS の画面には「二段構えが要る」と伝える
        self.assertTrue(cat["con_cmd"]["auth"] and cat["pp_send"]["auth"] and not cat["sales"]["auth"])

    def test_login_uses_selected_account_and_web_is_shop_only(self):
        """2026-12-10：ログインは「🔀 操作する口座」で選んだ口座に入る（お店の口座を置き換えない）。ウェブログイン・連携はお店の口座だけ。"""
        import asyncio
        from unittest.mock import AsyncMock

        import paypay_gateway as G
        from discord_free import opsreg as R
        from discord_free import paypay_login
        bot = self._pp_bot()
        seen = {}

        def start(self, p, pw, account=""):
            seen["account"] = account
            return True
        flow = type("F", (), {"start": start, "wait": AsyncMock(return_value="sms"), "state": "sms", "locked_minutes": lambda self: 0,
                              "give": lambda self, link, account=None: seen.setdefault("give", account) is not None or True,
                              "cancel": lambda self, account=None: seen.setdefault("cancel", account) is not None or True})()
        with patch.object(paypay_login, "FLOW", flow), patch("discord_free.console.audit"), \
                patch.object(G, "connected_accounts", return_value=["vp:5"]):
            r = asyncio.run(R.call(bot, "pp_login_start", {"phone": "09012345678", "password": "x"}, who=7, account="vp:5"))
            self.assertTrue(r["ok"])
            self.assertEqual(seen["account"], "vp:5")                          # 選んだ口座にログイン
            asyncio.run(R.call(bot, "pp_login_cancel", {}, who=7, account="vp:5"))
            self.assertEqual(seen["cancel"], "vp:5")
            r = asyncio.run(R.call(bot, "opa_list", {}, who=7, account="vp:5"))
            self.assertFalse(r["ok"])
            self.assertIn("お店の口座だけ", r["text"])                         # 連携はお店の口座だけ

    def test_failure_is_reported_not_raised(self):
        import asyncio

        from discord_free import opsreg as R

        async def boom(bot, a):
            raise RuntimeError("こわれた https://qr.paypay.ne.jp/SECRET")
        R.op("t_boom", "テスト", "orders", "change")(boom)
        try:
            with patch("discord_free.console.audit") as audit:
                r = asyncio.run(R.call(self.bot, "t_boom"))
            self.assertFalse(r["ok"])
            self.assertIn("RuntimeError", r["text"])                         # 種類だけ返す
            self.assertNotIn("SECRET", r["text"])                            # 例外の文（URL など）は出さない（2026-12-03 修正3）
            self.assertIn("失敗", audit.call_args[0][1])
            self.assertEqual(self.refreshed, [])
        finally:
            R.REG.pop("t_boom", None)


class CrossLinks(unittest.TestCase):
    """パネル同士のつながり：注文 → お客さん・返金／お客さん → その人の注文・無料のリセット・ブロック。"""

    def _bot(self, blocked=()):
        from types import SimpleNamespace

        from discord_free import support as S
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        st.set("blocked", list(blocked))
        order = {"order": "O1", "state": "done", "amount": 1200, "user": U1, "created": time.time(), "summary": "ツム",
                 "retry": False, "pay": "Kyash", "shop": "tsum", "product": "", "diag": "", "coupon_issued": ""}
        free = SimpleNamespace(order=lambda oid: dict(order) if oid == "O1" else None,
                               recent_orders=lambda uid=None, limit=10: [dict(order)] if uid in (None, U1) else [])
        return SimpleNamespace(settings=st, free=free)

    def test_order_links_to_customer_and_refund(self):
        import asyncio

        from discord_free import admin

        async def run():
            v = admin.OrderActionsView(self._bot(), "O1")
            labels = [c.label for c in v.children]
            self.assertIn("🔎 このお客さん", labels)
            self.assertTrue(any(x.startswith("💸 返金の送金リンク（1,200円）") for x in labels))
        asyncio.run(run())

    def test_customer_card_links(self):
        import asyncio

        import discord

        from discord_free import admin

        async def run():
            v = admin.CustomerView(self._bot(), U1)
            sel = [c for c in v.children if isinstance(c, discord.ui.Select)]
            self.assertEqual([o.value for o in sel[0].options], ["O1"])           # その人の注文を開ける
            labels = [c.label for c in v.children if isinstance(c, discord.ui.Button)]
            self.assertIn("🚫 ブロックする", labels)
            v2 = admin.CustomerView(self._bot(blocked=[U1]), U1)
            self.assertIn("✅ ブロックを解除", [c.label for c in v2.children if isinstance(c, discord.ui.Button)])
        asyncio.run(run())


class SetupCommand(unittest.TestCase):
    """/setup：パネルの設置を1つにまとめたコマンド。登録に失敗するとボットが起動しないので、本物の登録を通して確かめる。"""

    def test_setup_registers_and_dispatches(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord import app_commands

        from discord_free import bot as B
        from discord_free import support
        tmp = tempfile.mkdtemp()

        async def run():
            with patch.dict(os.environ, {"PAYPAY_DATA_DIR": ""}):
                bot = B.FreeBot(SimpleNamespace(), SimpleNamespace(guild_id=123, owners={OWNER}),
                                core.PanelStore(os.path.join(tmp, "p.json")), support.TicketStore(os.path.join(tmp, "t.json")),
                                support.Settings(os.path.join(tmp, "s.json")))
            with patch.object(bot.tree, "sync", AsyncMock()), patch.object(bot.tree, "copy_global_to"):
                await bot.setup_hook()
            names = {c.name for c in bot.tree.get_commands()}
            self.assertIn("setup", names)
            self.assertIn("news-setup", names)                                    # 古いコマンドもしばらく残す
            cmd = bot.tree.get_command("setup")
            values = [c.value for c in cmd.parameters[0].choices]
            self.assertEqual(len(values), len(set(values)))
            self.assertLessEqual(len(values), 25)                                  # Discord の選択肢の上限
            self.assertTrue(set(core.GAMES) <= set(values) and {"admin", "news", "psp", "console"} <= set(values))
            bot.place_panel = AsyncMock()
            ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), response=SimpleNamespace(send_message=AsyncMock()))
            await cmd.callback(ia, app_commands.Choice(name="お知らせ", value="news"))
            self.assertEqual(bot.place_panel.await_args.args[1], "news")           # 中身は古いコマンドと同じ処理
            out = SimpleNamespace(user=SimpleNamespace(id=U2), response=SimpleNamespace(send_message=AsyncMock()))
            await cmd.callback(out, app_commands.Choice(name="お知らせ", value="news"))
            self.assertEqual(bot.place_panel.await_count, 1)                       # 管理者以外は置けない
            await bot.close()
        asyncio.run(run())


class VpsLinkMac(unittest.TestCase):
    """VPS の管理画面とのつながり（Mac 側・vpslink.py）：署名・古い/2回目の操作を捨てる・結果は届くまで送る・売上のまとめ。"""
    TOKEN = "t" * 40

    def setUp(self):
        from types import SimpleNamespace

        from discord_free import support as S
        from discord_free import vpslink as V
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")
        self.p.start()
        self.env = patch.dict(os.environ, {"MAC_LINK_TOKEN": self.TOKEN, "PAYPAY_DATA_DIR": self.tmp.name})
        self.env.start()
        V._st.update({"sales_at": 0.0, "catalog_at": 0.0, "catalog_hash": "", "results": [], "acks": [], "seen": [], "active_at": 0.0})
        V._running.clear()
        self.st = S.Settings(os.path.join(self.tmp.name, "s.json"))
        self.bot = SimpleNamespace(settings=self.st, free=SimpleNamespace(A=SimpleNamespace(paypay_gateway=G, _history_rows=lambda: [])))

    def tearDown(self):
        self.env.stop()
        self.p.stop()
        self.tmp.cleanup()

    def _cmd(self, **kw):
        from discord_free import vpslink as V
        c = {"id": kw.pop("id", "c1"), "op": "sales", "args": {}, "ts": time.time(), "pin": "", "code": "", **kw}
        c["sig"] = V.sign(self.TOKEN, c)
        return c

    def test_signature_matches_vps_side(self):
        # VPS 側（main の admin_link.sign）と同じ値になること。両方のテストに同じ例を置いている。
        from discord_free import vpslink as V
        c = {"id": "abc", "op": "pp_send", "args": {"yen": "300", "paypay_id": "tanaka"}, "ts": 1700000000.0, "pin": "1234", "code": "567890"}
        self.assertEqual(V.sign(self.TOKEN, c), "189e10b8955d41310f2e9d45aa3b66c0c9415c69bd0a55c88048fbe9f0d3b75c")

    def test_check_signature_age_and_repeat(self):
        from discord_free import vpslink as V
        self.assertEqual(V.check(self.TOKEN, self._cmd()), "")
        bad = self._cmd()
        bad["args"] = {"x": 1}                                                    # 署名のあとで中身を変えた
        self.assertEqual(V.check(self.TOKEN, bad), "署名がちがう")
        self.assertEqual(V.check(self.TOKEN, self._cmd(ts=time.time() - 3600)), "古すぎる")
        self.assertEqual(V.check("short", self._cmd()), "署名がちがう")             # 合言葉が短すぎる設定では受けない
        self.assertEqual(V.claim("c1", "sales")[0], "new")                          # 2回目かどうかは記録ファイルで見る
        self.assertEqual(V.claim("c1", "sales")[0], "running")

    def test_off_means_nothing_sent_and_nothing_run(self):
        from discord_free import vpslink as V
        self.assertEqual(V.outgoing(self.bot), {})
        ran = []
        with patch.object(V.asyncio, "run_coroutine_threadsafe", side_effect=lambda c, loop: ran.append(c)), \
                patch("discord_free.maclink.kick"):
            V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd()]}})
        self.assertEqual(ran, [])
        self.assertIn("オフ", V._st["results"][0]["text"])                         # 断った理由は VPS に返す
        self.assertEqual(V._st["acks"], ["c1"])

    def test_run_result_resend_until_confirmed(self):
        import asyncio

        from discord_free import vpslink as V
        self.st.set("vps_admin", True)
        coros = []
        with patch.object(V.asyncio, "run_coroutine_threadsafe", side_effect=lambda c, loop: coros.append(c)), \
                patch("discord_free.maclink.kick"):
            n = V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd(), self._cmd()]}})   # 同じ ID が2つ
            self.assertEqual(n, 1)
            seen = {}

            async def fake_call(bot, name, args, **kw):
                seen.update(kw, name=name)
                return {"ok": True, "title": "売上", "text": "**今日**：<@123> 100円", "kind": "view"}
            with patch("discord_free.opsreg.call", side_effect=fake_call):
                asyncio.run(coros[0])
        self.assertEqual((seen["name"], seen["via"]), ("sales", "vps"))                # VPS からとして台帳を呼ぶ
        out = V.outgoing(self.bot)
        self.assertEqual(out["results"][0]["text"], "今日：ユーザー123 100円")           # ブラウザ向けの文に
        self.assertEqual(V.outgoing(self.bot)["results"][0]["id"], "c1")              # 届いたと言われるまで送り直す
        with patch("discord_free.maclink.kick"):
            V.handle_response(self.bot, None, {"admin": {"results_ok": ["c1"]}})
        self.assertEqual(V.outgoing(self.bot)["results"], [])
        self.assertEqual(V.sleep_seconds(), V.FAST_EVERY)                             # 操作のあと少しのあいだは速く

    def test_sales_snapshot_counts_and_sender(self):
        from discord_free import vpslink as V
        now = time.time()
        G.history_upsert([{"order_id": "A1", "created": now - 60, "user_id": "u", "amount": 1200, "state": "done", "summary": "ツム",
                           "diag": "", "shop": "tsum", "base": 1200, "lines": "[]", "coupon_kind": None},
                          {"order_id": "A2", "created": now - 30, "user_id": "u", "amount": 500, "state": "unpaid", "summary": "にゃんこ",
                           "diag": "", "shop": "nyanko", "base": 500, "lines": "[]", "coupon_kind": None},
                          {"order_id": "A3", "created": now - 10, "user_id": "u", "amount": 0, "state": "done", "summary": "無料",
                           "diag": "", "shop": "nyanko", "base": 0, "lines": "[]", "coupon_kind": None}])
        with G._ledger() as db:
            db.execute("INSERT INTO links(digest, order_id, state, created, receiver, amount, sender_id, sender_name, provider) "
                       "VALUES('d1','A1','paid',?, 'r', 1200, 'sid', 'たなか', 'kyash')", (now,))
        snap = V.sales_snapshot(self.bot, now)
        today = V._day(now)
        self.assertEqual((snap["days"][today]["yen"], snap["days"][today]["paid"], snap["days"][today]["free"]), (1200, 1, 1))
        self.assertEqual(snap["days"][today]["method"], {"Kyash": 1200})               # 未払いは数えない
        a1 = next(o for o in snap["orders"] if o["order"] == "A1")
        self.assertEqual((a1["sender"], a1["method"], a1["amount"]), ("たなか", "Kyash", 1200))   # 注文番号と送金者
        self.assertEqual(len(snap["orders"]), 3)                                       # 一覧には未払いも出す（状態つき）


class SpendReservation(unittest.TestCase):
    """セキュリティ修正1：PayPay の1日の上限を、並んで実行しても守る（予約 → 確定／解放／結果不明）。"""

    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import console as C
        from discord_free import support as S
        self.path = os.path.join(tempfile.mkdtemp(), "s.json")
        self.st = S.Settings(self.path)
        self.st.set("pp_limits", {"once": 8000, "day": 10000})
        C.set_pin(self.st, "tn-shop-2026")
        self.secret = C.totp_begin(self.st)
        C.totp_activate(self.st, C.totp_code(self.secret, int(time.time() // 30)))
        self.bot = SimpleNamespace(settings=self.st, notify=AsyncMock(), dm=AsyncMock(), cfg=SimpleNamespace(owners={OWNER, 7}),
                                   refresh_panels=AsyncMock())

    def _call(self, name, args):
        import asyncio

        from discord_free import opsreg as R
        with patch("discord_free.console.audit"):
            return asyncio.run(R.call(self.bot, name, args, who=7, ticket=R.grant(7, name)))

    def _rows(self):
        return list(self.st.get("pp_spent") or [])

    def test_state_transitions(self):
        from unittest.mock import AsyncMock

        from discord_free import ppops as O
        with patch.object(O, "link_create", AsyncMock(return_value={"link": "https://pay.paypay.ne.jp/X", "order_id": "OK1"})):
            self.assertTrue(self._call("pp_link_create", {"yen": "1000"})["ok"])
        self.assertEqual([(r["status"], r["order"]) for r in self._rows()], [("done", "OK1")])        # 成功 → 確定（番号つき）
        with patch.object(O, "link_create", AsyncMock(side_effect=O.OpError("断られた"))):
            self.assertFalse(self._call("pp_link_create", {"yen": "1000"})["ok"])
        self.assertEqual(len(self._rows()), 1)                                                     # はっきり失敗 → 予約を消す
        with patch.object(O, "send_money", AsyncMock(side_effect=O.OpError("切れた", unsure=True))), \
                patch.object(O, "search_user", AsyncMock(return_value={"external_id": "E", "name": "a", "term": "a"})):
            self.assertFalse(self._call("pp_send", {"paypay_id": "abc", "yen": "2000"})["ok"])
        self.assertEqual(self._rows()[-1]["status"], "unsure")                                     # 結果不明 → 残す
        self.assertEqual(O.spent_today(self.st), 3000)
        with patch.object(O, "search_user", AsyncMock(return_value={"external_id": "E", "name": "べつ", "term": "a"})), \
                patch.object(O, "send_money", AsyncMock()) as sm:
            self.assertFalse(self._call("pp_send", {"paypay_id": "abc", "yen": "500", "name": "あいて"})["ok"])
        sm.assert_not_awaited()
        self.assertEqual(O.spent_today(self.st), 3000)                                             # 送る前に止めた → 予約を消す
        with patch.object(O, "payout_targets", AsyncMock(return_value=[{"id": "B", "bank": "PayPay銀行"}])), \
                patch.object(O, "payout", AsyncMock(side_effect=RuntimeError("想定外"))):
            self.assertFalse(self._call("pp_payout", {"yen": "1000"})["ok"])
        self.assertEqual(self._rows()[-1]["status"], "unsure")                                     # 想定外 → 数えたまま
        self.assertEqual(O.spent_today(self.st), 4000)

    def test_parallel_requests_cannot_exceed_the_day(self):
        import asyncio

        from discord_free import opsreg as R
        from discord_free import ppops as O
        calls = []

        async def slow(yen, pc=""):
            calls.append(yen)
            await asyncio.sleep(0.05)                                                             # PayPay の返事待ちのあいだに次が来る
            return {"link": "https://pay.paypay.ne.jp/X", "order_id": f"O{len(calls)}"}

        async def run():
            with patch.object(O, "link_create", side_effect=slow), patch("discord_free.console.audit"):
                return await asyncio.gather(*[R.call(self.bot, "pp_link_create", {"yen": "6000"}, who=7, ticket=R.grant(7, "pp_link_create"))
                                              for _ in range(2)])
        res = asyncio.run(run())
        self.assertEqual(sorted(r["ok"] for r in res), [False, True])                              # 2つ目は上限で断る
        self.assertEqual(len(calls), 1)                                                            # PayPay には1回しか送っていない
        self.assertEqual(O.spent_today(self.st), 6000)

    def test_reservations_survive_restart_and_old_records_count(self):
        from discord_free import ppops as O
        from discord_free import support as S
        t = time.time()
        self.st.set("pp_spent", [{"day": O._day(t), "kind": "send", "yen": 3000, "at": t, "order": ""}])   # 状態の無い古い記録
        rid, err = O.reserve(self.st, "payout", 4000, t)
        self.assertEqual(err, "")
        again = S.Settings(self.path)                                                              # 再起動したつもりで読み直す
        self.assertEqual(O.spent_today(again, t), 7000)                                            # 古い記録も、終わらなかった予約も数える
        self.assertIn("今日の上限", O.reserve(again, "send", 4000, t)[1])
        self.assertTrue(O.release(again, rid))
        self.assertEqual(O.spent_today(again, t), 3000)


class PrivatePanels(unittest.TestCase):
    """セキュリティ修正2：管理パネル・遠隔操作は、許可した相手だけが見えるチャンネルにしか置かない・更新しない。"""

    def _guild(self, *, everyone_view_denied=True, verified_allow=False, admin_role_allowed=True, stranger_member=False):
        from types import SimpleNamespace

        import discord
        P = discord.Permissions

        class T:   # 辞書のキーにできる、ロール・メンバーの代わり
            def __init__(self, **kw):
                self.__dict__.update(kw)
        everyone = T(id=1, name="@everyone", permissions=P(view_channel=True, send_messages=True))
        verified = T(id=9, name="認証済み", permissions=P(view_channel=True))
        boss = T(id=20, name="俺", permissions=P(administrator=True))
        owner_m, me, stranger = T(id=OWNER, display_name="owner"), T(id=2, display_name="bot"), T(id=U2, display_name="だれか")
        ows = {}
        if everyone_view_denied:
            ows[everyone] = discord.PermissionOverwrite(view_channel=False)
        if verified_allow:
            ows[verified] = discord.PermissionOverwrite(view_channel=True)
        ows[owner_m] = discord.PermissionOverwrite(view_channel=True)
        ows[me] = discord.PermissionOverwrite(view_channel=True)
        if stranger_member:
            ows[stranger] = discord.PermissionOverwrite(view_channel=True)

        class Ch:
            name, id = "管理者設定", 100
            overwrites = ows

            def overwrites_for(self, t):
                return next((v for k, v in ows.items() if k.id == t.id), discord.PermissionOverwrite())
        guild = SimpleNamespace(default_role=everyone, roles=[everyone, verified, boss])
        allowed_roles = {20} if admin_role_allowed else set()
        return Ch(), guild, {OWNER, 2}, allowed_roles

    def test_effective_permissions(self):
        from discord_free import support
        ch, g, members, roles = self._guild()
        self.assertEqual(support.private_problems(ch, g, members, roles), [])            # 管理者とボットだけ
        ch, g, members, roles = self._guild(verified_allow=True)
        self.assertEqual(support.private_problems(ch, g, members, roles), ["ロール「認証済み」"])   # お客さんのロールが見える
        ch, g, members, roles = self._guild(admin_role_allowed=False)
        self.assertIn("管理者の権限", support.private_problems(ch, g, members, roles)[0])   # 管理者の権限のロールは、許可しないとだめ
        ch, g, members, roles = self._guild(everyone_view_denied=False)
        self.assertIn("全員（@everyone）", support.private_problems(ch, g, members, roles))
        ch, g, members, roles = self._guild(stranger_member=True)
        self.assertEqual(support.private_problems(ch, g, members, roles), ["メンバー だれか"])   # 個別に許可された人

    def _bot(self, problems):
        import types
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        fake = SimpleNamespace(_alerted={}, cfg=SimpleNamespace(owners={OWNER}), dm=AsyncMock(), notify=AsyncMock(),
                               private_problems=lambda ch: list(problems), _with_sub_note=lambda c, t: t)
        for name in ("ensure_private", "private_alert", "_place", "tidy_admin"):
            setattr(fake, name, types.MethodType(getattr(B.FreeBot, name), fake))
        return fake

    def test_no_post_no_delete_and_dm_only_admins(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        ch = SimpleNamespace(id=100, name="管理者設定", send=AsyncMock(), get_partial_message=lambda m: SimpleNamespace(delete=AsyncMock()))
        fake = self._bot(["ロール「認証済み」"])
        fake._drop_old_admin = AsyncMock()

        async def run():
            with self.assertRaises(B.PanelNotPrivate) as e:
                await fake._place(ch, "admin_orders")
            ch.send.assert_not_awaited()                                                   # 置かない
            self.assertIn("認証済み", e.exception.text())
            with self.assertRaises(B.PanelNotPrivate):
                await fake.tidy_admin(ch)
            fake._drop_old_admin.assert_not_awaited()                                      # 並べ直しでも、何も消さない
            await fake.private_alert(ch, e.exception)
            await fake.private_alert(ch, e.exception)
            fake.dm.assert_awaited_once()                                                   # 管理者に DM（6時間に1回）
            fake.notify.assert_not_awaited()                                                # 通知チャンネルには出さない
            ok = self._bot([])
            ok.panels = SimpleNamespace(key_for=lambda c, k: f"{c}#{k}", get=lambda k: None, put=lambda *a: None)
            ok.panel_content, ok.panel_embed = AsyncMock(return_value=("t", None)), AsyncMock(return_value=None)
            ch.send = AsyncMock(return_value=SimpleNamespace(id=5))
            self.assertEqual(await ok._place(ch, "admin_orders"), "placed")                # 非公開なら置く
            pub = self._bot(["全員（@everyone）"])
            pub.panels, pub.panel_content, pub.panel_embed = ok.panels, ok.panel_content, ok.panel_embed
            self.assertEqual(await pub._place(ch, "tsum"), "placed")                       # お客さん向けのパネルは関係ない
        asyncio.run(run())

    def test_seed_import_once(self):
        import json as J
        from types import SimpleNamespace

        from discord_free import bot as B
        from discord_free import support as S
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, "private_panel_seed.json"), "w") as f:
            J.dump({"roles": [20], "bots": [30, "x", 31]}, f)
        fake = SimpleNamespace(settings=S.Settings(os.path.join(tmp, "s.json")))
        with patch.dict(os.environ, {"PAYPAY_DATA_DIR": tmp}):
            self.assertEqual(B.FreeBot.import_private_seed(fake), 3)
            self.assertFalse(os.path.exists(os.path.join(tmp, "private_panel_seed.json")))   # 1回で消す
            self.assertEqual(B.FreeBot.import_private_seed(fake), 0)
        self.assertEqual((fake.settings.get("private_panel_roles"), fake.settings.get("private_panel_bots")), ([20], [30, 31]))

    def test_allowed_bots_also_as_members(self):
        """2026-12-09：許可したボットに付いたメンバーとしての上書き（前のボット）も、見てよい相手に数える。"""
        from types import SimpleNamespace

        from discord_free import bot as B
        fake = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}),
                               settings=SimpleNamespace(get=lambda k: [77] if k == "private_panel_bots" else None))
        guild = SimpleNamespace(me=SimpleNamespace(id=5), owner_id=6, roles=[])
        with patch("discord_free.support.private_problems", return_value=[]) as pp:
            B.FreeBot.private_problems(fake, SimpleNamespace(guild=guild))
        self.assertIn(77, pp.call_args.args[2])

    def test_unreadable_permissions_block(self):
        from types import SimpleNamespace

        from discord_free import bot as B
        fake = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}), settings=SimpleNamespace(get=lambda k: None))
        broken = SimpleNamespace(guild=SimpleNamespace())                                   # guild.me などが読めない
        self.assertIn("確かめられません", B.FreeBot.private_problems(fake, broken)[0])         # 確かめられなければ、置かない側


class LogsKeepNoSecrets(unittest.TestCase):
    """セキュリティ修正3：監査ログ・通知・ログには、許可した項目（操作名・実行者・成否・照合用の番号など）だけ。"""

    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import console as C
        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        C.set_pin(self.st, "tn-shop-2026")
        secret = C.totp_begin(self.st)
        C.totp_activate(self.st, C.totp_code(secret, int(time.time() // 30)))
        self.bot = SimpleNamespace(settings=self.st, notify=AsyncMock(), dm=AsyncMock(), cfg=SimpleNamespace(owners={OWNER, 7}),
                                   refresh_panels=AsyncMock(), request_restart=AsyncMock(return_value=""))

    def _said(self):
        out = [c.args[0] for c in self.bot.notify.await_args_list] + [c.args[1] for c in self.bot.dm.await_args_list]
        return "\n".join(out)

    def test_audit_keeps_only_allowed_fields(self):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import opsreg as R
        from discord_free import ppops as O
        with patch.object(O, "search_user", AsyncMock(return_value={"external_id": "EXT-SECRET", "name": "たなか", "term": "tanaka_pp"})), \
                patch.object(O, "send_money", AsyncMock(return_value={"order_id": "ORD-1"})), patch("discord_free.console.audit") as audit:
            r = asyncio.run(R.call(self.bot, "pp_send", {"paypay_id": "tanaka_pp", "yen": "300", "name": "たなか"}, who=7,
                                   ticket=R.grant(7, "pp_send")))
        self.assertTrue(r["ok"])
        logged = audit.call_args[0][1]
        self.assertIn("pp_send", logged)
        self.assertIn("300", logged)                                          # 金額は残す
        for secret in ("tanaka_pp", "たなか", "EXT-SECRET"):
            self.assertNotIn(secret, logged)                                  # 相手の ID・名前は残さない
            self.assertNotIn(secret, self._said())                            # 通知・DM にも出さない

    def test_free_command_body_is_not_logged_or_notified(self):
        import asyncio

        from discord_free import console as C
        from discord_free import opsreg as R

        async def run_shell(cmd):
            return 0, "ok"
        with patch.object(C, "run_shell", side_effect=run_shell), patch("discord_free.console.audit") as audit:
            r = asyncio.run(R.call(self.bot, "con_cmd", {"cmd": "curl -H 'Authorization: Bearer SECRETTOKEN' https://x"}, who=7,
                                   ticket=R.grant(7, "con_cmd")))
        self.assertTrue(r["ok"])
        self.assertIn("ok", r["text"])                                        # 出力は頼んだ人にだけ返す
        self.assertNotIn("SECRETTOKEN", audit.call_args[0][1])
        self.assertNotIn("SECRETTOKEN", self._said())
        self.assertIn("本文は記録しない", self._said())

    def test_scan_halfsheet_logs_only_codes(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import admin
        raw = {"header": {"resultCode": "S9999"}, "error": {"backendResultCode": "01652076", "displayErrorResponse": {"title": "SECRET-TEXT"}},
               "payload": {"url": "https://qr.paypay.ne.jp/SECRETCODE"}}
        r = {"ok": False, "text": "断られました", "data": {"half": True, "can_agree": False, "raw": raw}, "kind": "money", "refresh": set()}
        ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), client=SimpleNamespace(), followup=SimpleNamespace(send=AsyncMock()))
        with patch("discord_free.opsreg.call", AsyncMock(return_value=r)), self.assertLogs("discord_free.admin", "WARNING") as logs:
            asyncio.run(admin._scan_execute(ia, {"amount": 100, "resolved_url": "https://qr.paypay.ne.jp/X"}, agree=False))
        text = "\n".join(logs.output)
        self.assertIn("01652076", text)                                       # 結果のコードだけ
        self.assertNotIn("SECRET", text)                                      # 生の応答（文・URL）は残さない


class VpsNoDoubleRun(unittest.TestCase):
    """セキュリティ修正4：VPS の操作は、Mac が再起動しても2回実行しない。記録には秘密を残さない。"""
    TOKEN = "t" * 40

    def setUp(self):
        from types import SimpleNamespace

        from discord_free import support as S
        from discord_free import vpslink as V
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MAC_LINK_TOKEN": self.TOKEN, "PAYPAY_DATA_DIR": self.tmp.name})
        self.env.start()
        V._st.update({"results": [], "acks": [], "active_at": 0.0})
        V._running.clear()
        st = S.Settings(os.path.join(self.tmp.name, "s.json"))
        st.set("vps_admin", True)
        self.bot = SimpleNamespace(settings=st)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _cmd(self, cid="c1", op="pp_send", **args):
        from discord_free import vpslink as V
        c = {"id": cid, "op": op, "args": args or {"paypay_id": "tanaka_pp", "yen": "300"}, "ts": time.time(),
             "pin": "1234-SECRET", "code": "654321"}
        c["sig"] = V.sign(self.TOKEN, c)
        return c

    def _restart(self):
        from discord_free import vpslink as V
        V._st.update({"results": [], "acks": []})
        V._running.clear()                                                   # プロセスが入れ替わった（記録ファイルだけが残る）

    def test_done_is_returned_not_rerun_and_journal_has_no_secrets(self):
        import asyncio

        from discord_free import vpslink as V
        coros = []
        with patch.object(V.asyncio, "run_coroutine_threadsafe", side_effect=lambda c, loop: coros.append(c)), \
                patch("discord_free.maclink.kick"):
            self.assertEqual(V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd(), self._cmd()]}}), 1)

            async def fake_call(bot, name, args, **kw):
                return {"ok": True, "title": "送金", "text": "✅ 送りました https://pay.paypay.ne.jp/SECRETLINK", "kind": "money"}
            with patch("discord_free.opsreg.call", side_effect=fake_call):
                asyncio.run(coros[0])
            self.assertIn("SECRETLINK", V._st["results"][0]["text"])           # VPS には全文を返す（頼んだ画面）
            self._restart()
            self.assertEqual(V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd()]}}), 0)   # 再起動後の再送
        self.assertEqual(len(coros), 1)                                          # 2回目は実行しない
        self.assertEqual(V._st["results"][0]["id"], "c1")                        # 保存した結果を返す
        raw = open(V._journal_path(), encoding="utf-8").read()
        for secret in ("SECRETLINK", "1234-SECRET", "654321", "tanaka_pp"):
            self.assertNotIn(secret, raw)                                        # 記録に暗証番号・6桁・引数・URL を残さない
        self.assertEqual(oct(os.stat(V._journal_path()).st_mode & 0o777), "0o600")

    def test_interrupted_is_unsure_and_not_rerun(self):
        from discord_free import vpslink as V
        coros = []
        with patch.object(V.asyncio, "run_coroutine_threadsafe", side_effect=lambda c, loop: coros.append(c)), \
                patch("discord_free.maclink.kick"):
            V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd("c2")]}})
            for c in coros:
                c.close()                                                        # 実行する前に Mac が止まった
            self._restart()
            V.handle_response(self.bot, None, {"admin": {"commands": [self._cmd("c2")]}})
        self.assertEqual(len(coros), 1)                                          # 自動ではやり直さない
        self.assertIn("結果不明", V._st["results"][0]["text"])
        self.assertEqual(V.claim("c2", "pp_send")[0], "unsure")
        self.assertEqual(V._st["acks"], ["c2"])                                  # 受け取りの確認（ack）はいつもどおり返す

    def test_console_output_is_not_kept(self):
        from discord_free import vpslink as V
        V.claim("c3", "con_cmd")
        rec = V._finish("c3", "done", True, "⌨️", "✅ 結果\n```\npassword=hunter2\n```")
        self.assertNotIn("hunter2", rec["text"])
        self.assertNotIn("hunter2", open(V._journal_path(), encoding="utf-8").read())


class ScanPayBinding(unittest.TestCase):
    """セキュリティ修正5：確認した支払い先・金額（確認コード）と、払う直前に読み直した中身が同じときだけ払う。"""

    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import console as C
        from discord_free import ppops
        from discord_free import support as S
        self.st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        C.set_pin(self.st, "tn-shop-2026")
        self.secret = C.totp_begin(self.st)
        C.totp_activate(self.st, C.totp_code(self.secret, int(time.time() // 30)))
        ppops.set_scan(self.st, on=True, dry=False)
        self.bot = SimpleNamespace(settings=self.st, notify=AsyncMock(), dm=AsyncMock(), cfg=SimpleNamespace(owners={OWNER, 7}),
                                   refresh_panels=AsyncMock())
        self.store = {"amount": 1200, "merchant_id": "M1", "merchant_order_id": "MO1", "code": "C", "payment_method_id": "P",
                      "store": "店", "store_id": "", "sticker_id": "", "resolved_url": "https://qr.paypay.ne.jp/AAAAAAA"}
        self.p2p = {"kind": "p2p", "amount": 800, "receiver_id": "EXT-1", "store": "すずき", "resolved_url": "https://qr.paypay.ne.jp/p2p01_X"}

    def _pay(self, confirmed, now_info, agree="no", via="discord"):
        import asyncio
        from unittest.mock import AsyncMock

        from discord_free import console as C
        from discord_free import opsreg as R
        from discord_free import ppops as O
        pay = AsyncMock(return_value={"order_id": "OR", "status": "", "amount": now_info["amount"], "merchant_name": "", "return_url": ""})
        kw = {"ticket": R.grant(7, "pp_scan_pay")} if via == "discord" else \
            {"pin": "tn-shop-2026", "code": C.totp_code(self.secret, int(time.time() // 30) + 1)}
        with patch.object(O, "scan_info", AsyncMock(return_value=dict(now_info))), patch.object(O, "scan_pay", pay), \
                patch("discord_free.console.audit"):
            r = asyncio.run(R.call(self.bot, "pp_scan_pay", {"url": confirmed["resolved_url"], "yen": str(confirmed["amount"]),
                                                             "check": O.scan_fingerprint(confirmed), "agree": agree}, who=7, via=via, **kw))
        return r, pay

    def test_same_target_pays(self):
        r, pay = self._pay(self.store, self.store)
        self.assertTrue(r["ok"])
        pay.assert_awaited_once()
        r, pay = self._pay(self.p2p, self.p2p, agree="yes")                       # 追加の同意の経路も同じ照合
        self.assertTrue(r["ok"])

    def test_changed_target_is_refused(self):
        other_order = {**self.store, "merchant_order_id": "MO2"}                  # 金額は同じでも、注文が違う
        other_shop = {**self.store, "merchant_id": "M9"}
        other_person = {**self.p2p, "receiver_id": "EXT-9"}
        for confirmed, now in ((self.store, other_order), (self.store, other_shop), (self.p2p, other_person)):
            r, pay = self._pay(confirmed, now)
            self.assertFalse(r["ok"])
            self.assertIn("確認したときと違う", r["text"])
            pay.assert_not_awaited()

    def test_unidentifiable_or_missing_check_is_refused(self):
        import asyncio

        from discord_free import opsreg as R
        from discord_free import ppops as O
        no_id = {**self.store, "merchant_order_id": ""}
        self.assertEqual(O.scan_fingerprint(no_id), "")                          # 照合できない
        r, pay = self._pay(no_id, no_id)
        self.assertFalse(r["ok"])
        pay.assert_not_awaited()
        with patch("discord_free.console.audit"):
            r = asyncio.run(R.call(self.bot, "pp_scan_pay", {"url": "https://qr.paypay.ne.jp/AAAAAAA", "yen": "1200"},
                                   who=7, ticket=R.grant(7, "pp_scan_pay")))
        self.assertFalse(r["ok"])                                                 # 確認コードが無ければ受け付けない
        self.assertIn("確認コード", r["text"])

    def test_vps_needs_check_too_and_detail_shows_it(self):
        from discord_free import ppops as O
        r, pay = self._pay(self.store, self.store, via="vps")
        self.assertTrue(r["ok"])                                                  # VPS も確認コードつきなら払える
        r, pay = self._pay(self.store, {**self.store, "merchant_id": "M9"}, via="vps")
        self.assertFalse(r["ok"])
        self.assertIn(O.scan_fingerprint(self.store), O.scan_detail_text(self.store))   # 確認の画面に確認コードを出す


class WebTerminal(unittest.TestCase):
    """VPS の管理画面のターミナル（Mac 側・webterm.py）：本物の端末で動き、Ctrl+C・画面の大きさが効く。秘密は渡さない。"""

    def _until(self, term, needle, secs=8.0):
        got = b""
        end = time.time() + secs
        while time.time() < end and needle not in got:
            got += term.take(wait=0.2)
        return got

    def test_real_terminal_size_and_ctrl_c(self):
        from discord_free import webterm as W
        t = W.WebTerm(24, 80, argv=["/bin/sh"], env={"PATH": "/usr/bin:/bin", "TERM": "xterm-256color", "PS1": "$ "})
        try:
            t.write(b"echo hi-$((1+1))\n")
            self.assertIn(b"hi-2", self._until(t, b"hi-2"))
            t.set_size(33, 101)
            t.write(b"stty size\n")
            self.assertIn(b"33 101", self._until(t, b"33 101"))                   # 画面の大きさが届く
            t.write(b"sleep 30\n")
            time.sleep(0.5)
            t.write(b"\x03")                                                       # Ctrl+C で止まる（端末の持ち主になっている）
            t.write(b"echo after-$((3+4))\n")
            self.assertIn(b"after-7", self._until(t, b"after-7", 6.0))
        finally:
            t.close()
        self.assertFalse(t.alive())

    def test_link_loop_delivers_input_and_closes(self):
        import base64

        from discord_free import webterm as W
        t = W.WebTerm(24, 80, argv=["/bin/sh"], env={"PATH": "/usr/bin:/bin", "PS1": "$ "})
        sent = []

        class FakeLink:
            def __init__(self):
                self.n = 0

            def post(self, body):
                sent.append(body)
                self.n += 1
                seen = b"".join(base64.b64decode(x["out"]) for x in sent)
                if self.n == 1:
                    return {"in": base64.b64encode(b"echo zz-$((2+3))\n").decode(), "resize": [40, 120]}
                if b"zz-5" in seen or self.n > 80:
                    return {"close": True}
                return {}
        stop = __import__("threading").Event()
        W._loop(t, "sid1", stop, link_factory=FakeLink)
        out = b"".join(base64.b64decode(x["out"]) for x in sent)
        self.assertIn(b"zz-5", out)                                                 # 入力が届いて、出力が返る
        self.assertFalse(sent[-1]["alive"])                                         # 閉じたことを知らせる
        self.assertTrue(all(x["sid"] == "sid1" for x in sent))
        self.assertFalse(t.alive())

    def test_env_has_no_secrets(self):
        from discord_free import webterm as W
        with patch.dict(os.environ, {"DISCORD_SHOP_TOKEN": "x", "PAYPAY_ENCRYPTION_KEY": "y", "KYASH_PASSWORD": "z", "HOME_OK": "1"}):
            env = W.term_env()
        self.assertNotIn("DISCORD_SHOP_TOKEN", env)
        self.assertNotIn("PAYPAY_ENCRYPTION_KEY", env)
        self.assertNotIn("KYASH_PASSWORD", env)
        self.assertEqual((env["HOME_OK"], env["TERM"]), ("1", "xterm-256color"))

    def test_open_needs_two_step(self):
        from discord_free import opsreg as R
        self.assertEqual(R.REG["con_web_open"].kind, "console")                    # 開くのは二段構え
        self.assertTrue(R.REG["con_web_open"].auth_for("vps"))


class NyankoFlow(unittest.TestCase):
    def test_summary_and_buttons(self):
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B
        text = core.nyanko_summary(["猫缶", "XP"], {"猫缶": 500}, ["全キャラ解放"], [], [1, 2])
        self.assertIn("猫缶：**500**", text)
        self.assertIn("XP：MAX", text)
        self.assertIn("2体", text)

        async def run():
            fake = SimpleNamespace(free=SimpleNamespace(A=A))
            v = B.build_wizard(fake, "nyanko")
            labels = [c.label for c in v.children if isinstance(c, B.discord.ui.Button)]
            self.assertEqual(labels, ["② 個数を決める", "② キャラを個別に", "② イベステを選ぶ", "▶️ 次へ（アカウント）"])   # 従来の3つのボタンは無し・イベステは 2026-12-07 に追加
            m = B.QtyModal(v, ["猫缶", "XP", "NP", "にゃんチケ", "レアチケ"], ["プラチケ"])
            self.assertEqual(len(m.children), 5)                                      # フォームは5つまで
            acct = [c.label for c in B.NyankoAccountView(v).children]
            self.assertEqual(len(acct), 2)
        asyncio.run(run())


class CaptchaDM(unittest.TestCase):
    def test_pending_captcha_is_told_once(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        sent = []
        user = SimpleNamespace(send=AsyncMock(side_effect=lambda *a, **k: sent.append(k)))
        fake = SimpleNamespace(free=SimpleNamespace(A=A, order_of_job=lambda j: {"user": U1} if j == "J1" else None),
                               _captcha_told=set(), get_user=lambda uid: user, fetch_user=AsyncMock(return_value=user))
        fake.pending_captchas = lambda: B.FreeBot.pending_captchas(fake)
        jobs = {"J1": {"status": "running", "captcha": {"id": "c1", "image": "data:image/png;base64,iVBORw0KGgo="}},
                "J2": {"status": "running", "captcha": {"id": "c2", "image": ""}},              # 利用者が分からない → 送らない
                "J3": {"status": "done", "captcha": {"id": "c3", "image": ""}}}
        with patch.dict(A._jobs, jobs, clear=True):
            asyncio.run(B.FreeBot.tell_captchas(fake))
            asyncio.run(B.FreeBot.tell_captchas(fake))                                # 2回目は送らない
        self.assertEqual(len(sent), 1)
        self.assertIn("file", sent[0])


class ConsoleClean(unittest.TestCase):
    def test_keeps_panel_and_live_screen(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import admin
        msgs = [SimpleNamespace(id=i, pinned=False) for i in (1, 2, 3, 4)]
        removed = []

        async def purge(limit, check, bulk, reason):
            out = [m for m in msgs if check(m)]
            removed.extend(m.id for m in out)
            return out
        panels = core.PanelStore(os.path.join(tempfile.mkdtemp(), "p.json"))
        panels.put("50", 1, "console")                                            # パネルは残す
        bot = SimpleNamespace(panels=panels, console_live=lambda: True, screen=SimpleNamespace(message=SimpleNamespace(id=4)))
        ia = SimpleNamespace(client=bot, channel=SimpleNamespace(id=50, purge=purge), user=SimpleNamespace(id=OWNER),
                             response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),
                             followup=SimpleNamespace(send=AsyncMock()))
        with patch("discord_free.console.audit"):
            asyncio.run(admin._con_clean(ia))
        self.assertEqual(removed, [2, 3])                                          # 開いているコンソールの画面も残す


class FreeEnded(unittest.TestCase):
    """無料期間の終了（FREE_MAX=0）：お客さんに見える所から無料の言葉を消す。"""

    def test_no_free_wording_when_off(self):
        from discord_free import bot as B
        from discord_free import qa, terms
        with patch.object(core, "FREE_MAX", 0), patch.object(core, "PAYPAY_ON", True), patch.object(core, "KYASH_ON", True):
            panel = B.panel_text("nyanko", True)
            self.assertNotIn("無料", panel)
            self.assertIn("ご注文は **PayPay・Kyash でお支払い**", panel)
            body = terms.body()
            self.assertNotIn("無料枠", body)
            self.assertIn("第2条（料金と支払い）", body)                     # 条番号が詰まる
            self.assertIn("第10条（準拠法）", body)
            self.assertNotIn("1回無料", B.buy_text(A))
            self.assertIn("終了", qa._price_rule())
        with patch.object(core, "FREE_MAX", 100):
            self.assertIn("第2条（無料枠）", terms.body())                    # 無料を戻せば、条も戻る
            self.assertIn("無料", B.panel_text("nyanko", True))


if __name__ == "__main__":
    unittest.main()


class AIChat(unittest.TestCase):
    """🤖 AIに相談：値段・1日の上限・回数の足し引き・ファイル・AI の返事。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_price_and_limits(self):
        from discord_free import aichat
        self.assertEqual(aichat.price("haiku", 10, 0), 100)
        self.assertEqual(aichat.price("sonnet", 10, 0), 200)
        self.assertEqual(aichat.price("opus", 10, 0), 400)
        self.assertEqual(aichat.price("opus", 1, 5), 90)
        self.assertEqual(aichat.check_order("haiku", 10, 5), "")
        self.assertTrue(aichat.check_order("haiku", 11, 0))
        self.assertTrue(aichat.check_order("haiku", 0, 0))
        self.assertTrue(aichat.check_order("haiku", 1, 6))
        self.assertTrue(aichat.check_order("gpt", 1, 0))
        self.assertTrue(aichat.check_order("haiku", 4, 0, used_turns=7))     # きょう7回買った → あと3回
        self.assertEqual(aichat.check_order("haiku", 3, 0, used_turns=7), "")
        self.assertTrue(aichat.check_order("haiku", 1, 2, used_files=4))

    def test_store_grant_once_use_and_give_back(self):
        from discord_free import aichat
        path = os.path.join(self.tmp.name, "ai.json")
        s = aichat.Store(path)
        self.assertTrue(s.grant("o1", U1, "opus", 3, 2))
        self.assertFalse(s.grant("o1", U1, "opus", 3, 2))                    # 同じ注文は1回だけ
        self.assertEqual(s.left(U1), ({"opus": 3}, 2))
        self.assertEqual(s.bought_today(U1), (3, 2))
        self.assertTrue(s.use(U1, "haiku"))                                   # 残りのないレベルは使えない
        self.assertEqual(s.use(U1, "opus", 1), "")
        self.assertTrue(s.use(U1, "opus", 5))                                 # ファイルが足りない → 何も減らさない
        s.give_back(U1, "opus", 1)
        again = aichat.Store(path)                                            # 再起動しても残る
        self.assertEqual(again.left(U1), ({"opus": 3}, 2))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with patch.object(core, "today", return_value="2099-01-01"):
            self.assertEqual(again.bought_today(U1), (0, 0))                  # 次の日はまた買える

    def test_threads_and_history(self):
        from discord_free import aichat
        s = aichat.Store(None)
        s.open_thread(500, U1, "haiku")
        s.open_thread(501, U1, "sonnet")                                      # 1人1つ（古いのは忘れる）
        self.assertIsNone(s.thread(500))
        self.assertEqual(s.thread_of(U1), 501)
        for i in range(10):
            s.add_hist(501, f"q{i}", f"a{i}")
        self.assertEqual(len(s.thread(501)["hist"]), aichat.HISTORY)
        s.set_plan(501, "opus")
        self.assertEqual(s.thread(501)["plan"], "opus")
        s.reset(501)
        self.assertEqual(s.thread(501)["hist"], [])
        s.close_thread(501)
        self.assertIsNone(s.thread_of(U1))

    def test_file_blocks(self):
        from discord_free import aichat
        b, e = aichat.file_block("a.png", "image/png", b"\x89PNG....")
        self.assertEqual((b["type"], e), ("image", ""))
        b, e = aichat.file_block("a.py", None, "print('こんにちは')".encode())
        self.assertIn("こんにちは", b["text"])
        import io

        from pypdf import PdfWriter

        def make_pdf(n):
            w = PdfWriter()
            for _ in range(n):
                w.add_blank_page(width=72, height=72)
            w.compress_identical_objects()
            buf = io.BytesIO()
            w.write(buf)
            return buf.getvalue()
        pdf = make_pdf(3)
        self.assertEqual(aichat.pdf_pages(pdf), 3)
        self.assertEqual(aichat.file_block("x.pdf", "application/pdf", pdf)[0]["type"], "document")
        self.assertIn("20ページまで", aichat.file_block("big.pdf", "application/pdf", make_pdf(21))[1])
        self.assertIn("読めません", aichat.file_block("bad.pdf", "application/pdf", b"not a pdf")[1])   # 数えられない PDF は断る
        self.assertTrue(aichat.file_block("a.exe", "application/octet-stream", b"MZ")[1])
        self.assertTrue(aichat.file_block("a.png", "image/png", b"0" * (aichat.IMAGE_MAX + 1))[1])

    def test_ask_and_split(self):
        from types import SimpleNamespace

        from discord_free import aichat
        sent = {}

        def resp(stop, text):
            return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)],
                                   usage=SimpleNamespace(input_tokens=10_000, output_tokens=2_000))

        class FakeClient:
            def __init__(self, r):
                self.messages = SimpleNamespace(create=lambda **kw: (sent.update(kw), r)[1])
        ok, out, cost = aichat.ask("opus", [{"role": "user", "text": "前"}, {"role": "assistant", "text": "答え"}], "質問", [],
                                   FakeClient(resp("end_turn", "こたえ")))
        self.assertEqual((ok, out), (True, "こたえ"))
        with patch.dict(os.environ, {"AI_USD_JPY": "150"}):                    # Opus：入力1万×$4＋出力2千×$20 ＝ $0.08 ＝ 12円
            self.assertAlmostEqual(aichat.cost_yen("opus", SimpleNamespace(input_tokens=10_000, output_tokens=2_000)), 12.0)
        self.assertGreater(cost, 0)
        self.assertEqual(sent["model"], "claude-opus-5-5")
        self.assertEqual(len(sent["messages"]), 3)
        self.assertFalse(aichat.ask("haiku", [], "x", [], FakeClient(resp("refusal", "")))[0])
        st = aichat.Store(None)
        st.add_cost("opus", 12.0)
        st.add_cost("haiku", 0.5)
        self.assertEqual(st.cost_day(core.today()), {"n": 2, "cost": 12.5, "rev": 50})
        self.assertIn("原価", st.cost_text())
        self.assertIn("切れました", aichat.ask("haiku", [], "x", [], FakeClient(resp("max_tokens", "途中")))[1])

        class Broken:
            messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("x")))
        self.assertFalse(aichat.ask("sonnet", [], "x", [], Broken())[0])
        parts = aichat.split("あ" * 5000)
        self.assertTrue(all(len(p) <= 1900 for p in parts) and "".join(parts) == "あ" * 5000)

    def test_texts(self):
        from discord_free import aichat
        t = aichat.panel_text()
        for word in ("10円", "20円", "40円", "100円", "200円", "400円", "低レベル", "中レベル", "高レベル"):
            self.assertIn(word, t)
        self.assertIn("会話 **3回**", core.result_text({"result": {"product": "ai", "plan": "opus", "turns": 3, "files": 1}}))


class ThroughAppAI(ThroughApp):
    def test_ai_order_limit_and_delivery(self):
        r = self.free.shop._call(U1, "post", "/api/ai/order", {"plan": "sonnet", "turns": 7, "files": 2})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 7 * 20 + 2 * 10)
        r2 = self.free.shop._call(U1, "post", "/api/ai/order", {"plan": "haiku", "turns": 10, "files": 0})
        self.assertEqual(r2[0], 200, r2[1])                                  # 払っていない前の注文は置き換え
        self.assertNotIn(r[1]["order"], A._orders)
        o = A._orders[r2[1]["order"]]
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "ai", "plan": "haiku", "turns": 10, "files": 0})
        r3 = self.free.shop._call(U1, "post", "/api/ai/order", {"plan": "haiku", "turns": 1, "files": 0})
        self.assertEqual(r3[0], 400)                                          # きょうはもう10回
        self.assertEqual(self.free.shop._call(U2, "post", "/api/ai/order", {"plan": "opus", "turns": 11})[0], 400)
        row = next(x for x in self.free.recent_orders(U1) if x["order"] == r2[1]["order"])
        self.assertEqual(row["product"], "ai")


class AIChatBot(unittest.TestCase):
    def test_answer_uses_and_gives_back(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import aichat
        from discord_free import bot as B
        store = aichat.Store(None)
        store.grant("o1", U1, "haiku", 2, 1)
        store.open_thread(700, U1, "haiku")
        sent = []

        class Ch:
            id = 700

            async def send(self, text, **kw):
                sent.append(text)

            def typing(self):
                return _Typing()

        class _Typing:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class Att:
            filename, content_type, size = "a.txt", "text/plain", 5

            async def read(self):
                return b"hello"
        fake = SimpleNamespace(ai_store=store, _ai_busy=set(), content_intent=True, ai_watch=AsyncMock())   # 見張りは別のテスト
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), \
                patch.object(aichat, "ask", return_value=(True, "こたえ @everyone")):
            asyncio.run(B.FreeBot.ai_answer(fake, Ch(), U1, "しつもん", [Att()]))
        self.assertIn("こたえ", sent[-1])
        self.assertEqual(store.left(U1), ({"haiku": 1}, 0))                   # 1回とファイル1個を使った
        self.assertEqual(len(store.thread(700)["hist"]), 2)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), \
                patch.object(aichat, "ask", return_value=(False, "失敗しました")):
            asyncio.run(B.FreeBot.ai_answer(fake, Ch(), U1, "もう一回", []))
        self.assertEqual(store.left(U1), ({"haiku": 1}, 0))                   # 失敗 → 戻した
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), \
                patch.object(aichat, "ask", return_value=(True, "ok")):
            asyncio.run(B.FreeBot.ai_answer(fake, Ch(), U1, "a", []))
            asyncio.run(B.FreeBot.ai_answer(fake, Ch(), U1, "b", []))           # 残りなし → 使わない
        self.assertIn("残りがありません", sent[-1])
        self.assertEqual(store.left(U1), ({}, 0))

    def test_panel_registered(self):
        from discord_free import bot as B
        self.assertIn("ai", core.PANEL_KINDS)
        ids = {c.custom_id for c in B.AIPanel().children} | {c.custom_id for c in B.AIThreadView().children}
        self.assertTrue({"ai:buy", "ai:talk", "ai:left", "ai:t:plan", "ai:t:write", "ai:t:end"} <= ids)


class AIReviewGate(unittest.TestCase):
    def test_credits_only_after_review(self):
        from types import SimpleNamespace

        from discord_free import aichat, records
        from discord_free import bot as B
        store = aichat.Store(None)
        orders = [{"order": "o9", "product": "ai", "state": "done", "result": {"product": "ai", "plan": "haiku", "turns": 3, "files": 0}}]
        fake = SimpleNamespace(ai_store=store, free=SimpleNamespace(unlimited=lambda u: u == OWNER,
                                                                    recent_orders=lambda u, n: orders))
        fake.ai_grant = lambda o, u, r: B.FreeBot.ai_grant(fake, o, u, r)
        with patch.object(records, "has", return_value=False):
            self.assertEqual(B.FreeBot.ai_sync(fake, U1), ["o9"])             # 感想がまだ → 足さない
            self.assertEqual(store.left(U1), ({}, 0))
            self.assertTrue(B.FreeBot.ai_grant(fake, "o8", OWNER, orders[0]["result"]))   # 管理者はそのまま
        with patch.object(records, "has", return_value=True):
            self.assertEqual(B.FreeBot.ai_sync(fake, U1), [])
        self.assertEqual(store.left(U1), ({"haiku": 3}, 0))
        self.assertIn("ai", records.LABELS)
        self.assertEqual(B.ai_review_view(["o9"]).children[0].custom_id, "rv:m:a:o9")


class AIChannelLock(unittest.TestCase):
    def test_ai_channel_keeps_thread_posting(self):
        from discord_free import support
        self.assertNotIn("send_messages_in_threads", support._locked_fields(True))
        self.assertIn("send_messages_in_threads", support._locked_fields(False))


class Kuji(unittest.TestCase):
    def test_draw_table(self):
        from discord_free import kuji
        self.assertEqual([kuji.draw(r) for r in (0, 99, 100, 599, 600, 2_599, 2_600, 12_599, 12_600, 42_599, 42_600, 999_999)],
                         [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6])
        self.assertTrue(all(1 <= kuji.draw() <= 6 for _ in range(200)))
        t = kuji.panel_text()
        self.assertIn("200円", t)
        self.assertNotIn("%", t.replace("10%割引", "").replace("5%割引", ""))   # 確率はパネルに出さない
        import pricing
        prices = {"period": pricing.ticket_period_price, "free": lambda _d: pricing.PRICES["ticket_once"]}
        for _r, _n, kind, val, _p in kuji.PRIZES:                               # 景品の価値は 200円×20＝4,000円まで
            if kind in prices:
                self.assertLessEqual(prices[kind](val), 4000)


class ThroughAppKuji(ThroughApp):
    def test_kuji_order_draws_once_and_coupon_works(self):
        from discord_free import kuji
        s, d, _ = self.free.shop._call(U1, "post", "/api/kuji/order", {})
        self.assertEqual((s, d["amount"]), (200, kuji.PRICE))
        o = A._orders[d["order"]]
        o["state"] = "paid"
        with patch.object(kuji, "draw", return_value=5), A.app.test_request_context():
            A._start_paid_order(o)
        res = o["result"]
        self.assertEqual((o["state"], res["product"], res["rank"]), ("done", "kuji", 5))
        self.assertTrue(res["coupon"].startswith("KT-"))
        self.assertIn("5等", core.result_text({"result": res}))
        o["state"] = "paid"                                                     # 万一もう一度通っても、引き直さない・同じコード
        with patch.object(kuji, "draw", return_value=1), A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["result"]["rank"], o["result"]["coupon"]), (5, res["coupon"]))
        body = core.with_coupon(core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw"), res["coupon"])
        q = self.free.quote(U2, body)                                           # 10%引きで使える
        self.assertTrue(q.ok, q.error)
        self.assertEqual(q.amount, self.free.price(core.tsum_body("line", ["tsum_all_lv"], "a@example.com", "pw")) * 9 // 10)


class ReviewSweepFixes(unittest.TestCase):
    """2026-12-01 の総点検で直したもの。"""

    def test_spend_undo_only_for_todays_own_link(self):
        from discord_free import ppops as O
        from discord_free import support as S
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        t = time.time()
        O.record_spend(st, "link", 5000, t, order_id="A1")
        self.assertFalse(O.undo_spend(st, "link", 5000, "OTHER", t))        # ほかで作ったリンクの取り消しでは戻さない
        self.assertEqual(O.spent_today(st, t), 5000)
        self.assertFalse(O.undo_spend(st, "link", 5000, "A1", t + 86400))   # きのうの分は、きょうの合計に関係ない
        self.assertTrue(O.undo_spend(st, "link", 5000, "A1", t))
        self.assertEqual(O.spent_today(st, t), 0)

    def test_paypay_network_error_becomes_unsure_operror(self):
        import asyncio

        from discord_free import ppops as O

        async def boom(*a, **k):
            raise G.PayPayError("mobile_network", "通信エラー")
        with patch.object(G, "_mobile_post", boom):
            with self.assertRaises(O.OpError) as cm:
                asyncio.run(O.send_money("x", 100))
            self.assertTrue(cm.exception.unsure)                             # 通っているかもしれない
            with self.assertRaises(O.OpError) as cm:
                asyncio.run(O._post("/x", {}, {}))
            self.assertFalse(cm.exception.unsure)

    def test_status_button_has_callback(self):
        from discord_free import bot as B
        b = B.status_button()
        self.assertNotEqual(b.callback.__func__ if hasattr(b.callback, "__func__") else b.callback,
                            B.discord.ui.Button.callback)

    def test_handoff_waits_for_handler(self):
        from discord_free import maclink as L
        got = []
        with patch.object(L, "_handoff_fn", None), patch.object(L, "_pending_handoff", []), \
                patch.object(L, "ready", return_value=True), \
                patch.object(L, "_post", return_value={"handoff": {"tickets": [{"channel": 1, "user": 2}]}}):
            L.send_heartbeat({})                                             # まだ受け取る側がいない → 持っておく
            self.assertEqual(len(L._pending_handoff), 1)
            L._handoff_fn = got.extend
            L._flush_handoff()
            self.assertEqual((got, L._pending_handoff), ([{"channel": 1, "user": 2}], []))


class ThroughAppFreeFail(ThroughApp):
    def test_failed_free_start_leaves_no_runnable_order(self):
        body = core.tsum_body("line", ["tsum_box"], "a@example.com", "pw")
        with patch.object(core, "FREE_MAX", 100), patch.object(A, "_start_job", side_effect=RuntimeError("x")):
            job, err = self.free.run_free(U1, body)
        self.assertIsNone(job)
        self.assertFalse(self.free.store.used_today(U1))                     # 無料の回数は戻す
        mine = [o for o in A._orders.values() if o.get("state") == "paid" and o.get("arguments") is not None]
        self.assertEqual(mine, [])                                           # 0円でもう一度実行できる注文は残さない


class OpsTools(unittest.TestCase):
    """安全な再起動・日報・くじの履歴・購入履歴（2026-12-01）。"""

    def test_busy_and_report_due(self):
        from discord_free import ops
        rows = [{"state": "done"}, {"state": "started"}, {"state": "paying"}, {"state": "paid"}]
        self.assertEqual(len(ops.busy(rows)), 2)
        import datetime as _d
        at = _d.datetime(2026, 12, 1, 23, 51, tzinfo=core.JST).timestamp()
        self.assertTrue(ops.report_due(None, at))
        self.assertFalse(ops.report_due("2026-12-01", at))
        self.assertFalse(ops.report_due(None, at - 3600))                     # 22:51 はまだ

    def test_report_text(self):
        from discord_free import ops
        kuji_rows = [{"product": "kuji", "state": "done", "created": 1, "result": {"rank": 6}},
                     {"product": "kuji", "state": "done", "created": 1, "result": {"rank": 3}}]
        t = ops.report_text({"yen": 1200, "paid": 3, "free": 0, "per": {"tsum": 1000, "kuji": 200}},
                            [("m", "ログインに失敗"), ("m", "ログインに失敗")], {"n": 4, "cost": 30.0, "rev": 100}, kuji_rows,
                            {"tsum": "ツム", "kuji": "くじ"})
        for word in ("1,200円", "失敗 2件", "ログインに失敗：2件", "AIチャット", "利益", "くじ** 2回", "3等 1"):
            self.assertIn(word, t)
        self.assertIn("赤字", ops.report_text({"yen": 0, "paid": 0, "free": 0, "per": {}}, [], {"n": 1, "cost": 50.0, "rev": 10}, [], {}))

    def test_kuji_and_purchase_history(self):
        from discord_free import ops
        rows = [{"product": "kuji", "state": "done", "created": 100, "user": 5, "result": {"rank": 1, "prize": "期間"}},
                {"product": "ai", "state": "done", "created": 50, "amount": 100, "summary": "AI", "result": {"product": "ai"}},
                {"state": "done", "created": 40, "amount": 1000, "summary": "1回チケット", "result": {"coupon": "FR-AAAA-BBBB"}}]
        self.assertIn("**1等** <@5>", ops.kuji_history_text(rows))
        t = ops.purchase_history_text(rows, ({"opus": 3}, 1), lambda c: "未使用")
        self.assertIn("FR-AAAA-BBBB`（未使用）", t)
        self.assertIn("あと" if False else "3回", t)
        self.assertEqual(ops.purchase_history_text([], ({}, 0), str), "まだご購入はありません。")

    def test_restart_waits_for_busy_orders(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import ops
        from discord_free import support as S
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        A_fake = SimpleNamespace(_drain_until=0.0)
        fake = SimpleNamespace(settings=st, free=SimpleNamespace(A=A_fake), notify=AsyncMock(), console_live=lambda: False)
        busy = [[{"state": "started"}]]
        fake.busy_now = lambda: busy[0]
        fake.restart_pending = lambda: B.FreeBot.restart_pending(fake)
        exits = []

        class FakeTimer:   # 本当に終了させない・2秒待たない：関数だけ捕まえる
            def __init__(self, delay, fn):
                self.fn = fn

            def start(self):
                exits.append(self.fn)
        with patch.object(ops, "RESTART_FILE", Path(tempfile.mkdtemp()) / "restart.request"), \
                patch.object(B.threading, "Timer", FakeTimer), patch.object(B.os, "_exit"), \
                patch.object(B.admin.console, "audit"):
            ops.RESTART_FILE.write_text("")                                   # Claude が頼む（ファイル）
            asyncio.run(B.FreeBot.restart_tick(fake))
            self.assertEqual(exits, [])                                        # 実行中 → まだ再起動しない
            self.assertGreater(A_fake._drain_until, time.time())               # 新しい実行は始めない
            busy[0] = []
            asyncio.run(B.FreeBot.restart_tick(fake))
            self.assertEqual(len(exits), 1)                                    # 終わった → 自分で終了（launchd が起動し直す）
            exits[0]()                                                         # タイマーが呼ぶ関数＝os._exit（モック）
            B.os._exit.assert_called_once_with(0)
            self.assertFalse(ops.RESTART_FILE.exists())
            asyncio.run(B.FreeBot.restart_tick(fake))
            self.assertEqual(len(exits), 1)                                    # 2回目はしない

    def test_force_restart_does_not_wait(self):
        """⚡ 強制再起動：実行中があっても待たずに終了。予約は消す（起動後に二重に再起動しない）。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import ops
        from discord_free import support as S
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        fake = SimpleNamespace(settings=st, free=SimpleNamespace(A=SimpleNamespace(_drain_until=999.0)), notify=AsyncMock(),
                               busy_now=lambda: [{"state": "started"}])
        fake.cancel_restart = lambda: B.FreeBot.cancel_restart(fake)
        exits = []

        class FakeTimer:
            def __init__(self, delay, fn):
                self.fn = fn

            def start(self):
                exits.append(self.fn)
        with patch.object(ops, "RESTART_FILE", Path(tempfile.mkdtemp()) / "restart.request"), \
                patch.object(B.threading, "Timer", FakeTimer), patch.object(B.os, "_exit"), \
                patch.object(B.admin.console, "audit"):
            ops.RESTART_FILE.write_text("")
            st.set("restart_pending", {"at": time.time(), "by": "x"})
            asyncio.run(B.FreeBot.force_restart(fake, "<@1>", 1))
            self.assertEqual(len(exits), 1)                                    # 実行中があっても待たない
            self.assertFalse(ops.RESTART_FILE.exists())
            self.assertFalse((st.get("restart_pending") or {}).get("at"))     # 予約は消した
            self.assertIn("1件", fake.notify.await_args.args[0])
            exits[0]()
            B.os._exit.assert_called_once_with(0)

    def test_admin_buttons_have_actions(self):
        from discord_free import admin
        for view in (admin.OrdersView(), admin.ServerView()):
            for c in view.children:
                self.assertTrue(c.custom_id)
        for key in ("report", "aicost", "kujihist", "safe_restart", "cancel_restart"):
            self.assertIn(key, admin.ACTIONS)


class ThroughAppKujiLimit(ThroughApp):
    def test_kuji_daily_limit(self):
        from discord_free import kuji
        for i in range(kuji.DAY_MAX):
            s, d, _ = self.free.shop._call(U1, "post", "/api/kuji/order", {})
            self.assertEqual(s, 200, d)
            A._orders[d["order"]]["state"] = "done"                          # 払って引いた
        s, d, _ = self.free.shop._call(U1, "post", "/api/kuji/order", {})
        self.assertEqual(s, 400)
        self.assertIn("1日", d["error"])


class SafeMacReboot(unittest.TestCase):
    def test_mac_reboot_waits_and_reports_failure(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        from discord_free import ops
        from discord_free import support as S
        st = S.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        A_fake = SimpleNamespace(_drain_until=0.0)
        fake = SimpleNamespace(settings=st, free=SimpleNamespace(A=A_fake), notify=AsyncMock(), console_live=lambda: False)
        busy = [[{"state": "started"}]]
        fake.busy_now = lambda: busy[0]
        fake.restart_pending = lambda: B.FreeBot.restart_pending(fake)
        fake.restart_tick = lambda: B.FreeBot.restart_tick(fake)
        fake.cancel_restart = lambda: B.FreeBot.cancel_restart(fake)
        ran = []

        async def shell(cmd, timeout=60):
            ran.append(cmd)
            return 1, "System Events got an error"
        with patch.object(ops, "RESTART_FILE", Path(tempfile.mkdtemp()) / "r"), \
                patch.object(B.admin.console, "run_shell", shell), patch.object(B.admin.console, "detach") as det:
            msg = asyncio.run(B.FreeBot.request_restart(fake, "<@1>", "mac"))
            self.assertIn("1件", msg)
            self.assertEqual(ran, [])                                          # 実行中 → まだ再起動しない
            busy[0] = []
            asyncio.run(B.FreeBot.restart_tick(fake))
            self.assertEqual(ran, [B.admin.console.FIXED["reboot"][1]])        # 終わった → Mac を再起動
            det.assert_not_called()                                            # ボットの再起動ではない
            self.assertIn("再起動できませんでした", fake.notify.await_args.args[0])   # 失敗したら知らせて
            self.assertEqual(A_fake._drain_until, 0.0)                          # 受付を戻す
            self.assertFalse(st.get("restart_pending"))


class Psp(unittest.TestCase):
    """プロスピ代行：料金・入力確認・引き継ぎ情報の暗号化預かり。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3")   # 完了で感想の控えを書く
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_price_and_check(self):
        from discord_free import psp
        self.assertEqual((psp.price("rank"), psp.price("m10"), psp.price("m20"), psp.price("m30")), (250, 550, 1100, 1650))
        self.assertEqual(psp.price("mcustom", 10), 550)
        self.assertEqual(psp.price("mcustom", 11), 1100)       # 10周ごと切り上げ
        self.assertEqual(psp.price("mcustom", 30), 1650)
        self.assertEqual(psp.laps_of("mcustom", 25), 25)
        self.assertEqual(psp.laps_of("m20"), 20)
        self.assertEqual(psp.check_order("m10", "ABCD1234", "pw"), "")
        self.assertIn("8文字", psp.check_order("m10", "ABC", "pw"))
        self.assertIn("パスワード", psp.check_order("m10", "ABCD1234", ""))
        self.assertIn("周回数", psp.check_order("mcustom", "ABCD1234", "pw", 5))
        self.assertIn("商品", psp.check_order("xxx", "ABCD1234", "pw"))
        self.assertIn("★M 20周", psp.product_label("mcustom", 20))
        self.assertIn("プロスピ", psp.panel_text())

    def test_cred_store_encrypts_and_forgets(self):
        from discord_free import psp
        path = os.path.join(self.tmp.name, "psp.json")
        s = psp.CredStore(path)
        s.put("ref1", U1, "m10", 10, "ABCD1234", "secretpw")
        raw = open(path, encoding="utf-8").read()
        self.assertNotIn("secretpw", raw)                      # 平文で保存しない
        self.assertNotIn("ABCD1234", raw)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp.name, "psp.key")), 32)
        again = psp.CredStore(path)                            # 再起動しても復号できる
        c = again.get("ref1")
        self.assertEqual((c["trans_cd"], c["password"], c["product"], c["uid"]), ("ABCD1234", "secretpw", "m10", U1))
        again.forget("ref1")
        self.assertIsNone(psp.CredStore(path).get("ref1"))

    def test_engine_off_by_default(self):
        from discord_free import psp
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PSP_ENGINE_ON", None)
            self.assertFalse(psp.engine_on())

    def test_panel_and_modal_wiring(self):
        from discord_free import bot as B
        from discord_free import psp
        self.assertIn("psp", core.PANEL_KINDS)
        panel = B.PspPanel()
        sel = next(c for c in panel.children if getattr(c, "custom_id", "") == "psp:menu")
        self.assertEqual({o.value for o in sel.options}, set(psp.PRODUCTS))   # 全商品がプルダウンに並ぶ
        self.assertTrue(all(o.description for o in sel.options))             # 各商品に説明がつく（わかりやすく）
        self.assertEqual(len(sel.options), len(psp.MENU_ORDER))
        ids = [getattr(c, "custom_id", "") for c in panel.children]
        self.assertIn("psp:acct", ids)
        self.assertIn("free:mypage", ids)                      # 👤 マイページも付く（購入履歴はこの中）
        m = B.PspModal(None, "mcustom")
        self.assertEqual(len(m.children), 3)                   # コード・パスワード・周回数
        self.assertEqual(len(B.PspModal(None, "m10").children), 2)

    def test_start_done_texts(self):
        from discord_free import psp
        self.assertIn("★M 10周", psp.started_text("m10", 10))
        self.assertIn("ログインしないで", psp.started_text("m10", 10))
        self.assertIn("完了", psp.done_text("m20", 20))
        self.assertIn("★M 20周", psp.done_text("m20", 20))

    def test_wait_buttons_notify_customer(self):
        """作業待ちの ▶️開始 / ✅完了 ボタンが、お客さんに定型DMを送る（完了は情報も消す）。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import admin, psp
        from discord_free import bot as B
        creds = psp.CredStore(None)                            # path None＝暗号化なしの素の保持（テスト用）
        creds.put("refX", U1, "m20", 20, "ABCD1234", "pw")

        def ia(uid=OWNER, dm_ok=True):
            client = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}), psp_creds=creds, settings={},
                                     dm=AsyncMock(return_value=dm_ok), refresh_panels=AsyncMock())
            client.optional_review_view = B.FreeBot.optional_review_view.__get__(client)
            return SimpleNamespace(user=SimpleNamespace(id=uid), client=client,
                                   response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), is_done=lambda: False))

        async def run():
            i = ia()
            await admin.psp_start_button("refX").callback(i)
            self.assertEqual(i.client.dm.await_args.args[0], U1)
            self.assertIn("開始", i.client.dm.await_args.args[1])
            self.assertIsNotNone(creds.get("refX"))            # 開始では消さない

            i2 = ia()
            await admin.psp_done_button("refX").callback(i2)
            self.assertIn("完了", i2.client.dm.await_args.args[1])
            self.assertIsNone(creds.get("refX"))               # 完了で引き継ぎ情報を消す

            bad = ia(uid=U2)                                    # 管理者以外は弾く・DMしない
            await admin.psp_start_button("refX").callback(bad)
            bad.client.dm.assert_not_awaited()
        asyncio.run(run())


class PspCompletion(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import psp, support

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = support.Settings(os.path.join(tmp.name, "settings.json"))
        creds = psp.CredStore(None)
        creds.put("result-ref", U1, "m10", 10, "", "")
        self.bot = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}), psp_creds=creds, settings=settings,
                                   dm=AsyncMock(), dm_file=AsyncMock(return_value=True),
                                   optional_review_view=AsyncMock(return_value=None), refresh_panels=AsyncMock())
        self.note_item = self.enterContext(patch("discord_free.records.note_item"))
        self.enterContext(patch("discord_free.console.audit"))

    def interaction(self, uid=OWNER):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        response = SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock())
        response.is_done = lambda: response.edit_message.await_count > 0
        return SimpleNamespace(user=SimpleNamespace(id=uid), client=self.bot, response=response,
                               followup=SimpleNamespace(send=AsyncMock()))

    async def open_modal(self, ref="result-ref"):
        from discord_free import admin

        ia = self.interaction()
        await admin.psp_done_button(ref).callback(ia)
        return ia.response.send_modal.await_args.args[0]

    def attachment(self, size=3):
        import io
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import discord

        return SimpleNamespace(size=size, filename="result.txt",
                               to_file=AsyncMock(return_value=discord.File(io.BytesIO(b"abc"), filename="result.txt")))

    async def test_missing_and_empty_file_stop_at_preview_and_operation(self):
        from discord_free import console, opsreg

        modal = await self.open_modal()
        for files, reason in (([], "添付ファイルがありません"), ([self.attachment(size=0)], "空でない")):
            with self.subTest(reason=reason):
                modal.upload.component.values[:] = files
                ia = self.interaction()
                await modal.on_submit(ia)
                response = ia.response.send_message.await_args
                self.assertIn(reason, response.args[0])
                self.assertIn("自動チェック", response.args[0])
                self.assertIn("目で確認", response.args[0])
                self.assertNotIn("view", response.kwargs)
        args = {"ref": "result-ref", "attachment": "添付の代わりの文字列"}
        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER)
        self.assertFalse(result["ok"])
        self.assertIn("添付ファイルがありません", result["text"])
        with patch.object(console, "pin_set", return_value=True), patch.object(console, "totp_on", return_value=True), \
                patch.object(console, "check_auth", return_value=(True, "")):
            result = await opsreg.call(self.bot, "psp_done", args, via="vps", attachment=self.attachment())
        self.assertFalse(result["ok"])
        self.assertIn("添付ファイルがありません", result["text"])
        self.bot.dm.assert_not_awaited()
        self.bot.dm_file.assert_not_awaited()
        self.note_item.assert_not_called()
        self.assertIsNotNone(self.bot.psp_creds.get("result-ref"))

    async def test_attachment_size_limit_at_preview_and_operation(self):
        from discord_free import opsreg

        limit = 10 * 1024 * 1024
        modal = await self.open_modal()
        oversized = self.attachment(size=limit + 1)
        modal.upload.component.values[:] = [oversized]
        ia = self.interaction()
        await modal.on_submit(ia)
        response = ia.response.send_message.await_args
        self.assertIn("10MB 以下", response.args[0])
        self.assertNotIn("view", response.kwargs)

        result = await opsreg.call(self.bot, "psp_done", {"ref": "result-ref"}, who=OWNER, attachment=oversized)
        self.assertFalse(result["ok"])
        self.assertIn("10MB 以下", result["text"])
        oversized.to_file.assert_not_awaited()
        self.bot.dm_file.assert_not_awaited()
        self.assertIsNotNone(self.bot.psp_creds.get("result-ref"))

        at_limit = self.attachment(size=limit)
        modal.upload.component.values[:] = [at_limit]
        ia = self.interaction()
        await modal.on_submit(ia)
        response = ia.response.send_message.await_args
        self.assertIn("✅ 添付1件・10MB以下", response.args[0])
        await response.kwargs["view"].children[0].callback(self.interaction())
        at_limit.to_file.assert_awaited_once()
        self.bot.dm_file.assert_awaited_once()
        self.assertIsNone(self.bot.psp_creds.get("result-ref"))

    async def test_configured_menu_sends_attachment_only_after_owner_confirms(self):
        import asyncio
        from copy import copy

        self.bot.settings.set("psp_completion_attachment_products", ["m10", "m20"])
        self.bot.psp_creds.put("extra-ref", U2, "m20", 20, "", "")
        modal = await self.open_modal("extra-ref")
        file = self.attachment()
        modal.upload.component.values.append(file)
        ia = self.interaction()
        await modal.on_submit(ia)
        response = ia.response.send_message.await_args
        for text in ("自動チェック", "添付1件", "result.txt", "目で確認", "★M 20周", f"<@{U2}>"):
            self.assertIn(text, response.args[0])
        self.assertTrue(response.kwargs["ephemeral"])
        self.bot.dm_file.assert_not_awaited()
        file.to_file.assert_not_awaited()
        confirm = response.kwargs["view"].children[0]
        await confirm.callback(self.interaction(U1))
        self.bot.dm_file.assert_not_awaited()
        other_bot_ia = self.interaction()
        other_bot_ia.client = copy(self.bot)   # VEGA Pro と同様、預かり情報を共有する別のボット
        await asyncio.gather(confirm.callback(self.interaction()), confirm.callback(other_bot_ia))
        self.bot.dm_file.assert_awaited_once()
        uid, text, sent_file, _view = self.bot.dm_file.await_args.args
        self.assertEqual((uid, sent_file.filename), (U2, "result.txt"))
        self.assertIn("完了", text)
        self.bot.dm.assert_not_awaited()
        self.assertIsNone(self.bot.psp_creds.get("extra-ref"))

    async def test_unreadable_attachment_and_failed_dm_keep_order_for_retry(self):
        from types import SimpleNamespace

        import discord

        from discord_free import opsreg

        args = {"ref": "result-ref"}
        expired = self.attachment()
        expired.to_file.side_effect = discord.HTTPException(SimpleNamespace(status=404, reason="Not Found"), "")
        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER, attachment=expired)
        self.assertFalse(result["ok"])
        self.assertIn("読み込めません", result["text"])
        self.bot.dm_file.assert_not_awaited()
        self.note_item.assert_not_called()
        self.assertIsNotNone(self.bot.psp_creds.get("result-ref"))

        self.bot.dm_file.return_value = False
        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER, attachment=self.attachment())
        self.assertFalse(result["ok"])
        self.assertIn("送れませんでした", result["text"])
        self.assertIsNotNone(self.bot.psp_creds.get("result-ref"))
        self.note_item.assert_not_called()

        async def deliver(uid, text, file, view):
            self.note_item.assert_not_called()
            return True

        self.bot.dm_file.side_effect = deliver
        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER, attachment=self.attachment())
        self.assertTrue(result["ok"])
        self.note_item.assert_called_once_with("dc:result-ref", "★M 10周")
        self.assertIsNone(self.bot.psp_creds.get("result-ref"))
        self.bot.dm.assert_not_awaited()

    async def test_failed_review_record_does_not_reopen_delivered_order(self):
        from discord_free import opsreg

        self.note_item.side_effect = OSError
        args = {"ref": "result-ref"}
        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER, attachment=self.attachment())
        self.assertTrue(result["ok"])
        self.assertIn("感想用の注文内容は記録できませんでした", result["text"])
        self.assertIsNone(self.bot.psp_creds.get("result-ref"))

        result = await opsreg.call(self.bot, "psp_done", args, who=OWNER, attachment=self.attachment())
        self.assertFalse(result["ok"])
        self.bot.dm_file.assert_awaited_once()

    async def test_without_attachment_records_only_when_dm_succeeds(self):
        from discord_free import opsreg

        self.bot.psp_creds.put("no-file-failed", U1, "m20", 20, "", "")
        self.bot.dm.return_value = False
        result = await opsreg.call(self.bot, "psp_done", {"ref": "no-file-failed"}, who=OWNER)
        self.assertTrue(result["ok"])
        self.assertIn("完了DMは届いていません", result["text"])
        self.assertIsNone(self.bot.psp_creds.get("no-file-failed"))
        self.note_item.assert_not_called()

        async def deliver(uid, text, view):
            self.note_item.assert_not_called()
            return True

        self.bot.psp_creds.put("no-file-sent", U1, "m20", 20, "", "")
        self.bot.dm.side_effect = deliver
        result = await opsreg.call(self.bot, "psp_done", {"ref": "no-file-sent"}, who=OWNER)
        self.assertTrue(result["ok"])
        self.note_item.assert_called_once_with("dc:no-file-sent", "★M 20周")
        self.assertIsNone(self.bot.psp_creds.get("no-file-sent"))
        self.bot.dm_file.assert_not_awaited()


class ThroughAppPsp(ThroughApp):
    def test_psp_order_and_delivery(self):
        ref = "psptest123456"
        r = self.free.shop._call(U1, "post", "/api/psp/order", {"product": "m20", "ref": ref, "laps": 20, "energy": False})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 1100)
        o = A._orders[r[1]["order"]]
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "psp", "ref": ref, "product_key": "m20", "laps": 20, "energy": False})
        self.assertEqual(self.free.shop._call(U1, "post", "/api/psp/order", {"product": "xxx", "ref": ref})[0], 400)
        self.assertEqual(self.free.shop._call(U1, "post", "/api/psp/order", {"product": "m10", "ref": "bad ref!"})[0], 400)

    def test_psp_admin_free(self):
        """管理者タダ：ボットから admin_free を付けると 0円の支払い済み注文になり、そのまま受け渡しへ進む。"""
        ref = "pspfree123456"
        r = self.free.shop._call(U1, "post", "/api/psp/order",
                                 {"product": "m20", "ref": ref, "laps": 20, "energy": False, "admin_free": True})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual((r[1]["amount"], r[1].get("admin_free")), (0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"], o.get("admin_free")), ("paid", 0, True))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["state"], o["result"]["product"]), ("done", "psp"))

    def test_admin_free_only_from_bot(self):
        """admin_free を honor するのは Discord ボットの中からの呼び出し（REMOTE_ADDR が discord:）のときだけ。"""
        with A.app.test_request_context(environ_overrides={"REMOTE_ADDR": "1.2.3.4"}):
            self.assertFalse(A._bot_admin_free({"admin_free": True}))          # 外からの HTTP では無効
        with A.app.test_request_context(environ_overrides={"REMOTE_ADDR": "discord:5"}):
            self.assertTrue(A._bot_admin_free({"admin_free": True}))           # ボットの中からは有効
            self.assertFalse(A._bot_admin_free({}))                            # フラグが無ければ当然 False


class PspAccounts(unittest.TestCase):
    """リセマラ垢の在庫・予約・販売。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_stock_reserve_sell_and_encrypt(self):
        from discord_free import psp
        path = os.path.join(self.tmp.name, "stock.json")
        st = psp.StockStore(path)
        a = st.add("Sランク A所持", "メモ", 500, "ABCD1234", "pw1")
        st.add("ハズレ", "", 200, "EFGH5678", "pw2")
        raw = open(path, encoding="utf-8").read()
        self.assertNotIn("ABCD1234", raw)                      # 平文で保存しない
        self.assertNotIn("pw1", raw)
        self.assertEqual(len(st.available()), 2)
        self.assertNotIn("trans_cd", st.available()[0])        # 一覧に引き継ぎ情報は出さない
        got = st.reserve(a, "ref1")
        self.assertEqual(got["rank"], "Sランク A所持")
        self.assertIsNone(st.reserve(a, "ref2"))               # 予約済みは取れない
        self.assertEqual(len(st.available()), 1)
        cred = st.sell("ref1")                                 # 支払い済み → 引き継ぎ情報つきで渡す・在庫から消える
        self.assertEqual((cred["trans_cd"], cred["password"]), ("ABCD1234", "pw1"))
        self.assertIsNone(st.sell("ref1"))                     # 二重には渡さない
        self.assertEqual(len(psp.StockStore(path).items()), 1)   # 残り1件（再起動しても）

    def test_reservation_released_when_stale(self):
        from discord_free import psp
        st = psp.StockStore(os.path.join(self.tmp.name, "s.json"))
        a = st.add("A", "", 300, "ABCD1234", "pw")
        st.reserve(a, "refX")
        self.assertEqual(len(st.available()), 0)
        with patch("discord_free.psp.time.time", return_value=time.time() + psp.RESERVE_TTL + 1):
            self.assertEqual(len(st.available()), 1)            # 30分で予約が解ける
        self.assertIsNone(st.by_ref("refX"))

    def test_release_puts_back(self):
        from discord_free import psp
        st = psp.StockStore(None)
        a = st.add("A", "", 300, "ABCD1234", "pw")
        st.reserve(a, "r")
        st.release("r")
        self.assertEqual(len(st.available()), 1)

    def test_panel_has_account_button(self):
        from discord_free import bot as B
        ids = [c.custom_id for c in B.PspPanel().children]
        self.assertIn("psp:acct", ids)
        self.assertIn("在庫", B.psp_mod.stock_summary([{"state": "available", "rank": "S", "price": 300}]))
        self.assertIn("在庫なし", B.psp_mod.stock_summary([]))

    def test_psp_create_admin_free_skips_payview(self):
        """管理者（unlimited）がプロスピ代行を頼むと、body に admin_free を付け、PayView を出さずに受け渡しへ流す。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        calls = {}

        def _call(uid, method, path, body=None):
            calls["body"] = body
            return 200, {"order": "o1", "admin_free": True, "amount": 0}, None

        free = SimpleNamespace(unlimited=lambda u: True, remember=lambda u: None,
                               shop=SimpleNamespace(_call=_call),
                               retry=lambda u, o: ("done", "", "", {"result": {"product": "psp"}}))
        creds = SimpleNamespace(put=lambda *a: None, forget=lambda *a: None)
        fake = SimpleNamespace(free=free, psp_creds=creds)
        ia = SimpleNamespace(user=SimpleNamespace(id=OWNER),
                             response=SimpleNamespace(defer=AsyncMock()),
                             followup=SimpleNamespace(send=AsyncMock()))
        with patch.object(B, "after_pay", new=AsyncMock()) as ap:
            asyncio.run(B.FreeBot.psp_create(fake, ia, "m20", "ABCD1234", "pw", 20))
        self.assertTrue(calls["body"]["admin_free"])            # オーナーなので admin_free を付けた
        ap.assert_awaited_once()                                 # 支払いを飛ばして受け渡しへ
        self.assertEqual(ap.await_args.args[3], 0)               # 金額 0 で after_pay
        sent = [c.args[0] for c in ia.followup.send.await_args_list]
        self.assertTrue(any("無料" in s for s in sent))          # 「管理者なので無料」を見せた


class ThroughAppPspAcct(ThroughApp):
    def test_account_order_clamps_and_delivers(self):
        r = self.free.shop._call(U1, "post", "/api/psp/account/order", {"ref": "pspacct12345", "rank": "S", "price": 500})
        self.assertEqual((r[0], r[1]["amount"]), (200, 500))
        o = A._orders[r[1]["order"]]
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["result"], {"product": "psp_acct", "ref": "pspacct12345", "rank": "S"})
        self.assertEqual(self.free.shop._call(U1, "post", "/api/psp/account/order",
                                              {"ref": "pspacct12345", "price": 999999})[0], 400)   # 上限超え
        self.assertEqual(self.free.shop._call(U1, "post", "/api/psp/account/order",
                                              {"ref": "bad ref", "price": 300})[0], 400)

    def test_account_admin_free(self):
        """管理者タダ：初期アカウントも admin_free で 0円の支払い済み注文になる。"""
        r = self.free.shop._call(U1, "post", "/api/psp/account/order",
                                 {"ref": "pspacctfree1", "rank": "S", "price": 500, "admin_free": True})
        self.assertEqual((r[0], r[1]["amount"], r[1].get("admin_free")), (200, 0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"]), ("paid", 0))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["result"], {"product": "psp_acct", "ref": "pspacctfree1", "rank": "S"})


class JobProgressDM(unittest.TestCase):
    """代行ジョブの進み具合を、裏で見張って本人に DM する（変わったときだけ・結果の中身は出さない）。"""

    def test_watch_job_dms_on_change_and_finish(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        seq = [
            {"status": "running", "step": 1, "total": 3, "log": ["getting_auth_token"]},
            {"status": "running", "step": 1, "total": 3, "log": ["getting_auth_token"]},   # 同じ → DM しない
            {"status": "running", "step": 2, "total": 3, "log": ["uploading_save_file"]},
            {"status": "done", "step": 3, "total": 3, "result": {"transfer": "SECRET"}},
        ]
        it = iter(seq)
        fake = SimpleNamespace(free=SimpleNamespace(status=lambda u, j: next(it, seq[-1])),
                               dm=AsyncMock(return_value=True), _watching={"j1"}, _progress_tasks={})
        fake._progress_key = B.FreeBot._progress_key
        for name in ("_progress_text", "_watch_job"):
            setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
        with patch.object(B, "PROGRESS_POLL", 0):
            asyncio.run(fake._watch_job(111, "j1"))
        texts = [c.args[1] for c in fake.dm.await_args_list]
        self.assertEqual(len(texts), 3)                              # 進行中(step1)・進行中(step2)・完了 の3回
        self.assertIn("進行中", texts[0])
        self.assertIn("完了", texts[-1])
        self.assertTrue(all("SECRET" not in t for t in texts))       # 結果（引き継ぎコード等）は DM に出さない
        self.assertIsNotNone(fake.dm.await_args_list[-1].args[2])     # 完了 DM には受け取り導線（🔄 状況を見る）を付ける

    def test_resume_watches_attaches_to_running_jobs(self):
        """起動時：実行中のジョブ（started/starting でジョブと相手がある）だけ見張りを付け直す。"""
        import asyncio
        from types import SimpleNamespace

        from discord_free import bot as B
        rows = [
            {"state": "started", "job_id": "j1", "user": 10},
            {"state": "starting", "job_id": "j2", "user": 11},
            {"state": "done", "job_id": "j3", "user": 12},       # 終わっている → 付けない
            {"state": "started", "job_id": None, "user": 13},    # ジョブなし → 付けない
            {"state": "started", "job_id": "j5", "user": None},  # 相手不明 → 付けない
        ]
        watched = []
        fake = SimpleNamespace(free=SimpleNamespace(recent_orders=lambda u, n: rows),
                               watch_job=lambda uid, jid: watched.append((uid, jid)))
        fake.resume_watches = B.FreeBot.resume_watches.__get__(fake)
        asyncio.run(fake.resume_watches())
        self.assertEqual(watched, [(10, "j1"), (11, "j2")])

    def test_watch_job_is_idempotent(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B

        async def run():
            fake = SimpleNamespace(free=SimpleNamespace(status=lambda u, j: {"status": "done", "result": {"x": 1}}),
                                   dm=AsyncMock(return_value=True))
            fake._progress_key = B.FreeBot._progress_key
            for name in ("_progress_text", "_watch_job", "watch_job"):
                setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
            with patch.object(B, "PROGRESS_POLL", 0):
                fake.watch_job(1, "jA")
                fake.watch_job(1, "jA")          # 2回目は無視（同じジョブは1本だけ）
                self.assertEqual(len(fake._progress_tasks), 1)
                await asyncio.gather(*list(fake._progress_tasks.values()))
            fake.dm.assert_awaited()             # 完了を DM した
        asyncio.run(run())


class SubAdmin(unittest.TestCase):
    """🛡 サブ管理者：/subadmin で付ける・外す・一覧。チケットの対応はできるが、管理者権限は付けない。"""

    def setUp(self):
        from discord_free import support as S
        self.tmp = tempfile.TemporaryDirectory()
        self.st = S.Settings(os.path.join(self.tmp.name, "s.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def _guild(self, created):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import subadmin
        g = SimpleNamespace(name="TN SHOP", roles=[])

        async def create_role(**kw):
            role = SimpleNamespace(id=77, name=kw["name"], members=[], perms=kw.get("permissions"))
            g.roles.append(role)
            created.append(kw)
            return role
        g.create_role = AsyncMock(side_effect=create_role)
        g.get_role = lambda rid: next((r for r in g.roles if r.id == rid), None)
        g.get_channel = lambda cid: None
        self.assertEqual(subadmin.ROLE_NAME, "🛡 サブ管理者")
        return g

    def _member(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        m = SimpleNamespace(id=5, mention="<@5>", display_name="ひな", bot=False, roles=[])
        m.add_roles = AsyncMock(side_effect=lambda role, reason=None: m.roles.append(role))
        m.remove_roles = AsyncMock(side_effect=lambda role, reason=None: m.roles.remove(role))
        return m

    def _bot(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from discord_free import bot as B
        fake = SimpleNamespace(settings=self.st, tickets=SimpleNamespace(ids=lambda: []),
                               dm=AsyncMock(return_value=True), notify=AsyncMock(return_value=True))
        fake.subadmin_action = B.FreeBot.subadmin_action.__get__(fake)
        return fake

    def test_add_list_remove(self):
        import asyncio
        created = []
        g, m, fake = self._guild(created), self._member(), self._bot()

        async def run():
            r = await fake.subadmin_action(g, "add", m)
            self.assertIn("サブ管理者にしました", r)
            self.assertEqual(len(created), 1)                                  # ロールを作った
            self.assertFalse(created[0]["permissions"].administrator)          # 管理者権限は付けない
            self.assertTrue(created[0]["permissions"].manage_messages)
            self.assertEqual(int(self.st.get("subadmin_role")), 77)            # ID を覚える
            fake.dm.assert_awaited()                                           # 本人に知らせる
            self.assertIn("もうサブ管理者", await fake.subadmin_action(g, "add", m))   # 二重に付けない
            self.assertEqual(len(created), 1)                                  # ロールは作り直さない
            g.roles[0].members = [m]
            self.assertIn("ひな", await fake.subadmin_action(g, "list", None))
            self.assertIn("外しました", await fake.subadmin_action(g, "remove", m))
            self.assertEqual(m.roles, [])
            self.assertIn("サブ管理者ではありません", await fake.subadmin_action(g, "remove", m))
        asyncio.run(run())

    def test_refuses_bots_and_missing_member(self):
        import asyncio
        g, fake = self._guild([]), self._bot()
        bot_member = self._member()
        bot_member.bot = True
        self.assertIn("ボット", asyncio.run(fake.subadmin_action(g, "add", bot_member)))
        self.assertIn("相手", asyncio.run(fake.subadmin_action(g, "add", None)))
        self.assertIn("まだいません", asyncio.run(fake.subadmin_action(g, "list", None)))

    def test_forbidden_explains(self):
        import asyncio
        from unittest.mock import MagicMock

        import discord
        g, m, fake = self._guild([]), self._member(), self._bot()
        m.add_roles.side_effect = discord.Forbidden(MagicMock(status=403, reason="x"), "no")
        self.assertIn("ボットの権限が足りません", asyncio.run(fake.subadmin_action(g, "add", m)))

    def test_ticket_overwrites_include_role(self):
        from types import SimpleNamespace

        import discord

        from discord_free import support as S
        role = discord.Object(id=77)   # 本物の Role と同じく、辞書のキーにできるもの
        guild = SimpleNamespace(default_role="everyone", me="me", get_role=lambda rid: role if rid == 77 else None)
        ow = S.ticket_overwrites(guild, 5, {OWNER}, [77])
        self.assertTrue(ow[role].view_channel and ow[role].send_messages)      # サブ管理者もチケットに入れる
        self.assertNotIn(role, S.ticket_overwrites(guild, 5, {OWNER}))         # 付けなければ入らない（今までどおり）

    def test_open_tickets_gets_access(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock

        import discord

        from discord_free import subadmin
        ch = MagicMock(spec=discord.TextChannel)
        ch.set_permissions = AsyncMock()
        guild = SimpleNamespace(get_channel=lambda cid: ch if cid == 10 else None)
        n = asyncio.run(subadmin.open_tickets(guild, SimpleNamespace(id=77), [10, 11]))
        self.assertEqual(n, 1)
        ch.set_permissions.assert_awaited_once()

    def test_command_registered(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        from discord_free import support

        async def run():
            with patch.dict(os.environ, {"PAYPAY_DATA_DIR": ""}):
                bot = B.FreeBot(SimpleNamespace(), SimpleNamespace(guild_id=123, owners={OWNER}),
                                core.PanelStore(os.path.join(self.tmp.name, "p.json")),
                                support.TicketStore(os.path.join(self.tmp.name, "t.json")), self.st)
            with patch.object(bot.tree, "sync", AsyncMock()), patch.object(bot.tree, "copy_global_to"):
                await bot.setup_hook()
            self.assertIn("subadmin", {c.name for c in bot.tree.get_commands()})
        asyncio.run(run())


class Recruit(unittest.TestCase):
    """📣 管理者募集：内容は自由に設定・応募はオーナーへ・通知は @everyone（確認つき）。"""

    def setUp(self):
        from discord_free import support as S
        self.tmp = tempfile.TemporaryDirectory()
        self.st = S.Settings(os.path.join(self.tmp.name, "s.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def _ia(self, uid):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        bot = SimpleNamespace(settings=self.st, cfg=SimpleNamespace(owners={OWNER}), refresh_panels=AsyncMock(),
                              dm=AsyncMock(return_value=True), notify=AsyncMock())
        return SimpleNamespace(user=SimpleNamespace(id=uid, display_name="たろう"), client=bot, channel=SimpleNamespace(send=AsyncMock()),
                               response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), edit_message=AsyncMock()))

    def test_post_embed_and_apps(self):
        from discord_free import recruit as R
        self.assertIn("準備中", R.embed(self.st).description)
        R.save_post(self.st, {"need": "Discordに毎日いられる", "deposit": "1000円", "job": "チケット対応", "perk": "割引", "cond": "15歳以上"},
                    open_=True)
        e = R.embed(self.st)
        self.assertEqual([f.name for f in e.fields], [label for _, label in R.FIELDS])
        self.assertIn("1000円", e.fields[1].value)
        self.assertFalse(R.add_app(self.st, U1, "a", {"intro": "よろしく", "skill": "対応", "time": "夜", "note": ""}))
        self.assertTrue(R.add_app(self.st, U1, "a", {"intro": "更新", "skill": "x", "time": "夜", "note": ""}))   # 1人1件（上書き）
        self.assertEqual(len(R.apps(self.st)), 1)
        self.assertIn("更新", R.apps_text(self.st))
        R.set_open(self.st, False)
        self.assertIn("締め切", R.embed(self.st).description)
        self.assertTrue(R.announce_text().startswith("@everyone"))

    def test_panel_buttons_and_guards(self):
        import asyncio

        from discord_free import bot as B
        from discord_free import core as C
        from discord_free import recruit as R
        self.assertIn("recruit", C.PANEL_KINDS)
        v = R.RecruitPanel()
        self.assertEqual({c.custom_id for c in v.children},
                         {"recruit:apply", "recruit:edit", "recruit:announce", "recruit:list", "recruit:toggle"})
        self.assertTrue(hasattr(B, "recruit"))

        async def run():
            x = self._ia(U1)                                          # 管理者以外は編集・一覧・通知できない
            for btn in (v.edit, v.list_, v.announce, v.toggle):
                await btn.callback(x)
                self.assertEqual(x.response.send_message.await_args.args[0], R.DENIED)
            y = self._ia(U1)                                          # 締め切り中は応募できない
            await v.apply.callback(y)
            self.assertIn("締め切", y.response.send_message.await_args.args[0])
            R.save_post(self.st, {"need": "n"}, open_=True)
            z = self._ia(U1)
            await v.apply.callback(z)
            z.response.send_modal.assert_awaited_once()                # 募集中なら応募フォーム
            m = R.ApplyModal()
            m.intro._value, m.skill._value, m.when._value, m.note._value = "はじめまして", "チケット対応", "夜", ""
            w = self._ia(U2)
            await m.on_submit(w)
            self.assertIn(str(U2), R.apps(self.st))
            w.client.dm.assert_awaited()                               # オーナーに届く
            o = self._ia(OWNER)                                        # 通知は確認のあと @everyone を許可して送る
            conf = R.AnnounceConfirm(o.channel)
            await conf.go.callback(o)
            kw = o.channel.send.await_args.kwargs
            self.assertTrue(kw["allowed_mentions"].everyone)
        asyncio.run(run())
