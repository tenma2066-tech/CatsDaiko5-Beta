"""文・時刻・ルールの計算と、管理画面（web.py）の試験。投稿・DM・見回りは、上のフォルダの test_xbot_*.py にある（Xには接続しない）。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest

tmp = tempfile.mkdtemp()
os.environ["XBOT_DATA_DIR"] = tmp
os.environ["XBOT_ADMIN_PASSWORD"] = "test-pass"
os.environ["XBOT_COOKIE_SECURE"] = "0"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from xbot import logic, store  # noqa: E402


def R(**kw):
    base = dict(id=1, name="r", kind="keyword", keywords="", match="any", reply="x", enabled=1, priority=100)
    base.update(kw)
    return base


class Logic(unittest.TestCase):
    def test_keyword_any_all_and_width(self):
        r = R(keywords="料金, ねだん")
        self.assertTrue(logic.rule_matches(r, "料金はいくらですか", False))
        self.assertTrue(logic.rule_matches(r, "ネダン？".replace("ネダン", "ねだん"), False))
        self.assertFalse(logic.rule_matches(r, "こんにちは", False))
        self.assertTrue(logic.rule_matches(R(keywords="ＰＡＹＰＡＹ"), "paypayで払えますか", False))   # 全角・大文字を無視
        a = R(keywords="料金、代行", match="all")
        self.assertFalse(logic.rule_matches(a, "料金は？", False))
        self.assertTrue(logic.rule_matches(a, "代行の料金は？", False))
        self.assertFalse(logic.rule_matches(R(keywords=" , "), "なんでも", False))
        self.assertFalse(logic.rule_matches(R(keywords="料金", enabled=0), "料金", False))

    def test_pick_rule_priority_and_kinds(self):
        rules = [R(id=1, kind="always", priority=200, reply="always"), R(id=2, keywords="料金", priority=10, reply="price"),
                 R(id=3, kind="first_time", priority=50, reply="hello")]
        self.assertEqual(logic.pick_rule(rules, "料金は？", True)["reply"], "price")
        self.assertEqual(logic.pick_rule(rules, "こんにちは", True)["reply"], "hello")
        self.assertEqual(logic.pick_rule(rules, "こんにちは", False)["reply"], "always")
        self.assertIsNone(logic.pick_rule([R(keywords="料金")], "やあ", False))

    def test_limits(self):
        now = logic.parse_jst("2026-11-20T12:00")
        self.assertTrue(logic.can_post([now - 3600] * 4, now, 5))
        self.assertFalse(logic.can_post([now - 3600] * 5, now, 5))
        self.assertTrue(logic.can_post([now - 13 * 3600] * 5, now, 5))       # 前日の分は数えない（日本時間で日付が変わる）
        self.assertFalse(logic.can_reply([now - 100] * 10, now, 10))
        self.assertTrue(logic.can_reply([now - 4000] * 10, now, 10))
        self.assertTrue(logic.in_cooldown(now - 3600, now, 24))
        self.assertFalse(logic.in_cooldown(None, now, 24))
        self.assertFalse(logic.in_cooldown(now - 25 * 3600, now, 24))

    def test_time_and_misc(self):
        self.assertEqual(logic.fmt_jst(logic.parse_jst("2026-11-20T21:30")), "11/20 21:30")
        self.assertTrue(logic.is_own_preview("あなた: ありがとう"))
        self.assertTrue(logic.is_own_preview("You: thanks"))
        self.assertFalse(logic.is_own_preview("料金は？"))
        self.assertEqual(logic.post_length("abc"), 3)
        self.assertEqual(logic.post_length("あい"), 4)
        self.assertNotEqual(logic.msg_hash("/messages/1", "a"), logic.msg_hash("/messages/2", "a"))
        self.assertEqual(logic.msg_hash("/m/1", "ＡＢＣ"), logic.msg_hash("/m/1", "abc"))


class Repeat(unittest.TestCase):
    def test_next_time(self):
        t = logic.parse_jst("2026-11-20T10:00")          # 金曜
        self.assertEqual(logic.fmt_jst(logic.next_time({"type": "daily", "time": "09:00"}, t)), "11/21 09:00")
        self.assertEqual(logic.fmt_jst(logic.next_time({"type": "daily", "time": "21:30"}, t)), "11/20 21:30")
        self.assertEqual(logic.fmt_jst(logic.next_time({"type": "weekly", "time": "09:00", "days": [0, 2]}, t)), "11/23 09:00")  # 月
        self.assertEqual(logic.fmt_jst(logic.next_time({"type": "hours", "hours": 6, "anchor": t}, t + 7 * 3600)), "11/20 22:00")
        self.assertIsNone(logic.next_time({"type": "weekly", "time": "09:00", "days": []}, t))
        self.assertEqual(logic.describe_repeat({"type": "weekly", "time": "09:00", "days": [5, 0]}), "毎週 月・土 09:00")
        self.assertEqual(logic.render_text("{日付}({曜日}) {時刻}", t), "11/20(金) 10:00")


class Cookies(unittest.TestCase):
    def test_parse(self):
        from xbot import cookies
        tok = "a" * 40
        ck = cookies.parse("", tok, "b" * 64)
        self.assertEqual({c["name"] for c in ck}, {"auth_token", "ct0"})
        self.assertTrue(all(c["domain"] == ".x.com" and c["secure"] for c in ck))
        js = '[{"name":"auth_token","value":"%s","domain":".x.com","httpOnly":true},{"name":"ct0","value":"%s","domain":".x.com"},' \
             '{"name":"twid","value":"u%%3D1","domain":".x.com"},{"name":"other","value":"1","domain":".google.com"}]' % (tok, "c" * 64)
        names = {c["name"] for c in cookies.parse(js, "", "")}
        self.assertEqual(names, {"auth_token", "ct0", "twid"})
        for bad in (("", "", ""), ("not json", "", ""), ("", "short!", "")):
            with self.assertRaises(ValueError):
                cookies.parse(*bad)

    def test_web_route(self):
        from unittest import mock
        from xbot import web
        c = web.app.test_client()
        c.post("/login", data={"password": "test-pass"}); c.get("/")
        with c.session_transaction() as ss:
            csrf = ss["csrf"]
        with mock.patch.object(web.xlogin, "call", return_value={"state": "running", "step": 2, "label": "x"}) as call:
            r = c.post("/xcookie", data={"csrf": csrf, "auth_token": "a" * 40, "ct0": "b" * 64})
            self.assertEqual(r.headers["Location"], "/xcookie/status")
            self.assertEqual(call.call_args.args[0], "cookies")
            page = c.get("/xcookie/status").get_data(as_text=True)
            self.assertIn('http-equiv="refresh"', page)       # 進行中は自動で更新
        with mock.patch.object(web.xlogin, "call", return_value={"state": "done", "step": 4, "label": "ok"}):
            page = c.get("/xcookie/status").get_data(as_text=True)
            self.assertIn("完了しました", page)
            self.assertNotIn('http-equiv="refresh"', page)
        page = c.post("/xcookie", data={"csrf": csrf, "auth_token": "x"}).get_data(as_text=True)
        self.assertIn("形が正しくありません", page)


class ChatPin(unittest.TestCase):
    def test_pin_route(self):
        from unittest import mock
        from xbot import web
        c = web.app.test_client()
        c.post("/login", data={"password": "test-pass"}); c.get("/")
        with c.session_transaction() as ss:
            csrf = ss["csrf"]
        with mock.patch.object(web.xlogin, "call", return_value={"state": "running", "step": 2, "label": "x"}) as call:
            self.assertIn("4桁", c.post("/chatpin", data={"csrf": csrf, "pin": "12a"}).get_data(as_text=True))
            call.assert_not_called()
            r = c.post("/chatpin", data={"csrf": csrf, "pin": "1234"})
            self.assertEqual(r.headers["Location"], "/chatpin/status")
            self.assertEqual(call.call_args.args, ("pin", "1234"))
            self.assertIn("チャットの暗証番号", c.get("/chatpin/status").get_data(as_text=True))


class Web(unittest.TestCase):
    def setUp(self):
        from xbot import web
        self.web = web
        self.c = web.app.test_client()

    def login(self):
        self.c.post("/login", data={"password": "test-pass"})
        return self._csrf()

    def _csrf(self):
        self.c.get("/")
        with self.c.session_transaction() as s:
            return s["csrf"]

    def test_requires_login_and_csrf(self):
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertEqual(self.c.get("/auth").status_code, 401)
        self.c.post("/login", data={"password": "wrong"})
        self.assertEqual(self.c.get("/").status_code, 302)
        csrf = self.login()
        self.assertEqual(self.c.get("/auth").status_code, 200)
        self.assertEqual(self.c.post("/action/pause", data={"csrf": "bad"}).status_code, 400)   # CSRFなしは拒否
        self.c.post("/action/pause", data={"csrf": csrf})
        self.assertTrue(store.get("paused"))
        self.c.post("/action/resume", data={"csrf": csrf})
        self.assertFalse(store.get("paused"))
        r = self.c.post("/action/check_dm", data={"csrf": csrf, "back": "dm"})
        self.assertEqual((store.get("request"), r.headers["Location"]), ("check_dm", "/?tab=dm"))
        store.put("request", "")

    def test_edit_scheduled_post(self):
        csrf = self.login()
        self.c.post("/post/new", data={"csrf": csrf, "text": "はじめの文", "at": "2030-01-01T09:00",
                                       "images": [(io.BytesIO(b"\x89PNG"), "a.png"), (io.BytesIO(b"\x89PNG"), "b.png")]}, content_type="multipart/form-data")
        with store.db() as d:
            row = dict(d.execute("SELECT * FROM posts ORDER BY id DESC LIMIT 1").fetchone())
        imgs = json.loads(row["images"])
        self.assertIn("編集する", self.c.get("/?tab=posts").get_data(as_text=True))
        self.c.post(f"/post/{row['id']}/edit", data={"csrf": csrf, "text": "直した文", "at": "2030-02-03T21:30", "drop": [imgs[0]]})
        with store.db() as d:
            got = dict(d.execute("SELECT * FROM posts WHERE id=?", (row["id"],)).fetchone())
        self.assertEqual((got["text"], got["state"], json.loads(got["images"])), ("直した文", "scheduled", [imgs[1]]))
        self.assertEqual(logic.fmt_jst(got["at"]), "02/03 21:30")
        self.assertFalse(os.path.exists(os.path.join(store.UPLOAD_DIR, imgs[0])))
        self.assertTrue(os.path.exists(os.path.join(store.UPLOAD_DIR, imgs[1])))
        self.c.post(f"/post/{row['id']}/edit", data={"csrf": csrf, "text": "", "drop": [imgs[1]]})      # 空にはできない
        with store.db() as d:
            self.assertEqual(d.execute("SELECT text FROM posts WHERE id=?", (row["id"],)).fetchone()["text"], "直した文")
            d.execute("UPDATE posts SET state='posting' WHERE id=?", (row["id"],))
        self.c.post(f"/post/{row['id']}/edit", data={"csrf": csrf, "text": "投稿中は変えない"})
        with store.db() as d:
            self.assertEqual(d.execute("SELECT text FROM posts WHERE id=?", (row["id"],)).fetchone()["text"], "直した文")
        self.assertEqual(self.c.post(f"/post/{row['id']}/edit", data={"text": "x"}).status_code, 400)   # CSRF なしは不可

    def test_edit_repeating_post(self):
        csrf = self.login()
        self.c.post("/post/new", data={"csrf": csrf, "text": "毎日の投稿", "at": "2030-01-07T09:00", "repeat": "daily"})
        with store.db() as d:
            pid = d.execute("SELECT id FROM posts ORDER BY id DESC LIMIT 1").fetchone()["id"]
        def get():
            with store.db() as d:
                return dict(d.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())
        page = self.c.get("/?tab=posts").get_data(as_text=True)
        self.assertIn('<option value="daily" selected>', page)                # いまの設定が入った状態で開く
        # 毎日 → 毎週（月・金）21:30。2030-01-07 は月曜
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "週の投稿", "at": "2030-01-07T21:30", "repeat": "weekly", "days": ["0", "4"]})
        got = get()
        self.assertEqual(json.loads(got["repeat"]), {"type": "weekly", "time": "21:30", "days": [0, 4]})
        self.assertEqual((got["text"], got["state"], logic.fmt_jst(got["at"])), ("週の投稿", "scheduled", "01/07 21:30"))
        # 曜日なしは保存しない
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "x", "at": "2030-01-07T21:30", "repeat": "weekly"})
        self.assertEqual(get()["text"], "週の投稿")
        # 毎週（水だけ）に変えると、次の水曜へ
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "週の投稿", "at": "2030-01-07T21:30", "repeat": "weekly", "days": ["2"]})
        self.assertEqual(logic.fmt_jst(get()["at"]), "01/09 21:30")
        # 6時間ごと
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "週の投稿", "at": "2030-01-10T06:00", "repeat": "hours", "every_hours": "6"})
        rep = json.loads(get()["repeat"])
        self.assertEqual((rep["type"], rep["hours"], logic.fmt_jst(rep["anchor"])), ("hours", 6, "01/10 06:00"))
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "x", "at": "2030-01-10T06:00", "repeat": "hours", "every_hours": "999"})
        self.assertEqual(get()["text"], "週の投稿")
        # くり返しをやめる（1回だけの予約に）
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "1回だけ", "at": "2030-03-01T12:00", "repeat": "none"})
        got = get()
        self.assertEqual((got["repeat"], got["text"], logic.fmt_jst(got["at"])), (None, "1回だけ", "03/01 12:00"))
        # 1回だけ → 毎日 にもできる
        self.c.post(f"/post/{pid}/edit", data={"csrf": csrf, "text": "1回だけ", "at": "2030-03-01T12:00", "repeat": "daily"})
        self.assertEqual(json.loads(get()["repeat"]), {"type": "daily", "time": "12:00"})
        # 定期の「実行の記録」（parent つき）は編集できない
        with store.db() as d:
            d.execute("INSERT INTO posts(text, images, at, state, created, parent) VALUES('記録','[]',?,'dry',?,?)", (time.time(), time.time(), pid))
            rec = d.execute("SELECT id FROM posts ORDER BY id DESC LIMIT 1").fetchone()["id"]
        self.c.post(f"/post/{rec}/edit", data={"csrf": csrf, "text": "変えない", "repeat": "none"})
        with store.db() as d:
            self.assertEqual(d.execute("SELECT text FROM posts WHERE id=?", (rec,)).fetchone()["text"], "記録")

    def test_post_with_image_and_validation(self):
        csrf = self.login()
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
        r = self.c.post("/post/new", data={"csrf": csrf, "text": "テスト投稿", "at": "2030-01-01T09:00",
                                           "images": [(io.BytesIO(png), "a.png")]}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        with store.db() as d:
            row = d.execute("SELECT * FROM posts ORDER BY id DESC").fetchone()
        self.assertEqual((row["text"], row["state"]), ("テスト投稿", "scheduled"))
        self.assertEqual(logic.fmt_jst(row["at"]), "01/01 09:00")
        self.assertIn(".png", row["images"])
        page = self.c.get("/?tab=posts").get_data(as_text=True)
        self.assertIn("テスト投稿", page)
        self.assertIn("下書きモード中", page)
        long_ok = "あ" * 3000                     # Plus の長文ポスト：280字を超えても予約できる
        self.c.post("/post/new", data={"csrf": csrf, "text": long_ok, "at": "2030-01-02T09:00"})
        with store.db() as d:
            self.assertEqual(d.execute("SELECT text FROM posts ORDER BY id DESC").fetchone()["text"], long_ok)
        too_long = "あ" * (logic.MAX_POST_LEN // 2 + 1)
        self.c.post("/post/new", data={"csrf": csrf, "text": too_long})
        self.assertIn("長すぎます", self.c.get("/?tab=posts").get_data(as_text=True))
        self.c.post("/post/new", data={"csrf": csrf, "text": "x", "images": [(io.BytesIO(b"x"), "a.heic")]}, content_type="multipart/form-data")
        self.assertIn("HEIC", self.c.get("/?tab=posts").get_data(as_text=True))
        self.c.post(f"/post/{row['id']}/cancel", data={"csrf": csrf})
        with store.db() as d:
            self.assertEqual(d.execute("SELECT state FROM posts WHERE id=?", (row["id"],)).fetchone()["state"], "canceled")

    def test_rules_crud(self):
        csrf = self.login()
        self.c.post("/rule/new", data={"csrf": csrf, "name": "料金", "kind": "keyword", "keywords": "料金,値段", "reply": "料金表です", "priority": "10"})
        self.c.post("/rule/new", data={"csrf": csrf, "kind": "keyword", "keywords": "", "reply": "x"})   # キーワードなしは不可
        with store.db() as d:
            rows = d.execute("SELECT * FROM rules").fetchall()
        self.assertEqual(len(rows), 1)
        rid = rows[0]["id"]
        self.c.post(f"/rule/{rid}/edit", data={"csrf": csrf, "name": "料金2", "kind": "always", "reply": "いつも", "priority": "5"})
        self.c.post(f"/rule/{rid}/toggle", data={"csrf": csrf})
        with store.db() as d:
            r = d.execute("SELECT * FROM rules WHERE id=?", (rid,)).fetchone()
        self.assertEqual((r["name"], r["kind"], r["enabled"], r["priority"]), ("料金2", "always", 0, 5))
        self.assertIn("料金2", self.c.get("/?tab=dm").get_data(as_text=True))

    def test_settings_and_login_screen(self):
        csrf = self.login()
        self.c.post("/settings", data={"csrf": csrf, "max_posts_day": "3", "max_replies_hour": "8", "dm_interval_min": "10",
                                       "reply_cooldown_hours": "12", "dm_scan_limit": "5"})
        self.assertEqual((store.get("max_posts_day"), store.get("max_replies_hour")), (3, 8))
        self.c.post("/settings", data={"csrf": csrf, "max_posts_day": "999", "max_replies_hour": "8", "dm_interval_min": "10",
                                       "reply_cooldown_hours": "12", "dm_scan_limit": "5"})
        self.assertEqual(store.get("max_posts_day"), 3)
        self.assertEqual(self.c.get("/login-screen").status_code, 302)    # 準備していないときは開けない
        self.c.post("/action/login_start", data={"csrf": csrf})
        self.assertGreater(store.get("login_until"), time.time())
        page = self.c.get("/login-screen").get_data(as_text=True)
        self.assertIn("/novnc/vnc.html", page)
        self.c.post("/action/login_stop", data={"csrf": csrf})
        self.assertEqual(store.get("login_until"), 0)
        self.assertTrue(store.get("dry_run"))        # 最初は下書きモード
        self.assertFalse(store.get("dm_enabled"))    # DM返信は最初はオフ


class WebForms(unittest.TestCase):
    def setUp(self):
        with store.db() as d:
            d.execute("DELETE FROM posts")
            d.execute("DELETE FROM rules")

    def test_web_repeat_form(self):
        from xbot import web
        c = web.app.test_client()
        c.post("/login", data={"password": "test-pass"}); c.get("/")
        with c.session_transaction() as ss:
            csrf = ss["csrf"]
        c.post("/post/new", data={"csrf": csrf, "text": "週報", "at": "2030-01-07T20:00", "repeat": "weekly", "days": ["0", "4"]})
        c.post("/post/new", data={"csrf": csrf, "text": "x", "at": "2030-01-07T20:00", "repeat": "weekly"})   # 曜日なしは不可
        with store.db() as d:
            rows = [dict(r) for r in d.execute("SELECT * FROM posts WHERE text IN ('週報','x')")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(_json_days(rows[0]), [0, 4])
        self.assertIn("毎週 月・金 20:00", c.get("/?tab=posts").get_data(as_text=True))

    def test_handoff_rule_form_allows_empty_reply(self):
        from xbot import web
        cl = web.app.test_client(); cl.post("/login", data={"password": "test-pass"}); cl.get("/")
        with cl.session_transaction() as ss:
            csrf = ss["csrf"]
        cl.post("/rule/new", data={"csrf": csrf, "name": "トラブル", "kind": "handoff", "keywords": "返金", "reply": "", "priority": "1"})
        cl.post("/rule/new", data={"csrf": csrf, "name": "空", "kind": "keyword", "keywords": "x", "reply": "", "priority": "1"})   # ふつうのルールは返信文が必要
        cl.post("/rule/new", data={"csrf": csrf, "name": "kwなし", "kind": "handoff", "keywords": "", "reply": "", "priority": "1"})
        with store.db() as d:
            self.assertEqual([r["name"] for r in d.execute("SELECT name FROM rules")], ["トラブル"])


def _json_days(row):
    import json as _j
    return _j.loads(row["repeat"])["days"]


class SwapInvite(unittest.TestCase):
    def test_swap_invite(self):
        new = "https://discord.gg/NEWcode1"
        ov = {"url": new, "until": 2000.0}
        t = "注文は👇\nhttps://discord.gg/OLDabc123\nほか https://discord.com/invite/Other9 #タグ"
        self.assertEqual(logic.swap_invite(t, ov, 1000.0), f"注文は👇\n{new}\nほか {new} #タグ")
        self.assertEqual(logic.swap_invite(t, ov, 2000.0), t)                     # 期限が来たら元のまま（自動で戻る）
        self.assertEqual(logic.swap_invite(t, None, 1000.0), t)
        self.assertEqual(logic.swap_invite(t, {"url": "https://evil.example/x", "until": 9e9}, 1000.0), t)   # 招待以外には差し替えない
        self.assertEqual(logic.swap_invite("リンクなし", ov, 1000.0), "リンクなし")


if __name__ == "__main__":
    unittest.main(verbosity=1)
