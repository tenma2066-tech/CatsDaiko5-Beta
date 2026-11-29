"""PayPay との通信の出口（プロキシ）を変える機能のテスト。
本物の PayPay にはつながない。ローカルに小さなプロキシと「IPを返すサーバー」を立てて、
通信が本当にプロキシを通ること・失敗しても黙って直結に戻らないことを確かめる。"""
import asyncio
import os
import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
from cryptography.fernet import Fernet

import admin_ops
import app as A
import paypay_gateway as G
import paypay_pool


class LocalNet:
    """CONNECT だけを扱う HTTP プロキシ（通った回数を数える）と、"203.0.113.7" を返す IP サーバー。"""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.connects = 0
        self.auth_seen = []
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        ready.wait(5)

    def _run(self, ready):
        asyncio.set_event_loop(self.loop)
        self.ip_srv = self.loop.run_until_complete(asyncio.start_server(self._ip, "127.0.0.1", 0))
        self.px_srv = self.loop.run_until_complete(asyncio.start_server(self._proxy, "127.0.0.1", 0))
        self.ip_port = self.ip_srv.sockets[0].getsockname()[1]
        self.px_port = self.px_srv.sockets[0].getsockname()[1]
        ready.set()
        self.loop.run_forever()

    async def _ip(self, r, w):
        while (await r.readline()) not in (b"\r\n", b""):
            pass
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\nConnection: close\r\n\r\n203.0.113.7")
        await w.drain()
        w.close()

    async def _proxy(self, r, w):
        head = []
        while (line := await r.readline()) not in (b"\r\n", b""):
            head.append(line.decode("latin-1"))
        if not head or not head[0].startswith("CONNECT "):
            w.close()
            return
        self.connects += 1
        self.auth_seen += [h for h in head if h.lower().startswith("proxy-authorization")]
        host, port = head[0].split()[1].rsplit(":", 1)
        ur, uw = await asyncio.open_connection(host, int(port))
        w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await w.drain()

        async def pipe(a, b):
            try:
                while data := await a.read(65536):
                    b.write(data)
                    await b.drain()
            finally:
                b.close()
        await asyncio.gather(pipe(r, uw), pipe(ur, w), return_exceptions=True)

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(G, "_EGRESS_FILE", Path(self.tmp.name) / "egress.enc"),
                  patch.object(G, "_ROOT", Path(self.tmp.name)),
                  patch.object(G, "_POOL_STATE_FILE", Path(self.tmp.name) / "pool_state.enc"),
                  patch.object(G, "POOL", paypay_pool.Pool()),
                  patch.dict(G._pool_state, {"loaded": False, "saved": None}),
                  patch.dict(os.environ, {"RUNTIME_GITHUB_REPO": "", "PAYPAY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                                          "PAYPAY_PROXY": ""})]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()


class Settings(Base):
    def test_normalize_and_mask(self):
        self.assertEqual(G.normalize_proxy(" socks5://u:p@1.2.3.4:1080/ "), "socks5://u:p@1.2.3.4:1080")
        self.assertEqual(G.normalize_proxy("1.2.3.4:8080"), "http://1.2.3.4:8080")
        self.assertEqual(G.normalize_proxy(""), "")
        for bad in ("ftp://1.2.3.4:21", "socks5://1.2.3.4", "http://1.2.3.4:99999", "http://1.2.3.4:80/x", "socks5://:1080"):
            with self.assertRaises(G.PayPayError, msg=bad) as e:
                G.normalize_proxy(bad)
            self.assertEqual(e.exception.code, "bad_proxy")
        self.assertEqual(G.mask_proxy("socks5://user:secret@1.2.3.4:1080"), "socks5://***@1.2.3.4:1080")
        self.assertEqual(G.mask_proxy("http://h.example:8080"), "http://h.example:8080")
        self.assertEqual(G.mask_proxy(None), "")

    def test_saved_encrypted_and_overrides_env(self):
        self.assertIsNone(G.egress())                                  # 既定は直結
        os.environ["PAYPAY_PROXY"] = "http://9.9.9.9:3128"
        self.assertEqual(G.egress(), "http://9.9.9.9:3128")           # 保存が無ければ環境変数
        self.assertEqual(G.set_egress("socks5://user:secret@1.2.3.4:1080"), "socks5://***@1.2.3.4:1080")
        self.assertEqual(G.egress(), "socks5://user:secret@1.2.3.4:1080")
        self.assertNotIn(b"secret", G._EGRESS_FILE.read_bytes())       # パスワードは平文で残さない
        G.set_egress("")                                               # 「直接に戻す」は環境変数より優先
        self.assertIsNone(G.egress())
        self.assertTrue(G.egress_saved())

    def test_unreadable_setting_stops_instead_of_going_direct(self):
        G.set_egress("http://1.2.3.4:3128")
        os.environ["PAYPAY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()   # 鍵が変わった
        with self.assertRaises(G.PayPayError) as e:
            G.egress()
        self.assertEqual(e.exception.code, "egress_unreadable")
        self.assertIn("egress_unreadable", A.RECHECK_WAIT)            # 保留中の注文は止めずに待つ
        with patch.object(G.aiohttp, "ClientSession") as cs, self.assertRaises(G.PayPayError):
            G._session()
        cs.assert_not_called()                                        # 直結で通信しない

    def test_old_additional_ip_setting_means_direct(self):
        # 撤去した「サーバーの追加IPから出す」の保存値が残っていても、直接つなぐ（止まった中継へ行かない）
        G._write_egress_cfg({"proxy": "http://203.0.113.10:x@host.docker.internal:8119", "pool": [], "fallback": True})
        self.assertIsNone(G.egress())
        self.assertEqual(G.egress_info()["mode"], "direct")

    def test_bad_env_is_reported(self):
        os.environ["PAYPAY_PROXY"] = "ftp://x:1"
        with self.assertRaises(G.PayPayError) as e:
            G.egress()
        self.assertEqual(e.exception.code, "egress_unreadable")


class ThroughProxy(Base):
    def setUp(self):
        super().setUp()
        self.net = LocalNet()
        # ローカルの IP サーバーへは https でなく http で（CONNECT トンネルはそのまま通る）
        self.p2 = patch.object(G, "IP_CHECK_URL", f"http://127.0.0.1:{self.net.ip_port}/")
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.net.stop()
        super().tearDown()

    def test_egress_ip_goes_through_proxy(self):
        self.assertEqual(asyncio.run(G.egress_ip()), "203.0.113.7")
        self.assertEqual(self.net.connects, 0)                        # 直結のときはプロキシを通らない
        G.set_egress(f"http://user:pw@127.0.0.1:{self.net.px_port}")
        self.assertEqual(asyncio.run(G.egress_ip()), "203.0.113.7")
        self.assertEqual(self.net.connects, 1)
        self.assertTrue(self.net.auth_seen)                           # ユーザー名・パスワードをプロキシへ渡している

    def test_paypay_calls_use_the_proxy(self):
        G.set_egress(f"http://127.0.0.1:{self.net.px_port}")
        with patch.object(G, "LINK_CHECK_ENDPOINT", f"http://127.0.0.1:{self.net.ip_port}/link"), \
             patch.object(G, "_fresh_account", AsyncMock(return_value={"uuid": "u", "session_cookie": "c"})), \
             patch.object(G, "_LEDGER_FILE", Path(self.tmp.name) / "l.sqlite3"):
            with self.assertRaises(G.PayPayError):                    # 応答は PayPay の形ではないので受け取らない
                asyncio.run(G.receive_payment("abcDEF123456", 100, "order-x"))
        self.assertEqual(self.net.connects, 1)                        # リンク確認がプロキシを通った

    def test_dead_proxy_is_a_network_error_and_never_falls_back(self):
        G.set_egress("socks5://127.0.0.1:1")
        with self.assertRaises(G.PayPayError) as e:
            asyncio.run(G.egress_ip())
        self.assertEqual(e.exception.code, "egress_failed")

        async def get():
            async with G._session(timeout=aiohttp.ClientTimeout(total=5)) as s:
                async with s.get(G.IP_CHECK_URL):
                    pass
        with self.assertRaises(aiohttp.ClientConnectionError):        # 既存の「通信エラー・あとで再確認」に入る
            asyncio.run(get())


class Admin(Base):
    def setUp(self):
        super().setUp()
        self.net = LocalNet()
        self.p2 = patch.object(G, "IP_CHECK_URL", f"http://127.0.0.1:{self.net.ip_port}/")
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.net.stop()
        super().tearDown()

    def post(self, c, action, **data):
        c.get("/admin")
        with c.session_transaction() as s:
            token = s["admin_csrf"]
        return c.post("/admin", data=dict(data, csrf=token, action=action), follow_redirects=True).get_data(as_text=True)

    def test_admin_save_check_clear(self):
        with patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True), \
             patch.object(G, "status", return_value={"connected": True, "ready": True, "expires_at": 0}):
            c = A.app.test_client()
            self.post(c, "unlock", passcode="pass-1234")
            self.assertIn("サーバーから直接", c.get("/admin").get_data(as_text=True))
            page = self.post(c, "pp_egress_save", proxy="ftp://nope:1")
            self.assertIn("http:// ・ https://", page)
            self.assertIsNone(G.egress())
            page = self.post(c, "pp_egress_save", proxy="socks5://127.0.0.1:1")   # つながらないプロキシは保存しない
            self.assertIn("つながりません", page)
            self.assertIsNone(G.egress())
            page = self.post(c, "pp_egress_save", proxy=f"http://alice:topsecret@127.0.0.1:{self.net.px_port}")
            self.assertIn("203.0.113.7", page)
            self.assertIn(f"決めたプロキシ：http://***@127.0.0.1:{self.net.px_port}", page)
            self.assertNotIn("topsecret", page)
            self.assertIn("203.0.113.7", self.post(c, "pp_egress_check"))
            page = self.post(c, "pp_egress_clear")
            self.assertIn("サーバーから直接（サーバーのIP）に戻しました", page)
            self.assertIsNone(G.egress())
        log = admin_ops.action_log(50)
        self.assertTrue(any(r.get("action") == "pp_egress_save" for r in log), log[:3])
        self.assertNotIn("topsecret", repr(log))                     # 操作の記録にもパスワードを残さない


class PoolUnit(unittest.TestCase):
    def test_parse_list(self):
        text = "# free list\n1.2.3.4:1080\n\n1.2.3.4:1080\nsocks5://u:p@5.6.7.8:1081\nnot a proxy\nftp://x:1\n9.9.9.9:99999\n  8.8.8.8:3128  extra\n"
        entries, bad = paypay_pool.parse_list(text, G.normalize_proxy)
        self.assertEqual(entries, ["1.2.3.4:1080", "socks5://u:p@5.6.7.8:1081", "8.8.8.8:3128"])
        self.assertEqual(bad, 3)
        self.assertEqual(paypay_pool.candidates("1.2.3.4:1080"), ["socks5://1.2.3.4:1080", "http://1.2.3.4:1080"])
        self.assertEqual(paypay_pool.candidates("http://h:1"), ["http://h:1"])

    def test_sticky_then_switch_on_failure(self):
        p = paypay_pool.Pool()
        p.set_entries(["a:1", "b:2"])
        p.restore({"alive": [{"url": "socks5://b:2", "ms": 50}, {"url": "http://a:1", "ms": 100}], "current": "http://a:1"})
        self.assertEqual(p.pick(), "http://a:1")                 # 速いものがあっても、使っている出口は替えない
        self.assertTrue(p.report_bad("http://a:1"))
        self.assertEqual(p.pick(), "socks5://b:2")
        self.assertEqual(p.pick(), "socks5://b:2")
        self.assertEqual(p.switches, 1)
        self.assertFalse(p.report_bad("http://zzz:9"))             # 一覧に無いもの
        p.report_bad("socks5://b:2")
        self.assertIsNone(p.pick())
        self.assertEqual(p.pick(time.time() + paypay_pool.BAD_COOLDOWN + 1), "socks5://b:2")   # しばらくしたら戻す

    def test_check_detects_scheme_and_sorts(self):
        p = paypay_pool.Pool()
        p.set_entries(["a:1", "b:2", "dead:3", "socks5://c:4"])
        speed = {"http://a:1": 300, "socks5://b:2": 80, "socks5://c:4": 150}

        async def probe(url):
            return speed.get(url)
        r = asyncio.run(p.check(probe))
        self.assertEqual(r, {"entries": 4, "alive": 3})
        self.assertEqual([a["url"] for a in p.alive], ["socks5://b:2", "socks5://c:4", "http://a:1"])
        self.assertEqual(p.pick(), "socks5://b:2")
        speed.pop("socks5://b:2")                                  # 使っていた出口が止まった → 確かめ直しで外れる
        asyncio.run(p.check(probe))
        self.assertEqual(p.pick(), "socks5://c:4")
        self.assertFalse(p.due())
        self.assertTrue(p.due(time.time() + paypay_pool.CHECK_EVERY + 1))

    def test_entries_change_drops_unknown(self):
        p = paypay_pool.Pool()
        p.set_entries(["a:1"])
        p.restore({"alive": [{"url": "http://a:1", "ms": 1}], "current": "http://a:1"})
        p.set_entries(["b:2"])
        self.assertIsNone(p.pick())
        self.assertEqual(p.alive, [])


class PoolLive(Base):
    def setUp(self):
        super().setUp()
        self.net = LocalNet()
        self.p2 = [patch.object(G, "IP_CHECK_URL", f"http://127.0.0.1:{self.net.ip_port}/"),
                   patch.object(G, "POOL_PROBE_URL", f"http://127.0.0.1:{self.net.ip_port}/")]
        for p in self.p2:
            p.start()
        self.good = f"127.0.0.1:{self.net.px_port}"

    def tearDown(self):
        for p in self.p2:
            p.stop()
        self.net.stop()
        super().tearDown()

    def test_pool_picks_working_proxy_and_traffic_goes_through_it(self):
        self.assertEqual(G.set_pool(f"127.0.0.1:1\n{self.good}\n", fallback=True), (2, 0))
        self.assertIsNone(G.egress())                              # まだ確かめていない → 直接（fallback）
        self.assertEqual(asyncio.run(G.pool_check()), {"entries": 2, "alive": 1})
        self.assertEqual(G.egress(), "http://" + self.good)       # socks5 は通らず http で通った
        before = self.net.connects
        self.assertEqual(asyncio.run(G.egress_ip()), "203.0.113.7")
        self.assertEqual(self.net.connects, before + 1)
        info = G.egress_info()
        self.assertEqual((info["mode"], info["pool"]["alive"], info["pool"]["current"]), ("pool", 1, "http://" + self.good))

    def test_sticky_across_restart(self):
        G.set_pool(self.good, fallback=True)
        asyncio.run(G.pool_check())
        self.assertEqual(G.egress(), "http://" + self.good)
        with patch.object(G, "POOL", paypay_pool.Pool()), patch.dict(G._pool_state, {"loaded": False, "saved": None}):
            self.assertEqual(G.egress(), "http://" + self.good)   # 再起動しても、確かめ直す前から同じ出口

    def test_failure_moves_to_next_and_never_goes_direct_when_fallback_off(self):
        G.set_pool(f"{self.good}\n127.0.0.1:1", fallback=False)
        # 127.0.0.1:1 を「速くて使える」と思い込んでいる状態から始める
        G.POOL.restore({"alive": [{"url": "http://127.0.0.1:1", "ms": 1}, {"url": "http://" + self.good, "ms": 9}],
                        "current": "http://127.0.0.1:1"})
        G._pool_state["loaded"] = True
        self.assertEqual(G.egress(), "http://127.0.0.1:1")
        with self.assertRaises(G.PayPayError) as e:
            asyncio.run(G.egress_ip())                              # つながらない → 通信エラー
        self.assertEqual(e.exception.code, "egress_failed")
        self.assertEqual(G.egress(), "http://" + self.good)        # 次の通信からは別のプロキシ
        self.assertEqual(asyncio.run(G.egress_ip()), "203.0.113.7")
        G.POOL.report_bad("http://" + self.good)
        with self.assertRaises(G.PayPayError) as e:                 # 全部だめ・直接に戻さない設定 → 止めて待つ
            G.egress()
        self.assertEqual(e.exception.code, "egress_unavailable")
        self.assertIn("egress_unavailable", A.RECHECK_WAIT)

    def test_single_proxy_wins_and_clear_resets_all(self):
        G.set_pool(self.good, fallback=True)
        asyncio.run(G.pool_check())
        G.set_egress("http://9.9.9.9:3128")
        self.assertEqual(G.egress(), "http://9.9.9.9:3128")
        self.assertEqual(G.set_pool(self.good, fallback=True)[0], 1)   # 一覧を入れ直しても、決めたプロキシは残る
        self.assertEqual(G.egress(), "http://9.9.9.9:3128")
        G.clear_egress()
        self.assertIsNone(G.egress())
        self.assertIsNone(G.egress_info()["pool"])
        with self.assertRaises(G.PayPayError):
            G.set_pool("nonsense", fallback=True)
        self.assertNotIn(b"127.0.0.1", G._EGRESS_FILE.read_bytes())   # 一覧も暗号化して保存

    def test_admin_pool_flow(self):
        with patch.object(A, "ADMIN_PASSWORD", "pass-1234"), patch.object(A, "_rate_ok", return_value=True), \
             patch.object(G, "status", return_value={"connected": True, "ready": True, "expires_at": 0}), \
             patch.object(A, "_pool_check_now", lambda: asyncio.run(G.pool_check())):
            c = A.app.test_client()
            Admin.post(self, c, "unlock", passcode="pass-1234")
            self.assertIn("プロキシ一覧を入れてください", Admin.post(self, c, "pp_pool_save", pool=""))
            page = Admin.post(self, c, "pp_pool_save", pool=f"127.0.0.1:1\n{self.good}\nbad line", fallback="1")
            self.assertIn("2件 保存しました（読めなかった行 1件）", page)
            page = c.get("/admin").get_data(as_text=True)
            self.assertIn("2件中、PayPay までつながったもの 1件", page)
            self.assertIn(f"一覧のプロキシ：http://{self.good}", page)
            self.assertIn("一覧をいま確かめ直す", page)
            self.assertIn("プロキシ一覧を消しました", Admin.post(self, c, "pp_pool_clear"))
            self.assertIsNone(G.egress())


if __name__ == "__main__":
    unittest.main()
