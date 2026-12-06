"""対話できるコンソール：Mac の上で本物のシェル（疑似端末 pty）を動かし、Discord のチャンネルを画面と入力欄にする。

- 開くとき：「▶️ コンソールを開く」→ 暗証番号（console.py と同じ）。開いているあいだは、管理者がコンソールのチャンネルに
  打った文字がそのままシェルに入る（python・質問してくるプログラムなど、対話するものにも答えられる）。
  チャンネルに直接打つには、Discord の Developer Portal で「MESSAGE CONTENT INTENT」をオンにする必要がある。
  オフのときは「⌨️ 入力」ボタン（フォーム）から入れる（どちらでも同じ）。
- 出力は「画面」のメッセージにまとめて書き足す（1.5秒ごと。長くなったら次のメッセージへ）。色などの制御文字は取り除く。
- 特別な入力：`^C`（中断）・`^D`（入力の終わり）・`^Z`。ボタン：「⛔ Ctrl+C」「⏹ 閉じる」。
- sudo：ふつうに `sudo …` と打つと、Mac のパスワードを聞かれる。そのとき打った1行はパスワードとして扱い、
  チャンネルからすぐ消し、記録にも残さない（画面の「🔐 パスワード」フォームからでもよい）。パスワードはどこにも保存しない
  （sudo が5分ほど覚えるだけ）。
- 守り：シェルに渡す環境変数から、トークン・鍵・パスワードらしいものを抜く（`env` で漏れない）。15分さわらなければ自動で閉じる。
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

IDLE_CLOSE = 15 * 60
CHUNK = 1800
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[@-Z\\-_]|\r")
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|_KEY$|^KEY|API_KEY|PIN$|ENCRYPTION", re.I)
SPECIAL = {"^C": "\x03", "^D": "\x04", "^Z": "\x1a", "^\\": "\x1c"}


_PW_PROMPT = re.compile(r"(?:^|\n)[^\n]*(?:[Pp]assword|パスワード)[^\n]*:\s*$")


def asks_password(transcript: str) -> bool:
    """いまパスワードを聞かれているか（sudo の「Password:」など。出力の最後の行で見る）。"""
    return bool(_PW_PROMPT.search(transcript[-300:]))


def clean(text: str) -> str:
    """制御文字（色・カーソル移動）を取り除く。バックスペースは1文字消す。"""
    text = _ANSI.sub("", text)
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


class Session:
    """1つのシェル。出力はたまったものを take() で取り出す。"""

    def __init__(self, owner: int, channel_id: int):
        import pty
        self.owner, self.channel_id = owner, channel_id
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(["/bin/bash", "--noprofile", "--norc", "-i"], stdin=slave, stdout=slave, stderr=slave,
                                     cwd=os.path.expanduser("~"), env=safe_env(), start_new_session=True, close_fds=True)
        os.close(slave)
        self._buf: list[str] = []
        self._lock = threading.Lock()
        self.last_used = time.time()
        self.started = time.time()
        threading.Thread(target=self._reader, daemon=True, name="console-reader").start()

    def _reader(self):
        while True:
            try:
                r, _w, _x = select.select([self.master], [], [], 1.0)
                if not r:
                    if self.proc.poll() is not None:
                        break
                    continue
                data = os.read(self.master, 4096)
            except OSError:
                break
            if not data:
                break
            with self._lock:
                self._buf.append(data.decode("utf-8", "replace"))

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

    def write(self, text: str) -> None:
        self.last_used = time.time()
        os.write(self.master, text.encode())

    def interrupt(self) -> None:
        self.write("\x03")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def idle(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) - self.last_used > IDLE_CLOSE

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


SCREEN_LINES = 22          # iPhone の画面に収まる行数（最後のこれだけを見せる。全部は「📄 全部」でファイルに）
LINE_WIDTH = 120
TRANSCRIPT_MAX = 400_000


class Screen:
    """1つのメッセージを端末の画面のように書き換える（最後の SCREEN_LINES 行だけ）。全部の出力は transcript に控える。"""

    def __init__(self):
        self.transcript = ""
        self.message = None
        self.pushed_down = False   # 打った文字が画面より下に来た → 画面を出し直す
        self.dirty = False         # 控えは増えたが、まだ画面に出していない

    def feed(self, new: str) -> str:
        self.transcript = (self.transcript + new)[-TRANSCRIPT_MAX:]
        return self.view()

    def view(self) -> str:
        lines = [ln[:LINE_WIDTH] for ln in self.transcript.split("\n")][-SCREEN_LINES:]
        text = "\n".join(lines)
        return text[-CHUNK:]

    @staticmethod
    def render(text: str, live: bool = True) -> str:
        head = "🟢 **コンソール**（最後の行だけ表示・全部は「📄 全部」）" if live else "⚪ **コンソール（閉じました）**"
        return head + "\n```\n" + (text.replace("```", "ˋˋˋ") or " ") + "\n```"
