"""Playwright で X の画面を操作する部分。X の画面の作りが変わったら、ここの SEL を直す。

2026-12-20 に X のスマホ版の画面が新しくなり、部品の名前（data-testid）がほぼ全部なくなった。前の名前も残し、
新しい画面は 行き先（href）・入力欄・ボタンの文字（日本語と英語）で見分ける（どちらの画面が出ても動く）。"""
import os
import random
import re
import threading
import time
from datetime import datetime, timezone

from . import logic, store

SEL = {
    "logged_in": '[data-testid="SideNav_NewTweet_Button"], [data-testid="AppTabBar_Home_Link"], [data-testid="SideNav_AccountSwitcher_Button"], '
                 'a[href="/notifications"]',      # 通知の入口は、ログインしているときだけ出る
    "compose_text": '[data-testid="tweetTextarea_0"], [role="dialog"] textarea[placeholder]',
    "file_input": 'input[data-testid="fileInput"]',
    "attachments": '[data-testid="attachments"]',
    "post_button": '[data-testid="tweetButton"]',
    "toast": '[data-testid="toast"]',
    "conversation": '[data-testid="conversation"]',
    "dm_input": '[data-testid="dmComposerTextInput"]',
    "dm_send": '[data-testid="dmComposerSendButton"]',
    "dm_message": '[data-testid="messageEntry"]',
}
SEND_WORDS = re.compile(r"^\s*(Post|Post all|Reply|ポストする|ポスト|投稿|投稿する|すべてポスト|返信|返信する)\s*$")
SAVE_WORDS = re.compile(r"^\s*(Save|保存|保存する)\s*$")
HOME = "https://x.com/home"
COMPOSE = "https://x.com/compose/post"
MESSAGES = "https://x.com/messages"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/18.5 Mobile/15E148 Safari/604.1")
MAC_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.5 Safari/605.1.15")
WARP_PROXY = os.environ.get("XBOT_WARP_PROXY", "socks5://127.0.0.1:40000")


def settings_for_browser():
    s = store.get_all()
    engine = s.get("engine") or "iphone"
    ua = s.get("ua") or ""
    if engine == "iphone" and "iPhone" not in ua:
        ua = IPHONE_UA
    proxy = {"server": WARP_PROXY} if s.get("network") == "warp" and warp_ready() else None
    return engine, ua, proxy


def warp_ready() -> bool:
    """WARP（プロキシ）が動いているか。動いていなければ直接つなぐ。"""
    import socket
    try:
        host, port = WARP_PROXY.split("://")[1].rsplit(":", 1)
        with socket.create_connection((host, int(port)), timeout=2):
            return True
    except OSError:
        return False


PROFILE_LOCK = threading.Lock()   # 同じプロフィールを2つのブラウザで同時に開かない


CHAT = "https://x.com/i/chat"

# 投稿（article）を読むための小さな JS：番号・書いた人・本文・時刻・固定か・数字の文（aria-label）。
# 新しい画面には時刻（time）が無いので、行き先（/名前/status/番号）だけで見分け、時刻は番号から計算する（fill_time）。引用された投稿の中は見ない
ARTICLE_JS = """() => [...document.querySelectorAll('article')].map(a => {
  const own = e => e.closest('article') === a;
  let m = null, when = '';
  for (const l of [...a.querySelectorAll('a[href*="/status/"]')].filter(own)) {
    const k = (l.getAttribute('href') || '').split('?')[0].match(/^\\/([A-Za-z0-9_]{1,15})\\/status\\/([0-9]+)$/);
    if (!k) continue;
    const t = l.querySelector('time');
    if (!m || t) { m = k; when = t ? (t.getAttribute('datetime') || '') : ''; }
    if (t) break;
  }
  const txt = a.querySelector('[data-testid=tweetText]') || [...a.querySelectorAll('[lang]')].find(own);
  const g = [...a.querySelectorAll('[role=group]')].find(own);
  const nums = [...a.querySelectorAll('button[aria-label]')].filter(own).map(b => b.getAttribute('aria-label')).filter(t => /^[0-9]/.test(t));
  return {id: m ? m[2] : null, author: m ? m[1] : '', text: txt ? txt.innerText : '', time: when,
          pinned: /固定|Pinned/.test((a.innerText || '').slice(0, 40)), label: [(g && g.getAttribute('aria-label')) || '', ...nums].filter(Boolean).join(', ')};
})"""


def fill_time(rows: list) -> list:
    """時刻の無い投稿に、番号（snowflake）から計算した時刻を入れる。"""
    for r in rows:
        if r.get("id") and not r.get("time"):
            r["time"] = datetime.fromtimestamp(logic.tweet_time(r["id"]), timezone.utc).isoformat()
    return rows

_METRIC_WORDS = {"views": ("view", "表示"), "likes": ("like", "いいね"), "replies": ("repl", "返信"),
                 "reposts": ("repost", "リポスト"), "bookmarks": ("bookmark", "ブックマーク")}


def parse_metrics(label: str) -> dict:
    """「1 like, Liked, 518 views」「返信 2件、いいね 5件、表示 1,234件」などから数字を読む（無いものは 0）。"""
    out = {k: 0 for k in _METRIC_WORDS}
    for part in re.split(r",\s+|、", label or ""):   # 項目の区切り（数字の中の「1,234」のカンマでは切らない）
        num = re.search(r"([0-9][0-9,.]*)\s*([万KkMm]?)", part)
        if not num:
            continue
        n = float(num.group(1).replace(",", ""))
        n *= {"万": 10000, "K": 1000, "k": 1000, "M": 1000000, "m": 1000000}.get(num.group(2), 1)
        low = part.lower()
        for key, words in _METRIC_WORDS.items():
            if any(w in low for w in words):
                out[key] = int(n)
                break
    return out



