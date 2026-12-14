"""🆕 ファンパレ石垢：在庫販売＋毎日生産（2026-12-14 オーナー指示）のテスト。

本物のゲームサーバーには接続しない：エンジン実行は phanpara_engine を差し替える。
料金はテスト内でのみ pricing.PRICES を差し替える（コードの料金は未設定のまま）。
"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pricing
from discord_free import admin, opsreg, phanpara

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333
TID, PW = "AbCd1234EfGh56", "stockpw123"


class StockStoreTest(unittest.TestCase):
    def test_reserve_ttl_double_sell_and_redeliver(self):
        st = phanpara.StockStore(None)
        iid = st.add(71040, TID, PW, now=1000.0)
        self.assertEqual(st.available(now=1000.0), [{"id": iid, "balance": 71040}])
        self.assertNotIn(TID, repr(st.available(now=1000.0)))   # 一覧に連携情報を出さない
        self.assertEqual(st.reserve(iid, "RF1", U1, now=1000.0)["balance"], 71040)
        self.assertIsNone(st.reserve(iid, "RF2", U2, now=1000.0))   # 二重予約しない
        # 予約TTL切れで在庫に戻り、切れたあとの入金でも prev 経由で渡せる
        self.assertEqual(len(st.available(now=1000.0 + phanpara.RESERVE_TTL + 1)), 1)
        item = st.sell("RF1", now=2000.0)
        self.assertEqual(item["transfer_id"], TID)
        self.assertIsNone(st.sell("RF1", now=2000.0))           # 二重販売しない
        self.assertEqual(st.sold_cred("RF1", now=2000.0)["password"], PW)   # 本人は受け取り直せる
        self.assertEqual(st.counts(now=2000.0), {"available": 0, "reserved": 0, "sold": 1})

    def test_same_user_rereserve_releases_previous(self):
        st = phanpara.StockStore(None)
        a = st.add(71040, TID, PW)
        b = st.add(70000, "ZyXw9876VuTs54", PW)
        st.reserve(a, "RF1", U1)
        st.reserve(b, "RF2", U1)   # 同じ人の前の予約は在庫に戻る
        self.assertEqual([i["id"] for i in st.available()], [a])

    def test_release_and_missing_credentials_not_stocked(self):
        st = phanpara.StockStore(None)
        self.assertIsNone(st.add(71040, "", PW))
        self.assertIsNone(st.add(71040, TID, ""))
        iid = st.add(71040, TID, PW)
        st.reserve(iid, "RF1", U1)
        st.release("RF1")          # 注文作成失敗時の予約解除
        self.assertEqual(len(st.available()), 1)

    def test_encrypted_pause_daily_and_corrupt_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "discord_free_phanpara_stock.json")
            st = phanpara.StockStore(path)
            st.add(71040, TID, PW)
            st.set_paused("制限系の応答が出たため")
            st.note_started("2026-12-14", 3)
            raw = Path(path).read_text()
            self.assertNotIn(TID, raw)
            self.assertNotIn(PW, raw)
            again = phanpara.StockStore(path)
            self.assertEqual(again.counts()["available"], 1)
            self.assertEqual(again.paused()["reason"], "制限系の応答が出たため")
            self.assertEqual(again.daily_started("2026-12-14"), 3)
            self.assertTrue(again.clear_paused())
            # 壊れたファイルは空で上書きしない
            Path(path).write_text("{broken")
            broken = phanpara.StockStore(path)
            self.assertTrue(broken.broken)
            self.assertIsNone(broken.add(71040, TID, PW))
            self.assertEqual(Path(path).read_text(), "{broken")
            self.assertTrue(Path(path + ".corrupt").exists())

    def test_plan_production_caps(self):
        cfg = {"daily_target": 20, "stock_target": 20, "concurrency": 4, "min_balance": 65000}
        plan = phanpara.plan_production
        self.assertEqual(plan(available=0, reserved=0, producing=0, running=0,
                              daily_started=0, cfg=cfg), 4)          # 同時数で頭打ち
        self.assertEqual(plan(available=18, reserved=0, producing=0, running=0,
                              daily_started=0, cfg=cfg), 2)          # 在庫目標まで
        self.assertEqual(plan(available=0, reserved=0, producing=0, running=0,
                              daily_started=19, cfg=cfg), 1)         # 今日の開始上限まで
        self.assertEqual(plan(available=20, reserved=0, producing=0, running=0,
                              daily_started=0, cfg=cfg), 0)          # 在庫が足りている
        self.assertEqual(plan(available=10, reserved=2, producing=3, running=3,
                              daily_started=5, cfg=cfg), 1)          # 予約・生産中も数える

    def test_stock_config_defaults_safe_off(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = phanpara.stock_config()
        self.assertEqual(cfg, {"daily_target": 0, "stock_target": 20,
                               "concurrency": 4, "min_balance": 65000})

    def test_panel_and_menu_say_stock_sale(self):
        text = phanpara.panel_text()
        self.assertIn("石垢", text)
        self.assertIn("在庫販売", text)
        self.assertIn("毎日補充", text)
        self.assertIn("売り切れ", text)
        self.assertIn("ストック", text)   # 強敵の注意は残す
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}):
            self.assertIn("500円", phanpara.menu_option("initial")[0])

    def test_admin_heading_and_ops(self):
        bot = SimpleNamespace(phanpara_creds=phanpara.CredStore(None),
                              phanpara_stock=phanpara.StockStore(None))
        bot.phanpara_stock.add(71040, TID, PW)
        text = admin.section_text("admin_phanpara", bot)
        self.assertIn("石垢在庫 1件", text)
        self.assertIn("今日の生産開始 0/0件", text)
        self.assertNotIn(TID, text)
        for name in ("phanpara_stock", "phanpara_stock_resume", "phanpara_stock_check"):
            self.assertIn(name, opsreg.REG)
        # 生産を始める操作は VPS 経由では二段構え（psp_bulk と同じ扱い）
        self.assertIn("phanpara_stock_resume", opsreg.VPS_AUTH_OPS)
        self.assertIn("phanpara_stock_check", opsreg.VPS_AUTH_OPS)


class BotStockTest(unittest.IsolatedAsyncioTestCase):
    def _bot(self):
        from discord_free import bot as B
        settings = {}
        bot = SimpleNamespace(
            settings=SimpleNamespace(get=lambda k, d=None: settings.get(k, d),
                                     set=lambda k, v: settings.__setitem__(k, v)),
            _phanpara_announced=set(), _phanpara_tasks={}, _phanpara_resume_state={},
            _phanpara_stock_missing=set(),
            dm=AsyncMock(return_value=True), notify=AsyncMock(return_value=True),
            cfg=SimpleNamespace(owners={OWNER}), give_customer_role=AsyncMock(),
            optional_review_view=AsyncMock(return_value=None),
            refresh_panels=AsyncMock(), _reply=AsyncMock(),
            is_blocked=lambda uid: False,
            phanpara_creds=phanpara.CredStore(None),
            phanpara_stock=phanpara.StockStore(None),
            free=SimpleNamespace(unlimited=lambda uid: False,
                                 pay_ready=lambda: True,
                                 kyash_ready=lambda: True, paypay_ready=lambda: False,
                                 remember=lambda uid: None,
                                 shop=SimpleNamespace(_call=lambda *a: (200, {"order": "ORD1", "amount": 500}, None))))
        for name in ("phanpara_stock_buy", "phanpara_stock_pick", "phanpara_stock_deliver",
                     "phanpara_stock_tick", "phanpara_stock_summary_text",
                     "phanpara_stock_resume", "phanpara_stock_check",
                     "_phanpara_stock_running", "_phanpara_stock_pause", "_phanpara_start_task",
                     "phanpara_announce", "phanpara_run_job", "phanpara_resume_pending",
                     "phanpara_wait_rows", "phanpara_wait_text",
                     "phanpara_manual_run", "phanpara_manual_stop"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        bot.PHANPARA_RESUME_EVERY = B.FreeBot.PHANPARA_RESUME_EVERY
        bot.PHANPARA_RESUME_MAX_ATTEMPTS = B.FreeBot.PHANPARA_RESUME_MAX_ATTEMPTS
        return B, bot

    def setUp(self):
        from discord_free import bot as B
        self._note = patch.object(B.records, "note_item", lambda *a: None)
        self._note.start()

    def tearDown(self):
        self._note.stop()

    def _interaction(self, uid=U1):
        return SimpleNamespace(
            user=SimpleNamespace(id=uid),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                                     is_done=lambda: True),
            followup=SimpleNamespace(send=AsyncMock()))

    async def test_buy_sold_out_and_price_unset(self):
        _B, bot = self._bot()
        ia = self._interaction()
        await bot.phanpara_stock_buy(ia)   # 料金未設定
        self.assertIn("販売開始前", ia.response.send_message.await_args.args[0])
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}):
            ia = self._interaction()
            await bot.phanpara_stock_buy(ia)   # 在庫0
        self.assertIn("売り切れ", ia.followup.send.await_args.args[0])
        self.assertIn("毎日補充", ia.followup.send.await_args.args[0])

    async def test_pick_reserve_then_paid_delivers_without_engine(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        iid = bot.phanpara_stock.add(71040, TID, PW)
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}), \
                patch.dict(os.environ, {"PHANPARA_STOCK_DAILY_TARGET": "0"}), \
                patch.object(E, "run_order", AsyncMock()) as run_order:
            await bot.phanpara_stock_pick(self._interaction(), iid)
            ref = next(iter(bot.phanpara_creds._d))
            self.assertEqual(bot.phanpara_creds.get(ref)["kind"], "stock_sale")
            self.assertEqual(bot.phanpara_stock.counts()["reserved"], 1)
            await bot.phanpara_announce("ORD1", {"ref": ref, "menu": "initial"}, U1)
            run_order.assert_not_called()   # 在庫販売はエンジンを回さない
            self.assertEqual(bot.phanpara_stock.counts()["sold"], 1)
            texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
            self.assertTrue(any(TID in t and PW in t for t in texts))   # 本人へ即納品
            # 再表示（受け取り直し）でも同じ連携情報が見える。二重販売はしない
            ia = self._interaction()
            await bot.phanpara_announce("ORD1", {"ref": ref, "menu": "initial"}, U1, ia)
            self.assertIn(TID, bot._reply.await_args.args[1])
            self.assertEqual(bot.phanpara_stock.counts()["sold"], 1)

    async def test_pick_order_failure_releases_reservation(self):
        _B, bot = self._bot()
        iid = bot.phanpara_stock.add(71040, TID, PW)
        bot.free.shop._call = lambda *a: (400, {"error": "料金が未設定です"}, None)
        await bot.phanpara_stock_pick(self._interaction(), iid)
        self.assertEqual(bot.phanpara_stock.counts()["available"], 1)   # 予約解除
        self.assertEqual(bot.phanpara_creds._d, {})

    async def test_deliver_missing_stock_notifies_admin_and_customer(self):
        _B, bot = self._bot()
        iid = bot.phanpara_stock.add(71040, TID, PW)
        bot.phanpara_stock.reserve(iid, "RF-OLD", U1, now=time.time() - phanpara.RESERVE_TTL - 10)
        bot.phanpara_stock.available()                    # TTL切れで解放（prev に残る）
        bot.phanpara_stock.reserve(iid, "RF-NEW", U2)
        bot.phanpara_stock.sell("RF-NEW")                 # 他の人に売れた
        bot.phanpara_creds.put("RF-OLD", U1, "initial", kind="stock_sale", stock_item=iid)
        with patch.dict(os.environ, {"PHANPARA_STOCK_DAILY_TARGET": "0"}):
            await bot.phanpara_stock_deliver("ORD9", {"ref": "RF-OLD", "menu": "initial"}, U1)
            await bot.phanpara_stock_deliver("ORD9", {"ref": "RF-OLD", "menu": "initial"}, U1)
        warns = [str(c.args[0]) for c in bot.notify.await_args_list]
        self.assertEqual(sum("渡せる在庫がありません" in w for w in warns), 1)   # 管理者通知は1回
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("確保できませんでした" in t for t in texts))
        rows = await bot.phanpara_wait_rows()   # 確保失敗も作業待ちで見える（エンジン再開はしない）
        self.assertEqual([r["kind"] for r in rows], ["stock_sale"])

    async def test_deliver_dm_failure_notifies_admin(self):
        _B, bot = self._bot()
        bot.dm = AsyncMock(return_value=False)
        iid = bot.phanpara_stock.add(71040, TID, PW)
        bot.phanpara_stock.reserve(iid, "RF1", U1)
        bot.phanpara_creds.put("RF1", U1, "initial", kind="stock_sale", stock_item=iid)
        with patch.dict(os.environ, {"PHANPARA_STOCK_DAILY_TARGET": "0"}):
            await bot.phanpara_stock_deliver("ORD1", {"ref": "RF1", "menu": "initial"}, U1)
        warns = [str(c.args[0]) for c in bot.notify.await_args_list]
        self.assertTrue(any("DMを送れませんでした" in w for w in warns))
        self.assertEqual(bot.phanpara_stock.sold_cred("RF1")["transfer_id"], TID)

    def _stock_env(self, **kw):
        env = {"PHANPARA_LIVE": "1", "PHANPARA_STOCK_DAILY_TARGET": "20",
               "PHANPARA_STOCK_TARGET": "20", "PHANPARA_STOCK_CONCURRENCY": "4"}
        env.update(kw)
        return patch.dict(os.environ, env)

    async def test_scheduler_gates_and_caps(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_run_job = AsyncMock()
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}), \
                patch.object(E, "available", return_value=True):
            with self._stock_env(PHANPARA_STOCK_DAILY_TARGET="0"):
                self.assertEqual(await bot.phanpara_stock_tick(), 0)   # 既定オフ
            with self._stock_env(PHANPARA_LIVE="0"):
                self.assertEqual(await bot.phanpara_stock_tick(), 0)   # LIVEオフ
            with self._stock_env(), patch.dict(pricing.PRICES, {"phanpara_initial": 0}):
                self.assertEqual(await bot.phanpara_stock_tick(), 0)   # 料金未設定
            with self._stock_env():
                self.assertEqual(await bot.phanpara_stock_tick(), 4)   # 同時数まで
                await asyncio.gather(*bot._phanpara_tasks.values())
                bot._phanpara_tasks.clear()   # 実物では run_job の finally で外れる
                self.assertEqual(bot.phanpara_stock.daily_started(), 4)
                self.assertEqual(len(bot.phanpara_creds.pending_stock()), 4)
                # 生産中が在庫目標に数えられ、同時数もいっぱい（タスクは終わったが
                # pending のまま＝生産中4件。running は0でも目標差16・同時4で4件追加）
                self.assertEqual(await bot.phanpara_stock_tick(), 4)
                await asyncio.gather(*bot._phanpara_tasks.values())

    async def test_scheduler_daily_cap_and_stock_target(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_run_job = AsyncMock()
        for _ in range(18):
            bot.phanpara_stock.add(71040, TID, PW)
        bot.phanpara_stock.note_started(phanpara.jst_date(), 19)
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}), \
                patch.object(E, "available", return_value=True), self._stock_env():
            # 在庫目標まで2件・今日の上限まで1件 → 1件だけ
            self.assertEqual(await bot.phanpara_stock_tick(), 1)
            await asyncio.gather(*bot._phanpara_tasks.values())
            self.assertEqual(await bot.phanpara_stock_tick(), 0)   # 今日は上限到達

    async def test_production_completion_stocks_and_rejects_low(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_creds.put("ST1", 0, "initial", kind="stock", stock_date=phanpara.jst_date())
        bot.phanpara_creds.mark_paid("ST1", "")
        ok = AsyncMock(return_value={"ok": True, "balance": 71040, "currency_spent": 240,
                                     "return_transfer_id": TID, "return_password": PW})
        with patch.dict(os.environ, {"PHANPARA_STOCK_DAILY_TARGET": "0"}), \
                patch.object(E, "run_order", ok):
            await bot.phanpara_run_job("", "ST1")
        self.assertEqual(bot.phanpara_stock.counts()["available"], 1)
        self.assertTrue(bot.phanpara_creds.get("ST1")["outcome"]["stock_item"])
        warns = [str(c.args[0]) for c in bot.notify.await_args_list]
        self.assertTrue(any("在庫に追加" in w for w in warns))
        self.assertFalse(any(TID in w or PW in w for w in warns))   # 通知に連携情報を出さない
        # 最低残高未満は在庫化しない
        bot.phanpara_creds.put("ST2", 0, "initial", kind="stock")
        bot.phanpara_creds.mark_paid("ST2", "")
        low = AsyncMock(return_value={"ok": True, "balance": 1000, "currency_spent": 0,
                                      "return_transfer_id": TID, "return_password": PW})
        with patch.object(E, "run_order", low):
            await bot.phanpara_run_job("", "ST2")
        self.assertEqual(bot.phanpara_stock.counts()["available"], 1)
        self.assertEqual(bot.phanpara_creds.get("ST2")["outcome"]["code"], "stock_reject")

    async def test_restriction_and_manual_stop_pause_production(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_run_job = AsyncMock()
        bot.phanpara_creds.put("ST1", 0, "initial", kind="stock")
        bot.phanpara_creds.mark_paid("ST1", "")
        fake = AsyncMock(return_value={"ok": False, "code": "restriction", "pending": False,
                                       "error": "制限系の応答で即停止しました",
                                       "return_transfer_id": TID, "return_password": PW})
        # run_job 本体で制限系を受ける（差し替えを戻す）
        from discord_free import bot as B
        bot.phanpara_run_job = B.FreeBot.phanpara_run_job.__get__(bot)
        with patch.object(E, "run_order", fake):
            await bot.phanpara_run_job("", "ST1")
        self.assertIsNotNone(bot.phanpara_stock.paused())
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}), \
                patch.object(E, "available", return_value=True), self._stock_env():
            self.assertEqual(await bot.phanpara_stock_tick(), 0)   # 自動再開しない
            bot.phanpara_run_job = AsyncMock()
            text = await bot.phanpara_stock_resume()               # 管理者再開で補充が始まる
            await asyncio.gather(*bot._phanpara_tasks.values())
        self.assertIn("一時停止を解きました", text)
        self.assertIsNone(bot.phanpara_stock.paused())
        # 手動停止でも一時停止する
        bot.phanpara_creds.put("ST9", 0, "initial", kind="stock")
        bot.phanpara_creds.mark_paid("ST9", "")
        with patch.object(E, "stop", return_value=False):
            await bot.phanpara_manual_stop("ST9")
        self.assertIsNotNone(bot.phanpara_stock.paused())

    async def test_resume_pending_stock_after_restart(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_run_job = AsyncMock()
        for i in range(3):
            bot.phanpara_creds.put(f"ST{i}", 0, "initial", kind="stock")
            bot.phanpara_creds.mark_paid(f"ST{i}", "")
        bot.phanpara_creds.put("RF1", U1, "full", TID, PW)   # お客さんの注文も混ざる
        bot.phanpara_creds.mark_paid("RF1", "ORD1")
        with patch.dict(pricing.PRICES, {"phanpara_initial": 500}), \
                patch.object(E, "available", return_value=True), \
                patch.dict(os.environ, {"PHANPARA_LIVE": "1", "PHANPARA_STOCK_CONCURRENCY": "2"}):
            started = await bot.phanpara_resume_pending(force=True)
            await asyncio.gather(*bot._phanpara_tasks.values())
        self.assertEqual(started, 3)   # 顧客1件＋生産は同時数2件まで
        rows = await bot.phanpara_wait_rows()
        self.assertEqual({r["kind"] for r in rows}, {"stock", "order"})   # 作業待ちで区別できる
        self.assertIn("石垢生産", await bot.phanpara_wait_text())

    async def test_legacy_initial_order_still_runs_engine(self):
        from discord_free import phanpara_engine as E
        _B, bot = self._bot()
        bot.phanpara_creds.put("RF-LEGACY", U1, "initial")   # 既存の支払い済み初期垢注文
        bot.phanpara_run_job = AsyncMock()
        bot.phanpara_stock_deliver = AsyncMock()
        with patch.object(E, "available", return_value=True), \
                patch.object(phanpara, "live_on", return_value=True):
            await bot.phanpara_announce("ORDL", {"ref": "RF-LEGACY", "menu": "initial"}, U1)
            await asyncio.gather(*bot._phanpara_tasks.values())
        bot.phanpara_run_job.assert_awaited_once_with("ORDL", "RF-LEGACY")
        bot.phanpara_stock_deliver.assert_not_called()


class PhanparaInstallTest(unittest.IsolatedAsyncioTestCase):
    async def test_install_creates_channel_next_to_boku(self):
        from discord_free import bot as B
        from discord_free import support as S
        with tempfile.TemporaryDirectory() as tmp:
            settings = S.Settings(os.path.join(tmp, "s.json"))
            settings.set("lock_public", True)
            cat = SimpleNamespace(name="🛒 代行")
            main_boku_ch = SimpleNamespace(id=10, category=cat, guild=object())
            boku_ch = SimpleNamespace(id=11, name="👹｜ボク殺3代行", category=cat)
            ch = SimpleNamespace(id=77, move=AsyncMock())
            guild = SimpleNamespace(id=999, get_channel=lambda i: None, text_channels=[boku_ch],
                                    create_text_channel=AsyncMock(return_value=ch))
            boku_ch.guild = guild
            bot = SimpleNamespace(
                settings=settings, cfg=SimpleNamespace(owners={1}),
                panels=SimpleNamespace(entries=lambda: []),
                _place=AsyncMock(return_value="placed"), refresh_panels=AsyncMock(),
                _panel_channel=lambda k: main_boku_ch if k == "boku" else None,
                _norm_name=B.FreeBot._norm_name)
            with patch.object(S, "lock_channel", AsyncMock(return_value=True)) as lock, \
                    patch.object(S, "keep_list", AsyncMock(return_value=[])):
                out = await B.FreeBot.phanpara_install(bot, guild)
            self.assertIn("<#77>", out)
            self.assertIs(guild.create_text_channel.await_args.kwargs["category"], cat)
            self.assertIs(ch.move.await_args.kwargs["after"], boku_ch)
            lock.assert_awaited_once()
            bot._place.assert_awaited_with(ch, "phanpara")
            bot.refresh_panels.assert_awaited_with({"guide"})
            self.assertEqual(settings.get("phanpara_channel_999"), 77)
            self.assertIn("phanpara_install", opsreg.REG)


if __name__ == "__main__":
    unittest.main()
