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


class Resp:
    def __init__(self, data=None, cookies=None, status=200):
        self._data = data
        self.cookies = cookies or {}
        self.status_code = status
    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class WafService(unittest.TestCase):
    """ブラウザ入りの別コンテナ（waf サービス）を呼ぶところ。本物のブラウザにはつながない。"""

    def test_service_off_when_unset(self):
        with patch.dict(os.environ, {"WAF_SERVICE_URL": ""}, clear=False):
            self.assertEqual(M._waf_via_service(None), {"off": True})

    def test_service_ok_returns_cookies(self):
        posts = []

        def fake_post(url, json=None, headers=None, timeout=None):
            posts.append((url, json, headers))
            return Resp({"ok": True, "cookies": {"aws-waf-token": "T", "Lang": "ja"}})
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099", "WAF_SERVICE_SECRET": "s3cret"}), \
             patch.object(M.requests, "post", side_effect=fake_post):
            out = M._waf_via_service("http://u:p@1.2.3.4:8080")
        self.assertEqual(out["cookies"]["aws-waf-token"], "T")
        self.assertEqual(posts[0][0], "http://waf:8099/waf")
        self.assertEqual(posts[0][1]["proxy"], "http://u:p@1.2.3.4:8080")
        self.assertEqual(posts[0][2]["X-Waf-Secret"], "s3cret")

    def test_service_blocked_vs_unreachable_are_distinct(self):
        cases = {
            # 箱は開いたが token が取れない / token無し → IPが弾かれた見込み
            "waf_blocked": Resp({"ok": False, "reason": "waf_blocked", "cookies": {}}),
            # ブラウザ側の不具合
            "browser:RuntimeError": Resp({"ok": False, "reason": "browser:RuntimeError"}),
        }
        for want, resp in cases.items():
            with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
                 patch.object(M.requests, "post", return_value=resp):
                self.assertEqual(M._waf_via_service(None), {"error": want})
        # ok:true だが token が無い → waf_blocked 扱い
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
             patch.object(M.requests, "post", return_value=Resp({"ok": True, "cookies": {}})):
            self.assertEqual(M._waf_via_service(None), {"error": "waf_blocked"})
        # 403 → forbidden（合言葉ずれ）
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
             patch.object(M.requests, "post", return_value=Resp({"ok": False}, status=403)):
            self.assertEqual(M._waf_via_service(None), {"error": "forbidden"})
        # 箱に繋がらない
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
             patch.object(M.requests, "post", side_effect=OSError("boom")):
            self.assertEqual(M._waf_via_service(None), {"error": "unreachable:OSError"})

    def test_waf_cookies_uses_service_when_browserless_fails(self):
        # 素通り（requests.get）は空 → サービスが返す → それを使う（ローカルの Playwright には触れない）
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099", "PAYPAY_PROXY": ""}), \
             patch.object(M.requests, "get", return_value=Resp(cookies={})), \
             patch.object(M, "_waf_via_service", return_value={"cookies": {"aws-waf-token": "FROM_SVC", "Lang": "ja"}}):
            out = M._waf_cookies(None)
        self.assertEqual(out["aws-waf-token"], "FROM_SVC")

    def test_waf_cookies_service_blocked_raises_ip_message(self):
        # サービスが waf_blocked を返したら、IPが弾かれた旨で止める（開発用 Playwright には落ちない）
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
             patch.object(M.requests, "get", return_value=Resp(cookies={})), \
             patch.object(M, "_waf_via_service", return_value={"error": "waf_blocked"}):
            with self.assertRaises(M.LoginError) as e:
                M._waf_cookies(None)
        self.assertEqual(e.exception.code, "waf_blocked")
        self.assertIn("IP", e.exception.message)

    def test_waf_cookies_service_unreachable_raises_distinct(self):
        with patch.dict(os.environ, {"WAF_SERVICE_URL": "http://waf:8099"}), \
             patch.object(M.requests, "get", return_value=Resp(cookies={})), \
             patch.object(M, "_waf_via_service", return_value={"error": "unreachable:OSError"}):
            with self.assertRaises(M.LoginError) as e:
                M._waf_cookies(None)
        self.assertEqual(e.exception.code, "waf_unreachable")

    def test_waf_cookies_no_service_no_browser_raises(self):
        with patch.dict(os.environ, {"WAF_SERVICE_URL": ""}), \
             patch.object(M.requests, "get", return_value=Resp(cookies={})), \
             patch.object(M, "_waf_via_service", return_value={"off": True}), \
             patch.dict("sys.modules", {"playwright.sync_api": None}):
            with self.assertRaises(M.LoginError) as e:
                M._waf_cookies(None)
        self.assertEqual(e.exception.code, "no_browser")


if __name__ == "__main__":
    unittest.main()
