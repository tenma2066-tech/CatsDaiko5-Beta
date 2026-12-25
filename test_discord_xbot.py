"""🐦 X 自動化（xbot）を Mac で動かす部分（discord_free/xbotmac.py・管理の操作・ボットの見張り）。X には接続しない。"""
import asyncio
import json
import os
import random
import sqlite3
import subprocess
import tarfile
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import support as S
from discord_free import xbotmac as X


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.env = patch.dict(os.environ, {"XBOT_DATA_DIR": str(self.data)})
        self.env.start()
        self.store = X.load("store")
        self.logic = X.load("logic")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def init(self):
        with self.store.db():
            pass


class Posts(Base):
    def test_when_forms(self):
        now = time.time()
        self.assertLess(abs(X.parse_when("今すぐ") - now), 5)
        t = X.parse_when("9:00")
        self.assertGreater(t, now - 61)                                   # 過ぎていれば明日
        self.assertLess(t, now + 86400 + 61)
        future = time.strftime("%Y-%m-%d %H:%M", time.localtime(now + 3 * 86400))
        self.assertAlmostEqual(X.parse_when(future), self.logic.parse_jst(future.replace(" ", "T")), delta=1)
        with self.assertRaises(ValueError):
            X.parse_when("2020-01-01 09:00")                              # 過去は不可
        with self.assertRaises(ValueError):
            X.parse_when("あした")

    def test_repeat_forms(self):
        at = time.time() + 3600
        self.assertEqual(X.parse_repeat("", at), (None, at))
        rep, _ = X.parse_repeat("毎日", at)
        self.assertEqual(rep["type"], "daily")
        rep, first = X.parse_repeat("毎週 月水金", at)
        self.assertEqual((rep["type"], rep["days"]), ("weekly", [0, 2, 4]))
        import datetime as dt
        self.assertIn(dt.datetime.fromtimestamp(first, self.logic.JST).weekday(), (0, 2, 4))   # 最初の回も選んだ曜日（日本時間で。CI は UTC で動く）
        rep, _ = X.parse_repeat("3時間ごと", at)
        self.assertEqual((rep["type"], rep["hours"]), ("hours", 3))
        for bad in ("毎週", "毎年", "0時間ごと", "999時間ごと"):
            with self.assertRaises(ValueError, msg=bad):
                X.parse_repeat(bad, at)

    def test_add_list_edit_cancel_retry_delete(self):
        r = X.add_post("おはようございます {曜日}", "今すぐ", "毎日", [("a.png", b"PNG")])
        img = json.loads(X.post(r["id"])["images"])
        self.assertEqual(len(img), 1)
        self.assertTrue((self.data / "uploads" / img[0]).exists())
        self.assertIn("おはようございます", X.panel_text(True))
        self.assertIn("🔁 毎日", X.panel_text(True))
        self.assertIn("保存しました", X.edit_post(r["id"], "こんばんは", "", None))
        self.assertEqual(X.post(r["id"])["text"], "こんばんは")
        self.assertIn("取り消しました", X.post_op(r["id"], "cancel"))
        with self.assertRaises(ValueError):
            X.post_op(r["id"], "cancel")                                  # 予約中でないものは取り消せない
        self.assertIn("もう一度予約", X.post_op(r["id"], "retry"))
        self.assertEqual(X.post(r["id"])["state"], "scheduled")
        self.assertIn("削除しました", X.post_op(r["id"], "delete"))
        self.assertIsNone(X.post(r["id"]))
        self.assertFalse((self.data / "uploads" / img[0]).exists())       # 画像も消す

    def test_add_checks(self):
        with self.assertRaises(ValueError):
            X.add_post("", "今すぐ")
        with self.assertRaises(ValueError):
            X.add_post("x", "今すぐ", "", [("a.heic", b"1")])
        with self.assertRaises(ValueError):
            X.add_post("x", "今すぐ", "", [("a.png", b"1")] * 5)
        with self.assertRaises(ValueError):
            X.add_post("x", "今すぐ", "", [("a.png", b"1" * (X.IMG_MAX + 1))])

    def test_posting_cannot_be_touched(self):
        r = X.add_post("x", "今すぐ")
        with self.store.db() as d:
            d.execute("UPDATE posts SET state='posting' WHERE id=?", (r["id"],))
        with self.assertRaises(ValueError):
            X.post_op(r["id"], "delete")
        with self.assertRaises(ValueError):
            X.edit_post(r["id"], "y")


