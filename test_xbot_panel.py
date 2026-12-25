"""🐦 X 自動化の、お店のボット側（常駐の起動・見張り・お知らせ・パネル・バックアップ）。2026-12-25。X にも Discord にもつながない。"""
import asyncio
import io
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import admin
from discord_free import maclink as M
from discord_free import support as S
from discord_free import xbotmac as X

OWNER = 333


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.env = patch.dict(os.environ, {"XBOT_DATA_DIR": str(self.data), "ANTHROPIC_API_KEY": ""})
        self.env.start()
        self.store, self.health = X.load("store"), X.load("health")
        with self.store.db():
            pass
        self.note = patch.object(M, "_xnote", {"key": None, "text": ""})                   # 起動した直後（まだ控えを作っていない）
        self.note.start()

    def tearDown(self):
        self.note.stop()
        self.env.stop()
        self.tmp.cleanup()

    def sql(self, q, *a):
        with self.store.db() as d:
            return d.execute(q, a).lastrowid

    def one(self, q, *a):
        return next(iter(X._q(q, a)), None)

    def run_row(self, post_id, state, **kw):
        row = {"post_id": post_id, "slot": time.time(), "state": state, "created": time.time(), "text": "文", **kw}
        return self.sql(f"INSERT INTO runs({','.join(row)}) VALUES({','.join('?' * len(row))})", *row.values())

    def panel(self, on=True, alive=True):
        with patch.object(X, "worker_pid", return_value=123 if alive else None):
            return X.panel_text(on)


def ps(pid, cmd="python -m xbot.worker", at=None):
    return patch.object(X, "_proc", side_effect=lambda p: (at or time.time() - 100, cmd) if p == pid else None)


# ---------------------------------------------------------------- 常駐の起動・場所
class Runtime(Base):
    def live(self):
        """本番と同じ置き場を、仮の場所に作る。"""
        home = self.root / "host" / "xbot"
        rel = home / "releases" / "v1" / "xbot" / "xbot"
        rel.mkdir(parents=True)
        for f in (X.XBOT_DIR / "xbot").glob("*.py"):
            (rel / f.name).write_bytes(f.read_bytes())
        (home / "current").symlink_to("releases/v1")
        (home / "venv" / "bin").mkdir(parents=True)
        (home / "venv" / "bin" / "python").symlink_to(sys.executable)
        (home / "browsers" / "webkit-1").mkdir(parents=True)
        (home / "data").mkdir()
        p = [patch.object(X, "HOST", self.root / "host"), patch.object(X, "LOG_FILE", self.root / "x.log"),
             patch.dict(os.environ, {"XBOT_DATA_DIR": str(home / "data")})]
        for x in p:
            x.start()
            self.addCleanup(x.stop)
        return home

    def test_live_runs_current_release_with_its_own_parts(self):
        home, got = self.live(), {}
        fake = SimpleNamespace(pid=77, poll=lambda: None)
        with patch.object(X.subprocess, "Popen", side_effect=lambda a, **kw: got.update(kw, args=a) or fake), \
                patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": "/shared", "SECRET_OTHER": "no"}), patch.object(X, "_child", None):
            self.assertEqual(X.start_worker(), 77)
        code = str((home / "releases" / "v1" / "xbot").resolve())
        self.assertEqual((got["cwd"], got["env"]["PYTHONPATH"]), (code, code))             # 途中で current が替わっても混ざらない
        self.assertEqual(got["args"][0], str(home / "venv" / "bin" / "python"))
        self.assertEqual(got["env"]["PLAYWRIGHT_BROWSERS_PATH"], str(home / "browsers"))   # ほかの作業と共有しない
        self.assertNotIn("SECRET_OTHER", got["env"])
        self.assertEqual(X.code_version(), "v1")
        self.assertTrue(X.load("store").__file__.startswith(code))                         # 台帳を読む部品も、常駐と同じ版

    def test_load_follows_new_release(self):
        home = self.live()
        X.load("store")
        new = home / "releases" / "v2"
        import shutil
        shutil.copytree(home / "releases" / "v1", new)
        (home / "current").unlink()
        (home / "current").symlink_to("releases/v2")
        self.assertIn("/v2/", X.load("store").__file__)
        self.assertEqual(X.code_version(), "v2")

    def test_no_current_or_browser_does_not_start(self):
        home = self.live()
        with patch.object(X.subprocess, "Popen") as po:
            (home / "browsers" / "webkit-1").rmdir()
            with self.assertRaisesRegex(X.NotReady, "ブラウザの本体"):
                X.start_worker()
            (home / "current").unlink()
            with self.assertRaisesRegex(X.NotReady, "xbot/current"):                       # 作業フォルダの版には戻らない
                X.start_worker()
            po.assert_not_called()
        self.assertEqual(X.code_version(), "")

    def test_pid_checks_process_not_lock(self):
        f = self.data / "worker.lock"
        f.write_text("4242")
        with ps(4242):
            self.assertEqual(X.worker_pid(), 4242)
        with ps(4242, "vim worker.py"):
            self.assertIsNone(X.worker_pid())                                              # 番号の使い回し（別のプログラム）
        with ps(4242, at=time.time() + 60):
            self.assertIsNone(X.worker_pid())                                              # ファイルより後に始まった＝別の物
        f.write_text("")
        self.assertIsNone(X.worker_pid())
        self.assertIsNone(X._proc(2 ** 22 + 12345))
        me = X._proc(os.getpid())
        self.assertLess(me[0], time.time() + 1)                                            # 本物の ps の形を読める
        self.assertIn("python", me[1].lower())

    def test_check_never_blocks_a_starting_worker(self):
        import fcntl
        (self.data / "worker.lock").write_text(str(os.getpid()))
        with patch.object(fcntl, "flock") as fl:
            X.worker_pid()
        fl.assert_not_called()

    def test_frozen_worker_and_children_are_killed(self):
        """止まってと言っても止まらない常駐は、子ごと強く止める（本物の子プロセスで）。"""
        code = ("import signal,subprocess,sys,time\nsignal.signal(15, signal.SIG_IGN)\n"
                "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],start_new_session=True)\nprint(c.pid,flush=True)\ntime.sleep(60)")
        p = subprocess.Popen([sys.executable, "-c", code, "xbot.worker"], stdout=subprocess.PIPE, text=True, start_new_session=True)
        kid = int(p.stdout.readline())
        try:
            (self.data / "worker.lock").write_text(str(p.pid))
            with patch.object(X, "_child", p):
                self.assertFalse(X.stop_worker(1))                                         # 強くは止めない
                self.assertIsNone(p.poll())
                self.assertTrue(X.stop_worker(1, kill=True))
            self.assertIsNotNone(p.poll())
            for _ in range(20):
                if not X._proc(kid) or "defunct" in X._proc(kid)[1]:
                    break
                time.sleep(0.1)
            self.assertTrue(not X._proc(kid) or "defunct" in X._proc(kid)[1])
        finally:
            for i in (p.pid, kid):
                try:
                    os.kill(i, 9)
                except ProcessLookupError:
                    pass
            p.stdout.close()
            p.wait()


