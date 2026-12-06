"""対話できるコンソール：Mac の上で本物のシェル（疑似端末 pty）を動かし、Discord のチャンネルを画面と入力欄にする。

- 開くとき：「▶️ コンソールを開く」→ 暗証番号（console.py と同じ）。開いているあいだは、管理者がコンソールのチャンネルに
  打った文字がそのままシェルに入る（python・質問してくるプログラムなど、対話するものにも答えられる）。
  チャンネルに直接打つには、Discord の Developer Portal で「MESSAGE CONTENT INTENT」をオンにする必要がある。
  オフのときは「⌨️ 入力」ボタン（フォーム）から入れる（どちらでも同じ）。
- 画面のメッセージには**直前のコマンドの結果だけ**を出す（終了コード・実行中かどうかも）。前の出力も含めた全体は
  「🖥 画面全体」「📄 全部」で別に見る。コマンドの始まり・終わりは、シェルに出させる見えない目印（OSC 777）で分ける。
- 何行も貼り付けたものは、1行ずつ打ち込まずに1つの台本にしてまとめて実行する（続きの記号 > が並ばない・崩れない）。
- 特別な入力：`^C`（中断）・`^D`（入力の終わり）・`^Z`。ボタン：「⛔ Ctrl+C」「⏹ 閉じる」。
- sudo：ふつうに `sudo …` と打つと、Mac のパスワードを聞かれる。そのとき打った1行はパスワードとして扱い、
  チャンネルからすぐ消し、記録にも残さない（画面の「🔐 パスワード」フォームからでもよい）。パスワードはどこにも保存しない
  （sudo が5分ほど覚えるだけ）。
- 守り：シェルに渡す環境変数から、トークン・鍵・パスワードらしいものを抜く（`env` で漏れない）。15分さわらなければ自動で閉じる。
  15分→30分。コマンドが動いているあいだは閉じない（止まったまま2時間なにも起きなければ閉じる）。
  全画面のプログラム（vim・top など）は表示が崩れる（行ごとの出力向け）。
"""
from __future__ import annotations

import os
import re
import select
import signal
import subprocess
import threading
import time

IDLE_CLOSE = 30 * 60        # なにもしないで、これだけたったら閉じる（コマンドが動いていなければ）
RUNNING_IDLE = 2 * 3600     # コマンドが動いたまま、入力も出力もなくこれだけたったら閉じる（入力待ちで放置など）
CHUNK = 1800
HISTORY = 10                # 「🔁 さっきの」で選べる数（メモリだけ・保存しない）
SCREEN_LINES_TMUX = 22      # tmux 版の「🖥 画面全体」の行数
RESULTS = 5                 # 覚えておく結果の数
RESULT_MAX = 400_000        # 1つの結果で覚える最大の文字数（最後の部分を残す）
_MARK = re.compile(r"\x1b\]777;tn(B|E;(\d+))\x07")
RC = r'''PS1='\w $ '
unset HISTFILE
__tn_ready=1
__tn_pre() { [ "$__tn_ready" = 1 ] || return 0; case "$BASH_COMMAND" in __tn_post*) return 0;; esac; __tn_ready=0; printf '\033]777;tnB\007'; }
__tn_post() { local rc=$?; printf '\033]777;tnE;%s\007' "$rc"; __tn_ready=1; return $rc; }
PROMPT_COMMAND='__tn_post'
trap '__tn_pre' DEBUG
'''   # コマンドの始まり（B）と終わり（E と終了コード）に、画面に出ない目印を出させる。trap は最後（設定の途中で目印を出さない）
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[@-Z\\-_]|\r")
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|_KEY$|^KEY|API_KEY|PIN$|ENCRYPTION", re.I)
SPECIAL = {"^C": "\x03", "^D": "\x04", "^Z": "\x1a", "^\\": "\x1c"}


_PW_PROMPT = re.compile(r"(?:^|\n)[^\n]*(?:[Pp]assword|パスワード)[^\n]*:\s*$")


def asks_password(transcript: str) -> bool:
    """いまパスワードを聞かれているか（sudo の「Password:」など。出力の最後の行で見る）。"""
    return bool(_PW_PROMPT.search(transcript[-300:]))


def _cr(text: str) -> str:
    """行の途中の \\r（進み具合の表示などで、同じ行を書き直す）は、最後に書いた分だけ残す。"""
    if "\r" not in text:
        return text
    out = []
    for line in text.split("\n"):
        if "\r" in line:
            parts = [p for p in line.split("\r") if p]
            line = parts[-1] if parts else ""
        out.append(line)
    return "\n".join(out)