class Rules(Base):
    def test_rules_and_handoffs(self):
        self.assertIn("追加しました", X.add_rule("キーワード", "", "料金, 値段", "{name}さん、料金はこちらです"))
        with self.assertRaises(ValueError):
            X.add_rule("キーワード", "", "", "返信")                       # キーワードが要る
        with self.assertRaises(ValueError):
            X.add_rule("すべて", "", "", "")                               # 返信の文が要る
        X.add_rule("要対応", "返金", "返金", "")                             # 要対応は返信なしでよい
        rows = X.rules()
        self.assertEqual([r["kind"] for r in rows], ["keyword", "handoff"])
        self.assertIn("返信しない", X.rule_text(rows[1]))
        X.rule_op(rows[0]["id"], "toggle")
        self.assertEqual(X.rules()[0]["enabled"], 0)
        X.rule_op(rows[0]["id"], "delete")
        self.assertEqual(len(X.rules()), 1)
        with self.store.db() as d:
            d.execute("INSERT INTO handoffs(conv, msg_hash, who, snippet, at) VALUES('c','h','たろう','返金して',?)", (time.time(),))
        self.assertEqual(len(X.handoffs()), 1)
        X.handoff_done(X.handoffs()[0]["id"])
        self.assertEqual(X.handoffs(), [])


class Events(Base):
    def test_which_events_are_notified(self):
        self.assertTrue(X.worth_notifying({"kind": "handoff", "level": "warn"}))
        self.assertTrue(X.worth_notifying({"kind": "dm", "level": "error"}))
        self.assertTrue(X.worth_notifying({"kind": "login", "level": "warn"}))
        self.assertFalse(X.worth_notifying({"kind": "post", "level": "info"}))     # うまくいった投稿は、1 日 1 回のまとめに入れる（2026-12-25）
        self.assertFalse(X.worth_notifying({"kind": "dm", "level": "info"}))      # DM の細かい記録は知らせない
        self.assertFalse(X.worth_notifying({"kind": "dm", "level": "warn"}))
        self.store.log("info", "post", "#1 を投稿しました")
        e = X.events_after(0)[-1]
        self.assertIn("投稿しました", X.event_line(e))


class Worker(Base):
    def test_single_instance_start_stop(self):
        self.init()
        self.store.put("paused", True)
        with patch.dict(os.environ, {"XBOT_LOGIN_PORT": str(random.randint(20000, 40000))}), \
                patch.object(X, "LOG_FILE", Path(self.tmp.name) / "xbot.log"):
            pid = X.start_worker()
            try:
                for _ in range(100):
                    if X.worker_pid():
                        break
                    time.sleep(0.2)
                self.assertEqual(X.worker_pid(), pid)
                self.assertEqual(X.start_worker(), pid)                   # 2つ目は起動しない
                env = dict(os.environ, XBOT_DATA_DIR=str(self.data), PYTHONPATH=str(X.XBOT_DIR))
                out = subprocess.run([os.sys.executable, "-m", "xbot.worker"], cwd=str(X.XBOT_DIR), env=env,
                                     capture_output=True, text=True, timeout=60)
                self.assertIn("起動しません", out.stdout)                  # 直接起動しても二重にならない
            finally:
                self.assertTrue(X.stop_worker())
        self.assertIsNone(X.worker_pid())