# ---------------------------------------------------------------- 見張りとお知らせ
class WatchBase(Base):
    def setUp(self):
        super().setUp()
        self.ch = SimpleNamespace(send=AsyncMock())
        st = S.Settings(str(self.root / "s.json"))
        for k, v in {"xbot_on": True, "xbot_channel": 55, "xbot_digest": X.load("logic").fmt_jst(time.time())[:5]}.items():
            st.set(k, v)
        self.bot = SimpleNamespace(settings=st, cfg=SimpleNamespace(owners={OWNER}), dm=AsyncMock(return_value=True), refresh_panels=AsyncMock(),
                                   get_channel=lambda cid: self.ch, fetch_channel=AsyncMock(), ensure_private=lambda ch, kind: None)
        self.w = X.Watch(self.bot)

    def go(self, coro, info=(9, 0.0), **patches):
        async def main():
            await coro
            if self.w.job:
                await self.w.job
        info = info and (info[0], info[1] or time.time() - 3600)
        with patch.object(X, "worker_info", return_value=info), \
                patch.object(X, "start_worker", side_effect=patches.get("start", lambda: 9)) as sw, \
                patch.object(X, "stop_worker", return_value=patches.get("stopped", True)) as st:
            asyncio.run(main())
        return sw, st

    def msgs(self):
        return [r["msg"] for r in X._q("SELECT msg FROM events WHERE kind='watch' ORDER BY id")]


