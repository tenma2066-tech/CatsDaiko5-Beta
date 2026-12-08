"""🎵 プロセカ代行（discord_free/proseka.py・proseka_engine.py・/api/proseka/order）のテスト。

本物のゲームサーバーには接続しない：エンジンは PROSEKA_LIVE 未設定＝モックで回し、
マスターは最小のフィクスチャ（tmp に作る JSON 群）を PROSEKA_MASTER_DIR で差し替える。
お店の注文まわりは /api/psp/order・/api/boku/order のテストと同じく本物で通す。
"""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app as A
import paypay_gateway as G
import pricing
import site_config
from discord_free import core, proseka, proseka_engine, records

U1, U2, OWNER = 111111111111111111, 222222222222222222, 333333333333333333


def write_fixture_master(d: str) -> str:
    """最小のマスターJSON群（unit 2話・楽曲1曲2譜面・楽曲ショップ1件）。"""
    files = {
        "resourceBoxes.json": [
            {"resourceBoxPurpose": "episode_reward", "id": 1,
             "details": [{"resourceType": "jewel", "resourceQuantity": 50}]},
            {"resourceBoxPurpose": "shop_item", "id": 2,
             "details": [{"resourceType": "music", "resourceId": 1}]},
        ],
        "releaseConditions.json": [
            {"id": 1, "releaseConditionType": "none"},
            {"id": 2, "releaseConditionType": "music_shop"},
        ],
        "unitStories.json": [
            {"seq": 1, "chapters": [{"id": 10, "chapterNo": 1, "episodes": [
                {"id": 100, "episodeNo": 1, "title": "第1話", "rewardResourceBoxIds": [1], "releaseConditionId": 1},
                {"id": 101, "episodeNo": 2, "title": "第2話", "rewardResourceBoxIds": [1], "releaseConditionId": 1},
            ]}]},
        ],
        "eventStories.json": [],
        "specialStories.json": [],
        "cardEpisodes.json": [],
        "musics.json": [
            {"id": 1, "title": "テスト曲", "releaseConditionId": 2},
            {"id": 2, "title": "通常曲", "releaseConditionId": 1},
        ],
        "musicDifficulties.json": [
            {"musicId": 1, "id": 11, "musicDifficulty": "easy", "playLevel": 5, "totalNoteCount": 100},
            {"musicId": 1, "id": 12, "musicDifficulty": "expert", "playLevel": 20, "totalNoteCount": 200},
        ],
        "challengeLiveHighScoreRewards.json": [],
        "playerRankRewards.json": [],
        "shops.json": [{"id": 2, "shopType": "music"}],
        "shopItems.json": [
            {"id": 21, "shopId": 2, "resourceBoxId": 2, "releaseConditionId": 1,
             "costs": [{"cost": {"resourceType": "material", "resourceId": 13, "quantity": 10}}]},
        ],
    }
    for name, data in files.items():
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            json.dump(data, f)
    return d


