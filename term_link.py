"""VPS の管理画面のターミナル：Mac（discord-free の discord_free/webterm.py）とブラウザ（static/term.js）の中継。

- Mac は開いているあいだ /api/mac/term へ短い間隔で POST する：{sid, out（base64）, alive}。
  ここは、Mac の出力をためてブラウザに渡し、ブラウザの入力・画面の大きさ・閉じる をまとめて Mac に返す。
  Mac から出力が来なかったときは、ブラウザの入力を少し待ってから返す（long-poll）＝打った文字がすぐ届く。
- ブラウザは /admin/api/term を long-poll して出力を受け取り、打った文字を /admin/api/term/in に送る（admin_v2.py）。
- **何もディスクに書かない**（打った文字・画面の中身はメモリを通るだけ）。たまる量にも上限をつける。
- gunicorn は1プロセス（スレッド）なので、Condition で待ち合わせる。待つ時間は短く（Mac 1.5秒・ブラウザ 1秒）。
"""
from __future__ import annotations

import base64
import threading
import time

MAC_WAIT = 1.5
BROWSER_WAIT = 1.0
OUT_KEEP = 2 * 1024 * 1024      # ブラウザが取りに来なくても、これ以上はためない（古いものから捨てる）
IN_MAX = 64 * 1024
MAC_ALIVE = 6.0                 # これだけ Mac から来なければ「つながっていない」

_cv = threading.Condition()
_s: dict = {}


def _reset(sid: str = "") -> None:
    _s.clear()
    _s.update(sid=sid, chunks=[], next=0, size=0, inbuf=bytearray(), resize=None, close=False, alive=False, last_mac=0.0)


_reset()


def mac_exchange(body: dict, wait: float = MAC_WAIT, now: float | None = None) -> dict:
    """Mac から：出力を受け取り、ブラウザの入力などを返す。"""
    sid = str(body.get("sid") or "")[:40]
    try:
        out = base64.b64decode(str(body.get("out") or ""))[:1024 * 1024]
    except ValueError:
        out = b""
    alive = bool(body.get("alive"))
    with _cv:
        if sid != _s["sid"]:
            _reset(sid)                         # 新しいターミナル
        _s["last_mac"] = time.time() if now is None else now
        _s["alive"] = alive
        if out:
            _s["chunks"].append((_s["next"], out))
            _s["next"] += 1
            _s["size"] += len(out)
            while _s["size"] > OUT_KEEP and len(_s["chunks"]) > 1:
                _seq, old = _s["chunks"].pop(0)
                _s["size"] -= len(old)
        _cv.notify_all()
        if not out and alive and not (_s["inbuf"] or _s["resize"] or _s["close"]) and wait > 0:
            _cv.wait(timeout=wait)
        res = {"in": base64.b64encode(bytes(_s["inbuf"])).decode(), "resize": _s["resize"], "close": _s["close"]}
        _s["inbuf"] = bytearray()
        _s["resize"] = None
        if _s["close"]:
            _s["close"] = False                 # Mac に伝えた（Mac が閉じて alive=False を送ってくる）
        return res


def browser_poll(since: int, wait: float = BROWSER_WAIT, now: float | None = None) -> dict:
    """ブラウザへ：since 番より新しい出力。無ければ少し待つ。"""
    with _cv:
        if _s["alive"] and not any(seq >= since for seq, _b in _s["chunks"]) and wait > 0:
            _cv.wait(timeout=wait)
        now = time.time() if now is None else now
        first = _s["chunks"][0][0] if _s["chunks"] else _s["next"]
        start = max(int(since), first)
        return {"sid": _s["sid"], "alive": bool(_s["alive"] and now - _s["last_mac"] < MAC_ALIVE),
                "chunks": [base64.b64encode(b).decode() for seq, b in _s["chunks"] if seq >= start],
                "next": _s["next"], "first": first, "gap": int(since) < first}


def browser_input(data: bytes) -> bool:
    with _cv:
        if not _s["sid"] or len(_s["inbuf"]) + len(data) > IN_MAX:
            return False
        _s["inbuf"] += data
        _cv.notify_all()
        return True


def browser_resize(rows: int, cols: int) -> None:
    with _cv:
        _s["resize"] = [max(5, min(int(rows), 200)), max(20, min(int(cols), 400))]
        _cv.notify_all()


def browser_close() -> None:
    with _cv:
        if _s["sid"]:
            _s["close"] = True
            _cv.notify_all()


def status(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with _cv:
        return {"sid": _s["sid"], "alive": bool(_s["alive"] and now - _s["last_mac"] < MAC_ALIVE)}