def clean(text: str) -> str:
    """制御文字（色・カーソル移動）を取り除く。バックスペースは1文字消す。行の途中の \\r は、最後に書いた分だけ残す。"""
    text = _ANSI.sub("", _cr(text))
    out: list[str] = []
    for ch in text:
        if ch == "\b":
            if out:
                out.pop()
        elif ch == "\x07":
            continue
        else:
            out.append(ch)
    return "".join(out)


def safe_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    env.update(TERM="dumb", PS1=r"\w $ ", BASH_SILENCE_DEPRECATION_WARNING="1", PAGER="cat", GIT_PAGER="cat",
               PATH="/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"))
    return env


_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "‚": "'", "　": " ", "—": "--", "–": "-",
                        "…": "...", "¥": "\\"})


def _is_japanese(c: str) -> bool:
    """ひらがな・カタカナ・漢字など（全角の英数字・記号と全角空白は除く）。"""
    o = ord(c)
    return o >= 0x2E80 and not (0xFF01 <= o <= 0xFF5E) and o != 0x3000


def _half(word: str) -> str:
    """全角の英数字・記号を半角に。ただし日本語が入った言葉（ファイル名など）は、そのまま
    （「売上＞先月.csv」の ＞ を > にすると、シェルが「先月.csv」を空にして上書きしてしまうため）。"""
    if any(_is_japanese(c) for c in word):
        return word
    return "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in word)


def iphone_fix(text: str) -> str:
    """iPhone のキーボードが勝手に変える文字を、コマンド用に戻す。
    ・“ ” ‘ ’（スマート引用符）→ " '　・—（-- が自動で変わる）→ --　・全角の英数字・記号 → 半角（日本語の入った言葉の中はそのまま）
    ・最初の1文字だけ大文字になったコマンド（Ls → ls）は、小文字のコマンドがあれば小文字に。"""
    import shutil
    t = text.translate(_SMART)
    t = "".join(_half(w) for w in re.split(r"([ \t\u3000]+)", t))
    m = re.match(r"^([A-Z][a-z0-9_.-]*)(\s|$)", t)
    if m and shutil.which(m.group(1).lower()):   # Mac のファイル名は大文字小文字を区別しないので、小文字のコマンドがあれば小文字に
        t = m.group(1).lower() + t[len(m.group(1)):]
    return t


def to_input(text: str) -> str:
    """Discord に打った文字 → シェルに送る文字（`^C` などは制御文字に。それ以外は iPhone の変換を戻して、最後に改行）。"""
    t = text.strip("\n")
    if t.strip() in SPECIAL:
        return SPECIAL[t.strip()]
    return iphone_fix(t) + "\n"


