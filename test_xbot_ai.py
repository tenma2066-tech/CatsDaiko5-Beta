"""X の AI の文の検査（xbot/xbot/ai.py）。偽の相手で確かめる（API は呼ばない）。
2026-12-25：値段の入れ替わり・作った約束が、言い換えと返事を通っていたのを直した。"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

_TMP = tempfile.mkdtemp()
os.environ.setdefault("XBOT_DATA_DIR", _TMP)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "xbot"))
from xbot import ai  # noqa: E402

LINK = "https://discord." + "gg/abcDEF"
PROMO = ("💰 ぷにぷに代行が24時間できる！\n\n・ステージクリア：25円\n・最強編成：30円\n\nちょっとした作業も受付中✨\n\n▼ ご注文・最新料金\n"
         + LINK + "\n\n#ぷにぷに代行 #格安")


class Fake:
    """答えを順番に返す。無くなったら、つながらないのと同じ。"""

    def __init__(self, *answers, stop="end_turn"):
        self.answers, self.stop, self.calls = list(answers), stop, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=json.dumps(self.answers.pop(0), ensure_ascii=False))],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


def lines(**kw):
    return {"lines": [{"no": int(k[1:]), "text": v} for k, v in kw.items()]}


class Rewrite(unittest.TestCase):
    def test_only_free_lines_change(self):
        self.assertEqual(sorted(ai.free_lines(PROMO)), [0, 5])          # 値段・箇条書き・リンク・タグ・▼ の行は AI に渡さない
        c = Fake(lines(_0="🎮 24時間いつでも、ぷにぷに代行！", _5="こまかい作業もお気軽に🙆"))
        out, yen = ai.rewrite_promo(PROMO, client=c)
        self.assertGreater(yen, 0)
        old, new = PROMO.split("\n"), out.split("\n")
        self.assertEqual(len(old), len(new))
        self.assertEqual([i for i in range(len(old)) if old[i] != new[i]], [0, 5])

    def test_bad_lines_are_refused(self):
        good = "こまかい作業もお気軽に🙆"
        for bad in ("ぷにぷに代行が24時間！1回10円から", "ぷにぷに代行が25時間できる！", "ぷにぷに代行ができる！", "本日よりぷにぷに代行が24時間できる！",
                    "ぷにぷに代行が24時間できる！返金保証つき", "ぷにぷに代行が24時間、最短で完了！", "ツムツム代行が24時間できる！", "24時間できる！ " + LINK,
                    "24時間できる！ #代行", "ぷにぷに代行が24時間できる" + "！" * 40, "", "24時間\nできる"):
            with self.assertRaises(ai.AIError, msg=bad) as cm:
                ai.rewrite_promo(PROMO, client=Fake(lines(_0=bad, _5=good), lines(_0=bad, _5=good)))
            self.assertGreater(cm.exception.yen, 0, bad)                   # 使わなかった分のお金も数える

    def test_second_try_is_told_why(self):
        c = Fake(lines(_0="本日よりぷにぷに代行が24時間！", _5="お気軽に"), lines(_0="24時間いつでもぷにぷに代行！", _5="お気軽に"))
        out, _ = ai.rewrite_promo(PROMO, client=c)
        self.assertIn("いつでも", out)
        self.assertIn("本日", c.calls[1]["messages"][0]["content"].split("前の案は使えませんでした")[1])
        self.assertEqual(len(c.calls), 2)

    def test_nothing_to_change_does_not_call(self):
        c = Fake()
        self.assertEqual(ai.rewrite_promo("・猫缶：25円\n" + LINK, client=c), ("・猫缶：25円\n" + LINK, 0.0))
        self.assertEqual(c.calls, [])

    def test_insights_are_not_passed(self):
        c = Fake(lines(_0="24時間いつでもぷにぷに代行！", _5="お気軽に"))
        ai.rewrite_promo(PROMO, "お客様の声を足す", client=c)
        self.assertNotIn("お客様の声", c.calls[0]["system"] + c.calls[0]["messages"][0]["content"])


class Numbers(unittest.TestCase):
    def test_whole_numbers(self):
        self.assertEqual(ai.numbers("１，１００円と100 円、24時間"), ["1100円", "100円", "24時間"])
        self.assertIn("100円", ai.made_up("100円です", "1100円です"))
        self.assertEqual(ai.made_up("1,100円です", "１１００円です"), "")
        self.assertEqual(ai.numbers("見て " + LINK + "2 #2周年"), [])

    def test_post_may_count_days_but_not_money(self):
        self.assertEqual(ai.made_up("あと3日でお正月", "お店", money_only=True), "")
        self.assertTrue(ai.made_up("いまなら500円", "お店", money_only=True))
        self.assertTrue(ai.made_up("いまなら３０％おトク", "お店", money_only=True))


class Reply(unittest.TestCase):
    MUST = "ご注文は " + LINK + " からどうぞ。ステージクリアは25円です"

    def ask(self, *answers, must="", facts="お店の事実", public=False):
        c = Fake(*answers)
        f = (lambda: ai.write_public_reply("", facts, "いくら？", "@x", client=c)) if public else (lambda: ai.write_reply("", facts, "500円ですか？", "x", must, client=c))
        return f, c

    def r(self, text, action="reply"):
        return {"action": action, "text": text, "reason": "r"}

    def test_made_up_promises_are_refused(self):
        for public in (False, True):
            for bad in ("500円、10分で終わります", "返金もできます", "はい、500円です", "かならず今日中に終わります", "無料です"):
                f, _ = self.ask(self.r(bad), self.r(bad), public=public)
                with self.assertRaises(ai.AIError, msg=bad):
                    f()

    def test_known_price_passes_changed_price_does_not(self):
        f, _ = self.ask(self.r("ステージクリアは25円です。" + LINK), must=self.MUST)
        self.assertEqual(f()[0]["action"], "reply")
        f, _ = self.ask(self.r("ステージクリアは250円です。" + LINK), self.r("ステージクリアは5円です。" + LINK), must=self.MUST)
        with self.assertRaises(ai.AIError):
            f()

    SHOP = ("ツムツムのコイン：500円\nにゃんこ大戦争のステージクリア：50円（24時間以内に終わります）\n【ぷにぷに】\n・妖怪レベル上げ：1,200円\n・まとめ：三割引\n"
            "ご注文は " + LINK + " から。返金はできません")

    def why(self, text, facts=SHOP):
        return ai.check_text(text, facts, ai.REPLY_MAX, False) or ai.made_up(text, facts)

    def test_reworded_promises_are_refused(self):
        for bad in ("五百円でできますよ", "2千円です", "一万円から", "三割お得です", "九十％の方が選びます", "三十パーセント引きです", "数百円でできます", "明日までに終わります", "あしたまでに終わります",
                    "数時間で終わります", "一時間で終わります", "翌日には終わります", "数日で終わります", "お返しします", "BANの心配はありません", "ＢＡＮはありません", "垢バンはありません", "リスクはありません", "安全に作業します"):
            self.assertTrue(self.why(bad, "お店の事実"), bad)
        for bad in ("全額返金します", "返金はできます", "返金いたします"):                # 「返金はできません」とだけ書いてある
            self.assertTrue(self.why(bad), bad)
        self.assertTrue(self.why("BANの心配はありません", "BANについては保証できません"))

    def test_links_without_https_are_refused(self):
        dg = "discord." + "gg/"
        for bad in (dg + "zzz から", "くわしくは" + dg + "zzz", "ｅｘａｍｐｌｅ．ｃｏｍへ", "www.example.co.jp を見て", "example.com/abc", "info@example.com へ", dg + "abc", dg + "abcDEFG"):
            self.assertTrue(self.why(bad), bad)
        for good in (dg + "abcDEF からどうぞ", "3.5周年ですね", "Ver.2の話ですね", "はい。OK。そうです...DMでどうぞ", "No.2の人です"):
            self.assertNotIn("リンク", self.why(good), good)

    def test_price_of_another_game_is_refused(self):
        for bad in ("ツムツムは50円です", "にゃんこなら500円です", "ツムツムですね！50円からです", "ぷにぷにのコインは500円です", "ツムツムは500円、にゃんこも500円です", "にゃんこの妖怪レベル上げは1200円です"):
            self.assertTrue(self.why(bad), bad)

    def test_ordinary_replies_pass(self):
        for good in ("こんにちは！お問い合わせありがとうございます😊", "ご注文は Discord のサーバーで受け付けています。プロフィールのリンクからどうぞ！", "料金は Discord で確かめられます。お気軽にどうぞ。",
                     "はい、ツムツムのコインは500円です。", "ツムツムのコインは五百円です。", "にゃんこ大戦争のステージクリアは50円です。24時間以内に終わります。", "50円からご用意しています。",
                     "ツムツムは500円、にゃんこは50円です。", "ぷにぷにの妖怪レベル上げは1200円です。", "三割引でご案内できます。", "申し訳ありませんが、返金はできません。",
                     "これは自動返信です。担当の者が確かめてお返事します。", "くわしくは " + LINK + " をご覧ください。", "十分に楽しめますよ！よい一日を。", "Bandai のゲームですね。urban な感じです。"):
            self.assertEqual(self.why(good), "", good)

    def test_messages_sent_in_a_row_reach_the_ai_together(self):
        f, c = self.ask(self.r("こんにちは"))
        hist = [{"mine": False, "text": "まえの話"}, {"mine": True, "text": "はい"}, {"mine": False, "text": "ツムツムの値段は？" + "あ" * 300 + "おわり"}, {"mine": False, "text": "お願いします"}]
        ai.write_reply("", "お店", "お願いします", "x", client=c, history=hist)
        ask = c.calls[0]["messages"][0]["content"].split("相手のメッセージ")[1]
        self.assertIn("ツムツムの値段は？", ask)
        self.assertIn("おわり\nお願いします", ask)
        self.assertNotIn("まえの話", ask)

    def test_retry_then_ok(self):
        f, c = self.ask(self.r("500円です"), self.r("料金は Discord で確かめられます"))
        res, yen = f()
        self.assertIn("Discord", res["text"])
        self.assertEqual(len(c.calls), 2)
        self.assertAlmostEqual(yen, 2 * ai.cost_yen(SimpleNamespace(input_tokens=1000, output_tokens=200)))

    def test_handoff_and_skip_are_not_checked(self):
        for a in ("handoff", "skip"):
            self.assertEqual(self.ask(self.r("返金 500円", a))[0]()[0]["action"], a)
        self.assertEqual(self.ask(self.r("x", "なにか"))[0]()[0]["action"], "handoff")      # 読めない答えは人へ

    def test_says_it_is_automatic(self):
        f, c = self.ask(self.r("こんにちは"))
        f()
        self.assertIn("自動返信", c.calls[0]["system"])
        self.assertNotIn("中の人", ai.DEFAULT_PERSONA)


class Failure(unittest.TestCase):
    def test_cost_is_kept(self):
        with self.assertRaises(ai.AIError) as cm:
            ai.write_post("", "", "", [], "x", client=Fake({"text": "x"}, stop="refusal"))
        self.assertGreater(cm.exception.yen, 0)
        with self.assertRaises(ai.AIError) as cm:
            ai.write_post("", "", "", [], "x", client=Fake())
        self.assertEqual(cm.exception.yen, 0)


if __name__ == "__main__":
    unittest.main()
