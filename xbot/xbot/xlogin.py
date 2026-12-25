"""X のログイン情報（Cookie）の取り込みと、チャットの暗証番号の入力。
値はメモリ上で使うだけで、ファイル・データベース・ログには残さない。
常駐プロセス（worker）の中で動き、お店のボットとは 127.0.0.1 の小さな窓口（合言葉つき）でやり取りする。"""
import base64
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import control, health, store

PORT = int(os.environ.get("XBOT_LOGIN_PORT", "8091"))
TOKEN_FILE = os.path.join(store.DATA_DIR, ".login_token")
TURN_WAIT = 6 * 60      # いま動いている仕事が、区切りまで進んでブラウザを空けるのを待つ長さ
SETTLE = 4              # 入ったあと、すぐに切られないかを見るまでの間
PIN_WAIT = 20           # 番号を入れたあと、画面が消えるのを待つ長さ
JOB_LIMIT = TURN_WAIT + 10 * 60      # 始めてからこれをこえたら、固まったとみる
FINISH_WAIT = 60        # 常駐を止めるとき、作業が終わるのを待つ長さ
CUT_LEFT = 20           # そのうち、固まったブラウザを止めて後始末をさせるために残す長さ


def token():
    os.makedirs(store.DATA_DIR, exist_ok=True)
    try:
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(24))
    with open(TOKEN_FILE) as f:
        return f.read().strip()


def _shot(b) -> str:
    try:
        return "data:image/jpeg;base64," + base64.b64encode(b.page.screenshot(type="jpeg", quality=60)).decode()
    except Exception:  # noqa: BLE001
        return ""


def _why(e) -> str:
    """失敗のわけを、人に見せる文に。貼られた値が混ざらないよう、知らない例外は種類の名前だけにする。"""
    from .browser import AccountLocked, Blocked, BrowserMissing, LayoutChanged, NotLoggedIn
    if isinstance(e, (AccountLocked, Blocked, BrowserMissing, LayoutChanged, NotLoggedIn)):
        return str(e)
    if type(e) is RuntimeError:
        return str(e)[:200]
    return f"思わぬ失敗（{type(e).__name__}）"


class Job:
    """裏で 1 つずつ進め、いまどの段階かを返す。動いている間は、ほかの仕事に順番をゆずってもらう。"""
    STEPS = []

    def __init__(self):
        self.lock = threading.Lock()
        self.st = {"state": "idle"}

    def running(self):
        return self.st.get("state") == "running"

    def _set(self, **kw):
        with self.lock:
            self.st.update(kw)

    def _step(self, n):
        self._set(step=n, label=self.STEPS[n - 1])

    def _end(self, ok, label, shot=""):
        self._set(state="done" if ok else "failed", step=len(self.STEPS), label=label, shot=shot)

    def start(self, value):
        with self.lock:
            if self.st.get("state") == "running":
                return dict(self.st)
            self.st = {"state": "running", "step": 1, "label": self.STEPS[0], "started": time.time(), "steps": self.STEPS}
            st = dict(self.st)
        control.login_wanted.set()
        threading.Thread(target=self._go, args=(value,), daemon=True).start()
        return st

    def status(self):
        with self.lock:
            st = dict(self.st)
        if st.get("started"):
            st["elapsed"] = int(time.time() - st["started"])
        return st

    def _go(self, value):
        self._mark(time.time())
        try:
            self._turn()
            self._work(value)
        except Exception as e:  # noqa: BLE001
            store.log("error", "login", f"{self.NAME}：うまくいきませんでした（{_why(e)}）")
            self._end(False, f"うまくいきませんでした：{_why(e)}")
        finally:
            control.login_wanted.clear()
            self._mark(0)

    @staticmethod
    def _mark(at):
        """お店のボットに、作業中と知らせる（始めた時刻。0＝していない）。作業中は、版の入れ替えを待ってもらう。"""
        for _ in range(3):
            try:
                return store.update_status(login_busy=at)
            except sqlite3.Error:       # 台帳がふさがっていた：もう一度
                pass

    def _turn(self):
        """いまの仕事が終わるのを待つ（失敗にはしない）。"""
        from .browser import PROFILE_LOCK
        end = time.time() + TURN_WAIT
        while True:
            if control.stop.is_set():
                raise RuntimeError("X 自動化を入れ直しているところです。1〜2分待ってから、もう一度お願いします")
            if not PROFILE_LOCK.locked():
                return
            if time.time() > end:
                raise RuntimeError("いまの仕事が長引いています。数分待ってから、もう一度お願いします")
            self._set(label="いま動いている仕事が終わるのを待っています")
            time.sleep(1)

    def _work(self, value):
        raise NotImplementedError


