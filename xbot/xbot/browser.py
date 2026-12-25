"""Playwright で X の画面を操作する部分。X の画面の作りが変わったら、ここの SEL を直す。

2026-12-20 に X のスマホ版の画面が新しくなり、部品の名前（data-testid）がほぼ全部なくなった。前の名前も残し、
新しい画面は 行き先（href）・入力欄・ボタンの文字（日本語と英語）で見分ける（どちらの画面が出ても動く）。

2026-12-25：ブラウザは 1 つだけ（WebKit・iPhone の画面）。どのページも、開いたら page_state() で見分ける。
投稿のボタンを押したあとは、何が起きても「分からない」（Unsure）と伝え、ここでは押し直さない。"""
import os
import random
import re
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from . import health, logic, store

SEL = {
    "logged_in": '[data-testid="SideNav_NewTweet_Button"], [data-testid="AppTabBar_Home_Link"], [data-testid="SideNav_AccountSwitcher_Button"], '
                 'a[href="/notifications"]',      # 通知の入口は、ログインしているときだけ出る
    "login_link": 'a[href="/login"], a[href^="/i/flow/login"], a[href^="/i/flow/signup"], [data-testid="loginButton"], '
                  'input[autocomplete~="username"], input[type="password"]',      # ログインしていないときだけ出る物
    "compose_text": '[data-testid="tweetTextarea_0"], [role="dialog"] textarea[placeholder]',
    "file_input": 'input[data-testid="fileInput"]',
    "post_button": '[data-testid="tweetButton"]',
    "toast": '[data-testid="toast"], [role="alert"], [role="status"], [aria-live="assertive"], [aria-live="polite"]',
    "chat": '[data-testid="pin-code-input-container"], [data-testid^="dm-"]',
    "profile": 'article, [data-testid="UserName"], a[href="/settings/profile"]',
    "profile_edit": '[role="dialog"] input[name="url"]',
}
SEND_WORDS = re.compile(r"^\s*(Post|Post all|Reply|ポストする|ポスト|投稿|投稿する|すべてポスト|返信|返信する)\s*$")
SAVE_WORDS = re.compile(r"^\s*(Save|保存|保存する)\s*$")
HOME = "https://x.com/home"
COMPOSE = "https://x.com/compose/post"
MESSAGES = "https://x.com/messages"
CHAT = "https://x.com/i/chat"
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/18.5 Mobile/15E148 Safari/604.1")

PROFILE_LOCK = threading.Lock()   # 同じプロフィールを2つのブラウザで同時に開かない
LOCK_WAIT = 90        # ほかの処理がブラウザを使い終わるのを待つ秒数
CLOSE_WAIT = 20       # 閉じるのにこれより長くかかったら、起動した子を止めて切り上げる
PAGE_WAIT = 25        # ページの部品が出るのを待つ秒数
CONFIRM_WAIT = 30     # 押したあと、出た印を待つ秒数
_using = {"since": 0.0, "driver": None}


def user_agent() -> str:
    """いまの iPhone の画面の設定のまま（設定 ua は、iPhone のものだけ使う。前の設定 engine・network は、残っていても見ない）。"""
    ua = str(store.get("ua") or "")
    return ua if "iPhone" in ua else IPHONE_UA


# ---------------------------------------------------------------------- 状態と例外
class PageState:
    """開いたページの見分け。"""
    OK, LOGGED_OUT, LOCKED, LAYOUT, BLOCKED, NETWORK, UNKNOWN = "OK", "LOGGED_OUT", "LOCKED", "LAYOUT", "BLOCKED", "NETWORK", "UNKNOWN"


class ChatLocked(Exception):
    pass


class NotLoggedIn(Exception):
    pass


class LayoutChanged(NotLoggedIn):
    """ログインは残っているのに、いつもの部品が見つからない（X が画面の作りを変えた）。ログインし直しても直らない。"""


class AccountLocked(Exception):
    """アカウントがロック・凍結されている。人が X を開いて直すまで、何もしない。"""


class Blocked(Exception):
    """X の入口で断られた（403）。続けて開くと長引くので、間をあける（すり抜ける細工はしない）。"""


class BrowserMissing(Exception):
    """ブラウザの本体が無い。入れ直すまで直らない。"""


class Canceled(Exception):
    """送るボタンを押す前に、やめた（取り消し・一時停止など）。何も出ていない。"""


class Unsure(Exception):
    """送るボタンを押したが、出たかどうか分からない。自動で押し直してはいけない。shot は、そのときの画面の記録。
    refused＝X が受けつけなかったと分かっている（続くなら、投稿を休む）。"""
    shot = None

    def __init__(self, msg="", refused=False):
        super().__init__(msg)
        self.refused = bool(refused)


# ---------------------------------------------------------------------- 画面を読む小さな JS
# 投稿（article）を読む：番号・書いた人・本文・時刻・固定か・数字の文（aria-label）。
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

# 画面の部品の置き場：ふつうの場所と、影の部品（shadow DOM）の中。X のチャットは影の中にあり、document.querySelector では見つからない
ROOTS_JS = """
  const roots = () => { const out = [document]; for (let i = 0; i < out.length; i++) for (const e of out[i].querySelectorAll('*')) if (e.shadowRoot) out.push(e.shadowRoot); return out; };"""