class _Base:
    """シェルの共通部分：出力の受け取り・コマンドごとの結果（直前の結果）・履歴・貼り付け・閉じる規則。
    出力は take() で取り出す（画面全体用）。あわせて、コマンドごとの結果を目印で分けて覚える（last_result）。"""
    persistent = False   # ボットを再起動しても続くか（tmux 版だけ True）

    def _common(self, owner: int, channel_id: int) -> None:
        import codecs
        self.owner, self.channel_id = owner, channel_id
        self._dec = codecs.getincrementaldecoder("utf-8")("replace")   # 日本語が読み取りの区切りで割れても化けない
        self._carry = ""
        self._buf: list[str] = []
        self._lock = threading.Lock()
        self.last_used = self.last_out = self.started = time.time()
        self.cur: dict | None = None          # いま動いている（か、最後に終わった）コマンドの結果
        self.results: list[dict] = []         # 終わった結果（新しいものが後ろ）
        self.history: list[dict] = []         # 打ったコマンド（🔁 さっきの）。メモリだけ
        self.pending = ""                     # 次に始まるコマンドの見出し（送ったもの）
        self._scripts: list[str] = []         # 貼り付けを入れた台本（終わったら消す）
        self._ready = threading.Event()       # 最初のプロンプトが出た（設定を読み終えた）

    # ---- 読む係（pty 版）：目印で「コマンドの結果」を分ける
    def _reader(self):
        while True:
            try:
                r, _w, _x = select.select([self.master], [], [], 1.0)
                if not r:
                    if self.proc.poll() is not None:
                        break
                    continue
                data = os.read(self.master, 65536)
            except OSError:
                break
            if not data:
                break
            self._feed(self._dec.decode(data))

    def _feed(self, text: str) -> None:
        text = self._carry + text
        cut = text.rfind("\x1b")   # 目印が読み取りの区切りで割れたときは、残りを次に回す
        self._carry = ""
        if cut != -1 and not _MARK.search(text, cut) and len(text) - cut < 24:
            text, self._carry = text[:cut], text[cut:]
        with self._lock:
            self.last_out = time.time()
            pos = 0
            for m in _MARK.finditer(text):
                self._piece(text[pos:m.start()])
                if m.group(1) == "B":
                    self.cur = {"cmd": self.pending or "（入力したコマンド）", "out": "", "rc": None, "t0": time.time(), "t1": None}
                    self.pending = ""
                elif not self._ready.is_set():   # 最初のプロンプト（設定を読み終えた）
                    self._ready.set()
                elif self.cur is not None and self.cur["rc"] is None:   # B の無い E（空の Enter・Ctrl+C）は数えない
                    self.cur["rc"], self.cur["t1"] = int(m.group(2)), time.time()
                    self.results = (self.results + [self.cur])[-RESULTS:]
                    self._drop_scripts()
                pos = m.end()
            self._piece(text[pos:])

    def _piece(self, text: str) -> None:
        if not text:
            return
        self._buf.append(text)
        if self.cur is not None and self.cur["rc"] is None:
            self.cur["out"] = (self.cur["out"] + text)[-RESULT_MAX:]

    def _drop_scripts(self) -> None:
        for path in self._scripts:
            try:
                os.remove(path)
            except OSError:
                pass
        self._scripts = []

    # ---- 取り出す
    def take(self) -> str:
        with self._lock:
            text, self._buf = "".join(self._buf), []
        return clean(text)

    def take_into(self, screen: "Screen") -> None:
        """たまっている出力を画面の控えに移す（画面の書き換えは次の更新で）。"""
        out = self.take()
        if out:
            screen.feed(out)
            screen.dirty = True

    def running(self) -> bool:
        with self._lock:
            return self.cur is not None and self.cur["rc"] is None

    def last_result(self) -> dict | None:
        """直前のコマンドの結果（動いている途中ならそこまで）。{cmd, out, rc, t0, t1, running}。"""
        with self._lock:
            if self.cur is None:
                return None
            r = dict(self.cur)
        r["out"] = clean(r["out"])
        r["running"] = r["rc"] is None
        return r

    # ---- 入れる
    def write(self, text: str) -> None:
        raise NotImplementedError

    def send(self, line: str) -> None:
        """1行を送る（プロンプトで待っているときは、次のコマンドの見出しにする・🔁 の履歴に足す）。"""
        t = to_input(line)
        if not self.running() and line.strip() and line.strip() not in SPECIAL:
            with self._lock:
                self.pending = iphone_fix(line.strip())[:300]
            self._remember(self.pending, line)
        self.write(t)

    def send_script(self, text: str) -> None:
        """何行もの貼り付け：1つの台本（権限600）にして、まとめて実行する（cd や変数もそのまま残る）。
        プログラムが入力を待っている途中（python の >>> など）なら、1行ずつ送る。"""
        lines = [iphone_fix(ln) for ln in text.split("\n")]
        if self.running():
            for ln in lines:
                self.write(ln + "\n")
            return
        path = os.path.join(self.dir, f"paste-{int(time.time() * 1000)}.sh")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        n = len([ln for ln in lines if ln.strip()])
        first = next((ln.strip() for ln in lines if ln.strip()), "")
        label = f"（貼り付け {n}行）{first[:80]}"
        with self._lock:
            self._scripts.append(path)
            self.pending = label
        self._remember(label, text)
        self.write(f"source '{path}'\n")

    def _remember(self, label: str, payload: str) -> None:
        with self._lock:
            self.history = [h for h in self.history if h["payload"] != payload][-(HISTORY - 1):] + [{"label": label, "payload": payload}]

    def interrupt(self) -> None:
        self.write("\x03")

    def idle(self, now: float | None = None) -> bool:
        """閉じてよいか：動いていないなら、入力も出力も IDLE_CLOSE ない。動いているなら RUNNING_IDLE ない。"""
        now = time.time() if now is None else now
        quiet = now - max(self.last_used, self.last_out)
        return quiet > (RUNNING_IDLE if self.running() else IDLE_CLOSE)


