"""🔗 外部サービスとのアカウント連携（paypay_gateway.opa_*・discord_free/opa.py・opsreg の opa_*・admin の UI）のテスト。
ネットには出さない（_opa_call を差し替える）。本物の承認は送らない。"""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

from cryptography.fernet import Fernet

import paypay_gateway as G
from discord_free import opa, opsreg

APIKEY = "a_gB91fJe9j4_zC1y"


def make_link(scopes="direct_debit,get_balance", iss="uber.com", redirect="https://payments.uber.com/resolve/paypay", api=APIKEY):
    claims = {"aud": "paypay.ne.jp", "iss": iss, "redirectUrl": redirect, "scope": scopes, "referenceId": "ref-1"}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    token = "eyJhbGciOiJIUzI1NiJ9." + body + ".sig"
    return f"https://www.paypay.ne.jp/app/opa/user_authorization?apiKey={api}&requestToken={token}"


class Decode(unittest.TestCase):
    def test_decode_url(self):
        info = G.opa_decode(make_link())
        self.assertEqual(info["apiKey"], APIKEY)
        self.assertEqual(info["iss"], "uber.com")
        self.assertEqual(info["scopes"], ["direct_debit", "get_balance"])
        self.assertEqual(info["redirect"], "https://payments.uber.com/resolve/paypay")
        self.assertTrue(info["requestToken"].count(".") == 2)

    def test_decode_bare_token_and_errors(self):
        tok = make_link().split("requestToken=")[1]
        self.assertEqual(G.opa_decode(tok)["scopes"], ["direct_debit", "get_balance"])
        for bad in ("", "https://example.com/nope", "not a link", "a.b"):
            with self.assertRaises(G.PayPayError):
                G.opa_decode(bad)

    def test_fingerprint_is_order_independent(self):
        a = opa.fingerprint({"apiKey": "x", "scopes": ["b", "a"]})
        b = opa.fingerprint({"apiKey": "X", "scopes": ["a", "b"]})
        self.assertEqual(a, b)
        self.assertNotEqual(a, opa.fingerprint({"apiKey": "x", "scopes": ["a"]}))


class Formatting(unittest.TestCase):
    def test_preview_shows_merchant_scopes_warning(self):
        t = opa.preview_text(G.opa_decode(make_link()))
        self.assertIn("uber.com", t)
        self.assertIn("残高から引き落とす", t)       # direct_debit の日本語
        self.assertIn("残高を見る", t)                # get_balance
        self.assertIn("取り消すまで続きます", t)       # 警告
        self.assertIn("payments.uber.com", t)

    def test_list_text(self):
        self.assertIn("ありません", opa.list_text([]))
        t = opa.list_text([{"clientName": "Uber Eats", "scope": "direct_debit,get_balance"}])
        self.assertIn("Uber Eats", t)
        self.assertIn("2個の権限", t)


class _FakeResp:
    def __init__(self, status, body):
        self.status, self._body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self._body

    async def read(self):
        return b""


class _FakeSession:
    """_session() の代わり。POST の (url→(status,body)) を返す。SESSIONS を叩いたら Cookie に sid を入れる（本物と同じ）。"""

    def __init__(self, replies, sid: str = "", get_status: int = 200):
        self.replies = replies
        self.calls = []
        self.gets = []
        self.sid = sid
        self.get_status = get_status
        self.jar = None

    def __call__(self, *a, cookie_jar=None, headers=None, **kw):
        self.jar = cookie_jar
        self.headers = headers or {}
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def post(self, url, params=None, json=None):
        self.calls.append((url, json))
        if url == G.OPA_SESSIONS and self.sid and self.jar is not None:
            self.jar.update_cookies({"openApiSessionId": self.sid})
        status, body = self.replies.get(url, (404, {}))
        return _FakeResp(status, body)

    def get(self, url, params=None, allow_redirects=True):
        self.gets.append(url)
        return _FakeResp(self.get_status, {})


