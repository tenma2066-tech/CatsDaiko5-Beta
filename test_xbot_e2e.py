"""X 自動化の通し：常駐の 1 回分（worker.step）を、本物の部品（台帳・ブラウザ・ログインの窓口）のまま、偽の X に向けて動かす。
偽の X は手元の WebKit の中だけにある（外へはつながない）。AI だけ、決まった答えを返す偽物。"""
import json
import os
import re
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "xbot"), HERE]
from test_xbot_browser import COMPOSE, LOGIN, NAV, Clock, Data, art, created, find_webkit, no_browser, tweet_id  # noqa: E402
from test_xbot_dm import ago, inbox, shadow  # noqa: E402
from xbot import ai, control, cookies, dm, dmpage, health, store, worker, xlogin  # noqa: E402
from xbot import browser as B  # noqa: E402

KEEP = '''<script>const press=send;send=function(k){window.nk='mine-'+Date.now();
fetch('/i/api/dm',{method:'POST',body:JSON.stringify([k,window.nk,document.querySelector('textarea').value])});press(k);};</script>'''


class FakeX:
    """投稿と会話を覚えている、小さな X。"""
    def __init__(self):
        self.posts, self.chats, self.opened = [], {}, []
        self.pin, self.blocked, self.answer = False, (), "ok"

    def page(self, path, logged_in):
        if any(path.startswith(b) for b in self.blocked):
            return 403, "Sorry, you have been blocked"
        if not logged_in:
            return 200, LOGIN
        if path == "/compose/post":
            return 200, COMPOSE.replace("@@MODE", "api").replace("@@LEFT", "").replace("@@IMG", "").replace("body:'{}'", "body:JSON.stringify(window.sent.at(-1))")
        if path == "/i/chat":
            if self.pin:
                return 200, shadow(NAV + '<div data-testid="pin-code-input-container"><input oninput="if(this.value===\'1234\')fetch(\'/i/api/pin\',{method:\'POST\'}).then(()=>this.parentNode.remove())"></div><div data-testid="dm-inbox"></div>')
            if not self.chats:
                return 200, shadow(NAV + '<div data-testid="dm-inbox">まだメッセージはありません</div>')
            return 200, shadow(inbox(self.chats, real=True).replace("['new1',1,v]", "[window.nk,1,v]").replace("2026-12-25T00:00:00Z", ago(60)) + KEEP)
        if path == "/i/chat/requests":
            return 200, NAV + '<div data-testid="dm-inbox">リクエストはありません</div>'
        if path == "/home":
            return 200, NAV + '<a data-testid="AppTabBar_Profile_Link" aria-label="Profile" href="/me1">me</a>' + art(1, "だれかの投稿", who="other")
        return 200, NAV + "".join(art(i, t) for i, t in reversed(self.posts)) + art(1, "前の投稿")

    def serve(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if req.method == "POST":
            body = req.post_data
            if path.endswith("CreateTweet"):
                tid = tweet_id(time.time(), len(self.posts))
                self.posts.append((tid, json.loads(body)["text"]))
                return route.abort() if self.answer == "lost" else route.fulfill(status=200, content_type="application/json", body=json.dumps(created(tid)))
            if path == "/i/api/pin":
                self.pin = False
            elif path == "/i/api/dm":
                k, key, text = json.loads(body)
                self.chats[k].append([key, 1, text.replace("\n", "<br>")])
            return route.fulfill(status=200, body="{}")
        if req.resource_type != "document":
            return route.abort()
        self.opened.append(path)
        status, body = self.page(path, any(c["name"] == "auth_token" for c in req.frame.page.context.cookies("https://x.com")))
        return route.fulfill(status=status, content_type="text/html; charset=utf-8", body=body)


class Whole(Data):
    def setUp(self):
        find_webkit()
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                if not os.path.exists(p.webkit.executable_path):
                    no_browser("本体が無い")
        except ImportError as e:
            no_browser(str(e))
        super().setUp()
        self.x, real_open = FakeX(), B.Browser._open
        self.replies = []

        def open_fake(b):
            real_open(b)
            b.ctx.route("**/*", self.x.serve)

        def reply(persona, facts, text, who, must, history=None):
            self.replies.append(text)
            return {"action": "reply", "text": "1つ50円からです", "reason": ""}, 0.1
        clock = Clock(8)
        for p in (patch.object(B.Browser, "_open", open_fake), patch.object(B, "time", clock), patch.object(B, "human_pause", lambda *a: None),
                  patch.object(dmpage, "time", clock), patch.object(dmpage, "human_pause", lambda *a: None), patch.object(xlogin, "time", clock),
                  patch.object(control.stop, "wait", lambda *a: False), patch.object(ai, "enabled", lambda: True), patch.object(ai, "write_reply", reply),
                  patch.object(ai, "rewrite_promo", lambda text, **k: (text, 0.0)), patch.multiple(xlogin, PORT=0, TOKEN_FILE=os.path.join(self.tmp.name, "t"))):
            p.start()
            self.patches.append(p)
        control.stop.clear()
        control.login_wanted.clear()
        for k, v in {"dry_run": False, "paused": False, "dm_enabled": True, "ai_reply": True, "ai_posts_per_day": 0, "stats_every_h": 0, "learn_every_h": 0,
                     "shadow_every_h": 0, "mention_reply": False, "profile_link": False, "my_handle": "me1"}.items():
            store.put(k, v)
        self.srv = xlogin.serve()
        xlogin.PORT = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def add(self, text, at=None, repeat=None):
        with store.db() as d:
            return d.execute("INSERT INTO posts(text, at, created, repeat) VALUES(?,?,?,?)", (text, at or time.time() - 5, time.time(), repeat)).lastrowid

    def q(self, sql, *a):
        with store.db() as d:
            return [dict(r) for r in d.execute(sql, a)]

    def steps(self, n=2):
        for _ in range(n):
            store.update_status(dm_next=0)
            worker.step()

    def window(self, op, value):
        xlogin.call(op, value)
        for _ in range(600):
            st = xlogin.call("cookie_status" if op == "cookies" else "pin_status")
            if st["state"] != "running" and not control.login_wanted.is_set():
                return st
            time.sleep(0.05)
        self.fail("終わらない")

    def login(self):
        return self.window("cookies", cookies.parse("", "a" * 40, "b" * 64))

    def test_from_login_to_replies(self):
        store.put("dm_enabled", False)
        # 1 ログインが切れている：押さない・回数に数えない・わけが出る
        pid = self.add("はじめの投稿")
        self.steps(1)
        self.assertEqual((self.x.posts, health.get("x")["state"]), ([], "rest"))
        self.assertIn("ログイン", health.get("x")["why"])
        n = len(self.x.opened)
        self.steps(2)
        self.assertEqual(len(self.x.opened), n)                                        # 休みの間は、X を開かない
        # 2 ログインしたら、待っていた投稿が 1 回だけ出る
        self.assertEqual(self.login()["state"], "done")
        self.steps(3)
        with store.db() as d:                                                          # やり直しの待ち時間が残っていれば、進める
            d.execute("UPDATE runs SET next_at=0 WHERE state='waiting'")
        self.steps(2)
        self.assertEqual([t for _, t in self.x.posts], ["はじめの投稿"])
        self.assertEqual(self.q("SELECT state FROM posts WHERE id=?", pid)[0]["state"], "posted")
        self.assertEqual(self.q("SELECT tweet_id FROM runs")[0]["tweet_id"], self.x.posts[0][0])
        # 3 DM は暗証番号が要る：止まって待つ。投稿は続く
        store.put("dm_enabled", True)
        self.x.pin = True
        self.steps(1)
        self.assertEqual((health.get("dm")["state"], health.get("x")["state"]), ("stopped", "ok"))
        self.add("二つ目の投稿")
        self.steps(1)
        self.assertEqual(len(self.x.posts), 2)
        self.x.chats = {"c1": [["1", 0, "値段を教えてください"]]}
        self.assertEqual(self.window("pin", "1234")["state"], "done")
        # 4 はじめは見るだけ → 新しく来た文にだけ、1 回返す
        self.steps(1)
        self.assertEqual((len(self.x.chats["c1"]), len(self.q("SELECT * FROM dm_items"))), (1, 1))
        self.x.chats["c1"].append(["2", 0, "やっぱり値段を知りたいです"])
        self.steps(3)
        mine = [c for c in self.x.chats["c1"] if c[1]]
        self.assertEqual((len(mine), self.replies), (1, ["やっぱり値段を知りたいです"]))
        self.assertIn(dm.AUTO_NOTE, mine[0][2])
        text = "\n".join(self.events())
        for secret in ("値段を", "たろう", "taro1", "1234", "a" * 40):
            self.assertNotIn(secret, text)

    def test_blocked_chat_does_not_stop_posts(self):
        self.login()
        self.x.blocked = ("/i/chat",)
        self.steps(1)
        self.assertEqual((health.get("dm")["state"], health.get("x")["state"]), ("rest", "ok"))
        self.add("投稿")
        n = self.x.opened.count("/i/chat")
        self.steps(3)
        self.assertEqual((len(self.x.posts), self.x.opened.count("/i/chat")), (1, n))

    def test_lost_answer_is_looked_up_not_posted_again(self):
        self.login()
        store.put("dm_enabled", False)
        self.x.answer = "lost"
        self.add("返事が消えた投稿 #タグ", repeat=json.dumps({"type": "hours", "hours": 3, "anchor": time.time() - 5}))
        self.steps(1)
        for _ in range(4):
            with store.db() as d:
                d.execute("UPDATE runs SET next_at=0 WHERE next_at IS NOT NULL")
            self.steps(1)
        self.assertEqual(len(self.x.posts), 1)
        self.assertEqual([(r["state"], r["tweet_id"]) for r in self.q("SELECT state, tweet_id FROM runs")], [("posted", self.x.posts[0][0])])
        self.assertTrue(re.search("scheduled", self.q("SELECT state FROM posts WHERE repeat IS NOT NULL")[0]["state"]))

    def test_everything_blocked(self):
        self.login()
        self.x.blocked = ("/",)
        self.add("投稿")
        self.steps(1)
        n = len(self.x.opened)
        self.steps(4)
        self.assertEqual((self.x.posts, health.get("x")["state"], len(self.x.opened)), ([], "rest", n))
        self.x.blocked = ()
        with store.db() as d:
            d.execute("INSERT INTO commands(kind, who, at, state) VALUES('x_retry','owner',?,'waiting')", (time.time(),))
        self.steps(2)
        with store.db() as d:
            d.execute("UPDATE runs SET next_at=0 WHERE state='waiting'")
        self.steps(2)
        self.assertEqual((len(self.x.posts), health.get("x")["state"], self.q("SELECT state FROM commands")[0]["state"]), (1, "ok", "ok"))


if __name__ == "__main__":
    unittest.main()
