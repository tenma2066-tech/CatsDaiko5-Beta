"""請求リンク方式（お店が請求リンクを作る→お客さんが払う→取引履歴で照合）のテスト。
本物の PayPay にはつながず、偽の応答で検証する。受け取りPOST（S9999）は一切使わない。"""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import admin_ops
import paypay_gateway as G
from test_paypay_hold import FakePayPay

DU = "b57f484e-893d-3cdb-bf3f-831525685afc"


class MFake(FakePayPay):
    """(status, body) タプルも返せる偽 PayPay。"""
    def _resp(self, body):
        st = 200
        if isinstance(body, tuple):
            st, body = body

        class R:
            status = st
            async def json(self, content_type=None):
                return body
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
        return R()


def created(code="abcDEF123456"):
    return {"header": {"resultCode": "S0000"}, "payload": {"link": f"https://pay.paypay.ne.jp/{code}"}}


def history(items, nxt=None):
    p = {"paymentInfoList": items, "hasNextPage": bool(nxt), "nextPageKey": nxt}
    return {"header": {"resultCode": "S0000"}, "payload": p}


def item(order_id, amount, status="COMPLETED"):
    return {"orderId": order_id, "totalAmount": amount, "orderStatus": status}


class Billing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_MOBILE_FILE", Path(self.tmp.name) / "mobile.enc"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_PROXY": "",
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()
        G.set_mobile_account("a" * 40, "b" * 40, DU)   # 期限内のトークン（更新は走らない）

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def run_with(self, fake, coro):
        with patch.object(G.aiohttp, "ClientSession", fake):
            return asyncio.run(coro)

    def test_create_billing_link(self):
        fake = MFake(gets=[], posts=[created("linkABC12345")])
        res = self.run_with(fake, G.create_billing_link(300))
        self.assertEqual(res["code"], "linkABC12345")
        self.assertEqual(res["link"], "https://pay.paypay.ne.jp/linkABC12345")
        self.assertEqual(fake.last_json["amount"], 300)                       # 金額を渡している
        self.assertIn("sessionId", fake.last_json)

    def test_create_link_under_unexpected_key_still_found(self):
        # 未知のキー名でも、応答全体から pay.paypay.ne.jp リンクを拾う
        body = {"header": {"resultCode": "S0000"},
                "payload": {"somethingNew": {"deep": {"shareUri": "https://pay.paypay.ne.jp/weirdKey123456"}}}}
        res = self.run_with(MFake(gets=[], posts=[body]), G.create_billing_link(300))
        self.assertEqual(res["code"], "weirdKey123456")

    def test_create_real_shape_p2pcode_is_qr_url(self):
        # 実機の形：payload.p2pCode に完全なURL（qr.paypay.ne.jp）が入る。そのまま請求リンクにする。
        body = {"header": {"resultCode": "S0000"}, "payload": {
            "p2pCode": "https://qr.paypay.ne.jp/p2p01_UweDe2fjSDutNBF2",
            "sessionId": "b57f484e-893d-3cdb-bf3f-831525685afc",
            "userInfo": {"externalUserId": "x"}, "expiryDate": "2026-12-01T00:00:00Z"}}
        res = self.run_with(MFake(gets=[], posts=[body]), G.create_billing_link(300))
        self.assertEqual(res["link"], "https://qr.paypay.ne.jp/p2p01_UweDe2fjSDutNBF2")
        self.assertEqual(res["code"], "p2p01_UweDe2fjSDutNBF2")

    def test_create_real_shape_p2pcode_with_symbols(self):
        # 実機の形：payload.p2pCode にコードが入り、ハイフン等を含む。sessionId（UUID）は拾わない。
        body = {"header": {"resultCode": "S0000"}, "payload": {
            "p2pCode": "03AB-cd_EF.1234", "sessionId": "b57f484e-893d-3cdb-bf3f-831525685afc",
            "userInfo": {"externalUserId": "x", "displayName": "y"}, "expiryDate": "2026-12-01T00:00:00Z"}}
        res = self.run_with(MFake(gets=[], posts=[body]), G.create_billing_link(300))
        self.assertEqual(res["code"], "03AB-cd_EF.1234")
        self.assertEqual(res["link"], "https://pay.paypay.ne.jp/03AB-cd_EF.1234")

    def test_create_does_not_pick_sessionid(self):
        # p2pCode が無く UUID だけのときは、UUID をコードとして拾わない（キー診断にして止める）
        body = {"header": {"resultCode": "S0000"}, "payload": {"sessionId": "b57f484e-893d-3cdb-bf3f-831525685afc"}}
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(MFake(gets=[], posts=[body]), G.create_billing_link(300))
        self.assertEqual(e.exception.code, "billing_create_failed")

    def test_create_no_link_reports_keys(self):
        # リンクが見つからないときは、応答の項目キー名を添える（値は出さない）
        body = {"header": {"resultCode": "S0000"}, "payload": {"fooId": "x", "barInfo": {"a": 1, "b": 2}}}
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(MFake(gets=[], posts=[body]), G.create_billing_link(300))
        self.assertEqual(e.exception.code, "billing_create_failed")
        self.assertIn("fooId", e.exception.message)
        self.assertIn("barInfo", e.exception.message)

    def test_create_bad_amount_and_failure(self):
        for bad in (0, -5, 2000000, "x"):
            with self.assertRaises(G.PayPayError) as e:
                self.run_with(MFake(gets=[], posts=[]), G.create_billing_link(bad))
            self.assertEqual(e.exception.code, "bad_amount")
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(MFake(gets=[], posts=[{"header": {"resultCode": "S9999"}, "payload": None}]), G.create_billing_link(300))
        self.assertEqual(e.exception.code, "billing_create_failed")

    def test_create_401_means_login_required(self):
        # 401 → トークン更新（refresh POST）→ もう一度 createP2PCode
        fake = MFake(gets=[], posts=[(401, {"header": {"resultCode": "S0001"}}),
                                     {"header": {"resultCode": "S0000"}, "payload": {"accessToken": "new" + "A" * 40, "refreshToken": "new" + "R" * 40}},
                                     created("afterRefresh1")])
        res = self.run_with(fake, G.create_billing_link(300))
        self.assertEqual(res["code"], "afterRefresh1")

    def test_verify_match_success(self):
        fake = MFake(gets=[history([item("OTHER-1", 500), item("PAY-ORDER-12345", 300, "COMPLETED")])], posts=[])
        res = self.run_with(fake, G.verify_by_history("PAY-ORDER-12345", 300))
        self.assertEqual((res["verified"], res["order_id"], res["amount"]), (True, "PAY-ORDER-12345", 300))

    def test_verify_received_negative_amount_ok(self):
        # 受け取りは履歴では -300 のように出ることがある（絶対値で見る）
        fake = MFake(gets=[history([item("PAY-0009", -300, "RECEIVED")])], posts=[])
        self.assertTrue(self.run_with(fake, G.verify_by_history("PAY-0009", 300))["verified"])

    def test_verify_amount_mismatch(self):
        fake = MFake(gets=[history([item("PAY-0009", 250, "COMPLETED")])], posts=[])
        res = self.run_with(fake, G.verify_by_history("PAY-0009", 300))
        self.assertFalse(res["verified"])
        self.assertIn("一致しません", res["reason"])

    def test_verify_status_not_received(self):
        fake = MFake(gets=[history([item("PAY-0009", 300, "PENDING")])], posts=[])
        self.assertFalse(self.run_with(fake, G.verify_by_history("PAY-0009", 300))["verified"])

    def test_verify_paginates_then_not_found(self):
        pages = [history([item("A", 100)], nxt="k2"), history([item("B", 200)], nxt="k3"), history([item("C", 300)])]
        fake = MFake(gets=list(pages), posts=[])
        res = self.run_with(fake, G.verify_by_history("ZZZ-NOPE", 300))
        self.assertFalse(res["verified"])
        self.assertIn("まだ入金が確認できません", res["reason"])
        self.assertEqual(len(fake.gets), 0)                                  # 3ページ全部読んだ

    def test_verify_found_on_later_page(self):
        pages = [history([item("A", 100)], nxt="k2"), history([item("PAY-0007", 300, "SUCCESS")])]
        fake = MFake(gets=list(pages), posts=[])
        self.assertTrue(self.run_with(fake, G.verify_by_history("PAY-0007", 300))["verified"])

    def test_verify_bad_order_number(self):
        res = self.run_with(MFake(gets=[], posts=[]), G.verify_by_history("x", 300))
        self.assertFalse(res["verified"])
        self.assertIn("取引番号の形", res["reason"])

    def test_history_error_is_reported(self):
        fake = MFake(gets=[{"header": {"resultCode": "S5000"}, "payload": None}], posts=[])
        res = self.run_with(fake, G.verify_by_history("PAY-0009", 300))
        self.assertFalse(res["verified"])
        self.assertIn("取引履歴を確認できませんでした", res["reason"])

    def test_no_accept_post_is_ever_sent(self):
        # 請求リンク作成も照合も、受け取りPOST（acceptP2PSendMoneyLink）を呼ばない
        urls = []

        class Spy(MFake):
            def get(self, url, *a, **k):
                urls.append(url)
                return super().get(url, *a, **k)
            def post(self, url, *a, **k):
                urls.append(url)
                return super().post(url, *a, **k)
        self.run_with(Spy(gets=[], posts=[created()]), G.create_billing_link(300))
        self.run_with(Spy(gets=[history([item("PAY-0009", 300)])], posts=[]), G.verify_by_history("PAY-0009", 300))
        self.assertFalse(any("acceptP2PSendMoneyLink" in u for u in urls))
        self.assertTrue(any("createP2PCode" in u for u in urls))
        self.assertTrue(any("getPaymentHistory" in u for u in urls))

    def test_verify_rejects_transactions_older_than_the_link(self):
        # 請求リンクを出す前からあった取引（昔の支払い・返金）の番号は、入金として認めない
        page = history([item("PAY-NEW-00001", 300), item("PAY-OLD-00009", 300), item("PAY-OLDER-0008", 300)])
        seen = {"PAY-OLD-00009", "PAY-OLDER-0008"}
        self.assertTrue(self.run_with(MFake(gets=[page], posts=[]), G.verify_by_history("PAY-NEW-00001", 300, known=seen))["verified"])
        for old in ("PAY-OLD-00009", "PAY-OLDER-0008"):   # 控えに当たった所で止まる（その先は見ない）
            res = self.run_with(MFake(gets=[page], posts=[]), G.verify_by_history(old, 300, known=seen))
            self.assertFalse(res["verified"])
        # 控えが空（履歴が無かった）なら、いまある取引は全部「後から来たもの」
        self.assertTrue(self.run_with(MFake(gets=[page], posts=[]), G.verify_by_history("PAY-OLD-00009", 300, known=set()))["verified"])

    def test_real_paypay_shape(self):
        # 2026-11-30 に本物で確認した形：orderInfo / participantDetails。お店が送った側（P2PSEND）は入金と認めない
        def real(order_id, value, kind="P2PRECEIVE", status="SUCCESS"):
            return {"orderInfo": {"orderId": order_id, "orderType": kind, "orderIdLabel": "取引番号", "historyId": "1", "subOrderId": "1",
                                  "statusInfo": {"orderStatus": status, "label": "受け取り完了"}},
                    "participantDetails": {"amountDetail": {"amount": {"currency": "円", "value": value},
                                                            "dateTime": "2026-11-30T12:00:00Z", "prefix": "+"}}}
        page = history([real("04930000000000000001", 300), real("04930000000000000002", 300, "P2PSEND")])
        ok = self.run_with(MFake(gets=[page], posts=[]), G.verify_by_history("04930000000000000001", 300, known=set()))
        self.assertEqual((ok["verified"], ok["order_id"], ok["amount"]), (True, "04930000000000000001", 300))
        sent = self.run_with(MFake(gets=[page], posts=[]), G.verify_by_history("04930000000000000002", 300, known=set()))
        self.assertFalse(sent["verified"])
        self.assertIn("入金ではありません", sent["reason"])
        self.assertEqual(self.run_with(MFake(gets=[page], posts=[]), G.history_snapshot()),
                         ["04930000000000000001", "04930000000000000002"])
        rows = self.run_with(MFake(gets=[page], posts=[]), G.mobile_recent_payments(20))["items"]
        self.assertEqual([(r["amount"], r["incoming"]) for r in rows], [(300, True), (300, False)])
        self.assertTrue(rows[0]["when"])
        self.assertEqual(G._balance_of({"walletSummary": {"allTotalBalanceInfo": {"balance": 1234, "currency": "JPY"}}}), 1234)

    def test_history_snapshot_lists_ids(self):
        page = history([item("PAY-A-000001", 300), item("PAY-B-000002", 500)])
        self.assertEqual(self.run_with(MFake(gets=[page], posts=[]), G.history_snapshot()), ["PAY-A-000001", "PAY-B-000002"])
        with self.assertRaises(G.PayPayError):
            self.run_with(MFake(gets=[{"header": {"resultCode": "S9999"}}], posts=[]), G.history_snapshot())

    def test_refresh_runs_when_token_is_stale(self):
        acc = G.mobile_account()
        G._write_mobile(dict(acc, refreshed_at=time.time() - G.MOBILE_REFRESH_AFTER - 10))   # 古い → 使う前に更新
        fake = MFake(gets=[], posts=[{"header": {"resultCode": "S0000"}, "payload": {"accessToken": "z" * 44, "refreshToken": "y" * 44}},
                                     created("fresh12345678")])
        res = self.run_with(fake, G.create_billing_link(300))
        self.assertEqual(res["code"], "fresh12345678")
        self.assertEqual(G.mobile_account()["access_token"], "z" * 44)