class Session(_Base):
    """pty 版：ボットの中でシェルを動かす（tmux が無いとき）。ボットを再起動すると終わる。"""

    def __init__(self, owner: int, channel_id: int):
        import pty
        import tempfile
        self._common(owner, channel_id)
        self.dir = tempfile.mkdtemp(prefix="tn-console-")   # 権限700。台本と設定だけ置き、閉じたら消す
        rcfile = os.path.join(self.dir, "rc")
        _write600(rcfile, RC)
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(["/bin/bash", "--noprofile", "--rcfile", rcfile, "-i"], stdin=slave, stdout=slave,
                                     stderr=slave, cwd=os.path.expanduser("~"), env=safe_env(), start_new_session=True,
                                     close_fds=True)
        os.close(slave)
        threading.Thread(target=self._reader, daemon=True, name="console-reader").start()
        self._ready.wait(5.0)                 # 開いた直後に打っても、設定の読み込みと混ざらないように

    def write(self, text: str) -> None:
        self.last_used = time.time()
        os.write(self.master, text.encode())

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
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
        try:
            os.close(self.master)
        except OSError:
            pass
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- tmux 版：ボットを再起動しても続くシェル
TMUX_SOCK = "tnshop"     # 専用のソケット（ふだんの tmux とは別。/tmp/tmux-<uid>/ は本人だけ＝700）
TMUX_SOCKET = ""         # ソケットの場所をじかに決めるとき（テスト用。空なら TMUX_SOCK の名前で /tmp/tmux-<uid>/ に）
TMUX_NAME = "console"
RUN_DIR = os.path.expanduser("~/catsdaiko-host/run/console")   # 設定・台本・出力の受け口（700）
TMUX_CONF = "set -g history-limit 20000\nset -g status off\nset -g default-terminal dumb\nset -g remain-on-exit off\n"
_SHELLS = {"bash", "-bash", "sh", "zsh", "-zsh"}
_KEYS = {"\x03": "C-c", "\x04": "C-d", "\x1a": "C-z", "\x1c": "C-\\"}


