"""👹 ボク殺3代行（discord_free/boku.py・boku_engine.py・/api/boku/order）のテスト。

本物のバックアップサーバーには接続しない：エンジンの API クライアントはインメモリの偽物
（BackupApiDryRun）に差し替える。お店の注文まわりは /api/psp/order のテストと同じく本物で通す。
"""
import glob
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import app as A
import paypay_gateway as G
import pricing
import site_config
from discord_free import boku, core, records

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


class MenusAndPrices(unittest.TestCase):
    def test_menus_are_the_twelve_engine_menus(self):
        from discord_free import boku_engine
        self.assertEqual(set(boku.MENUS), set(boku_engine.MENU))
        self.assertEqual(len(boku.MENU_ORDER), 12)
        self.assertEqual(set(boku.MENU_ORDER), set(boku.MENUS))
        for m in boku.MENU_ORDER:   # 料金キー・ラベルが揃っている
            self.assertEqual(boku.price_key(m), "boku_" + m)
            self.assertIn(boku.price_key(m), pricing.PRICES)
            self.assertIn(boku.price_key(m), pricing.PRICE_LABELS)

    def test_check_order(self):
        self.assertEqual(boku.check_order(["coin"], "existing", "123456789", "abcd1234"), "")
        self.assertEqual(boku.check_order(["coin"], "new"), "" if boku.NEW_OPEN else boku.NEW_CLOSED_MSG)   # 2026-12-08 新規は調整中
        self.assertIn("メニュー", boku.check_order([], "new"))
        self.assertIn("メニュー", boku.check_order(["xxx"], "new"))
        self.assertIn("種類", boku.check_order(["coin"], "xxx"))
        self.assertIn("9桁", boku.check_order(["coin"], "existing", "12345", "abcd1234"))
        self.assertIn("8文字", boku.check_order(["coin"], "existing", "123456789", "short"))
        self.assertIn("ボク殺3", records.LABELS["boku"])

    def test_amount_unset_is_zero_and_set_prices_add_up(self):
        amt, rows = pricing.compute_boku_amount(["all_servants", "coin"])
        self.assertEqual(amt, 0)   # 未設定（0円）の間は合計0円＝注文不可の合図
        self.assertEqual([r[2] for r in rows], [0, 0])
        with patch.dict(pricing.PRICES, {"boku_all_servants": 500, "boku_coin": 300}):
            amt, rows = pricing.compute_boku_amount(["coin", "all_servants", "coin", "xxx"])
            self.assertEqual(amt, 800)   # 重複・知らないメニューは数えない
            self.assertEqual(len(rows), 2)

    def test_price_group_has_boku(self):
        from discord_free import admin
        self.assertEqual(admin.price_group("boku_coin"), "boku")
        self.assertIn("boku", admin.PRICE_GROUPS)
        self.assertEqual(admin.price_group("tsum_coin"), "tsum")   # 既存の振り分けは変えない

    def test_panel_and_options(self):
        self.assertIn("ボク殺3", boku.panel_text())
        label, desc = boku.menu_option("coin")
        self.assertIn("料金未設定", label)   # 0円の間はそう出る（タダと誤解させない）
        from discord_free import bot as B
        self.assertIn("boku", core.PANEL_KINDS)
        ids = [c.custom_id for c in B.BokuPanel().children]
        self.assertIn("boku:start", ids)
        sel = next(c for c in B.BokuMenuView().children if getattr(c, "custom_id", "") == "boku:menu")
        self.assertEqual({o.value for o in sel.options}, set(boku.MENUS))


class CredStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_encrypted_roundtrip_and_outcome(self):
        path = os.path.join(self.tmp.name, "boku.json")
        s = boku.CredStore(path)
        s.put("ref1", U1, "existing", ["coin"], "123456789", "abcd1234")
        raw = open(path, encoding="utf-8").read()
        self.assertNotIn("abcd1234", raw)                      # 平文で保存しない
        self.assertNotIn("123456789", raw)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp.name, "boku.key")), 32)
        c = boku.CredStore(path).get("ref1")                   # 再起動しても復号できる
        self.assertEqual((c["user_id"], c["password"], c["paid"]), ("123456789", "abcd1234", False))
        s.mark_paid("ref1", "ORD1")
        self.assertTrue(s.get("ref1")["paid"])
        self.assertEqual(s.get("ref1")["order"], "ORD1")
        self.assertEqual(s.count(), 1)
        s.set_outcome("ref1", {"ok": True, "user_id": 987654321, "password": "wxyz9876"})
        self.assertEqual(s.get("ref1")["outcome"]["user_id"], 987654321)
        s.forget("ref1")
        self.assertIsNone(s.get("ref1"))

    def test_purges(self):
        s = boku.CredStore(None)
        s.put("old", U1, "existing", ["coin"], "123456789", "abcd1234")
        s.put("paid", U1, "new", ["coin"])
        s.mark_paid("paid")
        s.set_outcome("paid", {"ok": True, "user_id": 987654321, "password": "wxyz9876"})
        later = time.time() + boku.UNPAID_KEEP + 1
        self.assertEqual(s.purge_unpaid(later), 1)             # 未払いだけ消える
        self.assertIsNotNone(s.get("paid"))
        self.assertEqual(s.purge_done(later + boku.DONE_KEEP), 1)
        self.assertIsNone(s.get("paid"))