class Authorize(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.acc = {"access_token": "tok", "device_uuid": "duid", "refreshed_at": 0}

    async def test_authorize_accepts_201_and_posts_uppercased_key_and_scope_list(self):
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"},
                                                          "data": {"hasScope": True, "scopeList": ["direct_debit", "get_balance"]}})})
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["direct_debit", "get_balance"], request_token="rt")
        self.assertTrue(r["ok"])                                       # 201 を成功として扱う
        self.assertEqual(r["data"]["scopeList"], ["direct_debit", "get_balance"])
        self.assertEqual(fake.calls[0][0], G.OPA_SESSIONS)            # 先にセッションを作る
        self.assertEqual(fake.calls[1], (G.OPA_AUTHORIZATIONS, {"apiKey": APIKEY.upper(), "scope": ["direct_debit", "get_balance"]}))

    async def test_full_flow_decision_and_redirect_notifies_merchant(self):
        dec_url = G.OPA_SESSIONS + "/SID1/decision"
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {"hasScope": True}}),
                             dec_url: (200, {"resultInfo": {"code": "SUCCESS"},
                                             "data": {"authCode": "AC", "redirectUrl": "https://payments.uber.com/resolve/paypay",
                                                      "redirectParams": {"code": "AC", "state": "S"}}})},
                            sid="SID1")
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        self.assertTrue(r["ok"] and r["decided"] and r["notified"])
        self.assertEqual([c[0] for c in fake.calls], [G.OPA_SESSIONS, G.OPA_AUTHORIZATIONS, dec_url])
        self.assertEqual(fake.calls[2][1], {"decision": "accepted"})       # 承認を送る
        self.assertEqual(fake.gets, ["https://payments.uber.com/resolve/paypay?code=AC&state=S"])   # 相手に戻って知らせる
        for k in ("Authorization", "X-USER-TOKEN", "Device-UUID"):                  # 相手への通信にお店のトークンを乗せない
            self.assertNotIn(k, fake.headers)
        self.assertIsNone(fake.jar)                                                # PayPay の Cookie も持っていかない

    async def test_decision_user_not_found_asks_to_use_the_app(self):
        dec_url = G.OPA_SESSIONS + "/SID1/decision"
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {"hasScope": True}}),
                             dec_url: (404, {"resultInfo": {"code": "USER_NOT_FOUND"}})}, sid="SID1")
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        self.assertFalse(r["ok"])
        self.assertTrue(r["needs_app"])
        self.assertTrue(r["granted"])

    async def test_grant_ok_but_no_decision_is_partial(self):
        # セッションが張れない（リンクが古い）→ 権限は付くが decision できない → ok だが decided=False
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {}})}, sid="")
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        self.assertTrue(r["ok"])
        self.assertFalse(r.get("decided"))
        self.assertNotIn(G.OPA_SESSIONS + "/", str([c[0] for c in fake.calls]))   # decision は呼ばない

    async def test_authorize_without_request_token_skips_session(self):
        fake = _FakeSession({G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {}})})
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"])
        self.assertTrue(r["ok"])
        self.assertEqual([c[0] for c in fake.calls], [G.OPA_AUTHORIZATIONS])

    async def test_authorize_maps_errors_without_raising(self):
        fake = _FakeSession({G.OPA_AUTHORIZATIONS: (404, {"resultInfo": {"code": "OPA_CLIENT_NOT_FOUND"}})})
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"])
        self.assertFalse(r["ok"])
        self.assertIn("連携先が見つかりません", r["reason"])
        r2 = await G.opa_authorize("", ["get_balance"])
        self.assertFalse(r2["ok"])                                     # 空は通信せず弾く

    async def test_list_requires_success(self):
        async def ok(method, url, json_body=None):
            return 200, {"resultInfo": {"code": "SUCCESS"}, "data": {"authorizations": [{"clientName": "Uber"}]}}
        with patch.object(G, "_opa_call", ok):
            self.assertEqual((await G.opa_list())[0]["clientName"], "Uber")
        async def bad(method, url, json_body=None):
            return 401, {"resultInfo": {"code": "UNAUTHORIZED"}}
        with patch.object(G, "_opa_call", bad):
            with self.assertRaises(G.PayPayError):
                await G.opa_list()


class Ops(unittest.IsolatedAsyncioTestCase):
    def _bot(self):
        return SimpleNamespace(settings=SimpleNamespace(get=lambda k, d=None: d))

    async def test_registered_and_kinds(self):
        self.assertEqual(opsreg.REG["opa_link"].kind, "money")          # 承認は二段構え
        self.assertEqual(opsreg.REG["opa_preview"].kind, "view")
        self.assertEqual(opsreg.REG["opa_list"].kind, "view")
        self.assertEqual(opsreg.REG["opa_link"].group, "paypay")

    async def test_preview_op_is_offline(self):
        r = await opsreg.call(self._bot(), "opa_preview", {"url": make_link()}, who=1)
        self.assertTrue(r["ok"])
        self.assertIn("uber.com", r["text"])

    async def test_link_op_requires_two_step(self):
        # 二段構えの設定が無い → money の承認は実行しない（PayPay に通信しない）
        with patch.object(G, "opa_authorize", AsyncMock()) as m:
            r = await opsreg.call(self._bot(), "opa_link",
                                  {"api_key": APIKEY, "scope": "get_balance", "iss": "uber.com"}, who=1)
        self.assertFalse(r["ok"])
        m.assert_not_awaited()

    async def test_link_op_runs_after_auth(self):
        bot = SimpleNamespace(settings=SimpleNamespace(get=lambda k, d=None: d))
        with patch.object(opsreg, "check_args", wraps=opsreg.check_args), \
             patch("discord_free.console.pin_set", return_value=True), \
             patch("discord_free.console.totp_on", return_value=True), \
             patch("discord_free.console.check_auth", return_value=(True, "")), \
             patch.object(G, "opa_authorize", AsyncMock(return_value={"ok": True, "decided": True, "notified": True, "data": {}})) as m:
            r = await opsreg.call(bot, "opa_link", {"api_key": APIKEY, "scope": "direct_debit,get_balance", "iss": "uber.com"},
                                  who=1, pin="0000", code="123456")
        self.assertTrue(r["ok"], r["text"])
        self.assertIn("連携を承認しました", r["text"])
        self.assertEqual(m.await_args.args[0], APIKEY)
        self.assertEqual(m.await_args.args[1], ["direct_debit", "get_balance"])

    async def test_link_op_surfaces_failure(self):
        bot = SimpleNamespace(settings=SimpleNamespace(get=lambda k, d=None: d))
        with patch("discord_free.console.pin_set", return_value=True), \
             patch("discord_free.console.totp_on", return_value=True), \
             patch("discord_free.console.check_auth", return_value=(True, "")), \
             patch.object(G, "opa_authorize", AsyncMock(return_value={"ok": False, "reason": "連携先が見つかりません。"})):
            r = await opsreg.call(bot, "opa_link", {"api_key": "X", "scope": "get_balance"}, who=1, pin="0", code="1")
        self.assertFalse(r["ok"])
        self.assertIn("連携先が見つかりません", r["text"])