def tmux_path() -> str:
    import shutil
    return shutil.which("tmux") or next((p for p in ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux") if os.path.exists(p)), "")


def tmux_ok() -> bool:
    return bool(tmux_path())


def _tmux(*args, data: bytes | None = None, timeout: float = 5.0) -> subprocess.CompletedProcess:
    conf = os.path.join(RUN_DIR, "tmux.conf")
    sock = ["-S", TMUX_SOCKET] if TMUX_SOCKET else ["-L", TMUX_SOCK]
    return subprocess.run([tmux_path(), *sock, "-f", conf if os.path.exists(conf) else "/dev/null", *args],
                          input=data, capture_output=True, timeout=timeout, env=safe_env())


def tmux_exists() -> bool:
    if not tmux_ok():
        return False
    try:
        return _tmux("has-session", "-t", TMUX_NAME).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def tmux_kill() -> None:
    """残っている tmux のコンソールを止める（持ち主の記録が無いのに残っていたときなど）。"""
    if tmux_ok():
        try:
            _tmux("kill-server")
        except (OSError, subprocess.SubprocessError):
            pass


class TmuxSession(_Base):
    """tmux の中でシェルを動かす。ボット（とその再起動）とは別に動き続け、起動し直したら attach=True でつなぎ直す。
    出力は tmux の pipe-pane で、名前つきパイプ（FIFO・中身はディスクに残らない）から受け取る（目印もそのまま届く）。
    画面全体・全部は tmux の画面（capture-pane）から取るので、再起動の前の分も見られる。"""
    persistent = True

    def __init__(self, owner: int, channel_id: int, attach: bool = False):
        self._common(owner, channel_id)
        self.dir = RUN_DIR
        os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
        os.chmod(RUN_DIR, 0o700)
        self._cache: dict = {}
        if not attach or not tmux_exists():
            tmux_kill()   # 新しく開く：前のものは残さない（設定もこのとき読ませる）
            _write600(os.path.join(RUN_DIR, "tmux.conf"), TMUX_CONF)
            rcfile = os.path.join(RUN_DIR, "rc")
            _write600(rcfile, RC)
            r = _tmux("new-session", "-d", "-s", TMUX_NAME, "-x", "200", "-y", "50", "-c", os.path.expanduser("~"),
                      "/bin/bash", "--noprofile", "--rcfile", rcfile, "-i")
            if r.returncode != 0:
                raise OSError("tmux のコンソールを開けませんでした：" + r.stderr.decode("utf-8", "replace")[:200])
        self._ready.set()   # tmux 版は、設定の読み込みを待たなくてよい（打った文字は tmux が受け取っておく）
        self._fifo = os.path.join(RUN_DIR, "out.fifo")
        try:
            os.remove(self._fifo)
        except OSError:
            pass
        os.mkfifo(self._fifo, 0o600)
        self._fd = os.open(self._fifo, os.O_RDWR | os.O_NONBLOCK)   # 自分も書き手として開く＝読む係が EOF で回り続けない
        self._stop = threading.Event()
        threading.Thread(target=self._fifo_reader, daemon=True, name="console-tmux-reader").start()
        _tmux("pipe-pane", "-t", TMUX_NAME)   # 前の受け口（再起動の前のもの）を外してから、つなぎ直す
        _tmux("pipe-pane", "-t", TMUX_NAME, f"cat >> '{self._fifo}'")

    def _fifo_reader(self) -> None:
        while not self._stop.is_set():
            try:
                r, _w, _x = select.select([self._fd], [], [], 1.0)
                if not r:
                    continue
                data = os.read(self._fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if data:
                self._feed(self._dec.decode(data))

    # ---- 入れる：文字は tmux のバッファ経由（コマンドの引数に出さない＝ps に見えない）、特別なキーは名前で
    def write(self, text: str) -> None:
        self.last_used = time.time()
        buf = ""

        def flush():
            nonlocal buf
            if buf:
                _tmux("load-buffer", "-b", "tnin", "-", data=buf.encode())
                _tmux("paste-buffer", "-d", "-b", "tnin", "-t", TMUX_NAME)
                buf = ""
        for ch in text:
            if ch == "\n":
                flush()
                _tmux("send-keys", "-t", TMUX_NAME, "Enter")
            elif ch in _KEYS:
                flush()
                _tmux("send-keys", "-t", TMUX_NAME, _KEYS[ch])
            else:
                buf += ch
        flush()

    def _cached(self, key: str, fn, ttl: float = 1.0):
        now = time.time()
        hit = self._cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        val = fn()
        self._cache[key] = (now, val)
        return val

    def alive(self) -> bool:
        return bool(self._cached("alive", tmux_exists))

    def pane_command(self) -> str:
        def ask():
            try:
                return _tmux("display", "-p", "-t", TMUX_NAME, "#{pane_current_command}").stdout.decode().strip()
            except (OSError, subprocess.SubprocessError):
                return ""
        return self._cached("cmd", ask)

    def running(self) -> bool:
        """目印で動いているか＋tmux から見たいま動いているプログラム（再起動のあと、目印を見逃したコマンドも分かる）。"""
        if super().running():
            return True
        cmd = self.pane_command()
        return bool(cmd) and cmd not in _SHELLS

    def screen_text(self, lines: int = SCREEN_LINES_TMUX) -> str:
        """いまの画面（前の出力も含めた最後の lines 行・tmux が覚えている分）。"""
        try:
            out = _tmux("capture-pane", "-p", "-J", "-t", TMUX_NAME, "-S", f"-{int(lines)}").stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return ""
        return clean(out).rstrip("\n")

    def full_text(self) -> str:
        try:
            out = _tmux("capture-pane", "-p", "-J", "-t", TMUX_NAME, "-S", "-", timeout=10).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return ""
        return clean(out).rstrip("\n")

    def detach(self) -> None:
        """ボットが止まるとき：受け口だけ外す（シェルは動かし続ける）。"""
        self._stop.set()
        try:
            _tmux("pipe-pane", "-t", TMUX_NAME)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            os.close(self._fd)
        except OSError:
            pass

    def close(self) -> None:
        self.detach()
        tmux_kill()
        self._drop_scripts()
        for name in ("out.fifo", "rc"):
            try:
                os.remove(os.path.join(RUN_DIR, name))
            except OSError:
                pass


def _write600(path: str, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


SCREEN_LINES = 22          # 「🖥 画面全体」で見せる行数（全部は「📄 全部」でファイルに）
LINE_CAP = 400             # 1行がこれより長いときだけ切る（ふつうの長い行は切らずに、Discord の折り返しに任せる）
TRANSCRIPT_MAX = 400_000
RESULT_SHOW = 1500         # 画面のメッセージに出す、直前の結果の文字数（最後の部分）


def _fence(text: str) -> str:
    return "```\n" + (text.replace("```", "ˋˋˋ") or " ") + "\n```"


def _tail(text: str, limit: int) -> tuple[str, bool]:
    """最後の limit 文字ぶん（行の途中から始めない）。戻り値 (見せる文, 前を省いたか)。"""
    lines = [ln if len(ln) <= LINE_CAP else ln[:LINE_CAP] + "…" for ln in text.rstrip("\n").split("\n")]
    out: list[str] = []
    size = 0
    for ln in reversed(lines):
        if out and size + len(ln) + 1 > limit:
            return "\n".join(reversed(out)), True
        out.append(ln[-limit:])
        size += len(ln) + 1
    return "\n".join(reversed(out)), False


def status_line(res: dict | None, waiting_pw: bool = False, now: float | None = None) -> str:
    now = time.time() if now is None else now
    if res is None:
        return "💤 まだ何も実行していません"
    if waiting_pw:
        return "🔐 パスワードを聞かれています（「🔐 パスワード」か、ここに1行打つ）"
    if res["rc"] is None:
        return f"⚙️ 実行中…（{int(now - res['t0'])}秒）"
    secs = max(0, int((res["t1"] or now) - res["t0"]))
    return (f"✅ 完了（{secs}秒）" if res["rc"] == 0 else f"❌ 終了コード {res['rc']}（{secs}秒）")


def result_message(res: dict | None, live: bool = True, waiting_pw: bool = False) -> str:
    """画面のメッセージ：直前のコマンドと、その結果だけ（前の出力は出さない）。2000文字に収める。"""
    head = ("🟢 **コンソール**" if live else "⚪ **コンソール（閉じました）**") + "｜" + status_line(res, waiting_pw)
    if res is None:
        return head + "\nここにコマンドを打ってください（何行でも貼れます）。\n-# 🖥 画面全体＝前の出力もまとめて見る／📄 全部＝ファイル"
    cmd = str(res.get("cmd") or "").replace("`", "ˋ")[:150]
    body, cut = _tail(res.get("out") or "", RESULT_SHOW)
    lines = len((res.get("out") or "").rstrip("\n").split("\n")) if res.get("out") else 0
    if not body.strip():
        body = "（実行中・まだ出力はありません）" if res["rc"] is None else "（出力なし）"
    foot = (f"\n-# ⬆️ もっと前＝この結果の前の部分（全{lines}行）／🖥 画面全体／📄 全部" if cut
            else "\n-# この結果だけを表示中。前の出力も見るには 🖥 画面全体／📄 全部")
    return f"{head}\n`$ {cmd}`\n{_fence(body)}{foot}"


def pages(text: str, size: int = 1800) -> list[str]:
    """結果を、最後から size 文字ずつに分ける（行の途中で切らない）。0番目が最後の部分。"""
    rest, out = (text or "").rstrip("\n"), []
    while rest:
        part, cut = _tail(rest, size)
        out.append(part)
        if not cut:
            break
        rest = rest[:len(rest) - len(part)].rstrip("\n")
    return out or [""]


class Screen:
    """画面のメッセージ（直前の結果）と、全部の出力の控え（transcript・「🖥 画面全体」「📄 全部」用）。"""

    def __init__(self):
        self.transcript = ""
        self.message = None
        self.pushed_down = False   # 画面より下にメッセージが来た（打った文字を消せなかった）→ 画面を出し直す
        self.dirty = False         # 控えは増えたが、まだ画面に出していない
        self.shown = ""            # いま画面に出している文（同じなら書き換えない）

    def feed(self, new: str) -> str:
        self.transcript = (self.transcript + new)[-TRANSCRIPT_MAX:]
        return self.view()

    def view(self) -> str:
        """前の出力も含めた、最後の SCREEN_LINES 行（🖥 画面全体）。"""
        lines = [ln if len(ln) <= LINE_CAP else ln[:LINE_CAP] + "…" for ln in self.transcript.split("\n")][-SCREEN_LINES:]
        text = "\n".join(lines)
        return text[-CHUNK:]

    @staticmethod
    def render(text: str, live: bool = True) -> str:
        head = "🖥 **画面全体**（前の出力も含めた最後の行）" if live else "⚪ **コンソール（閉じました）**"
        return head + "\n" + _fence(text)
