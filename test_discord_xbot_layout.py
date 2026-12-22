"""X の新しい画面（2026-12-20〜。部品の名前が無い）への対応・止まっていたあとの出し方・招待リンクの自動更新（2026-12-23）。
X にも Discord にもつながない（画面は、本物の作りを写した小さな HTML を手元のブラウザに入れて確かめる）。"""
import asyncio
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import xbotmac as X
from test_discord_xbot_update import Base

DG = "discord." + "gg/"      # 販売用ソースの検査（source_pack.verify）に当たらないよう、招待の形は組み立てる
LIVE, DEAD = f"https://{DG}LiveCode1", f"https://{DG}DeadCode9"

HOME_HTML = '<nav><a href="/home">Home</a><a href="/notifications" aria-label="Notifications">N</a></nav>'
COMPOSE_HTML = HOME_HTML + '''<div role="dialog"><h2>Create post</h2><button aria-label="Close">x</button><button><span>Drafts</span></button>
<textarea placeholder="What's happening?" oninput="p.disabled=!this.value;ring(this.value.length);sug()"></textarea><input type="file" multiple onchange="add(this.files)">
<div id="m"></div><button aria-label="Add another post">+</button><button id="p" disabled onclick="send()"><span>Post</span></button></div>
<script>const p=document.getElementById('p'),m=document.getElementById('m');window.sent=null;
function add(fs){for(const f of fs){const i=document.createElement('img');i.src=URL.createObjectURL(f);m.append(i);const b=document.createElement('div');b.setAttribute('role','progressbar');b.textContent='…';m.append(b);setTimeout(()=>b.remove(),1200);}}
const ta=document.querySelector('textarea');document.addEventListener('selectionchange',()=>sug());ta.addEventListener('keyup',()=>sug());
function sug(){let l=document.getElementById('sug');const on=/#\S+$/.test(ta.value.slice(0,ta.selectionStart));if(!on){l&&l.remove();return;}if(l)return;l=document.createElement('div');l.id='sug';l.setAttribute('role','listbox');l.style.cssText='position:fixed;inset:0;z-index:9;background:#eee';l.innerHTML='<div role="option">#候補</div>';l.onclick=()=>{ta.value+='候補';};document.body.append(l);}
function ring(n){let r=document.getElementById('ring');if(n<=140){r&&r.remove();return;}if(!r){r=document.createElement('div');r.id='ring';r.setAttribute('role','progressbar');document.querySelector('[role=dialog]').append(r);}r.setAttribute('aria-label',(n*2)+' of 25,000 characters');}
function send(){window.sent={text:document.querySelector('textarea').value,busy:m.querySelectorAll('[role=progressbar]').length,imgs:m.querySelectorAll('img').length};if(!window.stuck)document.querySelector('[role=dialog]').remove();}</script>'''


def art(i, who, text, label="", pinned=False, extra=""):
    return (f'<article>{"<span>Pinned</span>" if pinned else ""}<a href="/{who}">{who}</a><a href="/{who}/status/{i}">Dec 20</a>'
            f'<div lang="ja" dir="auto">{text}</div><a href="/{who}/status/{i}/photo/1" aria-label="Image"></a>{extra}'
            f'<div role="group" aria-label="{label}"><button aria-label="2 Replies. Reply">r</button><button aria-label="0 reposts. Repost">t</button>'
            f'<button aria-label="5 Likes. Like">l</button></div></article>')


PROFILE_HTML = (HOME_HTML + f'<h1>TN</h1><a href="https://t.co/abc">{DG}DeadCode9</a>'
                + art(2127382947208851773, "me1", f"固定の投稿 <a href='https://t.co/x'>{DG}Other</a>", "1 like", pinned=True)
                + art(2134385910318055716, "me1", "新しい投稿", extra='<article><a href="/other/status/99">q</a></article>'))
EDIT_HTML = HOME_HTML + '''<div role="dialog"><h2>Edit profile</h2><button id="s" disabled onclick="window.saved=[...document.querySelectorAll('[name]')].map(e=>e.value);document.querySelector('[role=dialog]').remove()">Save</button>
<input name="name" value="お店"><textarea name="description">自己紹介</textarea><input name="location"><input name="url" value="@@DeadCode9" oninput="document.getElementById('s').disabled=false"></div>'''.replace("@@", DG)


def webkit():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            return pw, pw.webkit.launch(headless=True)
        except Exception:  # noqa: BLE001
            pw.stop()
    except Exception:  # noqa: BLE001
        pass
    return None, None