class AdminUI(unittest.IsolatedAsyncioTestCase):
    async def test_ppops_has_opa_buttons(self):
        from discord_free import admin
        st = SimpleNamespace(get=lambda k, d=None: d)
        with patch("discord_free.ppops.limits", return_value={"once": 5000, "day": 10000}), \
             patch("discord_free.ppops.scan", return_value={"on": False, "dry": True}):
            v = admin.PPOpsView(st)
        labels = [c.label for c in v.children]
        self.assertIn("🔗 外部サービスと連携", labels)
        self.assertIn("🔗 連携中", labels)
        rows = {}
        for c in v.children:
            rows[c.row] = rows.get(c.row, 0) + 1
        self.assertTrue(all(n <= 5 for n in rows.values()))             # 1段5個まで

    async def test_opa_modal_previews_then_confirm_links(self):
        from discord_free import admin
        st = SimpleNamespace(get=lambda k, d=None: d)
        sent = {}

        async def fake_send(ia, text, **kw):
            sent["text"] = text
            sent["view"] = kw.get("view")
        with patch("discord_free.console.totp_on", return_value=False), \
             patch("discord_free.admin._send", fake_send):
            modal = admin.OpaModal(st)
            modal.url = SimpleNamespace(value=make_link())
            modal.pin = SimpleNamespace(value="0000")
            with patch.object(modal, "auth", return_value=(True, "")):
                ia = SimpleNamespace(user=SimpleNamespace(id=7),
                                     response=SimpleNamespace(send_modal=AsyncMock(), is_done=lambda: False, defer=AsyncMock()),
                                     followup=SimpleNamespace(send=AsyncMock()))
                await modal.on_submit(ia)
        self.assertIn("uber.com", sent["text"])
        self.assertIsInstance(sent["view"], admin.OpaConfirm)
        self.assertEqual(sent["view"].info["apiKey"], APIKEY)

        # 確認ボタン → opa_link を呼ぶ（api_key・scope・iss を渡す）
        conf = sent["view"]
        with patch("discord_free.admin._guard", return_value=True), \
             patch("discord_free.opsreg.call", AsyncMock(return_value={"ok": True, "text": "✅ 連携を承認しました。"})) as m:
            ia2 = SimpleNamespace(user=SimpleNamespace(id=7), client=SimpleNamespace(),
                                  response=SimpleNamespace(edit_message=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
            go = next(c for c in conf.children if c.label.startswith("連携する"))
            await go.callback(ia2)
        args = m.await_args
        self.assertEqual(args.args[1], "opa_link")
        self.assertEqual(args.args[2]["api_key"], APIKEY)
        self.assertEqual(sorted(args.args[2]["scope"].split(",")), ["direct_debit", "get_balance"])


class WebSession(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_WEB_FILE", Path(self.tmp.name) / "web.enc"),
                  patch.dict(os.environ, {"PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()
        self.acc = {"access_token": "tok", "device_uuid": "duid", "refreshed_at": 0}

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_store_and_clear(self):
        self.assertIsNone(G.web_session())
        G.set_web_session({"ppweb": "V1", "token_V2": "x"})
        self.assertEqual(G.web_session()["cookies"]["ppweb"], "V1")
        self.assertTrue(G.web_saved())
        with self.assertRaises(G.PayPayError):
            G.set_web_session({})
        G.clear_web_session()
        self.assertIsNone(G.web_session())

    async def test_cookie_jar_has_cookies(self):
        from yarl import URL
        jar = G._web_cookie_jar({"cookies": {"ppweb": "V1"}})
        got = jar.filter_cookies(URL(G.OPA_BASE))
        self.assertEqual(got["ppweb"].value, "V1")

    async def test_web_verify_uses_check_token(self):
        G.set_web_session({"ppweb": "V1"})
        okfake = _FakeSession({G.OPA_CHECK_TOKEN: (200, {"result": "ok"})})       # ログイン済み
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", okfake):
            self.assertTrue((await G.web_verify())["ok"])
        self.assertEqual(okfake.calls[0][0], G.OPA_CHECK_TOKEN)                   # OPA 一覧ではなく check_token で判定
        ngfake = _FakeSession({G.OPA_CHECK_TOKEN: (401, {})})                     # 本人として認識されない
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", ngfake):
            r = await G.web_verify()
        self.assertFalse(r["ok"])
        self.assertIn("本人として", r["reason"])
        empty = _FakeSession({G.OPA_CHECK_TOKEN: (200, {})})                      # 200 でも中身が空＝未ログイン
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", empty):
            self.assertFalse((await G.web_verify())["ok"])
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", _FakeSession({G.OPA_CHECK_TOKEN: (200, {"r": 1})})):
            self.assertTrue((await G.web_verify(cookies={"ppweb": "X"}))["ok"])    # cookies 直指定（保存前の検証）
        G.clear_web_session()
        self.assertFalse((await G.web_verify())["ok"])                            # 未ログイン（通信しない）

    async def test_authorize_uses_web_cookies_for_the_session(self):
        G.set_web_session({"ppweb": "V1"})
        dec_url = G.OPA_SESSIONS + "/SID1/decision"
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {}}),
                             dec_url: (200, {"resultInfo": {"code": "SUCCESS"}, "data": {}})}, sid="SID1")
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        self.assertTrue(r["ok"] and r["decided"])
        from yarl import URL
        self.assertEqual(fake.jar.filter_cookies(URL(G.OPA_BASE))["ppweb"].value, "V1")   # Web ログインの Cookie で通す


class LoginStore(unittest.TestCase):
    def test_store_saves_web_session_when_mobile_ok(self):
        import discord_free.paypay_login as L
        calls = {}
        import contextlib

        @contextlib.contextmanager
        def _use_account(aid=""):
            yield
        fake_g = SimpleNamespace(
            use_account=_use_account,
            mobile_account=lambda: None,
            set_mobile_account=lambda *a, **k: calls.setdefault("mobile", a),
            mobile_verify=AsyncMock(return_value={"ok": True, "balance": 100}),
            web_verify=AsyncMock(return_value={"ok": True}),
            set_web_session=lambda c: calls.setdefault("web", c),
            clear_web_session=lambda: calls.setdefault("web_cleared", True),
            clear_mobile_account=lambda *a, **k: None, _write_mobile=lambda d: None)
        fake_pay = SimpleNamespace(paypay_billing=lambda: True, set_switches=lambda s: None, switches=lambda: {}, forget=lambda: None)
        out = {"access_token": "a" * 30, "refresh_token": "b" * 30, "device_uuid": "d", "web_cookies": {"ppweb": "V1"}}
        with patch.dict("sys.modules", {"paypay_gateway": fake_g, "payments": fake_pay}):
            res = L.store(out)
        self.assertTrue(res["ok"])
        self.assertTrue(res["web"])
        self.assertEqual(calls["web"], {"ppweb": "V1"})


if __name__ == "__main__":
    unittest.main()


class Notices(unittest.IsolatedAsyncioTestCase):
    async def test_notices_fetch_and_text(self):
        from discord_free import ppops as O
        async def get(path, params):
            return 200, {"header": {"resultCode": "S0000"},
                         "payload": {"notificationList": [{"id": "n1", "title": "メンテのお知らせ", "link": "https://x"},
                                                          {"id": "n2", "link": "https://y", "image": "https://img"}]}}
        with patch.object(O.G, "_mobile_get", side_effect=get):
            rows = await O.notices()
        self.assertEqual(len(rows), 2)
        t = O.notices_text(rows)
        self.assertIn("メンテのお知らせ", t)
        self.assertIn("https://x", t)
        self.assertIn("n2", t)                         # 題名が無いときは id を出す
        self.assertIn("お知らせはありません", O.notices_text([]))

    async def test_notices_op_registered(self):
        self.assertEqual(opsreg.REG["pp_notices"].kind, "view")
        self.assertEqual(opsreg.REG["pp_notices"].group, "paypay")


class LinkCancel(unittest.IsolatedAsyncioTestCase):
    async def _cancel(self, status):
        from discord_free import ppops as O
        calls = []
        async def mget(u, p):
            return 200, {"header": {"resultCode": "S0000"}, "payload": {
                "pendingP2PInfo": {"orderId": "O1", "amount": 500}, "message": {"data": {"status": status}},
                "sender": {"displayName": "me"}}}
        async def post(url, params, body):
            calls.append(url)
            return 200, {"header": {"resultCode": "S0000"}, "payload": {}}
        with patch.object(O, "link_code", return_value="VC"), \
             patch.object(O.G, "_mobile_get", side_effect=mget), \
             patch.object(O.G, "_mobile_post", side_effect=post):
            return await O.link_cancel("https://pay.paypay.ne.jp/xxxx"), calls

    async def test_cancel_allows_held_states_and_blocks_finished(self):
        from discord_free import ppops as O
        for status in ("PENDING", "CREATED", "ON_HOLD", ""):
            _info, calls = await self._cancel(status)
            self.assertEqual(len(calls), 1, status)                 # 保留中・審査保留などは取り消しを試す
        for status in ("COMPLETED", "RECEIVED", "EXPIRED", "CANCELED"):
            with self.assertRaises(O.OpError):
                await self._cancel(status)                          # 終わった状態は断る


class WebLogin(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_WEB_FILE", Path(self.tmp.name) / "web.enc"),
                  patch.dict(os.environ, {"PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode()})]
        for x in self.p:
            x.start()
        self.acc = {"access_token": "mtok", "device_uuid": "duid", "refreshed_at": 0}

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def test_mint_web_password_then_otp(self):
        import tools.mint_paypay_token as M

        class FakeResp:
            def __init__(self, data):
                self._d = data
                self.status_code = 200
                self.headers = {}
                self.cookies = {}
            def json(self):
                return self._d
            @property
            def text(self):
                return json.dumps(self._d)

        class FakeSess:
            def __init__(self):
                self.cookies = []
                self.proxies = {}
                self.posts = []
            def post(self, url, params=None, json=None, headers=None, timeout=None):
                self.posts.append(json)
                if json.get("grant_type") == "password":
                    return FakeResp({"otp_reference_id": "REF1", "otp_prefix": "AB"})   # 数字コードが要る
                return FakeResp({"access_token": "WTOKEN"})            # otp grant → 本人トークン
        fs = FakeSess()
        with patch.object(M, "_waf_cookies", return_value={}), patch.object(M, "requests", type("R", (), {"Session": lambda *a: fs, "utils": None})):
            out = M.mint_web("09012345678", "pw", lambda: "1234")
        self.assertEqual(out["access_token"], "WTOKEN")
        self.assertEqual(fs.posts[0]["grant_type"], "password")
        self.assertNotIn("client_id", fs.posts[0])                       # 本文に client_id は入れない
        self.assertEqual(fs.posts[0]["client_uuid"], fs.posts[1]["client_uuid"])
        self.assertEqual(fs.posts[1]["grant_type"], "otp")
        self.assertEqual(fs.posts[1]["otp"], "1234")
        self.assertEqual(fs.posts[1]["otp_reference_id"], "REF1")
        self.assertEqual(fs.posts[1]["otp_prefix"], "AB")

    def test_mint_web_waf_block_is_distinct(self):
        import tools.mint_paypay_token as M

        class FakeResp:
            status_code = 405
            headers = {}
            cookies = {}
            def json(self):
                raise ValueError("not json")
            text = "<html>blocked</html>"

        class FakeSess:
            cookies = []
            proxies = {}
            def post(self, *a, **k):
                return FakeResp()
        with patch.object(M, "_waf_cookies", return_value={}), patch.object(M, "requests", type("R", (), {"Session": lambda *a: FakeSess(), "utils": None})):
            with self.assertRaises(M.LoginError) as e:
                M.mint_web("09012345678", "pw", lambda: "1234")
        self.assertEqual(e.exception.code, "web_blocked")              # パスワード違いと混同しない

    def test_mint_web_bad_password(self):
        import tools.mint_paypay_token as M

        class FakeResp:
            status_code = 200
            headers = {}
            cookies = {}
            def json(self):
                return {"result_info": {"result_status": "F", "result_message": "NG"}}
            text = "{}"

        class FakeSess:
            cookies = []
            proxies = {}
            def post(self, *a, **k):
                return FakeResp()
        with patch.object(M, "_waf_cookies", return_value={}), patch.object(M, "requests", type("R", (), {"Session": lambda *a: FakeSess(), "utils": None})):
            with self.assertRaises(M.LoginError):
                M.mint_web("09012345678", "pw", lambda: "1234")

    async def test_opa_uses_web_access_token_as_user_token(self):
        G.set_web_session({"ppweb": "V1"}, access_token="WTOKEN")
        dec = G.OPA_SESSIONS + "/SID1/decision"
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {}}),
                             dec: (200, {"resultInfo": {"code": "SUCCESS"}, "data": {}})}, sid="SID1")
        with patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            r = await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        self.assertTrue(r["decided"])
        self.assertEqual(fake.headers.get("X-USER-TOKEN"), "WTOKEN")      # 本人（Web）の token で decision
        self.assertEqual(fake.headers.get("Authorization"), "Bearer WTOKEN")

    def test_weblogin_ops_and_button(self):
        from discord_free import admin
        for name in ("pp_weblogin_start", "pp_weblogin_otp", "pp_weblogin_cancel", "pp_weblogin_state"):
            self.assertIn(name, opsreg.REG)
        self.assertEqual(opsreg.REG["pp_weblogin_start"].kind, "change")
        cids = [getattr(c, "custom_id", "") for c in admin.PayPayView().children]
        self.assertIn("free:adm:pp:weblogin", cids)

    def test_store_web_saves_only_when_verified(self):
        import discord_free.paypay_login as L
        with patch.object(G, "web_verify", AsyncMock(return_value={"ok": True})), \
             patch.object(G, "set_web_session") as setter:
            res = L.store_web({"web_cookies": {"ppweb": "V1"}, "access_token": "WTOKEN"})
        self.assertTrue(res["ok"])
        setter.assert_called_once_with({"ppweb": "V1"}, "WTOKEN")
        with patch.object(G, "web_verify", AsyncMock(return_value={"ok": False, "reason": "x"})), \
             patch.object(G, "set_web_session") as setter2:
            res2 = L.store_web({"web_cookies": {"ppweb": "V1"}, "access_token": "WTOKEN"})
        self.assertFalse(res2["ok"])
        setter2.assert_not_called()                                      # ダメなら保存しない
        self.assertFalse(L.store_web({})["ok"])


