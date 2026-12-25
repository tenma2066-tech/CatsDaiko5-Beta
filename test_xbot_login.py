"""ログインの取り込みと暗証番号の作業（xlogin.py）が、途中で落ちた・止められた・固まったとき。X にはつながない（Cookie は、にせの値）。

約束：前のログインを失わない・固まったら見張りが気づける・お店のボットから「作業中」と分かる。"""
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "xbot"), HERE]
from test_xbot_browser import Data, find_webkit, no_browser  # noqa: E402
from xbot import browser as B  # noqa: E402
from xbot import control, posting, store, worker, xlogin  # noqa: E402


def cookie(value):
    return {"name": "auth_token", "value": value, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": True, "sameSite": "None", "expires": time.time() + 9e6}


class Profile:
    """にせのブラウザ。jar がプロフィール（開き直しても残る）。home は、ホームを開いたときにすること。"""
    def __init__(self, home=lambda b: None, dead_opens=0):
        self.jar, self.home, self.dead, self.opens, self.dead_opens = [cookie("old")], home, False, 0, dead_opens
        self.ctx, self.page = self, SimpleNamespace(screenshot=lambda **k: b"x")

    def __call__(self):
        return self

    def __enter__(self):
        self.opens += 1
        if self.opens > 1 and self.dead_opens:
            self.dead_opens -= 1
            raise RuntimeError("開けません")
        self.dead = False
        return self

    def __exit__(self, *exc):
        return False

    def alive(self):
        if self.dead:
            raise ConnectionError("ブラウザが落ちた")

    def cookies(self, *a):
        self.alive()
        return list(self.jar)

    def clear_cookies(self):
        self.alive()
        self.jar = []

    def add_cookies(self, cs):
        self.alive()
        self.jar += cs

    def require_login(self):
        self.home(self)

    def value(self):
        return [c["value"] for c in self.jar if c["name"] == "auth_token"]


class Base(Data):
    def setUp(self):
        super().setUp()
        control.stop.clear()
        self.addCleanup(control.stop.clear)
        for p in (patch.object(xlogin, "SETTLE", 0), patch.object(xlogin, "IMPORTER", xlogin.Importer()), patch.object(xlogin, "PINJOB", xlogin.PinJob()),
                  patch.object(worker, "STUCK", {"told": 0}, create=True)):
            p.start()
            self.patches.append(p)

    def begin(self, prof):
        p = patch.object(B, "Browser", prof)
        p.start()
        self.addCleanup(p.stop)
        return xlogin.MANAGER.handle("cookies", [cookie("new")])

    def wait(self, sec=20):
        end = time.time() + sec
        while time.time() < end and (xlogin.MANAGER.active() or control.login_wanted.is_set() or (store.get("status") or {}).get("login_busy")):
            time.sleep(0.02)
        return xlogin.IMPORTER.status()


class KeepsTheOldLogin(Base):
    def test_browser_dies_while_checking(self):
        """確かめの途中でブラウザが落ちた：開き直して、前の Cookie に戻す。"""
        def die(b):
            b.dead = True
            raise ConnectionError("落ちた")
        prof = Profile(die)
        self.begin(prof)
        st = self.wait()
        self.assertEqual((st["state"], prof.value(), prof.opens), ("failed", ["old"], 2))
        self.assertIn("前のログインは、そのまま残しています", st["label"])

    def test_cookies_cannot_be_read_after_the_check(self):
        """2 回とも開けたのに、そのあとの読み取り（ctx.cookies）で落ちた：うまくいったと言わず、前に戻す。"""
        seen = []

        def die_second(b):
            seen.append(1)
            b.dead = len(seen) == 2
        prof = Profile(die_second)
        self.begin(prof)
        st = self.wait()
        self.assertEqual((st["state"], prof.value()), ("failed", ["old"]))

    def test_says_so_when_it_cannot_be_put_back(self):
        def die(b):
            b.dead = True
            raise ConnectionError("落ちた")
        prof = Profile(die, dead_opens=99)
        self.begin(prof)
        st = self.wait()
        self.assertEqual(st["state"], "failed")
        self.assertIn("前のログインに戻せませんでした", st["label"])
        self.assertNotIn("残しています", st["label"])
        with store.db() as d:
            self.assertEqual([r["level"] for r in d.execute("SELECT level FROM events WHERE kind='login'")], ["error"])      # オーナーに届く
        self.assertNotIn("new", "".join(self.events()))

    def test_real_browser_dies(self):
        """本物の WebKit のプロフィールで：新しい値に替えたあとブラウザを落としても、前の値に戻っている。"""
        find_webkit()
        try:
            with B.Browser() as b:
                b.ctx.add_cookies([cookie("old")])
        except B.BrowserMissing as e:
            no_browser(str(e))

        def die(b):
            os.kill(b._driver, signal.SIGKILL)
            b.page.title()
        with patch.object(B.Browser, "require_login", die):
            xlogin.MANAGER.handle("cookies", [cookie("new")])
            st = self.wait(90)
        self.assertEqual(st["state"], "failed", st)
        with B.Browser() as b:
            self.assertEqual([c["value"] for c in b.ctx.cookies() if c["name"] == "auth_token"], ["old"], st)
        self.assertFalse(B.PROFILE_LOCK.locked())

    def test_real_browser_hangs_and_is_cut(self):
        """本物の WebKit が固まったまま止める合図が来た：固まったブラウザだけを止めて、前の値に戻してから終わる。"""
        find_webkit()
        try:
            with B.Browser() as b:
                b.ctx.add_cookies([cookie("old")])
        except B.BrowserMissing as e:
            no_browser(str(e))
        try:                              # tools/run_tests.sh の囲いの中では ps が使えない：起動した子だけを直接止める
            subprocess.run(["ps", "-p", "1"], capture_output=True)
        except OSError:
            p = patch.object(B, "_kill_tree", lambda pid: os.kill(pid, signal.SIGKILL))
            p.start()
            self.addCleanup(p.stop)
        inside = threading.Event()

        def hang(b):
            inside.set()
            b.page.evaluate("() => new Promise(() => {})")      # 時間切れの無い呼び出し
        with patch.object(B.Browser, "require_login", hang), patch.object(xlogin, "JOB_LIMIT", 0):
            xlogin.MANAGER.handle("cookies", [cookie("new")])
            self.assertTrue(inside.wait(60))
            started = time.time()
            control.stop.set()
            xlogin.MANAGER.finish()
            self.assertFalse(xlogin.MANAGER.active())
        self.assertLess(time.time() - started, 60)
        self.assertEqual(self.wait()["state"], "failed")
        with B.Browser() as b:
            self.assertEqual([c["value"] for c in b.ctx.cookies() if c["name"] == "auth_token"], ["old"])


class Stopping(Base):
    def run_main(self, during):
        """常駐を、本物の main で動かす。取り込みが始まったら during() を呼ぶ。"""
        with patch.object(xlogin, "serve"), patch.object(worker.signal, "signal"), patch.object(posting, "tick", return_value=False), \
                patch.object(worker.dm, "tick"), patch.object(worker.checks, "routines"):
            t = threading.Thread(target=worker.main)
            t.start()
            during()
            t.join(30)
        self.assertFalse(t.is_alive())

    def test_stop_waits_for_the_import(self):
        """取り込みの最中に止められても、前のログインに戻すまで終わらない。"""
        inside = threading.Event()

        def slow(b):
            inside.set()
            time.sleep(1.5)
            raise B.NotLoggedIn("ログインしていません")
        prof = Profile(slow)

        def during():
            self.begin(prof)
            inside.wait(10)
            self.assertEqual(prof.value(), ["new"])
            self.assertAlmostEqual(store.get("status")["login_busy"], time.time(), delta=10)      # お店のボットは、これで「作業中」と分かる
            control.stop.set()
        self.run_main(during)
        self.assertEqual(prof.value(), ["old"])
        self.assertFalse(xlogin.MANAGER.active())
        self.assertEqual((store.get("status")["login_busy"], store.get("status")["pid"]), (0, None))

    def test_stop_does_not_wait_forever(self):
        free = threading.Event()
        self.addCleanup(free.set)
        with patch.object(xlogin, "FINISH_WAIT", 1):
            def during():
                self.begin(Profile(lambda b: free.wait(30)))
                time.sleep(0.3)
                control.stop.set()
            started = time.time()
            self.run_main(during)
        self.assertLess(time.time() - started, 10)

    def test_nothing_starts_after_the_stop(self):
        """止める合図のあとに届いた取り込みは、Cookie に触らずに断る。"""
        control.stop.set()
        prof = Profile()
        self.begin(prof)
        st = self.wait()
        self.assertEqual((st["state"], prof.value(), prof.opens), ("failed", ["old"], 0))
        self.assertIn("入れ直しているところ", st["label"])


class Busy(Base):
    def test_busy_is_written_and_cleared(self):
        seen = []
        for home in (lambda b: seen.append(store.get("status").get("login_busy")), lambda b: (_ for _ in ()).throw(ValueError("x"))):
            self.begin(Profile(home))
            self.wait()
            self.assertEqual(store.get("status")["login_busy"], 0)
        self.assertAlmostEqual(seen[0], time.time(), delta=20)

    def test_start_clears_what_was_left(self):
        store.update_status(login_busy=123.0)          # 前の常駐が、作業の途中で落ちた
        control.stop.set()
        with patch.object(xlogin, "serve"), patch.object(worker.signal, "signal"), patch.object(posting, "recover", side_effect=lambda: seen.append(store.get("status")["login_busy"])):
            seen = []
            worker.main()
        self.assertEqual(seen, [0])


class Stuck(Base):
    def test_no_heartbeat_after_the_limit(self):
        """作業が固まった：16 分までは「生きている」、そのあとはしるしを打たない（お店のボットが起こし直す）。知らせは 1 回。"""
        t0, now = time.time(), [0.0]
        now[0] = t0
        xlogin.IMPORTER.st = {"state": "running", "started": t0}
        with patch.object(time, "time", lambda: now[0]), patch.object(posting, "tick") as tick:
            now[0] = t0 + 15 * 60
            worker.step()
            self.assertEqual((store.get("status")["heartbeat"], self.events()), (now[0], []))
            last = now[0]
            for _ in range(3):
                now[0] += 5 * 60
                worker.step()
            self.assertEqual(store.get("status")["heartbeat"], last)
            tick.assert_not_called()                   # ブラウザは、まだ使えない
            with store.db() as d:
                rows = [(r["level"], r["kind"], r["n"]) for r in d.execute("SELECT * FROM events")]
            self.assertEqual(rows, [("error", "login", 1)])
            xlogin.IMPORTER.st = {"state": "failed", "started": t0}
            worker.step()
            self.assertEqual(store.get("status")["heartbeat"], now[0])
            tick.assert_called()


if __name__ == "__main__":
    unittest.main(verbosity=1)