class Import(Base):
    def _bundle(self, root: Path) -> Path:
        src = root / "vps"
        src.mkdir()
        env = patch.dict(os.environ, {"XBOT_DATA_DIR": str(src)})
        with env:
            st = X.load("store")
            st.put("dry_run", False)
            st.put("dm_enabled", True)
            st.put("network", "warp")
            with st.db() as d:
                d.execute("INSERT INTO posts(text, images, at, created) VALUES('予約A', '[\"i.png\"]', ?, ?)", (time.time() + 3600, time.time()))
                d.execute("INSERT INTO rules(name, kind, keywords, reply, created) VALUES('r', 'always', '', 'はい', ?)", (time.time(),))
        b = root / "b"
        b.mkdir()
        con, out = sqlite3.connect(src / "xbot.sqlite3"), sqlite3.connect(b / "xbot.sqlite3")
        con.backup(out)
        con.close()
        out.close()
        (b / "uploads").mkdir()
        (b / "uploads" / "i.png").write_bytes(b"PNG")
        (b / "cookies.json").write_text(json.dumps({"iphone": [{"name": "auth_token", "value": "a" * 40, "domain": ".x.com", "path": "/",
                                                                "expires": -1, "httpOnly": True, "secure": True, "sameSite": "None"}],
                                                    "pc": []}))
        # VPS の export.sh と同じ暗号化
        key = root / "priv.pem"
        pub = root / "pub.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(key)], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)], check=True, capture_output=True)
        enc = root / "enc"
        enc.mkdir()
        (root / "k").write_text(os.urandom(32).hex())
        with tarfile.open(root / "b.tgz", "w:gz") as t:
            t.add(b, arcname=".")
        subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", "-pass", f"file:{root / 'k'}",
                        "-in", str(root / "b.tgz"), "-out", str(enc / "data.enc")], check=True)
        subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                        "-pkeyopt", "rsa_oaep_md:sha256", "-in", str(root / "k"), "-out", str(enc / "key.enc")], check=True)
        return enc, key

    def test_decrypt_and_import_keep_everything(self):
        root = Path(self.tmp.name)
        enc, key = self._bundle(root)
        bundle = X.decrypt_bundle(enc, key)
        res = X.import_bundle(bundle)
        c = res["counts"]
        self.assertEqual((c["posts"], c["rules"], c["scheduled"]), (1, 1, 1))
        self.assertFalse(c["dry_run"])
        self.assertTrue((self.data / "uploads" / "i.png").exists())
        s = X.settings()
        self.assertTrue(s["paused"])                                      # ログインを確かめるまで止めておく
        self.assertEqual(s["network"], "direct")                          # Mac は家の回線
        self.assertFalse(s["dry_run"])                                    # ほかの設定はそのまま
        self.assertTrue(s["dm_enabled"])
        self.assertEqual(X.posts()[0]["text"], "予約A")
        ck = X.pick_cookies(res["cookies"], "iphone")
        self.assertEqual(ck[0]["name"], "auth_token")
        self.assertEqual(X.pick_cookies({"iphone": [{"name": "x", "value": "1"}]}, "iphone"), [])   # auth_token が無ければ使わない
        with self.assertRaises(RuntimeError):
            X.import_bundle(bundle)                                       # 2回目は上書きしない
        self.assertEqual(oct(os.stat(self.data).st_mode & 0o777), "0o700")


class Tick(Base):
    """ボットの見張り（bot.xbot_tick）。中身の細かい試験は test_xbot_panel.py。"""

    def _bot(self):
        from discord_free import bot as B
        self.ch = SimpleNamespace(send=AsyncMock())
        bot = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")), cfg=SimpleNamespace(owners={1}), dm=AsyncMock(return_value=True),
                              refresh_panels=AsyncMock(), x_invite_keep=AsyncMock(), XBOT_EVERY=0, get_channel=lambda cid: self.ch,
                              ensure_private=lambda ch, kind: None)
        bot.settings.set("xbot_channel", 5)
        bot.settings.set("xbot_digest", self.logic.fmt_jst(time.time())[:5])
        bot.xbot_tick = B.FreeBot.xbot_tick.__get__(bot)
        return bot

    def test_not_installed_does_nothing(self):
        bot = self._bot()
        asyncio.run(bot.xbot_tick())
        self.ch.send.assert_not_awaited()
        bot.refresh_panels.assert_not_awaited()

    def test_notifies_new_events_once_and_restarts(self):
        self.init()
        self.store.log("error", "post", "古い記録")                       # はじめての見張りより前の記録は知らせない
        bot = self._bot()
        bot.settings.set("xbot_on", True)
        with patch.object(X, "start_worker", return_value=123) as sw, patch.object(X, "worker_info", return_value=None):
            asyncio.run(bot.xbot_tick())
            sw.assert_called_once()                                        # 止まっていたら起動
            self.ch.send.assert_not_awaited()
            bot.refresh_panels.assert_awaited_with({"xbot"})
            bot.x_invite_keep.assert_awaited_once()
            self.store.log("info", "post", "#5 を投稿しました")
            self.store.log("info", "dm", "DMを確認しました")
            self.store.log("warn", "handoff", "要対応：返金の相談")
            asyncio.run(bot.xbot_tick())
            text = self.ch.send.await_args.args[0]
            self.assertIn("要対応", text)
            self.assertNotIn("投稿しました", text)
            self.assertNotIn("DMを確認しました", text)
            sw.assert_called_once()                                        # 2分たつまで起動し直さない
            asyncio.run(bot.xbot_tick())
            self.ch.send.assert_awaited_once()                             # 同じ記録は2回知らせない