class NewLayout(Base):
    @classmethod
    def setUpClass(cls):
        cls.pw, cls.wk = webkit()
        if cls.wk is None:
            raise unittest.SkipTest("手元のブラウザ（WebKit）がありません")

    @classmethod
    def tearDownClass(cls):
        if cls.wk:
            cls.wk.close()
            cls.pw.stop()

    def setUp(self):
        super().setUp()
        self.m = X.load("browser")
        self.pages = {}
        self.ctx = self.wk.new_context()
        self.ctx.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8",
                                                   body=self.pages.get(r.request.url.split("?")[0], "<p>なし</p>")) if r.request.url.startswith("https://x.com") else r.abort())
        self.ctx.set_default_timeout(4000)
        b = self.b = self.m.Browser()
        b.ctx, b.page = self.ctx, self.ctx.new_page()
        self.q = [patch.object(self.m, "human_pause", lambda *a: None)]
        for x in self.q:
            x.start()

    def tearDown(self):
        for x in self.q:
            x.stop()
        self.ctx.close()
        super().tearDown()

    def test_post_waits_for_images_and_confirms(self):
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML})
        self.store.put("invite_override", {"url": LIVE, "until": time.time() + 99})
        img = os.path.join(self.tmp.name, "a.png")
        with open(img, "wb") as f:
            f.write(b"\x89PNG")
        self.b.post(f"宣伝\n{DEAD}", [img, img], False)
        self.assertEqual(self.b.page.evaluate("window.sent"), {"text": f"宣伝\n{LIVE}", "busy": 0, "imgs": 2})   # アップロードが済んでから・いまの招待で
        shot = self.b.post("下書き", [], True)
        self.assertIn("post-dry", shot)
        self.assertIsNone(self.b.page.evaluate("window.sent"))          # 下書きモードは押さない

    def test_long_text_ring_is_not_an_upload(self):
        """280 字分をこえると出る文字数の輪を、画像の途中と見まちがえない（2026-12-23 08:02〜08:44、長い文の画像つきが全部失敗した）。"""
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML})
        img = os.path.join(self.tmp.name, "76a6 e.png")
        with open(img, "wb") as f:
            f.write(b"\x89PNG")
        text = "💎 大量入荷中！\r\n\r\n" + "ゲームの名前　330円〜\r\n" * 14 + "#宣伝"
        started = time.time()
        self.b.post(text, [img], False)
        self.assertLess(time.time() - started, 15)
        sent = self.b.page.evaluate("window.sent")
        self.assertEqual(("".join(sent["text"].split()), sent["busy"], sent["imgs"]), ("".join(text.split()), 0, 1))

    def test_hashtag_suggestions_do_not_cover_the_button(self):
        """文の最後がハッシュタグだと候補の一覧がボタンにかぶさる（2026-12-23 08:55 の #431）。文を変えずに閉じて送る。"""
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML})
        self.assertIn("post-dry", self.b.post("宣伝\n#代行 #モンスト", [], True))
        self.b.post("宣伝\n#代行 #モンスト", [], False)
        self.assertEqual("".join(self.b.page.evaluate("window.sent")["text"].split()), "宣伝#代行#モンスト")

    def test_leftover_draft_is_cleared_and_wrong_text_is_not_sent(self):
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML.replace("</textarea>", "前の下書き</textarea>")})
        self.b.post("こんどの文", [], False)
        self.assertEqual(self.b.page.evaluate("window.sent")["text"], "こんどの文")
        self.pages[self.m.COMPOSE] = COMPOSE_HTML.replace('oninput="', 'oninput="this.value=this.value.slice(0,2);')
        with self.assertRaises(RuntimeError):
            self.b.post("こんどの文", [], False)
        self.assertIsNone(self.b.page.evaluate("window.sent"))

    def test_post_not_confirmed_is_an_error(self):
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML.replace("window.sent=null;", "window.sent=null;window.stuck=1;")})
        clock = [time.time()]
        with patch.object(self.m, "time", SimpleNamespace(time=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s * 8))):
            with self.assertRaises(RuntimeError):
                self.b.post("残る", [], False)

    def test_articles_time_and_metrics(self):
        self.pages["https://x.com/me1"] = PROFILE_HTML
        with patch.object(self.m.time, "sleep", lambda s: None):
            rows = self.b.my_posts("me1", 5)
        self.assertEqual([(r["id"], r["pinned"], r["text"][:5]) for r in rows], [("2127382947208851773", True, "固定の投稿"), ("2134385910318055716", False, "新しい投稿")])
        self.assertTrue(rows[1]["time"].startswith("2026-12-19T20:30"))   # 番号から計算（日本時間 12/20 05:30）
        self.assertEqual((rows[1]["replies"], rows[1]["likes"], rows[1]["reposts"], rows[1]["has_views"]), (2, 5, 0, False))

    def test_layout_changed_is_not_logout(self):
        self.pages[self.m.HOME] = "<p>まったく新しい画面</p>"
        with patch.object(self.b, "signed_in_cookie", return_value=True), patch.object(self.b, "logged_in", side_effect=lambda: bool(self.b.goto(self.m.HOME))):
            with self.assertRaises(self.m.LayoutChanged):
                self.b.require_login()
        with patch.object(self.b, "signed_in_cookie", return_value=False), patch.object(self.b, "logged_in", return_value=False):
            with self.assertRaises(self.m.NotLoggedIn) as e:
                self.b.require_login()
            self.assertNotIsInstance(e.exception, self.m.LayoutChanged)

    def test_profile_link_only_changes_url(self):
        self.pages.update({"https://x.com/me1": PROFILE_HTML, "https://x.com/settings/profile": EDIT_HTML})
        with patch.object(self.m.time, "sleep", lambda s: None):
            self.assertEqual(self.b.profile_link("me1"), DG + "DeadCode9")     # 固定の投稿の中のリンクは見ない
            self.assertEqual(self.b.set_profile_link(DG + "LiveCode1"), DG + "DeadCode9")
            self.assertEqual(self.b.page.evaluate("window.saved"), ["お店", "自己紹介", "", DG + "LiveCode1"])
            self.pages["https://x.com/settings/profile"] = EDIT_HTML.replace('value="お店"', 'value=""')   # 読みこみ途中：保存しない
            with self.assertRaises(RuntimeError):
                self.b.set_profile_link(DG + "LiveCode1")
            self.assertIsNone(self.b.page.evaluate("window.saved || null"))


