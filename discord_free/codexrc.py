"""📱 Codex のリモート操作（iPhone の Codex アプリからこの Mac を使う）を常駐させる（2026-12-12 オーナー「Codex も Claude と同じように永久常駐に」）。

- Claude の常駐は LaunchDaemon（root・オーナーがコンソールで入れたもの）。こちらは sudo を使えないので、
  お店のボット（Mac の起動と同時に動く）が1分ごとに見張って、止まっていれば `codex remote-control start` で起こす。
- 動いているかは、Codex の窓口（~/.codex/app-server-control/app-server-control.sock）につながるかで見る。
- iPhone とつなぐコードは `codex remote-control pair`（短い時間だけ使える）。止めるときは設定 codex_rc_on=False（ボットはもう起こさない）
  ＋ `codex remote-control stop`。
"""
from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path

CODEX = "/opt/homebrew/bin/codex"
SOCK = Path.home() / ".codex" / "app-server-control" / "app-server-control.sock"


def installed() -> bool:
    return os.path.exists(CODEX)


def running() -> bool:
    """Codex の常駐の窓口につながるか。"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(str(SOCK))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
    env["PATH"] = "/opt/homebrew/bin:" + env.get("PATH", "/usr/bin:/bin")
    return env


def start() -> str:
    """常駐を起こす（Codex 自身が裏に回る＝ボットの再起動では止まらない）。戻り値は結果の1行。"""
    p = subprocess.run([CODEX, "remote-control", "start"], capture_output=True, text=True, timeout=120, env=_env(),
                       stdin=subprocess.DEVNULL)
    out = (p.stdout + p.stderr).strip().splitlines()
    return next((x for x in out if "available for remote control" in x), out[-1] if out else f"終了コード {p.returncode}")


def pair() -> str:
    """iPhone とつなぐ短い時間だけのコード（常駐していなければ先に起こす）。"""
    if not running():
        start()
    p = subprocess.run([CODEX, "remote-control", "pair"], capture_output=True, text=True, timeout=60, env=_env(),
                       stdin=subprocess.DEVNULL)
    for line in (p.stdout + p.stderr).splitlines():
        if line.startswith("Pairing code:"):
            return line.split(":", 1)[1].strip()
    raise RuntimeError("ペアリングのコードを出せませんでした")