class Diag(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.acc = {"access_token": "tok", "device_uuid": "duid", "refreshed_at": 0}

    async def test_opa_diag_records_steps_without_secrets(self):
        dec = G.OPA_SESSIONS + "/SID1/decision"
        fake = _FakeSession({G.OPA_SESSIONS: (200, {"resultInfo": {"code": "SUCCESS"}}),
                             G.OPA_AUTHORIZATIONS: (201, {"resultInfo": {"code": "SUCCESS"}, "data": {"accessToken": "SECRET"}}),
                             dec: (404, {"resultInfo": {"code": "USER_NOT_FOUND", "message": "User not found"}})}, sid="SID1")
        with patch.object(G, "web_session", return_value=None), \
             patch.object(G, "_fresh_mobile", AsyncMock(return_value=self.acc)), patch.object(G, "_session", fake):
            await G.opa_authorize(APIKEY, ["get_balance"], request_token="rt")
        t = G.opa_diag_text()
        for word in ("session", "grant", "decision", "USER_NOT_FOUND", "ウェブログインなし"):
            self.assertIn(word, t)
        self.assertNotIn("SECRET", t)                                   # トークンは出さない
        self.assertIn("opa_diag", opsreg.REG)

    def test_web_diag_text_and_op(self):
        from discord_free import paypay_login
        M = paypay_login._mint_module()                                 # web_diag_text が読むのと同じモジュール
        M.LAST_WEB_DIAG.clear()
        M.LAST_WEB_DIAG.append({"step": "password", "http": 200, "code": "S0001", "msg": "NG", "token": False, "otp": True})
        M.LAST_WEB_DIAG.append({"step": "otp", "http": 200, "code": "", "msg": "", "token": True, "otp": False})
        t = opsreg.web_diag_text()
        self.assertIn("password", t)
        self.assertIn("S0001", t)
        self.assertIn("コード要求", t)
        self.assertIn("トークン取得", t)
        self.assertIn("pp_weblogin_diag", opsreg.REG)

    def test_diag_buttons_present(self):
        from discord_free import admin
        cids = [getattr(c, "custom_id", "") for c in admin.PayPayView().children]
        self.assertIn("free:adm:pp:webdiag", cids)
        with patch("discord_free.ppops.limits", return_value={"once": 1, "day": 1}), \
             patch("discord_free.ppops.scan", return_value={"on": False, "dry": True}):
            labels = [c.label for c in admin.PPOpsView(SimpleNamespace(get=lambda k, d=None: d)).children]
        self.assertIn("🧪 連携診断", labels)


class KyashLogin(unittest.IsolatedAsyncioTestCase):
    def _bot(self):
        return SimpleNamespace(settings=SimpleNamespace(get=lambda k, d=None: d))

    async def test_login_start_verify_then_done(self):
        import kyash_gateway as K
        with patch.object(K, "begin_login", return_value={"verify_required": True}):
            r = await opsreg.call(self._bot(), "ky_login_start", {"email": "a@b.co", "password": "pw"}, who=1)
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["state"], "verify")
        self.assertIn("確認リンク", r["text"])
        with patch.object(K, "finish_login", return_value={"connected": True}):
            r2 = await opsreg.call(self._bot(), "ky_login_verify", {"link": "https://kyash/verify"}, who=1)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["data"]["state"], "done")

    async def test_login_start_immediate_done(self):
        import kyash_gateway as K
        with patch.object(K, "begin_login", return_value={"verify_required": False}):
            r = await opsreg.call(self._bot(), "ky_login_start", {"email": "a@b.co", "password": "pw"}, who=1)
        self.assertEqual(r["data"]["state"], "done")
        self.assertIn("接続しました", r["text"])

    async def test_login_errors_surface(self):
        import kyash_gateway as K
        with patch.object(K, "begin_login", side_effect=K.PayPayError("ky_bad_login", "メールかパスワードが違います。")):
            r = await opsreg.call(self._bot(), "ky_login_start", {"email": "a@b.co", "password": "x"}, who=1)
        self.assertFalse(r["ok"])
        self.assertIn("違います", r["text"])
        with patch.object(K, "finish_login", side_effect=K.PayPayError("ky_bad_verify", "確認リンクを受け付けませんでした。")):
            r2 = await opsreg.call(self._bot(), "ky_login_verify", {"link": "x"}, who=1)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["state"], "verify")                  # 失敗でも確認リンクの再入力に戻れる

    async def test_logout_and_status(self):
        import kyash_gateway as K
        with patch.object(K, "logout") as lg:
            r = await opsreg.call(self._bot(), "ky_logout", who=1)
        lg.assert_called_once()
        self.assertTrue(r["ok"])
        with patch.object(K, "status", return_value={"connected": False}):
            self.assertIn("未接続", (await opsreg.call(self._bot(), "ky_status", who=1))["text"])
        with patch.object(K, "status", return_value={"connected": True, "ready": True, "user_name": "me", "expires_at": 0}):
            self.assertIn("接続あり", (await opsreg.call(self._bot(), "ky_status", who=1))["text"])
        with patch.object(K, "status", return_value={"verify_waiting": True}):
            self.assertIn("確認リンク待ち", (await opsreg.call(self._bot(), "ky_status", who=1))["text"])

    async def test_ops_and_button(self):
        from discord_free import admin
        for name in ("ky_login_start", "ky_login_verify", "ky_logout", "ky_status"):
            self.assertIn(name, opsreg.REG)
        cids = [getattr(c, "custom_id", "") for c in admin.InfoView().children]
        self.assertIn("free:adm:ky:login", cids)
        self.assertIn("free:adm:ky:status", cids)

    async def test_admin_login_shows_modal_or_verify(self):
        import kyash_gateway as K
        from discord_free import admin
        ia = SimpleNamespace(user=SimpleNamespace(id=1), response=SimpleNamespace(send_modal=AsyncMock()))
        with patch.object(K, "status", return_value={"verify_waiting": False}):
            await admin._ky_login(ia)
        self.assertIsInstance(ia.response.send_modal.await_args.args[0], admin.KyLoginModal)


