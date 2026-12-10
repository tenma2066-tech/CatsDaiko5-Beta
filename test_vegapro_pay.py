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
        st.set_markup(GID, "nyanko", 50, 100)       # 上乗せを付けても直結では無視される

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
        self.assertEqual(j["amount"], 275)                               # 上乗せなし（直結）
        o = A._orders[j["order"]]
        self.assertEqual(o["pp_account"], "vp:%d" % GID)
        self.assertEqual(o.get("vp_markup"), 0)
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
                patch.object(G, "mobile_saved", return_value=True), \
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
