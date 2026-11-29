"""モバイルログインの段取り（電話番号→SMS→トークン保存）のテスト。本物のPayPay・ブラウザにはつながない。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import paypay_gateway as G
import paypay_mobile_login as M


class Login(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = []
        self.p = [patch.object(G, "_MOBILE_FILE", Path(self.tmp.name) / "mobile.enc"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_PROXY": "",
                                          "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()}),
                  patch.object(G, "egress", return_value=None),
                  patch.object(G, "set_mobile_account", side_effect=lambda at, rt, du: self.saved.append((at, rt, du))),
                  patch.object(M, "_waf_cookies", return_value={"aws-waf-token": "x"}),
                  patch.object(M, "_new_session", return_value=object())]
        for x in self.p:
            x.start()
        M._PENDING.clear()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        M._PENDING.clear()
        self.tmp.cleanup()

    def test_validation(self):
        for bad in ("123", "abcdefghij", ""):
            with self.assertRaises(M.LoginError) as e:
                M.begin_login(bad, "pw")
            self.assertEqual(e.exception.code, "bad_phone")
        with self.assertRaises(M.LoginError) as e:
            M.begin_login("09012345678", "")
        self.assertEqual(e.exception.code, "bad_password")
        with self.assertRaises(M.LoginError) as e:   # まだ①をやっていない
            M.finish_login("1234")
        self.assertEqual(e.exception.code, "expired")

    def test_otp_flow(self):
        with patch.object(M, "_do_par", return_value=("CV", "uri")), patch.object(M, "_do_authorize"), \
             patch.object(M, "_do_password", return_value={"otp_required": True, "otp_ref": "R", "otp_prefix": "EA"}), \
             patch.object(M, "_trigger_sms") as sms:
            res = M.begin_login("09012345678", "pw")
        self.assertEqual((res["sms_sent"], res["connected"]), (True, False))
        sms.assert_called_once()
        self.assertEqual(M._PENDING["device_uuid"], M._PENDING["device_uuid"])   # 状態が残る
        self.assertTrue(G.UUID_LOOSE_RE.fullmatch(M._PENDING["device_uuid"]))
        self.assertEqual(self.saved, [])   # まだ保存しない（SMS待ち）
        with patch.object(M, "_verify_otp_get_code", return_value="AUTHCODE"), \
             patch.object(M, "_exchange_token", return_value=("ACCESS", "REFRESH")):
            out = M.finish_login("1234")
        self.assertTrue(out["connected"])
        self.assertEqual(len(self.saved), 1)
        self.assertEqual((self.saved[0][0], self.saved[0][1]), ("ACCESS", "REFRESH"))
        self.assertEqual(M._PENDING, {})   # 使い終わったら消す

    def test_no_otp_path(self):
        with patch.object(M, "_do_par", return_value=("CV", "uri")), patch.object(M, "_do_authorize"), \
             patch.object(M, "_do_password", return_value={"otp_required": False, "code": "C"}), \
             patch.object(M, "_exchange_token", return_value=("A2", "R2")):
            res = M.begin_login("09012345678", "pw")
        self.assertEqual((res["connected"], res["sms_sent"]), (True, False))
        self.assertEqual(len(self.saved), 1)
        self.assertEqual((self.saved[0][0], self.saved[0][1]), ("A2", "R2"))
        self.assertTrue(G.UUID_LOOSE_RE.fullmatch(self.saved[0][2]))

    def test_bad_credentials_bubbles_up(self):
        with patch.object(M, "_do_par", return_value=("CV", "uri")), patch.object(M, "_do_authorize"), \
             patch.object(M, "_do_password", side_effect=M.LoginError("bad_credentials", "違います")):
            with self.assertRaises(M.LoginError) as e:
                M.begin_login("09012345678", "pw")
        self.assertEqual(e.exception.code, "bad_credentials")
        self.assertEqual(self.saved, [])

    def test_bad_otp_format(self):
        M._PENDING.update(session=1, cookies={}, headers={}, cv="x", device_uuid="d", otp_info={})
        with self.assertRaises(M.LoginError) as e:
            M.finish_login("xx")
        self.assertEqual(e.exception.code, "bad_otp")


if __name__ == "__main__":
    unittest.main()
