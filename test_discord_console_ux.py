"""コンソールの使いやすさ（本物のシェルで確かめる）：
直前の結果だけ・終了コード・実行中・何行もの貼り付けをまとめて実行・🔁 さっきの・動いている途中は閉じない・30分の開き直し・
再起動はコマンドが終わるまで待つ。"""
import asyncio
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import admin, console, shell, support
from discord_free import bot as B

OWNER = 333333333333333333


def wait(pred, secs=8.0):
    end = time.time() + secs
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


class RealShell(unittest.TestCase):
    def setUp(self):
        self.s = shell.Session(OWNER, 1)

    def tearDown(self):
        d = self.s.dir
        self.s.close()
        self.assertFalse(os.path.exists(d))                                   # 台本のフォルダは閉じたら消える

    def done(self, cmd_has=""):
        return lambda: (r := self.s.last_result()) is not None and r["rc"] is not None and cmd_has in r["cmd"]

    def test_only_the_last_result(self):
        self.s.send("echo first-output")
        self.assertTrue(wait(self.done("first")))
        self.s.send("echo second-output")
        self.assertTrue(wait(self.done("second")))
        r = self.s.last_result()
        self.assertEqual(r["out"].strip(), "second-output")                  # 前のコマンドの出力は入らない
        self.assertEqual((r["cmd"], r["rc"]), ("echo second-output", 0))
        msg = shell.result_message(r)
        self.assertIn("second-output", msg)
        self.assertNotIn("first-output", msg)
        self.assertIn("✅", msg)
        self.assertLessEqual(len(msg), 2000)

    def test_exit_code_and_running(self):
        self.s.send("ls /no-such-dir-xyz")
        self.assertTrue(wait(self.done("no-such")))
        self.assertNotEqual(self.s.last_result()["rc"], 0)
        self.assertIn("❌ 終了コード", shell.result_message(self.s.last_result()))
        self.s.send("sleep 1.5; echo woke")
        self.assertTrue(wait(lambda: self.s.running()))
        self.assertIn("⚙️ 実行中", shell.result_message(self.s.last_result()))
        self.assertTrue(wait(self.done("sleep"), 6))
        self.assertEqual(self.s.last_result()["out"].strip(), "woke")

    def test_paste_runs_as_one_script(self):
        self.s.send_script('a=7\necho got-$a\npython3 -c "\nprint(\'multi\' + \'line\')\n"\ncd /tmp')
        self.assertTrue(wait(self.done("貼り付け"), 10))
        r = self.s.last_result()
        self.assertIn("got-7", r["out"])
        self.assertIn("multiline", r["out"])
        self.assertNotIn(">", r["out"].replace("->", ""))                     # 続きの記号 > が並ばない
        self.assertEqual(r["rc"], 0)
        self.assertIn("（貼り付け 6行）", r["cmd"])
        self.s.send("pwd")                                                    # cd は残る（同じシェルで実行）
        self.assertTrue(wait(self.done("pwd")))
        self.assertIn("/tmp", self.s.last_result()["out"])
        self.assertEqual([f for f in os.listdir(self.s.dir) if f.startswith("paste-")], [])   # 台本は終わったら消す

    def test_history_and_secret_env(self):
        self.s.send("echo h1")
        self.assertTrue(wait(self.done("h1")))
        self.s.send("echo h2")
        self.assertTrue(wait(self.done("h2")))
        self.s.send("echo h1")                                                # 同じものは1つにまとめる
        self.assertTrue(wait(lambda: len(self.s.results) >= 3))
        self.assertEqual([h["label"] for h in self.s.history], ["echo h2", "echo h1"])

    def test_answering_a_prompt_inside_a_command(self):
        self.s.send("read -p 'name? ' n; echo got-$n")
        self.assertTrue(wait(lambda: "name?" in (self.s.last_result() or {}).get("out", "")))
        self.s.send("tanaka")                                                 # 動いている途中の入力は、新しいコマンドにしない
        self.assertTrue(wait(self.done("read")))
        self.assertIn("got-tanaka", self.s.last_result()["out"])
        self.assertNotIn("tanaka", [h["label"] for h in self.s.history])

    def test_idle_rules(self):
        now = time.time()
        self.s.last_used = self.s.last_out = now - shell.IDLE_CLOSE - 5
        self.assertTrue(self.s.idle(now))                                     # 何も動いていない・30分 → 閉じる
        with self.s._lock:
            self.s.cur = {"cmd": "x", "out": "", "rc": None, "t0": now, "t1": None}
        self.assertFalse(self.s.idle(now))                                    # 動いている途中は閉じない
        self.s.last_used = self.s.last_out = now - shell.RUNNING_IDLE - 5
        self.assertTrue(self.s.idle(now))                                     # 動いたまま2時間なにも起きない → 閉じる


