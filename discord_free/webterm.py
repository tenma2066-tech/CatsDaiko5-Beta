"""VPS の管理画面から使う、本物に近いターミナル（Mac 側）。

- Discord のコンソール（shell.py）は行ごとの出力向け。こちらは本物の端末（疑似端末 pty・TERM=xterm-256color・画面の大きさあり）で
  いつものシェル（ログインシェル）を動かし、出てきたバイトをそのまま VPS へ送る。ブラウザ側は xterm.js で描く（色・カーソル・top・vim も動く）。
- 通り道：開いているあいだだけ、Mac → VPS の /api/mac/term へ短い間隔で POST する（MAC_LINK_TOKEN で認証）。
  送るもの：{sid, out（base64）, alive}。返ってくるもの：{in（base64）, resize, close}。VPS は入力が無ければ少し待って返す（long-poll）。
- 開く・閉じるは操作の台帳（opsreg の con_web_open・con_web_close）。開くのは遠隔操作と同じ二段構え（暗証番号＋iPhone の6桁）。
- 守り：1つだけ。15分さわらなければ閉じる。打った文字・画面の中身はどこにも保存しない（メモリを通るだけ）。監査ログは「開いた・閉じた」だけ。
  シェルに渡す環境変数から、トークン・鍵・パスワードらしいもの（shell.safe_env と同じ決まり）を抜く。
"""
from __future__ import annotations

import base64
import http.client
import json
import logging
import os
import secrets
import select
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.parse

log = logging.getLogger("discord_free.webterm")

IDLE_CLOSE = 15 * 60
OUT_MAX = 256 * 1024          # 1回で送る出力の上限（残りは次で）
IN_MAX = 64 * 1024
FAIL_CLOSE = 120              # VPS に届かない時間がこれだけ続いたら閉じる（秒）
# 新しいセッションの持ち主として端末をつかむための、小さな起動役（fork 直後に Python のコードを動かさないため、別プロセスで行う）
_CTTY = ("import fcntl, os, sys, termios\n"
         "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
         "os.execvp(sys.argv[1], sys.argv[1:])\n")


def term_env() -> dict:
    from discord_free import shell
    env = {k: v for k, v in os.environ.items() if not shell._SECRET_ENV.search(k)}
    for k in ("PAGER", "GIT_PAGER", "PS1"):
        env.pop(k, None)
    env.update(TERM="xterm-256color", COLORTERM="truecolor", LANG=env.get("LANG") or "ja_JP.UTF-8",
               PATH="/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"))
    return env


class WebTerm:
    """1つの端末。出力は take() で取り出す（バイトのまま）。"""

    def __init__(self, rows: int = 30, cols: int = 100, argv: list | None = None, env: dict | None = None):
        import pty
        argv = argv or [os.environ.get("SHELL") or "/bin/zsh", "-l"]
        self._lock = threading.Lock()
        self._closed = False   # 閉じたら、端末の番号（fd）には触らない。番号を閉じるのは読む係（_reader）だけ
        self.master, slave = pty.openpty()
        self.set_size(rows, cols)
        self.proc = subprocess.Popen([sys.executable, "-c", _CTTY, *argv], stdin=slave, stdout=slave, stderr=slave,
                                     cwd=os.path.expanduser("~"), env=env if env is not None else term_env(),
                                     start_new_session=True, close_fds=True)
        os.close(slave)
        self._buf = bytearray()
        self._ev = threading.Event()
        self.last_input = self.started = time.time()
        threading.Thread(target=self._reader, daemon=True, name="webterm-reader").start()

    def _reader(self) -> None:
        """出力を読む係。端末の番号を閉じるのもこの係だけ（閉じたあとに同じ番号が新しい端末に使い回されても、
        古い係が新しい端末を読んだり閉じたりしないように）。"""
        try:
            while not self._closed:
                try:
                    r, _w, _x = select.select([self.master], [], [], 1.0)
                    if self._closed:
                        break
                    if not r:
                        if self.proc.poll() is not None:
                            break
                        continue
                    data = os.read(self.master, 65536)
                except OSError:
                    break
                if not data:
                    break
                with self._lock:
                    self._buf += data
                    if len(self._buf) > 4 * OUT_MAX:   # だれも取りに来ないとき、古いものから捨てる
                        del self._buf[:len(self._buf) - 4 * OUT_MAX]
                self._ev.set()
        finally:
            with self._lock:
                self._closed = True
                try:
                    os.close(self.master)
                except OSError:
                    pass
            self._ev.set()

    def take(self, wait: float = 0.0) -> bytes:
        if wait and not self._buf:
            self._ev.wait(wait)
        with self._lock:
            out = bytes(self._buf[:OUT_MAX])
            del self._buf[:OUT_MAX]
            if not self._buf:
                self._ev.clear()
        return out

    def write(self, data: bytes) -> None:
        self.last_input = time.time()
        with self._lock:
            if self._closed:
                return
            os.write(self.master, data[:IN_MAX])

    def set_size(self, rows: int, cols: int) -> None:
        import fcntl
        import termios
        rows, cols = max(5, min(int(rows), 200)), max(20, min(int(cols), 400))
        with self._lock:
            if self._closed:
                return
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def alive(self) -> bool:
        return self.proc.poll() is None

    def idle(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) - self.last_input > IDLE_CLOSE

    def close(self) -> None:
        """シェルを止めて「閉じた」にする（何度呼んでもよい）。端末の番号は、読む係が1秒以内に閉じる。"""
        with self._lock:
            already = self._closed
            self._closed = True
        if already and self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass


# ---------------------------------------------------------------- VPS とのやり取り（開いているあいだだけ）
_cur: dict = {"term": None, "sid": "", "stop": None}
_mlock = threading.Lock()


def current() -> tuple[str, bool]:
    with _mlock:
        t = _cur["term"]
        return _cur["sid"], bool(t and t.alive())


class _Link:
    """VPS の /api/mac/term へ、つなぎっぱなし（keep-alive）で POST する。"""

    def __init__(self):
        u = urllib.parse.urlparse(os.environ["MAC_WATCH_URL"].rstrip("/") + "/api/mac/term")
        self.host, self.path, self.https = u.netloc, u.path, u.scheme == "https"
        self.conn = None

    def post(self, body: dict) -> dict:
        if self.conn is None:
            cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
            self.conn = cls(self.host, timeout=15)
        try:
            self.conn.request("POST", self.path, body=json.dumps(body).encode(),
                              headers={"X-Mac-Token": os.environ["MAC_LINK_TOKEN"], "Content-Type": "application/json",
                                       "User-Agent": "tnshop-mac/1"})
            r = self.conn.getresponse()
            data = r.read()
            if r.status != 200:
                raise OSError(f"HTTP {r.status}")
            return json.loads(data or b"{}")
        except Exception:
            try:
                self.conn.close()
            finally:
                self.conn = None
            raise


def _loop(term: WebTerm, sid: str, stop: threading.Event, link_factory=_Link) -> None:
    link = link_factory()
    last_ok = time.time()
    while not stop.is_set():
        out = term.take(wait=0.25)
        alive = term.alive() and not term.idle()
        try:
            res = link.post({"sid": sid, "out": base64.b64encode(out).decode(), "alive": alive})
            last_ok = time.time()
        except Exception as exc:  # noqa: BLE001  通信の失敗。少し待ってやり直す（出力は捨てない程度に短く）
            log.warning("webterm: VPS に届きません（%s）", type(exc).__name__)
            if time.time() - last_ok > FAIL_CLOSE:
                break
            stop.wait(1.0)
            continue
        if not isinstance(res, dict):   # 想定外の応答でも、見張りの係を落とさない
            res = {}
        if res.get("in"):
            try:
                term.write(base64.b64decode(res["in"]))
            except (ValueError, TypeError, OSError):
                pass
        if isinstance(res.get("resize"), list) and len(res["resize"]) == 2:
            try:
                term.set_size(*res["resize"])
            except (OSError, ValueError, TypeError):
                pass
        if res.get("close") or not alive:
            break
    term.close()
    try:   # 閉じたことを VPS に知らせる（届かなくてもよい）
        link.post({"sid": sid, "out": base64.b64encode(term.take()).decode(), "alive": False})
    except Exception:  # noqa: BLE001
        pass
    with _mlock:
        if _cur["sid"] == sid:
            _cur.update(term=None, sid="", stop=None)
    log.warning("webterm: 閉じました")


def open_session(rows: int = 30, cols: int = 100) -> str:
    """新しく開く（開いていたものは閉じる）。戻り値はセッションの ID。"""
    close_session()
    term = WebTerm(rows, cols)
    sid = secrets.token_hex(8)
    stop = threading.Event()
    with _mlock:
        _cur.update(term=term, sid=sid, stop=stop)
    threading.Thread(target=_loop, args=(term, sid, stop), daemon=True, name="webterm-link").start()
    return sid


def close_session() -> bool:
    with _mlock:
        stop, term = _cur["stop"], _cur["term"]
    if stop is None:
        return False
    stop.set()
    if term is not None:
        term.close()
    return True