class LinkStatus(unittest.IsolatedAsyncioTestCase):
    async def test_status_detail_redacts_secrets(self):
        from discord_free import ppops as O
        raw = {"payload": {"pendingP2PInfo": {"orderId": "O9", "amount": 500, "isSetPasscode": True},
                           "message": {"data": {"status": "ON_HOLD"}},
                           "sender": {"displayName": "me"},
                           "verificationCode": "SECRETVC", "chatId": "CHAT1",
                           "receiver": {"externalId": "EXTSECRET", "displayName": "aimei"}}}
        async def mget(u, p):
            return 200, {"header": {"resultCode": "S0000"}, **raw}
        with patch.object(O, "link_code", return_value="VC"), patch.object(O.G, "_mobile_get", side_effect=mget):
            text = await O.link_status_detail("https://pay.paypay.ne.jp/x")
        self.assertIn("ON_HOLD", text)
        self.assertIn("O9", text)
        self.assertIn("aimei", text)                       # 相手の表示名は出る
        self.assertNotIn("SECRETVC", text)                 # 確認コードは伏せる
        self.assertNotIn("EXTSECRET", text)                # 相手IDは伏せる
        self.assertNotIn("CHAT1", text)                    # chatId は伏せる
        self.assertIn("pp_link_status", opsreg.REG)

    async def test_status_op_registered_and_view_button(self):
        from discord_free import admin
        self.assertEqual(opsreg.REG["pp_link_status"].kind, "view")
        with patch("discord_free.ppops.limits", return_value={"once": 1, "day": 1}), \
             patch("discord_free.ppops.scan", return_value={"on": False, "dry": True}):
            labels = [c.label for c in admin.PPOpsView(SimpleNamespace(get=lambda k, d=None: d)).children]
        self.assertIn("🔎 送金リンクの状態", labels)


