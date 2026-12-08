"""🤝 Muse Bridge（discord_free/musebridge.py とボットのつなぎ）。GitHub の代わりに一時フォルダの git を使う。"""
import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import musebridge as M
from discord_free import support as S

OWNER = 1


def git(*a, cwd):
    subprocess.run(["git", *a], cwd=str(cwd), check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.remote = t / "remote.git"
        git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=t)
        self.muse = t / "muse"                                  # Muse の手元（お願いを置く側）
        git("clone", "-q", str(self.remote), str(self.muse), cwd=t)
        (self.muse / "README.md").write_text("x")
        git("add", "-A", cwd=self.muse)
        git("commit", "-qm", "init", cwd=self.muse)
        git("push", "-q", "origin", "HEAD:main", cwd=self.muse)
        self.p = [patch.object(M, "REMOTE", str(self.remote)), patch.object(M, "REPO_DIR", t / "mac")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def put(self, rid, tool, inp, reason="テスト", name=None):
        d = self.muse / "requests" / "inbox"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name or rid}.json").write_text(json.dumps({"id": rid, "tool": tool, "input": inp, "reason": reason}, ensure_ascii=False))
        git("add", "-A", cwd=self.muse)
        git("commit", "-qm", f"req {rid}", cwd=self.muse)
        git("pull", "-q", "--rebase", cwd=self.muse)
        git("push", "-q", "origin", "HEAD:main", cwd=self.muse)

    def muse_pull(self):
        git("pull", "-q", "--rebase", cwd=self.muse)


class Parse(Base):
    def test_parse_and_classify(self):
        M.clone()
        d = M.REPO_DIR / "requests" / "inbox"
        d.mkdir(parents=True)
        (d / "ok-1.json").write_text(json.dumps({"id": "ok-1", "tool": "read_log", "input": {"lines": 5, "contains": ""}}))
        (d / "bad-id.json").write_text(json.dumps({"id": "other", "tool": "read_log", "input": {}}))
        (d / "notjson.json").write_text("{x")
        self.assertEqual(M.parse(d / "ok-1.json")["tool"], "read_log")
        for name in ("bad-id.json", "notjson.json"):
            with self.assertRaises(M.BridgeError):
                M.parse(d / name)
        view, change = {"sales": object()}, {"pause_set": object()}
        cases = [("read_log", {}, "auto"), ("run_view_operation", {"name": "sales"}, "auto"),
                 ("run_view_operation", {"name": "pp_send"}, "refuse"), ("request_change_operation", {"name": "pause_set"}, "approve"),
                 ("request_change_operation", {"name": "pp_send_money"}, "refuse"), ("run_shell", {"command": "ls"}, "approve"),
                 ("run_shell", {"command": "cat ~/.catsdaiko5.env"}, "refuse"), ("deploy", {}, "approve"),
                 ("edit_file", {}, "refuse"), ("commit_and_push", {}, "refuse"), ("rm_rf", {}, "refuse")]
        for tool, inp, want in cases:
            got, why = M.classify({"tool": tool, "input": inp, "id": "x", "reason": ""}, view, change)
            self.assertEqual(got, want, (tool, inp, why))
        _k, why = M.classify({"tool": "edit_file", "input": {}, "id": "x", "reason": ""}, view, change)
        self.assertIn("PR", why)                                                        # コードは PR で

    def test_risk_field_is_ignored(self):
        """Muse が risk: auto と書いても、変える操作は承認になる（Mac が決める）。"""
        got, _ = M.classify({"tool": "request_change_operation", "input": {"name": "pause_set"}, "risk": "auto", "id": "x", "reason": ""},
                            {}, {"pause_set": object()})
        self.assertEqual(got, "approve")