class Rendering(unittest.TestCase):
    def test_long_result_and_pages(self):
        out = "".join(f"row{i}\n" for i in range(500))
        r = {"cmd": "seq", "out": out, "rc": 0, "t0": time.time() - 1, "t1": time.time()}
        msg = shell.result_message(r)
        self.assertIn("row499", msg)
        self.assertNotIn("row0\n", msg)
        self.assertIn("⬆️ もっと前", msg)
        parts = shell.pages(out)
        self.assertGreater(len(parts), 1)
        self.assertTrue(parts[0].endswith("row499"))
        self.assertTrue(parts[-1].startswith("row0"))
        self.assertEqual("\n".join(reversed(parts)), out.rstrip("\n"))      # 分けても、つなげれば元どおり

    def test_long_line_not_cut_at_120(self):
        line = "x" * 300
        msg = shell.result_message({"cmd": "c", "out": line + "\n", "rc": 0, "t0": 0, "t1": 1})
        self.assertIn(line, msg)                                              # 120文字で切らない

    def test_screen_buttons(self):
        ids = {b.custom_id for b in admin.ScreenView().children}
        for cid in ("free:adm:con:hist", "free:adm:con:more", "free:adm:con:screen", "free:adm:con:full"):
            self.assertIn(cid, ids)
        for k in ("con_hist", "con_more", "con_screen", "con_lock"):
            self.assertIn(k, admin.ACTIONS)


class Unlock(unittest.TestCase):
    def test_thirty_minutes_only_for_that_person(self):
        st = support.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        now = 1000.0
        self.assertEqual(console.unlocked(st, OWNER, now), 0)
        console.unlock(st, OWNER, now)
        self.assertEqual(console.unlocked(st, OWNER, now + 60), 29)
        self.assertEqual(console.unlocked(st, 7, now + 60), 0)                # ほかの人は使えない
        self.assertEqual(console.unlocked(st, OWNER, now + console.UNLOCK_FOR + 1), 0)
        console.unlock(st, OWNER, now)
        console.lock(st)
        self.assertEqual(console.unlocked(st, OWNER, now + 60), 0)

    def test_open_skips_pin_when_unlocked(self):
        st = support.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        with patch.object(console, "pin_set", return_value=True):
            console.unlock(st, OWNER)
            client = SimpleNamespace(settings=st, console_live=lambda: False, console_open=AsyncMock())
            ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), client=client,
                                 response=SimpleNamespace(send_modal=AsyncMock(), is_done=lambda: False))
            asyncio.run(admin._con_open(ia))
            client.console_open.assert_awaited()                              # 暗証番号のフォームを出さずに開く
            ia.response.send_modal.assert_not_awaited()
            console.lock(st)
            client.console_open.reset_mock()
            asyncio.run(admin._con_open(ia))
            ia.response.send_modal.assert_awaited()                           # ロックしたら暗証番号が要る


class RestartWaitsForConsole(unittest.TestCase):
    def test_restart_waits_while_a_command_runs(self):
        st = support.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        st.set("restart_pending", {"at": time.time(), "by": "test"})
        running = {"v": True}
        fake = SimpleNamespace(settings=st, free=SimpleNamespace(A=SimpleNamespace(_drain_until=0.0)), notify=AsyncMock(),
                               busy_now=lambda: [], console_live=lambda: True,
                               console=SimpleNamespace(running=lambda: running["v"]))
        fake.restart_pending = B.FreeBot.restart_pending.__get__(fake)
        with patch.object(B.threading, "Timer") as timer, patch.object(B.ops, "RESTART_FILE", SimpleNamespace(unlink=lambda: None)):
            asyncio.run(B.FreeBot.restart_tick(fake))
            timer.assert_not_called()                                         # 動いている → 再起動しない（待つ）
            self.assertTrue(st.get("restart_pending").get("at"))