class Importer(Job):
    """Cookie の取り込み。だめだったら、前のログインに戻す。"""
    NAME = "ログイン情報の取り込み"
    STEPS = ["受け付けました", "ブラウザを起動しています", "x.com を開いて、ログインできているか確認しています", "結果"]

    def _work(self, cookies):
        from .browser import AccountLocked, Browser, LayoutChanged, NotLoggedIn
        self._step(2)
        with Browser() as b:
            old = b.ctx.cookies()
            err, first, back, new = None, False, True, []
            try:
                b.ctx.clear_cookies()
                b.ctx.add_cookies(cookies)
                cookies = None
                self._step(3)
                b.require_login()
                first = True
                time.sleep(SETTLE)
                b.require_login()       # 少し待ってもう一度（すぐに切られていないか）
                new = b.ctx.cookies()
            except Exception as e:  # noqa: BLE001
                err, back = e, self._put_back(b, old)      # 何よりも先に戻す
            shot = _shot(b)
        for _ in range(2):              # ブラウザが落ちていた：プロフィールを開き直して戻す
            if back:
                break
            try:
                with Browser() as b:
                    back = self._put_back(b, old)
            except Exception:  # noqa: BLE001
                pass
        who = [next((c["value"] for c in jar if c["name"] == "twid"), "") for jar in (old, new)]
        if err is None:
            store.update_status(logged_in=True, login_checked=time.time())
            health.ok("x")
            if who[0] and who[1] and who[0] != who[1]:      # 別のアカウントになった：前のユーザー名を使わない
                store.put("my_handle", "")
            store.log("info", "login", "ログイン情報を取り込みました：X にログインできています")
            self._end(True, "ログインできました。予約投稿の続きから動きます。", shot)
            return
        if back:
            store.log("warn", "login", f"ログイン情報を取り込めませんでした（{_why(err)}）。前のログインに戻しました")
        else:
            store.log("error", "login", f"ログイン情報を取り込めず（{_why(err)}）、前のログインにも戻せませんでした。「🔑 ログイン」から、もう一度入れてください")
        out = isinstance(err, NotLoggedIn) and not isinstance(err, LayoutChanged)
        if out and first:
            label = "一度はログインできましたが、すぐに X 側でログインが切られました。Cookie-Editor の「Export → JSON」で全部まとめてコピーして、貼り直してください。"
        elif out:
            label = "この値ではログインできませんでした。値が古いか、コピーが途中で切れている可能性があります。x.com を開き直してから、もう一度コピーして貼ってください。"
        elif isinstance(err, AccountLocked):
            label = _why(err)
        else:
            label = f"貼った値が正しいかを確かめられませんでした：{_why(err)}。値のせいとは限りません。30分ほど待ってから、もう一度お願いします。"
        self._end(False, label + ("（前のログインは、そのまま残しています）" if back else
                                  "（前のログインに戻せませんでした。いまはログインが切れているかもしれません。もう一度入れてください）"), shot)

    @staticmethod
    def _put_back(b, old) -> bool:
        """前の Cookie に戻す。戻ったことを確かめられたら True。"""
        def key(jar):
            return sorted(c["value"] for c in jar if c["name"] == "auth_token")
        try:
            b.ctx.clear_cookies()
            if old:
                b.ctx.add_cookies(old)
            return key(b.ctx.cookies()) == key(old)
        except Exception:  # noqa: BLE001  ブラウザが落ちている
            return False