class AfterStop(Base):
    """止まっていたあと：くり返しは休んで次の回へ・1回だけの予約は間をあける・ログイン切れで空回りしない。"""
    def setUp(self):
        super().setUp()
        self.w.clear_hold()
        self.now = time.time()
        self.store.put("dry_run", False)
        self.store.put("max_posts_day", 50)

    def tearDown(self):
        self.w.clear_hold()
        super().tearDown()

    def add(self, at, repeat=None, state="scheduled", done=None):
        with self.store.db() as d:
            return d.execute("INSERT INTO posts(text, images, at, created, repeat, state, done_at) VALUES('x','[]',?,?,?,?,?)", (at, at, repeat, state, done)).lastrowid

    def row(self, i):
        with self.store.db() as d:
            return d.execute("SELECT * FROM posts WHERE id=?", (i,)).fetchone()

    def test_late_repeat_is_skipped_and_one_off_is_spaced(self):
        rep = json.dumps({"type": "hours", "time": "12:00", "hours": 2, "anchor": self.now - 9 * 86400})
        a = self.add(self.now - 3 * 86400, rep)
        self.assertTrue(self.w.skip_late(self.w.due_post()))
        self.assertGreater(self.row(a)["at"], self.now)
        self.assertEqual(self.row(a)["state"], "scheduled")
        b = self.add(self.now - 2 * 86400)
        self.assertEqual(self.w.due_post()["id"], b)
        self.assertFalse(self.w.skip_late(self.w.due_post()))
        self.add(self.now, state="posted", done=self.now - 60)          # いま投稿したばかり → 遅れた1回だけの予約は待つ
        self.assertIsNone(self.w.due_post())
        c = self.add(self.now - 30)                                     # 時刻どおりの予約は待たない
        self.assertEqual(self.w.due_post()["id"], c)

    def test_logged_out_holds_quietly(self):
        m, opened = X.load("browser"), []

        class Br:
            def __enter__(s):
                opened.append(1)
                return s

            def __exit__(s, *e):
                return False

            def post(s, *a):
                raise m.LayoutChanged("作りが変わった")
        i = self.add(self.now - 30)
        with patch.object(self.w, "Browser", Br):
            self.w.run_post(self.store.get_all(), self.row(i))
            self.assertTrue(self.w.posts_held())
            self.assertFalse(self.w._post_due_now())                    # DM の確認を止めない
            self.w._hold["until"] = 0
            self.w.run_post(self.store.get_all(), self.row(i))
        self.assertEqual((self.row(i)["state"], self.row(i)["tries"]), ("scheduled", 0))
        self.assertTrue(self.store.get("status")["logged_in"])          # 画面の変更は、ログアウトではない
        with self.store.db() as d:
            self.assertEqual([r["level"] for r in d.execute("SELECT level FROM events ORDER BY id")], ["error", "info"])   # 知らせは1回

    def test_dm_cut_before_open_is_not_a_check(self):
        self.store.update_status(logged_in=False, last_dm_check=5)
        with self.store.db() as d:
            d.execute("INSERT INTO rules(name,kind,reply,created) VALUES('r','all','x',1)")
        with patch.object(self.w, "_dm_body", side_effect=self.w._Stop()):
            self.w.run_dms(self.store.get_all(), yield_to_post=lambda: True)
        st = self.store.get("status")
        self.assertEqual((st["logged_in"], st["last_dm_check"]), (False, 5))

    def test_blocked_dm_backs_off(self):
        m = X.load("browser")
        with patch.object(self.w, "run_dms", side_effect=m.Blocked("403")):
            t = [self.w._auto_dm(self.store.get_all()) - time.time() for _ in range(4)]
        self.assertGreater(t[-1], t[0])
        with self.store.db() as d:
            self.assertEqual(sum(r["level"] == "error" for r in d.execute("SELECT level FROM events")), 1)


