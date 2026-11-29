"""WAF 突破サービス（waf_service/app.py）のテスト。本物のブラウザにはつながず、_get_waf を差し替える。
標準ライブラリだけで動くことの確認も兼ねる（Flask も gunicorn も要らない）。"""
import importlib.util
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("waf_app", Path(__file__).parent / "waf_service" / "app.py")
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


def post(port, path, body=b"", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def get(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class Service(unittest.TestCase):
    def serve(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def test_health(self):
        port = self.serve()
        st, body = get(port, "/health")
        self.assertEqual((st, body["ok"]), (200, True))

    def test_waf_ok_shapes_cookies(self):
        with patch.object(W, "SECRET", ""), patch.object(W, "_get_waf", return_value={"aws-waf-token": "T"}):
            port = self.serve()
            st, body = post(port, "/waf", json.dumps({"proxy": ""}).encode())
        self.assertEqual(st, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["cookies"]["aws-waf-token"], "T")
        self.assertEqual(body["cookies"]["OA2_last_method"], "mobile")
        self.assertEqual(body["cookies"]["Lang"], "ja")

    def test_waf_blocked_when_no_token(self):
        with patch.object(W, "SECRET", ""), patch.object(W, "_get_waf", return_value={"other": "x"}):
            port = self.serve()
            st, body = post(port, "/waf", b"{}")
        self.assertEqual((st, body["ok"], body["reason"]), (200, False, "waf_blocked"))

    def test_browser_error_is_caught(self):
        with patch.object(W, "SECRET", ""), patch.object(W, "_get_waf", side_effect=RuntimeError("boom")):
            port = self.serve()
            st, body = post(port, "/waf", b"{}")
        self.assertEqual(st, 200)
        self.assertFalse(body["ok"])
        self.assertTrue(body["reason"].startswith("browser:"))

    def test_secret_required_when_set(self):
        with patch.object(W, "SECRET", "topsecret"), patch.object(W, "_get_waf", return_value={"aws-waf-token": "T"}):
            port = self.serve()
            st_bad, _ = post(port, "/waf", b"{}", headers={"X-Waf-Secret": "wrong"})
            st_none, _ = post(port, "/waf", b"{}")
            st_ok, body_ok = post(port, "/waf", b"{}", headers={"X-Waf-Secret": "topsecret"})
        self.assertEqual(st_bad, 403)
        self.assertEqual(st_none, 403)
        self.assertEqual((st_ok, body_ok["ok"]), (200, True))

    def test_unknown_path_404(self):
        port = self.serve()
        self.assertEqual(post(port, "/nope", b"{}")[0], 404)
        self.assertEqual(get(port, "/nope")[0], 404)

    def test_pw_proxy_parsing(self):
        self.assertIsNone(W._pw_proxy(None))
        self.assertIsNone(W._pw_proxy("notaproxy"))
        p = W._pw_proxy("http://user:pass@1.2.3.4:8080")
        self.assertEqual((p["server"], p["username"], p["password"]), ("http://1.2.3.4:8080", "user", "pass"))


if __name__ == "__main__":
    unittest.main()
