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

    def test_menus_are_the_four(self):
        self.assertEqual(set(psp2.MENUS), {"vroad", "account", "stone", "trial"})
        self.assertEqual(set(psp2.MENU_ORDER), set(psp2.MENUS))
        self.assertEqual(len(psp2.MENU_ORDER), 4)
        for m in psp2.MENU_ORDER:   # 料金キー・ラベルが揃っている（試練は予算ティア別）
            if m == "trial":
                for tier in psp2.TRIAL_PRICE_TIERS:
                    key = psp2.trial_price_key(tier)
                    self.assertIn(key, pricing.PRICES)
                    self.assertIn(key, pricing.PRICE_LABELS)
                    self.assertEqual(pricing.PRICES[key], 0)   # 全ティア未設定（0円）
                continue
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
        # 試練アイテム周回はお預かり型（引き継ぎ情報が要る）＋エナジー予算（10〜1000）
        self.assertEqual(psp2.check_order("trial", "abcd1234", "pw1234"), "")
        self.assertEqual(psp2.check_order("trial", "abcd1234", "pw1234", energy_budget=10), "")
        self.assertEqual(psp2.check_order("trial", "abcd1234", "pw1234", energy_budget=1000), "")
        self.assertIn("引き継ぎコード", psp2.check_order("trial", "", "pw1234"))
        self.assertIn("パスワード", psp2.check_order("trial", "abcd1234", ""))
        self.assertIn("エナジー予算", psp2.check_order("trial", "abcd1234", "pw1234", energy_budget=9))
        self.assertIn("エナジー予算", psp2.check_order("trial", "abcd1234", "pw1234", energy_budget=1001))
        self.assertEqual(psp2.parse_trial_energy_budget(""), (100, ""))
        self.assertEqual(psp2.parse_trial_energy_budget("250"), (250, ""))
        self.assertIsNone(psp2.parse_trial_energy_budget("abc")[0])
        self.assertIsNone(psp2.parse_trial_energy_budget("5")[0])
        self.assertEqual(psp2.energy_budget_of({"energy_budget": 300}), 300)
        self.assertEqual(psp2.energy_budget_of({}), 100)
        self.assertEqual(psp2.energy_budget_of({"energy_budget": 99999}), 100)

    def test_trial_texts(self):
        self.assertIn("エナジー予算", psp2.MENUS["trial"][2])           # 予算指定型であることが説明に出る
        self.assertIn("約200アイテム", psp2.MENUS["trial"][2])          # 目安（エナジー100で約200個）
        self.assertIn("試練アイテム周回", psp2.panel_text())
        self.assertIn("大開放", psp2.panel_text())
        p = {"matches": 12, "wins": 8, "losses": 3, "draws": 1, "gift_energy": 0,
             "below": 4, "min_count": 37, "target": 100,
             "energy_used": 40, "energy_budget": 100}
        t = psp2.progress_text("trial", p)
        self.assertIn("あと4種", t)
        self.assertIn("37", t)
        self.assertIn("40/100", t)
        f = psp2.trial_farming_text({"below": 4, "target": 100,
                                     "energy_used": 40, "energy_budget": 100})
        self.assertIn("あと4種", f)
        self.assertIn("40/100", f)
        d = psp2.done_text("trial", {"stats": {"matches": 300, "kinds": 21,
                                               "energy_used": 750, "energy_budget": 750}})
        self.assertIn("300試合", d)
        self.assertIn("21種", d)
        self.assertIn("750/750", d)
        d2 = psp2.done_text("trial", {"stats": {"matches": 37, "kinds": 15, "below": 15,
                                                "min_count": 12, "energy_used": 100,
                                                "energy_budget": 100,
                                                "stopped_reason": "budget_exhausted"}})
        self.assertIn("予算を使い切りました", d2)
        self.assertIn("100/100", d2)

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

    def test_trial_tier_pricing_rounds_up(self):
        # 予算は上のティアへ切り上げ。750超は超過分を追加ティアで足す
        self.assertEqual(psp2.trial_tiers_for_budget(10), [50])
        self.assertEqual(psp2.trial_tiers_for_budget(50), [50])
        self.assertEqual(psp2.trial_tiers_for_budget(51), [100])
        self.assertEqual(psp2.trial_tiers_for_budget(101), [200])
        self.assertEqual(psp2.trial_tiers_for_budget(750), [750])
        self.assertEqual(psp2.trial_tiers_for_budget(1000), [750, 375])
        self.assertEqual(psp2.trial_tier_text(101), "200ティア")
        # 未設定の間は合計0（price_unsetで断る材料になる）
        self.assertEqual(psp2.trial_price_for_budget(100), (0, [100]))
        self.assertEqual(pricing.compute_psp2_amount("trial", 101)[0], 0)
        with patch.dict(pricing.PRICES, {"psp2_trial_200": 800}):
            amount, rows = pricing.compute_psp2_amount("trial", 101)
            self.assertEqual(amount, 800)
            self.assertIn("200ティア", rows[0][0])
            # 必要なティアが未設定なら、一部だけ設定されていても合計0
            self.assertEqual(pricing.compute_psp2_amount("trial", 1000)[0], 0)
        with patch.dict(pricing.PRICES, {"psp2_trial_750": 2000, "psp2_trial_375": 1200}):
            self.assertEqual(pricing.compute_psp2_amount("trial", 1000)[0], 3200)
        # メニュー表示は設定済みティアの最安値から「〜・予算別」
        with patch.dict(pricing.PRICES, {"psp2_trial_50": 300, "psp2_trial_100": 500}):
            self.assertIn("300円〜・予算別", psp2.menu_option("trial")[0])

    def test_trial_group_parse_and_check(self):
        self.assertEqual(psp2.parse_trial_group(""), ("all", ""))
        self.assertEqual(psp2.parse_trial_group("全部"), ("all", ""))
        self.assertEqual(psp2.parse_trial_group("剛力"), ("gouriki", ""))
        self.assertEqual(psp2.parse_trial_group("印"), ("shirushi", ""))
        self.assertEqual(psp2.parse_trial_group("mind"), ("mind", ""))
        self.assertIsNone(psp2.parse_trial_group("富")[0])   # 富はコインのため対象外
        self.assertEqual(psp2.check_order("trial", "abcd1234", "pw1234", trial_group="mind"), "")
        self.assertIn("系統", psp2.check_order("trial", "abcd1234", "pw1234", trial_group="wealth"))
        self.assertEqual(psp2.trial_group_of({"trial_group": "finesse"}), "finesse")
        self.assertEqual(psp2.trial_group_of({}), "all")
        self.assertEqual(psp2.trial_group_of({"trial_group": "xxx"}), "all")
        # 預かりに系統が保存される
        st = psp2.CredStore(None)
        st.put("RG1", U1, "trial", "abcd1234", "pw1234", energy_budget=100, trial_group="mind")
        self.assertEqual(st.get("RG1")["trial_group"], "mind")
        # 文言に系統・ティア・不足案内が出る
        self.assertIn("ティア", psp2.panel_text())
        self.assertIn("系統", psp2.panel_text())
        q = psp2.queued_text("trial", {"energy_budget": 101, "trial_group": "mind"})
        self.assertIn("心", q)
        self.assertIn("200ティア", q)
        self.assertIn("大開放", psp2.failed_text({"error": "試練大開放が有効ではありませんでした"}))
        self.assertIn("エナジー", psp2.failed_text({"error": "エナジー残高が足りません"}))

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

    def test_pending_paid_and_active_vroad(self):
        st = psp2.CredStore(None)
        st.put("w1", U1, "vroad", "abcd1234", "pw1234")
        self.assertFalse(st.active_vroad("abcd1234"))          # 未払いは「進行中」ではない
        st.mark_paid("w1", "ORDW1")
        self.assertTrue(st.active_vroad("abcd1234"))           # 支払い済み・結果なし＝進行中
        self.assertFalse(st.active_vroad("zzzz9999"))
        self.assertFalse(st.active_vroad(""))
        self.assertEqual([r for r, _c in st.pending_paid()], ["w1"])
        st.set_outcome("w1", {"ok": False, "error": "x"})      # 結果（失敗含む）が出たら進行中ではない
        self.assertFalse(st.active_vroad("abcd1234"))
        self.assertEqual(st.pending_paid(), [])
        st.put("s1", U1, "stone")
        st.mark_paid("s1", "ORDS")
        self.assertEqual([r for r, _c in st.resumable_stone()], ["s1"])   # 既存の再開一覧も同じ土台

    def test_active_trial_and_resumable_trial(self):
        st = psp2.CredStore(None)
        st.put("t1", U1, "trial", "abcd1234", "pw1234")
        self.assertFalse(st.active_trial("abcd1234"))          # 未払いは進行中ではない
        self.assertFalse(st.active_any("abcd1234"))
        st.mark_paid("t1", "ORDT1")
        self.assertTrue(st.active_trial("abcd1234"))
        self.assertTrue(st.active_any("abcd1234"))             # Vロード側からも同じ垢は進行中と見える
        self.assertFalse(st.active_vroad("abcd1234"))
        self.assertEqual([r for r, _c in st.resumable_trial()], ["t1"])
        st.put("v1", U1, "vroad", "wxyz9876", "pw1234")
        st.mark_paid("v1", "ORDV1")
        self.assertTrue(st.active_any("wxyz9876"))             # 周回が進行中なら試練も同じ垢では受けない
        st.set_outcome("t1", {"ok": True})
        self.assertFalse(st.active_trial("abcd1234"))          # 結果が出たら進行中ではない
        self.assertEqual(st.resumable_trial(), [])

    def test_corrupt_store_file_is_preserved(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography が無い環境では暗号化の往復を飛ばす")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "psp2.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{壊れたjson")
            st = psp2.CredStore(path)                          # 読めなくても落ちない
            self.assertIsNone(st.get("none"))
            with open(path + ".corrupt", encoding="utf-8") as f:
                self.assertEqual(f.read(), "{壊れたjson")      # 元の控えが残る（空で上書きして消さない）
            st.put("new", U1, "account")                       # 新しい預かりは通常どおり使える
            self.assertEqual(st.get("new")["menu"], "account")

    def test_result_text_has_psp2_line(self):
        from discord_free import core as C
        text = C.result_text({"result": {"product": "psp2", "ref": "r1", "menu": "vroad"}})
        self.assertIn("プロスピ代行（新）", text)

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

    def test_trial_order_uses_budget_tier(self):
        # 予算101は200ティア料金。ティア未設定の間は断り、設定後はその金額で注文できる
        body = {"menu": "trial", "ref": "psp2trial1", "energy_budget": 101, "trial_group": "mind"}
        r = self.free.shop._call(U1, "post", "/api/psp2/order", body)
        self.assertEqual((r[0], r[1].get("code")), (400, "price_unset"))
        with patch.dict(pricing.PRICES, {"psp2_trial_200": 800}):
            r = self.free.shop._call(U1, "post", "/api/psp2/order", body)
        self.assertEqual(r[0], 200, r[1])
        self.assertEqual(r[1]["amount"], 800)
        o = A._orders[r[1]["order"]]
        self.assertEqual(o["product"]["energy_budget"], 101)
        self.assertEqual(o["product"]["trial_group"], "mind")
        self.assertNotIn("password", repr(o))
        # 予算・系統が不正なら注文を作らない
        with patch.dict(pricing.PRICES, {"psp2_trial_200": 800}):
            for bad in ({**body, "energy_budget": 9}, {**body, "energy_budget": "101"},
                        {**body, "trial_group": "wealth"}, {k: v for k, v in body.items()
                                                            if k != "energy_budget"}):
                self.assertEqual(self.free.shop._call(U1, "post", "/api/psp2/order", bad)[0], 400)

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
            _psp2_announced=set(), _psp2_tasks={}, _psp2_resume_state={},
            dm=AsyncMock(return_value=True), notify=AsyncMock(),
            cfg=SimpleNamespace(owners={OWNER}), give_customer_role=AsyncMock(),
            optional_review_view=AsyncMock(return_value=None),
            psp2_creds=psp2.CredStore(None))
        bot.psp2_run_job = B.FreeBot.psp2_run_job.__get__(bot)
        for name in ("_psp2_start_task", "psp2_resume_pending", "psp2_resume_tick",
                     "psp2_wait_rows", "psp2_wait_text", "psp2_manual_run", "psp2_manual_stop"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        bot.PSP2_RESUME_EVERY = B.FreeBot.PSP2_RESUME_EVERY
        bot.PSP2_RESUME_MAX_ATTEMPTS = B.FreeBot.PSP2_RESUME_MAX_ATTEMPTS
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

    async def test_trial_modal_group_and_tier(self):
        """試練モーダル：予算と系統の欄があり、不正な系統は注文を作らない。確認画面にティアが出る。"""
        from discord_free import bot as B
        fake_bot = SimpleNamespace(psp2_create=AsyncMock())
        modal = B.Psp2Modal(fake_bot, None, "trial")
        self.assertLessEqual(len(modal.children), 5)   # Discord のモーダル上限
        modal.trans_cd._value = "abcd1234"
        modal.password._value = "pw1234"
        modal.energy_budget._value = "101"
        modal.trial_group._value = "富"                # 対象外の系統
        ia = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
        await modal.on_submit(ia)
        msg = str(ia.response.send_message.await_args.args[0])
        self.assertIn("系統", msg)
        fake_bot.psp2_create.assert_not_called()
        modal2 = B.Psp2Modal(fake_bot, None, "trial")
        modal2.trans_cd._value = "abcd1234"
        modal2.password._value = "pw1234"
        modal2.energy_budget._value = "101"
        modal2.trial_group._value = "心"
        ia2 = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
        await modal2.on_submit(ia2)
        msg2 = str(ia2.response.send_message.await_args.args[0])
        self.assertIn("心", msg2)
        self.assertIn("200ティア", msg2)
        self.assertIn("大開放", msg2)
        fake_bot.psp2_create.assert_not_called()       # 確認画面の「次へ」で初めて作る

    async def test_run_job_unknown_menu_does_not_create_account(self):
        """メニューが読めない預かりは、勝手に垢作成へ振り替えない（結果も入れない）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RB1", U1, "bogus")
        bot.psp2_creds.mark_paid("RB1", "ORDB1")
        fake = AsyncMock(return_value={"ok": True, "trans_cd": "wxyz9876", "trans_password": "pw9999"})
        with patch.object(E, "create_account", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDB1", "RB1")
        fake.assert_not_called()
        self.assertIsNone(bot.psp2_creds.get("RB1")["outcome"])
        self.assertTrue(any("メニューが分からない" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_run_job_already_running_sets_no_outcome(self):
        """別の実行が走っているだけなら、この実行の「失敗」として結果を入れない。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RB2", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RB2", "ORDB2")
        fake = AsyncMock(return_value={"ok": False, "code": "already_running", "error": "この注文はもう実行中です。"})
        with patch.object(E, "run_vroad", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDB2", "RB2")
        self.assertIsNone(bot.psp2_creds.get("RB2")["outcome"])
        self.assertFalse(any("失敗" in str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1))

    async def test_run_job_stone_generic_failure_with_progress_stays_pending(self):
        """石垢：経過（資格情報）が保存済みなら、橋渡しが pending を付け損ねた失敗でも確定失敗にしない。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RB3", U1, "stone")
        bot.psp2_creds.mark_paid("RB3", "ORDB3")
        bot.psp2_creds.set_progress("RB3", {"login_id": "L9", "token": "T9", "device_unique_id": "dev9",
                                            "trans_cd": "abcd1234", "trans_password": "pw123456", "energy": 1200})
        fake = AsyncMock(return_value={"ok": False, "error": "作成中にエラー（RuntimeError）。"})
        with patch.object(E, "create_stone", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDB3", "RB3")
        self.assertIsNone(bot.psp2_creds.get("RB3")["outcome"])   # 再開できる形のまま
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("育成中" in t for t in texts))

    async def test_run_job_account_dm_failure_still_stores_outcome_and_warns(self):
        """完了DMが届かなくても結果は保存され（受け取り直せる）、管理者に知らせる。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.dm = AsyncMock(return_value=False)                 # DM が届かない人
        bot.psp2_creds.put("RB4", U1, "account")
        bot.psp2_creds.mark_paid("RB4", "ORDB4")
        fake = AsyncMock(return_value={"ok": True, "trans_cd": "wxyz9876", "trans_password": "pw9999", "energy": None})
        with patch.object(E, "create_account", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDB4", "RB4")
        oc = bot.psp2_creds.get("RB4")["outcome"]
        self.assertTrue(oc["ok"])                              # 結果は先に保存されている
        self.assertTrue(any("DMを送れませんでした" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_create_rejects_duplicate_active_vroad(self):
        """同じ引き継ぎコードの代行が進行中なら、新しい注文は作らない（二重実行の防止）。"""
        from discord_free import bot as B
        bot = self._bot()[1]
        bot.psp2_creds.put("RB5", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RB5", "ORDB5")
        bot.free = SimpleNamespace(unlimited=lambda uid: False, pay_ready=lambda: True,
                                   remember=lambda uid: None,
                                   shop=SimpleNamespace(_call=AsyncMock()))
        bot.psp2_create = B.FreeBot.psp2_create.__get__(bot)
        ia = SimpleNamespace(user=SimpleNamespace(id=U2),
                             response=SimpleNamespace(is_done=lambda: True),
                             followup=SimpleNamespace(send=AsyncMock()))
        await bot.psp2_create(ia, "vroad", "abcd1234", "pw9999")
        msg = str(ia.followup.send.await_args.args[0])
        self.assertIn("代行中", msg)
        bot.free.shop._call.assert_not_called()                # 注文は作られていない

    async def test_tidy_notifies_interrupted_nonstone(self):
        """起動時：石垢以外の中断注文は自動再開せず、管理者に知らせる（放置防止）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_run_job = AsyncMock()
        st = bot.psp2_creds
        st.put("RS9", U1, "vroad", "abcd1234", "pw1234")
        st.mark_paid("RS9", "ORDS9")
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            await B.FreeBot.psp2_tidy(bot)
        bot.psp2_run_job.assert_not_called()
        self.assertTrue(any("中断したままの注文が 1 件" in str(c.args[0]) for c in bot.notify.await_args_list))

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

    async def test_run_job_trial_completes_when_all_items_at_target(self):
        """試練：全アイテム100個以上で初めて完了し、完了DMを送る。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RT1", U1, "trial", "abcd1234", "pw1234", energy_budget=200)
        bot.psp2_creds.mark_paid("RT1", "ORDT1")
        fake = AsyncMock(return_value={"ok": True, "target": 100,
                                       "stats": {"matches": 300, "wins": 200, "kinds": 21},
                                       "counts": {101: 120, 102: 100}})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDT1", "RT1")
        oc = bot.psp2_creds.get("RT1")["outcome"]
        self.assertTrue(oc["ok"])
        self.assertEqual(oc["stats"]["kinds"], 21)
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("完了しました" in t and "21種" in t for t in texts))
        _args, kwargs = fake.await_args
        self.assertIn("on_progress_save", kwargs)              # 経過保存つきで呼ばれる（再開できる形）
        self.assertEqual(kwargs["energy_budget"], 200)         # 注文時の予算が渡る
        self.assertEqual(kwargs["energy_used"], 0)

    async def test_run_job_trial_pending_is_not_completed(self):
        """試練：未達（pending）は結果を入れず、継続中DMだけ送る。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RT2", U1, "trial", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RT2", "ORDT2")
        fake = AsyncMock(return_value={"ok": False, "pending": True, "target": 100, "below": 4,
                                       "error": "全アイテム100個にはまだ届きませんでした。"})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDT2", "RT2")
        self.assertIsNone(bot.psp2_creds.get("RT2")["outcome"])
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("集めています" in t and "あと4種" in t for t in texts))

    async def test_run_job_trial_not_all_open_fails_with_reason(self):
        """試練：大開放が有効でなかった注文は、理由つきで失敗として確定する（再開しても同じため）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RT3", U1, "trial", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RT3", "ORDT3")
        fake = AsyncMock(return_value={"ok": False, "code": "not_all_open", "target": 100,
                                       "error": "試練大開放が有効ではありませんでした。"})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDT3", "RT3")
        oc = bot.psp2_creds.get("RT3")["outcome"]
        self.assertFalse(oc["ok"])
        self.assertIn("大開放", oc["error"])

    async def test_run_job_trial_not_ready_sets_no_outcome(self):
        """試練：実機確認待ち（not_ready）は結果を入れず、管理者に知らせる。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RT4", U1, "trial", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RT4", "ORDT4")
        fake = AsyncMock(return_value={"ok": False, "code": "not_ready",
                                       "error": "試練アイテム周回は実機確認が終わるまで実行できません。"})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDT4", "RT4")
        self.assertIsNone(bot.psp2_creds.get("RT4")["outcome"])
        self.assertTrue(any("エンジン反映待ち" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_create_rejects_duplicate_active_trial(self):
        """同じ引き継ぎコードで試練が進行中なら、Vロード・試練とも新しい注文は作らない。"""
        from discord_free import bot as B
        bot = self._bot()[1]
        bot.psp2_creds.put("RT5", U1, "trial", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RT5", "ORDT5")
        bot.free = SimpleNamespace(unlimited=lambda uid: False, pay_ready=lambda: True,
                                   remember=lambda uid: None,
                                   shop=SimpleNamespace(_call=AsyncMock()))
        bot.psp2_create = B.FreeBot.psp2_create.__get__(bot)
        for menu in ("trial", "vroad"):
            ia = SimpleNamespace(user=SimpleNamespace(id=U2),
                                 response=SimpleNamespace(is_done=lambda: True),
                                 followup=SimpleNamespace(send=AsyncMock()))
            await bot.psp2_create(ia, menu, "abcd1234", "pw9999")
            msg = str(ia.followup.send.await_args.args[0])
            self.assertIn("代行中", msg, menu)
        bot.free.shop._call.assert_not_called()

    async def test_buy_trial_opens_credentials_modal(self):
        """試練を選んだら、引き継ぎ情報のモーダルが出る（menu=trial で作られる）。"""
        from discord_free import bot as B
        bot = SimpleNamespace(is_blocked=lambda uid: False)
        bot.psp2_buy = B.FreeBot.psp2_buy.__get__(bot)
        ia = SimpleNamespace(user=SimpleNamespace(id=U1),
                             response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()))
        await bot.psp2_buy(ia, "trial")
        modal = ia.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, B.Psp2Modal)
        self.assertEqual(modal.menu, "trial")
        self.assertIsNotNone(modal.energy_budget)              # 予算入力欄がある

    async def test_trial_modal_rejects_bad_budget(self):
        """試練モーダルで範囲外・数字でない予算を入れたら、理由を返して注文は作らない。"""
        from discord_free import bot as B
        fake_bot = SimpleNamespace(psp2_create=AsyncMock())
        for bad in ("9", "1001", "abc"):
            modal = B.Psp2Modal(fake_bot, menu="trial")
            modal.trans_cd._value = "abcd1234"
            modal.password._value = "pw1234"
            modal.energy_budget._value = bad
            ia = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
            await modal.on_submit(ia)
            msg = str(ia.response.send_message.await_args.args[0])
            self.assertIn("エナジー予算", msg, bad)
        fake_bot.psp2_create.assert_not_called()
        modal = B.Psp2Modal(fake_bot, menu="trial")
        modal.trans_cd._value = "abcd1234"
        modal.password._value = "pw1234"
        modal.energy_budget._value = ""                  # 空欄 → 既定100で確認画面
        ia = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
        await modal.on_submit(ia)
        msg = str(ia.response.send_message.await_args.args[0])
        self.assertIn("エナジー予算", msg)
        self.assertIn("100", msg)

    async def test_run_job_trial_resume_keeps_used_energy(self):
        """試練：再開時は保存済みの使用エナジーを引き継ぐ（予算がリセットされない）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RT7", U1, "trial", "abcd1234", "pw1234", energy_budget=100)
        bot.psp2_creds.mark_paid("RT7", "ORDT7")
        bot.psp2_creds.set_progress("RT7", {"counts": {101: 50}, "matches": 20,
                                            "energy_budget": 100, "energy_used": 60})
        fake = AsyncMock(return_value={"ok": True, "target": 100, "energy_budget": 100,
                                       "energy_used": 100,
                                       "stats": {"matches": 37, "kinds": 15, "below": 15,
                                                 "min_count": 12, "energy_used": 100,
                                                 "energy_budget": 100,
                                                 "stopped_reason": "budget_exhausted"},
                                       "counts": {101: 80}})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDT7", "RT7")
        _args, kwargs = fake.await_args
        self.assertEqual(kwargs["energy_budget"], 100)
        self.assertEqual(kwargs["energy_used"], 60)
        oc = bot.psp2_creds.get("RT7")["outcome"]
        self.assertTrue(oc["ok"])
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("予算を使い切りました" in t and "100/100" in t for t in texts))

    async def test_tidy_resumes_unfinished_trial(self):
        """起動時：支払い済み・結果なしの試練も拾って再開し、中断扱いの通知には入れない。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_run_job = AsyncMock()
        st = bot.psp2_creds
        st.put("RT6", U1, "trial", "abcd1234", "pw1234")
        st.mark_paid("RT6", "ORDT6")
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            await B.FreeBot.psp2_tidy(bot)
            await asyncio.gather(*bot._psp2_tasks.values())
        bot.psp2_run_job.assert_awaited_once_with("ORDT6", "RT6")
        self.assertFalse(any("中断したままの注文" in str(c.args[0]) for c in bot.notify.await_args_list))

    async def test_periodic_resume_respects_interval_and_cap(self):
        """定期再開：間隔内は再開せず、間隔を空ければ再開し、上限で止めて知らせる。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_run_job = AsyncMock()
        st = bot.psp2_creds
        st.put("RP1", U1, "trial", "abcd1234", "pw1234", energy_budget=100)
        st.mark_paid("RP1", "ORDP1")
        st.put("RP2", U1, "vroad", "abcd1234", "pw1234")   # Vロードは自動再開しない
        st.mark_paid("RP2", "ORDP2")
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            # 前回試行が直近なら再開しない
            bot._psp2_resume_state["RP1"] = {"attempts": 1, "last": time.time(), "notified": False}
            self.assertEqual(await bot.psp2_resume_pending(), 0)
            bot.psp2_run_job.assert_not_called()
            # 間隔を空ければ再開する（試行回数が増える）
            bot._psp2_resume_state["RP1"]["last"] = time.time() - bot.PSP2_RESUME_EVERY - 1
            self.assertEqual(await bot.psp2_resume_pending(), 1)
            await asyncio.gather(*bot._psp2_tasks.values())
            bot.psp2_run_job.assert_awaited_once_with("ORDP1", "RP1")
            self.assertEqual(bot._psp2_resume_state["RP1"]["attempts"], 2)
            # 上限に達したら再開せず、管理者に1回だけ知らせる
            bot._psp2_tasks.clear()
            bot._psp2_resume_state["RP1"] = {"attempts": bot.PSP2_RESUME_MAX_ATTEMPTS,
                                             "last": 0.0, "notified": False}
            self.assertEqual(await bot.psp2_resume_pending(), 0)
            self.assertTrue(any("自動再開を止めました" in str(c.args[0])
                                for c in bot.notify.await_args_list))

    async def test_manual_run_stop_and_wait_list(self):
        """管理導線：作業待ち一覧・手動再実行（二重起動しない）・停止。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_run_job = AsyncMock()
        st = bot.psp2_creds
        st.put("RW1", U1, "trial", "abcd1234", "pw1234", energy_budget=200, trial_group="mind")
        st.mark_paid("RW1", "ORDW1")
        st.set_progress("RW1", {"energy_used": 40})
        st.put("RW2", U1, "account")
        st.mark_paid("RW2", "ORDW2")
        st.set_outcome("RW2", {"ok": True})   # 結果ありは一覧に出ない
        text = await bot.psp2_wait_text()
        self.assertIn("試練アイテム周回", text)
        self.assertIn("心", text)
        self.assertIn("40/200", text)
        self.assertIn("RW1", text)
        self.assertNotIn("abcd1234", text)    # 引き継ぎ情報は一覧に出さない
        with patch.object(E, "available", return_value=True), patch.object(psp2, "live_on", return_value=True):
            msg = await bot.psp2_manual_run("RW1")
            self.assertIn("再実行を始めました", msg)
            await asyncio.gather(*bot._psp2_tasks.values())
            bot.psp2_run_job.assert_awaited_once_with("ORDW1", "RW1")
            # 結果あり・未払い・不明は再実行しない
            self.assertIn("結果が出ています", await bot.psp2_manual_run("RW2"))
            st.put("RW3", U1, "account")
            self.assertIn("入金", await bot.psp2_manual_run("RW3"))
            self.assertIn("見つかりません", await bot.psp2_manual_run("NOPE"))
        with patch.object(E, "stop", return_value=True) as stop:
            self.assertIn("止めます", await bot.psp2_manual_stop("RW1"))
            stop.assert_called_once_with("RW1", "manual")
        with patch.object(E, "stop", return_value=False):
            self.assertIn("自動再開も止めました", await bot.psp2_manual_stop("RW1"))
        self.assertTrue(bot._psp2_resume_state["RW1"]["paused"])   # 定期再開で勝手に再開しない
        # opsreg に登録されている（VPS経由の再実行は二段構え対象）
        from discord_free import opsreg
        self.assertIn("psp2_wait", opsreg.REG)
        self.assertIn("psp2_run", opsreg.REG)
        self.assertIn("psp2_stop", opsreg.REG)
        self.assertTrue(opsreg.REG["psp2_run"].auth_for("vps"))

    async def test_run_job_trial_passes_group(self):
        """試練：注文時の系統がエンジンへ渡り、結果にも残る。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RG9", U1, "trial", "abcd1234", "pw1234",
                           energy_budget=100, trial_group="shirushi")
        bot.psp2_creds.mark_paid("RG9", "ORDG9")
        fake = AsyncMock(return_value={"ok": True, "target": 100, "trial_group": "shirushi",
                                       "stats": {"matches": 20, "kinds": 3, "trial_group": "shirushi",
                                                 "energy_used": 95, "energy_budget": 100},
                                       "counts": {10001: 100, 10002: 100, 10003: 100}})
        with patch.object(E, "run_trial", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDG9", "RG9")
        self.assertEqual(fake.await_args.kwargs["trial_group"], "shirushi")
        self.assertEqual(bot.psp2_creds.get("RG9")["outcome"]["trial_group"], "shirushi")

    async def test_run_job_timeout_keeps_outcome_open(self):
        """上限時間で止めたら結果は確定させず、管理者とお客さんに知らせる。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RTO1", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RTO1", "ORDTO1")
        fake = AsyncMock(return_value={"ok": False, "code": "timeout", "stopped": True,
                                       "reason": "timeout", "error": "上限時間を超えました"})
        with patch.object(E, "run_vroad", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDTO1", "RTO1")
        self.assertIsNone(bot.psp2_creds.get("RTO1")["outcome"])   # 結果は入れない
        self.assertTrue(any("上限時間" in str(c.args[0]) for c in bot.notify.await_args_list))
        texts = [str(c.args[1]) for c in bot.dm.await_args_list if len(c.args) > 1]
        self.assertTrue(any("上限時間" in t for t in texts))

    async def test_run_job_manual_stop_keeps_outcome_open(self):
        """管理者が止めたら失敗で確定させない（再実行できる形で残す）。"""
        from discord_free import psp2_engine as E
        B, bot = self._bot()
        bot.psp2_creds.put("RMS1", U1, "vroad", "abcd1234", "pw1234")
        bot.psp2_creds.mark_paid("RMS1", "ORDMS1")
        fake = AsyncMock(return_value={"ok": False, "stopped": True, "reason": "manual",
                                       "error": "止めました"})
        with patch.object(E, "run_vroad", fake):
            await B.FreeBot.psp2_run_job(bot, "ORDMS1", "RMS1")
        self.assertIsNone(bot.psp2_creds.get("RMS1")["outcome"])


if __name__ == "__main__":
    unittest.main()