def has_views(label: str) -> bool:
    """表示の数が出ているか（新しい画面の一覧には、表示の数が出ない）。"""
    return bool(re.search(r"view|表示", label or "", re.I))


def _swap(text):
    """送る直前に、招待リンクの一時差し替え（設定 invite_override・期限つき）を効かせる。失敗しても元の文で送る。"""
    try:
        return logic.swap_invite(text, store.get("invite_override"), time.time())
    except Exception:  # noqa: BLE001
        return text

class DMBrowser:
    """DM（チャット）用：iPhone 側のログイン情報をパソコン（Chromium）側に写して開く。"""

    def __enter__(self):
        if (store.get("engine") or "iphone") == "iphone":
            with Browser(engine="iphone") as b0:
                ck = b0.ctx.cookies(["https://x.com"])
            self.b = Browser(engine="pc").__enter__()
            names = {c["name"] for c in self.b.ctx.cookies(["https://x.com"])}
            if "auth_token" not in names or any(c["name"] == "auth_token" for c in ck):
                self.b.ctx.add_cookies(ck)
        else:
            self.b = Browser(engine="pc").__enter__()
        return self.b

    def __exit__(self, *exc):
        return self.b.__exit__(*exc)


def chat_pin_visible(page) -> bool:
    try:
        el = page.query_selector('[data-testid="pin-code-input-container"]')
        return bool(el and el.is_visible())
    except Exception:
        return False


class ChatLocked(Exception):
    pass


class NotLoggedIn(Exception):
    pass


class LayoutChanged(NotLoggedIn):
    """ログインは残っているのに、いつもの部品が見つからない（X が画面の作りを変えた）。ログインし直しても直らない。"""


class Blocked(Exception):
    """X の入口で断られた（403）。続けて開くと長引くので、間をあける（すり抜ける細工はしない）。"""


def human_pause(a=0.6, b=1.8):
    time.sleep(random.uniform(a, b))