class PinJob(Job):
    """チャットの暗証番号を入れる。間違いは 1 回で止める（何度も間違えると X 側でロックされるため）。"""
    NAME = "チャットの暗証番号"
    STEPS = ["受け付けました", "チャットを開いています", "暗証番号を入力しています", "結果"]

    def _work(self, pin):
        from .dmpage import PIN, DMPage, chat_pin_visible
        pin = str(pin or "").strip()
        if not re.fullmatch(r"[0-9]{4,8}", pin):
            self._end(False, "暗証番号は、数字だけで入れてください。")
            return
        self._step(2)
        with DMPage() as b:
            if b.open_inbox() != "pin":      # 断られた・ログイン切れ・読めない は、ここで例外になる
                self._passed("暗証番号は、もう入っています。DM を読めます。")
                return
            self._step(3)
            boxes = [e for e in b.page.query_selector_all(PIN + " input") if e.is_visible()]
            if boxes:
                boxes[0].click()
            b.page.keyboard.type(pin, delay=150)
            pin = None
            end = time.time() + PIN_WAIT
            while chat_pin_visible(b.page) and time.time() < end:
                time.sleep(1)
            if chat_pin_visible(b.page):
                store.update_status(chat_unlocked=False)
                store.log("warn", "dm", "チャットの暗証番号：通りませんでした")
                self._end(False, "通りませんでした。番号が違う可能性があります。X アプリの「設定 → チャット」で確かめてから、もう一度入れてください"
                          "（何度も間違えると、X 側でロックされることがあります）。", _shot(b))
                return
            time.sleep(SETTLE)
            if b.open_inbox() == "pin":      # 開き直しても残っているか（次の確認でまた聞かれないか）
                store.update_status(chat_unlocked=False)
                store.log("warn", "dm", "チャットの暗証番号：通りましたが、開き直すとまた聞かれました")
                self._end(False, "番号は通りましたが、開き直すとまた聞かれました。少し待ってから、もう一度入れてください。", _shot(b))
                return
        self._passed("通りました。これで DM を読めるようになりました。")

    def _passed(self, label):
        store.update_status(chat_unlocked=True)
        health.reopen("dm")
        store.log("info", "dm", "チャットの暗証番号：通っています（DM を読めます）")
        self._end(True, label)


IMPORTER = Importer()
PINJOB = PinJob()
STEPS, PIN_STEPS = Importer.STEPS, PinJob.STEPS


class Manager:
    def __init__(self):
        self.lock = threading.Lock()

    def active(self):
        return IMPORTER.running() or PINJOB.running()

    def stuck(self) -> float:
        """固まったとみえる作業を始めた時刻（無ければ 0）。"""
        return next((t for j in (IMPORTER, PINJOB) if j.running() and time.time() - (t := float(j.st.get("started") or 0)) > JOB_LIMIT), 0.0)

    def finish(self):
        """常駐を止める前に、作業が終わるのを待つ（途中で消えると、前のログインを失う）。長引くときは、ブラウザだけを止めて後始末をさせる。"""
        from . import browser
        end, cut = time.time() + FINISH_WAIT, False
        while self.active() and time.time() < end:
            if not cut and (self.stuck() or time.time() >= end - CUT_LEFT):
                cut = True
                browser.kill_running()
            time.sleep(0.2)

    def handle(self, op, value):
        if op == "cookie_status":
            return IMPORTER.status()
        if op == "pin_status":
            return PINJOB.status()
        job, other = (IMPORTER, PINJOB) if op == "cookies" else (PINJOB, IMPORTER)
        with self.lock:
            if other.running():
                return {"state": "failed", "label": f"「{other.NAME}」が終わるまで待ってから、もう一度お願いします。"}
            return job.start(value)


MANAGER = Manager()
OPS = ("cookies", "cookie_status", "pin", "pin_status")


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *a):   # 入力内容をログに出さない
        pass

    def do_POST(self):
        if not hmac.compare_digest(str(self.headers.get("X-Token") or "").encode(), token().encode()):
            return self._reply(403)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            body = {}
        op = body.get("op") if isinstance(body, dict) else None
        if op not in OPS:
            return self._reply(400)
        res = MANAGER.handle(op, body.get("value"))
        body = None   # 入力内容をすぐ手放す
        return self._reply(200, json.dumps(res).encode())

    def _reply(self, code, data=b""):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve():
    token()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def call(op, value=None):
    """お店のボット側から使う。"""
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/", data=json.dumps({"op": op, "value": value}).encode(),
                                 headers={"X-Token": token(), "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=100) as r:
        return json.loads(r.read())