class MenusAndPrices(unittest.TestCase):
    def test_menus_are_the_eight_engine_menus(self):
        self.assertEqual(set(proseka.MENUS), set(proseka_engine.MENU))
        self.assertEqual(len(proseka.MENU_ORDER), 8)
        self.assertEqual(set(proseka.MENU_ORDER), set(proseka.MENUS))
        for m in proseka.MENU_ORDER:   # 料金キー・ラベルが揃っている
            self.assertEqual(proseka.price_key(m), "proseka_" + m)
            self.assertIn(proseka.price_key(m), pricing.PRICES)
            self.assertIn(proseka.price_key(m), pricing.PRICE_LABELS)
            self.assertEqual(pricing.PRICES[proseka.price_key(m)], 0)   # 統合時点では全て未設定（0円）

    def test_check_order(self):
        self.assertEqual(proseka.check_order(["story_all"], "existing", "123456789012", "pass1234"), "")
        self.assertEqual(proseka.check_order(["new_account", "story_all"], "new"), "")
        self.assertIn("メニュー", proseka.check_order([], "new"))
        self.assertIn("メニュー", proseka.check_order(["xxx"], "new"))
        self.assertIn("種類", proseka.check_order(["story_all"], "xxx"))
        self.assertIn("引き継ぎID", proseka.check_order(["story_all"], "existing", "x", "pass1234"))
        self.assertIn("パスワード", proseka.check_order(["story_all"], "existing", "123456789012", "x"))
        self.assertIn("新規作成のときだけ", proseka.check_order(["new_account"], "existing", "123456789012", "pass1234"))
        self.assertIn("新規アカウント作成", proseka.check_order(["story_all"], "new"))
        self.assertIn("プロセカ", records.LABELS["proseka"])

    def test_fc_reception_is_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROSEKA_FC_ON", None)
            self.assertFalse(proseka.fc_enabled())
            self.assertIn("検証中", proseka.check_order(["live_fc_all"], "existing", "123456789012", "pass1234"))
        with patch.dict(os.environ, {"PROSEKA_FC_ON": "1"}):
            self.assertEqual(proseka.check_order(["live_fc_all"], "existing", "123456789012", "pass1234"), "")

    def test_amount_unset_is_zero_and_set_prices_add_up(self):
        amt, rows = pricing.compute_proseka_amount(["story_all", "reward_collect"])
        self.assertEqual(amt, 0)   # 未設定（0円）の間は合計0円＝注文不可の合図
        self.assertEqual([r[2] for r in rows], [0, 0])
        with patch.dict(pricing.PRICES, {"proseka_story_all": 1500, "proseka_reward_collect": 500}):
            amt, rows = pricing.compute_proseka_amount(["reward_collect", "story_all", "reward_collect", "xxx"])
            self.assertEqual(amt, 2000)   # 重複・知らないメニューは数えない
            self.assertEqual(len(rows), 2)

    def test_price_group_has_proseka(self):
        from discord_free import admin
        self.assertEqual(admin.price_group("proseka_story_all"), "proseka")
        self.assertIn("proseka", admin.PRICE_GROUPS)
        self.assertEqual(admin.price_group("tsum_coin"), "tsum")   # 既存の振り分けは変えない

    def test_panel_and_options(self):
        text = proseka.panel_text()
        self.assertIn("プロセカ", text)
        self.assertIn("24時間で失効", text)          # 引き継ぎIDの失効を注文前に案内する
        self.assertIn("報酬回収型", text)            # クリスタル回収は直接追加ではないと明記
        self.assertIn("直接追加ではありません", proseka.MENUS["crystal_collect"][2])
        label, _desc = proseka.menu_option("story_all")
        self.assertIn("料金未設定", label)           # 0円の間はそう出る（タダと誤解させない）
        label_fc, _ = proseka.menu_option("live_fc_all")
        self.assertIn("受付停止中", label_fc)        # FCは受付OFFが表示にも出る
        from discord_free import bot as B
        self.assertIn("proseka", core.PANEL_KINDS)
        ids = [c.custom_id for c in B.ProsekaPanel().children]
        self.assertIn("proseka:start", ids)
        sel = next(c for c in B.ProsekaMenuView().children if getattr(c, "custom_id", "") == "proseka:menu")
        self.assertEqual({o.value for o in sel.options}, set(proseka.MENUS))

    def test_inherit_remaining_text(self):
        now = time.time()
        cred = {"issued_at": now - 3600}
        self.assertIn("約23時間", proseka.inherit_remaining_text(cred, now))
        cred_old = {"issued_at": now - 25 * 3600}
        self.assertIn("過ぎている可能性", proseka.inherit_remaining_text(cred_old, now))


class CredStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_encrypted_roundtrip_and_outcome(self):
        path = os.path.join(self.tmp.name, "proseka.json")
        s = proseka.CredStore(path)
        s.put("ref1", U1, "existing", ["story_all"], "123456789012", "pass1234")
        raw = open(path, encoding="utf-8").read()
        self.assertNotIn("pass1234", raw)                      # 平文で保存しない
        self.assertNotIn("123456789012", raw)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp.name, "proseka.key")), 32)
        c = proseka.CredStore(path).get("ref1")                # 再起動しても復号できる
        self.assertEqual((c["inherit_id"], c["password"], c["paid"]), ("123456789012", "pass1234", False))
        self.assertAlmostEqual(c["issued_at"], c["at"], delta=1)
        s.mark_paid("ref1", "ORD1")
        self.assertTrue(s.get("ref1")["paid"])
        self.assertEqual(s.get("ref1")["order"], "ORD1")
        self.assertEqual(s.count(), 1)
        s.set_outcome("ref1", {"ok": True, "user_id": 100000002})
        self.assertEqual(s.get("ref1")["outcome"]["user_id"], 100000002)
        s.clear_outcome("ref1")                                # WAF再開用に結果を取り消せる
        self.assertIsNone(s.get("ref1")["outcome"])
        s.forget("ref1")
        self.assertIsNone(s.get("ref1"))

    def test_purges(self):
        s = proseka.CredStore(None)
        s.put("old", U1, "existing", ["story_all"], "123456789012", "pass1234")
        s.put("paid", U1, "new", ["new_account"])
        s.mark_paid("paid")
        s.set_outcome("paid", {"ok": True, "user_id": 100000002})
        later = time.time() + proseka.UNPAID_KEEP + 1
        self.assertEqual(s.purge_unpaid(later), 1)             # 未払いだけ消える
        self.assertIsNotNone(s.get("paid"))
        self.assertEqual(s.purge_done(later + proseka.DONE_KEEP), 1)
        self.assertIsNone(s.get("paid"))