# 画面に見えている文字だけを読む。ほかの人が書いた文（投稿・DM）と、画面に出ない文字（script など）は入れない
_SEEN_JS = ROOTS_JS + """
  const seen = e => { const r = e.getBoundingClientRect(), c = getComputedStyle(e); return r.width > 0 && r.height > 0 && c.visibility !== 'hidden' && c.display !== 'none'; };
  const any = (s, rs = [document]) => !!s && rs.some(r => [...r.querySelectorAll(s)].some(seen));
  const words = (rs = [document]) => { const out = [], skip = 'article, [data-testid=cellInnerDiv], [data-testid=tweetText], [data-testid^="dm-"], a[href*="/status/"], '
      + 'script, style, noscript, template, textarea, [contenteditable=true]';
    let n, len = 0;
    for (const r of rs) { const w = document.createTreeWalker(r === document ? document.body || document : r, NodeFilter.SHOW_TEXT);
    while (len < 20000 && (n = w.nextNode())) { const t = n.data.trim(), e = n.parentElement; if (!t || !e || e.closest(skip) || !seen(e)) continue; out.push(t); len += t.length; } }
    return out.join('\\n'); };"""
LOOK_JS = "q => {" + _SEEN_JS + """
  const rs = q.deep ? roots() : [document];
  return {nav: any(q.nav), need: any(q.need, rs), posts: any('article'), login: any(q.login), title: document.title || '', words: words(rs)}; }"""
AFTER_JS = "q => {" + _SEEN_JS + """
  const live = [...document.querySelectorAll(q.toast)].filter(e => seen(e) && !e.closest('article') && !e.querySelector('article'));
  return {box: any(q.box), nav: any(q.nav) || any('article'), login: any(q.login), path: location.pathname,
          toasts: live.map(e => ({text: (e.innerText || '').trim().slice(0, 300), links: [...e.querySelectorAll('a[href*="/status/"]')].map(a => a.getAttribute('href'))}))}; }"""
MEDIA_JS = "() => {" + _SEEN_JS + """
  const d = [...document.querySelectorAll('[role=dialog]')].pop() || document, old = document.querySelector('[data-testid=attachments]');
  // 280 字分をこえると出る、文字数の輪（"346 of 25,000 characters"）も progressbar。画像の途中と見まちがえない
  const count = e => { const l = (e.getAttribute('aria-label') || '').trim(); return /characters|文字/i.test(l) || /^[\\d,]+\\s/.test(l); };
  const shown = e => seen(e) && getComputedStyle(e).opacity !== '0';
  return {imgs: new Set([...(old || d).querySelectorAll(old ? 'img' : 'img[src^="blob:"]')].map(i => i.src)).size,
          busy: [...d.querySelectorAll('[role=progressbar], progress')].filter(e => !count(e)).map(e => (e.getAttribute('aria-label') || '?').slice(-40)),
          failed: [...d.querySelectorAll('button[aria-label^="Retry"], button[aria-label^="再試行"]')].filter(shown).length}; }"""

BLOCK_TITLE = re.compile(r"just a moment|attention required|access denied|しばらくお待ちください", re.I)
RETRY_TEXT = re.compile(r"something went wrong|try reloading|問題が発生しました|やりなおして|やり直して|読み込めません|インターネット接続", re.I)
GONE_TEXT = re.compile(r"doesn.t exist|been deleted|unavailable|存在しません|削除されました|表示できません", re.I)
INBOX_TEXT = re.compile(r"(?:メッセージ|チャット|会話|リクエスト)[はが]?(?:まだ)?ありません|受信トレイ|welcome to your inbox|no (?:messages|requests)|nothing to see", re.I)
# 自分のアカウントが止められた時の文（1 語ではなく、決まった文で当てる）
LOCK_TEXT = re.compile(r"(?:お使いの|あなたの|ご利用の)アカウント[はが][^。\n]{0,20}(?:ロック|凍結)|アカウント[はが](?:一時的に)?(?:ロック|凍結)されて(?:います|いる)"
                       r"|your account (?:is|has been) (?:temporarily |permanently )?(?:locked|suspended)", re.I)
LIMIT_TEXT = re.compile(r"アカウント[^。\n]{0,20}(?:一時的に)?制限されて(?:います|いる)|アカウント[^。\n]{0,12}機能[^。\n]{0,16}制限"
                        r"|your account[^.\n]{0,40}(?:temporarily )?(?:limited|restricted)|account features[^.\n]{0,30}(?:limited|restricted)", re.I)
SENT_TEXT = re.compile(r"(?:ポスト|投稿|返信)[^。\n]{0,6}(?:送信|投稿|公開)(?:しました|されました)|(?:ポスト|投稿|返信)しました|(?:your )?(?:post|reply) (?:was|has been) sent|(?:post|reply) sent", re.I)
FAIL_TEXT = re.compile(r"できません|失敗|問題が発生|エラー|もう一度|すでに|上限|went wrong|try again|already|couldn.t|can.t|unable|error|limit|failed", re.I)
REFUSED_TEXT = re.compile(r"制限|上限|limit|restricted", re.I)      # 押したあとの失敗の帯のうち、アカウントの制限の知らせ
SAME_TEXT = re.compile(r"duplicate|already said|重複|すでに(?:投稿|ポスト)", re.I)      # 同じ文だから断られただけ（その 1 件のことなので、投稿全体は休まない）
# 投稿を作る通信（応答に、いま出た投稿の番号が入る）
CREATE_URL = re.compile(r"/(?:create_?(?:note_?)?(?:tweet|post)\w*|statuses/update(?:\.json)?|2/tweets)/?(?:\?|$)", re.I)


# ---------------------------------------------------------------------- 読んだ物を整える（ブラウザを使わない）
def fill_time(rows: list) -> list:
    """時刻の無い投稿に、番号（snowflake）から計算した時刻を入れる。"""
    for r in rows:
        if r.get("id") and not r.get("time"):
            r["time"] = datetime.fromtimestamp(logic.tweet_time(r["id"]), timezone.utc).isoformat()
    return rows


_METRIC_WORDS = {"views": ("view", "表示"), "likes": ("like", "いいね"), "replies": ("repl", "返信"),
                 "reposts": ("repost", "リポスト"), "bookmarks": ("bookmark", "ブックマーク")}


