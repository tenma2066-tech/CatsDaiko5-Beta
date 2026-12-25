"""X の見回り（xbot/xbot/checks.py）：リプライ・数字・学び・シャドウバン・プロフィール。偽のブラウザと偽の AI で確かめる（X にはつながない）。"""
import datetime
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "xbot"))
from xbot import ai, checks, control, health, invite, store  # noqa: E402
from xbot.browser import Blocked, Canceled, LayoutChanged, NotLoggedIn, Unsure  # noqa: E402

NOW = time.time
DAY = 86400


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def post(i, age_h, text="本文", **kw):
    return {"id": str(i), "author": "me", "text": text, "time": iso(NOW() - age_h * 3600), "pinned": False, "views": None, **kw}


class FakeBrowser:
    """決めた答えを返すブラウザ。open_error は、開いたときに起きること。"""
    opened = 0

    def __init__(self, **kw):
        self.kw, self.sent, self.viewed = kw, [], []

    def __call__(self, *a, **k):
        type(self).opened += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def require_login(self):
        if self.kw.get("open_error"):
            raise self.kw["open_error"]

    def shot(self, name):
        return name + ".png"

    def my_handle(self):
        return self.kw.get("me", "me")

    def mentions(self, n):
        return self.kw.get("mentions", [])

    def thread_check(self, author, tid, me):
        return self.kw.get("threads", {}).get(tid, {"found": True, "parent_mine": True, "replied": False})

    def reply_to(self, author, tid, text, dry, before_send=None):
        if not dry and before_send and not before_send():
            raise Canceled("やめました")
        self.sent.append((tid, text, dry))
        if self.kw.get("unsure"):
            raise Unsure("分かりません")

    def my_posts(self, me, limit):
        return self.kw.get("posts", [])

    def post_views(self, me, tid):
        self.viewed.append(tid)
        v = self.kw.get("views", 100)
        return v(tid) if callable(v) else {"views": v, "likes": 1}

    def account_banner(self):
        return self.kw.get("banner", "")

    def search_from_ids(self, me):
        return self.kw.get("search", [])

    def search_works(self):
        return self.kw.get("works", True)

    def user_search_hit(self, me):
        return self.kw.get("hit", True)

    def profile_link(self, me):
        links = self.kw["links"]
        return links.pop(0) if len(links) > 1 else links[0]

    def set_profile_link(self, url, dry=False):
        self.sent.append(url)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = (store.DATA_DIR, store.DB_PATH)
        store.DATA_DIR, store.DB_PATH = self.tmp, os.path.join(self.tmp, "x.sqlite3")
        store.put("dry_run", False)
        store.put("mention_reply", True)
        FakeBrowser.opened = 0
        self.p = [patch.object(control.stop, "wait", return_value=False), patch.object(ai, "enabled", return_value=True), patch("builtins.print")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        store.DATA_DIR, store.DB_PATH = self.old
        shutil.rmtree(self.tmp)

    def go(self, fn, **kw):
        b = FakeBrowser(**kw)
        with patch.object(checks, "Browser", b):
            return fn(store.get_all()), b

    def q(self, sql, *a):
        with store.db() as d:
            return [dict(r) for r in d.execute(sql, a)]


class Gate(Base):
    def test_closed_gate_does_not_open_x(self):
        health.fail("x", "断られました")
        for fn in (checks.stats_now, checks.shadow_now, checks.mentions_now, checks.profile_now):
            (state, _, text), _b = self.go(fn)
            self.assertEqual(state, "failed")
            self.assertIn("休んでいます", text)
        self.assertEqual(FakeBrowser.opened, 0)

    def test_errors_close_the_right_gate(self):
        for e, name, logged in ((Blocked("断られました"), "x", True), (NotLoggedIn("切れています"), "x", False), (LayoutChanged("変わりました"), "stats", True)):
            store.update_status(logged_in=True)
            for g in ("x", "stats"):
                health.ok(g)
            (state, _, _t), _b = self.go(checks.stats_now, open_error=e)
            self.assertEqual(state, "failed")
            self.assertEqual(health.get(name)["state"], "rest", e)
            self.assertEqual(store.get("status")["logged_in"], logged)

    def test_owner_check_opens_once_and_recovers(self):
        health.fail("x", "断られました")
        (state, _, _t), _b = self.go(checks.check_login)
        self.assertEqual((state, health.get("x")["state"], store.get("status")["logged_in"]), ("ok", "ok", True))

    def test_ordinary_failures_are_told_on_the_third(self):
        for i in range(3):
            self.assertEqual(health.get("stats")["state"], "ok")
            self.go(checks.stats_now, open_error=RuntimeError("時間切れ"))
        self.assertEqual(health.get("stats")["state"], "rest")

    def test_one_routine_per_step_and_failure_is_contained(self):
        with patch.object(checks, "run") as r:
            for _ in range(8):
                checks.routines(store.get_all())
        self.assertEqual([c.args[0] for c in r.call_args_list], ["profile", "mention", "stats", "learn", "shadow"])


class Mention(Base):
    def setUp(self):
        super().setUp()
        with store.db() as d:
            d.execute("INSERT INTO mentions(id, author, at, action) VALUES('1','a',1,'old')")

    def m(self, i=2, text="いいね"):
        return post(i, 1, text) | {"author": "guest"}

    def reply(self, action="reply", text="ありがとうございます", reason="r"):
        return patch.object(ai, "write_public_reply", return_value=({"action": action, "text": text, "reason": reason}, 0.02))

    def test_reply_once(self):
        with self.reply():
            (state, n, _), b = self.go(checks.mentions_now, mentions=[self.m()])
            self.assertEqual((state, n, len(b.sent)), ("ok", 1, 1))
            (state, n, _), b = self.go(checks.mentions_now, mentions=[self.m()])
        self.assertEqual((state, n, b.sent), ("empty", 0, []))
        self.assertEqual(self.q("SELECT use, ok FROM ai_calls"), [{"use": "mention", "ok": 1}])

    def test_unsure_is_never_sent_twice(self):
        with self.reply():
            self.go(checks.mentions_now, mentions=[self.m()], unsure=True)
            self.assertEqual(self.q("SELECT action FROM mentions WHERE id='2'"), [{"action": "unsure"}])
            (_, n, _t), b = self.go(checks.mentions_now, mentions=[self.m()])
        self.assertEqual((n, b.sent), (0, []))

    def test_paused_just_before_sending(self):
        def pause(*a, **k):
            store.put("paused", True)
            return {"action": "reply", "text": "x", "reason": ""}, 0
        with patch.object(ai, "write_public_reply", side_effect=pause):
            _, b = self.go(checks.mentions_now, mentions=[self.m()])
        self.assertEqual(b.sent, [])
        self.assertEqual(self.q("SELECT 1 FROM mentions WHERE id='2'"), [])       # あとで、もう一度見る

    def test_ai_failure_goes_to_a_person(self):
        with patch.object(ai, "write_public_reply", side_effect=ai.AIError("だめ", 0.03)):
            _, b = self.go(checks.mentions_now, mentions=[self.m()])
        self.assertEqual(b.sent, [])
        self.assertEqual(len(self.q("SELECT 1 FROM handoffs WHERE done=0")), 1)
        self.assertEqual(self.q("SELECT ok, yen FROM ai_calls"), [{"ok": 0, "yen": 0.03}])

    def test_names_and_texts_are_not_logged(self):
        with self.reply("handoff", "", "guest さんの返金の話"):
            self.go(checks.mentions_now, mentions=[self.m(text="ひみつの文")])
        log = " ".join(r["msg"] for r in self.q("SELECT msg FROM events"))
        self.assertIn("要対応", log)
        self.assertNotIn("guest", log)
        self.assertNotIn("ひみつ", log)
        self.assertNotIn("返金の話", log)                                          # AI が書いたわけも、記録には出さない（表の側だけ）
        self.assertIn("AI が、人が答えたほうがよいと判断しました", log)
        self.assertEqual(self.q("SELECT reason FROM mentions WHERE id='2'"), [{"reason": "guest さんの返金の話"}])

    def test_others_talk_and_replied(self):
        th = {"2": {"found": True, "parent_mine": False, "replied": False}, "3": {"found": True, "parent_mine": True, "replied": True}, "4": {"found": False}}
        with self.reply():
            _, b = self.go(checks.mentions_now, mentions=[self.m(i) for i in (2, 3, 4)], threads=th)
        self.assertEqual(b.sent, [])
        self.assertEqual([r["action"] for r in self.q("SELECT action FROM mentions WHERE id>1 ORDER BY id")], ["not_for_me", "manual", "gone"])


class Stats(Base):
    def test_measured_at_24h_and_72h_only(self):
        ps = [post(i, h) for i, h in enumerate((2, 23, 25, 30, 71, 73, 90, 130), 100)] + [post(200, 26, pinned=True)]
        (state, n, _), b = self.go(checks.stats_now, posts=ps)
        self.assertEqual((state, n), ("ok", 4))
        self.assertEqual(sorted(b.viewed), ["102", "103", "105", "106"])        # 24〜54 時間と 72〜102 時間。固定した投稿は数えない
        _, b = self.go(checks.stats_now, posts=ps)
        self.assertEqual(b.viewed, [])                                           # 同じ時期に 2 回は数えない
        self.assertEqual(self.q("SELECT views, likes, replies FROM post_stats WHERE id='100'"), [{"views": None, "likes": None, "replies": None}])
        self.assertAlmostEqual(self.q("SELECT age_h FROM post_stats WHERE id='105'")[0]["age_h"], 73, delta=0.2)

    def test_unreadable_keeps_old_numbers(self):
        self.go(checks.stats_now, posts=[post(1, 30)], views=500)
        with store.db() as d:
            d.execute("UPDATE post_stats SET posted=posted-?", (45 * 3600,))
        self.go(checks.stats_now, posts=[post(9, 1)], views=lambda t: {"views": None, "likes": 0})
        self.assertEqual(self.q("SELECT views FROM post_stats WHERE id='1'"), [{"views": 500}])
        self.go(checks.stats_now, posts=[post(9, 1)], views=lambda t: {"views": 700, "likes": None})
        self.assertEqual(self.q("SELECT views, likes FROM post_stats WHERE id='1'"), [{"views": 700, "likes": 1}])

    def test_nothing_readable_is_a_failure(self):
        for kw in ({"posts": []}, {"posts": [post(i, 30) for i in range(4)], "views": None}):
            (state, _, text), _b = self.go(checks.stats_now, **kw)
            self.assertEqual(state, "failed", text)

    def test_known_post_not_in_the_list_is_measured(self):
        with store.db() as d:      # 1 日にたくさん出すと、一覧からはすぐ消える
            d.execute("INSERT INTO runs(post_id, slot, state, text, created, done_at, tweet_id) VALUES(1,1,'posted','x',1,?,'777')", (NOW() - 30 * 3600,))
        _, b = self.go(checks.stats_now, posts=[post(1, 1)])
        self.assertEqual(b.viewed, ["777"])

    def test_opens_a_few_each_time(self):
        _, b = self.go(checks.stats_now, posts=[post(i, 30) for i in range(20)] + [post(100 + i, 80) for i in range(20)])
        self.assertEqual(len(b.viewed), 2 * checks.OPEN_MAX)


class Learn(Base):
    def fill(self, n, views=lambda i: 100, age=73, hour=20, pinned=0):
        base = datetime.datetime.now(checks.logic.JST).replace(hour=hour, minute=0) - datetime.timedelta(days=5)
        with store.db() as d:
            for i in range(n):
                d.execute("INSERT INTO post_stats(id, text, posted, views, likes, checked, age_h, pinned) VALUES(?,?,?,?,1,1,?,?)",
                          (f"{hour}-{age}-{pinned}-{i}", "x", base.timestamp() + i, views(i), age, pinned))

    def test_needs_enough_of_the_same_age(self):
        self.fill(11)
        self.fill(30, age=25, hour=9)
        self.fill(30, hour=10, pinned=1)
        self.fill(30, hour=11, views=lambda i: None)
        with patch.object(ai, "analyze_posts") as a:
            self.assertEqual(checks.learn_now(store.get_all())[0], "empty")
        a.assert_not_called()

    def test_counting_is_done_by_code(self):
        self.fill(8, views=lambda i: 300 + i, hour=21)
        self.fill(8, views=lambda i: 50 + i, hour=9)
        with patch.object(ai, "analyze_posts", return_value=({"summary": "夜がよい", "tips": ["a"]}, 0.1)) as a:
            state, n, _ = checks.learn_now(store.get_all())
        self.assertEqual((state, n), ("ok", 16))
        table, top, low = a.call_args.args
        self.assertIn("夜（17〜23時）：8件・まん中 303.5", table)
        self.assertGreater(min(r["views"] for r in top), max(r["views"] for r in low))
        self.assertEqual(self.q("SELECT best_hours FROM insights"), [{"best_hours": "[21]"}])


class Shadow(Base):
    P = [post(i, 2) for i in range(5)]

    def level(self, **kw):
        out, _ = self.go(checks.shadow_now, **kw)
        return store.get("shadow")["level"], out

    def test_ok_and_unknown(self):
        self.assertEqual(self.level(posts=self.P, search=["0", "1", "2"])[0], "ok")
        lv, out = self.level(posts=[])                                         # 何も読めていないのに「問題なし」と言わない
        self.assertEqual((lv, out[0]), ("unknown", "failed"))
        lv, out = self.level(posts=self.P, search=[], hit=False, works=False)     # 検索が止まっているだけ
        self.assertEqual((lv, out[0]), ("unknown", "failed"))
        self.assertFalse(store.get("post_hold"))

    def test_stops_posting_only_when_it_repeats(self):
        store.put("shadow_autopause", True)
        self.assertEqual(self.level(posts=self.P, search=[])[0], "bad")
        self.assertFalse(store.get("post_hold"))
        self.level(posts=self.P, search=[])
        self.assertIn("シャドウバン", store.get("post_hold"))

    def test_views_drop_uses_same_age(self):
        with store.db() as d:
            for i in range(20):
                d.execute("INSERT INTO post_stats(id, posted, views, checked, age_h) VALUES(?,?,?,1,25)", (f"s{i}", NOW() - DAY - i * 3600, 30 if i < 5 else 1000))
        self.assertEqual(self.level(posts=self.P, search=["0", "1", "2"])[0], "warn")
        with store.db() as d:
            d.execute("UPDATE post_stats SET age_h=2 WHERE views=30")             # 出たばかりの少ない数字と、くらべない
        self.assertEqual(self.level(posts=self.P, search=["0", "1", "2"])[0], "ok")


class Profile(Base):
    OLD, NEW = "discord." + "gg/oldold", "https://discord." + "gg/newnew"

    def go_p(self, alive, links, **kw):
        with patch.object(invite, "current", return_value=self.NEW), patch.object(invite, "alive", side_effect=lambda c: alive.get(c)):
            return self.go(checks.profile_now, links=list(links), **kw)

    def test_fixes_a_dead_link(self):
        (state, n, _), b = self.go_p({"oldold": False, "newnew": True}, [self.OLD, self.NEW])
        self.assertEqual((state, n, len(b.sent)), ("ok", 1, 1))
        self.assertTrue(store.get("profile_invite")["ok"])

    def test_does_not_touch_when_unsure(self):
        for alive in ({"oldold": None, "newnew": True}, {"oldold": False, "newnew": None}):
            (state, _, text), b = self.go_p(alive, [self.OLD])
            self.assertEqual((state, b.sent), ("failed", []), text)
            self.assertIsNot(store.get("profile_invite")["ok"], True)              # 確かめられないのに ✅ にしない
        (state, _, _t), b = self.go_p({"oldold": True}, [self.OLD])
        self.assertEqual((state, b.sent), ("ok", []))
        (state, _, _t), b = self.go_p({}, [None])                                  # 読めなかったのに「出ていない」と言わない
        self.assertEqual((state, b.sent), ("failed", []))
        (state, _, _t), b = self.go_p({}, ["https://example.com/"])
        self.assertEqual((state, b.sent, store.get("profile_invite")["ok"]), ("empty", [], None))


if __name__ == "__main__":
    unittest.main()