class ThroughAppBoku(unittest.TestCase):
    """お店の /api/boku/order を本物で通す（決済オン）。実行（ボット側）はここでは呼ばない。"""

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
        r = self.free.shop._call(U1, "post", "/api/boku/order",
                                 {"menus": ["coin"], "kind": "existing", "ref": "bokutest123456"})
        self.assertEqual(r[0], 400, r[1])
        self.assertEqual(r[1].get("code"), "price_unset")      # 料金が未設定の間はタダで流れない
        self.assertEqual(A._orders, {})

    def test_order_and_delivery(self):
        ref = "bokutest123456"
        with patch.dict(pricing.PRICES, {"boku_coin": 300, "boku_vip": 200}):
            r = self.free.shop._call(U1, "post", "/api/boku/order",
                                     {"menus": ["coin", "vip"], "kind": "existing", "ref": ref})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 500)                  # 金額はサーバー側の計算（PRICES の合計）
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["product"], {"type": "boku", "ref": ref, "kind": "existing", "menus": ["coin", "vip"]})
        self.assertNotIn("password", repr(o))                  # 引き継ぎ情報は注文台帳に入れない
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "boku", "ref": ref, "kind": "existing", "menus": ["coin", "vip"]})

    def test_bad_requests(self):
        with patch.dict(pricing.PRICES, {"boku_coin": 300}):
            base = {"menus": ["coin"], "kind": "existing", "ref": "bokutest123456"}
            self.assertEqual(self.free.shop._call(U1, "post", "/api/boku/order", {**base, "kind": "xxx"})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/boku/order", {**base, "menus": []})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/boku/order", {**base, "menus": ["xxx"]})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/boku/order", {**base, "ref": "bad ref!"})[0], 400)

    def test_admin_free_even_while_price_unset(self):
        """管理者タダ：料金が未設定でも、ボットからの admin_free は0円の支払い済み注文になる（psp と同じ）。"""
        ref = "bokufree123456"
        r = self.free.shop._call(U1, "post", "/api/boku/order",
                                 {"menus": ["coin"], "kind": "new", "ref": ref, "admin_free": True})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual((r[1]["amount"], r[1].get("admin_free")), (0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"]), ("paid", 0))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["state"], o["result"]["product"]), ("done", "boku"))


class ReviewGate(unittest.TestCase):
    """実績の形：既存垢は「2回目以降ゲート」、新規作成は「結果ゲート」。台帳はテストごとに別ファイル。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(A._orders, {}, clear=True),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
                  patch.object(site_config, "REVIEWS_ENABLED", False)]
        for x in self.p:
            x.start()
        from types import SimpleNamespace

        from discord_free import bot as B
        self.B = B
        self.fake = SimpleNamespace(free=core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER}),
                                    boku_creds=boku.CredStore(None))
        self.fake.reviewed = lambda k: B.FreeBot.reviewed(self.fake, k)

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def _done_boku_order(self, oid="B1", uid=U1, created=None):
        me = self.fake.free.shop.owner_of(uid)
        A._orders[oid] = {"owner": me, "state": "done", "product": {"type": "boku"}, "amount": 500,
                          "created": time.time() if created is None else created, "summary": "ボク殺3代行（コイン・既存アカウント）"}

    def test_first_order_is_not_blocked(self):
        self.assertIsNone(self.B.FreeBot.boku_pending_review(self.fake, U1))   # 前回が無い（初回）は止めない

    def test_second_order_blocked_without_review(self):
        self._done_boku_order()
        pend = self.B.FreeBot.boku_pending_review(self.fake, U1)
        self.assertIsNotNone(pend)
        self.assertEqual(pend[0], "dc:B1")                                     # 前回の感想が無い → 2回目を止める
        self.assertIn("ボク殺3", pend[1])

    def test_review_unblocks(self):
        self._done_boku_order()
        records.add("dc:B1", "boku", 5, "ボク殺3の代行がとても早くて助かりました。")
        self.assertIsNone(self.B.FreeBot.boku_pending_review(self.fake, U1))   # 書いたら進める

    def test_admin_and_old_orders_not_blocked(self):
        self._done_boku_order(uid=OWNER)
        self.assertIsNone(self.B.FreeBot.boku_pending_review(self.fake, OWNER))   # 管理者は対象外
        self._done_boku_order(created=time.time() - (self.B.REVIEW_GATE_DAYS + 1) * 86400)
        self.assertIsNone(self.B.FreeBot.boku_pending_review(self.fake, U1))      # 古い注文は対象外

    def test_other_games_orders_do_not_block_boku(self):
        me = self.fake.free.shop.owner_of(U1)
        A._orders["P1"] = {"owner": me, "state": "done", "product": {"type": "psp"}, "amount": 500,
                           "created": time.time(), "summary": "プロスピ代行"}
        self.assertIsNone(self.B.FreeBot.boku_pending_review(self.fake, U1))      # ボク殺以外の前回は数えない

    def test_new_account_result_gate(self):
        """新規作成の結果（新しいID・パスワード）は、感想を書くまで見られない。"""
        import asyncio

        async def run():
            secret = boku.new_secret_text({"user_id": 987654321, "password": "wxyz9876"})
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:B9", "boku", secret)
            self.assertEqual(head, self.B.REVIEW_FIRST)
            labels = [c.label for c in v.children]
            self.assertIn("⭐ 感想を書いて結果を受け取る", labels)
            self.assertNotIn("🔑 結果を見る", labels)                          # 感想なしでは結果ボタンが出ない
            records.add("dc:B9", "boku", 5, "ボク殺3の新規作成がとても丁寧で助かりました。")
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:B9", "boku", secret)
            self.assertEqual(head, "✅ 完了しました！")
            self.assertIn("🔑 結果を見る", [c.label for c in v.children])      # 書いたら見られる
        asyncio.run(run())

    def test_secret_for_reads_boku_result_from_store(self):
        """感想ボタンの lookup 経路：結果は台帳ではなく暗号化ストアから出す（本人の注文だけ）。"""
        self._done_boku_order(oid="B7")
        A._orders["B7"]["result"] = {"product": "boku", "ref": "refB7", "kind": "new", "menus": ["coin"]}
        self.assertIsNone(self.B.FreeBot.secret_for(self.fake, U1, "dc:B7"))   # 結果がまだ無い
        self.fake.boku_creds.put("refB7", U1, "new", ["coin"])
        self.fake.boku_creds.set_outcome("refB7", {"ok": True, "user_id": 987654321, "password": "wxyz9876"})
        got = self.B.FreeBot.secret_for(self.fake, U1, "dc:B7")
        self.assertIn("987654321", got)
        self.assertIn("wxyz9876", got)
        self.assertIsNone(self.B.FreeBot.secret_for(self.fake, U2, "dc:B7"))    # 他人の注文は出さない


class EngineFlow(unittest.TestCase):
    """エンジンの実行手順（偽物のAPIで：restore→原本保管→編集→再backup／失敗時は原本で復旧）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs = os.path.join(self.tmp.name, "jobs")
        from discord_free import boku_engine as E
        self.E = E
        self.api = E.BackupApiDryRun()
        acc = E.generate_account(user_id=123456789)
        self.acc = acc
        save = E.build_initial_save(acc)
        save.set_string("KEEP_ME", "そのまま")   # 関係ないキーは編集で改変されないことの確認用
        r = self.api.backup(acc.user_id, acc.backup_key, save)
        self.assertTrue(r.ok)

    def tearDown(self):
        self.tmp.cleanup()

    def _restore(self):
        from discord_free.boku_engine import extract_save
        r = self.api.restore_manual(self.acc.user_id, self.acc.password)
        self.assertTrue(r.ok)
        return extract_save(r)

    def test_existing_job_applies_menus_and_keeps_original(self):
        E = self.E
        r = E.run_existing_job(self.acc.user_id, self.acc.password, ["all_materials", "coin", "vip"],
                               self.jobs, client=self.api)
        self.assertEqual(r["status"], E.STATUS_DONE, r)
        originals = glob.glob(os.path.join(self.jobs, "job_*", "original_backup_data.txt"))
        self.assertEqual(len(originals), 1)                                     # 原本がジョブフォルダに保管される
        save = self._restore()
        self.assertEqual(save.get(E.material_num_key(1)), 9999)                 # 全素材
        self.assertEqual(save.get(E.game_money_key("MONEY", 1)), str(E.MENU_AMOUNTS["coin"]))
        self.assertEqual(save.get(E.game_money_key("VIP_PT")), "20000")         # VIP10 の閾値
        self.assertEqual(save.get("KEEP_ME"), "そのまま")                        # 関係ないキーは改変しない

    def test_backup_failure_recovers_with_original(self):
        E = self.E

        class Flaky(E.BackupApiDryRun):
            def __init__(self, store):
                super().__init__()
                self._store = store   # setUp で登録した垢を引き継ぐ
                self.calls = 0

            def backup(self, user_id, backup_key, save):
                self.calls += 1
                if self.calls == 1:   # 編集後の再backup だけ失敗させる（復旧の backup は通す）
                    return E.ApiResult(ok=False, status=500, body_text="err", body_json=None)
                return super().backup(user_id, backup_key, save)

        flaky = Flaky(self.api._store)
        r = E.run_existing_job(self.acc.user_id, self.acc.password, ["all_materials"], self.jobs, client=flaky)
        self.assertEqual(r["status"], E.STATUS_BACKUP_FAILED_RECOVERED, r)     # 原本で復旧できた
        save = self._restore()
        self.assertIsNone(save.get(E.material_num_key(1)))                      # 変更は反映されていない（元のまま）

    def test_edit_failure_keeps_original(self):
        E = self.E
        r = E.run_existing_job(self.acc.user_id, self.acc.password, ["skills"], self.jobs, client=self.api)
        self.assertEqual(r["status"], E.STATUS_EDIT_FAILED, r)                  # スキル未所持の垢では明示エラー
        save = self._restore()                                                  # 原本が再backup され、セーブは元のまま
        self.assertEqual(save.get("KEEP_ME"), "そのまま")

    def test_wrong_password_fails_without_touching(self):
        E = self.E
        r = E.run_existing_job(self.acc.user_id, "zzzz9999", ["coin"], self.jobs, client=self.api)
        self.assertEqual(r["status"], E.STATUS_RESTORE_FAILED, r)

    def test_new_job_creates_account_with_menus(self):
        E = self.E
        api = E.BackupApiDryRun()
        r = E.run_new_job(["all_materials"], self.jobs, client=api)
        self.assertTrue(r["ok"], r)
        self.assertTrue(100000000 <= r["user_id"] <= 999999999)                 # 9桁
        self.assertEqual(len(r["password"]), 8)
        got = api.restore_manual(r["user_id"], r["password"])
        self.assertTrue(got.ok)                                                 # 渡したID・パスワードで復元できる
        from discord_free.boku_engine import extract_save
        save = extract_save(got)
        self.assertEqual(save.get(E.material_num_key(1)), 9999)                 # メニューが適用済み


if __name__ == "__main__":
    unittest.main()


class BokuInstallAndBackup(unittest.TestCase):
    """2026-12-08（Mac 側で足したもの）：注文チャンネルを作る・お客さんのセーブの控えはバックアップに入れない・📖 利用方法に出す。"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_install_creates_channel_next_to_psp(self):
        import asyncio
        import os
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from discord_free import bot as B
        from discord_free import support as S
        settings = S.Settings(os.path.join(self.tmp.name, "s.json"))
        settings.set("lock_public", True)
        cat = SimpleNamespace(name="🛒 代行のご注文")
        psp_ch = SimpleNamespace(id=10, category=cat)
        ch = SimpleNamespace(id=77, move=AsyncMock())
        guild = SimpleNamespace(get_channel=lambda i: None, create_text_channel=AsyncMock(return_value=ch))
        bot = SimpleNamespace(settings=settings, cfg=SimpleNamespace(owners={1}), _place=AsyncMock(return_value="placed"),
                              refresh_panels=AsyncMock(), _panel_channel=lambda k: psp_ch if k == "psp" else None)
        with patch.object(S, "lock_channel", AsyncMock(return_value=True)) as lock, patch.object(S, "keep_list", AsyncMock(return_value=[])):
            out = asyncio.run(B.FreeBot.boku_install(bot, guild))
        self.assertIn("<#77>", out)
        self.assertIs(guild.create_text_channel.await_args.kwargs["category"], cat)
        self.assertIs(ch.move.await_args.kwargs["after"], psp_ch)
        lock.assert_awaited_once()
        bot._place.assert_awaited_with(ch, "boku")
        bot.refresh_panels.assert_awaited_with({"guide"})
        self.assertEqual(settings.get("boku_channel"), 77)

    def test_saves_not_in_backup(self):
        from pathlib import Path

        from discord_free import maclink as M
        self.assertFalse(M._keep(Path("paypay/boku_jobs/job_1_123/original_backup_data.txt")))
        self.assertTrue(M._keep(Path("paypay/boku.key")))                        # 預かり情報を開く鍵は入れる
        self.assertTrue(M._keep(Path("paypay/discord_free_boku.json")))

    def test_guide_lists_boku(self):
        from types import SimpleNamespace

        from discord_free import guide
        e = guide.embed(lambda k: SimpleNamespace(id=5, mention="<#5>") if k == "boku" else None)
        flow = next(f.value for f in e.fields if f.name.startswith("②"))
        self.assertIn("👹 <#5>", flow)


class Improvements20261208(unittest.TestCase):
    """2026-12-08 の手直し：0円のメニュー混じりを断る・古い控えを消す・X のデータをバックアップ・ステージIDの見本値。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_partial_unset_price_rejected(self):
        A._orders.clear()
        with patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}), \
                patch.dict(pricing.PRICES, {"boku_coin": 300, "boku_vip": 0}):
            free = core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {333})
            r = free.shop._call(111, "post", "/api/boku/order",
                                {"menus": ["coin", "vip"], "kind": "existing", "ref": "bokutest123456"})
        self.assertEqual(r[0], 400, r[1])
        self.assertEqual(r[1].get("code"), "price_unset")   # 300円のコインに0円のVIPをタダで付けられない
        self.assertEqual(A._orders, {})

    def test_prune_old_jobs(self):
        from discord_free import boku_engine as E
        st = E.JobStore(self.tmp.name)
        old = st.create("daiko", 1, "coin")
        os.utime(old, (time.time() - 40 * 86400,) * 2)
        new = st.create("daiko", 2, "coin")          # 作るときに古いものを片づける
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))
        os.makedirs(os.path.join(self.tmp.name, "other"))
        os.utime(os.path.join(self.tmp.name, "other"), (0, 0))
        self.assertEqual(st.prune(), 0)               # job_ 以外は触らない
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "other")))

    def test_xbot_db_in_backup(self):
        import io
        import sqlite3
        import tarfile

        from discord_free import maclink as M
        db = Path(self.tmp.name) / "xbot.sqlite3"
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE posts (id INTEGER, text TEXT)")
        c.execute("CREATE TABLE events (id INTEGER, msg TEXT)")
        c.execute("INSERT INTO posts VALUES (1, 'よやく')")
        c.execute("INSERT INTO events VALUES (1, 'log')")
        c.commit()
        c.close()
        root = Path(self.tmp.name) / "data"
        (root / "paypay").mkdir(parents=True)
        raw = M.build_archive(root, Path(self.tmp.name) / "none.env", xbot_db=db)
        tar = tarfile.open(fileobj=io.BytesIO(raw))
        snap = Path(self.tmp.name) / "snap.sqlite3"
        snap.write_bytes(tar.extractfile("xbot/xbot.sqlite3").read())
        s = sqlite3.connect(snap)
        self.assertEqual(s.execute("SELECT text FROM posts").fetchall(), [("よやく",)])   # 予約は残る
        self.assertEqual(s.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)         # 記録は入れない（小さく）
        s.close()
        self.assertNotIn("xbot/xbot.sqlite3", tarfile.open(fileobj=io.BytesIO(M.build_archive(root, Path(self.tmp.name) / "none.env"))).getnames())

    def test_stage_id_same_digits_rejected(self):
        self.assertIsNone(core.parse_stage("11111111")[0])
        self.assertEqual(core.parse_stage("29704006")[0], 29704006)