class ThroughAppProseka(unittest.TestCase):
    """お店の /api/proseka/order を本物で通す（決済オン）。実行（ボット側）はここでは呼ばない。"""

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
        r = self.free.shop._call(U1, "post", "/api/proseka/order",
                                 {"menus": ["story_all"], "kind": "existing", "ref": "prosekatest123"})
        self.assertEqual(r[0], 400, r[1])
        self.assertEqual(r[1].get("code"), "price_unset")      # 料金が未設定の間はタダで流れない
        self.assertEqual(A._orders, {})

    def test_order_and_delivery(self):
        ref = "prosekatest123"
        with patch.dict(pricing.PRICES, {"proseka_story_all": 1500, "proseka_reward_collect": 500}):
            r = self.free.shop._call(U1, "post", "/api/proseka/order",
                                     {"menus": ["story_all", "reward_collect"], "kind": "existing", "ref": ref})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 2000)                  # 金額はサーバー側の計算（PRICES の合計）
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["product"], {"type": "proseka", "ref": ref, "kind": "existing",
                                        "menus": ["story_all", "reward_collect"]})
        self.assertNotIn("password", repr(o))                  # 引き継ぎ情報は注文台帳に入れない
        o["state"] = "paid"
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["result"], {"product": "proseka", "ref": ref, "kind": "existing",
                                       "menus": ["story_all", "reward_collect"]})

    def test_bad_requests_and_fc_gate(self):
        with patch.dict(pricing.PRICES, {"proseka_story_all": 1500, "proseka_live_fc_all": 3000,
                                         "proseka_new_account": 1000}):
            base = {"menus": ["story_all"], "kind": "existing", "ref": "prosekatest123"}
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order", {**base, "kind": "xxx"})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order", {**base, "menus": []})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order", {**base, "menus": ["xxx"]})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order", {**base, "ref": "bad ref!"})[0], 400)
            # 種類とメニューの組み合わせ違いも断る
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order",
                                                  {**base, "menus": ["new_account"]})[0], 400)
            self.assertEqual(self.free.shop._call(U1, "post", "/api/proseka/order",
                                                  {**base, "kind": "new"})[0], 400)
            # 全曲FCは受付OFFの間、サーバー側でも断る（二重の守り）
            r = self.free.shop._call(U1, "post", "/api/proseka/order", {**base, "menus": ["live_fc_all"]})
            self.assertEqual((r[0], r[1].get("code")), (400, "fc_disabled"))

    def test_admin_free_even_while_price_unset(self):
        """管理者タダ：料金が未設定でも、ボットからの admin_free は0円の支払い済み注文になる（psp と同じ）。"""
        ref = "prosekafree123"
        r = self.free.shop._call(U1, "post", "/api/proseka/order",
                                 {"menus": ["new_account"], "kind": "new", "ref": ref, "admin_free": True})
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual((r[1]["amount"], r[1].get("admin_free")), (0, True))
        o = A._orders[r[1]["order"]]
        self.assertEqual((o["state"], o["amount"]), ("paid", 0))
        with A.app.test_request_context():
            A._start_paid_order(o)
        self.assertEqual((o["state"], o["result"]["product"]), ("done", "proseka"))