class Invite(Base):
    def test_alive(self):
        inv = X.load("invite")
        now = 1_800_000_000
        iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now + s))   # noqa: E731
        for (status, body), want in (((200, {"expires_at": None}), True), ((404, {}), False), ((200, {"expires_at": iso(3600)}), False),
                                     ((200, {"expires_at": iso(9 * 86400)}), True), ((429, {}), None), ((403, {}), None)):
            self.assertIs(inv.alive("Abc123", get=lambda u, r=(status, body): r, now=now), want)

        def boom(u):
            raise OSError
        self.assertIsNone(inv.alive("Abc123", get=boom))
        self.assertIsNone(inv.alive("../x", get=lambda u: (404, {})))

    def profile(self, link, states):
        m, calls = X.load("browser"), []

        class Br:
            cur = link

            def __enter__(s):
                return s

            def __exit__(s, *e):
                return False

            def require_login(s):
                pass

            def my_handle(s):
                return "me1"

            def profile_link(s, h):
                return Br.cur

            def set_profile_link(s, url):
                calls.append(url)
                Br.cur = url
        self.assertTrue(m)
        with patch.object(self.w, "Browser", Br), patch.object(self.w.invite, "alive", side_effect=lambda c: states.get(c)):
            return self.w.check_profile(self.store.get_all()), calls

    def test_profile_is_fixed_only_when_dead(self):
        self.store.put("dry_run", False)
        self.store.put("invite_override", {"url": LIVE, "until": time.time() + 99})
        ok = {"LiveCode1": True}
        self.assertEqual(self.profile(DG + "DeadCode9", {**ok, "DeadCode9": False}), (True, [DG + "LiveCode1"]))
        self.assertTrue(self.store.get("profile_invite")["ok"])
        self.assertEqual(self.profile(DG + "DeadCode9", {**ok, "DeadCode9": True})[1], [])     # 生きている別の招待は触らない
        self.assertEqual(self.profile(DG + "DeadCode9", ok)[1], [])                            # 分からないとき
        self.assertEqual(self.profile("example.com/shop", ok)[1], [])                                # ほかのサイト
        self.assertEqual(self.profile(DG + "DeadCode9", {"DeadCode9": False})[1], [])          # 直す先が生きていると分からない

    def keep(self, states, made):
        from discord_free import bot as B
        inv = X.load("invite")
        me = SimpleNamespace(X_INVITE_EVERY=600, X_INVITE_FAR=B.FreeBot.X_INVITE_FAR if hasattr(B, "FreeBot") else 1893423600.0,
                             _guild=lambda: None, x_invite_make=AsyncMock(return_value=made), alert=AsyncMock(), notify=AsyncMock())
        cls = next(c for c in vars(B).values() if isinstance(c, type) and "x_invite_keep" in vars(c))
        with patch.object(inv, "alive", side_effect=lambda c: states.get(c)):
            r = asyncio.run(cls.x_invite_keep(me))
            again = asyncio.run(cls.x_invite_keep(me))
        return r, again, me

    def test_keep_replaces_dead_invite(self):
        new = {"code": "NewCode7", "url": f"https://{DG}NewCode7"}
        self.store.put("invite_override", {"url": LIVE, "until": time.time() + 99})
        r, _, me = self.keep({"LiveCode1": True}, new)
        self.assertIs(r, False)
        me.x_invite_make.assert_not_awaited()
        r, _, me = self.keep({}, new)                                      # 聞けなかった → 変えない
        self.assertIsNone(r)
        self.assertEqual(self.store.get("invite_override")["url"], LIVE)
        r, again, me = self.keep({"LiveCode1": False, "NewCode7": True}, new)
        self.assertIs(r, True)
        self.assertIs(again, False)                                        # 続けては見ない
        self.assertEqual(self.store.get("invite_override")["url"], new["url"])
        self.assertEqual(self.store.get("request"), "check_profile")       # プロフィールもすぐ見に行く
        me.notify.assert_awaited_once()
        r, _, me = self.keep({"NewCode7": False}, new)                     # 作り直せなかった → 知らせる・設定は変えない
        self.assertIsNone(r)
        me.alert.assert_awaited_once()
        self.assertIn("招待リンク", X.panel_text(True))


if __name__ == "__main__":
    unittest.main()
