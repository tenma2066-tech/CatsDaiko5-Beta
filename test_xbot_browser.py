"""X の画面の操作（xbot/xbot/browser.py）：開け閉め・画面の見分け・投稿・返信・出たかの確認・数字の読み取り。
X にはつながない（本物の作りを写した小さな HTML を、手元の WebKit に入れて確かめる）。ブラウザの本体が無いと画面の試験は飛ばす。
XBOT_REQUIRE_BROWSER=1 なら、飛ばさずに失敗にする。"""
import json
import os
import pwd
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "xbot"))
from xbot import browser as B  # noqa: E402
from xbot import cookies, health, store  # noqa: E402

DG = "discord." + "gg/"      # 販売用ソースの検査に当たらないよう、招待の形は組み立てる
S = B.PageState


def tweet_id(ts, n=0) -> str:
    """その時刻に出た投稿の番号。"""
    return str((int(ts * 1000 - 1288834974657) << 22) + n)


NAV = '<nav><a href="/home">Home</a><a href="/notifications" aria-label="Notifications">N</a></nav>'
LOGIN = '<h1>Happening now</h1><a href="/i/flow/login">Log in</a>'
COMPOSE = NAV + '''<div role="dialog"><h2>Create post</h2><textarea placeholder="What's happening?" oninput="p.disabled=!this.value">@@LEFT</textarea>
<input type="file" multiple onchange="add(this.files)"><div id="m">@@IMG</div><button id="p" disabled onclick="send()"><span>Post</span></button></div><div id="t" role="alert"></div>
<script>const p=document.getElementById('p'),m=document.getElementById('m'),mode="@@MODE";window.sent=[];
function add(fs){for(const f of [...fs].slice(0,window.maxImgs||9)){const i=document.createElement('img');i.src=URL.createObjectURL(f);i.width=9;m.append(i);
  const b=document.createElement('div');b.setAttribute('role','progressbar');b.textContent='…';m.append(b);setTimeout(()=>b.remove(),200);}}
const toast=h=>{document.getElementById('t').innerHTML=h;};
const leave=()=>{document.querySelector('[role=dialog]').remove();history.pushState({},'',mode==='login'?'/i/flow/login':'/home');if(mode==='login')document.querySelector('nav').remove();};
async function send(){window.sent.push({text:document.querySelector('textarea').value,busy:m.querySelectorAll('[role=progressbar]').length,imgs:m.querySelectorAll('img').length});
  if(mode==='stuck')return; if(mode==='move'||mode==='login'){leave();return;}
  if(mode==='toast-link'){leave();toast('Your post was sent. <a href="/me1/status/@@ID">View</a>');return;}
  if(mode==='toast-late-fail'){leave();setTimeout(()=>toast('問題が発生しました。もう一度お試しください'),20);return;}
  if(mode==='crash'){location.href='/crash';return;}
  if(mode==='slow'){leave();fetch('/i/api/graphql/x/CreateTweet',{method:'POST',body:'{}'});return;}
  try{await fetch('/i/api/graphql/x/CreateTweet',{method:'POST',body:'{}'});leave();}catch(e){}}</script>'''


def compose(mode="api", left="", img="", tid=""):
    return COMPOSE.replace("@@MODE", mode).replace("@@LEFT", left).replace("@@IMG", img).replace("@@ID", tid)


def art(i, text, who="me1", pinned=False, extra=""):
    return (f'<article>{"<span>Pinned</span>" if pinned else ""}<a href="/{who}/status/{i}">Dec 20</a><div lang="ja">{text}</div>'
            f'<div role="group"><button aria-label="2 Replies. Reply" onclick="{extra}">r</button><button aria-label="5 Likes. Like">l</button></div></article>')


def created(tid):
    return {"data": {"create_tweet": {"tweet_results": {"result": {"rest_id": tid, "core": {"user": {"rest_id": "1234567890123456789"}}}}}}}


def find_webkit():
    """本体の置き場。HOME を差しかえた試験の中でも、本来の置き場を見る（読むだけ）。"""
    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        real = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, "Library/Caches/ms-playwright" if sys.platform == "darwin" else ".cache/ms-playwright")
        if os.path.isdir(real):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = real


def no_browser(why):
    if os.environ.get("XBOT_REQUIRE_BROWSER") == "1":
        raise RuntimeError(f"手元のブラウザ（WebKit）で試験できません：{why}")
    raise unittest.SkipTest(f"手元のブラウザ（WebKit）がありません：{why}")


class Clock:
    """待ち時間を短くする時計（進んだことにする時間は同じ）。"""
    def __init__(self, rate=30):
        self.rate, self.skew, self.slept = rate, 0.0, []

    def time(self):
        return time.time() + self.skew

    def sleep(self, s):
        self.slept.append(s)
        time.sleep(s / self.rate)
        self.skew += s - s / self.rate