class Fixes20261209(unittest.TestCase):
    """2026-12-09 の不具合対策：①再起動で実行が止まりっぱなし ②初期垢が配られる ③空メニュー。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs = os.path.join(self.tmp.name, "jobs")

    def tearDown(self):
        self.tmp.cleanup()

    # ---- ① bot 側：再起動を模した再開 ----
    def _fake_bot(self):
        import asyncio  # noqa: F401  （テスト内で使う）
        from types import SimpleNamespace

        from discord_free import bot as B
        store = {}
        fake = SimpleNamespace(
            boku_creds=boku.CredStore(None),
            _boku_announced=set(),
            _boku_tasks={},
            settings=SimpleNamespace(get=lambda k: store.get(k),
                                     set=lambda k, v: store.__setitem__(k, v)),
            cfg=SimpleNamespace(owners=[]),
        )
        fake.sent = []

        async def dm(uid, text, view=None):
            fake.sent.append(("dm", uid, text))

        async def notify(text):
            fake.sent.append(("notify", None, text))

        fake.dm, fake.notify = dm, notify
        fake.ran = []

        async def run_job(order_id, ref):
            fake.ran.append((order_id, ref))

        fake.boku_run_job = run_job
        fake._boku_resume_block = lambda cred: ""   # 再開を止める条件は ReviewFixes20261209 で試す
        return B, fake

    def _paid_cred(self, fake, ref="refR", outcome=None):
        fake.boku_creds.put(ref, U1, "existing", ["coin"], "123456789", "abcd1234")
        fake.boku_creds.mark_paid(ref, "ORD1")
        if outcome:
            fake.boku_creds.set_outcome(ref, outcome)

    def test_deliver_restarts_dead_task_when_already_announced(self):
        """受付済み（announced）でも outcome が無ければ、boku_deliver の呼び直しで実行が（再）始まる。"""
        import asyncio
        B, fake = self._fake_bot()
        self._paid_cred(fake)
        fake._boku_announced.add("ORD1")   # 再起動前に受付済み＝知らせは出ている

        async def main():
            with patch.dict(os.environ, {"BOKU_ENGINE_ON": "1"}), \
                    patch.object(B.records, "note_item", lambda *a: None):
                await B.FreeBot.boku_deliver(fake, "ORD1", {"ref": "refR", "kind": "existing", "menus": ["coin"]}, U1)
                self.assertIn("refR", fake._boku_tasks)          # 死んだタスクの代わりが立った
                await asyncio.sleep(0.05)

        asyncio.run(main())
        self.assertEqual(fake.ran, [("ORD1", "refR")])           # 実行が始まった
        self.assertEqual(fake.sent, [])                          # 受付の知らせは二重に送らない

    def test_deliver_does_not_restart_when_outcome_exists(self):
        """結果（outcome）がある注文は、呼び直されても二重に実行しない。"""
        import asyncio
        B, fake = self._fake_bot()
        self._paid_cred(fake, outcome={"ok": True, "status": "done"})
        fake._boku_announced.add("ORD1")

        async def main():
            with patch.dict(os.environ, {"BOKU_ENGINE_ON": "1"}), \
                    patch.object(B.records, "note_item", lambda *a: None):
                await B.FreeBot.boku_deliver(fake, "ORD1", {"ref": "refR", "kind": "existing", "menus": ["coin"]}, U1)
                await asyncio.sleep(0.05)

        asyncio.run(main())
        self.assertEqual(fake._boku_tasks, {})
        self.assertEqual(fake.ran, [])

    def test_deliver_does_not_double_start_while_running(self):
        """実行中の注文は、呼び直されても2つ目のタスクを立てない。"""
        import asyncio
        B, fake = self._fake_bot()
        self._paid_cred(fake)
        fake._boku_announced.add("ORD1")
        dummy = object()
        fake._boku_tasks["refR"] = dummy

        async def main():
            with patch.dict(os.environ, {"BOKU_ENGINE_ON": "1"}), \
                    patch.object(B.records, "note_item", lambda *a: None):
                await B.FreeBot.boku_deliver(fake, "ORD1", {"ref": "refR", "kind": "existing", "menus": ["coin"]}, U1)

        asyncio.run(main())
        self.assertIs(fake._boku_tasks["refR"], dummy)
        self.assertEqual(fake.ran, [])

    def test_tidy_resumes_paid_without_outcome(self):
        """起動時の片づけ（boku_tidy）：支払い済み・結果なしは再開し、結果ありは再開しない。"""
        import asyncio
        B, fake = self._fake_bot()
        self._paid_cred(fake, ref="refGo")
        self._paid_cred(fake, ref="refDone", outcome={"ok": True, "status": "done"})

        async def main():
            with patch.dict(os.environ, {"BOKU_ENGINE_ON": "1"}):
                await B.FreeBot.boku_tidy(fake)
                await asyncio.sleep(0.05)

        asyncio.run(main())
        self.assertEqual(fake.ran, [("ORD1", "refGo")])
        self.assertNotIn("refDone", fake._boku_tasks)

    def test_tidy_does_not_resume_when_engine_off(self):
        """エンジン無効の間は、起動時でも勝手に再開しない（オーナー作業待ちのまま）。"""
        import asyncio
        B, fake = self._fake_bot()
        self._paid_cred(fake)

        async def main():
            with patch.dict(os.environ, {"BOKU_ENGINE_ON": "0"}):
                await B.FreeBot.boku_tidy(fake)
                await asyncio.sleep(0.05)

        asyncio.run(main())
        self.assertEqual(fake.ran, [])
        self.assertEqual(fake._boku_tasks, {})

    # ---- ② エンジン側：復元データの値まで照合する ----
    def test_new_job_verify_fails_when_money_values_dropped(self):
        """backup→restore で GameMoney が欠けて戻ったら、ok にせず verify_failed（初期垢を渡さない）。"""
        from discord_free import boku_engine as E

        class Drops(E.BackupApiDryRun):
            def backup(self, user_id, backup_key, save):
                stripped = E.SaveData(save.data)
                for k in list(stripped.data):
                    if k.startswith(E.GAME_MONEY):
                        stripped.delete(k)
                return super().backup(user_id, backup_key, stripped)

        r = E.run_new_job(["coin", "ruby"], self.jobs, client=Drops())
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["status"], "verify_failed")
        self.assertIn("coin", r["detail"])

    def test_new_job_verify_fails_when_servants_dropped(self):
        """一部のメニューだけ欠けても、その分を名指しで verify_failed にする。"""
        from discord_free import boku_engine as E

        class DropsServants(E.BackupApiDryRun):
            def backup(self, user_id, backup_key, save):
                stripped = E.SaveData(save.data)
                for k in list(stripped.data):
                    if k.startswith("SERVANT_"):
                        stripped.delete(k)
                return super().backup(user_id, backup_key, stripped)

        r = E.run_new_job(["all_servants", "coin"], self.jobs, client=DropsServants())
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["status"], "verify_failed")
        self.assertIn("all_servants", r["detail"])
        self.assertNotIn("coin", r["detail"].split(":")[-1].replace("all_servants", ""))

    def test_new_job_verify_passes_for_full_menus(self):
        """照合が正しく通るケース：主要メニューを全部入れても ok（照合の誤判定で止めない）。"""
        from discord_free import boku_engine as E
        api = E.BackupApiDryRun()
        menus = ["coin", "ruby", "relic", "god_ball", "vip", "player_lv",
                 "all_servants", "all_artifacts", "all_materials", "ad_packs", "monthly"]
        r = E.run_new_job(menus, self.jobs, client=api)
        self.assertTrue(r["ok"], r)

    def test_verify_applied_menus_direct(self):
        from discord_free import boku_engine as E
        save = E.build_initial_save(E.generate_account(user_id=123456789))
        E.apply_menus(save, ["coin", "vip"])
        self.assertEqual(E.verify_applied_menus(save, ["coin", "vip"]), [])
        save.delete(E.game_money_key("MONEY", 1))
        self.assertEqual(E.verify_applied_menus(save, ["coin", "vip"]), ["coin"])

    # ---- ③ 空メニューは即エラー ----
    def test_empty_menus_rejected(self):
        from discord_free import boku_engine as E
        api = E.BackupApiDryRun()
        r = E.run_new_job([], self.jobs, client=api)
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["status"], E.STATUS_EDIT_FAILED)
        r2 = E.run_existing_job(123456789, "abcd1234", [], self.jobs, client=api)
        self.assertEqual(r2["status"], E.STATUS_EDIT_FAILED)
        self.assertEqual(api._store, {})   # どちらの経路でもサーバー側に何も作らない・触らない


class ReviewFixes20261209(unittest.TestCase):
    """2026-12-09 Claude のレビューで足したもの：止まったジョブの原本を使ってやり直す・再開してはいけない注文。"""

    def test_reuse_original_of_interrupted_job(self):
        from discord_free import boku_engine as E
        api = E.BackupApiDryRun()
        acc = E.generate_account(123456789)
        save = E.build_initial_save(acc)
        api.backup(acc.user_id, acc.backup_key, save)
        jobs = tempfile.mkdtemp()
        store = E.JobStore(jobs)
        # 1回目：restore と原本の保管までして止まった（再起動）ことにする
        d1 = store.create("daiko", acc.user_id, "coin")
        got = E.extract_save(api.restore_manual(acc.user_id, acc.password))
        api._store.pop(acc.user_id)                                    # restore でサーバーのコピーは消費された
        store.save_original(d1, got)
        # 2回目：restore は 404 → 止まったジョブの原本で続ける
        r = E.run_existing_job(acc.user_id, acc.password, ["coin"], jobs, client=api)
        self.assertEqual(r["status"], E.STATUS_DONE)
        back = E.extract_save(api.restore_manual(acc.user_id, acc.password))
        self.assertEqual(back.get(E.BACKUP_KEY), acc.backup_key)
        self.assertTrue(E.MENU_VERIFY["coin"](back))
        self.assertTrue(any(h["event"] == "finished" for h in store.read_meta(d1)["history"]))   # 古い原本は二度と使わない
        self.assertIsNone(store.unfinished_original(acc.user_id))

    def test_restore_404_without_original_still_fails(self):
        from discord_free import boku_engine as E
        r = E.run_existing_job(111111111, "abcdefgh", ["coin"], tempfile.mkdtemp(), client=E.BackupApiDryRun())
        self.assertEqual(r["status"], E.STATUS_RESTORE_FAILED)

    def test_resume_block(self):
        from types import SimpleNamespace

        from discord_free import boku as bm
        from discord_free import bot as B
        orders = {"o1": {"state": "paid"}, "o2": {"state": "done"}}
        fake = SimpleNamespace(free=SimpleNamespace(order=lambda o: orders.get(o)))
        f = lambda c: B.FreeBot._boku_resume_block(fake, c)   # noqa: E731
        with patch.object(bm, "NEW_OPEN", False):
            self.assertIn("新規", f({"kind": "new", "order": "o1"}))
        self.assertEqual(f({"kind": "existing", "order": "o1"}), "")
        self.assertIn("状態", f({"kind": "existing", "order": "o2"}))
        self.assertIn("見つからない", f({"kind": "existing", "order": "zz"}))
        with patch("admin_ops.note_of", return_value={"refund": 100}):
            self.assertIn("返金", f({"kind": "existing", "order": "o1"}))