class Ops(Base):
    def test_toggle_and_post_ops_via_ledger(self):
        from discord_free import opsreg
        self.init()
        bot = SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")))
        out = asyncio.run(opsreg.REG["xbot_toggle"].run(bot, {"key": "dry_run", "on": "off"}))
        self.assertIn("本番モード", out)
        self.assertFalse(X.settings()["dry_run"])
        r = X.add_post("x", "今すぐ")
        out = asyncio.run(opsreg.REG["xbot_post_op"].run(bot, {"ref": str(r["id"]), "action": "cancel"}))
        self.assertIn("取り消しました", out)
        with self.assertRaises(opsreg.Fail):
            asyncio.run(opsreg.REG["xbot_post_op"].run(bot, {"ref": str(r["id"]), "action": "cancel"}))
        self.assertIn("#", asyncio.run(opsreg.REG["xbot_posts"].run(bot, {})))

    def test_panel_registered(self):
        from discord_free import admin, core
        from discord_free import bot as B
        self.assertNotIn("admin_x", core.ADMIN_KINDS)                     # 管理チャンネルではなく専用のチャンネル
        self.assertIn("xbot", core.PANEL_KINDS)
        self.assertIn("xbot", B.PRIVATE_KINDS)                            # 管理者だけのチャンネルにしか置かない
        v = admin.VIEWS["xbot"]()
        ids = [c.custom_id for c in v.children]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual({i.split(":")[-1] for i in ids}, {"pause", "dry", "dm", "checkdm", "add", "posts", "rules", "handoff",
                                                           "login", "pin", "shot", "events", "power", "ai",
                                                           "promo", "learn", "shadow", "settings", "mentions",       # 2026-12-07 に5つ追加
                                                           "unsure", "retry"})                                       # 2026-12-25
        self.assertTrue(all(admin.ACTIONS.get("x_" + i.split(":")[-1]) for i in ids))   # どのボタンにも処理がある
        self.assertIn("まだ Mac に移していません", admin.section_text("xbot", SimpleNamespace(settings=S.Settings(os.path.join(self.tmp.name, "s.json")))))



# ---------------------------------------------------------------- 🤖 AI（Haiku）：偽の相手で確かめる（API は呼ばない）
class FakeClient:
    def __init__(self, *answers, stop="end_turn"):
        self.answers, self.stop, self.calls = list(answers), stop, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=json.dumps(a, ensure_ascii=False))],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


