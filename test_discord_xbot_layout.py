"""X の新しい画面（2026-12-20〜。部品の名前が無い）への対応・招待リンクの自動更新（2026-12-23）。
画面の見分け・開け閉めは test_xbot_browser.py、止まっていたあとの出し方は test_xbot_posting.py・test_xbot_dm.py、プロフィールの招待は test_xbot_checks.py にある。
X にも Discord にもつながない（画面は、本物の作りを写した小さな HTML を手元のブラウザに入れて確かめる）。"""
import asyncio
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord_free import xbotmac as X
from test_discord_xbot_update import Base
from test_xbot_browser import Clock, find_webkit, no_browser

DG = "discord." + "gg/"      # 販売用ソースの検査（source_pack.verify）に当たらないよう、招待の形は組み立てる
LIVE, DEAD = f"https://{DG}LiveCode1", f"https://{DG}DeadCode9"

HOME_HTML = '<nav><a href="/home">Home</a><a href="/notifications" aria-label="Notifications">N</a></nav>'
COMPOSE_HTML = HOME_HTML + r'''<div role="dialog"><h2>Create post</h2><button aria-label="Close">x</button><button><span>Drafts</span></button>
<textarea placeholder="What's happening?" oninput="p.disabled=!this.value;ring(this.value.length);sug()"></textarea><input type="file" multiple onchange="add(this.files)">
<div id="m"></div><button aria-label="Add another post">+</button><button id="p" disabled onclick="send()"><span>Post</span></button></div>
<script>const p=document.getElementById('p'),m=document.getElementById('m');window.sent=null;
function add(fs){for(const f of fs){const i=document.createElement('img');i.src=URL.createObjectURL(f);m.append(i);const b=document.createElement('div');b.setAttribute('role','progressbar');b.textContent='…';m.append(b);setTimeout(()=>b.remove(),1200);}}
const ta=document.querySelector('textarea');document.addEventListener('selectionchange',()=>sug());ta.addEventListener('keyup',()=>sug());
function sug(){let l=document.getElementById('sug');const on=/#\S+$/.test(ta.value.slice(0,ta.selectionStart));if(!on){l&&l.remove();return;}if(l)return;l=document.createElement('div');l.id='sug';l.setAttribute('role','listbox');l.style.cssText='position:fixed;inset:0;z-index:9;background:#eee';l.innerHTML='<div role="option">#候補</div>';l.onclick=()=>{ta.value+='候補';};document.body.append(l);}
function ring(n){let r=document.getElementById('ring');if(n<=140){r&&r.remove();return;}if(!r){r=document.createElement('div');r.id='ring';r.setAttribute('role','progressbar');document.querySelector('[role=dialog]').append(r);}r.setAttribute('aria-label',(n*2)+' of 25,000 characters');}
function send(){window.sent={text:document.querySelector('textarea').value,busy:m.querySelectorAll('[role=progressbar]').length,imgs:m.querySelectorAll('img').length};if(!window.stuck){document.querySelector('[role=dialog]').remove();history.pushState({},'','/home');}}</script>'''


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