class EmergencyDeals(unittest.IsolatedAsyncioTestCase):
    def _ia(self):
        return SimpleNamespace(user=SimpleNamespace(id=1), client=SimpleNamespace(cfg=SimpleNamespace(owners={1})),
                               response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                                                        is_done=lambda: True),
                               followup=SimpleNamespace(send=AsyncMock()))

    def test_button_and_registered(self):
        from discord_free import admin
        cids = [getattr(c, "custom_id", "") for c in admin.EmergencyView().children]
        self.assertIn("emg:deals", cids)
        self.assertIn("emg_deals", admin.ACTIONS)

    def test_deals_text(self):
        from discord_free import admin
        self.assertIn("ありません", admin._deals_text([]))
        t = admin._deals_text([{"state": "ready", "state_ja": "💴 支払い待ち", "price": 1500,
                                "created": 1796400000, "note": "メモ", "pay_to": "pp-link"}])
        self.assertIn("1,500円", t)
        self.assertIn("pp-link", t)
        self.assertNotIn("code", t.lower())

    async def test_emg_deals_lists_and_reveals(self):
        from discord_free import admin
        rows = [{"id": "D1", "state": "ready", "state_ja": "💴 支払い待ち", "price": 1500,
                 "created": 1796400000, "note": "n", "pay_to": "pp", "has_code": True}]
        sent = {}

        async def fake_send(ia, text, **kw):
            sent["text"] = text
            sent["view"] = kw.get("view")
        with patch.object(admin, "_vps_deals", return_value={"ok": True, "deals": rows}), \
             patch.object(admin, "_send", fake_send), patch.object(admin, "_thinking", AsyncMock()):
            await admin._emg_deals(self._ia())
        self.assertIn("取引", sent["text"])
        self.assertIsInstance(sent["view"], admin.DealsRevealView)
        sel = sent["view"].children[0]
        self.assertEqual([o.value for o in sel.options], ["D1"])
        # 支払い待ちを選ぶ → まず「払いましたか？」の確認（押し間違い防止）
        ia = self._ia()
        ia.response.send_message = AsyncMock()
        with patch.object(admin, "_guard", return_value=True), \
             patch.object(type(sel), "values", new_callable=PropertyMock, return_value=["D1"]):
            await sel.callback(ia)
        conf = ia.response.send_message.await_args.kwargs["view"]
        self.assertIsInstance(conf, admin.DealConfirmView)
        self.assertIn("1,500円", ia.response.send_message.await_args.args[0])
        # 「払った」→ コードが出る
        revealed = {}

        async def fake_send2(ia, text, **kw):
            revealed["text"] = text
        yes = next(c for c in conf.children if c.label.startswith("✅"))
        ia2 = self._ia()
        ia2.response.edit_message = AsyncMock()
        with patch.object(admin, "_vps_deals", return_value={"ok": True, "deal": {"price": 1500, "code": "GOTCODE"}}), \
             patch.object(admin, "_send", fake_send2), patch.object(admin, "_guard", return_value=True):
            await yes.callback(ia2)
        self.assertIn("GOTCODE", revealed["text"])

    async def test_emg_deals_handles_vps_down(self):
        from discord_free import admin
        sent = {}

        async def fake_send(ia, text, **kw):
            sent["text"] = text
        with patch.object(admin, "_vps_deals", side_effect=OSError("boom")), \
             patch.object(admin, "_send", fake_send), patch.object(admin, "_thinking", AsyncMock()):
            await admin._emg_deals(self._ia())
        self.assertIn("届きませんでした", sent["text"])