def parse_metrics(label: str) -> dict:
    """「1 like, Liked, 518 views」「返信 2件、いいね 5件、表示 1,234件」などから数字を読む。読めないものは None（0 とまちがえない）。"""
    out = {k: None for k in _METRIC_WORDS}
    for part in re.split(r",\s+|、", label or ""):   # 項目の区切り（数字の中の「1,234」のカンマでは切らない）
        num = re.search(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*((?:[万億KkMm])(?![A-Za-z]))?", part)
        if not num:
            continue
        n = float(num.group(1).replace(",", ""))
        n *= {"万": 1e4, "億": 1e8, "K": 1e3, "M": 1e6}.get((num.group(2) or "").upper(), 1)
        low = part.lower()
        for key, words in _METRIC_WORDS.items():
            if any(w in low for w in words):
                out[key] = round(n)
                break
    return out


def has_views(label: str) -> bool:
    """表示の数が読めるか（新しい画面の一覧には、表示の数が出ない）。"""
    return parse_metrics(label)["views"] is not None


def _swap(text):
    """送る直前に、招待リンクの一時差し替え（設定 invite_override・期限つき）を効かせる。失敗しても元の文で送る。"""
    try:
        return logic.swap_invite(text, store.get("invite_override"), time.time())
    except Exception:  # noqa: BLE001
        return text


def _plain(text) -> str:
    """入れた文と読み返した文を比べる形（空白・改行・見えない文字の違いは許す）。"""
    return re.sub(r"[\s\u200b-\u200f\u2060\ufe0e\ufe0f\ufeff]+", "", unicodedata.normalize("NFC", text or ""))


_LINK = re.compile(r"(?:https?://)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:/[!-~…]*)?")


def text_key(text) -> str:
    """一覧の投稿と比べる形：リンク・絵文字・記号・空白を除いた、文字と数字だけ（一覧では、リンクは縮み、絵文字は絵になる）。"""
    t = _LINK.sub(" ", re.sub(r"[0-9#*]\ufe0f?\u20e3", "", text or ""))
    return unicodedata.normalize("NFKC", "".join(c for c in unicodedata.normalize("NFC", t) if unicodedata.category(c)[0] in "LN")).casefold()


def same_text(mine, shown) -> bool:
    """文の先頭（40 字）で、同じ投稿かを見る。一覧の文は「さらに表示」で切れていることがある。"""
    a, b = text_key(mine), text_key(shown)
    n = min(len(a), len(b), 40)
    return a == b or (a[:n] == b[:n] and (n == 40 or (n >= 15 and len(b) < len(a))))


def fresh_id(value, around, slack=300):
    """いま作られた投稿の番号なら、その番号（文字）。人の番号や、前からある投稿の番号は None。"""
    v = str(value or "")
    return v if re.fullmatch(r"[0-9]{15,20}", v) and abs(logic.tweet_time(v) - around) <= slack else None


def created_id(data, around):
    """投稿を作る通信の応答（JSON）から、いま出た投稿の番号を探す（入れ物の形が変わっても読めるように、番号の時刻で見分ける）。"""
    todo = [data]
    while todo:
        x = todo.pop(0)
        if isinstance(x, dict):
            for k in ("rest_id", "id_str", "id"):
                got = fresh_id(x.get(k), around) if isinstance(x.get(k), (str, int)) else None
                if got:
                    return got
            todo += x.values()
        elif isinstance(x, list):
            todo += x
    return None


def human_pause(a=0.6, b=1.8):
    time.sleep(random.uniform(a, b))


def _first_line(e) -> str:
    return (str(e).splitlines() or [""])[0][:160]


def _note(level, msg) -> None:
    """記録する。台帳に書けなくても、いまの仕事の結果は変えない。"""
    try:
        store.log(level, "browser", msg)
    except Exception:  # noqa: BLE001
        pass


def _kill_tree(pid) -> None:
    """この常駐が起動した pid と、その子だけを止める（ほかのブラウザには触らない）。"""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
        pairs = [tuple(int(v) for v in line.split()) for line in out.splitlines() if line.strip()]
        if (pid, os.getpid()) not in pairs:
            return
        tree = [pid]
        for p in tree:
            tree += [c for c, parent in pairs if parent == p]
        for p in reversed(tree):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        _note("warn", f"固まったブラウザを止められませんでした（{type(e).__name__}）")


def kill_running() -> None:
    """いま開いているブラウザを、外から止める（固まった作業を例外で終わらせ、後始末をさせるため）。"""
    if _using["driver"]:
        _kill_tree(_using["driver"])


class Browser:
    """使うときだけ起動して、終わったら閉じる（メモリを使いっぱなしにしない）。"""
    status = 0            # 最後に開いたページの応答（403＝断られた）
    target = ""           # 最後に開こうとしたページ
    refused = 0           # 断られた応答（403・429）。このブラウザでは、もう開かない
    trouble = ""          # つながらなかったわけ
    ctx = page = _pw = _driver = None

    # ------------------------------------------------------------------ 開け閉め
    def __enter__(self):
        if not PROFILE_LOCK.acquire(timeout=LOCK_WAIT):
            mins = int((time.time() - _using["since"]) // 60)
            raise RuntimeError(f"ほかの処理がブラウザを使っています（{mins}分前から）。1〜2分待ってからもう一度お試しください。")
        _using["since"] = time.time()
        try:
            self._open()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *exc):
        self._close()

    def _open(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise BrowserMissing("ブラウザを動かす部品（Playwright）がありません。入れ直しが要ります") from e
        maker = sync_playwright()
        self._pw = maker.start()
        try:
            self._driver = maker._client._transport._proc.pid      # 閉じるときに固まったら、この子だけを止める
        except AttributeError:
            self._driver = None
        _using["driver"] = self._driver
        if not os.path.exists(self._pw.webkit.executable_path):
            raise BrowserMissing("ブラウザの本体（WebKit）がありません。入れ直しが要ります")
        prof = store.PROFILE_DIR + "-iphone"
        os.makedirs(prof, mode=0o700, exist_ok=True)
        os.chmod(prof, 0o700)
        try:
            self.ctx = self._pw.webkit.launch_persistent_context(
                prof, headless=True, user_agent=user_agent(), locale="ja-JP", timezone_id="Asia/Tokyo",
                viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True)
        except Exception as e:
            if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                raise BrowserMissing("ブラウザの本体（WebKit）がありません。入れ直しが要ります") from e
            raise
        self.ctx.set_default_timeout(30000)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.on("response", self._on_response)

    def _close(self):
        """閉じる。途中で何が起きても、ロックは必ず外す。閉じるときの失敗は、仕事の結果を変えない（記録だけ）。"""
        guard = threading.Timer(CLOSE_WAIT, _kill_tree, (self._driver,)) if self._driver else None
        if guard:
            guard.daemon = True
            guard.start()
        try:
            for part, name in ((self.ctx, "close"), (self._pw, "stop")):
                if part is None:
                    continue
                try:
                    getattr(part, name)()
                except Exception as e:  # noqa: BLE001
                    _note("warn", f"ブラウザを閉じるときにつまずきました（{type(e).__name__}）")
        finally:
            if guard:
                guard.cancel()
            self.ctx = self.page = self._pw = self._driver = _using["driver"] = None
            PROFILE_LOCK.release()

    def _on_response(self, r):
        """ページ本体の応答の番号を覚える（X が自分で別のページへ移ったときも）。"""
        try:
            if r.request.is_navigation_request() and r.frame == self.page.main_frame:
                self._saw(r.status)
        except Exception:  # noqa: BLE001
            pass

    def _saw(self, status):
        self.status = status
        if status in (403, 429):
            self.refused = status

    # ------------------------------------------------------------------ 共通
    def shot(self, name):
        fn = f"{int(time.time())}-{name}.png"
        try:
            os.makedirs(store.SHOT_DIR, exist_ok=True)
            self.page.screenshot(path=os.path.join(store.SHOT_DIR, fn))
            files = sorted(os.listdir(store.SHOT_DIR))
        except Exception:  # noqa: BLE001
            return None
        for old in files[:-60]:   # 画面の記録は新しい60枚だけ残す
            try:
                os.remove(os.path.join(store.SHOT_DIR, old))
            except OSError:
                pass
        return fn

    def goto(self, url, tries=3):
        """ページを開く。X は読み込み中に自分で別のページへ移ることがあり、そのとき最初の読み込みが
        打ち切られるので、少し待ってやり直す。断られた（403）あとは、同じブラウザではもう開かない。"""
        if self.refused:
            raise Blocked(self._refused_text())
        self.target, self.status, self.trouble = url, 0, ""
        for i in range(tries):
            try:
                res = self.page.goto(url, wait_until="domcontentloaded")
                if res is not None:
                    self._saw(res.status)
                self.trouble = ""
                return
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                self.trouble = f"X につながりませんでした（{_first_line(e)}）"
                if not ("ERR_ABORTED" in msg or "interrupted by another navigation" in msg or "frame was detached" in msg):
                    raise RuntimeError(self.trouble) from e
                time.sleep(2 + i * 2)
                try:   # 打ち切られても、目的のページまで来ていればそれでよい
                    here = self.page.url.split("?")[0].rstrip("/").startswith(url.split("?")[0].rstrip("/"))
                except Exception:  # noqa: BLE001
                    here = False
                if here or self.refused:
                    self.trouble = ""
                    return
        raise RuntimeError(self.trouble)

    def _refused_text(self) -> str:
        return f"X にアクセスを断られました（{self.refused}）"

    @staticmethod
    def _entrance(url):
        """そのページで「これが見えていれば正常」という部品と、画面の名前。"""
        path = urlsplit(url).path.rstrip("/")
        if path == "/compose/post":
            return SEL["compose_text"], "投稿の画面"
        if path.startswith(("/i/chat", "/messages")):
            return SEL["chat"], "チャットの画面"
        if path == "/settings/profile":
            return SEL["profile_edit"], "プロフィール編集の画面"
        if re.fullmatch(r"/[A-Za-z0-9_]{1,15}", path) and path not in ("/home", "/explore", "/notifications", "/search"):
            return SEL["profile"], "プロフィールの画面"
        return "", {"/home": "ホームの画面", "/search": "検索の画面"}.get(path, "通知の画面" if path.startswith("/notifications") else "X の画面")

    def page_state(self, wait=None):
        """いま開いているページの見分け：(PageState のどれか, わけ)。部品が出るまで待つ。どの入口も、開いたあとはこれで見る。"""
        need, name = self._entrance(self.target or self.page.url)
        end, out_since, d, url = time.time() + (PAGE_WAIT if wait is None else wait), 0.0, None, ""
        while True:
            if self.refused:
                return PageState.BLOCKED, self._refused_text()
            if self.trouble:
                return PageState.NETWORK, self.trouble
            if self.status >= 500:
                return PageState.NETWORK, f"X がうまく動いていません（応答 {self.status}）"
            try:
                url = self.page.url
                d = self.page.evaluate(LOOK_JS, {"nav": SEL["logged_in"], "need": need, "login": SEL["login_link"], "deep": need == SEL["chat"]})
            except Exception:  # noqa: BLE001  移っている途中は読めない → もう一度
                d = None
            if d:
                path = urlsplit(url).path
                if BLOCK_TITLE.search(d["title"]) and not d["nav"]:
                    return PageState.BLOCKED, "X の入口で止められました（確かめの画面）"
                locked = LOCK_TEXT.search(d["words"]) if name in ("ホームの画面", "投稿の画面") else None      # ほかの画面には、人が書いた文が混ざる
                if path.startswith("/account/access") or locked:
                    return PageState.LOCKED, "X のアカウントがロック・凍結されています。X アプリを開いて確かめてください"
                if path.startswith(("/i/flow/login", "/i/flow/signup", "/i/jf/onboarding", "/login", "/logout")):
                    return PageState.LOGGED_OUT, self._logged_out_text()
                signed = d["nav"] or self.signed_in_cookie()
                if d["login"] and not d["nav"]:      # 「ログイン」の入口が出たまま（読みこみの一瞬は数えない）
                    out_since = out_since or time.time()
                    if time.time() - out_since >= 2:
                        return PageState.LOGGED_OUT, self._logged_out_text()
                elif signed and (d["need"] or (not need and (d["nav"] or d["posts"])) or ("/status/" in path and GONE_TEXT.search(d["words"]))
                                 or (need == SEL["chat"] and INBOX_TEXT.search(d["words"]))):
                    return PageState.OK, name
            if time.time() >= end:
                break
            time.sleep(0.5)
        if not d or not url.startswith("https://x.com"):
            return PageState.UNKNOWN, f"{name}を読めませんでした"
        if not signed:
            return PageState.LOGGED_OUT, self._logged_out_text()
        if RETRY_TEXT.search(d["words"]):
            return PageState.NETWORK, f"{name}に、X の「問題が発生しました」が出ています"
        if not d["words"].strip() and not d["nav"]:
            return PageState.UNKNOWN, f"{name}が空のままでした"
        return PageState.LAYOUT, f"X の画面の作りが変わったようです（{name}・ログインは残っています）。ボットの直しが要ります"

    @staticmethod
    def _logged_out_text():
        return "Xにログインしていません（Discord の「🔑 ログイン」から入ってください）"

    def check(self, wait=None):
        """いま開いたページが正常かを確かめ、だめなら、わけに合った例外にする。"""
        self._raise(*self.page_state(wait))

    def _raise(self, state, why):
        if state == PageState.OK:
            return
        if state in (PageState.LAYOUT, PageState.UNKNOWN):
            self.shot("layout")
        raise {PageState.LOGGED_OUT: NotLoggedIn, PageState.LOCKED: AccountLocked, PageState.LAYOUT: LayoutChanged,
               PageState.BLOCKED: Blocked}.get(state, RuntimeError)(why)

    def open(self, url):
        """ページを開いて、正常かまで確かめる。"""
        self.goto(url)
        self.check()

    def require_login(self):
        self.open(HOME)

    def logged_in(self) -> bool:
        """ホームが正常に開けたか。わけ（断られた・画面の変わり目 など）が要るときは require_login を使う。"""
        try:
            self.require_login()
            return True
        except Exception:  # noqa: BLE001
            return False

    def signed_in_cookie(self) -> bool:
        try:
            return any(c["name"] == "auth_token" and c.get("value") for c in self.ctx.cookies("https://x.com"))
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ 文の入力（投稿・返信・DM で共通）
    def fill_text(self, box, text, by_line=False):
        """入力欄に文を入れる。前に残った文は消してから入れ、入ったことを読み返す（空白や改行の違いは許す）。違う文が入ったら送らない。
        by_line＝改行を Shift+Enter で入れる（Enter だけだと送信される欄。チャット用）。"""
        keys = self.page.keyboard
        text = (text or "").replace("\r\n", "\n")
        want = _plain(text)
        for _ in range(2):      # 候補の一覧などでまれに文が変わる：1 回だけ入れ直す
            try:
                box.click(timeout=5000)
            except Exception:  # noqa: BLE001  前の文の候補の一覧が、欄にかぶさっているとき
                box.focus()
            if self._typed(box):
                keys.press("ControlOrMeta+a")
                keys.press("Backspace")
                if self._typed(box):
                    raise RuntimeError("入力欄に残っていた前の文を消せませんでした")
            for i, line in enumerate(text.split("\n") if by_line else [text]):
                if i:
                    keys.press("Shift+Enter")
                if line:
                    keys.insert_text(line)
            if self._typed(box) == want:
                return
            time.sleep(0.5)      # 画面の書きかえが遅れているだけのことがある
            if self._typed(box) == want:
                return
        raise RuntimeError("文が、そのまま入りませんでした（送っていません）")

    @staticmethod
    def _typed(box) -> str:
        """いま入力欄に入っている文（比べる形）。"""
        return _plain(box.evaluate("e => 'value' in e ? e.value : e.innerText"))

    def _close_suggest(self, box):
        """文の最後がハッシュタグだと、候補の一覧が開いて投稿ボタンにかぶさる（押せない）。カーソルを文の先頭へ移して閉じる（文は変えない。欄を離れるだけでは閉じない）。"""
        p = self.page
        if box.evaluate("e => e.tagName") != "TEXTAREA":
            return
        for _ in range(3):
            box.evaluate("e => e.focus()")
            p.keyboard.press("Meta+ArrowUp" if sys.platform == "darwin" else "Control+Home")
            time.sleep(0.6)
            if not p.evaluate("() => [...document.querySelectorAll('[role=listbox]')].some(e => e.getBoundingClientRect().width > 0)"):
                return

    # ------------------------------------------------------------------ 画像
    def _clear_media(self):
        """前の下書きに残った画像を外す。外せなければ送らない。"""
        for _ in range(8):
            if not self.page.evaluate(MEDIA_JS)["imgs"]:
                return
            btn = self.page.locator('[role="dialog"], [data-testid="attachments"]').locator('button[aria-label^="Remove"], button[aria-label*="削除"]')
            if not btn.count():
                break
            btn.first.click(timeout=5000)
            time.sleep(0.5)
        raise RuntimeError("前の下書きの画像が残っていて、外せませんでした")

    def _wait_media(self, n: int, timeout=120):
        """画像を n 枚付け終わり、アップロードが済むまで待つ（新しい画面では、途中でも投稿ボタンが押せてしまう）。"""
        end = time.time() + timeout
        while True:
            got = self.page.evaluate(MEDIA_JS)
            if got["failed"]:
                raise RuntimeError("画像をアップロードできませんでした")
            if got["imgs"] >= n and not got["busy"]:
                return
            if time.time() >= end:
                break
            time.sleep(0.5)
        self.shot("media-fail")
        raise RuntimeError(f"画像のアップロードが終わりませんでした（付いた画像 {got['imgs']}/{n}・途中 {'、'.join(got['busy']) or 'なし'}）")

    # ------------------------------------------------------------------ 送る（投稿と返信で共通）
    def _send_button(self):
        """投稿・返信を送るボタン。"""
        old = self.page.locator(SEL["post_button"])
        return old.first if old.count() else self.page.locator('[role="dialog"] button').filter(has_text=SEND_WORDS).last

    def _changed(self, what):
        self.shot("layout")
        return LayoutChanged(f"X の画面の作りが変わったようです（{what}が見つかりません・ログインは残っています）。ボットの直しが要ります")

    def _send(self, name, what, box, text, images, dry, before_send):
        """入れた物を見直し、送るボタンを押して、出たことを確かめる。押す前の失敗は、その例外のまま。押したあとは、すべて Unsure。"""
        btn = self._send_button()
        if not btn.count():
            raise self._changed(f"{what}ボタン")
        end = time.time() + 30
        while not btn.is_enabled():
            if time.time() >= end:
                self.shot("send-fail")
                raise RuntimeError(f"{what}ボタンが押せるようになりませんでした（文が長すぎる・X のプランが切れている、など）")
            time.sleep(0.5)
        self._close_suggest(box)
        try:
            btn.click(trial=True, timeout=10000)      # 押さずに、押せる所にあるかだけ見る（かぶさっている物を見つける）
        except Exception as e:  # noqa: BLE001
            self.shot("send-fail")
            raise RuntimeError(f"{what}ボタンに、ほかの物がかぶさっていて押せません") from e
        have = self.page.evaluate(MEDIA_JS)["imgs"]
        if self._typed(box) != _plain(text) or have < images or (have and not images):
            raise RuntimeError("送る直前に見直したら、文か画像が違っていました（送っていません）")
        if dry:
            return {"shot": self.shot(name + "-dry"), "tweet_id": None}
        shown = {t["text"] for t in self._after()["toasts"]}      # 押す前から出ている知らせは、結果と見まちがえない
        if before_send is not None and before_send() is False:
            raise Canceled("送る直前に取りやめました")
        try:
            tweet_id, sign = self._press(btn, what, shown)
        except Exception as e:  # noqa: BLE001
            un = e if isinstance(e, Unsure) else Unsure(f"{what}ボタンを押したあとに、つまずきました（{type(e).__name__}）")
            un.shot = self.shot("send-fail")
            if un is e:
                raise
            raise un from e
        human_pause(2, 3)
        return {"shot": self.shot(name), "tweet_id": tweet_id, "sign": sign}

    def _after(self) -> dict:
        """押したあとの画面：入力欄が残っているか・いつもの画面か・出ている知らせ。"""
        return self.page.evaluate(AFTER_JS, {"toast": SEL["toast"], "box": SEL["compose_text"], "nav": SEL["logged_in"], "login": SEL["login_link"]})

    def _press(self, btn, what, shown=()):
        """押して、出た印を待つ：(投稿の番号 か None, 印の種類)。"""
        p, at = self.page, time.time()
        net = {"open": 0, "got": [], "lost": 0, "names": []}

        def asked(r):
            if r.method == "POST" and CREATE_URL.search(r.url):
                net["open"] += 1
            elif r.method == "POST" and len(net["names"]) < 5:      # 番号が読めなかったときの手がかり（通信の名前だけ）
                net["names"] += re.findall(r"/([A-Za-z_]{3,40})(?:\?|$)", r.url.split("?")[0])

        def answered(r):
            if r.request.method == "POST" and CREATE_URL.search(r.url):
                net["got"].append(r)

        def lost(r):
            if r.method == "POST" and CREATE_URL.search(r.url):
                net["lost"] += 1
        hooks = (("request", asked), ("response", answered), ("requestfailed", lost))
        for ev, fn in hooks:
            p.on(ev, fn)
        try:
            btn.click(timeout=10000)
            tweet_id, sign = self._confirm(what, net, at, shown)
        finally:
            for ev, fn in hooks:
                try:
                    p.remove_listener(ev, fn)
                except Exception:  # noqa: BLE001
                    pass
        if not tweet_id:
            _note("info", f"{what}の番号は読めませんでした（印：{sign}・通信：{'、'.join(net['names']) or 'なし'}）")
        return tweet_id, sign

    def _confirm(self, what, net, at, shown):
        """出た印（通信の応答・お知らせの帯・画面の移動）のどれかを待つ。はっきりした印が無ければ Unsure。"""
        p, end, sure, since = self.page, time.time() + CONFIRM_WAIT, "", 0.0
        while time.time() < end:
            while net["got"]:
                r = net["got"].pop(0)
                net["open"] -= 1
                if r.status >= 400:
                    raise Unsure(f"X が{what}を受けつけませんでした（応答 {r.status}）", refused=r.status in (401, 403, 429))
                try:
                    data = r.json()
                except Exception:  # noqa: BLE001  中身を読めなくても、応答は来ている
                    data = {}
                got = created_id(data, at)
                if got:
                    return got, "response"
                errs = data.get("errors") if isinstance(data, dict) else None
                if errs:
                    msg = str((errs[0] or {}).get("message") if isinstance(errs[0], dict) else errs[0])[:80]
                    raise Unsure(f"X が{what}を受けつけませんでした（{msg}）", refused=not SAME_TEXT.search(msg))
                sure = "response"
            if net["lost"]:
                raise Unsure(f"{what}の通信が途中で切れました")
            try:
                d = self._after()
            except Exception:  # noqa: BLE001
                if p.is_closed():
                    raise
                d = None          # 移っている途中
            if d:
                for t in (t for t in d["toasts"] if t["text"] and t["text"] not in shown):
                    got = next((i for i in (fresh_id(h.split("/status/")[1].split("/")[0].split("?")[0], at) for h in t["links"]) if i), None)
                    if got:
                        return got, "toast"
                    if SENT_TEXT.search(t["text"]):
                        sure = sure or "toast"
                    elif FAIL_TEXT.search(t["text"]):
                        raise Unsure(f"{what}ボタンを押したあと、X が「{t['text'].splitlines()[0][:60]}」と出しました", refused=REFUSED_TEXT.search(t["text"]))
                moved = not d["box"] and d["path"].rstrip("/") != "/compose/post" and d["nav"] and not d["login"]
                if moved:
                    sure = sure or "moved"
                elif sure == "moved":
                    sure = ""
            since = (since or time.time()) if sure else 0.0
            if sure and time.time() - since >= 3 and net["open"] <= 0:      # 遅れて出る失敗の帯と、番号の入った応答を、少し待つ
                return None, sure
            time.sleep(0.4)
        raise Unsure(f"{what}ボタンを押しましたが、{what}できたことを確認できませんでした（画面の記録を確認してください）")

    # ------------------------------------------------------------------ 投稿
    def post(self, text, image_paths, dry, before_send=None):
        """投稿する。戻り値は {"shot": 画面の記録, "tweet_id": 投稿の番号（読めなければ None）}。dry=True なら入力まで行い、投稿ボタンは押さない。
        before_send は、押す直前に 1 回だけ呼ぶ（False なら押さずに Canceled）。押したあとに分からなくなったら、必ず Unsure。"""
        text = _swap(text)
        self.require_login()
        self.open(COMPOSE)
        p = self.page
        box = p.locator(SEL["compose_text"]).locator("visible=true").first
        human_pause()
        self._clear_media()
        self.fill_text(box, text)
        self._close_suggest(box)
        if image_paths:
            files = p.locator(SEL["file_input"])
            files = files.first if files.count() else p.locator('[role="dialog"] input[type="file"]').last
            if not files.count():
                raise self._changed("画像を付ける欄")
            files.set_input_files(image_paths)
            self._wait_media(len(image_paths))
        human_pause()
        return self._send("post", "投稿", box, text, len(image_paths or []), dry, before_send)

    def find_my_post(self, me, text, since, until):
        """since〜until に出た自分の投稿を、プロフィールの一覧から探す：("found", 番号) / ("absent", None) / ("unread", わけ)。
        断られた・ログイン切れ・ロックは例外のまま出す（呼んだ側が門を閉じて、回数に数えずに待つ）。
        「無い」と言うのは、since より前の自分の投稿まで一覧で読めたときだけ。固定の投稿は見ない。"""
        if not me:
            return "unread", "自分のユーザー名が分かりません"
        when = lambda r: logic.tweet_time(r["id"])      # noqa: E731
        mine = lambda rows: [r for r in rows if r["author"].lower() == me.lower() and not r["pinned"]]      # noqa: E731
        try:
            rows = mine(self.read_articles(f"https://x.com/{me}", 60, scrolls=8, enough=lambda rs: any(when(r) < since - 60 for r in mine(rs))))
        except (Blocked, AccountLocked, BrowserMissing):
            raise
        except Exception as e:  # noqa: BLE001
            if isinstance(e, NotLoggedIn) and not isinstance(e, LayoutChanged):
                raise
            return "unread", _first_line(e)
        near = [r for r in rows if since - 30 <= when(r) <= until]      # 時計の小さなずれは許す
        hit = [r for r in near if same_text(text, r["text"])]
        if hit:
            return "found", min(hit, key=lambda r: abs(when(r) - since))["id"]
        if any(when(r) <= since + 120 for r in near):      # 押した直後の時刻に、違う文の投稿がある：見分けられないときは「無い」と言わない
            return "unread", "同じころに、文の違う投稿があります"
        if not any(when(r) < since - 30 for r in rows):
            return "unread", "一覧に、前の投稿が見あたりません"
        return "absent", None

    # ------------------------------------------------------------------ 投稿の一覧を読む（メンション・自分の投稿・検索。読むだけ・2026-12-07）
    def my_handle(self) -> str:
        """自分のユーザー名（@ なし）。ログインの印（twid）のユーザー番号 → プロフィールの表示から読む。"""
        cached = store.get("my_handle") or ""
        if cached:
            return cached
        twid = next((c["value"] for c in self.ctx.cookies("https://x.com") if c["name"] == "twid"), "")
        uid = unquote(twid).split("=")[-1]
        if not uid.isdigit():
            return ""
        self.open(f"https://x.com/i/user/{uid}")
        for _ in range(15):
            h = self.page.evaluate("""() => { const e=document.querySelector('[data-testid=UserName]');
                const m=(e && e.innerText.match(/@([A-Za-z0-9_]{1,15})/)) || location.pathname.match(/^\\/(?!i$|home$)([A-Za-z0-9_]{1,15})$/); return m ? m[1] : null }""")
            if h:
                store.put("my_handle", h)
                return h
            time.sleep(1)
        return ""

    def read_articles(self, url, limit=20, scrolls=0, wait=8, enough=None):
        """ページの投稿を読む：[{id, author, text, time, pinned, views, likes, replies, reposts, bookmarks}]（新しい順・重なりなし）。
        読めない数字は None。enough(行) が True になったら、そこで読むのをやめる。"""
        self.open(url)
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
            if len(out) >= limit or i == scrolls or (enough and enough(out)):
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
        self.open(f"https://x.com/{handle}/status/{tweet_id}")
        for _ in range(12):
            for r in self.page.evaluate(ARTICLE_JS):
                if r["id"] == str(tweet_id) and has_views(r["label"]):
                    return parse_metrics(r["label"])
            time.sleep(1)
        return None

    # ------------------------------------------------------------------ プロフィールのリンク
    def profile_link(self, handle):
        """プロフィールに出ているリンク（表示の文字）。投稿の中のリンクは見ない。リンクが無いと分かったら空・読めなかったら None。"""
        self.open(f"https://x.com/{handle}")
        ready = 0
        for _ in range(12):
            got = self.page.evaluate("""() => { const e = document.querySelector('[data-testid=UserUrl]')
                  || [...document.querySelectorAll('a[href^="https://t.co/"]')].find(a => !a.closest('article'));
                return {link: e ? (e.innerText || '').trim() : '', ready: !!document.querySelector('article, [data-testid=UserName], a[href="/settings/profile"]')}; }""")
            if got["link"]:
                return got["link"]
            ready += bool(got["ready"])
            if ready >= 5:      # ほかの部品は出ているのに、リンクだけ出てこない
                return ""
            time.sleep(1)
        return None

    def set_profile_link(self, url, dry=False) -> str:
        """プロフィール編集のリンクの欄だけを書きかえて保存する。名前・自己紹介などは触らない（変わっていたら保存しない）。前のリンクを返す。
        保存できたかは、呼ぶ側が profile_link で読み直して確かめる。"""
        p = self.page
        self.open("https://x.com/settings/profile")
        box = p.wait_for_selector(SEL["profile_edit"], timeout=25000)
        human_pause(1, 2)
        read = """() => { const d = document.querySelector('[role=dialog]'); return ['name', 'description', 'location'].map(n => (d.querySelector(`[name=${n}]`) || {}).value ?? null); }"""
        old, before = box.input_value(), p.evaluate(read)
        if not (before[0] or "").strip():
            raise RuntimeError("プロフィール編集の画面を読めませんでした（名前が空）")
        box.fill(url)
        human_pause()
        save = p.locator('[data-testid="Profile_Save_Button"]')
        save = save.first if save.count() else p.locator('[role="dialog"] button').filter(has_text=SAVE_WORDS).last
        if not save.count():
            raise self._changed("保存ボタン")
        if p.evaluate(read) != before or box.input_value() != url or not save.is_enabled():
            raise RuntimeError("プロフィールのリンクを書きかえられませんでした（保存していません）")
        if dry:
            box.fill(old)
            return old
        save.click()
        for _ in range(20):
            if not p.query_selector(SEL["profile_edit"]):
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
            self.open(f"https://x.com/search?q=%40{handle}&f=user")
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
        """ホームに出る、アカウントの制限・ロック・凍結の文（無ければ空）。
        画面に見えている文字だけを読み、タイムラインの投稿の文字は除く（他人の投稿の「restricted」などで、まちがって止めないように・2026-12-07）。"""
        self.goto(HOME)
        state, why = self.page_state()
        if state == PageState.LOCKED:
            return why
        self._raise(state, why)
        time.sleep(5)
        words = self.page.evaluate(LOOK_JS, {"nav": "", "need": "", "login": ""})["words"]
        hit = LOCK_TEXT.search(words) or LIMIT_TEXT.search(words)
        return hit.group(0)[:80] if hit else ""

    def thread_check(self, author, tweet_id, me) -> dict:
        """その投稿のスレッドを開いて確かめる（読むだけ）：
        found＝投稿がある／parent_mine＝すぐ上（返信先）が自分の投稿／replied＝その下に自分の返事がもうある（人が手で返した分も）。"""
        p = self.page
        self.open(f"https://x.com/{author}/status/{tweet_id}")
        for _ in range(15):
            if any(a["id"] == str(tweet_id) for a in p.evaluate(ARTICLE_JS)):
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

    def reply_to(self, author, tweet_id, text, dry, before_send=None):
        """その投稿に返信する（返信ボタン → 入力 → 送る）。dry なら入力まで。戻り値と before_send・Unsure の決まりは post と同じ。"""
        text = _swap(text)
        p = self.page
        self.open(f"https://x.com/{author}/status/{tweet_id}")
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
        btn = art.locator('[data-testid=reply], button[aria-label$="Reply"], button[aria-label$="返信"], button[aria-label$="返信する"]')
        if not btn.count():
            raise self._changed("返信ボタン")
        btn.first.click(timeout=15000)
        box = p.locator(SEL["compose_text"]).locator("visible=true").first
        try:
            box.wait_for(timeout=20000)
        except Exception as e:  # noqa: BLE001
            raise self._changed("返信の入力欄") from e
        human_pause()
        self._clear_media()
        self.fill_text(box, text)
        human_pause()
        out = self._send("reply", "返信", box, text, 0, dry, before_send)
        if dry:
            p.keyboard.press("Escape")
        return out

    def snapshot(self):
        """画面の確認用：ホーム・投稿画面・DM画面の記録を撮る（何も送らない）。DM の門が閉じていれば、DM は開かない。"""
        shots = []
        for name, url in (("home", HOME), ("compose", COMPOSE), ("messages", MESSAGES)):
            if name == "messages" and not health.allowed("dm"):
                continue
            try:
                self.goto(url)
                self.page_state()
                human_pause(3, 4)
                shots.append(self.shot("check-" + name))
            except Exception:  # noqa: BLE001
                pass
        return [s for s in shots if s]