class Keeper(WatchBase):
    def test_starts_when_dead_and_tells_not_ready_once(self):
        t = time.time()

        def no():
            raise X.NotReady("まだ置かれていません。")
        for i in range(4):
            self.go(self.w.keep_alive(t + i * 200), info=None, start=no)
        self.assertEqual(self.msgs().count("まだ置かれていません。"), 1)
        self.w = X.Watch(self.bot)                                                         # ボットが再起動しても、くり返さない
        self.go(self.w.keep_alive(t + 5000), info=None, start=no)
        self.assertEqual(self.msgs().count("まだ置かれていません。"), 1)
        sw, _ = self.go(self.w.keep_alive(t + 9000), info=None)
        sw.assert_called_once()
        sw, _ = self.go(self.w.keep_alive(t + 9030), info=None)
        sw.assert_not_called()                                                             # 2 分あける
        self.bot.settings.set("xbot_on", False)
        sw, _ = self.go(self.w.keep_alive(t + 99000), info=None)
        sw.assert_not_called()                                                             # オーナーが止めている

    def stale(self, now):
        self.store.update_status(heartbeat=now - 21 * 60, version=X.code_version(), doing="dm")
        self.w.job = None
        self.go(self.w.keep_alive(now))
        self.assertIsNone(self.w.job)                                                      # 気づいてすぐには止めない（スリープ明け）
        self.w.stale -= X.Watch.STALE_HOLD
        return self.go(self.w.keep_alive(now))

    def test_frozen_worker_is_restarted_twice_then_stopped(self):
        now = time.time()
        for _ in range(2):
            sw, st = self.stale(now)
            st.assert_called_once_with(90, True)
            sw.assert_called_once()
        self.assertIn("最後の仕事：dm", self.msgs()[0])
        sw, st = self.stale(now)                                                           # 1 時間に 3 回目
        st.assert_called_once()
        sw.assert_not_called()
        self.assertFalse(self.bot.settings.get("xbot_on"))
        self.assertIn("常駐を止めました", self.msgs()[-1])
        self.assertIn("起こし直しても", self.panel(on=False, alive=False))
        self.assertTrue(X.worth_notifying({"kind": "watch", "level": "warn"}))

    def test_alive_worker_is_left_alone(self):
        now = time.time()
        self.store.update_status(heartbeat=now - 19 * 60, version=X.code_version())
        self.w.stale = 1.0
        _, st = self.go(self.w.keep_alive(now))
        st.assert_not_called()
        self.assertIsNone(self.w.stale)
        self.store.update_status(heartbeat=now - 9999)
        self.go(self.w.keep_alive(now), info=(9, now - 5))                                 # 起きたばかり：前の回のしるしが残っているだけ
        self.assertIsNone(self.w.stale)

    def test_version_swap_waits_for_posting(self):
        now = time.time()
        self.store.update_status(heartbeat=now, version="old")
        rid = self.run_row(1, "submitting")
        _, st = self.go(self.w.keep_alive(now))
        st.assert_not_called()                                                             # 投稿の途中では入れ替えない
        self.sql("UPDATE runs SET state='posted' WHERE id=?", rid)
        sw, st = self.go(self.w.keep_alive(now))
        st.assert_called_once_with(600)                                                    # 区切りまで待つ・強くは止めない
        sw.assert_called_once()
        self.w.job = None
        _, st = self.go(self.w.keep_alive(now))
        st.assert_not_called()                                                             # 同じ版への入れ替えをくり返さない


    def test_frozen_worker_told_to_stop_is_cleaned_up(self):
        """「🔌 止める」のあと固まったままの常駐は、強く止めて片づける。起こし直さない・知らせるのは 1 回。"""
        now = time.time()
        self.bot.settings.set("xbot_on", False)
        sw, st = self.stale(now)
        st.assert_called_once_with(90, True)
        sw.assert_not_called()
        self.assertFalse(self.bot.settings.get("xbot_on"))
        self.assertIsNone(self.bot.settings.get("xbot_revives"))                           # 起こし直しの回数には入れない
        for i in range(3):
            self.go(self.w.keep_alive(now + 30 * i), info=None)
        self.assertEqual(len(self.msgs()), 1)
        self.assertIn("強く止めました", self.msgs()[0])
        self.assertTrue(X.worth_notifying(X.events_after(0)[-1]))

    def test_worker_told_to_stop_is_not_killed_while_it_still_answers(self):
        now = time.time()
        self.bot.settings.set("xbot_on", False)
        self.store.update_status(heartbeat=now - 19 * 60, version="old")                   # 版が古くても、止めている途中なら入れ替えない
        self.w.stale = 1.0
        sw, st = self.go(self.w.keep_alive(now))
        st.assert_not_called()
        sw.assert_not_called()
        self.assertEqual(self.msgs(), [])

    def test_unkillable_worker_is_told_once(self):
        self.bot.settings.set("xbot_on", False)
        now = time.time()
        self.store.update_status(heartbeat=now - 21 * 60)
        for _ in range(3):
            self.w.job, self.w.stale = None, time.monotonic() - X.Watch.STALE_HOLD
            self.go(self.w.keep_alive(now), stopped=False)
        self.assertEqual(self.msgs(), ["固まった常駐を止められませんでした。Mac の再起動がいるかもしれません"])

    def test_version_swap_waits_for_login_work(self):
        now = time.time()
        self.store.update_status(heartbeat=now, version="old", login_busy=now - 15 * 60)
        _, st = self.go(self.w.keep_alive(now))
        st.assert_not_called()                                                             # 前のログインに戻す所まで、終わるのを待つ
        for v in (now - 17 * 60, 0, None):                                                 # 16 分をこえたら固まったとみる・していない・古い版
            self.store.update_status(login_busy=v)
            self.assertFalse(X.posting_now(), v)
        _, st = self.go(self.w.keep_alive(now))
        st.assert_called_once_with(600)


class Power(WatchBase):
    def off(self, stopped, alive=True):
        from discord_free import opsreg
        with patch.object(X, "worker_pid", return_value=9 if alive else None), patch.object(X, "stop_worker", return_value=stopped) as st:
            out = asyncio.run(opsreg.REG["xbot_power"].run(self.bot, {"on": "off"}))
        st.assert_called_once_with()                                                       # ボタンからは、強く止めない
        self.assertFalse(self.bot.settings.get("xbot_on"))
        return out

    def test_stop_says_what_happens_next(self):
        self.assertNotIn("ログイン", self.off(True))
        self.assertIn("20分", self.off(False))
        self.assertIn("自動で強く止めます", self.off(False))

    def test_stop_during_login_work_is_told(self):
        self.store.update_status(login_busy=time.time() - 20)
        self.assertIn("ログインの作業の途中", self.off(True))
        self.assertIn("ログインの作業の途中", self.off(False))
        self.assertNotIn("ログイン", self.off(True, alive=False))                          # 前に落ちた常駐の書き残し
        self.store.update_status(login_busy=time.time() - 17 * 60)
        self.assertNotIn("ログイン", self.off(True))


