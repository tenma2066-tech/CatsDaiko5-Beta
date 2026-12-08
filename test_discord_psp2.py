"""🎌 プロスピA新エンジン版（discord_free/psp2.py・psp2_engine.py・/api/psp2/order）のテスト。

本物のゲームサーバーには接続しない：エンジン実行は psp2_engine を差し替えて確かめる。
お店の注文まわりは /api/psp/order・/api/boku/order のテストと同じく本物で通す。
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
from discord_free import core, psp2

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class MenusAndPrices(unittest.TestCase):
    def test_psp2_is_a_panel_kind(self):
        # PANEL_KINDS に無いと、置いたパネルが起動時の片付けで「使わなくなったパネル」として消される
        self.assertIn("psp2", core.PANEL_KINDS)

    def test_menus_are_the_three(self):
        self.assertEqual(set(psp2.MENUS), {"vroad", "account", "stone"})
        self.assertEqual(set(psp2.MENU_ORDER), set(psp2.MENUS))
        self.assertEqual(len(psp2.MENU_ORDER), 3)
        for m in psp2.MENU_ORDER:   # 料金キー・ラベルが揃っている
            self.assertEqual(psp2.price_key(m), "psp2_" + m)
            self.assertIn(psp2.price_key(m), pricing.PRICES)
            self.assertIn(psp2.price_key(m), pricing.PRICE_LABELS)
            self.assertEqual(pricing.PRICES[psp2.price_key(m)], 0)   # 統合時点では全て未設定（0円）

    def test_check_order(self):
        self.assertEqual(psp2.check_order("vroad", "abcd1234", "pw1234"), "")
        self.assertIn("メニュー", psp2.check_order("xxx"))
        self.assertIn("引き継ぎコード", psp2.check_order("vroad", "short", "pw1234"))
        self.assertIn("引き継ぎコード", psp2.check_order("vroad", "abcd123!", "pw1234"))
        self.assertIn("パスワード", psp2.check_order("vroad", "abcd1234", ""))
        self.assertIn("パスワード", psp2.check_order("vroad", "abcd1234", "ab"))
        # 作成系は引き継ぎ情報が要らない
        self.assertEqual(psp2.check_order("account"), "")
        self.assertEqual(psp2.check_order("stone"), "")

    def test_amount_unset_is_zero_and_set_price_is_used(self):
        for m in psp2.MENU_ORDER:
            amount, rows = pricing.compute_psp2_amount(m)
            self.assertEqual(amount, 0)
            self.assertEqual(rows[0][2], 0)
        self.assertEqual(pricing.compute_psp2_amount("xxx"), (0, []))
        with patch.dict(pricing.PRICES, {"psp2_vroad": 800}):
            amount, rows = pricing.compute_psp2_amount("vroad")
            self.assertEqual(amount, 800)
            self.assertEqual(rows, [("プロスピ（新）：Vロード周回", 1, 800)])

    def test_price_group_has_psp2(self):
        from discord_free import admin
        self.assertEqual(admin.price_group("psp2_vroad"), "psp2")
        self.assertIn("psp2", admin.PRICE_GROUPS)

    def test_panel_and_options(self):
        text = psp2.panel_text()
        for m in psp2.MENU_ORDER:
            self.assertIn(psp2.MENUS[m][1], text)
            label, desc = psp2.menu_option(m)
            self.assertIn("料金未設定", label)          # 未設定の間は値段を出さない
            self.assertEqual(desc, psp2.MENUS[m][2])
        with patch.dict(pricing.PRICES, {"psp2_stone": 1500}):
            self.assertIn("1,500円", psp2.menu_option("stone")[0])

    def test_stone_menu_says_target_range(self):
        self.assertIn("1000", psp2.MENUS["stone"][2])          # 説明に目標の指定範囲（1000〜5000）が出る
        self.assertIn("5000", psp2.MENUS["stone"][2])
        self.assertIn("1000", psp2.panel_text())
        self.assertIn("5000", psp2.panel_text())

    def test_check_order_stone_target(self):
        self.assertEqual(psp2.check_order("stone"), "")                       # 未指定はOK（既定5000）
        self.assertEqual(psp2.check_order("stone", target_energy=1000), "")   # 下限
        self.assertEqual(psp2.check_order("stone", target_energy=3000), "")
        self.assertEqual(psp2.check_order("stone", target_energy=5000), "")   # 上限
        self.assertIn("目標エナジー", psp2.check_order("stone", target_energy=999))
        self.assertIn("目標エナジー", psp2.check_order("stone", target_energy=5001))

    def test_parse_stone_target(self):
        self.assertEqual(psp2.parse_stone_target(""), (5000, ""))             # 空欄は既定5000
        self.assertEqual(psp2.parse_stone_target(" 3000 "), (3000, ""))
        self.assertEqual(psp2.parse_stone_target("1000"), (1000, ""))
        self.assertEqual(psp2.parse_stone_target("5000"), (5000, ""))
        for bad in ("999", "5001", "abc", "30a0", "-100", "3.5", "３０００"):
            v, err = psp2.parse_stone_target(bad)
            self.assertIsNone(v, bad)
            self.assertIn("目標エナジー", err)

    def test_progress_text_stone_shows_energy(self):
        p = {"matches": 10, "wins": 5, "losses": 4, "draws": 1, "gift_energy": 30,
             "energy": 1234, "target": 5000}
        self.assertIn("1234/5000", psp2.progress_text("stone", p))
        self.assertNotIn("1234/5000", psp2.progress_text("vroad", p))   # 周回には出さない

    def test_stone_texts_use_specified_target(self):
        p = {"matches": 10, "wins": 5, "losses": 4, "draws": 1, "gift_energy": 30,
             "energy": 1234, "target": 3000}
        self.assertIn("1234/3000", psp2.progress_text("stone", p))     # 進捗は指定した目標で出す
        g = psp2.growing_text({"energy": 1200, "target": 3000})
        self.assertIn("3000", g)                                       # 育成中DMも指定した目標
        self.assertIn("1200", g)
        self.assertIn("5000", psp2.growing_text({"energy": 1200}))     # 目標が無ければ既定5000

    def test_live_gate_default_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROSPI2_LIVE", None)
            self.assertFalse(psp2.live_on())
        with patch.dict(os.environ, {"PROSPI2_LIVE": "1"}):
            self.assertTrue(psp2.live_on())


class CredStoreTest(unittest.TestCase):
    def test_memory_store_roundtrip_and_outcome(self):
        st = psp2.CredStore(None)
        st.put("ref1", U1, "vroad", "abcd1234", "pw1234")
        c = st.get("ref1")
        self.assertEqual((c["menu"], c["trans_cd"], c["paid"]), ("vroad", "abcd1234", False))
        self.assertEqual(st.count(), 0)
        st.mark_paid("ref1", "ORD1")
        self.assertEqual(st.count(), 1)
        self.assertEqual(st.get("ref1")["order"], "ORD1")
        st.set_outcome("ref1", {"ok": True, "trans_cd": "wxyz9876", "trans_password": "pw9999"})
        self.assertEqual(st.get("ref1")["outcome"]["trans_cd"], "wxyz9876")
        st.forget("ref1")
        self.assertIsNone(st.get("ref1"))

    def test_target_energy_saved_and_resolved(self):
        st = psp2.CredStore(None)
        st.put("t1", U1, "stone", target_energy=3000)
        self.assertEqual(st.get("t1")["target_energy"], 3000)          # 注文時の目標がレコードに残る
        self.assertEqual(psp2.target_energy_of(st.get("t1")), 3000)
        st.put("t2", U1, "stone")                                      # 未指定 → 既定5000
        self.assertEqual(psp2.target_energy_of(st.get("t2")), 5000)
        self.assertEqual(psp2.target_energy_of({"menu": "stone"}), 5000)        # 旧レコード（キーなし）
        self.assertEqual(psp2.target_energy_of({"target_energy": 99999}), 5000)  # 範囲外は既定に丸める
        self.assertEqual(psp2.target_energy_of(None), 5000)

    def test_progress_and_resumable_stone(self):
        st = psp2.CredStore(None)
        st.put("grow", U1, "stone")
        st.mark_paid("grow", "ORDG")
        st.set_progress("grow", {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                                 "trans_cd": "abcd1234", "trans_password": "pw123456", "energy": 1200})
        p = st.get_progress("grow")
        self.assertEqual(p["energy"], 1200)
        self.assertEqual(p["login_id"], "L9")
        # 再開対象：支払い済み・結果なしの石垢だけ
        st.put("done", U1, "stone")
        st.mark_paid("done", "ORDD")
        st.set_outcome("done", {"ok": True})
        st.put("unpaid", U1, "stone")
        st.put("vroad", U1, "vroad", "abcd1234", "pw1234")
        st.mark_paid("vroad", "ORDV")
        refs = [ref for ref, _c in st.resumable_stone()]
        self.assertEqual(refs, ["grow"])
        self.assertIsNone(st.get_progress("done"))             # 経過が無いものは None

    def test_purges(self):
        st = psp2.CredStore(None)
        st.put("old", U1, "account")
        st._d["old"]["at"] = time.time() - psp2.UNPAID_KEEP - 1
        self.assertEqual(st.purge_unpaid(), 1)
        st.put("done", U1, "stone")
        st.set_outcome("done", {"ok": True})
        st._d["done"]["outcome_at"] = time.time() - psp2.DONE_KEEP - 1
        self.assertEqual(st.purge_done(), 1)

    def test_encrypted_roundtrip(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography が無い環境では暗号化の往復を飛ばす")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "psp2.json")
            st = psp2.CredStore(path)
            st.put("ref2", U1, "stone")
            st.set_outcome("ref2", {"ok": True, "trans_cd": "zzzz1111", "trans_password": "secretpw"})
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            self.assertNotIn("secretpw", raw)          # 平文では残らない
            self.assertEqual(psp2.CredStore(path).get("ref2")["outcome"]["trans_password"], "secretpw")
            self.assertEqual(os.stat(os.path.join(d, "psp2.key")).st_mode & 0o777, 0o600)


class ThroughAppPsp2(unittest.TestCase):
    """お店の /api/psp2/order を本物で通す（決済オン）。実行（ボット側）はここでは呼ばない。"""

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
        r = self.free.shop._call(U1, "post", "/api/psp2/order", {"menu": "vroad", "ref": "psp2test123"})
        self.assertEqual(r[0], 400, r[1])
        self.assertEqual(r[1].get("code"), "price_unset")      # 料金が未設定の間はタダで流れない
        self.assertEqual(A._orders, {})

    def test_order_and_delivery(self):
        ref = "psp2test123"
        with patch.dict(pricing.PRICES, {"psp2_vroad": 800}):
            r = self.free.shop._call(U1, "post", "/api/psp2/order", {"menu": "vroad", "ref": ref})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 800)                  # 金額はサーバー側の計算（PRICES）
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["product"], {"type": "psp2", "ref": ref, "menu": "vroad"})
        self.assertNotIn("password", repr(o))                  # 引き継ぎ情報は注文台帳に入れない
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "psp2", "ref": ref, "menu": "vroad"})

    def test_bad_requests(self):
        with patch.dict(pricing.PRICES, {"psp2_vroad": 800}):
            base = {"menu": "vroad", "ref": "psp2test123"}
            self.assertEqual(self.free.shop._call(U1, "post", "/api/psp2/order", {**base, "menu": "xxx"})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/psp2/order", {**base, "menu": ""})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/psp2/order", {**base, "ref": "bad ref!"})[0], 400)

    def test_admin_free_even_while_price_unset(self):
        """管理者タダ：料金が未設定でも、ボットからの admin_free は0円の支払い済み注文になる（psp と同じ）。"""
        ref = "psp2free123"
        r = self.free.shop._call(U1, "post", "/api/psp2/order", {"menu": "account", "ref": ref, "admin_free": True})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual((r[1]["amount"], r[1].get("admin_free")), (0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"]), ("paid", 0))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["state"], o["result"]["product"]), ("done", "psp2"))


class BotWiring(unittest.IsolatedAsyncioTestCase):
    """psp2_announce の自動実行ゲートと、psp2_run_job の結果の渡し方（エンジンは差し替え）。"""

    def _bot(self):
        from discord_free import bot as B
        settings = {}
        bot = SimpleNamespace(
            settings=SimpleNamespace(get=lambda k, d=None: settings.get(k, d), set=lambda k, v: settings.__setitem__(k, v)),
            _psp2_announced=set(), _psp2_tasks={}, dm=AsyncMock(return_value=True), notify=AsyncMock(),
            cfg=SimpleNamespace(owners={OWNER}), give_customer_role=AsyncMock(),
            optional_review_view=AsyncMock(return_value=None),
            psp2_creds=psp2.CredStore(None))
        bot.psp2_run_job = B.FreeBot.psp2_run_job.__get__(bot)
        return B, bot

    def setUp(self):
        from discord_free import bot as B
        self._note = patch.object(B.records, "note_item", lambda *a: None)   # 実績の台帳には書かない
        self._note.start()

    def tearDown(self):
        self._note.stop()

    async def test_announce_manual_when_not_live(self):
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF1", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=False):
            await B.FreeBot.psp2_announce(bot, "ORD1", {"ref": "RF1", "menu": "vroad"}, U1)
        bot.psp2_run_job.assert_not_called()                       # LIVE でなければ自動実行しない（作業待ち）
        self.assertTrue(bot.psp2_creds.get("RF1")["paid"])         # 入金済みの印は付く
        self.assertTrue(any("作業待ち" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_announce_autoruns_when_live(self):
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF2", U1, "account")
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            await B.FreeBot.psp2_announce(bot, "ORD2", {"ref": "RF2", "menu": "account"}, U1)
            await asyncio.gather(*bot._psp2_tasks.values())        # ジョブが走り切るまで待つ（エンジンは未接続なので失敗で終わる）
        self.assertIn("ORD2", bot._psp2_announced)

    async def test_announce_with_interaction_starts_job(self):
        """本人がその場で受け取る経路（send_product・interaction 付き）でも、受付だけで終わらずジョブが始まること。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot._reply = AsyncMock()
        bot.psp2_creds.put("RF5", U1, "account")
        bot.psp2_run_job = AsyncMock()
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            await B.FreeBot.psp2_announce(bot, "ORD5", {"ref": "RF5", "menu": "account"}, U1, SimpleNamespace())
            await asyncio.gather(*bot._psp2_tasks.values())
            await B.FreeBot.psp2_announce(bot, "ORD5", {"ref": "RF5", "menu": "account"}, U1, SimpleNamespace())   # 2回目（受け取り直し）
        bot._reply.assert_awaited()                                    # その場の状態表示は維持される
        bot.psp2_run_job.assert_awaited_once_with("ORD5", "RF5")       # ジョブは1回だけ始まる（二重起動しない）
        self.assertIn("ORD5", bot._psp2_announced)
        self.assertTrue(bot.psp2_creds.get("RF5")["paid"])             # 入金済みの印も付く

    async def test_run_job_progress_dms_throttled(self):
        """進捗イベントは、前回から120秒以上空いた時だけ進捗DMになる（開始・完了のDMは必ず来る）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF6", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RF6", "ORD6")
        clock = [1000.0]

        async def fake_vroad(ref, cd, pw, on_event=None):
            await on_event("started", {"kind": "vroad"})
            p = {"matches": 5, "wins": 3, "losses": 1, "draws": 1, "gift_energy": 10}
            await on_event("progress", p)          # 送る
            await on_event("progress", p)          # 120秒空いていない → 間引く
            clock[0] += 121
            await on_event("progress", p)          # 120秒空いた → 送る
            return {"ok": True, "stats": {"matches": 38, "wins": 30, "gift_energy": 40}}

        with patch.object(E, "run_vroad", fake_vroad), patch("time.monotonic", lambda: clock[0]):
            await B.FreeBot.psp2_run_job(bot, "ORD6", "RF6")
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("開始しました" in t for t in texts))
        self.assertEqual(sum("代行中です" in t for t in texts), 2)     # 進捗DMは間引かれて2回だけ
        self.assertTrue(any("完了しました" in t for t in texts))

    async def test_run_job_vroad_success(self):
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF3", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RF3", "ORD3")
        fake = AsyncMock(return_value={"ok": True, "stats": {"matches": 38, "wins": 30, "gift_energy": 40}})
        with patch.object(E, "run_vroad", fake):
            await B.FreeBot.psp2_run_job(bot, "ORD3", "RF3")
        oc = bot.psp2_creds.get("RF3")["outcome"]
        self.assertTrue(oc["ok"])
        self.assertEqual(oc["stats"]["matches"], 38)
        self.assertTrue(any("完了しました" in str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1))

    async def test_run_job_account_hands_over_codes(self):
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF4", U1, "account")
        fake = AsyncMock(return_value={"ok": True, "trans_cd": "wxyz9876", "trans_password": "pw9999", "energy": None})
        with patch.object(E, "create_account", fake):
            await B.FreeBot.psp2_run_job(bot, "ORD4", "RF4")
        self.assertTrue(any("wxyz9876" in str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1))

    async def test_run_job_stone_pending_is_not_completed(self):
        """石垢はエナジー5000未達では完了にならない（結果を入れず、育成中DMだけ）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF7", U1, "stone")
        bot.psp2_creds.mark_paid("RF7", "ORD7")
        fake = AsyncMock(return_value={"ok": False, "pending": True, "energy": 1200,
                                       "error": "エナジー5000にはまだ届きませんでした（現在 1200）。"})
        with patch.object(E, "create_stone", fake):
            await B.FreeBot.psp2_run_job(bot, "ORD7", "RF7")
        self.assertIsNone(bot.psp2_creds.get("RF7")["outcome"])   # 結果（お渡し）にはなっていない
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("育成中" in t and "1200" in t for t in texts))
        self.assertFalse(any("wxyz" in t or "引き継ぎコード" in t for t in texts))   # 引き継ぎ情報は渡さない

    async def test_run_job_stone_completes_at_target(self):
        """石垢は目標到達で初めて完了し、最終エナジーつきで引き継ぎ情報を渡す。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF8", U1, "stone")
        bot.psp2_creds.mark_paid("RF8", "ORD8")
        fake = AsyncMock(return_value={"ok": True, "trans_cd": "wxyz9876", "trans_password": "pw9999",
                                       "energy": 5123, "stats": {"matches": 900, "wins": 500}})
        with patch.object(E, "create_stone", fake):
            await B.FreeBot.psp2_run_job(bot, "ORD8", "RF8")
        oc = bot.psp2_creds.get("RF8")["outcome"]
        self.assertTrue(oc["ok"])
        self.assertEqual(oc["energy"], 5123)
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("wxyz9876" in t and "5123" in t for t in texts))
        # 保存済みの経過（saved）があれば、それを渡して続きから育てる形で呼ばれる
        _args, kwargs = fake.await_args
        self.assertIn("saved", kwargs)
        self.assertIn("on_progress_save", kwargs)

    async def test_run_job_stone_uses_saved_target(self):
        """石垢の目標は預かりレコードの保存値が create_stone に渡り、育成中DMもその目標で出る（再開時も同じ経路）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RF9", U1, "stone", target_energy=3000)
        bot.psp2_creds.mark_paid("RF9", "ORD9")
        fake = AsyncMock(return_value={"ok": False, "pending": True, "energy": 1200, "target": 3000,
                                       "error": "エナジー3000にはまだ届きませんでした（現在 1200）。"})
        with patch.object(E, "create_stone", fake):
            await B.FreeBot.psp2_run_job(bot, "ORD9", "RF9")
        _args, kwargs = fake.await_args
        self.assertEqual(kwargs["target_energy"], 3000)                # 保存済みの目標で farm を呼ぶ
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("育成中" in t and "3000" in t for t in texts))
        self.assertIsNone(bot.psp2_creds.get("RF9")["outcome"])        # 未達なので結果にはならない

    async def test_buy_stone_opens_target_modal(self):
        """石垢を選んだら、目標エナジーの入力モーダルが出る。"""
        from discord_free import bot as B
        bot = SimpleNamespace(is_blocked=lambda uid: False)
        bot.psp2_buy = B.FreeBot.psp2_buy.__get__(bot)
        ia = SimpleNamespace(user=SimpleNamespace(id=U1),
                             response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()))
        await bot.psp2_buy(ia, "stone")
        modal = ia.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, B.Psp2StoneModal)

    async def test_stone_modal_rejects_bad_target(self):
        """モーダルで範囲外・数字でない目標を入れたら、理由を返して注文は作らない。空欄は既定5000で確認画面へ。"""
        from discord_free import bot as B
        fake_bot = SimpleNamespace(psp2_create=AsyncMock())
        for bad in ("999", "5001", "abc"):
            modal = B.Psp2StoneModal(fake_bot)
            modal.target._value = bad
            ia = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
            await modal.on_submit(ia)
            msg = str(ia.response.send_message.await_args.args[0])
            self.assertIn("目標エナジー", msg, bad)
        fake_bot.psp2_create.assert_not_called()                       # 注文は作られていない
        modal = B.Psp2StoneModal(fake_bot)
        modal.target._value = ""                                       # 空欄 → 既定5000で確認画面（エラーにしない）
        ia = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
        await modal.on_submit(ia)
        msg = str(ia.response.send_message.await_args.args[0])
        self.assertIn("5,000", msg)
        fake_bot.psp2_create.assert_not_called()                       # 確認画面の「次へ」で初めて作る

    async def test_tidy_resumes_unfinished_stone_only(self):
        """起動時：支払い済み・結果なしの石垢だけを拾って再開する。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_run_job = AsyncMock()
        st = bot.psp2_creds
        st.put("RS1", U1, "stone")
        st.mark_paid("RS1", "ORDS1")
        st.set_progress("RS1", {"login_id": "L9", "energy": 1200})     # 育成途中
        st.put("RS2", U1, "stone")
        st.mark_paid("RS2", "ORDS2")
        st.set_outcome("RS2", {"ok": True})                            # 完了済み → 拾わない
        st.put("RS3", U1, "stone")                                     # 未払い → 拾わない
        st.put("RS4", U1, "vroad", "abcd1234", "pw1234")
        st.mark_paid("RS4", "ORDS4")                                   # 石垢以外 → 拾わない
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            await B.FreeBot.psp2_tidy(bot)
            await asyncio.gather(*bot._psp2_tasks.values())
        bot.psp2_run_job.assert_awaited_once_with("ORDS1", "RS1")


if __name__ == "__main__":
    unittest.main()
