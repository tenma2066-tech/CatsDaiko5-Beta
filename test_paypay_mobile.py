"""モバイル（アプリ）API経由の受け取りのテスト。本物のPayPayには一切つながず、偽の応答で検証する。"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

import app as A
import payments as P
import paypay_gateway as G
from test_paypay_hold import AMOUNT, OK_REPLY, FakePayPay, link_body

CODE = "abcDEF123456"
AT = "eyJ" + "a" * 60
RT = "rt_" + "b" * 60
DU = "b57f484e-893d-3cdb-bf3f-831525685afc"


class MFake(FakePayPay):
    """FakePayPay を (status, body) タプル対応に（401 などを試すため）。"""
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


def refresh_reply(at="new" + "A" * 40, rt="new" + "R" * 40):
    return {"header": {"resultCode": "S0000"}, "payload": {"accessToken": at, "refreshToken": rt}}


def balance_reply(total=5000):
    return {"header": {"resultCode": "S0000"}, "payload": {"walletSummary": {"total": total}}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_MOBILE_FILE", Path(self.tmp.name) / "mobile.enc"),
                  patch.object(G, "_EGRESS_FILE", Path(self.tmp.name) / "egress.enc"),
                  patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_PROXY": "",
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def run_with(self, fake, coro):
        with patch.object(G.aiohttp, "ClientSession", fake):
            return asyncio.run(coro)

    def imp(self, fresh=True):
        G.set_mobile_account(AT, RT, DU)
        if not fresh:   # トークンを「少し前のもの」にして、使う前に更新が走る状態にする
            acc = G.mobile_account()
            G._write_mobile(dict(acc, refreshed_at=time.time() - G.MOBILE_REFRESH_AFTER - 10))


class Storage(Base):
    def test_set_get_clear_and_validation(self):
        self.assertFalse(G.mobile_saved())
        self.assertIsNone(G.mobile_account())
        G.set_mobile_account(AT, RT, DU)
        acc = G.mobile_account()
        self.assertEqual((acc["access_token"], acc["refresh_token"], acc["device_uuid"]), (AT, RT, DU))
        self.assertTrue(G.mobile_saved())
        self.assertNotIn(AT, G._MOBILE_FILE.read_bytes().decode("latin-1"))   # 暗号化して保存
        self.assertEqual(G.mobile_status()["device_tail"], DU[-6:])
        for bad in (("short", RT, DU), (AT, "x", DU), (AT, RT, "not-a-uuid"), (AT, RT, "")):
            with self.assertRaises(G.PayPayError):
                G.set_mobile_account(*bad)
        G.clear_mobile_account()
        self.assertIsNone(G.mobile_account())
        self.assertFalse(G.mobile_status()["connected"])


class TokenLife(Base):
    def test_life_fresh_is_not_expiring(self):
        now = 1_000_000.0
        life = G.mobile_token_life(now, now, now=now)
        self.assertEqual(life["days_left"], G.MOBILE_TOKEN_LIFE_DAYS)
        self.assertFalse(life["expiring"])
        self.assertFalse(life["expired"])
        self.assertEqual(life["expires_at"], int(now + G.MOBILE_TOKEN_LIFE_DAYS * 86400))

    def test_life_near_expiry_warns(self):
        now = 1_000_000.0
        imported = now - (G.MOBILE_TOKEN_LIFE_DAYS - 5) * 86400   # 残り5日
        life = G.mobile_token_life(imported, now=now)
        self.assertEqual(life["days_left"], 5)
        self.assertTrue(life["expiring"])
        self.assertFalse(life["expired"])

    def test_life_expired(self):
        now = 1_000_000.0
        imported = now - (G.MOBILE_TOKEN_LIFE_DAYS + 2) * 86400   # 2日超過
        life = G.mobile_token_life(imported, now=now)
        self.assertEqual(life["days_left"], 0)
        self.assertTrue(life["expiring"])
        self.assertTrue(life["expired"])

    def test_life_uses_refresh_over_import(self):
        # 取り込みは古くても、最近 refresh が通っていれば寿命は延びる（警告しない）
        now = 1_000_000.0
        imported = now - 200 * 86400          # 200日前に取り込み
        refreshed = now - 2 * 86400           # 2日前に更新成功
        life = G.mobile_token_life(imported, refreshed, now=now)
        self.assertEqual(life["days_left"], G.MOBILE_TOKEN_LIFE_DAYS - 2)
        self.assertFalse(life["expiring"])
        self.assertFalse(life["expired"])

    def test_life_falls_back_to_import_when_no_refresh(self):
        now = 1_000_000.0
        life = G.mobile_token_life(now - 86400, 0, now=now)   # 更新時刻が無いときは取り込みを使う
        self.assertEqual(life["days_left"], G.MOBILE_TOKEN_LIFE_DAYS - 1)

    def test_life_empty_when_no_anchor(self):
        self.assertEqual(G.mobile_token_life(0, 0), {})

    def test_status_includes_days_left(self):
        G.set_mobile_account(AT, RT, DU)
        st = G.mobile_status()
        self.assertEqual(st["days_left"], G.MOBILE_TOKEN_LIFE_DAYS)   # 取り込んだ直後
        self.assertFalse(st["expiring"])
        acc = G.mobile_account()
        old = time.time() - (G.MOBILE_TOKEN_LIFE_DAYS - 3) * 86400     # 取り込みも更新も古い＝本当に危ない
        G._write_mobile(dict(acc, imported_at=old, refreshed_at=old))
        st = G.mobile_status()
        self.assertTrue(st["expiring"])
        self.assertLessEqual(st["days_left"], 3)

    def test_status_not_expiring_when_recently_refreshed(self):
        # ユーザー報告のケース：取り込みは90日以上前でも、更新が最近なら警告しない
        G.set_mobile_account(AT, RT, DU)
        acc = G.mobile_account()
        G._write_mobile(dict(acc, imported_at=time.time() - 150 * 86400, refreshed_at=time.time() - 3600))
        st = G.mobile_status()
        self.assertFalse(st["expiring"])
        self.assertFalse(st["expired"])
        self.assertGreater(st["days_left"], G.MOBILE_TOKEN_LIFE_DAYS - 2)


class BalanceHistory(Base):
    def test_balance_ok(self):
        self.imp()
        fake = MFake(gets=[{"header": {"resultCode": "S0000"}, "payload": {"walletSummary": {"total": 7900}}}], posts=[])
        res = self.run_with(fake, G.mobile_balance())
        self.assertEqual((res["ok"], res["balance"]), (True, 7900))

    def test_balance_error(self):
        self.imp()
        fake = MFake(gets=[{"header": {"resultCode": "S5000"}, "payload": None}], posts=[])
        res = self.run_with(fake, G.mobile_balance())
        self.assertFalse(res["ok"])

    def test_recent_payments(self):
        self.imp()
        body = {"header": {"resultCode": "S0000"}, "payload": {"paymentInfoList": [
            {"orderId": "PAY-1", "totalAmount": 300, "orderStatus": "COMPLETED", "completedAt": "2026-11-29T10:00:00+09:00"},
            {"orderId": "PAY-2", "totalAmount": -500, "orderStatus": "RECEIVED", "requestedAt": 1764547200}]}}
        res = self.run_with(MFake(gets=[], posts=[body]), G.mobile_recent_payments(20))
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["items"]), 2)
        self.assertEqual((res["items"][0]["id"], res["items"][0]["amount"]), ("PAY-1", 300))
        self.assertTrue(res["items"][0]["when"])            # 日時（ISO）が入る
        self.assertTrue(res["items"][1]["when"])            # 日時（epoch）も入る

    def test_recent_payments_error(self):
        self.imp()
        res = self.run_with(MFake(gets=[], posts=[{"header": {"resultCode": "S5000"}, "payload": None}]), G.mobile_recent_payments())
        self.assertFalse(res["ok"])
        self.assertEqual(res["items"], [])


class RefreshVerify(Base):
    def test_refresh_updates_token(self):
        self.imp()
        fake = MFake(gets=[], posts=[refresh_reply(at="fresh" + "T" * 40)])
        acc = self.run_with(fake, G._mobile_refresh(G.mobile_account()))
        self.assertEqual(acc["access_token"], "fresh" + "T" * 40)
        self.assertEqual(G.mobile_account()["access_token"], "fresh" + "T" * 40)   # 保存される

    def test_refresh_401_means_login_required(self):
        self.imp()
        fake = MFake(gets=[], posts=[(401, {"header": {"resultCode": "S0001"}})])
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(fake, G._mobile_refresh(G.mobile_account()))
        self.assertEqual(e.exception.code, "mobile_login_required")
        self.assertIn("mobile_login_required", A.RECHECK_WAIT)

    def test_refresh_error_resultcode_means_login_required(self):
        # PayPay 側でログアウト等：HTTP200 でも resultCode が S0000 以外なら、取り込み直しを案内する（「待って」ではない）
        self.imp()
        fake = MFake(gets=[], posts=[(200, {"header": {"resultCode": "S0001"}, "payload": None})])
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(fake, G._mobile_refresh(G.mobile_account()))
        self.assertEqual(e.exception.code, "mobile_login_required")
        self.assertIn("取り込み直して", e.exception.message)

    def test_refresh_5xx_without_code_means_wait(self):
        # 本当の一時不調（5xx・resultCode 取れず）だけは「少し待って」
        self.imp()
        fake = MFake(gets=[], posts=[(503, None)])
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(fake, G._mobile_refresh(G.mobile_account()))
        self.assertEqual(e.exception.code, "mobile_refresh_failed")

    def test_verify_ok_and_fail(self):
        self.imp()
        fake = MFake(gets=[balance_reply(1200)], posts=[refresh_reply()])
        res = self.run_with(fake, G.mobile_verify())
        self.assertEqual((res["ok"], res["balance"]), (True, 1200))
        bad = MFake(gets=[], posts=[(401, {"header": {"resultCode": "S0001"}})])
        res = self.run_with(bad, G.mobile_verify())
        self.assertFalse(res["ok"])


class Receive(Base):
    def post_and_get(self, fake):
        # FakePayPay.post/get は dict をそのまま 200 で返す。(status, body) タプルも扱えるよう StatusResp を使う
        return fake

    def test_mobile_receive_hits_app4_and_pays(self):
        self.imp()
        calls = {"get": [], "post": []}

        class Spy(MFake):
            def get(self, url, *a, **k):
                calls["get"].append(url)
                return super().get(url, *a, **k)
            def post(self, url, *a, **k):
                calls["post"].append(url)
                return super().post(url, *a, **k)
        fake = Spy(gets=[link_body()], posts=[OK_REPLY])
        self.assertTrue(self.run_with(fake, G.receive_payment("https://pay.paypay.ne.jp/" + CODE, AMOUNT, "order-a")))
        self.assertTrue(any("app4.paypay.ne.jp/bff/v2/getP2PLinkInfo" in u for u in calls["get"]))
        self.assertTrue(any("app4.paypay.ne.jp/bff/v2/acceptP2PSendMoneyLink" in u for u in calls["post"]))
        self.assertFalse(any("www.paypay.ne.jp" in u for u in calls["get"] + calls["post"]))   # Web経路は使わない
        with G._ledger() as db:
            self.assertEqual(db.execute("SELECT state FROM links WHERE order_id='order-a'").fetchone()[0], "paid")

    def test_mobile_accept_body_shape(self):
        self.imp()
        fake = MFake(gets=[link_body()], posts=[OK_REPLY])
        self.run_with(fake, G.receive_payment(CODE, AMOUNT, "order-b"))
        body = fake.last_json
        self.assertEqual(set(body), {"requestId", "orderId", "verificationCode", "senderMessageId", "senderChannelUrl"})
        self.assertEqual((body["requestId"], body["verificationCode"]), ("req-1", CODE))
        self.assertNotIn("requestAt", body)            # モバイルは送らない
        self.assertNotIn("client_uuid", body)

    def test_mobile_refresh_runs_when_stale(self):
        self.imp(fresh=False)
        fake = MFake(gets=[link_body()], posts=[refresh_reply(at="z" + "Z" * 40), OK_REPLY])
        self.assertTrue(self.run_with(fake, G.receive_payment(CODE, AMOUNT, "order-c")))
        self.assertEqual(G.mobile_account()["access_token"], "z" + "Z" * 40)

    def test_mobile_s9999_records_and_retries(self):
        self.imp()
        rej = {"header": {"resultCode": "S9999", "resultMessage": "x"}, "payload": None,
               "error": {"backendResultCode": "42007011"}}
        fake = MFake(gets=[link_body(), link_body()], posts=[rej])
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(fake, G.receive_payment(CODE, AMOUNT, "order-d"))
        self.assertEqual(e.exception.code, "accept_retry")
        h = {x["order_id"]: x for x in G.held_links(open_only=False)}["order-d"]
        self.assertEqual(h["first"]["backend"], "42007011")

    def test_web_path_still_used_when_no_mobile(self):
        # モバイル未取り込み → 従来のWeb経路（_fresh_account が web を返す）
        with patch.object(G, "_fresh_account", AsyncMock(return_value={"mode": "web", "uuid": "u", "session_cookie": "c"})):
            calls = []

            class Spy(MFake):
                def get(self, url, *a, **k):
                    calls.append(url)
                    return super().get(url, *a, **k)
            fake = Spy(gets=[link_body()], posts=[OK_REPLY])
            self.assertTrue(self.run_with(fake, G.receive_payment(CODE, AMOUNT, "order-w")))
            self.assertTrue(any("www.paypay.ne.jp/app/v2/p2p-api/getP2PLinkInfo" in u for u in calls))



class AdminImport(Base):
    def setUp(self):
        super().setUp()
        self.q = [patch.object(P, "_FILE", os.path.join(self.tmp.name, "pay_methods.json")),
                  patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True),
                  patch.object(A, "PAYMENTS_ENABLED", True)]
        for x in self.q:
            x.start()
        self.c = A.app.test_client()
        self.post("unlock", passcode="pass-1234")

    def tearDown(self):
        for x in reversed(self.q):
            x.stop()
        super().tearDown()

    def post(self, action, **data):
        self.c.get("/admin")
        with self.c.session_transaction() as s:
            token = s["admin_csrf"]
        return self.c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True).get_data(as_text=True)

    def test_import_connects_but_does_not_enable_auto(self):
        P.set_switches({"paypay": True, "kyash": True}, paypay_manual_on=True)
        self.assertTrue(P.paypay_manual())
        fake = MFake(gets=[balance_reply(900)], posts=[refresh_reply()])
        with patch.object(G.aiohttp, "ClientSession", fake):
            page = self.post("pp_mobile_import", access_token=AT, refresh_token=RT, device_uuid=DU)
        self.assertIn("接続を確認しました", page)
        self.assertIn("自動受け取りをオンにする", page)       # 案内するだけ
        self.assertTrue(P.paypay_manual())                    # 接続しただけでは手動のまま（保留を再処理しない）
        self.assertIsNotNone(G.mobile_account())
        self.assertIn("接続済み", self.c.get("/admin").get_data(as_text=True))

    def test_auto_on_is_a_separate_step(self):
        P.set_switches({"paypay": True, "kyash": True}, paypay_manual_on=True)
        # まだ取り込んでいなければオンにできない
        self.assertIn("先にモバイルのトークンを取り込んでください", self.post("pp_mobile_autoon"))
        self.assertTrue(P.paypay_manual())
        fake = MFake(gets=[balance_reply()], posts=[refresh_reply()])
        with patch.object(G.aiohttp, "ClientSession", fake):
            self.post("pp_mobile_import", access_token=AT, refresh_token=RT, device_uuid=DU)
        self.assertTrue(P.paypay_manual())
        ok = MFake(gets=[balance_reply()], posts=[refresh_reply()])
        with patch.object(G.aiohttp, "ClientSession", ok):
            page = self.post("pp_mobile_autoon")
        self.assertIn("自動受け取りをオンにしました", page)
        self.assertFalse(P.paypay_manual())                   # ここで初めて自動になる

    def test_auto_on_blocked_when_mobile_unreachable(self):
        P.set_switches({"paypay": True, "kyash": True}, paypay_manual_on=True)
        G.set_mobile_account(AT, RT, DU)                       # 取り込みはあるが、確認で落ちる
        bad = MFake(gets=[], posts=[(401, {"header": {"resultCode": "S0001"}})])
        with patch.object(G.aiohttp, "ClientSession", bad):
            page = self.post("pp_mobile_autoon")
        self.assertIn("オンにできません", page)
        self.assertTrue(P.paypay_manual())                    # 落ちたら手動のまま

    def test_import_rejected_when_verify_fails(self):
        bad = MFake(gets=[], posts=[(401, {"header": {"resultCode": "S0001"}})])
        with patch.object(G.aiohttp, "ClientSession", bad):
            page = self.post("pp_mobile_import", access_token=AT, refresh_token=RT, device_uuid=DU)
        self.assertIn("取り込みませんでした", page)
        self.assertIsNone(G.mobile_account())   # 確認に失敗したら保存しない

    def test_missing_fields(self):
        self.assertIn("3つを入れてください", self.post("pp_mobile_import", access_token=AT))


if __name__ == "__main__":
    unittest.main()