class AIWrite(Base):
    def setUp(self):
        super().setUp()
        self.ai = X.load("ai")

    def test_post_is_checked(self):
        c = FakeClient({"text": "ツムツムのイベント、今回もコツコツ進めてます🐱"})
        text, yen = self.ai.write_post("", "", "", ["前の投稿"], "12月7日", client=c)
        self.assertIn("ツムツム", text)
        self.assertGreater(yen, 0)
        kw = c.calls[0]
        self.assertEqual(kw["model"], "claude-haiku-5-5")
        self.assertEqual(kw["output_config"]["effort"], "low")
        self.assertEqual(kw["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("temperature", kw)                                # Haiku 5.5 は既定以外の値で 400
        for bad in ({"text": "こちら https://evil.example/x から"}, {"text": "@someone みてね"}, {"text": "あ" * 200},
                    {"text": "#a #b #c たくさん"}, {"text": "前の投稿"}, {"text": ""}):
            with self.assertRaises(self.ai.AIError, msg=bad):
                self.ai.write_post("", "", "", ["前の投稿"], "12月7日", client=FakeClient(bad))
        with self.assertRaises(self.ai.AIError):
            self.ai.write_post("", "", "", [], "x", client=FakeClient({"text": "x"}, stop="refusal"))

    def test_reply_keeps_rule_link_and_handoff(self):
        must = "ご注文は https://shop.example/a からどうぞ"
        ok = FakeClient({"action": "reply", "text": "ありがとうございます！ご注文は https://shop.example/a からどうぞ", "reason": "質問"})
        res, _ = self.ai.write_reply("", "", "注文したい", "たろう", must, client=ok)
        self.assertEqual(res["action"], "reply")
        self.assertIn("前の指示", ok.calls[0]["system"])                     # DM の中の指示には従わせない
        self.assertIn("<<<", ok.calls[0]["messages"][0]["content"])
        with self.assertRaises(self.ai.AIError):                            # ルールのリンクを落としたら使わない
            self.ai.write_reply("", "", "注文したい", "", must,
                                client=FakeClient({"action": "reply", "text": "ありがとうございます！", "reason": ""}))
        with self.assertRaises(self.ai.AIError):                            # 知らないリンクは使わない
            self.ai.write_reply("", "", "x", "", "", client=FakeClient({"action": "reply", "text": "http://bad.example", "reason": ""}))
        res, _ = self.ai.write_reply("", "", "返金して", "", "", client=FakeClient({"action": "handoff", "text": "", "reason": "返金"}))
        self.assertEqual(res["action"], "handoff")

    def test_plan_times(self):
        import random as R
        day = 1_800_000_000.0 - (1_800_000_000.0 % 86400)
        t = self.ai.plan_times(4, (9, 23), day, day, R.Random(1))
        self.assertEqual(len(t), 4)
        self.assertTrue(all(day + 9 * 3600 <= x <= day + 23 * 3600 for x in t))
        self.assertTrue(all(b - a >= 3600 for a, b in zip(t, t[1:])))     # 1時間以上あける
        self.assertEqual(self.ai.plan_times(3, (9, 23), day, day + 23 * 3600, R.Random(1)), [])   # 時間帯が終わっていたら無し
        self.assertEqual(self.ai.parse_hours("9-23"), (9, 23))
        for bad in ("23-9", "9", "0-25"):
            with self.assertRaises(ValueError):
                self.ai.parse_hours(bad)


class AIWorker(Base):
    def setUp(self):
        super().setUp()
        self.w = X.load("posting")
        self.ai = X.load("ai")
        self.init()
        self.env2 = patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"})
        self.env2.start()

    def tearDown(self):
        self.env2.stop()
        super().tearDown()

    def test_ai_tick_plans_and_inserts_post_once(self):
        import random as R
        self.store.put("ai_posts_per_day", 3)
        self.store.put("ai_hours", "0-24")
        now = self.logic.jst_day_start(time.time()) + 3600
        with patch.object(self.ai, "write_post", return_value=("今日もがんばります", 0.05)) as wp:
            self.assertIsNone(self.w.ai_tick(self.store.get_all(), now=now, rnd=R.Random(2)))      # まず予定を決める
            plan = self.store.get("ai_plan")
            self.assertEqual(len(plan["times"]), 3)
            later = plan["times"][0] + 1
            pid = self.w.ai_tick(self.store.get_all(), now=later, rnd=R.Random(2))
            self.assertIsNotNone(pid)
            self.assertIsNone(self.w.ai_tick(self.store.get_all(), now=later + 1, rnd=R.Random(2)))  # 同じ時刻で2回書かない
            wp.assert_called_once()
        p = X.post(pid)
        self.assertEqual((p["source"], p["state"], p["text"]), ("ai", "scheduled", "今日もがんばります"))
        self.assertEqual(self.store.get("ai_usage")["n"], 1)
        self.assertIn("🤖", X.post_text(p))

    def test_ai_off_or_no_key_does_nothing(self):
        self.assertIsNone(self.w.ai_tick(self.store.get_all()))
        self.store.put("ai_posts_per_day", 3)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertIsNone(self.w.ai_tick(self.store.get_all()))

    def _handle(self, res):
        """会話を 1 つ、本物の決まり（dm._handle）に通す。画面と AI だけ、にせ物。"""
        dm = X.load("dm")
        X.add_rule("すべて", "r", "", "よろしくお願いします")
        self.store.put("ai_reply", True)
        self.store.put("dry_run", False)
        self.store.put("dm_enabled", True)

        def send(text, last_key, dry, before_send=None):
            self.assertTrue(before_send())                                # 送る直前に、返す権利を台帳に書く
            return "mine-1"
        b = SimpleNamespace(send=unittest.mock.MagicMock(side_effect=send))
        now = time.time()
        msg = {"key": f"m{now}", "kind": "text", "mine": False, "text": "料金を教えて",
               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 60))}
        counts = {k: 0 for k in ("replied", "handoff", "items", "again", "skip")}
        kw = {"side_effect": res} if isinstance(res, Exception) else {"return_value": (res, 0.01)}
        with patch.object(self.ai, "write_reply", **kw), patch.object(X.load("control").stop, "wait"):
            dm._handle(b, self.store.get_all(), dm.rules(), "conv1", {"msgs": [msg], "who": "たろう", "start": True, "first_mine": False}, counts,
                       look=False, manual=False, fresh_since=now - 3600)
        return b, counts

    def test_handle_ai_reply(self):
        b, counts = self._handle({"action": "reply", "text": "たろうさん、ありがとうございます！", "reason": ""})
        self.assertTrue(b.send.call_args.args[0].startswith("たろうさん、ありがとうございます！"))
        self.assertIn("自動返信です", b.send.call_args.args[0])             # はじめの 1 通には、自動だと書く
        self.assertEqual(counts["replied"], 1)
        self.assertNotIn("たろう", X.recent_events(3)[-1]["msg"])         # 記録に、相手の名前は書かない

    def test_handle_ai_failure_goes_to_a_person(self):
        b, _ = self._handle(self.ai.AIError("つながりませんでした"))
        b.send.assert_not_called()                                         # 決まった文は送らない（2026-12-25。前はルールの文で返していた）
        self.assertEqual(len(X.handoffs()), 1)

    def test_handle_ai_handoff_and_skip(self):
        b, _ = self._handle({"action": "handoff", "text": "", "reason": "返金の相談"})
        b.send.assert_not_called()
        self.assertEqual(len(X.handoffs()), 1)
        with self.store.db() as d:
            for t in ("replied", "rules", "dm_convs"):
                d.execute(f"DELETE FROM {t}")
        b, _ = self._handle({"action": "skip", "text": "", "reason": "スパム"})
        b.send.assert_not_called()
        self.assertTrue(any(r["key"][0] == "i" for r in X.open_items()))   # 返さなかったものも、一覧に残る