class Notice(WatchBase):
    def seen(self):
        return self.bot.settings.get("xbot_event_seen")

    def test_seen_moves_only_after_delivery(self):
        self.store.log("error", "post", "前の記録")
        self.go(self.w.tell(time.time()))
        self.ch.send.assert_not_awaited()                                                  # はじめて：いまある記録は知らせない
        first = self.seen()
        self.store.log("error", "post", "#1（定期） 3回失敗したのでやめました")
        self.ch.send.side_effect, self.bot.dm.return_value = RuntimeError("x"), False
        now = time.time()
        self.go(self.w.tell(now))
        self.assertEqual(self.seen(), first)                                               # 届いていない → 進めない
        self.bot.dm.assert_awaited_once()                                                  # 管理者の DM もためした
        self.go(self.w.tell(now + 30))
        self.bot.dm.assert_awaited_once()                                                  # すぐには連打しない
        self.bot.dm.return_value = True
        self.go(self.w.tell(now + X.RETRY_SEC))
        self.assertIn("#1（定期）", self.bot.dm.await_args.args[1])
        self.assertGreater(self.seen(), first)
        self.ch.send.side_effect = None
        self.go(self.w.tell(now + 9999))
        self.assertEqual(self.bot.dm.await_count, 2)                                       # 届いたものは、くり返さない

    def test_dedicated_channel_first_and_only_if_private(self):
        self.assertTrue(asyncio.run(X.deliver(self.bot, "あ")))
        self.ch.send.assert_awaited_once()
        self.bot.dm.assert_not_awaited()

        def public(ch, kind):
            raise RuntimeError("ほかの人に見える")
        self.bot.ensure_private = public
        self.assertTrue(asyncio.run(X.deliver(self.bot, "い")))
        self.ch.send.assert_awaited_once()                                                 # 見えるチャンネルには出さない
        self.bot.dm.assert_awaited_once()

    def test_backlog_is_one_message(self):
        self.go(self.w.tell(time.time()))
        for i in range(30):
            self.sql("INSERT INTO events(at, level, kind, msg) VALUES(?,?,?,?)", time.time() - 90000 + i, "error", "post", f"失敗その{i}")
        self.health.stop("dm", "X にチャットを断られました")
        self.go(self.w.tell(time.time()))
        self.ch.send.assert_awaited_once()
        text = self.ch.send.await_args.args[0]
        self.assertIn("31件をまとめました", text)
        self.assertNotIn("失敗その5", text)
        self.assertIn("いま止まっているもの", text)
        self.assertIn("X アプリで見てください", text)
        self.go(self.w.tell(time.time()))
        self.ch.send.assert_awaited_once()

    def burst(self, *kinds):
        self.go(self.w.tell(time.time()))
        for i, k in enumerate(kinds):
            self.sql("INSERT INTO events(at, level, kind, msg) VALUES(?,?,?,?)", time.time(), "warn", k, f"{k}その{i}。" + "長いわけ" * 60)
        self.go(self.w.tell(time.time()))
        self.ch.send.assert_awaited_once()                                                 # 何件あっても 1 通
        self.assertEqual(self.seen(), X.last_event_id())
        text = self.ch.send.await_args.args[0]
        self.assertLess(len(text), 1900)                                                   # 途中で切れていない
        self.assertIn("free:adm:x:handoff", [c.custom_id for c in self.ch.send.await_args.kwargs["view"].children])
        return text

    def test_handoffs_of_one_round_are_all_listed(self):
        text = self.burst(*["handoff"] * 10)
        for i in range(10):
            self.assertIn(f"handoffその{i}。", text)

    def test_many_handoffs_do_not_hide_other_troubles(self):
        text = self.burst("post", "login", *["handoff"] * 12)
        self.assertIn("14件をまとめました", text)
        self.assertIn("postその0", text)
        self.assertIn("loginその1", text)
        self.assertEqual(text.count("handoffその"), 8)
        self.assertIn("ほかに 4件（要対応 4件", text)                                      # 載らなかった分も、件数は必ず出す

    def test_what_is_told(self):
        told = [("health", "error"), ("health", "info"), ("handoff", "warn"), ("post", "warn"), ("post", "error"), ("dm", "error"), ("shadow", "warn")]
        quiet = [("post", "info"), ("dm", "info"), ("ai", "info"), ("insight", "info"), ("mention", "info"), ("dm", "warn")]
        for k, lv in told:
            self.assertTrue(X.worth_notifying({"kind": k, "level": lv}), (k, lv))
        for k, lv in quiet:
            self.assertFalse(X.worth_notifying({"kind": k, "level": lv}), (k, lv))

    def test_buttons_on_notice(self):
        ids = lambda *ev: [c.custom_id for c in getattr(admin.x_notice_view([{"kind": k, "level": "error", "msg": m} for k, m in ev]), "children", [])]  # noqa: E731
        ask = "#1 " + X.load("posting").NEEDS_TEXT
        self.assertEqual(ids(("handoff", ""), ("post", ask), ("health", "")), ["free:adm:x:handoff", "free:adm:x:unsure", "free:adm:x:retry"])
        self.assertEqual(ids(("post", "失敗")), [])
        panel = {c.custom_id for c in admin.XAdminView().children}
        self.assertTrue({"free:adm:x:handoff", "free:adm:x:unsure", "free:adm:x:retry"} <= panel)   # パネルと同じ番号＝再起動しても押せる

    def test_daily_digest_once(self):
        import datetime as dt
        logic = X.load("logic")
        self.sql("INSERT INTO posts(text, at, state, created, done_at) VALUES('a',1,'posted',1,?)", time.time())
        self.go(self.w.tell(time.time()))
        self.bot.settings.set("xbot_digest", "")
        at = dt.datetime.now(logic.JST).replace(hour=21, minute=5).timestamp()
        self.go(self.w.tell(at - 3600))
        self.ch.send.assert_not_awaited()
        self.go(self.w.tell(at))
        self.go(self.w.tell(at + 600))
        self.ch.send.assert_awaited_once()                                                 # 投稿の成功は、1 日 1 通
        self.assertIn("この 24 時間", self.ch.send.await_args.args[0])

    def test_panel_redraw_only_when_changed(self):
        with patch.object(X, "worker_pid", return_value=1):
            self.go(self.w.redraw(1000))
            self.health.ok("stats")
            self.go(self.w.redraw(1030))
            n = self.bot.refresh_panels.await_count
            self.sql("UPDATE health SET last_ok=last_ok-3600 WHERE name='stats'")
            self.go(self.w.redraw(1060))
            self.assertEqual(self.bot.refresh_panels.await_count, n)                       # 「最後 …」だけの変化は、すぐには書きかえない
            self.go(self.w.redraw(1060 + 700))
            self.assertEqual(self.bot.refresh_panels.await_count, n + 1)
            self.health.stop("dm", "だめ")
            self.store.put("dm_enabled", True)
            self.go(self.w.redraw(1060 + 730))
            self.assertEqual(self.bot.refresh_panels.await_count, n + 2)


