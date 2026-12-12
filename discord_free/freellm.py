"""🆓 FreeLLM（無料の AI をまとめて1つの窓口にする中継サーバー・2026-12-12 オーナー「①の導入を進めて」）。

- 本体はリポジトリの外：~/catsdaiko-host/freellm/src（github.com/Devansh-365/freellm を読んでから使っている。
  外への通信は各 AI の会社の窓口だけ。受け付けはこの Mac の中だけ＝127.0.0.1:3399 に1行直してある）。
- 設定・合言葉・各社の API キー：~/catsdaiko-host/freellm/run/env（権限600・リポジトリに入れない）。ログ：~/catsdaiko-host/logs/freellm.log。
- お店のボットが1分ごとに見張って、止まっていれば起こす（X自動化と同じ考え方。Mac の再起動のあとも動くように）。
- 使い方（OpenAI と同じ形）：POST http://127.0.0.1:3399/v1/chat/completions・Authorization: Bearer <FREELLM_API_KEY>・model は free／free-fast／free-smart。
"""
from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

HOME = Path(os.environ.get("FREELLM_HOME") or (Path.home() / "catsdaiko-host" / "freellm"))
GATEWAY = HOME / "src" / "apps" / "gateway"
ENV_FILE = HOME / "run" / "env"
PID_FILE = HOME / "run" / "pid"
LOG_FILE = Path.home() / "catsdaiko-host" / "logs" / "freellm.log"
NODE = "/opt/homebrew/bin/node"


def installed() -> bool:
    return (GATEWAY / "dist" / "index.mjs").exists() and ENV_FILE.exists()


def read_env() -> dict:
    out = {}
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def pid() -> int:
    try:
        p = int(PID_FILE.read_text().strip())
        os.kill(p, 0)
        return p
    except (OSError, ValueError):
        return 0


def start() -> int:
    """止まっていれば起こす（ボットとは別のプロセスグループ＝ボットの再起動で巻き込まない）。戻り値はプロセス番号。"""
    p = pid()
    if p or not installed():
        return p
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
    env.update(read_env())
    env.setdefault("HOST", "127.0.0.1")
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "ab") as log:
        proc = subprocess.Popen([NODE, "--enable-source-maps", "./dist/index.mjs"], cwd=str(GATEWAY), env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    PID_FILE.write_text(str(proc.pid))
    os.chmod(PID_FILE, 0o600)
    return proc.pid


def stop() -> bool:
    p = pid()
    if not p:
        return True
    try:
        os.kill(p, signal.SIGTERM)
    except OSError:
        pass
    return True


def providers() -> list[str]:
    """API キーが入っている AI の会社（名前だけ。キーそのものは返さない）。"""
    env = read_env()
    names = {"GROQ_API_KEY": "Groq", "GEMINI_API_KEY": "Gemini", "NVIDIA_NIM_API_KEY": "NVIDIA NIM", "CLOUDFLARE_API_KEY": "Cloudflare",
             "OPENROUTER_API_KEY": "OpenRouter", "ZAI_API_KEY": "Z.ai", "NOVA_API_KEY": "Amazon Nova", "REQUESTY_API_KEY": "Requesty",
             "OLLAMA_API_KEY": "Ollama"}
    return [v for k, v in names.items() if env.get(k)]