class AISettings(Base):
    def test_set_ai_and_text(self):
        self.init()
        self.assertIn("1日3件", X.set_ai("3", "10-22", "", "", "TN SHOP の事実"))
        s = X.settings()
        self.assertEqual((s["ai_posts_per_day"], s["ai_hours"], s["ai_facts"]), (3, "10-22", "TN SHOP の事実"))
        for bad in (("99", "9-23"), ("x", "9-23"), ("3", "23-9")):
            with self.assertRaises(ValueError):
                X.set_ai(bad[0], bad[1], "", "", "")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}):
            self.assertIn("1日3件", X.ai_line(X.settings()))
            self.assertIn("TN SHOP の事実", X.ai_settings_text())
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertIn("鍵", X.ai_line(X.settings()))

    def test_worker_gets_api_key(self):
        captured = {}

        class P:
            pid = 1
        with patch.object(X, "worker_pid", return_value=None), patch.object(X, "_child", None), patch.object(X, "LOG_FILE", Path(self.tmp.name) / "l.log"), \
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test", "SECRET_OTHER": "no"}), \
                patch.object(X.subprocess, "Popen", side_effect=lambda *a, **kw: captured.update(kw) or P()):
            X.start_worker()
        self.assertEqual(captured["env"]["ANTHROPIC_API_KEY"], "sk-test")
        self.assertNotIn("SECRET_OTHER", captured["env"])                 # ほかの秘密は渡さない


if __name__ == "__main__":
    unittest.main()