# ---------------------------------------------------------------- パネルの文
class Panel(Base):
    def test_dm_stop_is_never_shown_as_working(self):
        self.store.put("dm_enabled", True)
        self.store.put("dry_run", False)
        self.store.update_status(logged_in=True, last_dm_check=time.time())
        self.health.ok("dm")
        self.assertIn("DM：🟢 動いています", self.panel())
        self.health.fail("dm", "X にチャットの画面を断られました（403）", rest_sec=6 * 3600)
        t = self.panel()
        self.assertRegex(t, r"DM：🟡 \*\*休んでいます\*\*（.+から）：X にチャットの画面を断られました（403）。.+にまた確かめます")
        self.health.stop("dm", "チャットの暗証番号がいります")
        t = self.panel()
        self.assertIn("DM：⛔ **止まっています**", t)
        self.assertIn("「🔢 チャットの暗証番号」", t)
        self.health.stop("dm", X.load("dm").PIN_WHY)
        self.assertEqual(self.panel().count("🔢"), 1)                                      # 同じ案内を 2 回書かない
        self.health.ok("dm")
        self.assertIn("DM：🟢", self.panel())                                              # 直ったら、注意は必ず消える
        self.store.put("dm_enabled", False)
        self.assertIn("DM：⚪ オフ", self.panel())

    def test_whole_x_closed_and_dead_and_frozen(self):
        self.store.put("mention_reply", True)
        self.health.fail("x", "ログインしていません")
        t = self.panel()
        self.assertIn("X につなぐこと：🟡", t)
        self.assertIn("投稿：🟡 X につながるまで休みです", t)
        self.assertNotIn("：🟢", t)
        self.assertIn("🔴 **止まっています**（自動で起動し直します）", self.panel(alive=False))
        self.assertNotIn("🟢", self.panel(alive=False))
        self.store.update_status(heartbeat=time.time() - 30 * 60)
        self.assertIn("自動で起こし直します", self.panel())
        t = self.panel(on=False)                                                           # 止めてと言ったのに固まっている
        self.assertIn("返事がありません", t)
        self.assertIn("自動で強く止めます", t)
        self.assertNotIn("起こし直します", t)
        self.store.update_status(heartbeat=time.time())
        self.assertIn("止めている途中です", self.panel(on=False))
        self.assertNotIn("Mac で動いています", self.panel(on=False))

    def test_post_line(self):
        self.store.put("max_posts_day", 1)
        X.add_post("これから", "今すぐ")
        self.sql("UPDATE posts SET at=?", time.time() - 3600)
        self.assertIn("予約がまだ出ていません", self.panel())
        self.sql("INSERT INTO posts(text, at, state, created, done_at) VALUES('a',1,'posted',1,?)", time.time())
        self.assertIn("今日の上限（1件）まで出しました", self.panel())
        self.store.update_status(note="今日の投稿は上限（50件）に達したため、明日に回します")
        self.assertNotIn("50件", self.panel())                                             # 終わった注意書きは出さない
        self.store.put("post_hold", "シャドウバンの疑い")
        self.assertIn("投稿を止めています", self.panel())

    def test_needs_owner_is_on_top_and_fits(self):
        self.run_row(5, "needs_check")
        self.sql("INSERT INTO dm_items(conv, msg_key, at) VALUES('c','k',1)")
        for i in range(12):
            X.add_post("長い宣伝の文" * 40, "今すぐ", "毎日")
        for n in ("post", "stats", "shadow", "learn", "profile"):
            self.health.stop(n, "とても長いわけ" * 30)
        t = self.panel()
        self.assertLess(t.index("出たか分からない投稿 1件"), t.index("投稿："))
        self.assertIn("返していない DM 1件", t)
        self.assertIn("プロフィールの招待：⛔", t)
        self.assertLessEqual(len(admin.TITLES["xbot"]) + len(t), 1900)
        self.assertNotIn("管理サイト", t)

    def test_times_do_not_go_stale(self):
        self.assertRegex(X._hm(time.time()), r"^\d\d:\d\d$")
        self.assertRegex(X._hm(time.time() - 3 * 86400), r"^\d\d/\d\d \d\d:\d\d$")