class ReviewGate(unittest.TestCase):
    """実績の形：既存垢は「2回目以降ゲート」、新規作成は「結果ゲート」（ボク殺3と同じ扱い）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "ledger.sqlite3"),
                  patch.dict(A._orders, {}, clear=True),
                  patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
                  patch.object(site_config, "REVIEWS_ENABLED", False)]
        for x in self.p:
            x.start()
        from discord_free import bot as B
        self.B = B
        self.fake = SimpleNamespace(free=core.Free(A, core.DailyStore(os.path.join(self.tmp.name, "f.json")), {OWNER}),
                                    proseka_creds=proseka.CredStore(None))
        self.fake.reviewed = lambda k: B.FreeBot.reviewed(self.fake, k)

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def _done_proseka_order(self, oid="S1", uid=U1, created=None):
        me = self.fake.free.shop.owner_of(uid)
        A._orders[oid] = {"owner": me, "state": "done", "product": {"type": "proseka"}, "amount": 1500,
                          "created": time.time() if created is None else created,
                          "summary": "プロセカ代行（ストーリー完読・既存アカウント）"}

    def test_first_order_is_not_blocked(self):
        self.assertIsNone(self.B.FreeBot.proseka_pending_review(self.fake, U1))

    def test_second_order_blocked_without_review(self):
        self._done_proseka_order()
        pend = self.B.FreeBot.proseka_pending_review(self.fake, U1)
        self.assertIsNotNone(pend)
        self.assertEqual(pend[0], "dc:S1")
        self.assertIn("プロセカ", pend[1])

    def test_review_unblocks(self):
        self._done_proseka_order()
        records.add("dc:S1", "proseka", 5, "プロセカの代行がとても早くて助かりました。")
        self.assertIsNone(self.B.FreeBot.proseka_pending_review(self.fake, U1))

    def test_admin_and_old_orders_not_blocked(self):
        self._done_proseka_order(uid=OWNER)
        self.assertIsNone(self.B.FreeBot.proseka_pending_review(self.fake, OWNER))
        self._done_proseka_order(created=time.time() - (self.B.REVIEW_GATE_DAYS + 1) * 86400)
        self.assertIsNone(self.B.FreeBot.proseka_pending_review(self.fake, U1))

    def test_other_games_orders_do_not_block_proseka(self):
        me = self.fake.free.shop.owner_of(U1)
        A._orders["P1"] = {"owner": me, "state": "done", "product": {"type": "psp"}, "amount": 500,
                           "created": time.time(), "summary": "プロスピ代行"}
        self.assertIsNone(self.B.FreeBot.proseka_pending_review(self.fake, U1))

    def test_new_account_result_gate(self):
        """新規作成の結果（新しいアカウント情報）は、感想を書くまで見られない。"""

        async def run():
            secret = proseka.new_secret_text({"user_id": 100000002, "password": "", "inherit_setup_pending": True})
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:S9", "proseka", secret)
            self.assertEqual(head, self.B.REVIEW_FIRST)
            labels = [c.label for c in v.children]
            self.assertIn("⭐ 感想を書いて結果を受け取る", labels)
            self.assertNotIn("🔑 結果を見る", labels)
            records.add("dc:S9", "proseka", 5, "プロセカの新規作成がとても丁寧で助かりました。")
            head, v = await self.B.FreeBot.result_view(self.fake, U1, "dc:S9", "proseka", secret)
            self.assertEqual(head, "✅ 完了しました！")
            self.assertIn("🔑 結果を見る", [c.label for c in v.children])
        asyncio.run(run())

    def test_secret_for_reads_proseka_result_from_store(self):
        """感想ボタンの lookup 経路：結果は台帳ではなく暗号化ストアから出す（本人の注文だけ）。"""
        self._done_proseka_order(oid="S7")
        A._orders["S7"]["result"] = {"product": "proseka", "ref": "refS7", "kind": "new", "menus": ["new_account"]}
        self.assertIsNone(self.B.FreeBot.secret_for(self.fake, U1, "dc:S7"))
        self.fake.proseka_creds.put("refS7", U1, "new", ["new_account"])
        self.fake.proseka_creds.set_outcome("refS7", {"ok": True, "user_id": 100000002, "password": ""})
        got = self.B.FreeBot.secret_for(self.fake, U1, "dc:S7")
        self.assertIn("100000002", got)
        self.assertIsNone(self.B.FreeBot.secret_for(self.fake, U2, "dc:S7"))    # 他人の注文は出さない


class EngineFlow(unittest.TestCase):
    """エンジンの実行（モックのみ・実通信なし）。マスターはフィクスチャに差し替える。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, "master"), exist_ok=True)
        self.master = write_fixture_master(os.path.join(self.tmp.name, "master"))
        self.env = patch.dict(os.environ, {"PROSEKA_MASTER_DIR": self.master})
        self.env.start()
        for k in ("PROSEKA_LIVE", "PROSEKA_FC_ON", "PROSEKA_SCORE_PER_NOTE", "PROSEKA_SCORE_DECK_FACTOR",
                  "PROSEKA_SIMULATE_WAF"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_master_fixture_loads_and_shop_mapping_resolves(self):
        md = proseka_engine.load_master()
        self.assertEqual(md.story_jewel_total(proseka_engine.STORY_UNIT), 100)   # 2話 x 50
        ref = md.shop_item_for_music(1)
        self.assertIsNotNone(ref)
        self.assertEqual((ref.shop_id, ref.shop_item_id, ref.music_card_cost), (2, 21, 10))

    def test_existing_job_dry_run_completes_story_and_rewards(self):
        r = proseka_engine.run_existing_job("123456789012", "pass1234",
                                            ["story_all", "reward_collect", "pool_check"])
        self.assertEqual(r["status"], proseka_engine.STATUS_DONE, r)
        self.assertTrue(r["ok"])
        self.assertTrue(r["dry_run"])                       # LIVE でない間は必ずドライラン表示
        self.assertNotIn("pass1234", repr(r))               # 結果に引き継ぎ情報を含めない
        self.assertEqual(r["menus"]["reward_collect"]["executed"], 3)   # プレゼント+ミッション+home/refresh

    def test_live_clear_stops_without_score_basis(self):
        r = proseka_engine.run_existing_job("123456789012", "pass1234", ["live_clear_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_SCORE_BASIS_UNSET, r)   # 推測で埋めず安全に止まる
        self.assertFalse(r["ok"])

    def test_live_clear_completes_in_mock_with_score_basis(self):
        with patch.dict(os.environ, {"PROSEKA_SCORE_PER_NOTE": "1000"}):
            r = proseka_engine.run_existing_job("123456789012", "pass1234", ["live_clear_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_DONE, r)
        self.assertEqual(r["menus"]["live_clear_all"]["planned"], 1)   # easy はクリア済み・expert だけ残る
        self.assertEqual(r["menus"]["live_clear_all"]["done"], 1)

    def test_fc_gate_in_engine(self):
        r = proseka_engine.run_existing_job("123456789012", "pass1234", ["live_fc_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_FC_DISABLED, r)   # 受付OFFの間はエンジンでも止まる
        with patch.dict(os.environ, {"PROSEKA_FC_ON": "1", "PROSEKA_SCORE_PER_NOTE": "1000"}):
            r2 = proseka_engine.run_existing_job("123456789012", "pass1234", ["live_fc_all"])
        self.assertEqual(r2["status"], proseka_engine.STATUS_DONE, r2)

    def test_music_purchase_uses_master_mapping(self):
        r = proseka_engine.run_new_job(["new_account", "music_purchase_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_DONE, r)
        buy = r["menus"]["music_purchase_all"]
        self.assertTrue(buy["mapping_ready"])
        self.assertEqual(buy["candidates"], 0)   # モック垢は music 1 を所持済み（フィクスチャの対象は1曲だけ）

    def test_new_job_needs_human_when_waf_simulated(self):
        with patch.dict(os.environ, {"PROSEKA_SIMULATE_WAF": "1"}):
            r = proseka_engine.run_new_job(["new_account"])
        self.assertEqual(r["status"], proseka_engine.STATUS_NEEDS_HUMAN, r)   # CAPTCHA は自動突破せず人間対応へ
        self.assertFalse(r["ok"])
        self.assertIn("CAPTCHA", proseka.failed_text(r["status"]))

    def test_live_existing_job_stops_at_unconfirmed_inherit(self):
        with patch.dict(os.environ, {"PROSEKA_LIVE": "1"}):
            r = proseka_engine.run_existing_job("123456789012", "pass1234", ["story_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_INHERIT_UNCONFIRMED, r)   # 引き継ぎ未確定＝安全停止
        self.assertFalse(r["dry_run"])

    def test_master_missing_is_safe_stop(self):
        with patch.dict(os.environ, {"PROSEKA_MASTER_DIR": os.path.join(self.tmp.name, "nope")}):
            r = proseka_engine.run_existing_job("123456789012", "pass1234", ["story_all"])
        self.assertEqual(r["status"], proseka_engine.STATUS_MASTER_MISSING, r)

    def test_waf_token_file_roundtrip(self):
        p = Path(self.tmp.name) / "waf.txt"
        proseka_engine.save_waf_token("dummy-token", p)
        self.assertEqual(oct(p.stat().st_mode & 0o777), "0o600")   # 権限600でだけ置く
        self.assertEqual(proseka_engine.load_waf_token(p), "dummy-token")


if __name__ == "__main__":
    unittest.main()