class BillingLedger(unittest.TestCase):
    """請求式で入金確認できた注文が、台帳（links）に支払い済みとして残り、売上に数えられるか。"""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_DATA_DIR": self.tmp.name,
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def _links(self, order_id):
        with G._ledger() as db:
            return db.execute("SELECT order_id, state, amount, provider FROM links WHERE order_id=?", (order_id,)).fetchall()

    def test_records_paid_row(self):
        G.record_billing_paid("ORD-1", "bill:PAY-TXN-0001", 300)
        rows = self._links("ORD-1")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["state"], rows[0]["amount"], rows[0]["provider"]), ("paid", 300, "paypay"))

    def test_used_by_survives_without_the_order(self):
        # 注文の記録が消えた後でも、台帳で「この取引番号は使用済み」と分かる
        self.assertIsNone(G.billing_used_by("bill:PAY-TXN-0001"))
        G.record_billing_paid("ORD-1", "bill:PAY-TXN-0001", 300)
        self.assertEqual(G.billing_used_by("bill:PAY-TXN-0001", "ORD-2"), "ORD-1")
        self.assertIsNone(G.billing_used_by("bill:PAY-TXN-0001", "ORD-1"))   # 同じ注文のやり直しは可

    def test_idempotent_same_order_and_txn(self):
        G.record_billing_paid("ORD-1", "bill:PAY-TXN-0001", 300)
        G.record_billing_paid("ORD-1", "bill:PAY-TXN-0001", 300)   # 同じ注文・取引番号 → 1行のまま
        self.assertEqual(len(self._links("ORD-1")), 1)

    def test_counted_in_sales(self):
        now = time.time()
        G.history_upsert([{"order_id": "ORD-1", "created": now - 30, "user_id": "u1", "amount": 300, "state": "done",
                           "summary": "請求式の注文", "diag": "billing", "shop": "nyanko", "base": 300,
                           "lines": json.dumps([{"label": "メニューA", "count": 1, "unit": 300}])}])
        before = admin_ops.report(now - 86400, now + 60)["totals"]
        self.assertEqual((before["count"], before["net"]), (0, 0))   # 台帳に無いうちは売上0
        G.record_billing_paid("ORD-1", "bill:PAY-TXN-0001", 300)
        after = admin_ops.report(now - 86400, now + 60)["totals"]
        self.assertEqual((after["count"], after["net"]), (1, 300))   # 記録後は売上に出る

    def test_guards_bad_input(self):
        G.record_billing_paid("", "bill:PAY-TXN-0001", 300)   # 注文IDが空
        G.record_billing_paid("ORD-2", "no", 300)             # コードが短すぎ
        with G._ledger() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) AS c FROM links").fetchone()["c"], 0)


if __name__ == "__main__":
    unittest.main()


class BalanceWithoutPoints(unittest.TestCase):
    def test_points_not_in_balance(self):
        p = {"walletSummary": {"allTotalBalanceInfo": {"balance": 3350}},
             "walletDetail": {"emoneyBalanceInfo": {"balance": 3000}, "prepaidBalanceInfo": {"balance": 200},
                              "totalPayPayPointsInfo": {"balance": 150}}}
        self.assertEqual(G._balance_of(p), 3200)
        from discord_free import admin
        t = admin.balance_text({"balance": 3200, "money": [("PayPay マネー", 3000), ("PayPay マネーライト", 200)],
                                "use": [], "points": [("ポイント", 150)]})
        self.assertIn("残高：3,200円", t)
        self.assertIn("150pt", t)
