"""PayPay の通信を「サーバーの追加IP」から出す機能のテスト。
本物の中継スクリプト（deploy/vps/paypay_egress_proxy.py）を起動し、接続元のIPをそのまま返すサーバーで
「指定した送信元IPで外へ出ている」ことを確かめる（127.0.0.1 と 127.0.0.2 を追加IPの代わりに使う）。"""
import asyncio
import base64
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import app as A
import paypay_gateway as G
import paypay_pool

RELAY = Path(__file__).parent / "deploy" / "vps" / "paypay_egress_proxy.py"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class EchoIP:
    """接続元のIPをそのまま返す（＝外から見えるIP）。"""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(5)

    def _run(self, ready):
        asyncio.set_event_loop(self.loop)
        srv = self.loop.run_until_complete(asyncio.start_server(self._h, "0.0.0.0", 0))
        self.port = srv.sockets[0].getsockname()[1]
        ready.set()
        self.loop.run_forever()

    async def _h(self, r, w):
        while (await r.readline()) not in (b"\r\n", b""):
            pass
        ip = w.get_extra_info("peername")[0].encode()
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(ip), ip))
        await w.drain()
        w.close()

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class RelayBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.echo = EchoIP()
        cls.port = free_port()
        env = dict(os.environ, LISTEN="127.0.0.1", PORT=str(cls.port), ALLOW_HOSTS="127.0.0.1",
                   ALLOW_PORTS=str(cls.echo.port), ALLOW_PRIVATE_SOURCE="1")
        cls.proc = subprocess.Popen([sys.executable, str(RELAY)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", cls.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.proc.stdout.close()
        cls.proc.stderr.close()
        cls.echo.stop()

    def raw(self, request: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), 5) as s:
            s.sendall(request)
            return s.recv(200)


class Relay(RelayBase):
    def connect(self, host, port, user=None):
        auth = b""
        if user:
            auth = b"Proxy-Authorization: Basic " + base64.b64encode(f"{user}:x".encode()) + b"\r\n"
        return self.raw(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n".encode() + auth + b"\r\n")

    def test_rules(self):
        self.assertIn(b" 405 ", self.raw(b"GET http://127.0.0.1/ HTTP/1.1\r\n\r\n"))         # CONNECT だけ
        self.assertIn(b" 403 ", self.connect("example.com", self.echo.port, "127.0.0.1"))  # PayPay 以外へはつながない
        self.assertIn(b" 403 ", self.connect("127.0.0.1", 22, "127.0.0.1"))                # 決めたポートだけ
        self.assertIn(b" 407 ", self.connect("127.0.0.1", self.echo.port))                 # 送信元IPの指定が要る
        self.assertIn(b" 407 ", self.connect("127.0.0.1", self.echo.port, "not-an-ip"))
        # サーバーに無いIP → 断る（主のIPで代わりにつながない）
        self.assertIn(b"502 Source IP Not On This Server", self.connect("127.0.0.1", self.echo.port, "10.255.255.1"))
        self.assertIn(b" 200 ", self.connect("127.0.0.1", self.echo.port, "127.0.0.1"))

    def test_relay_module_rules(self):
        sys.path.insert(0, str(RELAY.parent))
        try:
            import paypay_egress_proxy as P
        finally:
            sys.path.pop(0)
        with patch.object(P, "ALLOW_HOSTS", ("paypay.ne.jp", "api.ipify.org")):
            self.assertTrue(P.host_allowed("www.paypay.ne.jp"))
            self.assertTrue(P.host_allowed("paypay.ne.jp."))
            self.assertFalse(P.host_allowed("evilpaypay.ne.jp"))
            self.assertFalse(P.host_allowed("paypay.ne.jp.evil.com"))
        with patch.object(P, "ALLOW_PRIVATE_SOURCE", False):
            ok = "Basic " + base64.b64encode(b"1.1.1.1:x").decode()
            self.assertEqual(P.source_of({"proxy-authorization": ok}), "1.1.1.1")
            self.assertIsNone(P.source_of({"proxy-authorization": "Basic " + base64.b64encode(b"192.168.0.5:x").decode()}))
            self.assertIsNone(P.source_of({"proxy-authorization": "Basic " + base64.b64encode(b"::1:x").decode()}))


class RelayMapping(unittest.TestCase):
    """公開IPがサーバーに直接入っていない（内側のアドレスから出ると公開IPに変わる）ときの探し方。"""
    def setUp(self):
        sys.path.insert(0, str(RELAY.parent))
        try:
            import paypay_egress_proxy as P
        finally:
            sys.path.pop(0)
        self.P = P
        P._map.clear()

    def test_finds_inner_address_and_caches(self):
        P = self.P
        calls = []
        seen = {"10.0.0.5": "203.0.113.1", "10.1.0.7": "203.0.113.2"}

        def observed(a):
            calls.append(a)
            return seen.get(a)
        with patch.object(P, "local_addresses", return_value=[("eth0", "10.0.0.5"), ("eth1", "10.1.0.7")]), \
             patch.object(P, "observed_ip", side_effect=observed), patch.object(P, "bindable", return_value=False):
            self.assertEqual(P.resolve_source("203.0.113.2"), "10.1.0.7")
            self.assertEqual(P.resolve_source("203.0.113.2"), "10.1.0.7")       # 覚えている
            self.assertEqual(calls, ["10.0.0.5", "10.1.0.7"])
            self.assertIsNone(P.resolve_source("198.51.100.9"))                 # どこから出てもそのIPにならない
        with patch.object(P, "bindable", return_value=True):
            self.assertEqual(P.resolve_source("203.0.113.9"), "203.0.113.9")    # サーバーに直接入っている

    def test_local_addresses_skips_docker_and_loopback(self):
        out = ("1: lo    inet 127.0.0.1/8 scope host lo\n2: eth0    inet 10.0.0.5/24 brd 10.0.0.255 scope global eth0\n"
               "3: docker0    inet 192.168.0.1/20 scope global docker0\n4: br-ab12    inet 172.18.0.1/16 scope global br-ab12\n"
               "5: eth1    inet 10.1.0.7/24 scope global eth1\n")
        with patch.object(self.P.subprocess, "run", return_value=type("R", (), {"stdout": out})()):
            self.assertEqual(self.P.local_addresses(), [("eth0", "10.0.0.5"), ("eth1", "10.1.0.7")])


class SourceIP(RelayBase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_EGRESS_FILE", Path(self.tmp.name) / "egress.enc"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.object(G, "_POOL_STATE_FILE", Path(self.tmp.name) / "pool_state.enc"),
                  patch.object(G, "POOL", paypay_pool.Pool()),
                  patch.dict(G._pool_state, {"loaded": False, "saved": None}),
                  patch.object(G, "SOURCE_RELAY", f"127.0.0.1:{self.port}"),
                  patch.object(G, "_SOURCE_ALLOW_PRIVATE", True),
                  patch.object(G, "IP_CHECK_URL", f"http://127.0.0.1:{self.echo.port}/"),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                                          "PAYPAY_PROXY": ""})]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def test_traffic_leaves_from_chosen_ip(self):
        self.assertEqual(asyncio.run(G.egress_ip(via=G.source_ip_proxy("127.0.0.2"))), "127.0.0.2")
        G.set_egress(G.source_ip_proxy("127.0.0.1"))
        self.assertEqual(asyncio.run(G.egress_ip()), "127.0.0.1")
        info = G.egress_info()
        self.assertEqual((info["mode"], info["proxy"]), ("srcip", "127.0.0.1"))

    def test_validation_and_missing_ip(self):
        with patch.object(G, "_SOURCE_ALLOW_PRIVATE", False):
            for bad in ("", "abc", "192.168.0.1", "::1", "203.0.113.10/32"):
                with self.assertRaises(G.PayPayError, msg=bad):
                    G.source_ip_proxy(bad)
            self.assertEqual(G.source_ip_proxy("1.1.1.1"), f"http://1.1.1.1:x@127.0.0.1:{self.port}")
        with self.assertRaises(G.PayPayError) as e:      # サーバーに無いIP → 追加IPの割り当てを案内
            asyncio.run(G.egress_ip(via=G.source_ip_proxy("10.255.255.1")))
        self.assertIn("追加IPを割り当て", e.exception.message)

    def post(self, c, action, **data):
        c.get("/admin")
        with c.session_transaction() as s:
            token = s["admin_csrf"]
        return c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True).get_data(as_text=True)

    def test_admin(self):
        with patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True), \
             patch.object(G, "status", return_value={"connected": True, "ready": True, "expires_at": 0}):
            c = A.app.test_client()
            self.post(c, "unlock", passcode="pass-1234")
            self.assertIn("サーバーの追加IPから出す", c.get("/admin").get_data(as_text=True))
            self.assertIn("IPアドレスの形が正しくありません", self.post(c, "pp_srcip_save", srcip="abc"))
            self.assertIn("追加IPを割り当て", self.post(c, "pp_srcip_save", srcip="10.255.255.1"))
            self.assertIsNone(G.egress())
            # 外から見えるIPが違う → 切り替えない
            with patch.object(G, "egress_ip", side_effect=lambda via=None: asyncio.sleep(0, "9.9.9.9")):
                page = self.post(c, "pp_srcip_save", srcip="127.0.0.1")
            self.assertIn("切り替えませんでした", page)
            self.assertIsNone(G.egress())
            page = self.post(c, "pp_srcip_save", srcip="127.0.0.1")
            self.assertIn("追加IP 127.0.0.1 から出すようにしました", page)
            self.assertIn("サーバーの追加IP：127.0.0.1", c.get("/admin").get_data(as_text=True))
            self.assertIn("追加IP 127.0.0.1", self.post(c, "pp_egress_check"))
            self.assertIn("サーバーから直接（サーバーのIP）に戻しました", self.post(c, "pp_egress_clear"))
            self.assertIsNone(G.egress())


if __name__ == "__main__":
    unittest.main()