@unittest.skipUnless(shell.tmux_ok(), "tmux が無い環境")
class TmuxBackend(unittest.TestCase):
    """tmux 版：ボットを再起動しても続く。テストは別のソケット・フォルダで（本番のコンソールには触れない）。"""

    def setUp(self):
        self.p = [patch.object(shell, "TMUX_SOCK", f"tnshop-test-{os.getpid()}"),
                  patch.object(shell, "RUN_DIR", tempfile.mkdtemp()),
                  patch.object(shell, "TMUX_SOCKET", os.path.join(tempfile.gettempdir(), f"tx{os.getpid()}"))]   # ソケットもテスト用の短い場所に
        for x in self.p:
            x.start()

    def tearDown(self):
        shell.tmux_kill()
        for x in reversed(self.p):
            x.stop()

    def done(self, s, cmd_has=""):
        return lambda: (r := s.last_result()) is not None and r["rc"] is not None and cmd_has in r["cmd"]

    def test_result_and_survives_reconnect(self):
        s = shell.TmuxSession(OWNER, 1)
        s.send("echo before-out")
        self.assertTrue(wait(self.done(s, "before")))
        self.assertEqual(s.last_result()["out"].strip(), "before-out")
        s.send("sleep 2; echo after-sleep")
        self.assertTrue(wait(s.running))
        s.detach()                                                              # ボットが止まったまね（シェルは動いたまま）
        self.assertTrue(shell.tmux_exists())
        s2 = shell.TmuxSession(OWNER, 1, attach=True)                         # 起動し直して、つなぎ直す
        self.assertTrue(s2.running())                                         # 目印は見逃したが、tmux から実行中と分かる
        self.assertTrue(wait(lambda: not s2.running(), 6))
        self.assertIn("after-sleep", s2.screen_text())                        # 再起動の前からの出力も画面に残る
        self.assertIn("before-out", s2.full_text())
        s2.send("echo resumed")
        self.assertTrue(wait(self.done(s2, "resumed")))
        s2.close()
        self.assertFalse(shell.tmux_exists())

    def test_paste_and_special_keys(self):
        s = shell.TmuxSession(OWNER, 1)
        try:
            s.send_script("v=3\necho got-$v\nfalse")
            self.assertTrue(wait(self.done(s, "貼り付け"), 10))
            self.assertEqual((s.last_result()["out"].strip(), s.last_result()["rc"]), ("got-3", 1))
            s.send("sleep 30")
            self.assertTrue(wait(s.running))
            s.send("^C")                                                      # Ctrl+C が tmux 経由で届く
            self.assertTrue(wait(lambda: not s.running(), 5))
        finally:
            s.close()

    def test_resume_on_boot_and_orphan_kill(self):
        st = support.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        ch = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=1)))
        fake = SimpleNamespace(settings=st, console=None, get_channel=lambda cid: ch, refresh_panels=AsyncMock())
        fake.console_pump = AsyncMock()
        s = shell.TmuxSession(OWNER, 99)
        s.detach()
        st.set("console_live", {"owner": OWNER, "channel": 99, "persistent": True})
        asyncio.run(B.FreeBot.console_resume(fake))
        self.assertIsNotNone(fake.console)                                    # つなぎ直した
        self.assertIn("続いています", ch.send.await_args_list[0].args[0])
        fake.console.detach()
        st.set("console_live", {})                                            # 持ち主の記録が無い → 残っている tmux は止める
        fake2 = SimpleNamespace(settings=st, console=None)
        asyncio.run(B.FreeBot.console_resume(fake2))
        self.assertFalse(shell.tmux_exists())
        self.assertIsNone(fake2.console)


if __name__ == "__main__":
    unittest.main()
