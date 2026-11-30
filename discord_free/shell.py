"""対話できるコンソール：Mac の上で本物のシェル（疑似端末 pty）を動かし、Discord のチャンネルを画面と入力欄にする。

- 開くとき：「▶️ コンソールを開く」→ 暗証番号（console.py と同じ）。開いているあいだは、管理者がコンソールのチャンネルに
  打った文字がそのままシェルに入る（python・質問してくるプログラムなど、対話するものにも答えられる）。
  チャンネルに直接打つには、Discord の Developer Portal で「MESSAGE CONTENT INTENT」をオンにする必要がある。
  オフのときは「⌨️ 入力」ボタン（フォーム）から入れる（どちらでも同じ）。
- 出力は「画面」のメッセージにまとめて書き足す（1.5秒ごと。長くなったら次のメッセージへ）。色などの制御文字は取り除く。
- 特別な入力：`^C`（中断）・`^D`（入力の終わり）・`^Z`。ボタン：「⛔ Ctrl+C」「⏹ 閉じる」。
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


def to_input(text: str) -> str:
    """Discord に打った文字 → シェルに送る文字（`^C` などは制御文字に。それ以外は最後に改行）。"""
    t = text.strip("\n")
    if t.strip() in SPECIAL:
        return SPECIAL[t.strip()]
    return t + "\n"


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


class Screen:
    """出力を Discord のメッセージに書き足していく（1つのメッセージは CHUNK 文字まで。超えたら次へ）。"""

    def __init__(self):
        self.text = ""
        self.message = None

    def feed(self, new: str) -> tuple[str, bool]:
        """新しい出力を足す。戻り値 (このメッセージに出す文, 新しいメッセージにするか)。"""
        if len(self.text) + len(new) > CHUNK:
            self.text = new[-CHUNK:]
            return self.text, True
        self.text += new
        return self.text, False

    @staticmethod
    def render(text: str) -> str:
        return "```\n" + (text.replace("```", "ˋˋˋ") or " ") + "\n```"
