"""注文の前の「入力の確認」と「失敗することがある」の了承・ツムツムのハートの案内（2026-12-07）。"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import bot as B
from discord_free import psp as P


def ia():
    return SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock()))


def sent_view(i):
    return i.response.send_message.await_args.kwargs["view"]


def press(view, label_start, i):
    b = next(c for c in view.children if c.label.startswith(label_start))
    asyncio.run(b.callback(i))


class Texts(unittest.TestCase):
    def test_input_problem(self):
        self.assertEqual(B.input_problem("ABCD1234"), "")
        self.assertEqual(B.input_problem("user@example.com"), "")
        self.assertIn("前後", B.input_problem(" ABC"))
        self.assertIn("途中", B.input_problem("AB CD"))
        self.assertIn("全角", B.input_problem("ＡＢＣ１２３"))
        self.assertIn("日本語", B.input_problem("ぱすわーど"))
        self.assertIn("空", B.input_problem(""))

    def test_check_text_hides_password_and_warns(self):
        t = B.check_text("nyanko", [("引継ぎコード", "abc 123", False), ("暗証番号", "9876", True)])
        self.assertIn("`abc 123`", t)
        self.assertIn("||`9876`||", t)                              # パスワードは押すまで見えない
        self.assertIn("⚠️ 引継ぎコード：途中に空白", t)
        self.assertNotIn("IP", t)                                    # にゃんこは「失敗することがある」は出さない
        self.assertNotIn("`", B._shown("a`b", False)[1:-1])          # 入力の ` で表示が崩れない

    def test_risk_notes_per_game(self):
        self.assertIn("ハート無制限、または500個以上", B.check_text("tsum", []))
        for g in ("tsum", "puni", "psp"):
            self.assertIn("IP", B.check_text(g, []), g)
        self.assertEqual(B.check_text("nyanko", []), "")
        self.assertIn("ハート無制限", B.panel_text("tsum", True))
        self.assertIn("IP", B.panel_text("puni", True))
        self.assertNotIn("IP", B.panel_text("nyanko", True))
        self.assertIn("失敗することがあります", P.panel_text())


class View(unittest.TestCase):
    def test_ok_runs_once_and_again_reopens(self):
        proceed = AsyncMock()
        v = B.CheckView("psp", True, proceed, lambda: "MODAL")
        self.assertEqual([c.label for c in v.children], ["✅ 合っている・了承して次へ", "✏️ 入れ直す"])
        i1, i2, i3 = ia(), ia(), ia()
        press(v, "✅", i1)
        press(v, "✅", i2)                                            # 2回押しても注文は1つ
        proceed.assert_awaited_once_with(i1)
        self.assertIn("もう次へ", i2.response.send_message.await_args.args[0])
        press(v, "✏️", i3)
        i3.response.send_modal.assert_awaited_once_with("MODAL")

    def test_labels(self):
        self.assertEqual(B.CheckView("nyanko", True, AsyncMock()).children[0].label, "✅ 合っている（次へ）")
        self.assertEqual(B.CheckView("tsum", False, AsyncMock()).children[0].label, "✅ 了承して次へ")
        self.assertEqual(len(B.CheckView("tsum", False, AsyncMock()).children), 1)   # 入れ直すものが無ければボタンも無い


class Modals(unittest.TestCase):
    def test_nyanko_checks_then_quotes(self):
        bot = SimpleNamespace(quote_and_confirm=AsyncMock())
        v = SimpleNamespace(bot=bot)
        m = B.NyankoModal(v)
        m.transfer._value, m.confirm._value = "abc123def", "1234"
        i = ia()
        with patch.object(B, "nyanko_order", return_value={"transfer": "abc123def"}):
            asyncio.run(m.on_submit(i))
        bot.quote_and_confirm.assert_not_awaited()                   # まだ注文に進まない
        text = i.response.send_message.await_args.args[0]
        self.assertIn("`abc123def`", text)
        view = sent_view(i)
        i2 = ia()
        press(view, "✅", i2)
        bot.quote_and_confirm.assert_awaited_once_with(i2, v, {"transfer": "abc123def"})
        i3 = ia()
        press(view, "✏️", i3)
        again = i3.response.send_modal.await_args.args[0]
        self.assertEqual((again.transfer.default, again.confirm.default), ("abc123def", "1234"))   # 前の入力が入っている

    def test_psp_checks_then_creates(self):
        bot = SimpleNamespace(psp_create=AsyncMock())
        m = B.PspModal(bot, "m10")
        m.trans_cd._value, m.password._value = "ABCD1234", "pw!"
        i = ia()
        asyncio.run(m.on_submit(i))
        bot.psp_create.assert_not_awaited()
        self.assertIn("IP", i.response.send_message.await_args.args[0])
        i2 = ia()
        press(sent_view(i), "✅", i2)
        bot.psp_create.assert_awaited_once_with(i2, "m10", "ABCD1234", "pw!", 0)
        i3 = ia()
        press(sent_view(i), "✏️", i3)
        again = i3.response.send_modal.await_args.args[0]
        self.assertEqual((again.trans_cd.default, again.password.default), ("ABCD1234", "pw!"))

    def test_tsum_login_checks_with_heart_note(self):
        bot = SimpleNamespace(quote_and_confirm=AsyncMock())
        v = SimpleNamespace(bot=bot, game="tsum", picked=lambda *a: ["m1"])
        m = B.LoginModal(v, "line")
        m.login._value, m.password._value = "me@example.com", "secret"
        i = ia()
        with patch.object(B.core, "tsum_body", return_value={"b": 1}):
            asyncio.run(m.on_submit(i))
        text = i.response.send_message.await_args.args[0]
        self.assertIn("`me@example.com`", text)
        self.assertIn("||`secret`||", text)
        self.assertIn("ハート", text)
        press(sent_view(i), "✅", ia())
        bot.quote_and_confirm.assert_awaited_once()
        i3 = ia()
        press(sent_view(i), "✏️", i3)
        again = i3.response.send_modal.await_args.args[0]
        self.assertEqual((again.login.default, again.password.default), ("me@example.com", "secret"))


if __name__ == "__main__":
    unittest.main()
