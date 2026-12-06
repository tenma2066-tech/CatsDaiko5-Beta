"""🤖 管理AI（discord_free/adminai.py とボットのつなぎ）。API は偽物で動かす（お金はかからない）。"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import adminai as AI
from discord_free import bot as B
from discord_free import opsreg

OWNER, OTHER = 333333333333333333, 444


def block(**kw):
    return SimpleNamespace(**kw)


def resp(content, stop="end_turn", **usage):
    u = SimpleNamespace(input_tokens=usage.get("i", 1000), output_tokens=usage.get("o", 200),
                        cache_creation_input_tokens=0, cache_read_input_tokens=usage.get("cr", 0))
    return SimpleNamespace(content=content, stop_reason=stop, usage=u)


class FakeClient:
    """messages.create を、決めた順に返す。渡された引数を控える。"""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return self.replies.pop(0)


class Basics(unittest.TestCase):
    def test_tools_are_strict_and_stable(self):
        ts = AI.tools()
        self.assertEqual(ts, AI.tools())                                         # 毎回同じ（キャッシュが効く）
        for t in ts:
            self.assertTrue(t["strict"])
            sch = t["input_schema"]
            self.assertFalse(sch["additionalProperties"])
            self.assertEqual(sorted(sch["required"]), sorted(sch["properties"]))  # strict は全部 required

    def test_request_shape(self):
        conv = AI.Conversation("opus", OWNER)
        conv.messages = [{"role": "user", "content": "hi"}]
        fc = FakeClient([resp([block(type="text", text="ok")])])
        conv.request(fc)
        kw = fc.calls[0]
        self.assertEqual(kw["model"], "claude-opus-5-5")
        self.assertEqual(kw["output_config"], {"effort": "high"})
        self.assertEqual((kw["fallbacks"], kw["betas"]), ("default", [AI.FALLBACK_BETA]))   # 断られたときの別モデル
        self.assertNotIn("thinking", kw)                                         # 5.5 は考えるのを止められない（送らない）
        self.assertNotIn("tool_choice", kw)
        self.assertEqual(AI.Conversation("sonnet", OWNER).model, "claude-sonnet-5-5")

    def test_redact(self):
        s = AI.redact("Authorization: Bearer abc.def-123 / https://pay.paypay.ne.jp/AbCd1234 / https://kyash.me/payments/xyz_9 "
                      "/ token=supersecret / " + "x" * 50 + " / sk-ant-api03-zzz")
        for secret in ("abc.def-123", "AbCd1234", "xyz_9", "supersecret", "x" * 50, "sk-ant-api03-zzz"):
            self.assertNotIn(secret, s)

    def test_read_log_filters_and_redacts(self):
        d = tempfile.mkdtemp()
        p = Path(d) / "app.log"
        p.write_text("ok line\nerror: boom Bearer SECRETTOKEN\nother\n", encoding="utf-8")
        out = AI.read_log(10, "error", path=p)
        self.assertIn("error: boom", out)
        self.assertNotIn("SECRETTOKEN", out)
        self.assertNotIn("other", out)

    def test_read_source_stays_in_repo(self):
        self.assertIn("class Conversation", AI.read_source("discord_free/adminai.py", 1, 400) + AI.search_source("class Conversation"))
        for bad in ("../../.catsdaiko5.env", "/etc/passwd", ".venv/pyvenv.cfg", ".git/config", "discord_free/__pycache__/x.pyc"):
            self.assertIn("読めない", AI.read_source(bad, 1, 10), bad)
        self.assertIn("全", AI.read_source("discord_free/adminai.py", 1, 5000))   # 400行までに切る
        self.assertIn("2文字以上", AI.search_source("x"))

    def test_operations_exclude_dangerous(self):
        view, change = AI.operations(opsreg.REG)
        self.assertNotIn("pp_scan_preview", view)                                # 外のURLを取りに行く
        for n in ("pp_send", "pp_payout", "con_cmd", "private_viewers_set", "pp_login_start", "force_restart", "psp_bulk"):
            self.assertNotIn(n, change)
        self.assertTrue(all(o.kind == "view" for o in view.values()))
        self.assertTrue(all(o.kind == "change" for o in change.values()))       # お金・遠隔（二段構え）は出さない
        self.assertIn("pause_set", change)
        self.assertIn("kind=change", AI.operations_text(opsreg.REG))

    def test_cost(self):
        u = SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        self.assertAlmostEqual(AI.cost_yen("sonnet", u), (2.0 + 1.0) * AI.USD_JPY)
        self.assertAlmostEqual(AI.cost_yen("opus", u), (4.0 + 2.0) * AI.USD_JPY)


class Loop(unittest.TestCase):
    def test_view_tools_run_and_answer(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "状態は？")
        r1 = resp([block(type="tool_use", id="t1", name="bot_status", input={})], "tool_use")
        fc = FakeClient([r1, resp([block(type="text", text="元気です")])])
        execute = AsyncMock(return_value=("動いている", False))
        out = asyncio.run(AI.step(conv, fc, execute))
        self.assertEqual(out, {"texts": ["元気です"], "approvals": []})
        execute.assert_awaited_once_with("bot_status", {})
        roles = [m["role"] for m in conv.messages]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])
        self.assertEqual(conv.messages[2]["content"][0]["tool_use_id"], "t1")
        self.assertIs(conv.messages[1]["content"], r1.content)                  # 返ってきた中身をそのまま戻す（考えた跡も消さない）
        self.assertGreater(conv.cost, 0)

    def test_change_waits_for_owner_then_continues(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "ツムを止めて")
        ask = block(type="tool_use", id="c1", name="request_change_operation",
                    input={"name": "pause_set", "args": [{"name": "game", "value": "tsum"}, {"name": "state", "value": "stop"}],
                           "reason": "頼まれたため"})
        look = block(type="tool_use", id="v1", name="bot_status", input={})
        fc = FakeClient([resp([look, ask], "tool_use"), resp([block(type="text", text="止めました")])])
        execute = AsyncMock(return_value=("状態", False))
        out = asyncio.run(AI.step(conv, fc, execute))
        self.assertEqual([b.id for b in out["approvals"]], ["c1"])               # 状態を変える操作は、ここで止まる
        execute.assert_awaited_once_with("bot_status", {})                       # 見るだけの道具は実行した
        self.assertEqual(len(fc.calls), 1)
        self.assertFalse(AI.decide(conv, "nope", "x", False))                    # 知らない番号は無視
        self.assertTrue(AI.decide(conv, "c1", "止めました（台帳）", False))
        last = conv.messages[-1]
        self.assertEqual([r["tool_use_id"] for r in last["content"]], ["v1", "c1"])   # 結果は1つのメッセージにまとめる
        out2 = asyncio.run(AI.step(conv, fc, execute))
        self.assertEqual(out2["texts"], ["止めました"])

    def test_new_message_while_waiting_declines_pending(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "a")
        ask = block(type="tool_use", id="c1", name="request_change_operation", input={"name": "pause_set", "args": [], "reason": ""})
        asyncio.run(AI.step(conv, FakeClient([resp([ask], "tool_use")]), AsyncMock()))
        AI.add_user(conv, "やっぱりいい")
        content = conv.messages[-1]["content"]
        self.assertEqual(content[0]["tool_use_id"], "c1")
        self.assertTrue(content[0]["is_error"])
        self.assertEqual(content[-1], {"type": "text", "text": "やっぱりいい"})
        self.assertEqual(conv.pending, [])

    def test_refusal_and_round_limit(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "x")
        out = asyncio.run(AI.step(conv, FakeClient([resp([], "refusal")]), AsyncMock()))
        self.assertIn("答えられませんでした", out["texts"][-1])
        conv2 = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv2, "x")
        loop = [resp([block(type="tool_use", id=f"t{i}", name="bot_status", input={})], "tool_use") for i in range(AI.MAX_ROUNDS)]
        out2 = asyncio.run(AI.step(conv2, FakeClient(loop), AsyncMock(return_value=("s", False))))
        self.assertIn("上限", out2["texts"][-1])                                  # 使いすぎよけ

    def test_tool_crash_is_reported_not_raised(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "x")
        fc = FakeClient([resp([block(type="tool_use", id="t1", name="bot_status", input={})], "tool_use"),
                         resp([block(type="text", text="だめでした")])])
        out = asyncio.run(AI.step(conv, fc, AsyncMock(side_effect=RuntimeError("boom"))))
        self.assertEqual(out["texts"], ["だめでした"])
        self.assertTrue(conv.messages[2]["content"][0]["is_error"])


def fake_bot(**kw):
    sent = []
    ch = SimpleNamespace(id=55, send=AsyncMock(side_effect=lambda *a, **k: sent.append((a, k))),
                         typing=lambda: _Typing())
    fake = SimpleNamespace(cfg=SimpleNamespace(owners={OWNER}), admin_ai={}, settings=SimpleNamespace(get=lambda k, d=None: d),
                           **kw)
    for name in ("admin_ai_tool", "admin_ai_run", "admin_ai_decide", "admin_ai_conv"):
        setattr(fake, name, getattr(B.FreeBot, name).__get__(fake))
    fake.admin_ai_status = AsyncMock(return_value="状態")
    return fake, ch, sent


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class BotSide(unittest.TestCase):
    def test_view_tool_only_runs_allowed_ops(self):
        fake, _ch, _s = fake_bot()
        conv = AI.Conversation("sonnet", OWNER)
        with patch.object(opsreg, "call", AsyncMock(return_value={"ok": True, "title": "t", "text": "x"})) as call:
            out, err = asyncio.run(fake.admin_ai_tool(conv, "run_view_operation", {"name": "pp_send", "args": []}))
            self.assertTrue(err)                                                 # お金の操作は「見る」では呼べない
            call.assert_not_awaited()
            out, err = asyncio.run(fake.admin_ai_tool(conv, "run_view_operation", {"name": "jobs", "args": []}))
            self.assertFalse(err)
            self.assertEqual(call.await_args.kwargs["who"], OWNER)               # 台帳はオーナーとして呼ぶ（管理者の確認も通る）
            self.assertEqual(call.await_args.kwargs["via"], "discord")

    def test_run_posts_answer_and_approval_card(self):
        fake, ch, sent = fake_bot()
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "止めて")
        ask = block(type="tool_use", id="c1", name="request_change_operation",
                    input={"name": "pause_set", "args": [{"name": "game", "value": "tsum"}], "reason": "頼まれたため"})
        bad = block(type="tool_use", id="c2", name="request_change_operation", input={"name": "pp_send", "args": [], "reason": ""})
        fc = FakeClient([resp([block(type="text", text="止めますね"), ask, bad], "tool_use")])
        with patch.object(B.aichat, "make_client", return_value=fc):
            asyncio.run(fake.admin_ai_run(ch, conv))
        texts = [a[0] for a, _k in sent if a]
        self.assertIn("止めますね", texts)
        cards = [(a, k) for a, k in sent if a and "AI が操作を頼んでいます" in a[0]]
        self.assertEqual(len(cards), 1)                                          # 頼めない操作（送金）はカードを出さない
        self.assertIn("pause_set", cards[0][0][0])
        self.assertIsInstance(cards[0][1]["view"], B.AdminAIApproval)
        self.assertIn("c2", conv.decided)                                        # 頼めない操作は、実行せずに断った
        self.assertTrue(conv.decided["c2"]["is_error"])

    def test_only_owner_can_approve_and_approval_runs_ledger(self):
        fake, ch, sent = fake_bot()
        conv = AI.Conversation("sonnet", OWNER)
        conv.pending = [block(id="c1")]
        fake.admin_ai[55] = conv
        msg = SimpleNamespace(content="カード", edit=AsyncMock())
        other = SimpleNamespace(user=SimpleNamespace(id=OTHER), channel=ch, message=msg,
                                response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock()))
        with patch.object(opsreg, "call", AsyncMock(return_value={"ok": True, "title": "t", "text": "止めました"})) as call:
            asyncio.run(fake.admin_ai_decide(other, 55, "c1", "pause_set", {"game": "tsum"}, True))
            call.assert_not_awaited()                                            # 他人は押せない
            owner = SimpleNamespace(user=SimpleNamespace(id=OWNER), channel=ch, message=msg,
                                    response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock()))
            fc = FakeClient([resp([block(type="text", text="完了")])])
            with patch.object(B.aichat, "make_client", return_value=fc):
                asyncio.run(fake.admin_ai_decide(owner, 55, "c1", "pause_set", {"game": "tsum"}, True))
            call.assert_awaited_once()
            self.assertEqual(call.await_args.args[1:3], ("pause_set", {"game": "tsum"}))
            self.assertIn("実行しました", msg.edit.await_args.kwargs["content"])
            self.assertEqual(conv.pending, [])
            self.assertIn("完了", [a[0] for a, _k in sent if a])                  # 続きを考えて返事した

    def test_decline(self):
        fake, ch, _sent = fake_bot()
        conv = AI.Conversation("sonnet", OWNER)
        conv.pending = [block(id="c1")]
        fake.admin_ai[55] = conv
        ia = SimpleNamespace(user=SimpleNamespace(id=OWNER), channel=ch, message=SimpleNamespace(content="カード"),
                             response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock()))
        with patch.object(opsreg, "call", AsyncMock()) as call, \
                patch.object(B.aichat, "make_client", return_value=FakeClient([resp([block(type="text", text="了解")])])):
            asyncio.run(fake.admin_ai_decide(ia, 55, "c1", "pause_set", {}, False))
        call.assert_not_awaited()
        self.assertIn("やめました", ia.response.edit_message.await_args.kwargs["content"])
        self.assertTrue(conv.messages[-2]["content"][0]["is_error"])

    def test_panel_buttons(self):
        from discord_free import admin
        ids = {b.custom_id for b in admin.InfoView().children}
        self.assertTrue({"free:adm:aiadm:sonnet", "free:adm:aiadm:opus"} <= ids)
        self.assertTrue({"aiadm_sonnet", "aiadm_opus"} <= set(admin.ACTIONS))


class MacWork(unittest.TestCase):
    """Mac の作業（コマンド・ファイル・git）。本物のリポジトリには触れず、一時フォルダの git で確かめる。"""

    def setUp(self):
        import subprocess
        self.dir = Path(tempfile.mkdtemp()).resolve()
        (self.dir / "mod.py").write_text("a = 1\nb = 2\nb = 2\n", encoding="utf-8")
        for cmd in (["git", "init", "-q", "-b", "discord-free"], ["git", "config", "user.email", "t@example.com"],
                    ["git", "config", "user.name", "t"], ["git", "add", "-A"], ["git", "commit", "-qm", "init"]):
            subprocess.run(cmd, cwd=self.dir, capture_output=True, check=True)
        self.p = patch.object(AI, "REPO", self.dir)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_shell_runs_in_repo_without_secret_env(self):
        with patch.dict(os.environ, {"DISCORD_SHOP_TOKEN": "SECRET-TOKEN-X"}):
            out = AI.exec_shell("pwd; env | grep -c SECRET-TOKEN-X; echo done")
        self.assertIn("終了コード", out)
        self.assertIn(str(self.dir), out)
        self.assertIn("\n0\n", out)                                             # 秘密の環境変数は渡らない
        self.assertIn("動かせません", AI.exec_shell("cat ~/.catsdaiko5.env"))      # 秘密のファイルは触らせない

    def test_edit_checks_unique_and_shows_diff(self):
        err, _ = AI.check_edit("mod.py", "b = 2", "b = 3")
        self.assertIn("2 回", err)                                               # ちょうど1回でないと断る
        err, diff = AI.check_edit("mod.py", "a = 1", "a = 10")
        self.assertEqual(err, "")
        self.assertIn("-a = 1", diff)
        self.assertIn("+a = 10", diff)
        self.assertTrue(AI.edit_file("mod.py", "a = 1", "a = 10").startswith("✅"))
        self.assertIn("a = 10", (self.dir / "mod.py").read_text(encoding="utf-8"))

    def test_write_limits(self):
        for bad in ("../x.py", ".git/config", ".venv/a.py", "a.bin"):
            self.assertIsNone(AI._writable(bad, False)[0], bad)
        self.assertIn("もうあります", AI.create_file("mod.py", "x"))              # 上書きしない
        self.assertTrue(AI.create_file("pkg/new.py", "x = 1\n").startswith("✅"))
        self.assertTrue((self.dir / "pkg" / "new.py").is_file())

    def test_git_info_and_commit_branch_guard(self):
        AI.create_file("n.py", "y = 2\n")
        self.assertIn("n.py", AI.git_info("status"))
        self.assertIn("init", AI.git_info("log"))
        import subprocess
        subprocess.run(["git", "checkout", "-qb", "main"], cwd=self.dir, check=True)
        self.assertIn("push しません", AI.commit_and_push("テスト"))           # discord-free 以外には push しない
        subprocess.run(["git", "checkout", "-q", "discord-free"], cwd=self.dir, check=True)
        out = AI.commit_and_push("テスト")                                       # origin が無いので push だけ失敗する
        self.assertIn("push できませんでした", out)
        self.assertIn("テスト", AI.git_info("log"))                               # コミットはできている

    def test_cards_and_test_target(self):
        card, err = AI.exec_card("run_shell", {"command": "git status", "reason": "確認"})
        self.assertEqual(err, "")
        self.assertIn("git status", card)
        self.assertIn("```bash", card)
        _c, err = AI.exec_card("run_shell", {"command": "cat ~/.catsdaiko5.env", "reason": ""})
        self.assertIn("動かせません", err)
        card, err = AI.exec_card("edit_file", {"path": "mod.py", "old_text": "a = 1", "new_text": "a = 5", "reason": "r"})
        self.assertIn("```diff", card)
        _c, err = AI.exec_card("edit_file", {"path": "mod.py", "old_text": "zzz", "new_text": "", "reason": ""})
        self.assertIn("0 回", err)
        self.assertIn("test_○○.py", AI.run_tests("rm -rf /"))                    # 変な target は動かさない

    def test_shell_request_waits_for_owner(self):
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "git status を見て")
        sh = block(type="tool_use", id="s1", name="run_shell", input={"command": "ls", "reason": "見る"})
        out = asyncio.run(AI.step(conv, FakeClient([resp([sh], "tool_use")]), AsyncMock()))
        self.assertEqual([b.id for b in out["approvals"]], ["s1"])                # コマンドは承認待ち


class MacWorkBot(unittest.TestCase):
    def _ia(self, uid=OWNER):
        msg = SimpleNamespace(content="カード", edit=AsyncMock())
        return SimpleNamespace(user=SimpleNamespace(id=uid), channel=SimpleNamespace(id=55, send=AsyncMock(), typing=lambda: _Typing()),
                               message=msg, response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock()))

    def test_needs_unlock_then_runs(self):
        from discord_free import console, support
        st = support.Settings(os.path.join(tempfile.mkdtemp(), "s.json"))
        fake, _ch, _s = fake_bot()
        fake.settings, fake.notify = st, AsyncMock()
        conv = AI.Conversation("sonnet", OWNER)
        conv.pending = [block(id="s1")]
        fake.admin_ai[55] = conv
        ia = self._ia()
        with patch.object(AI, "do_exec", return_value="終了コード 0\nok") as do:
            asyncio.run(fake.admin_ai_decide(ia, 55, "s1", "run_shell", {"command": "ls"}, True))
            do.assert_not_called()                                                # 暗証番号を通していない → 動かさない
            self.assertIn("暗証番号", ia.response.send_message.await_args.args[0])
            console.unlock(st, OWNER)
            with patch.object(B.aichat, "make_client", return_value=FakeClient([resp([block(type="text", text="見ました")])])):
                asyncio.run(fake.admin_ai_decide(self._ia(), 55, "s1", "run_shell", {"command": "ls"}, True))
            do.assert_called_once_with("run_shell", {"command": "ls"})
        self.assertEqual(conv.pending, [])

    def test_exec_card_posted_with_command(self):
        fake, ch, sent = fake_bot()
        conv = AI.Conversation("sonnet", OWNER)
        AI.add_user(conv, "x")
        sh = block(type="tool_use", id="s1", name="run_shell", input={"command": "uptime", "reason": "見る"})
        with patch.object(B.aichat, "make_client", return_value=FakeClient([resp([sh], "tool_use")])):
            asyncio.run(fake.admin_ai_run(ch, conv))
        cards = [(a, k) for a, k in sent if a and "コマンドを動かしたい" in a[0]]
        self.assertEqual(len(cards), 1)
        self.assertIn("uptime", cards[0][0][0])
        self.assertIsInstance(cards[0][1]["view"], B.AdminAIApproval)


if __name__ == "__main__":
    unittest.main()