# ---------------------------------------------------------------- 頼みごと・予約の操作
class Commands(Base):
    def test_each_request_is_its_own_row(self):
        a = X.request("check_dm")
        b = X.request("snapshot")
        self.assertNotEqual(a, b)                                                          # あとから押したものが、前の頼みを消さない
        self.assertEqual(X.request("check_dm"), a)                                         # 同じものが待っていれば、足さない
        self.sql("UPDATE commands SET state='running' WHERE id=?", a)
        self.assertNotEqual(X.request("check_dm"), a)
        with self.assertRaises(ValueError):
            X.request("post_now")
        self.assertEqual(set(X.REQUESTS), set(X.load("worker").COMMANDS))                  # 常駐が知っている名前とそろっている

    def test_result_is_said_as_it_is(self):
        cid = X.request("collect_stats")
        text = lambda alive=True: X.command_line(X.command(cid), alive)  # noqa: E731
        self.assertEqual(text()[1], False)
        self.assertNotIn("終わりました", text()[0])
        self.assertIn("まだ始まっていません", text(False)[0])
        for st, word in (("failed", "うまくいきませんでした"), ("empty", "何もしていません"), ("ok", "終わりました")):
            self.sql("UPDATE commands SET state=?, result='数字の話', done=1 WHERE id=?", st, cid)
            got, done = text()
            self.assertTrue(done)
            self.assertIn(word, got)
            self.assertIn("数字の話", got)
            self.assertEqual("✅" in got, st == "ok")
        self.assertIn("数字の話", X.history_text())

    def press(self, fn, client=None):
        ia = SimpleNamespace(response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()), edit_original_response=AsyncMock(),
                             user=SimpleNamespace(id=OWNER), client=client)

        async def main():
            with patch.object(admin, "LIVE_EVERY", 0.01):
                await fn(ia)
                await asyncio.gather(*list(admin._LIVE_TASKS))
        real = asyncio.sleep
        with patch.object(admin.asyncio, "sleep", lambda s: real(0.01)):
            asyncio.run(main())
        return ia

    def test_button_shows_failure(self):
        def later(op):
            cid = real(op)
            self.sql("UPDATE commands SET state='failed', result='いまは休んでいます', done=1 WHERE id=?", cid)
            return cid
        real = X.request
        with patch.object(X, "worker_pid", return_value=5), patch.object(X, "request", side_effect=later):
            ia = self.press(admin.ACTIONS["x_checkdm"])
        last = ia.edit_original_response.await_args.kwargs["content"]
        self.assertIn("⚠️ DM の確認：うまくいきませんでした\nいまは休んでいます", last)
        self.assertNotIn("✅", last)

    def test_retry_button_reopens_only_when_pressed(self):
        self.health.stop("dm", "3 回続けて断られました")
        ia = self.press(admin.ACTIONS["x_retry"])
        kw = ia.response.send_message.await_args.kwargs
        self.assertIn("3 回続けて断られました", kw["embed"].description)
        self.assertEqual(len(kw["view"].children), 2)
        self.assertIsNone(self.one("SELECT 1 AS x FROM commands"))                         # 開いただけでは、X を開かない


class Posts(Base):
    def test_cancel_says_the_truth(self):
        a = X.add_post("x", "今すぐ")["id"]
        self.assertIn("取り消しました", X.post_op(a, "cancel"))
        b = X.add_post("y", "今すぐ")["id"]
        self.sql("UPDATE posts SET state='posting' WHERE id=?", b)
        rid = self.run_row(b, "submitting", submit_at=time.time())
        with self.assertRaisesRegex(ValueError, "もう出るところでした"):
            X.post_op(b, "cancel")
        self.assertEqual(X.post(b)["state"], "posting")
        self.sql("UPDATE runs SET state='preparing' WHERE id=?", rid)
        self.assertIn("取り消しました", X.post_op(b, "cancel"))                            # まだ押していなければ止まる
        self.assertEqual(self.one("SELECT state FROM runs WHERE id=?", rid)["state"], "canceled")
        c = X.add_post("z", "今すぐ", "毎日")["id"]
        self.run_row(c, "submitting", submit_at=time.time(), rep="{}")
        self.assertIn("いまの回は X に出ます", X.post_op(c, "cancel"))
        self.assertEqual(X.post(c)["state"], "canceled")

    def child(self, state, parent, **kw):
        row = {"text": "定期の文", "images": "[]", "at": time.time(), "state": state, "created": time.time(), "done_at": time.time(), "parent": parent, **kw}
        return self.sql(f"INSERT INTO posts({','.join(row)}) VALUES({','.join('?' * len(row))})", *row.values())

    def test_deleting_repeat_keeps_today_count(self):
        p = X.add_post("定期", "今すぐ", "毎日")["id"]
        self.child("posted", p)
        self.child("posted", p)
        times = X.load("posting").posted_times
        self.assertEqual(len(times()), 2)
        X.post_op(p, "delete")
        self.assertIsNone(X.post(p))
        self.assertEqual(len(times()), 2)                                                  # 1 日の上限がゆるまない
        one = self.sql("INSERT INTO posts(text, at, state, created, done_at) VALUES('a',1,'posted',1,?)", time.time())
        with self.assertRaisesRegex(ValueError, "2日たってから"):
            X.post_op(one, "delete")

    def test_repeat_failure_is_listed_and_retried_as_new(self):
        p = X.add_post("定期", "今すぐ", "毎日")["id"]
        c = self.child("failed", p, error="画像ファイルが見つかりません")
        self.child("posted", p)
        self.assertEqual([r["id"] for r in X.results(10, failed=True)], [c])
        self.assertEqual(len(X.results(10)), 2)
        self.assertIn("画像ファイル", X.post_text(X.post(c)))
        self.assertIn("定期の回", X.post_text(X.post(c)))
        self.assertIn("もう一度予約しました", X.post_op(c, "retry"))
        self.assertEqual(X.post(c)["state"], "failed")                                     # 記録は残す
        new = self.one("SELECT * FROM posts ORDER BY id DESC")
        self.assertEqual((new["state"], new["parent"], new["repeat"], new["text"]), ("scheduled", None, None, "定期の文"))
        with self.assertRaises(ValueError):
            X.edit_post(c, "だめ")

    def test_unsure_blocks_retry_until_answered(self):
        a = X.add_post("x", "今すぐ")["id"]
        self.sql("UPDATE posts SET state='failed' WHERE id=?", a)
        rid = self.run_row(a, "needs_check", submit_at=time.time(), rep=None)
        for op in ("retry", "delete"):
            with self.assertRaisesRegex(ValueError, "先に「❓ 出たか答える」"):
                X.post_op(a, op)
        self.assertEqual([r["id"] for r in X.unsure()], [rid])
        self.assertIn("出ていない", X.resolve(rid, False))
        with self.assertRaisesRegex(ValueError, "もう答えが"):
            X.resolve(rid, True)
        self.assertEqual(X.unsure(), [])
        self.assertIn("もう一度予約", X.post_op(a, "retry"))
        b = X.add_post("y", "今すぐ")["id"]
        self.sql("UPDATE posts SET state='failed' WHERE id=?", b)
        X.resolve(self.run_row(b, "needs_check", submit_at=time.time()), True)
        self.assertEqual(X.post(b)["state"], "posted")

    def test_edit_does_not_bring_back_a_passed_time(self):
        p = X.add_post("定期", "今すぐ", "毎日")["id"]
        later = time.time() + 86400
        real = self.store.tx

        def tx():      # 保存の直前に、常駐が次の回へ進めた
            self.sql("UPDATE posts SET at=? WHERE id=?", later, p)
            return real()
        with patch.object(self.store, "tx", tx):
            X.edit_post(p, "直した文")
        self.assertEqual((X.post(p)["at"], X.post(p)["text"]), (later, "直した文"))

    def test_edit_while_waiting(self):
        a = X.add_post("x", "今すぐ")["id"]
        self.sql("UPDATE posts SET state='posting' WHERE id=?", a)
        rid = self.run_row(a, "waiting")
        X.edit_post(a, "直した")                                                           # まだ押していない：文だけは直せる
        self.assertEqual(X.post(a)["text"], "直した")
        with self.assertRaisesRegex(ValueError, "先に「⛔ 取り消す」"):
            X.edit_post(a, "", "今すぐ")
        self.sql("UPDATE runs SET state='submitting' WHERE id=?", rid)
        with self.assertRaisesRegex(ValueError, "もう投稿ボタンを押した"):
            X.edit_post(a, "もう遅い")

    def test_views_have_working_parts(self):
        p = X.add_post("x", "今すぐ")["id"]
        labels = lambda **kw: [c.label for c in admin._x_post_view({**X.post(p), **kw}).children]  # noqa: E731
        self.assertIn("⛔ 取り消す", labels())
        self.assertNotIn("🗑 削除", labels(state="posting"))
        self.assertEqual(labels(state="failed", parent=1), ["🔁 もう一度予約", "🗑 削除"])
        for what in ("plan", "results", "failed"):
            ia = SimpleNamespace(response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()), user=SimpleNamespace(id=OWNER))
            asyncio.run(admin._x_posts(what)(ia))
            kw = ia.response.send_message.await_args.kwargs
            self.assertTrue(kw["embed"].description)
            self.assertGreaterEqual(len(kw["view"].children), 2)                           # 0 件でも、ほかの一覧へ行ける