class SecureLogs(unittest.TestCase):
    def test_secure_logs_rotates_and_locks(self):
        import stat as _st
        from discord_free import console as C
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "logs"
            logs.mkdir()
            big = logs / "app.log"
            big.write_bytes(b"x" * (C.LOG_ROTATE_BYTES + 10))
            small = logs / "console_audit.log"
            small.write_text("a\n")
            os.chmod(big, 0o644)
            os.chmod(small, 0o644)
            with patch.object(C, "LOG_FILE", big), patch.object(C, "AUDIT_FILE", small):
                did = C.secure_logs()
                self.assertIn("rotate:app.log", did)
                self.assertEqual(big.stat().st_size, 0)                                  # 中身を退避して空に
                self.assertEqual((logs / "app.log.1").stat().st_size, C.LOG_ROTATE_BYTES + 10)
                for f in (big, small, logs / "app.log.1"):
                    self.assertEqual(_st.S_IMODE(f.stat().st_mode), 0o600)              # 本人だけ
                self.assertEqual(_st.S_IMODE(logs.stat().st_mode), 0o700)
                small.unlink()
                C.audit(1, "テスト")
                self.assertEqual(_st.S_IMODE(small.stat().st_mode), 0o600)              # 新しく作る監査ログも600

    def test_catalog_marks_password_args(self):
        cat = {o["name"]: o for o in opsreg.catalog()}
        args = {a["name"]: a for a in cat["pp_login_start"]["args"]}
        self.assertTrue(args["password"]["secret"])
        self.assertFalse(args["phone"]["secret"])