class Cycle(Base):
    def _bot(self):
        from discord_free import bot as B
        settings = S.Settings(os.path.join(self.tmp.name, "s.json"))
        settings.set("muse_on", True)
        ch = SimpleNamespace(send=AsyncMock())
        bot = SimpleNamespace(settings=settings, cfg=SimpleNamespace(owners={OWNER}), alert=AsyncMock(), dm=AsyncMock(),
                              _panel_channel=lambda k: ch if k == "muse" else None,
                              admin_ai_tool=AsyncMock(return_value=("ログの中身 token=sk-ant-abc123secret", False)),
                              admin_ai_status=AsyncMock(return_value="状態：元気"), free=SimpleNamespace(A=SimpleNamespace(paypay_gateway=None)))
        for name in ("muse_cycle", "muse_tool", "muse_card", "muse_status_text", "_muse_owner", "muse_decide", "muse_run", "muse_notice"):
            setattr(bot, name, getattr(B.FreeBot, name).__get__(bot))
        return bot, ch

    def test_full_cycle(self):
        bot, ch = self._bot()
        self.put("r-auto", "read_log", {"lines": 10, "contains": ""})
        self.put("r-edit", "edit_file", {"path": "x", "old_text": "a", "new_text": "b", "reason": ""})
        self.put("r-op", "request_change_operation", {"name": "pause_set", "args": [{"name": "game", "value": "tsum"},
                                                                                   {"name": "state", "value": "stop"}]}, "テストで止めたい")
        self.put("r-bad", "x", {}, name="r-badname")                                     # id とファイル名が違う
        with patch("discord_free.admin.sales_text", return_value="今日 0円"):
            n = asyncio.run(bot.muse_cycle())
        self.assertEqual(n, 4)
        self.muse_pull()
        res = {p.stem: p.read_text() for p in (self.muse / "results").glob("*.md")}
        self.assertIn("✅ 完了", res["r-auto"])
        self.assertNotIn("sk-ant-abc123secret", res["r-auto"])                           # 秘密は伏せ字
        self.assertIn("🚫 受け付けない", res["r-edit"])
        self.assertIn("⏳ オーナーの承認待ち", res["r-op"])
        self.assertIn("🚫", res["r-badname"])
        self.assertTrue((self.muse / "requests" / "done" / "r-auto.json").exists())
        self.assertTrue((self.muse / "requests" / "waiting" / "r-op.json").exists())
        self.assertTrue((self.muse / "requests" / "refused" / "r-edit.json").exists())
        self.assertFalse(list((self.muse / "requests" / "inbox").glob("*.json")))
        self.assertTrue((self.muse / "status" / "latest.md").exists())
        self.assertTrue((self.muse / "operations.md").exists())
        card = ch.send.await_args
        self.assertIn("Muse からのお願い", card.args[0])
        self.assertEqual([c.item.custom_id for c in card.kwargs["view"].children], ["muse:ok:r-op", "muse:no:r-op"])
        # ✅ → 台帳で実行 → 結果を書き直して done へ
        ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                             edit_message=AsyncMock()), message=SimpleNamespace(content="カード", edit=AsyncMock()))
        with patch("discord_free.opsreg.call", AsyncMock(return_value={"ok": True, "title": "受付の停止", "text": "止めました"})) as call:
            asyncio.run(bot.muse_decide(ia, "r-op", True))
        self.assertEqual(call.await_args.args[1], "pause_set")
        self.assertEqual(call.await_args.kwargs["who"], OWNER)
        self.muse_pull()
        self.assertIn("✅ 完了", (self.muse / "results" / "r-op.md").read_text())
        self.assertTrue((self.muse / "requests" / "done" / "r-op.json").exists())
        ia2 = SimpleNamespace(user=SimpleNamespace(id=OWNER), response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                              edit_message=AsyncMock()), message=SimpleNamespace(content="カード", edit=AsyncMock()))
        asyncio.run(bot.muse_decide(ia2, "r-op", True))
        self.assertIn("もう終わった", ia2.response.edit_message.await_args.kwargs["content"])   # 2回目は何もしない

    def test_shell_needs_unlock_and_others_refused(self):
        bot, _ch = self._bot()
        self.put("r-sh", "run_shell", {"command": "echo hi", "reason": "確認"})
        with patch("discord_free.admin.sales_text", return_value=""):
            asyncio.run(bot.muse_cycle())
        ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                             edit_message=AsyncMock()), message=SimpleNamespace(content="カード", edit=AsyncMock()))
        from discord_free import admin
        with patch.object(admin.console, "unlocked", return_value=0), patch("discord_free.adminai.do_exec") as ex:
            asyncio.run(bot.muse_decide(ia, "r-sh", True))
            ex.assert_not_called()                                                     # 暗証番号なしでは動かさない
        self.assertIn("暗証番号", ia.response.send_message.await_args.args[0])
        stranger = SimpleNamespace(user=SimpleNamespace(id=99), response=SimpleNamespace(send_message=AsyncMock()))
        asyncio.run(bot.muse_decide(stranger, "r-sh", True))
        self.assertEqual(stranger.response.send_message.await_args.args[0], "この操作は管理者だけができます。")

    def test_free_mode_runs_without_card(self):
        bot, ch = self._bot()
        bot.settings.set("muse_free", True)                                              # 🔓 承認なしモード（2026-12-08）
        self.put("f-sh", "run_shell", {"command": "echo hi"}, "確認")
        self.put("f-op", "request_change_operation", {"name": "pause_set", "args": []})
        self.put("f-edit", "edit_file", {"path": "x"})
        with patch("discord_free.admin.sales_text", return_value=""), \
             patch("discord_free.adminai.do_exec", return_value="終了コード 0\nhi") as ex, \
             patch("discord_free.opsreg.call", AsyncMock(return_value={"ok": True, "title": "t", "text": "済"})) as call, \
             patch("discord_free.admin.console.audit"):
            asyncio.run(bot.muse_cycle())
        ex.assert_called_once()
        self.assertEqual(call.await_args.args[1], "pause_set")
        self.muse_pull()
        self.assertIn("✅ 完了", (self.muse / "results" / "f-sh.md").read_text())
        self.assertIn("✅ 完了", (self.muse / "results" / "f-op.md").read_text())
        self.assertIn("🚫", (self.muse / "results" / "f-edit.md").read_text())           # ファイル直接書き換えは引き続き PR で
        self.assertFalse(list((self.muse / "requests" / "waiting").glob("*.json")) if (self.muse / "requests" / "waiting").exists() else [])
        sent = [c.args[0] for c in ch.send.await_args_list]
        self.assertTrue(any("承認なしで実行" in t and "echo hi" in t for t in sent))
        self.assertTrue(all("view" not in c.kwargs for c in ch.send.await_args_list))  # 承認カード（ボタン）は出さない

    def test_rate_limit_and_off(self):
        bot, _ch = self._bot()
        with patch.object(M, "PER_HOUR", 1):
            self.put("a1", "bot_status", {})
            self.put("a2", "bot_status", {})
            with patch("discord_free.admin.sales_text", return_value=""):
                asyncio.run(bot.muse_cycle())
        self.muse_pull()
        self.assertTrue((self.muse / "requests" / "inbox" / "a2.json").exists())        # 上限の分は次の回に

    def test_tick_off(self):
        from discord_free import bot as B
        b = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s2.json")), MUSE_EVERY=0, muse_cycle=AsyncMock(),
                            muse_ssh_tick=AsyncMock())
        asyncio.run(B.FreeBot.muse_tick(b))
        b.muse_cycle.assert_not_called()                                                # 止めているときは取り込まない