class Items(Base):
    def test_open_items_done_and_back_to_auto(self):
        now = time.time()
        for i, own in enumerate(("handoff", "stopped", "human")):
            self.sql("INSERT INTO dm_convs(conv, owner) VALUES(?,?)", f"c{i}", own)
        self.sql("INSERT INTO handoffs(conv, msg_hash, who, snippet, at) VALUES('c0','h','だれか','返金',?)", now - 100)
        self.sql("INSERT INTO dm_items(conv, msg_key, why, snippet, at) VALUES('c1','k','「停止」と言われた','',?)", now)
        rows = X.open_items()
        self.assertEqual([r["key"][0] for r in rows], ["h", "i"])                          # 要対応が先
        self.assertIn("「停止」と言われた", X.item_text(rows[1]))
        keys = [r["key"] for r in rows]
        self.assertIn("2件", X.items_done(keys))
        with self.assertRaises(ValueError):
            X.items_done(keys)
        self.assertEqual(X.open_items(), [])
        self.assertEqual(self.one("SELECT owner FROM dm_convs WHERE conv='c0'")["owner"], "handoff")   # 対応ずみにしただけでは、自動に戻さない
        self.assertIn("1つの会話", X.back_to_auto(keys))
        rows = X._q("SELECT owner, until FROM dm_convs ORDER BY conv")
        self.assertEqual([r["owner"] for r in rows], ["auto", "stopped", "human"])        # 「停止」と言われた会話は、戻さない
        self.assertAlmostEqual(rows[0]["until"], now, delta=60)      # この時刻より前の手の返事は、もう数えない（dm.decide）

    def test_invite_note(self):
        url = "https://discord." + "gg/"
        self.store.put("invite_override", {"url": url + "NowUsed1", "until": time.time() + 999})
        self.assertIn("別のリンク", X.invite_note(url + "ShopOnly2"))
        self.assertIn("出しているリンクの数", X.invite_note(url + "NowUsed1"))
        self.store.put("invite_override", {})
        self.assertEqual(X.invite_note(url + "a"), "")

    def test_unread_numbers_are_not_zero(self):
        self.sql("INSERT INTO post_stats(id, text, posted, views, likes, checked) VALUES('1','読めた',?,1200,NULL,1)", time.time())
        self.sql("INSERT INTO post_stats(id, text, posted, views, checked) VALUES('2','読めない',?,NULL,1)", time.time())
        t = X.insights_text()
        self.assertIn("👁 1,200・❤️ —", t)
        self.assertNotIn("読めない", t)