class Browser:
    """使うときだけ起動して、終わったら閉じる（メモリを使いっぱなしにしない）。"""

    def __init__(self, headless=True, display=None, engine=None):
        self.headless = headless
        self.display = display
        self.engine = engine
        self.status = 0        # 最後に開いたページの応答（403＝断られた）

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        if not PROFILE_LOCK.acquire(timeout=90):
            raise RuntimeError("ほかの処理がブラウザを使っています。1〜2分待ってからもう一度お試しください。")
        try:
            return self._open(sync_playwright)
        except BaseException:
            PROFILE_LOCK.release()
            raise

    def _open(self, sync_playwright):
        env = dict(os.environ)
        if self.display:
            env["DISPLAY"] = self.display
        engine, ua, proxy = settings_for_browser()
        if self.engine:
            engine = self.engine
        self.engine_used = engine
        self._pw = sync_playwright().start()
        try:
            if engine in ("iphone", "mac") and self.headless:
                mac = engine == "mac"   # DM（チャット）はスマホ版のサイトでは表示されないため、同じログインのままパソコン版で開く
                # iPhone の Safari と同じ種類のブラウザで、画面サイズ・タッチ操作も iPhone に合わせる
                prof = store.PROFILE_DIR + "-iphone"
                os.makedirs(prof, mode=0o700, exist_ok=True)
                os.chmod(prof, 0o700)
                self.ctx = self._pw.webkit.launch_persistent_context(
                    prof, headless=True, user_agent=MAC_UA if mac else (ua or IPHONE_UA), locale="ja-JP", timezone_id="Asia/Tokyo",
                    viewport={"width": 1280, "height": 900} if mac else {"width": 390, "height": 844},
                    device_scale_factor=2 if mac else 3, is_mobile=not mac, has_touch=not mac,
                    proxy=proxy, env=env)
            else:
                os.makedirs(store.PROFILE_DIR, mode=0o700, exist_ok=True)
                os.chmod(store.PROFILE_DIR, 0o700)
                self.ctx = self._pw.chromium.launch_persistent_context(
                    store.PROFILE_DIR, headless=self.headless, user_agent=UA,
                    executable_path=os.environ.get("XBOT_CHROMIUM") or None,
                    locale="ja-JP", timezone_id="Asia/Tokyo",
                    viewport={"width": 1100, "height": 900} if self.headless else None,
                    args=["--disable-blink-features=AutomationControlled", "--no-first-run", "--disable-dev-shm-usage"]
                         + ([] if self.headless else ["--window-position=0,0", "--window-size=430,900", "--force-device-scale-factor=1"]),
                    proxy=proxy, env=env)
        except BaseException:
            self._pw.stop()
            raise
        self.ctx.set_default_timeout(30000)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        return self

    def exit_info(self):
        """X から見えるこのブラウザの出口（WARP 経由か、どの地域か）。"""
        try:
            self.page.goto("https://www.cloudflare.com/cdn-cgi/trace", wait_until="domcontentloaded", timeout=20000)
            kv = dict(l.split("=", 1) for l in (self.page.inner_text("body") or "").splitlines() if "=" in l)
            return f"WARP={kv.get('warp', '?')} 地域={kv.get('loc', '?')}"
        except Exception as e:  # noqa: BLE001
            return f"出口を確認できませんでした（{type(e).__name__}）"

    def __exit__(self, *exc):
        try:
            self.ctx.close()
        finally:
            try:
                self._pw.stop()
            finally:
                PROFILE_LOCK.release()

    # ------------------------------------------------------------------ 共通
    def shot(self, name):
        os.makedirs(store.SHOT_DIR, exist_ok=True)
        fn = f"{int(time.time())}-{name}.png"
        try:
            self.page.screenshot(path=os.path.join(store.SHOT_DIR, fn))
        except Exception:
            return None
        files = sorted(os.listdir(store.SHOT_DIR))
        for old in files[:-60]:   # 画面の記録は新しい60枚だけ残す
            try:
                os.remove(os.path.join(store.SHOT_DIR, old))
            except OSError:
                pass
        return fn

    def logged_in(self) -> bool:
        self.goto(HOME)
        try:
            self.page.wait_for_selector(SEL["logged_in"], timeout=20000)
            return True
        except Exception:
            return False

    def require_login(self):
        if self.logged_in():
            return
        if self.status == 403:
            raise Blocked("X にアクセスを断られました（403）")
        if self.signed_in_cookie() and self.page.url.split("?")[0].rstrip("/") == HOME:   # ログインしていなければ /home には居られない
            self.shot("layout")
            raise LayoutChanged("X の画面の作りが変わったようです（ログインは残っています）。ボットの直しが要ります")
        raise NotLoggedIn("Xにログインしていません（Discord の「🔑 ログイン」から入ってください）")

    def signed_in_cookie(self) -> bool:
        try:
            return any(c["name"] == "auth_token" and c.get("value") for c in self.ctx.cookies("https://x.com"))
        except Exception:  # noqa: BLE001
            return False

    def _send_button(self):
        """投稿・返信を送るボタン。"""
        old = self.page.locator(SEL["post_button"])
        return old.first if old.count() else self.page.locator('[role="dialog"] button').filter(has_text=SEND_WORDS).last

    def _wait_media(self, n: int, timeout=120):
        """画像を n 枚付け終わり、アップロードが済むまで待つ（新しい画面では、途中でも投稿ボタンが押せてしまう）。"""
        end = time.time() + timeout
        while time.time() < end:
            got = self.page.evaluate("""() => { const d = [...document.querySelectorAll('[role=dialog]')].pop() || document;
                // 280 字分をこえると出る、文字数の輪（"346 of 25,000 characters"）も progressbar。画像の途中と見まちがえない
                const count = e => { const l = (e.getAttribute('aria-label') || '').trim(); return /characters|文字/i.test(l) || /^[\\d,]+\\s/.test(l); };
                const seen = e => { const r = e.getBoundingClientRect(), c = getComputedStyle(e); return r.width > 0 && c.visibility !== 'hidden' && c.opacity !== '0'; };
                return {old: !!document.querySelector('[data-testid=attachments]'), imgs: d.querySelectorAll('img[src^="blob:"]').length,
                        busy: [...d.querySelectorAll('[role=progressbar], progress')].filter(e => !count(e)).map(e => (e.getAttribute('aria-label') || '?').slice(-40)),
                        failed: [...d.querySelectorAll('button[aria-label^="Retry"], button[aria-label^="再試行"]')].filter(seen).length}; }""")
            if got["failed"]:
                raise RuntimeError("画像をアップロードできませんでした")
            if (got["old"] or got["imgs"] >= n) and not got["busy"]:
                return
            time.sleep(0.5)
        self.shot("media-fail")
        raise RuntimeError(f"画像のアップロードが終わりませんでした（付いた画像 {got['imgs']}/{n}・途中 {'、'.join(got['busy']) or 'なし'}）")

    def _fill_post(self, box, text):
        """投稿の文を入れる。前の下書きの文が残っていれば消してから（新しい画面は、開き直しても残ることがある）。違う文が入ったら送らない。"""
        now = lambda: box.evaluate("e => 'value' in e ? e.value : e.innerText")      # noqa: E731
        p = self.page
        if now().strip():
            box.click()
            p.keyboard.press("ControlOrMeta+a")
            p.keyboard.press("Backspace")
            if now().strip():
                raise RuntimeError("前の下書きの文を消せませんでした")
        if text:
            p.keyboard.insert_text(text)
            if box.evaluate("e => e.tagName") == "TEXTAREA" and "".join(now().split()) != "".join(text.split()):
                raise RuntimeError("投稿の文が、そのまま入りませんでした")
        self._close_suggest(box)

    def _close_suggest(self, box=None):
        """文の最後がハッシュタグだと、候補の一覧が開いて投稿ボタンにかぶさる（押せない）。カーソルを文の先頭へ移して閉じる（文は変えない。欄を離れるだけでは閉じない）。"""
        p = self.page
        box = box or p.query_selector(SEL["compose_text"])
        if not box or box.evaluate("e => e.tagName") != "TEXTAREA":
            return
        for _ in range(3):
            box.evaluate("e => e.focus()")
            p.keyboard.press("ControlOrMeta+ArrowUp")
            time.sleep(0.6)
            if not p.evaluate("() => [...document.querySelectorAll('[role=listbox]')].some(e => e.getBoundingClientRect().width > 0)"):
                return

    def _send(self, what: str):
        """送るボタンを押し、入力のまどが閉じるまで待つ（残ったまま＝送れていない）。"""
        p, btn = self.page, self._send_button()
        end = time.time() + 30
        while not btn.is_enabled() and time.time() < end:
            time.sleep(0.5)
        self._close_suggest()
        btn.click()
        end = time.time() + 25
        while time.time() < end:
            if p.query_selector(SEL["toast"]) or not p.query_selector(SEL["compose_text"]):
                break
            time.sleep(0.5)
        human_pause(2, 3)
        if p.query_selector(SEL["compose_text"]) and p.url.startswith(COMPOSE):
            self.shot("send-fail")
            raise RuntimeError(f"{what}ボタンを押しましたが、{what}できたことを確認できませんでした（画面の記録を確認してください）")

    # ------------------------------------------------------------------ 投稿
    def post(self, text, image_paths, dry):
        """投稿する。dry=True なら入力まで行い、投稿ボタンは押さない。戻り値は画面の記録。"""
        text = _swap(text)
        self.require_login()
        p = self.page
        p.goto(COMPOSE, wait_until="domcontentloaded")
        box = p.wait_for_selector(SEL["compose_text"])
        box.click()
        human_pause()
        self._fill_post(box, text)
        if image_paths:
            files = p.locator(SEL["file_input"])
            (files.first if files.count() else p.locator('[role="dialog"] input[type="file"]').last).set_input_files(image_paths)
            self._wait_media(len(image_paths))
        human_pause()
        if dry:
            self._send_button().click(trial=True, timeout=10000)      # 押さずに、押せる所にあるかだけ見る（かぶさっている物・押せないままを見つける）
            return self.shot("post-dry")
        self._send("投稿")
        return self.shot("post")

    # ------------------------------------------------------------------ DM
    def list_conversations(self, limit):
        """会話一覧から [{conv, preview}] を返す。"""
        self.require_login()
        p = self.page
        p.goto(MESSAGES, wait_until="domcontentloaded")
        try:
            p.wait_for_selector(SEL["conversation"], timeout=25000)
        except Exception:
            return []
        human_pause()
        out = []
        for el in p.query_selector_all(SEL["conversation"])[:limit]:
            link = el.query_selector("a[href*='/messages/']")
            href = link.get_attribute("href") if link else None
            text = (el.inner_text() or "").strip()
            if not href:
                continue
            lines = [x for x in text.splitlines() if x.strip()]
            out.append({"conv": href.split("?")[0], "preview": lines[-1] if lines else "", "unread": "bold" in (el.get_attribute("class") or "")})
        return out

    def last_incoming(self, conv):
        """会話を開き、最後のメッセージが相手からなら (本文, はじめての相手か) を返す。自分からなら None。"""
        p = self.page
        p.goto("https://x.com" + conv, wait_until="domcontentloaded")
        p.wait_for_selector(SEL["dm_input"], timeout=25000)
        human_pause()
        entries = p.query_selector_all(SEL["dm_message"])
        if not entries:
            return None
        last = entries[-1]
        # 自分のメッセージは右寄せ（送信済みの印がある）。相手のものだけを対象にする
        mine = last.evaluate("e => { const r=e.getBoundingClientRect(); const w=e.closest('[data-testid=\"DmActivityViewport\"]')||document.body; "
                             "const wr=w.getBoundingClientRect(); return (r.left - wr.left) > (wr.right - r.right); }")
        if mine:
            return None
        text = (last.inner_text() or "").strip()
        # 相手が自分より前に1通も送っていない（＝自分が一度も返信していない）なら「はじめて」
        any_mine = any(e.evaluate("e => { const r=e.getBoundingClientRect(); const w=e.closest('[data-testid=\"DmActivityViewport\"]')||document.body; "
                                  "const wr=w.getBoundingClientRect(); return (r.left - wr.left) > (wr.right - r.right); }") for e in entries)
        return text, not any_mine

    def reply(self, conv, text, dry):
        text = _swap(text)
        p = self.page
        if not p.url.startswith("https://x.com" + conv):
            p.goto("https://x.com" + conv, wait_until="domcontentloaded")
        box = p.wait_for_selector(SEL["dm_input"])
        box.click()
        human_pause()
        p.keyboard.insert_text(text)
        human_pause()
        if dry:
            shot = self.shot("dm-dry")
            # 下書きは送らずに消す
            p.keyboard.press("Control+A")
            p.keyboard.press("Delete")
            return shot
        p.click(SEL["dm_send"])
        human_pause(1.5, 2.5)
        return self.shot("dm")

    def probe(self, url):
        """DM画面の作りを調べる（本文・名前は取らず、部品の名前と数だけ）。"""
        import re
        p = self.page
        errs = []
        p.on("console", lambda m: errs.append(m.type) if m.type == "error" else None)
        p.on("pageerror", lambda e: errs.append("pageerror:" + str(e)[:80]))
        p.goto(url, wait_until="domcontentloaded")
        time.sleep(25)
        info = p.evaluate(r"""() => {
          const c = {}; document.querySelectorAll('[data-testid]').forEach(e => { const k = e.getAttribute('data-testid'); c[k] = (c[k]||0)+1; });
          const hrefs = {}; document.querySelectorAll('a[href]').forEach(a => { const h = a.getAttribute('href').replace(/[0-9]+/g,'#').replace(/\/[A-Za-z0-9_]{3,15}$/,'/@'); if (/messages|chat|request/i.test(h)) hrefs[h]=(hrefs[h]||0)+1; });
          const tabs = [...document.querySelectorAll('[role=tab],[role=link],button')].map(e => (e.getAttribute('aria-label')||e.innerText||'').trim()).filter(t => /リクエスト|request|受信|Inbox|未読|すべて|All|チャット|Chat|メッセージ|Message/i.test(t) && t.length < 30);
          return {testids: c, hrefs, tabs: [...new Set(tabs)].slice(0,15), rows: document.querySelectorAll('[role=listitem],[role=row],[role=option]').length};
        }""")
        frames = []
        for f in p.frames[1:][:6]:
            try:
                fi = f.evaluate(r"""() => {
                  const c = {}; document.querySelectorAll('[data-testid]').forEach(e => { const k = e.getAttribute('data-testid'); c[k] = (c[k]||0)+1; });
                  const t = document.body ? document.body.innerText : '';
                  const kw = ['パスコード','暗証','PIN','passcode','Passcode','プレミアム','Premium','認証','リクエスト','Request','未読','暗号','encrypt','設定','Set up','作成','入力'].filter(k => t.includes(k));
                  return {testids: Object.entries(c).sort((a,b)=>b[1]-a[1]).slice(0,40), keywords: kw, buttons: document.querySelectorAll('button,[role=button]').length,
                          inputs: [...document.querySelectorAll('input')].map(i => (i.type||'')+':'+(i.getAttribute('inputmode')||'')+':'+(i.maxLength||'')).slice(0,8),
                          items: document.querySelectorAll('[role=listitem],[role=row],[role=option],li').length};
                }""")
                frames.append({"url": re.sub(r"[0-9]+", "#", f.url.split("?")[0])[:80], **fi})
            except Exception as e:  # noqa: BLE001
                frames.append({"url": f.url[:60], "error": type(e).__name__})
        info["frames"] = frames
        info["detail"] = p.evaluate(r"""() => { const r = document.querySelector('[data-testid=xchatEmbedRoute]'); const o = document.querySelector('[data-testid=xchatEmbedOverlays]');
            const pw = document.querySelector('[data-testid=paywallScrim]');
            return {route_children: r ? r.querySelectorAll('*').length : -1, route_text: r ? r.innerText.length : -1,
                    overlay_children: o ? o.querySelectorAll('*').length : -1, paywall_visible: pw ? !!(pw.offsetWidth||pw.offsetHeight) : null,
                    body_text: document.body.innerText.length, iframes: document.querySelectorAll('iframe').length,
                    has_crypto_subtle: !!(window.crypto && crypto.subtle), has_wasm: typeof WebAssembly === 'object', has_idb: !!window.indexedDB}; }""")
        info["shadow"] = p.evaluate(r"""() => { let hosts = 0, text = 0, inputs = 0, tids = {};
            const walk = (root) => { root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) { hosts++; text += (e.shadowRoot.textContent||'').length;
                inputs += e.shadowRoot.querySelectorAll('input,textarea,[contenteditable]').length;
                e.shadowRoot.querySelectorAll('[data-testid]').forEach(x => { const k=x.getAttribute('data-testid'); tids[k]=(tids[k]||0)+1; }); walk(e.shadowRoot); } }); };
            walk(document); const ifr = document.querySelector('iframe');
            return {hosts, text, inputs, tids: Object.entries(tids).slice(0,30), iframe_src: ifr ? (ifr.getAttribute('src')||'').replace(/[0-9]+/g,'#').slice(0,80) : null,
                    iframe_size: ifr ? [ifr.offsetWidth, ifr.offsetHeight] : null, paywall_text: (document.querySelector('[data-testid=paywallScrim]')||{}).innerText ? document.querySelector('[data-testid=paywallScrim]').innerText.length : 0,
                    title: document.title.replace(/[0-9]+/g,'#').slice(0,40)}; }""")
        info["errors"] = [e for e in errs if e.startswith("pageerror")][:5] + [f"console_errors={errs.count('error')}"]
        # 覆い（有料案内など）が出ているか
        info["kw_main"] = [k for k in ("パスコード", "暗証", "Premium", "プレミアム", "認証済み", "購読", "Subscribe", "チャット", "暗号") if k in (p.inner_text("body") or "")]
        path = re.sub(r"[0-9]+", "#", p.url.split("?")[0])
        return path, info, self.shot("probe")

    def deep_probe(self):
        """チャット画面の作りを、Shadow DOM の中まで調べる（本文・名前は取らない）。"""
        return self.page.evaluate(r"""() => {
          const tids = {}, roles = {}, labels = {}, hrefs = {}; let edit = 0, unreadish = 0;
          const generic = /^(チャット|メッセージ|リクエスト|受信|すべて|未読|新しいチャット|検索|戻る|送信|設定|承認|許可|受け入れる|拒否|削除|ブロック|Accept|Decline|Delete|Requests?|Inbox|Chat|Messages?|Send|Back|New chat|Search|Unread|All|情報|もっと見る|More|Block|Report|報告|Ignore|無視|Reply|返信|Message|Start a message|メッセージを入力|Unencrypted message|Encrypted message)$/i;
          const walk = (root) => root.querySelectorAll('*').forEach(e => {
            const t0 = e.getAttribute && e.getAttribute('data-testid'); const t = t0 ? t0.replace(/[0-9]+/g,'#').replace(/UserAvatar-Container-.*/,'UserAvatar-Container-@') : null; if (t) tids[t] = (tids[t]||0)+1;
            const r = e.getAttribute && e.getAttribute('role'); if (r) roles[r] = (roles[r]||0)+1;
            const l = e.getAttribute && (e.getAttribute('aria-label')||''); if (l && generic.test(l.trim())) labels[l.trim()] = (labels[l.trim()]||0)+1;
            if ((e.tagName==='BUTTON'||r==='tab'||r==='button') && e.innerText && generic.test(e.innerText.trim())) labels['text:'+e.innerText.trim()] = (labels['text:'+e.innerText.trim()]||0)+1;
            if (e.tagName==='A' && e.getAttribute('href')) { const h = e.getAttribute('href').replace(/[0-9]+/g,'#').replace(/[A-Za-z0-9_-]{16,}/g,'*'); hrefs[h]=(hrefs[h]||0)+1; }
            if (e.isContentEditable || e.tagName==='TEXTAREA') edit++;
            if (/unread/i.test((e.className && e.className.baseVal===undefined ? e.className : '')||'') ) unreadish++;
            if (e.shadowRoot) walk(e.shadowRoot);
          });
          walk(document);
          const top = o => Object.entries(o).sort((a,b)=>b[1]-a[1]).slice(0,60);
          return {tids: top(tids), roles: top(roles), labels: top(labels), hrefs: top(hrefs).slice(0,20), editable: edit, unreadish};
        }""")

    def goto(self, url, tries=3):
        """ページを開く。X は読み込み中に自分で別のページへ移ることがあり、そのとき最初の読み込みが
        「ERR_ABORTED」で打ち切られるので、少し待ってやり直す。"""
        last = None
        for i in range(tries):
            try:
                res = self.page.goto(url, wait_until="domcontentloaded")
                self.status = res.status if res is not None else 0
                return
            except Exception as e:  # noqa: BLE001
                last = e
                msg = str(e)
                if "ERR_ABORTED" in msg or "interrupted by another navigation" in msg or "frame was detached" in msg:
                    time.sleep(2 + i * 2)
                    try:   # 打ち切られても、目的のページまで来ていればそれでよい
                        if self.page.url.split("?")[0].rstrip("/").startswith(url.split("?")[0].rstrip("/")):
                            return
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                raise
        raise last

    # ------------------------------------------------------------------ 新しいチャット（/i/chat）
    def dm_open_inbox(self, requests=False, other=False):
        """会話の一覧（requests=True ならメッセージリクエスト、other=True ならその中の「その他」）を開く。"""
        p = self.page
        self.goto(CHAT + ("/requests" if requests else ""))
        if self.status == 403:
            raise Blocked("X にチャットの画面を断られました（403）。時間をあけて、また確かめます")
        if requests and other:      # 隠れているリクエスト：「その他」ボタンを押して開く（出ていなければ、隠れたリクエストはない）
            btn = p.locator('[data-testid="dm-message-requests-other-button"]').first
            try:
                btn.wait_for(state="visible", timeout=8000)
            except Exception:  # noqa: BLE001
                return
            btn.click(timeout=15000)
            time.sleep(1)
        sel = ('[data-testid^="dm-message-request-item-"]' if requests else '[data-testid^="dm-conversation-item-"]')
        for i in range(20 if not requests else 12):
            if chat_pin_visible(p):
                raise ChatLocked("チャットの暗証番号が必要です（Discord の管理パネル「🐦 X自動化」→「🔢 チャットの暗証番号」から入れてください）")
            if p.locator(sel).count():     # 一覧の中身が出るまで待つ（右側の「会話を選択」の表示は目印にしない）
                break
            time.sleep(1)
        time.sleep(2)

    def dm_request_keys(self):
        return [t.split("dm-message-request-item-", 1)[1] for t in
                self.page.locator('[data-testid^="dm-message-request-item-"]').evaluate_all("els => els.map(e => e.getAttribute('data-testid'))")]

    def dm_chat_keys(self, limit):
        """会話の一覧の番号（上＝新しい順）。一覧は見えている分しか読み込まれないので、足りなければ下に送って読む（2026-12-07）。"""
        sel = '[data-testid^="dm-conversation-item-"]'
        keys: list = []
        for _ in range(8):
            got = self.page.locator(sel).evaluate_all("els => els.map(e => e.getAttribute('data-testid'))")
            new = [t.split("dm-conversation-item-", 1)[1] for t in got]
            before = len(keys)
            keys += [k for k in new if k not in keys]
            if len(keys) >= limit or len(keys) == before:
                break
            try:
                self.page.locator(sel).last.scroll_into_view_if_needed(timeout=5000)
            except Exception:  # noqa: BLE001
                break
            time.sleep(2)
        return keys[:limit]

    def _last_message(self):
        """開いている会話の最後のメッセージ：(本文, 自分が送ったものか, 自分が一度も送っていないか, 直近8通の流れ, お店から始めた会話か)。"""
        p = self.page
        for _ in range(20):
            if p.locator('[data-testid^="message-text-"]').count():
                break
            time.sleep(1)
        info = p.locator('[data-testid^="message-text-"]').evaluate_all("""els => {
            const list = (els[0] && (els[0].closest('[data-testid=dm-message-list]') || els[0].getRootNode().querySelector('[data-testid=dm-message-list]')));
            const lr = list ? list.getBoundingClientRect() : {left: 0, right: window.innerWidth};
            const mine = e => { const r = e.getBoundingClientRect(); return (r.left - lr.left) > (lr.right - r.right); };
            return els.map(e => ({text: (e.innerText || '').trim(), mine: mine(e)}));
        }""")
        if not info:
            return None
        last = info[-1]
        hist = [{"mine": bool(m["mine"]), "text": m["text"][:300]} for m in info[-8:]]
        started_by_me = bool(info[0]["mine"]) and len(info) < 25   # 会話の最初から見えていて、最初の1通が自分（お店から話しかけた会話）
        return last["text"], bool(last["mine"]), not any(m["mine"] for m in info), hist, started_by_me

    def dm_open_request(self, key):
        item = self.page.locator(f'[data-testid="dm-message-request-item-{key}"]').first
        item.wait_for(state="visible", timeout=15000)
        item.click(timeout=15000)
        self.page.wait_for_selector('[data-testid="dm-message-request-accept-button"]', timeout=20000)
        return self._last_message()

    def dm_peer(self) -> str:
        """開いている会話の相手：「名前（@ユーザー名）」。読み取れなければ空。"""
        p = self.page
        try:
            handle = ""
            for sel in ('[data-testid="dm-message-request-profile-link"]', '[data-testid="dm-conversation-header"] a[href^="/"]',
                        '[data-testid="dm-conversation-header-item"] a[href^="/"]'):
                el = p.locator(sel).first
                if el.count():
                    seg = (el.get_attribute("href") or "").strip("/").split("/")[0]
                    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", seg) and seg not in ("i", "home", "messages", "explore", "notifications", "compose", "settings"):
                        handle = "@" + seg
                        break
            name = ""
            el = p.locator('[data-testid="dm-conversation-username"]').first
            if el.count():
                lines = [x.strip() for x in (el.inner_text() or "").splitlines() if x.strip()]
                name = lines[0][:40] if lines else ""
            if handle and name and handle[1:].lower() not in name.lower():
                return f"{name}（{handle}）"
            return handle or name
        except Exception:  # noqa: BLE001
            return ""

    def dm_accept(self):
        self.page.locator('[data-testid="dm-message-request-accept-button"]').first.click()
        self.page.wait_for_selector('[data-testid="dm-composer-textarea"]', timeout=20000)
        human_pause(1, 2)

    def dm_open_chat(self, key):
        item = self.page.locator(f'[data-testid="dm-conversation-item-{key}"]')
        rows = self.page.locator('[data-testid^="dm-conversation-item-"]')
        if not item.count():   # 一覧は見えている分しか作られない：いちど一番上に戻してから、下に送りながら探す
            try:
                rows.first.scroll_into_view_if_needed(timeout=5000)
                time.sleep(1.5)
            except Exception:  # noqa: BLE001
                pass
        for _ in range(10):
            if item.count():
                break
            try:
                rows.last.scroll_into_view_if_needed(timeout=5000)
            except Exception:  # noqa: BLE001
                break
            time.sleep(2)
        if not item.count():
            raise RuntimeError("会話が一覧に見つかりませんでした")
        item.first.click()
        self.page.wait_for_selector('[data-testid="dm-composer-textarea"]', timeout=20000)
        human_pause(1, 2)
        return self._last_message()

    def dm_reply(self, text, dry):
        text = _swap(text)
        p = self.page
        box = p.locator('[data-testid="dm-composer-textarea"]').first
        box.click()
        human_pause()
        lines = (text or "").split("\n")
        for i, line in enumerate(lines):
            if line:
                p.keyboard.insert_text(line)
            if i < len(lines) - 1:
                p.keyboard.press("Shift+Enter")   # 改行（Enter だけだと送信される）
        human_pause()
        if dry:
            shot = self.shot("dm-dry")
            p.keyboard.press("Control+A")
            p.keyboard.press("Delete")
            return shot
        p.keyboard.press("Enter")
        time.sleep(2.5)
        left = (box.inner_text() or "").strip()
        if left:
            raise RuntimeError("返信を送れたことを確認できませんでした（入力欄に文字が残っています）")
        return self.shot("dm")

    # ------------------------------------------------------------------ 投稿の一覧を読む（メンション・自分の投稿・検索。読むだけ・2026-12-07）
    def my_handle(self) -> str:
        """自分のユーザー名（@ なし）。ログインの印（twid）のユーザー番号 → プロフィールの表示から読む。"""
        import urllib.parse
        cached = store.get("my_handle") or ""
        if cached:
            return cached
        twid = next((c["value"] for c in self.ctx.cookies("https://x.com") if c["name"] == "twid"), "")
        uid = urllib.parse.unquote(twid).split("=")[-1]
        if not uid.isdigit():
            return ""
        self.goto(f"https://x.com/i/user/{uid}")
        for _ in range(15):
            h = self.page.evaluate("""() => { const e=document.querySelector('[data-testid=UserName]');
                const m=(e && e.innerText.match(/@([A-Za-z0-9_]{1,15})/)) || location.pathname.match(/^\\/(?!i$|home$)([A-Za-z0-9_]{1,15})$/); return m ? m[1] : null }""")
            if h:
                store.put("my_handle", h)
                return h
            time.sleep(1)
        return ""

    def read_articles(self, url, limit=20, scrolls=0, wait=8):
        """ページの投稿を読む：[{id, author, text, time, pinned, views, likes, replies, reposts, bookmarks}]（新しい順・重なりなし）。"""
        self.goto(url)
        for _ in range(wait):
            if self.page.locator("article").count():
                break
            time.sleep(1)
        time.sleep(2)
        seen, out = set(), []
        for i in range(scrolls + 1):
            rows = fill_time(self.page.evaluate(ARTICLE_JS))
            for r in rows:
                if r["id"] and r["id"] not in seen:
                    seen.add(r["id"])
                    label = r.pop("label") or ""
                    r["has_views"] = has_views(label)
                    r.update(parse_metrics(label))
                    out.append(r)
            if len(out) >= limit or i == scrolls:
                break
            self.page.evaluate("window.scrollBy(0, 2500)")   # スマホ版（WebKit・タッチ）ではマウスのホイールが使えない
            time.sleep(2.5)
        return out[:limit]

    def mentions(self, limit=20):
        return self.read_articles("https://x.com/notifications/mentions", limit)

    def my_posts(self, handle, limit=40):
        return [r for r in self.read_articles(f"https://x.com/{handle}", limit, scrolls=8) if r["author"].lower() == handle.lower()]

    def post_views(self, handle, tweet_id):
        """1 つの投稿を開いて、数字を読む（一覧に表示の数が出ない画面のとき）。読めなければ None。"""
        self.goto(f"https://x.com/{handle}/status/{tweet_id}")
        for _ in range(12):
            for r in self.page.evaluate(ARTICLE_JS):
                if r["id"] == str(tweet_id) and has_views(r["label"]):
                    return parse_metrics(r["label"])
            time.sleep(1)
        return None

    # ------------------------------------------------------------------ プロフィールのリンク
    def profile_link(self, handle) -> str:
        """プロフィールに出ているリンク（表示の文字。無ければ空）。投稿の中のリンクは見ない。"""
        self.goto(f"https://x.com/{handle}")
        for _ in range(12):
            got = self.page.evaluate("""() => { const e = document.querySelector('[data-testid=UserUrl]')
                  || [...document.querySelectorAll('a[href^="https://t.co/"]')].find(a => !a.closest('article'));
                return {link: e ? (e.innerText || '').trim() : '', ready: !!document.querySelector('article, [data-testid=UserName], a[href="/settings/profile"]')}; }""")
            if got["link"]:
                return got["link"]
            if got["ready"]:
                time.sleep(2)
                got["ready"] = False
            time.sleep(1)
        return ""

    def set_profile_link(self, url, dry=False) -> str:
        """プロフィール編集のリンクの欄だけを書きかえて保存する。名前・自己紹介などは触らない（変わっていたら保存しない）。前のリンクを返す。"""
        p = self.page
        self.goto("https://x.com/settings/profile")
        box = p.wait_for_selector('[role="dialog"] input[name="url"]', timeout=25000)
        human_pause(1, 2)
        read = """() => { const d = document.querySelector('[role=dialog]'); return ['name', 'description', 'location'].map(n => (d.querySelector(`[name=${n}]`) || {}).value ?? null); }"""
        old, before = box.input_value(), p.evaluate(read)
        if not (before[0] or "").strip():
            raise RuntimeError("プロフィール編集の画面を読めませんでした（名前が空）")
        box.fill(url)
        human_pause()
        save = p.locator('[data-testid="Profile_Save_Button"]')
        save = save.first if save.count() else p.locator('[role="dialog"] button').filter(has_text=SAVE_WORDS).last
        if p.evaluate(read) != before or box.input_value() != url or not save.is_enabled():
            raise RuntimeError("プロフィールのリンクを書きかえられませんでした（保存していません）")
        if dry:
            box.fill(old)
            return old
        save.click()
        for _ in range(20):
            if not p.query_selector('[role="dialog"] input[name="url"]'):
                break
            time.sleep(1)
        else:
            self.shot("profile-fail")
            raise RuntimeError("プロフィールの保存が終わりませんでした")
        human_pause(1, 2)
        return old

    def search_from_ids(self, handle):
        return [r["id"] for r in self.read_articles(f"https://x.com/search?q=from%3A{handle}&f=live", 30, scrolls=1)]

    def search_works(self) -> bool:
        """X の検索そのものが動いているか（ふつうの言葉で1件も出なければ、検索が止まっている・制限中とみなす）。"""
        return len(self.read_articles("https://x.com/search?q=%E3%81%AB%E3%82%83%E3%82%93%E3%81%93%E5%A4%A7%E6%88%A6%E4%BA%89&f=live", 5)) > 0

    def user_search_hit(self, handle) -> bool:
        for attempt in range(2):   # 読み込みが遅いだけで「出ない」としないよう、1回やり直す
            self.goto(f"https://x.com/search?q=%40{handle}&f=user")
            for _ in range(12):
                if self.page.locator('[data-testid=UserCell], button[aria-label^="Follow @"], button[aria-label*="さんをフォロー"]').count():
                    break
                time.sleep(1)
            time.sleep(1)
            if self.page.evaluate("""h => [...document.querySelectorAll('a[href^="/"]')].filter(a => !a.closest('nav, header[role=banner]'))
                    .some(a => a.getAttribute('href').toLowerCase() === '/' + h.toLowerCase())""", handle):
                return True
        return False

    def account_banner(self) -> str:
        """ホームに出る、アカウントの制限・ロック・凍結の表示（無ければ空）。
        タイムラインの投稿（article）の文字は除く（他人の投稿の「restricted」などで、まちがって止めないように・2026-12-07）。"""
        self.goto(HOME)
        time.sleep(5)
        body = self.page.evaluate("""() => { const c = document.body.cloneNode(true);
            c.querySelectorAll('article, [data-testid=cellInnerDiv], [data-testid=tweetText]').forEach(e => e.remove());
            return c.innerText || ''; }""") or ""
        for k in ("アカウントはロックされています", "アカウントが凍結", "Your account is locked", "Your account is suspended",
                  "一時的に制限", "temporarily limited", "restricted", "機能が制限"):
            if k in body:
                return k
        return ""

    def thread_check(self, author, tweet_id, me) -> dict:
        """その投稿のスレッドを開いて確かめる（読むだけ）：
        found＝投稿がある／parent_mine＝すぐ上（返信先）が自分の投稿／replied＝その下に自分の返事がもうある（人が手で返した分も）。"""
        p = self.page
        self.goto(f"https://x.com/{author}/status/{tweet_id}")
        info = []
        for _ in range(15):
            info = fill_time(p.evaluate(ARTICLE_JS))
            if any(a["id"] == str(tweet_id) for a in info):
                break
            time.sleep(1)
        time.sleep(2)
        info = p.evaluate(ARTICLE_JS)   # 返事（下の投稿）も読み込まれてから
        idx = next((i for i, a in enumerate(info) if a["id"] == str(tweet_id)), -1)
        if idx < 0:
            return {"found": False, "parent_mine": False, "replied": False}
        meL = (me or "").lower()
        return {"found": True, "parent_mine": idx > 0 and info[idx - 1]["author"].lower() == meL,
                "replied": any(a["author"].lower() == meL for a in info[idx + 1:])}

    def reply_to(self, author, tweet_id, text, dry):
        """その投稿に返信する（返信ボタン → 入力 → 投稿）。dry なら入力まで。戻り値は画面の記録。"""
        text = _swap(text)
        p = self.page
        self.goto(f"https://x.com/{author}/status/{tweet_id}")
        art = None
        for _ in range(15):
            arts = p.locator("article")
            for i in range(arts.count()):
                a = arts.nth(i)
                if a.locator(f'a[href$="/status/{tweet_id}"]').count():
                    art = a
                    break
            if art is not None:
                break
            time.sleep(1)
        if art is None:
            raise RuntimeError("返信する投稿が見つかりませんでした（消された可能性）")
        if p.locator('[data-testid=sheetDialog]').count():
            p.keyboard.press("Escape")
            time.sleep(1)
        art.locator('[data-testid=reply], button[aria-label$="Reply"], button[aria-label$="返信"], button[aria-label$="返信する"]').first.click(timeout=15000)
        box = p.wait_for_selector(SEL["compose_text"], timeout=20000)
        box.click()
        human_pause()
        p.keyboard.insert_text(text)
        human_pause()
        if dry:
            shot = self.shot("reply-dry")
            p.keyboard.press("Escape")
            return shot
        self._send("返信")
        return self.shot("reply")

    def snapshot(self):
        """画面の確認用：ホーム・投稿画面・DM画面の記録を撮る（何も送らない）。"""
        shots = []
        for name, url in (("home", HOME), ("compose", COMPOSE), ("messages", MESSAGES)):
            try:
                self.page.goto(url, wait_until="domcontentloaded")
                human_pause(3, 4)
                shots.append(self.shot("check-" + name))
            except Exception:
                pass
        return [s for s in shots if s]