class Deploy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.origin = t / "o.git"
        git("init", "-q", "--bare", "-b", "discord-free", str(self.origin), cwd=t)
        self.dev = t / "dev"
        git("clone", "-q", str(self.origin), str(self.dev), cwd=t)
        (self.dev / "a").write_text("1")
        git("checkout", "-q", "-b", "discord-free", cwd=self.dev)
        git("add", "-A", cwd=self.dev)
        git("commit", "-qm", "one", cwd=self.dev)
        git("push", "-q", "origin", "discord-free", cwd=self.dev)
        self.shop = t / "shop"
        git("clone", "-q", "-b", "discord-free", str(self.origin), str(self.shop), cwd=t)
        self.home = t / "home"
        (self.home / "catsdaiko-host").mkdir(parents=True)
        self.p = [patch.object(M, "SHOP_REPO", self.shop), patch.object(Path, "home", return_value=self.home)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def _new_commit(self):
        (self.dev / "a").write_text("2")
        git("commit", "-qam", "two", cwd=self.dev)
        git("push", "-q", "origin", "discord-free", cwd=self.dev)

    def test_nothing_new(self):
        self.assertIn("新しいコミットはありません", M.deploy())
        self.assertFalse((self.home / "catsdaiko-host" / "restart.request").exists())

    def test_tests_fail_no_restart(self):
        self._new_commit()
        real = subprocess.run
        with patch.object(M.subprocess, "run", side_effect=lambda a, **k: SimpleNamespace(returncode=1, stdout="失敗: x", stderr="")
                          if a[:2] == ["bash", "tools/run_tests.sh"] else real(a, **k)):
            out = M.deploy()
        self.assertIn("テストが通らなかった", out)
        self.assertFalse((self.home / "catsdaiko-host" / "restart.request").exists())

    def test_tests_pass_restart(self):
        self._new_commit()
        self.assertIn("two", M.pending_commits())
        real = subprocess.run
        with patch.object(M.subprocess, "run", side_effect=lambda a, **k: SimpleNamespace(returncode=0, stdout="すべて成功", stderr="")
                          if a[:2] == ["bash", "tools/run_tests.sh"] else real(a, **k)):
            out = M.deploy()
        self.assertTrue(out.startswith("✅"), out)
        self.assertTrue((self.home / "catsdaiko-host" / "restart.request").exists())

    def test_wrong_branch(self):
        git("checkout", "-q", "-b", "other", cwd=self.shop)
        self.assertIn("discord-free ではありません", M.deploy())


class Ssh(Base):
    """🔑 SSH の入口（musessh.py・2026-12-08）。sshd・Tor は起こさない（設定・鍵・ログだけ）。"""
    KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGb4Qm1n2v3x0yYkqk6Jm8jq6f0n1Zl2cS6b2W3uY4Zs muse@cloud"

    def setUp(self):
        super().setUp()
        from discord_free import musessh
        self.S = musessh
        self.p2 = patch.object(musessh, "DIR", Path(self.tmp.name) / "ssh")
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        super().tearDown()

    def test_keys(self):
        S2 = self.S
        self.assertTrue(S2.check_key("-----BEGIN OPENSSH PRIVATE KEY-----"))           # 秘密鍵・変な形は断る
        self.assertTrue(S2.check_key(self.KEY + "\nssh-ed25519 AAAA"))                  # 鍵は1つ・1行だけ
        self.assertEqual(S2.check_key(self.KEY), "")
        self.assertTrue(S2.add_key(self.KEY).startswith("✅ 鍵を登録"))
        self.assertIn("もう登録", S2.add_key(self.KEY))
        self.assertEqual(len(S2.keys()), 1)
        cfg = (S2.DIR / "sshd_config").read_text()
        for must in ("ListenAddress 127.0.0.1", "PasswordAuthentication no", "PermitRootLogin no"):
            self.assertIn(must, cfg)
        self.assertIn("HiddenServicePort 22 127.0.0.1:2222", (S2.DIR / "torrc").read_text())
        self.assertIn("ProxyCommand", S2.how_to())
        S2.clear_keys()
        self.assertEqual(S2.keys(), [])

    def test_logins(self):
        self.S.DIR.mkdir(parents=True)
        (self.S.DIR / "sshd.log").write_text("x\nAccepted publickey for u from 127.0.0.1 port 1 ssh2: ED25519 SHA256:abc\n")
        lines, pos = self.S.new_logins(0)
        self.assertEqual(len(lines), 1)
        self.assertEqual(self.S.new_logins(pos)[0], [])                                 # 同じ行は2回知らせない

    def test_classify_and_always_ask(self):
        req = {"id": "k", "tool": "register_ssh_key", "input": {"public_key": "nope"}, "reason": ""}
        self.assertEqual(M.classify(req, {}, {})[0], "refuse")
        req["input"]["public_key"] = self.KEY
        self.assertEqual(M.classify(req, {}, {})[0], "approve")
        self.assertIn("register_ssh_key", M.ALWAYS_ASK)                                 # 承認なしモードでも聞く
        self.assertIn("register_ssh_key", M.APPROVE_EXEC)                               # ✅＋暗証番号


class Fast(Base):
    def test_remote_changed(self):
        M.clone()
        self.assertFalse(M.remote_changed())
        self.put("n1", "bot_status", {})                                           # Muse が新しいお願いを push
        self.assertTrue(M.remote_changed())
        M.pull()
        self.assertFalse(M.remote_changed())


class Panel(unittest.TestCase):
    def test_registered(self):
        from discord_free import admin, core
        from discord_free import bot as B
        self.assertIn("muse", core.PANEL_KINDS)
        self.assertIn("muse", B.PRIVATE_KINDS)
        v = admin.VIEWS["muse"]()
        self.assertTrue(all(c.custom_id.startswith("free:adm:muse:") for c in v.children))
        self.assertTrue(all(admin.ACTIONS.get("muse_" + c.custom_id.split(":")[-1]) for c in v.children))
        from discord_free import opsreg
        self.assertEqual(opsreg.REG["muse_free_on"].kind, "console")                    # 入れるのは二段構え
        self.assertEqual(opsreg.REG["muse_free_off"].kind, "change")                    # 切るのはいつでも
        self.assertEqual(opsreg.REG["muse_ssh_on"].kind, "console")
        self.assertEqual(opsreg.REG["muse_ssh_off"].kind, "change")


if __name__ == "__main__":
    unittest.main()
