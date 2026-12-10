"""① 買い切りメニューの売上を持ち主の PayPay に直結、② 有料プランだけパネルの見た目を変更。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

import app as A
import paypay_gateway as G
import vegapro_store as VS

GID, OTHER, OWNER, PARTNER, U1 = 800000000000000001, 800000000000000002, 333333333333333333, 111111111111111111, 222222222222222222


class Accounts(unittest.TestCase):
    """paypay_gateway のアカウント切り替え（既定＝オーナー・名前つき＝別ファイル）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(G, "_ROOT", Path(self.tmp.name)),
                        patch.object(G, "_MOBILE_FILE", Path(self.tmp.name) / "mobile.enc"),
                        patch.dict(os.environ, {"PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_switch_writes_separate_files(self):
        self.assertEqual(G.active_account(), "")
        G.set_mobile_account("a" * 30, "b" * 30, "b57f484e-893d-3cdb-bf3f-831525685afc")   # owner
        G.set_mobile_account("c" * 30, "d" * 30, "b57f484e-893d-3cdb-bf3f-831525685afc", account="vp:800000000000000001")
        self.assertTrue(G.mobile_saved())
        self.assertTrue(G.mobile_saved("vp:800000000000000001"))
        self.assertIn("vp:800000000000000001", G.connected_accounts())
        self.assertNotIn("vp:999", G.connected_accounts())
        with G.use_account("vp:800000000000000001"):
            self.assertEqual(G.active_account(), "vp:800000000000000001")
            self.assertEqual(G.mobile_account()["access_token"], "c" * 30)
        self.assertEqual(G.mobile_account()["access_token"], "a" * 30)   # 既定はオーナー
        G.clear_mobile_account(account="vp:800000000000000001")
        with G.use_account("vp:800000000000000001"):
            self.assertIsNone(G.mobile_account())                        # 解除後は受取アカウントなし
        self.assertEqual(G.mobile_account()["access_token"], "a" * 30)   # オーナーは残る

    def test_bad_account_id_is_owner(self):
        self.assertEqual(G._norm_account("vp:1"), "vp:1")
        self.assertEqual(G._norm_account("a b"), "")           # 変なIDは既定（オーナー）扱い
        self.assertEqual(G._mobile_file("").name, "mobile.enc")


class DirectOrders(unittest.TestCase):
    """買い切りメニュー＋接続済みなら、注文は pp_account つき・お店の上乗せなし・売上はオーナーに数えない。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(A, "PAYMENTS_ENABLED", True),
            patch.dict(A._orders, {}, clear=True),
            patch.dict(A._jobs, {}, clear=True),
            patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
            patch.object(A, "_RESTART_FILE", os.path.join(self.tmp.name, "rp.json")),
            patch.object(A, "_persist_orders"),
            patch.dict(os.environ, {"PAYPAY_DATA_DIR": self.tmp.name}),
        ]
        for p in self.patches:
            p.start()
        self.c = A.app.test_client()
        st = VS.store()
        st.add(GID, PARTNER, "P")
        st.set_plan(GID, "buy")
        st.set_buy_cart(GID, ["nyanko"])
        st.extend(GID)                              # 買い切り確定（nyanko を購入）
        st.set_markup(GID, "nyanko", 50, 100)       # 直結でも上乗せは付く（B 方式・全額が持ち主へ）

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def run_(self, body):
        return self.c.post("/run", json=body, environ_base={"REMOTE_ADDR": "discord:1"})

    def test_direct_when_connected(self):
        self.assertEqual(VS.pp_direct_account(VS.store().get(GID), "nyanko", GID), "")   # まだ未接続
        VS.store().set_flag(GID, "pp_connected", True)
        self.assertEqual(VS.pp_direct_account(VS.store().get(GID), "nyanko", GID), "vp:%d" % GID)
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        o = A._orders[j["order"]]
        self.assertEqual(o["pp_account"], "vp:%d" % GID)
        self.assertGreater(o.get("vp_markup"), 0)                        # 直結でも上乗せは付く（B 方式）
        self.assertEqual(j["amount"], 275 + o["vp_markup"])               # 基本料金＋上乗せの全額を持ち主へ
        self.assertTrue(any(b["label"] == "サーバー手数料" for b in j["breakdown"]))
        rows = [r for r in A._history_rows() if r["order_id"] == j["order"]]
        self.assertEqual(rows[0]["direct"], 1)                            # オーナーの売上から除く印

    def test_not_bought_menu_is_normal(self):
        st = VS.store()
        st.add(OTHER, PARTNER, "Q")                 # Max プラン・PayPay 接続済みだが買い切りはしていない
        st.set_plan(OTHER, "max")
        st.extend(OTHER)                            # 月額を有効に
        st.set_flag(OTHER, "pp_connected", True)
        st.set_markup(OTHER, "nyanko", 0, 100)
        j = self.c.post("/run", json={"chars": "1-5", "items": ["XP"], "vp": str(OTHER)},
                        environ_base={"REMOTE_ADDR": "discord:9"}).get_json()
        o = A._orders[j["order"]]
        self.assertNotIn("pp_account", o)                                 # にゃんこは買い切りしていない → ふつう（お店・上乗せあり）
        self.assertEqual(o.get("vp_markup"), 100)

    def test_billing_uses_account(self):
        VS.store().set_flag(GID, "pp_connected", True)
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        oid = j["order"]
        with patch.object(A.payments, "paypay_billing", return_value=True), \
                patch.object(A.payments, "switches", return_value={"paypay": True}), \
                patch.object(G, "account_connected", return_value=True), \
                patch.object(G, "history_snapshot", new=AsyncMock(return_value=[])) as snap, \
                patch.object(G, "create_billing_link", new=AsyncMock(return_value={"link": "L", "code": "C"})) as mk:
            r = self.c.post(f"/api/orders/{oid}/billing", environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(snap.call_args.kwargs.get("account"), "vp:%d" % GID)
        self.assertEqual(mk.call_args.kwargs.get("account"), "vp:%d" % GID)

    def test_sendlink_blocked_for_direct(self):
        VS.store().set_flag(GID, "pp_connected", True)
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        r = self.c.post(f"/api/orders/{j['order']}/pay", json={"link": "https://pay.paypay.ne.jp/xxxxxx"},
                        environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual((r.status_code, r.get_json().get("code")), (400, "billing_only"))


class PaidLook(unittest.TestCase):
    def test_is_paid(self):
        self.assertFalse(VS.is_paid({"plan": {"kind": "free"}}))
        self.assertFalse(VS.is_paid({"plan": {"kind": "plus", "until": 0}}))   # 払っていない月額
        import time
        self.assertTrue(VS.is_paid({"plan": {"kind": "plus", "until": time.time() + 999}}))
        self.assertTrue(VS.is_paid({"plan": {"kind": "buy", "games": ["nyanko"]}}))

    def test_set_look_thumb_validates(self):
        tmp = tempfile.TemporaryDirectory()
        with patch.dict(os.environ, {"PAYPAY_DATA_DIR": tmp.name}):
            st = VS.PartnerStore(os.path.join(tmp.name, "v.json"))
            st.add(GID, PARTNER, "P")
            look = st.set_look(GID, "nyanko", title="T", thumb="https://x/a.png")
            self.assertEqual(look["thumb"], "https://x/a.png")
            with self.assertRaises(ValueError):
                st.set_look(GID, "nyanko", thumb="http://x")   # https でない
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


class ReviewFixes1210(DirectOrders):
    """2026-12-10 レビューの指摘（直結まわり）。"""

    def _direct(self):
        VS.store().set_flag(GID, "pp_connected", True)

    def test_owner_coupon_and_sale_not_on_direct(self):
        self._direct()
        code = G.coupon_issue("O1", 30)
        r = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID), "coupon": code})
        self.assertEqual((r.status_code, r.get_json()["code"]), (400, "coupon_invalid"))   # お店のクーポンは使えない
        with patch.object(A.admin_ops, "sale_pct", return_value=20):
            j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        self.assertEqual(j["amount"], 275 + A._orders[j["order"]]["vp_markup"])             # お店のセールも付けない（上乗せは割引前で計算）
        self.assertFalse(any(b.get("sale") for b in j["breakdown"]))

    def test_vp_from_outside_is_not_direct(self):
        self._direct()
        j = self.c.post("/run", json={"chars": "1-5", "items": ["XP"], "vp": str(GID)},
                        environ_base={"REMOTE_ADDR": "203.0.113.5"}).get_json()
        self.assertNotIn("pp_account", A._orders[j["order"]])                                # 外から vp を送っても受取口座は変わらない

    def test_billing_ignores_owner_switch_for_direct(self):
        self._direct()
        oid = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()["order"]
        with patch.object(A.payments, "paypay_billing", return_value=False), \
                patch.object(G, "account_connected", return_value=True), \
                patch.object(G, "history_snapshot", new=AsyncMock(return_value=[])), \
                patch.object(G, "create_billing_link", new=AsyncMock(return_value={"link": "L", "code": "C"})):
            r = self.c.post(f"/api/orders/{oid}/billing", environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual(r.status_code, 200, r.get_json())                                    # お店の受付がオフでも払える
        with patch.object(G, "account_connected", return_value=False):
            r = self.c.post(f"/api/orders/{oid}/billing", environ_base={"REMOTE_ADDR": "discord:1"})
        self.assertEqual(r.get_json()["code"], "pp_unconnected")

    def test_direct_not_in_owner_sales_or_referral(self):
        self._direct()
        st = VS.store()
        st.add(OTHER, U1, "紹介した店")
        st._edit(GID, lambda p: p.update(referrer=str(OTHER), ref_at=0))
        oid = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()["order"]
        A._orders[oid]["state"] = "done"
        G.history_upsert(A._history_rows())
        self.assertEqual(VS.referral_reward(G, OTHER), 0)                                     # 直結の売上に紹介の報酬は付かない
        import admin_ops
        with patch.object(admin_ops, "_db", G._ledger):
            G.record_billing_paid(oid, "bill:T1", 275)
            self.assertEqual(admin_ops.paid_rows(), [])                                       # お店の売上表に出ない
        e = VS.earnings(G, GID)
        self.assertEqual((e["total"], e["count"]), (0, 0))                                    # 直結の上乗せは取り分（出金）に数えない（二重払い防止）


class AccountInherit(Accounts):
    def test_wrappers_inherit_outer_account(self):
        G.set_mobile_account("a" * 30, "b" * 30, "b57f484e-893d-3cdb-bf3f-831525685afc")
        G.set_mobile_account("c" * 30, "d" * 30, "b57f484e-893d-3cdb-bf3f-831525685afc", account="vp:7")
        seen = []

        async def fake_get(url, params):
            seen.append(G.mobile_account()["access_token"])
            return 200, {"header": {"resultCode": "S0000"}, "payload": {}}
        import asyncio
        with patch.object(G, "_mobile_get", side_effect=fake_get):
            with G.use_account("vp:7"):
                asyncio.run(G.mobile_balance_detail())                      # 引数なし＝外で選んだ口座のまま
            asyncio.run(G.mobile_balance_detail())                          # 何も選んでいない＝お店
        self.assertEqual(seen, ["c" * 30, "a" * 30])

    def test_clear_removes_from_connected(self):
        G.set_mobile_account("c" * 30, "d" * 30, "b57f484e-893d-3cdb-bf3f-831525685afc", account="vp:7")
        self.assertIn("vp:7", G.connected_accounts())
        G.clear_mobile_account(account="vp:7")
        self.assertNotIn("vp:7", G.connected_accounts())
        self.assertFalse(G.account_connected("vp:7"))


class LoginFlowAccount(unittest.TestCase):
    def test_give_and_cancel_only_for_own_account(self):
        from discord_free import paypay_login as L
        f = L.Flow(mint=lambda *a: {}, store_fn=lambda *a: {"ok": True})
        f.state, f.account = "sms", "vp:1"
        self.assertFalse(f.give("https://x", ""))       # お店のボタンから、提携サーバーのログインに入れない
        self.assertFalse(f.give("https://x", "vp:2"))   # ほかのサーバーからも入れない
        self.assertFalse(f.cancel(""))
        self.assertTrue(f.mine("vp:1"))
        self.assertTrue(f.give("https://x", "vp:1"))


class FreePrice1210(DirectOrders):
    """2026-12-10 オーナー「買い切りの人はその人にしかお金が入らないから、値段を自由に」：直結のメニューは値下げも上限なしもOK。"""

    def test_discount_and_no_cap_when_direct(self):
        st = VS.store()
        st.set_flag(GID, "pp_connected", True)
        self.assertEqual(st.set_markup(GID, "nyanko", -20, 0), {"pct": -20, "yen": 0})   # 直結なので値下げを保存できる
        j = self.run_({"chars": "1-5", "items": ["XP"], "vp": str(GID)}).get_json()
        o = A._orders[j["order"]]
        self.assertEqual(j["amount"], 275 - 55)                                          # 20%引き
        self.assertTrue(any(b["label"] == "このお店の値引き" for b in j["breakdown"]))
        st.set_markup(GID, "nyanko", 0, -100_000)                                         # 下げすぎても最低1円
        self.assertEqual(st.markup_for(GID, "nyanko", 275), -274)
        st.set_markup(GID, "nyanko", 900, 0)                                              # 上限なしに近い（ふつうは100%まで）
        self.assertEqual(st.markup_for(GID, "nyanko", 100), 900)
        st.set_floor("nyanko", 0, 500)
        st.set_markup(GID, "nyanko", 0, 0)
        self.assertEqual(st.markup_for(GID, "nyanko", 100), 0)                           # TN SHOP の下限は直結には関係ない
        self.assertEqual(o["pp_account"], "vp:%d" % GID)

    def test_not_direct_keeps_rules(self):
        st = VS.store()                                                                   # まだ PayPay 未接続（直結でない）
        self.assertEqual(st.set_markup(GID, "nyanko", -20, -50), {"pct": 0, "yen": 0})   # 値下げは保存されない
        self.assertEqual(st.set_markup(GID, "nyanko", 900, 0)["pct"], VS.PCT_MAX)        # 上限は今までどおり
        from discord_free import vegapro as vp
        with self.assertRaises(ValueError):
            vp.parse_rule("-20%")
        self.assertEqual(vp.parse_rule("-20%", True), (-20, 0))
        self.assertEqual(vp.parse_rule("10%-50", True), (10, -50))
        self.assertEqual(vp.markup_line({"pct": 10, "yen": -50}), "10%-50円")