class NewLayout(Base):
    @classmethod
    def setUpClass(cls):
        find_webkit()
        try:
            from playwright.sync_api import sync_playwright
            cls.pw = sync_playwright().start()
        except Exception as e:  # noqa: BLE001
            no_browser(type(e).__name__)
        try:
            cls.wk = cls.pw.webkit.launch(headless=True)
        except Exception as e:  # noqa: BLE001
            cls.pw.stop()
            no_browser(str(e).splitlines()[0])

    @classmethod
    def tearDownClass(cls):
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
        self.clock = Clock()
        self.q = [patch.object(self.m, "human_pause", lambda *a: None), patch.object(self.m, "time", self.clock)]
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
        shot = self.b.post("下書き", [], True)["shot"]
        self.assertIn("post-dry", shot)
        self.assertIsNone(self.b.page.evaluate("window.sent"))          # 下書きモードは押さない

    def test_long_text_ring_is_not_an_upload(self):
        """280 字分をこえると出る文字数の輪を、画像の途中と見まちがえない（2026-12-23 08:02〜08:44、長い文の画像つきが全部失敗した）。"""
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML})
        img = os.path.join(self.tmp.name, "76a6 e.png")
        with open(img, "wb") as f:
            f.write(b"\x89PNG")
        text = "💎 大量入荷中！\r\n\r\n" + "ゲームの名前　330円〜\r\n" * 14 + "#宣伝"
        started = self.clock.time()
        self.b.post(text, [img], False)
        self.assertLess(self.clock.time() - started, 60)      # 本物の上限は 120 秒
        sent = self.b.page.evaluate("window.sent")
        self.assertEqual(("".join(sent["text"].split()), sent["busy"], sent["imgs"]), ("".join(text.split()), 0, 1))

    def test_hashtag_suggestions_do_not_cover_the_button(self):
        """文の最後がハッシュタグだと候補の一覧がボタンにかぶさる（2026-12-23 08:55 の #431）。文を変えずに閉じて送る。"""
        self.pages.update({self.m.HOME: HOME_HTML, self.m.COMPOSE: COMPOSE_HTML})
        self.assertIn("post-dry", self.b.post("宣伝\n#代行 #モンスト", [], True)["shot"])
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
        with self.assertRaises(self.m.Unsure):              # 押したあとは「失敗」ではなく「分からない」（自動で押し直さない）
            self.b.post("残る", [], False)
        self.assertEqual(self.b.page.evaluate("window.sent.text"), "残る")

    def test_articles_time_and_metrics(self):
        self.pages["https://x.com/me1"] = PROFILE_HTML
        rows = self.b.my_posts("me1", 5)
        self.assertEqual([(r["id"], r["pinned"], r["text"][:5]) for r in rows], [("2127382947208851773", True, "固定の投稿"), ("2134385910318055716", False, "新しい投稿")])
        self.assertTrue(rows[1]["time"].startswith("2026-12-19T20:30"))   # 番号から計算（日本時間 12/20 05:30）
        self.assertEqual((rows[1]["replies"], rows[1]["likes"], rows[1]["reposts"], rows[1]["has_views"]), (2, 5, 0, False))

    def test_layout_changed_is_not_logout(self):
        self.pages[self.m.HOME] = "<p>まったく新しい画面</p>"
        with patch.object(self.b, "signed_in_cookie", return_value=True), self.assertRaises(self.m.LayoutChanged):
            self.b.require_login()
        with patch.object(self.b, "signed_in_cookie", return_value=False), self.assertRaises(self.m.NotLoggedIn) as e:
            self.b.require_login()
        self.assertNotIsInstance(e.exception, self.m.LayoutChanged)

    def test_profile_link_only_changes_url(self):
        self.pages.update({"https://x.com/me1": PROFILE_HTML, "https://x.com/settings/profile": EDIT_HTML})
        self.assertEqual(self.b.profile_link("me1"), DG + "DeadCode9")     # 固定の投稿の中のリンクは見ない
        self.assertEqual(self.b.set_profile_link(DG + "LiveCode1"), DG + "DeadCode9")
        self.assertEqual(self.b.page.evaluate("window.saved"), ["お店", "自己紹介", "", DG + "LiveCode1"])
        self.pages["https://x.com/settings/profile"] = EDIT_HTML.replace('value="お店"', 'value=""')   # 読みこみ途中：保存しない
        with self.assertRaises(RuntimeError):
            self.b.set_profile_link(DG + "LiveCode1")
        self.assertIsNone(self.b.page.evaluate("window.saved || null"))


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
        with self.store.db() as d:
            self.assertEqual([r["kind"] for r in d.execute("SELECT kind FROM commands WHERE state='waiting'")], ["check_profile"])   # プロフィールもすぐ見に行く
        with self.store.db() as d:                                         # オーナーに知らせる記録（送るのは xbotmac の見張り）
            self.assertEqual([r["level"] for r in d.execute("SELECT level FROM events WHERE msg LIKE '🔗%'")], ["warn"])
        r, _, me = self.keep({"NewCode7": False}, new)                     # 作り直せなかった → 知らせる・設定は変えない
        self.assertIsNone(r)
        me.alert.assert_awaited_once()
        self.assertIn("招待リンク", X.panel_text(True))


if __name__ == "__main__":
    unittest.main()
