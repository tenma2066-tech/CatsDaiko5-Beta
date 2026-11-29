"""受け取りPOSTの診断（初回の結果は上書きしない・許可した項目だけ・伏せ字と長さの上限）のテスト。偽のPayPayで検証する。"""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

import paypay_gateway as G
from test_paypay_hold import AMOUNT, OK_REPLY, FakePayPay, link_body

CODE = "abcDEF123456"


def rejected(backend="", disp_backend="", title="", desc="", msg="Specific Error with half sheet"):
    err = {"backendResultCode": backend, "displayErrorResponse": {"backendResultCode": disp_backend, "title": title, "description": desc}}
    return {"header": {"resultCode": "S9999", "resultMessage": msg}, "payload": None, "error": err}


class AcceptDiag(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.account = {"uuid": "u", "session_cookie": "c", "login_at": time.time() - 25 * 60}
        self.p = [patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()}),
                  patch.object(G, "_fresh_account", AsyncMock(return_value=self.account))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def run_with(self, fake, coro):
        with patch.object(G.aiohttp, "ClientSession", fake):
            return asyncio.run(coro)

    def row(self, order_id):
        return {h["order_id"]: h for h in G.held_links(open_only=False)}[order_id]

    def raw(self, col):
        with G._ledger() as db:
            return db.execute(f"SELECT {col} FROM links").fetchone()[0]

    def test_internal_code_is_recorded(self):
        reply = rejected(backend="42007011", disp_backend="42007011", title="処理に失敗しました", desc="お手数ですが、再度お試しください")
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(FakePayPay(gets=[link_body(), link_body()], posts=[reply]), G.receive_payment(CODE, AMOUNT, "order-a"))
        self.assertEqual(e.exception.code, "accept_retry")                 # 流れ（エラーの種類）は今までどおり
        h = self.row("order-a")
        f = h["first"]
        self.assertEqual((f["n"], f["http"], f["rc"], f["backend"], f["disp_backend"]), (1, 200, "S9999", "42007011", "42007011"))
        self.assertEqual((f["msg"], f["title"], f["desc"]), ("Specific Error with half sheet", "処理に失敗しました", "お手数ですが、再度お試しください"))
        self.assertEqual(f["login_age_min"], 25)
        self.assertEqual(h["accept_count"], 1)
        self.assertEqual(h["check_status"], "S0000/PENDING")              # 貼ったときの照会は別に持つ
        self.assertEqual(set(f), {"at", "n", "http", "rc", "msg", "backend", "disp_backend", "title", "desc", "login_age_min", "error"})

    def test_description_only_is_masked_and_capped(self):
        desc = ("こちらのリンク https://pay.paypay.ne.jp/" + CODE + " は受け取れません。お問い合わせ 090-1234-5678 / a.b@example.com "
                "参照 AbCdEfGh1234567890xyzQ " + "あ" * 400)
        reply = rejected(backend="", disp_backend="", title="現在ご利用を制限しています\n", desc=desc, msg="")
        with self.assertRaises(G.PayPayError):
            self.run_with(FakePayPay(gets=[link_body(), link_body()], posts=[reply]), G.receive_payment(CODE, AMOUNT, "order-b"))
        f = self.row("order-b")["first"]
        self.assertEqual((f["backend"], f["disp_backend"], f["msg"]), ("", "", ""))
        self.assertEqual(f["title"], "現在ご利用を制限しています")
        self.assertLessEqual(len(f["desc"]), 200)
        for secret in (CODE, "pay.paypay", "090-1234-5678", "example.com", "AbCdEfGh1234567890xyzQ"):
            self.assertNotIn(secret, f["desc"])
        self.assertIn("[リンク]", f["desc"])
        self.assertIn("[番号]", f["desc"])
        stored = self.raw("accept_first") + self.raw("accept_last")
        self.assertNotIn(CODE, stored)                                     # 台帳にもリンクのコードは入らない
        self.assertNotIn("session_cookie", stored)
        self.assertNotIn('"c"', stored)

    def test_first_attempt_survives_retries_and_checks(self):
        first = rejected(backend="42007011", title="処理に失敗しました")
        with self.assertRaises(G.PayPayError):
            self.run_with(FakePayPay(gets=[link_body(), link_body()], posts=[first]), G.receive_payment(CODE, AMOUNT, "order-c"))
        with G._ledger() as db:                                            # 5分たった（再試行の条件そのものは変えない）
            db.execute("UPDATE links SET accept_at=accept_at-?", (G.ACCEPT_RETRY_GAP + 1,))
        second = rejected(backend="P2P_RECEIVER_ABNORMALLY_BLOCKING", title="詐欺にご注意ください")
        with self.assertRaises(G.PayPayError):
            self.run_with(FakePayPay(gets=[link_body(), link_body()], posts=[second]), G.confirm_received(CODE, "order-c", AMOUNT))
        h = self.row("order-c")
        self.assertEqual((h["first"]["n"], h["first"]["backend"]), (1, "42007011"))        # 初回は残る
        self.assertEqual((h["last"]["n"], h["last"]["backend"]), (2, "P2P_RECEIVER_ABNORMALLY_BLOCKING"))
        self.assertEqual(h["accept_count"], 2)
        # 手動で受け取られたあとの照会（GET）でも、初回の記録は変わらない
        self.assertTrue(self.run_with(FakePayPay(gets=[link_body("SUCCESS")], posts=[]), G.confirm_received(CODE, "order-c", AMOUNT)))
        h = self.row("order-c")
        self.assertEqual((h["state"], h["check_status"]), ("paid", "S0000/SUCCESS"))
        self.assertEqual((h["first"]["n"], h["first"]["backend"], h["last"]["n"]), (1, "42007011", 2))

    def test_network_error_and_success_are_counted(self):
        class Boom(FakePayPay):
            def post(self, *a, **k):
                self.post_calls += 1
                raise G.aiohttp.ClientConnectionError("down")
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(Boom(gets=[link_body()], posts=[]), G.receive_payment(CODE, AMOUNT, "order-d"))
        self.assertEqual(e.exception.code, "accept_uncertain")
        f = self.row("order-d")["first"]
        self.assertEqual((f["n"], f["http"], f["error"]), (1, None, "network:ClientConnectionError"))
        # 成功したPOSTは「失敗の記録」に入れない（回数だけ数える）
        self.assertTrue(self.run_with(FakePayPay(gets=[link_body()], posts=[OK_REPLY]), G.receive_payment("zzzYYY987654", AMOUNT, "order-e")))
        with G._ledger() as db:
            r = db.execute("SELECT accept_count, accept_first, accept_last FROM links WHERE order_id='order-e'").fetchone()
        self.assertEqual((r[0], r[1], r[2]), (1, None, None))

    def test_unknown_login_age_and_weird_codes(self):
        self.account.pop("login_at")                                       # 前からの接続：ログイン時刻が分からない
        reply = rejected(backend="<script>" + "x" * 80, disp_backend=42007007, title="パスコードが違います")
        with self.assertRaises(G.PayPayError):
            self.run_with(FakePayPay(gets=[link_body(), link_body()], posts=[reply]), G.receive_payment(CODE, AMOUNT, "order-f"))
        f = self.row("order-f")["first"]
        self.assertIsNone(f["login_age_min"])
        self.assertEqual((f["backend"], f["disp_backend"]), ("?", "42007007"))   # 形の違う値は残さない
        self.assertLess(len(json.dumps(f, ensure_ascii=False)), 1200)

    def test_manual_receive_then_payment_confirmed(self):
        # 手動受け取り：POSTはしない → 管理者がアプリで受け取る → 照会でSUCCESS → 入金確認
        with self.assertRaises(G.PayPayError) as e:
            self.run_with(FakePayPay(gets=[link_body()], posts=[]), G.receive_payment(CODE, AMOUNT, "order-m", manual=True))
        self.assertEqual(e.exception.code, "manual_wait")
        h = self.row("order-m")
        self.assertEqual((h["accept_count"], h["first"], h["check_status"]), (0, None, "S0000/PENDING"))
        fake = FakePayPay(gets=[link_body("SUCCESS")], posts=[])
        self.assertTrue(self.run_with(fake, G.confirm_received(CODE, "order-m", AMOUNT, manual=True)))
        self.assertEqual(fake.post_calls, 0)
        h = self.row("order-m")
        self.assertEqual((h["state"], h["check_status"], h["accept_count"]), ("paid", "S0000/SUCCESS", 0))

    def test_login_time_is_saved_on_login(self):
        saved = {}
        with patch.object(G, "_oauth", AsyncMock(return_value={"kind": "token", "access_token": "x" * 20, "expires_in": 7200,
                                                                  "session_cookie": "c"})), \
             patch.object(G, "_load_account", return_value=None), patch.object(G, "_save_account", side_effect=saved.update):
            asyncio.run(G.begin_login("09012345678", "pw"))
        self.assertAlmostEqual(saved["login_at"], time.time(), delta=5)
        self.assertEqual(G._login_age_min({"login_at": time.time() - 3 * 60}), 3)
        self.assertIsNone(G._login_age_min({}))


if __name__ == "__main__":
    unittest.main()