# ---------------------------------------------------------------- バックアップ
class Backup(Base):
    def setUp(self):
        super().setUp()
        self.shop = self.root / "shop"
        (self.shop / "paypay").mkdir(parents=True)

    def build(self):
        raw = M.build_archive(self.shop, self.root / "none.env", xbot_db=self.data / "xbot.sqlite3")
        self.assertLessEqual(len(M.encrypt(raw, "A" * 43 + "=")), M.BACKUP_MAX)            # 送れる大きさ（暗号化のあと）に、かならず入る
        tar = tarfile.open(fileobj=io.BytesIO(raw))
        return tar, tar.getnames()

    def db_of(self, tar):
        p = self.root / "snap.sqlite3"
        p.write_bytes(tar.extractfile("xbot/xbot.sqlite3").read())
        return sqlite3.connect(p)

    def fill(self, n, age_days, size=700):
        with self.store.db() as d:
            for i in range(n):
                t = time.time() - age_days * 86400
                d.execute("INSERT INTO posts(text, at, state, created, done_at, parent) VALUES(?,?,'posted',?,?,1)", (os.urandom(size // 2).hex(), t, t, t))

    def test_old_limit_is_gone_and_plans_stay(self):
        p = X.add_post("予約の文", "今すぐ", "毎日")["id"]
        self.fill(3000, 10)                                                                # 前の上限（150 万バイト）をこえる大きさ
        self.fill(5, 200)
        tar, names = self.build()
        self.assertIn("xbot/xbot.sqlite3", names)
        self.assertGreater(tar.getmember("xbot/xbot.sqlite3").size, 1_500_000)
        self.assertEqual(M.xbot_note(), ("", ""))
        db = self.db_of(tar)
        self.assertEqual(db.execute("SELECT text FROM posts WHERE id=?", (p,)).fetchone()[0], "予約の文")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM posts WHERE done_at<?", (time.time() - 90 * 86400,)).fetchone()[0], 0)
        db.close()

    def test_shop_data_first_and_reason_is_told(self):
        X.add_post("予約の文", "今すぐ")
        (self.shop / "paypay" / "ledger.bin").write_bytes(os.urandom(1_300_000))
        with self.store.db() as d:
            d.execute("INSERT INTO rules(name, kind, reply, created) VALUES('r','always',?,1)", (os.urandom(300_000).hex(),))
        tar, names = self.build()
        self.assertIn("data/paypay/ledger.bin", names)
        self.assertNotIn("xbot/xbot.sqlite3", names)
        key, text = M.xbot_note()
        self.assertEqual(key, "db")
        self.assertRegex(text, r"予約・ルール.+上限をこえます（全体で\d\.\dMB")

    def test_images_go_in_when_they_fit(self):
        X.add_post("小", "今すぐ", "", [("a.png", os.urandom(1000))])
        X.add_post("大", "今すぐ", "", [("b.png", os.urandom(2_000_000))])
        done = X.add_post("出た", "今すぐ", "", [("c.png", os.urandom(500))])["id"]
        self.sql("UPDATE posts SET state='posted' WHERE id=?", done)
        _, names = self.build()
        self.assertEqual(sum(n.startswith("xbot/uploads/") for n in names), 1)
        self.assertRegex(M.xbot_note()[1], r"予約の画像 1枚（2\.0MB）")
        with patch.object(M, "_post", return_value={"name": "n"}), patch.object(M, "ready", return_value=True), \
                patch.dict(os.environ, {"MAC_BACKUP_KEY": "A" * 43 + "="}), patch.object(M, "_xbot_db", return_value=self.data / "xbot.sqlite3"), \
                patch.object(M, "_data_root", return_value=self.shop), patch.object(M, "ENV_FILE", self.root / "none.env"):
            self.assertIn("入っていないもの", M.send_backup())

    def test_broken_db_is_told_not_hidden(self):
        (self.data / "xbot.sqlite3").write_bytes(b"not a database" * 100)
        for f in self.data.glob("xbot.sqlite3-*"):
            f.unlink()
        _, names = self.build()
        self.assertIn("backup.json", names)
        self.assertIn("写せませんでした", M.xbot_note()[1])


class BackupNotice(WatchBase):
    def test_told_once_per_change(self):
        self.go(self.w.tell(time.time()))
        M._xnote.update(key="db", text="X のバックアップに入っていないものがあります。台帳")
        for _ in range(3):
            self.go(self.w.tell(time.time()))
        self.ch.send.assert_awaited_once()
        self.assertIn("バックアップに入っていない", self.ch.send.await_args.args[0])

    def test_told_again_after_it_was_fixed(self):
        self.go(self.w.tell(time.time()))
        bad = {"key": "db", "text": "X のバックアップに入っていないものがあります。台帳"}
        M._xnote.update(bad)
        self.go(self.w.tell(time.time()))
        M._xnote.update(key=None, text="")                                                 # ボットの再起動（まだ控えを作っていない）：覚えたまま
        self.go(self.w.tell(time.time()))
        M._xnote.update(bad)
        self.go(self.w.tell(time.time()))
        self.ch.send.assert_awaited_once()
        shop = self.root / "shop"
        shop.mkdir()
        M.build_archive(shop, self.root / "none.env", xbot_db=self.data / "xbot.sqlite3")   # 次の控えは、全部入った
        self.assertEqual(M.xbot_note(), ("", ""))
        self.go(self.w.tell(time.time()))
        self.assertEqual(self.bot.settings.get("xbot_backup_told"), "")
        self.sql("UPDATE events SET last=last-90000, at=at-90000 WHERE kind='watch'")       # 次の日
        M._xnote.update(bad)
        self.go(self.w.tell(time.time()))
        self.assertEqual(self.ch.send.await_count, 2)

    def test_not_built_yet_is_not_the_same_as_nothing_missing(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("maclink_fresh", M.__file__)
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        self.assertIsNone(fresh.xbot_note()[0])


if __name__ == "__main__":
    unittest.main()
