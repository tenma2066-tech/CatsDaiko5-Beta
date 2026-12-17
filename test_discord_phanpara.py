"""🌀 ファンパレ代行（discord_free/phanpara.py・phanpara_engine.py・/api/phanpara/order）のテスト。

本物のゲームサーバーには接続しない：エンジン実行は phanpara_engine を差し替えて確かめる。
お店の注文まわりは /api/psp2/order のテストと同じく本物で通す。
"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app as A
import paypay_gateway as G
import pricing
import site_config
from discord_free import admin, core, phanpara

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class MenusAndPrices(unittest.TestCase):
    def test_phanpara_is_a_panel_kind(self):
        # PANEL_KINDS に無いと、置いたパネルが起動時の片付けで「使わなくなったパネル」として消される
        self.assertIn("phanpara", core.PANEL_KINDS)
        self.assertIn("admin_phanpara", core.ADMIN_KINDS)
        self.assertIn("admin_phanpara", admin.TITLES)
        self.assertIn("admin_phanpara", admin.VIEWS)

    def test_menus_are_the_five(self):
        self.assertEqual(set(phanpara.MENUS),
                         {"full", "tower", "story", "bosses", "initial"})
        self.assertEqual(set(phanpara.MENU_ORDER), set(phanpara.MENUS))
        self.assertEqual(len(phanpara.MENU_ORDER), 5)
        for m in phanpara.MENU_ORDER:   # 料金キー・ラベルが揃っている
            self.assertEqual(phanpara.price_key(m), "phanpara_" + m)
            self.assertIn(phanpara.price_key(m), pricing.PRICES)
            self.assertIn(phanpara.price_key(m), pricing.PRICE_LABELS)
            self.assertEqual(pricing.PRICES[phanpara.price_key(m)], 0)   # 統合時点では全て未設定（0円）

    def test_bosses_menu_says_stock_limited(self):
        self.assertIn("ストック", phanpara.MENUS["bosses"][2])
        self.assertIn("ストック", phanpara.panel_text())

    def test_check_order(self):
        self.assertEqual(phanpara.check_order("full", "AbCd1234EfGh56", "pw1234"), "")
        self.assertIn("メニュー", phanpara.check_order("xxx"))
        self.assertIn("データ連携ID", phanpara.check_order("full", "short", "pw1234"))
        self.assertIn("データ連携ID", phanpara.check_order("full", "abcd123!", "pw1234"))
        self.assertIn("パスワード", phanpara.check_order("full", "AbCd1234EfGh56", ""))
        self.assertIn("パスワード", phanpara.check_order("tower", "AbCd1234EfGh56", "ab"))
        # 石垢在庫販売は連携情報が要らない（在庫から渡す。2026-12-14に受注生産から変更）
        self.assertEqual(phanpara.check_order("initial"), "")

    def test_amount_unset_is_zero_and_set_price_is_used(self):
        amount, rows = pricing.compute_phanpara_amount("full")
        self.assertEqual(amount, 0)
        with patch.dict(pricing.PRICES, {"phanpara_full": 3000}):
            amount, rows = pricing.compute_phanpara_amount("full")
        self.assertEqual(amount, 3000)
        self.assertEqual(rows[0][2], 3000)
        self.assertEqual(pricing.compute_phanpara_amount("xxx"), (0, []))

    def test_price_group_has_phanpara(self):
        self.assertEqual(admin.price_group("phanpara_full"), "phanpara")
        self.assertIn("phanpara", admin.PRICE_GROUPS)
        self.assertIn("phanpara", admin.SHOP_JA)

    def test_panel_and_options(self):
        text = phanpara.panel_text()
        for m in phanpara.MENU_ORDER:
            self.assertIn(phanpara.MENUS[m][1], text)
            label, desc = phanpara.menu_option(m)
            self.assertIn("料金未設定", label)   # 0円の間は未設定と出す
            self.assertTrue(desc)
        with patch.dict(pricing.PRICES, {"phanpara_full": 3000}):
            self.assertIn("3,000円", phanpara.menu_option("full")[0])

    def test_done_text_shows_balance_and_spend(self):
        t = phanpara.done_text("full", {"balance": 71040, "start_balance": 2650,
                                        "currency_spent": 240,
                                        "return_transfer_id": "XYZ"})
        self.assertIn("71,040", t)
        self.assertIn("240", t)          # AP回復の廻珠消費を明記する
        self.assertIn("データ連携ID", t)

    def test_live_gate_default_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PHANPARA_LIVE", None)
            self.assertFalse(phanpara.live_on())
        with patch.dict(os.environ, {"PHANPARA_LIVE": "1"}):
            self.assertTrue(phanpara.live_on())


class CredStoreTest(unittest.TestCase):
    def test_memory_store_roundtrip_and_outcome(self):
        store = phanpara.CredStore(None)
        store.put("RF1", U1, "full", "AbCd1234EfGh56", "pw1234")
        c = store.get("RF1")
        self.assertEqual((c["uid"], c["menu"], c["paid"]), (U1, "full", False))
        store.mark_paid("RF1", "ORD1")
        self.assertTrue(store.get("RF1")["paid"])
        self.assertEqual(store.get("RF1")["order"], "ORD1")
        store.set_outcome("RF1", {"ok": True, "balance": 71040})
        self.assertEqual(store.get("RF1")["outcome"]["balance"], 71040)
        self.assertEqual(store.pending_paid(), [])

    def test_pending_paid_and_active_any(self):
        store = phanpara.CredStore(None)
        store.put("RF1", U1, "full", "AbCd1234EfGh56", "pw1234")
        self.assertFalse(store.active_any("AbCd1234EfGh56"))   # 未払いは対象外
        store.mark_paid("RF1", "ORD1")
        self.assertTrue(store.active_any("AbCd1234EfGh56"))    # 二重注文ガード
        self.assertFalse(store.active_any("OtherId1234567"))
        self.assertEqual([r for r, _c in store.pending_paid()], ["RF1"])
        store.set_outcome("RF1", {"ok": True})
        self.assertFalse(store.active_any("AbCd1234EfGh56"))   # 結果が出たら解放

    def test_progress_roundtrip(self):
        store = phanpara.CredStore(None)
        store.put("RF1", U1, "initial")
        self.assertIsNone(store.get_progress("RF1"))
        store.set_progress("RF1", {"registered": True, "currency_spent": 80})
        self.assertEqual(store.get_progress("RF1")["currency_spent"], 80)

    def test_purges(self):
        store = phanpara.CredStore(None)
        store.put("OLD", U1, "full", "AbCd1234EfGh56", "pw1234")
        store.put("DONE", U1, "full", "AbCd1234EfGh56", "pw1234")
        store.mark_paid("DONE", "ORD1")
        store.set_outcome("DONE", {"ok": True})
        now = time.time() + phanpara.DONE_KEEP + 10
        self.assertEqual(store.purge_unpaid(now), 1)
        self.assertEqual(store.purge_done(now), 1)
        self.assertIsNone(store.get("OLD"))
        self.assertIsNone(store.get("DONE"))

    def test_encrypted_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "discord_free_phanpara.json")
            store = phanpara.CredStore(path)
            store.put("RF1", U1, "full", "AbCd1234EfGh56", "pw1234")
            raw = Path(path).read_text()
            self.assertNotIn("AbCd1234EfGh56", raw)   # 平文で残さない
            self.assertNotIn("pw1234", raw)
            again = phanpara.CredStore(path)
            self.assertEqual(again.get("RF1")["transfer_id"], "AbCd1234EfGh56")
            self.assertEqual(oct(os.stat(os.path.join(tmp, "phanpara.key")).st_mode & 0o777), "0o600")


class ThroughAppPhanpara(unittest.TestCase):
    """お店の /api/phanpara/order を本物で通す（決済オン）。実行（ボット側）はここでは呼ばない。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(A, "PAYMENTS_ENABLED", True), patch.dict(A._jobs, {}, clear=True),
                  patch.dict(A._orders, {}, clear=True), patch.dict(A._hits, {}, clear=True),
                  patch.object(A, "_persist_orders"),
                  patch.object(site_config, "REVIEWS_ENABLED", False),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name})]
        for x in self.p:
            x.start()
        self.free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER})

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_order_rejected_while_price_unset(self):
        r = self.free.shop._call(U1, "post", "/api/phanpara/order", {"menu": "full", "ref": "phanparatest1"})
        self.assertEqual(r[0], 400, r[1])
        self.assertEqual(r[1].get("code"), "price_unset")      # 料金が未設定の間はタダで流れない
        self.assertEqual(A._orders, {})

    def test_order_and_delivery(self):
        ref = "phanparatest1"
        with patch.dict(pricing.PRICES, {"phanpara_full": 3000}):
            r = self.free.shop._call(U1, "post", "/api/phanpara/order", {"menu": "full", "ref": ref})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 3000)                 # 金額はサーバー側の計算（PRICES）
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["product"], {"type": "phanpara", "ref": ref, "menu": "full"})
        self.assertNotIn("password", repr(o))                  # 連携情報は注文台帳に入れない
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "phanpara", "ref": ref, "menu": "full"})

    def test_bad_requests(self):
        with patch.dict(pricing.PRICES, {"phanpara_full": 3000}):
            base = {"menu": "full", "ref": "phanparatest1"}
            self.assertEqual(self.free.shop._call(U1, "post", "/api/phanpara/order", {**base, "menu": "xxx"})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/phanpara/order", {**base, "menu": ""})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/phanpara/order", {**base, "ref": "bad ref!"})[0], 400)

    def test_admin_free_even_while_price_unset(self):
        """管理者タダ：料金が未設定でも、ボットからの admin_free は0円の支払い済み注文になる。"""
        ref = "phanparafree1"
        r = self.free.shop._call(U1, "post", "/api/phanpara/order", {"menu": "initial", "ref": ref, "admin_free": True})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual((r[1]["amount"], r[1].get("admin_free")), (0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"]), ("paid", 0))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["state"], o["result"]["product"]), ("done", "phanpara"))


class BotWiring(unittest.IsolatedAsyncioTestCase):
    """phanpara_announce の自動実行ゲートと、phanpara_run_job の結果の渡し方（エンジンは差し替え）。"""

    def _bot(self):
        from discord_free import bot as B
        settings = {}
        bot = SimpleNamespace(
            settings=SimpleNamespace(get=lambda k, d=None: settings.get(k, d), set=lambda k, v: settings.__setitem__(k, v)),
            _phanpara_announced=set(), _phanpara_tasks={}, _phanpara_resume_state={},
            dm=AsyncMock(return_value=True), notify=AsyncMock(),
            refresh_panels=AsyncMock(), _phanpara_stock_missing=set(),
            cfg=SimpleNamespace(owners={OWNER}), give_customer_role=AsyncMock(),
            optional_review_view=AsyncMock(return_value=None),
            phanpara_creds=phanpara.CredStore(None),
            phanpara_stock=phanpara.StockStore(None))   # 2026-12-14 石垢在庫販売の追加に伴う前提更新
        bot.phanpara_run_job = B.FreeBot.phanpara_run_job.__get__(bot)
        for name in ("_phanpara_start_task", "phanpara_resume_pending", "phanpara_resume_tick",
                     "phanpara_wait_rows", "phanpara_wait_text", "phanpara_manual_run",
                     "phanpara_manual_stop", "phanpara_tidy",
                     "_phanpara_stock_pause", "_phanpara_stock_running",
                     "phanpara_stock_tick", "phanpara_stock_deliver"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        bot.PHANPARA_RESUME_EVERY = B.FreeBot.PHANPARA_RESUME_EVERY
        bot.PHANPARA_RESUME_MAX_ATTEMPTS = B.FreeBot.PHANPARA_RESUME_MAX_ATTEMPTS
        return B, bot

    def setUp(self):
        from discord_free import bot as B
        self._note = patch.object(B.records, "note_item", lambda *a: None)   # 実績の台帳には書かない
        self._note.start()

    def tearDown(self):
        self._note.stop()

    async def test_announce_manual_when_not_live(self):
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot.phanpara_creds.put("RF1", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(phanpara, "live_on", return_value=False):
            await B.FreeBot.phanpara_announce(bot, "ORD1", {"ref": "RF1", "menu": "full"}, U1)
        bot.phanpara_run_job.assert_not_called()                    # LIVE でなければ自動実行しない（作業待ち）
        self.assertTrue(bot.phanpara_creds.get("RF1")["paid"])      # 入金済みの印は付く
        self.assertTrue(any("作業待ち" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_announce_autoruns_when_live_once(self):
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot._reply = AsyncMock()
        bot.phanpara_creds.put("RF2", U1, "initial")
        bot.phanpara_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(phanpara, "live_on", return_value=True):
            await B.FreeBot.phanpara_announce(bot, "ORD2", {"ref": "RF2", "menu": "initial"}, U1, SimpleNamespace())
            await asyncio.gather(*bot._phanpara_tasks.values())
            await B.FreeBot.phanpara_announce(bot, "ORD2", {"ref": "RF2", "menu": "initial"}, U1, SimpleNamespace())
        bot.phanpara_run_job.assert_awaited_once_with("ORD2", "RF2")   # 二重起動しない

    async def test_run_job_success_hands_over_return_id(self):
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot.phanpara_creds.put("RF3", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_creds.mark_paid("RF3", "ORD3")
        fake = AsyncMock(return_value={"ok": True, "balance": 71040, "start_balance": 2650,
                                       "currency_spent": 240,
                                       "return_transfer_id": "RetId123456789",
                                       "return_password": "retpw12345"})
        with patch.object(E, "run_order", fake):
            await B.FreeBot.phanpara_run_job(bot, "ORD3", "RF3")
        oc = bot.phanpara_creds.get("RF3")["outcome"]
        self.assertTrue(oc["ok"])
        self.assertEqual(oc["return_transfer_id"], "RetId123456789")
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("完了しました" in t and "71,040" in t for t in texts))
        self.assertTrue(any("RetId123456789" in t for t in texts))   # 返却用連携情報を本人へ

    async def test_run_job_pending_is_not_completed(self):
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot.phanpara_creds.put("RF4", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_creds.mark_paid("RF4", "ORD4")
        fake = AsyncMock(return_value={"ok": False, "pending": True, "error": "途中失敗"})
        with patch.object(E, "run_order", fake):
            await B.FreeBot.phanpara_run_job(bot, "ORD4", "RF4")
        self.assertIsNone(bot.phanpara_creds.get("RF4")["outcome"])   # 結果を確定しない（再開できる）

    async def test_run_job_pending_same_error_trips_circuit_breaker(self):
        # 同一理由の pending が3回続いたら自動再開を止める（理由はログにも残る）。
        # 理由が変われば数え直す。結果は確定させない（手動再実行で再開できる）。
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot.phanpara_creds.put("RF4B", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_creds.mark_paid("RF4B", "ORD4B")
        errors = ["壁A", "壁A", "壁B", "壁B", "壁B"]
        fake = AsyncMock(side_effect=[
            {"ok": False, "pending": True, "error": e} for e in errors])
        with patch.object(E, "run_order", fake), \
                self.assertLogs("discord_free", level="WARNING") as logs:
            for _ in errors:
                await B.FreeBot.phanpara_run_job(bot, "ORD4B", "RF4B")
        self.assertTrue(any("phanpara pending" in line and "壁A" in line
                            for line in logs.output))
        self.assertTrue(bot._phanpara_resume_state["RF4B"].get("paused"))
        self.assertIsNone(bot.phanpara_creds.get("RF4B")["outcome"])
        trips = [c for c in bot.notify.await_args_list
                 if "自動再開を止めました" in str(c.args[0])]
        self.assertEqual(len(trips), 1)   # 理由が変わった分は数え直している

    async def test_run_job_restriction_is_final_and_returns_account(self):
        from discord_free import phanpara_engine as E
        B, bot = self._bot()
        bot.phanpara_creds.put("RF5", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_creds.mark_paid("RF5", "ORD5")
        fake = AsyncMock(return_value={"ok": False, "code": "restriction", "pending": False,
                                       "error": "制限系の応答で即停止しました",
                                       "return_transfer_id": "RetId123456789",
                                       "return_password": "retpw12345"})
        with patch.object(E, "run_order", fake):
            await B.FreeBot.phanpara_run_job(bot, "ORD5", "RF5")
        oc = bot.phanpara_creds.get("RF5")["outcome"]
        self.assertFalse(oc["ok"])                                    # 自動再開しない（結果を確定）
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("RetId123456789" in t for t in texts))    # 預かり垢は返却できる形で渡す

    async def test_resume_skips_not_ready_and_paused(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_creds.put("RF6", U1, "initial")
        bot.phanpara_creds.mark_paid("RF6", "ORD6")
        bot.phanpara_creds.set_progress("RF6", {"registered": True, "not_ready": True})
        bot.phanpara_creds.put("RF7", U1, "full", "AbCd1234EfGh56", "pw1234")
        bot.phanpara_creds.mark_paid("RF7", "ORD7")
        bot._phanpara_resume_state["RF7"] = {"attempts": 0, "last": 0.0, "paused": True}
        bot.phanpara_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(phanpara, "live_on", return_value=True):
            started = await bot.phanpara_resume_pending(force=True)
        self.assertEqual(started, 0)   # 初期化確定待ち・管理者停止は自動再開しない

    async def test_manual_run_clears_not_ready(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_creds.put("RF8", U1, "initial")
        bot.phanpara_creds.mark_paid("RF8", "ORD8")
        bot.phanpara_creds.set_progress("RF8", {"registered": True, "not_ready": True})
        bot.phanpara_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(phanpara, "live_on", return_value=True), \
                patch.object(E, "active", return_value=False):
            text = await bot.phanpara_manual_run("RF8")
            await asyncio.gather(*bot._phanpara_tasks.values())
        self.assertIn("再実行を始めました", text)
        self.assertNotIn("not_ready", bot.phanpara_creds.get_progress("RF8"))


if __name__ == "__main__":
    unittest.main()