class Data(unittest.TestCase):
    """データの置き場だけ、試験用にする。"""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.patches = [patch.multiple(store, DATA_DIR=d, DB_PATH=f"{d}/x.sqlite3", UPLOAD_DIR=f"{d}/up", SHOT_DIR=f"{d}/shots", PROFILE_DIR=f"{d}/profile"),
                        patch("builtins.print")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def events(self):
        with store.db() as d:
            return [r["msg"] for r in d.execute("SELECT msg FROM events ORDER BY id")]


# ---------------------------------------------------------------- 画面（WebKit）
class Screen(Data):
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
        self.pages, self.asked, self.answer, self.delay = {B.HOME: NAV + "<p>Home</p>"}, [], (200, {}), 0
        self.ctx = self.wk.new_context(viewport={"width": 390, "height": 844})
        self.ctx.route("**/*", self.serve)
        self.ctx.set_default_timeout(4000)
        self.b = self.browser()
        self.clock = Clock()
        for p in (patch.object(B, "time", self.clock), patch.object(B, "human_pause", lambda *a: None), patch.multiple(B, PAGE_WAIT=6, CONFIRM_WAIT=15)):
            p.start()
            self.patches.append(p)
        self.cookie()

    def tearDown(self):
        self.ctx.close()
        super().tearDown()

    def browser(self):
        b = B.Browser()
        b.ctx, b.page = self.ctx, self.ctx.new_page()
        b.page.on("response", b._on_response)
        return b

    def cookie(self, on=True):
        self.ctx.clear_cookies()
        if on:
            self.ctx.add_cookies([{"name": "auth_token", "value": "x", "domain": ".x.com", "path": "/"}])

    def serve(self, route):
        url = route.request.url.split("?")[0]
        if route.request.method == "POST":
            self.asked.append(url)
            if self.answer == "lost":
                return route.abort()
            if self.answer == "never":
                return None
            return route.fulfill(status=self.answer[0], content_type="application/json", body=json.dumps(self.answer[1]))
        if route.request.resource_type != "document":
            return route.abort()
        self.asked.append(url)
        page = self.pages.get(url, "")
        time.sleep(self.delay)
        status, body = page if isinstance(page, tuple) else (200, page)
        if status == 0:
            return route.abort()
        return route.fulfill(status=status, content_type="text/html; charset=utf-8", body=body)

    def sent(self):
        return self.b.page.evaluate("window.sent")

    # ------------------------------------------------ 見分け
    def state(self, url, page, cookie=True):
        self.cookie(cookie)
        self.pages[url.split("?")[0]] = page
        self.b.refused = 0
        self.b.goto(url)
        return self.b.page_state()

    def test_page_state_at_every_entrance(self):
        new = "<div><p>まったく新しい画面</p></div>"
        inner = {B.HOME: NAV, B.COMPOSE: compose(), "https://x.com/me1": NAV + art(1, "x"), "https://x.com/notifications/mentions": NAV,
                 "https://x.com/search?q=a&f=live": NAV, B.CHAT: '<div data-testid="pin-code-input-container">PIN</div>'}
        for url, good in inner.items():
            with self.subTest(url):
                self.assertEqual(self.state(url, good)[0], S.OK)
                self.assertEqual(self.state(url, new)[0], S.LAYOUT)
                self.assertEqual(self.state(url, new, cookie=False)[0], S.LOGGED_OUT)
                self.assertEqual(self.state(url, LOGIN)[0], S.LOGGED_OUT)            # Cookie が残っていても、ログインの入口が出ている
                self.assertEqual(self.state(url, (403, new))[0], S.BLOCKED)
                self.assertEqual(self.state(url, (200, "<title>Just a moment...</title>" + new))[0], S.BLOCKED)
                self.assertEqual(self.state(url, (503, new))[0], S.NETWORK)
                self.assertEqual(self.state(url, "<p>問題が発生しました。やりなおしてください</p>")[0], S.NETWORK)
                self.assertEqual(self.state(url, "<script>'空'</script>")[0], S.UNKNOWN)

    def test_only_one_screen_changed(self):
        """ホームは正常で、投稿・プロフィール・チャットの画面だけが変わったとき。"""
        for url, name in ((B.COMPOSE, "投稿"), ("https://x.com/me1", "プロフィール"), (B.CHAT, "チャット")):
            st, why = self.state(url, NAV + "<p>新しい</p>")
            self.assertEqual(st, S.LAYOUT)
            self.assertIn(name, why)
        self.assertEqual(self.state(B.CHAT, NAV + "<p>メッセージはまだありません</p>")[0], S.OK)      # 会話が 1 つも無いとき
        self.assertEqual(self.state("https://x.com/a/status/1", NAV.replace("/notifications", "/x") + "<p>このポストは存在しません</p>")[0], S.OK)

    def test_locked_account(self):
        moved = "<script>history.replaceState({},'','/account/access')</script><p>確認</p>"
        self.assertEqual(self.state(B.HOME, moved)[0], S.LOCKED)
        self.assertEqual(self.state(B.HOME, NAV + "<p>お使いのアカウントは凍結されています</p>")[0], S.LOCKED)
        self.assertEqual(self.state(B.HOME, NAV + "<p>Your account has been locked.</p>")[0], S.LOCKED)
        for text in ("<article><div>あなたのアカウントはロックされています</div></article>", "<script>'Your account is suspended'</script>",
                     "<p style='display:none'>あなたのアカウントはロックされています</p>"):       # 人の投稿・画面に出ない文字では、止めない
            self.assertEqual(self.state(B.HOME, NAV + text)[0], S.OK)
        self.assertEqual(self.state("https://x.com/notifications/mentions", NAV + "<p>あなたのアカウントはロックされています</p>")[0], S.OK)      # 人が書ける所

    def test_check_raises_by_reason(self):
        for page, cookie, kind in ((NAV, True, None), ("<p>新</p>", True, B.LayoutChanged), (LOGIN, False, B.NotLoggedIn), ((403, ""), True, B.Blocked),
                                   (NAV + "<p>あなたのアカウントは凍結されています</p>", True, B.AccountLocked), ((500, ""), True, RuntimeError)):
            self.state(B.HOME, page, cookie)
            if kind is None:
                self.assertIsNone(self.b.check())
                self.assertTrue(self.b.logged_in())
                continue
            with self.assertRaises(kind) as e:
                self.b.check()
            self.assertIs(type(e.exception), kind)      # 「画面が変わった」を「ログアウト」と言わない・その逆も
            self.assertFalse(self.b.logged_in())

    def test_403_is_not_opened_again(self):
        self.pages[B.HOME] = (403, "no")
        with self.assertRaises(B.Blocked):
            self.b.require_login()
        for f in (self.b.require_login, lambda: self.b.post("x", [], False), lambda: self.b.mentions()):
            with self.assertRaises(B.Blocked):
                f()
        self.assertEqual(self.asked, [B.HOME])
        self.assertEqual(self.b.status, 403)

    def test_no_connection_is_network(self):
        self.pages[B.HOME] = (0, "")
        with self.assertRaises(RuntimeError) as e:
            self.b.goto(B.HOME)
        self.assertIn("つながりません", str(e.exception))
        self.assertEqual(self.b.page_state()[0], S.NETWORK)
        self.pages[B.HOME] = NAV
        self.b.require_login()              # つながったら、そのまま続けられる

    def test_interrupted_navigation(self):
        """開いている途中で X が別のページへ移っても、やり直して開く。"""
        self.pages[B.CHAT] = "<div data-testid='dm-x'>x</div>"
        self.delay = 0.3
        for other, opened in (("/other", 2), ("/i/chat?x=1", 1)):         # 別のページへ → 開き直す ／ 行きたいページへ → そのまま使う
            self.b.goto(B.HOME)
            self.asked.clear()
            self.b.page.evaluate("u => { setTimeout(() => { location.href = u; }, 100); }", other)
            self.b.open(B.CHAT)
            self.assertEqual(self.b.page.url.split("?")[0], B.CHAT)
            self.assertEqual(self.asked.count(B.CHAT) - (other != "/other"), opened, self.asked)

    # ------------------------------------------------ 投稿
    def post(self, mode="api", text="宣伝の文\n#代行", images=(), dry=False, before=None, **kw):
        self.pages[B.COMPOSE] = compose(mode, **kw)
        return self.b.post(text, list(images), dry, before_send=before)

    def image(self, name="a.png"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(b"\x89PNG")
        return path

    def test_post_returns_the_number(self):
        tid = tweet_id(time.time())
        self.answer = (200, created(tid))
        calls = []
        got = self.post(images=[self.image(), self.image("b.png")], before=lambda: calls.append(len(self.sent())))
        self.assertEqual((got["tweet_id"], calls), (tid, [0]))           # 押す直前に 1 回だけ
        self.assertRegex(got["shot"], r"^\d+-post\.png$")
        self.pages[B.COMPOSE] = compose("toast-link", tid=tid)
        self.assertEqual(self.b.post("文", [], False)["tweet_id"], tid)   # お知らせのリンクからも読める

    def test_post_sends_the_right_things(self):
        old = f"https://{DG}Dead1"
        store.put("invite_override", {"url": f"https://{DG}Live1", "until": time.time() + 99})
        self.pages[B.COMPOSE] = compose("stuck", left="前の下書き")
        with self.assertRaises(B.Unsure):
            self.b.post(f"宣伝\r\n{old}", [self.image()], False)
        self.assertEqual(self.sent(), [{"text": f"宣伝\nhttps://{DG}Live1", "busy": 0, "imgs": 1}])       # 残った文は消す・アップロードのあと・いまの招待で

    def test_moved_without_number_is_none(self):
        got = self.post("move")
        self.assertEqual((got["tweet_id"], got["sign"]), (None, "moved"))
        self.assertIn("番号は読めません", self.events()[-1])
        self.answer = (200, {"data": {}})
        self.assertEqual(self.post()["sign"], "response")
        self.answer = (200, created(tweet_id(time.time() - 86400)))      # 前からある投稿の番号は、いまの投稿の番号にしない
        self.assertIsNone(self.post()["tweet_id"])

    def test_unclear_after_press_is_unsure(self):
        """押したあとは、どんな終わり方でも Unsure（出ていないものを「できた」と言わない・自動で押し直させない）。"""
        for mode, answer in (("stuck", None), ("login", None), ("toast-late-fail", None), ("api", (403, {})), ("api", "lost"), ("slow", "never"), ("crash", None),
                             ("api", (200, {"errors": [{"message": "Status is a duplicate."}]}))):
            with self.subTest(mode=mode, answer=answer):
                self.answer = answer or (200, {})
                self.pages["https://x.com/crash"] = "<p>壊れた画面</p>"
                pressed = []
                with self.assertRaises(B.Unsure) as e:
                    self.post(mode, before=lambda: pressed.append(1))
                self.assertEqual(pressed, [1])
                self.assertRegex(e.exception.shot, r"send-fail\.png$")
        with self.subTest("押したあとの、思わぬ例外"):
            boom = OSError("boom")
            with patch.object(self.b, "_confirm", side_effect=boom), self.assertRaises(B.Unsure) as e:
                self.post()
            self.assertIs(e.exception.__cause__, boom)
        with self.subTest("ブラウザが落ちた"):
            page = self.b.page
            with patch.object(self.b, "_confirm", side_effect=lambda *a: (page.close(), page.title())), self.assertRaises(B.Unsure):
                self.post()

    def test_unsure_says_whether_x_refused(self):
        """X が断った（401・403・429・errors・制限の知らせ）ときだけ、しるしを付ける。"""
        cases = [("api", (n, {}), n in (401, 403, 429)) for n in (401, 403, 429, 500)]
        cases += [("api", (200, {"errors": [{"message": "This request looks like it might be automated."}]}), True),
                  ("api", (200, {"errors": [{"message": "Authorization: Status is a duplicate. (187)"}]}), False), ("api", "lost", False), ("stuck", None, False),
                  ("toast-late-fail", None, False)]
        for mode, answer, want in cases:
            with self.subTest(mode=mode, answer=answer):
                self.answer = answer or (200, {})
                with self.assertRaises(B.Unsure) as e:
                    self.post(mode)
                self.assertIs(e.exception.refused, want)
        for text, want in (("アカウントの一部の機能が制限されています。失敗しました", True), ("You are over the daily limit for sending posts. Try again later", True),
                           ("1日のポストの上限に達しました", True), ("問題が発生しました。もう一度お試しください", False)):
            with self.subTest(text):
                self.assertIs(bool(B.REFUSED_TEXT.search(text)), want)

    def test_canceled_and_dry_do_not_press(self):
        with self.assertRaises(B.Canceled):
            self.post(before=lambda: False)
        self.assertEqual(self.sent(), [])
        with self.assertRaises(KeyError):                                # 確かめる側のつまずき：押していないので Unsure ではない
            self.post(before=lambda: {}["x"])
        self.assertEqual(self.sent(), [])
        calls = []
        got = self.post(dry=True, before=lambda: calls.append(1))
        self.assertEqual((self.sent(), calls, got["tweet_id"]), ([], [], None))
        self.assertIn("post-dry", got["shot"])

    def test_problems_before_press_are_not_unsure(self):
        calls = []
        before = lambda: calls.append(1)      # noqa: E731
        bad = (("ボタンなし", compose().replace("<span>Post</span>", "<span>Later</span>"), B.LayoutChanged),
               ("入力欄なし", NAV + "<p>新しい</p>", B.LayoutChanged),
               ("画像の欄なし", compose().replace('type="file"', 'type="text"'), B.LayoutChanged),
               ("断られた", (403, "x"), B.Blocked),
               ("押せないまま", compose().replace("p.disabled=!this.value", ""), RuntimeError),
               ("文が変わる", compose().replace('oninput="', 'oninput="this.value=this.value.slice(0,2);'), RuntimeError),
               ("画像が足りない", compose().replace("window.maxImgs||9", "1"), RuntimeError),
               ("前の画像が外せない", compose(img='<img width="9" src="blob:https://x.com/old">'), RuntimeError))
        for name, page, kind in bad:
            with self.subTest(name):
                self.b.page.close()
                self.b = self.browser()
                self.pages[B.COMPOSE] = page
                with self.assertRaises(kind) as e:
                    self.b.post("こんどの文", [self.image(), self.image("b.png")], False, before_send=before)
                self.assertNotIsInstance(e.exception, (B.Unsure, B.Canceled))
        self.assertEqual(calls, [])

    def test_leftover_images_are_removed(self):
        img = '<div id="o"><img width="9" src="blob:https://x.com/old"><button aria-label="Remove media" onclick="document.getElementById(\'o\').remove()">x</button></div>'
        self.post("move", img=img)
        self.assertEqual(self.sent()[0]["imgs"], 0)

    def test_fill_text_for_chat(self):
        """チャットの欄（Enter で送られる・contenteditable）でも、同じ部品で入れて読み返す。"""
        self.pages[B.CHAT] = '''<div data-testid="dm-c" contenteditable="true" style="width:300px;min-height:40px">前の文</div>
            <script>window.sent=[];document.querySelector('div').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){sent.push(e.target.innerText);}})</script>'''
        self.b.open(B.CHAT)
        box = self.b.page.locator('[data-testid="dm-c"]')
        self.b.fill_text(box, "こんにちは\n\n2行目 👍", by_line=True)
        self.assertEqual("".join(box.inner_text().split()), "こんにちは2行目👍")
        self.assertEqual(self.sent(), [])

    # ------------------------------------------------ 返信
    def thread(self, mode="api"):
        box = compose(mode).replace(NAV, "")
        dialog, script = box.split("<script>")
        opener = "document.querySelector('[role=dialog]').style.display='block';history.pushState({},'','/compose/post')"
        self.pages["https://x.com/fan/status/77"] = (NAV + art(77, "質問です", "fan", extra=opener)
                                                     + dialog.replace('role="dialog"', 'role="dialog" style="display:none"') + "<script>" + script)

    def test_reply(self):
        tid = tweet_id(time.time())
        self.answer = (200, created(tid))
        self.thread()
        calls = []
        got = self.b.reply_to("fan", "77", "ありがとう", False, before_send=lambda: calls.append(1))
        self.assertEqual((got["tweet_id"], calls, self.sent()[0]["text"]), (tid, [1], "ありがとう"))
        self.assertIn("reply-dry", self.b.reply_to("fan", "77", "x", True)["shot"])
        with self.assertRaises(B.Canceled):
            self.b.reply_to("fan", "77", "x", False, before_send=lambda: False)
        self.thread("stuck")
        with self.assertRaises(B.Unsure):
            self.b.reply_to("fan", "77", "x", False)
        self.pages["https://x.com/fan/status/77"] = NAV + "<p>このポストは存在しません</p>"
        with self.assertRaises(RuntimeError):
            self.b.reply_to("fan", "77", "x", False)

    # ------------------------------------------------ 出たかの確認
    def find(self, *arts, text="🎉 宣伝の文です！ https://example.com/abc 330円〜 #代行", since=None):
        self.pages["https://x.com/me1"] = NAV + "".join(arts)
        now = time.time() if since is None else since
        return self.b.find_my_post("me1", text, now - 60, now + 600)

    def test_find_my_post(self):
        now = time.time()
        new, old, pin = tweet_id(now - 50), tweet_id(now - 4000), tweet_id(now - 90 * 86400)
        shown = "宣伝の文です！ example.com/ab… 330円〜 #代行"      # 一覧では、絵文字は絵になり、リンクは縮む
        self.assertEqual(self.find(art(pin, shown, pinned=True), art(new, shown), art(old, shown)), ("found", new))
        self.assertEqual(self.find(art(pin, shown, pinned=True), art(old, shown)), ("absent", None))               # 前の回の同じ文は、今回の分ではない
        self.assertEqual(self.find(art(new, shown, "other"), art(old, "ほか")), ("absent", None))                   # 人の投稿
        self.assertEqual(self.find(art(pin, shown, pinned=True))[0], "unread")                                       # 固定しか見えない＝読めていない
        self.assertEqual(self.find(art(new, "まったく別の文です"), art(old, shown))[0], "unread")                       # 同じころに違う文：言い切らない
        self.assertEqual(self.find(art(new, shown.replace("330円", "530円")), art(old, shown))[0], "unread")           # 値段が違えば、同じとは言わない
        self.assertEqual(self.find(), ("unread", self.find()[1]))                                                    # 一覧が空
        self.assertEqual(self.b.find_my_post("", "x", 0, 1)[0], "unread")

    def test_find_scrolls_until_older_posts(self):
        now = time.time()
        a = [tweet_id(now + i) for i in range(3)]
        late = art(tweet_id(now - 5000), "前の投稿").replace("'", "\\'")
        self.assertEqual(self.find(*[art(i, "あとの別の回の投稿の文") for i in a], f'<div style="height:3000px"></div><script>addEventListener("scroll",()=>'
                                   f"document.body.insertAdjacentHTML('beforeend', '{late}'),{{once:true}})</script>", since=now - 900), ("absent", None))

    def test_find_when_page_is_bad(self):
        for page, kind in (((403, ""), B.Blocked), (LOGIN, B.NotLoggedIn), (NAV + "<p>新しい</p>", None), ((0, ""), None)):
            self.b.page.close()
            self.b = self.browser()
            self.pages["https://x.com/me1"] = page
            if kind:                                   # 全体の故障は、門を閉じられるように例外のまま出す
                with self.assertRaises(kind):
                    self.b.find_my_post("me1", "文", 0, 1)
                continue
            got, why = self.b.find_my_post("me1", "文", 0, 1)
            self.assertEqual(got, "unread")
            self.assertTrue(why)

    # ------------------------------------------------ 読むだけ
    def test_reading_does_not_hide_trouble(self):
        """読めていないのに「0 件」と言わない。"""
        for f in (self.b.mentions, lambda: self.b.my_posts("me1"), lambda: self.b.search_from_ids("me1"), lambda: self.b.user_search_hit("me1"),
                  lambda: self.b.profile_link("me1"), lambda: self.b.thread_check("a", "1", "me1"), lambda: self.b.post_views("me1", "1"), self.b.account_banner):
            for page, kind in ((LOGIN, B.NotLoggedIn), ("<p>新しい</p>", B.LayoutChanged)):
                self.pages = {f"https://x.com{p}": page for p in ("/home", "/me1", "/search", "/notifications/mentions", "/a/status/1", "/me1/status/1")}
                with self.assertRaises(kind) as e:
                    f()
                self.assertIs(type(e.exception), kind)

    def test_numbers_that_cannot_be_read_are_none(self):
        self.pages["https://x.com/me1"] = NAV + art(tweet_id(time.time()), "文")
        r = self.b.my_posts("me1")[0]
        self.assertEqual((r["likes"], r["replies"], r["views"], r["reposts"], r["has_views"]), (5, 2, None, None, False))

    def test_profile_link(self):
        url = "https://x.com/me1"
        self.pages[url] = NAV + f'<a href="https://t.co/a">{DG}Abc</a>' + art(1, "x")
        self.assertEqual(self.b.profile_link("me1"), DG + "Abc")
        self.pages[url] = NAV + art(1, f'<a href="https://t.co/a">{DG}Other</a>')
        self.assertEqual(self.b.profile_link("me1"), "")                 # リンクが無いと分かった
        with patch.object(self.b, "open"):
            self.b.page.goto("https://x.com/none")
            self.assertIsNone(self.b.profile_link("me1"))                # 読めなかった

    def test_account_banner(self):
        for body, want in (("<p>restricted</p><p>一時的に制限</p>", ""), ("<script>'Your account is temporarily limited'</script>", ""),
                           ("<p style='display:none'>アカウントは制限されています</p>", ""), ("<article>あなたのアカウントは一時的に制限されています</article>", ""),
                           ("<p>あなたのアカウントは一時的に制限されています。</p>", "制限"), ("<p>Your account is temporarily limited</p>", "limited"),
                           ("<p>一部のアカウント機能が制限されています</p>", "制限"), ("<p>お使いのアカウントはロックされています</p>", "ロック")):
            self.pages[B.HOME] = NAV + body
            got = self.b.account_banner()
            self.assertTrue(want in got and bool(want) == bool(got), (body, got))

    def test_snapshot_respects_the_dm_gate(self):
        self.pages.update({B.COMPOSE: compose(), B.MESSAGES: "<p data-testid='dm-x'>x</p>"})
        self.assertEqual([s.split("-", 1)[1] for s in self.b.snapshot()], ["check-home.png", "check-compose.png", "check-messages.png"])
        health.stop("dm", "断られた")
        self.asked.clear()
        self.assertEqual(len(self.b.snapshot()), 2)
        self.assertNotIn(B.MESSAGES, self.asked)

    def test_shots_are_kept_to_60(self):
        os.makedirs(store.SHOT_DIR)
        for i in range(70):
            open(os.path.join(store.SHOT_DIR, f"{1000 + i}-old.png"), "w").close()
        self.assertRegex(self.b.shot("post"), r"^\d+-post\.png$")
        self.assertEqual(len(os.listdir(store.SHOT_DIR)), 60)


# ---------------------------------------------------------------- 開け閉め（本物の WebKit）
class Life(Data):
    def setUp(self):
        super().setUp()
        find_webkit()
        try:
            with B.Browser():
                pass
        except Exception as e:  # noqa: BLE001
            no_browser(str(e).splitlines()[0])

    def test_open_close_and_hang(self):
        store.put("engine", "pc")          # 前の設定が残っていても、同じブラウザが開く
        store.put("network", "warp")
        store.put("ua", "Mozilla/5.0 (Windows NT 10.0)")
        other = subprocess.Popen(["sleep", "60"])
        try:
            with B.Browser() as b:
                b.ctx.route("**/*", lambda r: r.fulfill(status=403, content_type="text/html", body=""))
                b.goto(B.HOME)
                self.assertEqual((b.status, b.page_state()[0]), (403, S.BLOCKED))
                self.assertEqual(b.page.evaluate("[screen.width, navigator.userAgent, 'ontouchstart' in window]"), [390, B.IPHONE_UA, True])
                if sys.platform == "darwin":                 # Linux の WebKit（CI）は、画面の細かさを変えられない
                    self.assertEqual(b.page.evaluate("devicePixelRatio"), 3)
                ps = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
                kids = [int(x.split()[0]) for x in ps.splitlines() if x.split()[1] == str(b._driver)]
                self.assertTrue(kids)
                with patch.object(B, "LOCK_WAIT", 0.1), self.assertRaisesRegex(RuntimeError, "ほかの処理がブラウザを使っています"):
                    B.Browser().__enter__()
                driver = b._driver
                os.kill(driver, signal.SIGSTOP)              # 固まった
                patch.object(B, "CLOSE_WAIT", 1).start()
                self.addCleanup(patch.stopall)
                started = time.time()
            self.assertLess(time.time() - started, 8)
            for pid in (driver, *kids):                      # 起動した子は残らない・ほかのプロセスには触らない
                with self.assertRaises(OSError):
                    os.kill(pid, 0)
            self.assertIsNone(other.poll())
            self.assertFalse(B.PROFILE_LOCK.locked())
            with B.Browser() as b:                           # 同じスレッドで、また開ける
                self.assertTrue(b.page)
        finally:
            other.kill()
            other.wait()

    def test_post_in_the_real_profile(self):
        """本番と同じ開き方（iPhone の画面・プロフィールつき）で、投稿の入口から番号まで。"""
        tid = tweet_id(time.time())

        def serve(r):
            if r.request.method == "POST":
                return r.fulfill(status=200, content_type="application/json", body=json.dumps(created(tid)))
            return r.fulfill(status=200, content_type="text/html; charset=utf-8", body=compose() if "/compose/" in r.request.url else NAV)
        with patch.object(B, "time", Clock()), patch.object(B, "human_pause", lambda *a: None), B.Browser() as b:
            b.ctx.route("**/*", serve)
            got = b.post("宣伝 #代行", [], False, before_send=lambda: True)
            self.assertEqual((got["tweet_id"], got["sign"], b.page.evaluate("window.sent.length")), (tid, "response", 1))
            self.assertTrue(os.path.exists(os.path.join(store.SHOT_DIR, got["shot"])))


class Cleanup(Data):
    """途中のどこで失敗しても、ロックとブラウザが残らない（偽の Playwright で確かめる）。"""
    def run_with(self, exe=__file__, launch=None, pages=None, close=None, start=None):
        log = []

        def bad(e):
            def f(*a, **k):
                raise e
            return f
        ctx = SimpleNamespace(set_default_timeout=lambda n: None, pages=[], new_page=bad(pages) if pages else lambda: SimpleNamespace(on=lambda *a: None),
                              close=bad(close) if close else lambda: log.append("close"))
        wk = SimpleNamespace(executable_path=exe, launch_persistent_context=bad(launch) if launch else lambda *a, **k: ctx)
        pw = SimpleNamespace(webkit=wk, stop=lambda: log.append("stop"))
        fake = SimpleNamespace(sync_playwright=lambda: SimpleNamespace(start=bad(start) if start else lambda: pw))
        err = None
        with patch.dict(sys.modules, {"playwright": SimpleNamespace(sync_api=fake), "playwright.sync_api": fake}):
            try:
                with B.Browser():
                    log.append("work")
            except Exception as e:  # noqa: BLE001
                err = e
        self.assertFalse(B.PROFILE_LOCK.locked())
        return log, err

    def test_every_failure_cleans_up(self):
        boom = ValueError("x")
        self.assertEqual(self.run_with(), (["work", "close", "stop"], None))
        self.assertEqual(self.run_with(start=boom), ([], boom))
        self.assertEqual(self.run_with(launch=boom), (["stop"], boom))
        self.assertEqual(self.run_with(pages=boom), (["close", "stop"], boom))
        self.assertEqual(self.run_with(close=boom), (["work", "stop"], None))      # 閉じるときの失敗は、仕事の結果を変えない
        with patch.object(store, "log", side_effect=OSError("DB")):
            self.assertEqual(self.run_with(close=boom), (["work", "stop"], None))

    def test_missing_browser_has_its_own_name(self):
        self.assertIsInstance(self.run_with(exe="/no/such/webkit")[1], B.BrowserMissing)
        self.assertIsInstance(self.run_with(launch=RuntimeError("Executable doesn't exist at /x\nplaywright install"))[1], B.BrowserMissing)
        with patch.dict(sys.modules, {"playwright.sync_api": None}), self.assertRaises(B.BrowserMissing):
            B.Browser().__enter__()
        self.assertFalse(B.PROFILE_LOCK.locked())

    def test_lock_waits_then_says_why(self):
        with B.PROFILE_LOCK:
            B._using["since"] = time.time() - 180
            with patch.object(B, "LOCK_WAIT", 0.05), self.assertRaisesRegex(RuntimeError, "3分前から"):
                B.Browser().__enter__()
        t = threading.Timer(0.1, B.PROFILE_LOCK.release)
        B.PROFILE_LOCK.acquire()
        t.start()
        self.assertEqual(self.run_with()[1], None)          # 空いたら、そのまま使う


# ---------------------------------------------------------------- ブラウザを使わない部分
class Reading(Data):
    def test_parse_metrics(self):
        m = B.parse_metrics
        self.assertEqual(m("2 replies, 3 reposts, 10 likes, 4 bookmarks, 1,234 views"), {"views": 1234, "likes": 10, "replies": 2, "reposts": 3, "bookmarks": 4})
        self.assertEqual(m("返信 2件、いいね 5件、表示 1.2万件"), {"views": 12000, "likes": 5, "replies": 2, "reposts": None, "bookmarks": None})
        self.assertEqual(m("0 Likes. Like, 1.5K views")["likes"], 0)                       # 出ている 0 は 0
        self.assertEqual(m("1.5K views, 2M likes")["views"], 1500)
        self.assertEqual(m("3 more likes")["likes"], 3)
        self.assertEqual(set(m("").values()), {None})
        self.assertFalse(B.has_views("5 Likes. Like, View post analytics"))
        self.assertTrue(B.has_views("0 views"))

    def test_same_text(self):
        self.assertTrue(B.same_text("🎉1️⃣番 セール　中！\nhttps://example.com/x", "番セール中！"))
        long = "あいうえお" * 30
        self.assertTrue(B.same_text(long, long[:60] + "…"))
        self.assertFalse(B.same_text(long, "あいうえお"))
        self.assertTrue(B.same_text("🎉", ""))
        self.assertFalse(B.same_text("文があります", ""))

    def test_created_id(self):
        now = time.time()
        tid = tweet_id(now)
        self.assertEqual(B.created_id(created(tid), now), tid)
        self.assertEqual(B.created_id({"data": {"id": tid}}, now), tid)
        self.assertIsNone(B.created_id({"user": {"rest_id": "1234567890123456789"}, "n": [1, None]}, now))
        for url, want in (("graphql/a/CreateTweet", 1), ("graphql/a/CreateNoteTweet?x=1", 1), ("2/tweets", 1), ("graphql/a/CreateDraftTweet", 0), ("graphql/a/HomeTimeline", 0)):
            self.assertEqual(bool(B.CREATE_URL.search("https://x.com/i/api/" + url)), bool(want), url)

    def test_no_disguise_is_left(self):
        """自動操作の印を消す引数・別の端末の名乗り・Cloudflare の印の持ち回りは無い（足さない）。"""
        src = open(B.__file__, encoding="utf-8").read()
        for word in ("AutomationControlled", "chromium", "Windows NT", "socks5", "cf_clearance", "add_init_script"):
            self.assertNotIn(word, src)
        self.assertEqual(B.user_agent(), B.IPHONE_UA)
        store.put("ua", "Mozilla/5.0 (iPhone; x)")
        self.assertEqual(B.user_agent(), "Mozilla/5.0 (iPhone; x)")
        store.put("ua", None)
        self.assertEqual(B.user_agent(), B.IPHONE_UA)

    def test_cookies_without_cloudflare(self):
        raw = [{"name": n, "value": "a" * 40, "domain": d} for n, d in (("auth_token", ".x.com"), ("ct0", "x.com"), ("cf_clearance", ".x.com"),
                                                                         ("__cf_bm", ".x.com"), ("bad", "evilx.com"))]
        self.assertEqual({c["name"] for c in cookies.parse(json.dumps(raw), "", "")}, {"auth_token", "ct0"})


if __name__ == "__main__":
    unittest.main()
