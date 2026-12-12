"""🔑 Muse の SSH 入口（2026-12-08・オーナーの指示「Muse が Mac の Claude みたいに、直接 Mac に入って操作できるように」）。

- Muse 専用の sshd を**この Mac の中だけ**（127.0.0.1:2222）で動かす。鍵でしか入れない（パスワードは不可）。root では動かさない
  （sudo 不要・ログインできるのはこの Mac のユーザーだけ）。
- 外からは **Tor の秘密のアドレス（.onion）** 経由でだけ届く（ルーター・ファイアウォールの設定は変えない）。
  お店のツムツム用の Tor（9050）とは別の Tor を動かす（こちらは SocksPort 0＝出口には使わない）。
- 設定・鍵・ログは**リポジトリ外**の ~/catsdaiko-host/muse-ssh/。
- 開く・閉じるは Discord の「🤝 Muse」パネル（開くのは暗証番号＋6桁）。お店のボットが1分ごとに見張り、開いているのに止まっていれば起こす。
- Muse の公開鍵は muse-bridge のお願い `register_ssh_key` で届き、オーナーの ✅（＋暗証番号）で登録する。ログインがあったら「🤝｜muse」に知らせる。
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
from pathlib import Path

DIR = Path(os.environ.get("MUSE_SSH_DIR") or (Path.home() / "catsdaiko-host" / "muse-ssh"))
PORT = 2222
USER = os.environ.get("USER") or "nakayamatoshirou"
TOR = "/opt/homebrew/opt/tor/bin/tor"
SSHD = "/usr/sbin/sshd"
KEY_RE = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com) [A-Za-z0-9+/=]{40,4000}( [^\n\r]{0,100})?$")
PATH_ENV = "/opt/homebrew/bin:/opt/homebrew/sbin:" + str(Path.home() / ".local" / "bin") + ":/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def _write_config() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    for sub in ("tor-data", "onion"):
        (DIR / sub).mkdir(exist_ok=True)
    for p in (DIR, DIR / "tor-data", DIR / "onion"):
        os.chmod(p, 0o700)
    host = DIR / "host_ed25519"
    if not host.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(host), "-C", "muse-ssh-host"], check=True)
    ak = DIR / "authorized_keys"
    if not ak.exists():
        ak.touch()
    os.chmod(ak, 0o600)
    (DIR / "sshd_config").write_text("\n".join([
        f"Port {PORT}", "ListenAddress 127.0.0.1", f"HostKey {host}", f"PidFile {DIR / 'sshd.pid'}",
        f"AuthorizedKeysFile {ak}", f"AllowUsers {USER}",
        "PubkeyAuthentication yes", "PasswordAuthentication no", "KbdInteractiveAuthentication no", "UsePAM no",
        "PermitRootLogin no", "StrictModes no", "AllowAgentForwarding no", "AllowTcpForwarding no", "X11Forwarding no",
        "PermitTunnel no", "ClientAliveInterval 60", "LogLevel INFO", "Subsystem sftp /usr/libexec/sftp-server",
        f"SetEnv PATH={PATH_ENV}", ""]), encoding="utf-8")
    (DIR / "torrc").write_text("\n".join([
        "SocksPort 0", f"DataDirectory {DIR / 'tor-data'}", f"HiddenServiceDir {DIR / 'onion'}",
        f"HiddenServicePort 22 127.0.0.1:{PORT}", f"Log notice file {DIR / 'tor.log'}",
        # 2026-12-12 オーナー「もっと最速に」：シングルオニオン（Mac 側の遠回り＝3ホップをやめる・アドレスはそのまま）。
        # 入れる人・入れる道は変わらない（鍵だけ・この入口だけ）。代わりに「この入口がこの Mac だ」と隠す力は弱くなる。
        "HiddenServiceSingleHopMode 1", "HiddenServiceNonAnonymousMode 1", ""]), encoding="utf-8")


def _pid_alive(name: str) -> int:
    try:
        pid = int((DIR / name).read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return 0


def running() -> dict:
    return {"sshd": bool(_pid_alive("sshd.pid")), "tor": bool(_pid_alive("tor.pid"))}


def start() -> str:
    """止まっているものだけ起こす（どちらも自分で裏に回る＝ボットの再起動では止まらない）。"""
    _write_config()
    r = running()
    if not r["sshd"]:
        subprocess.run([SSHD, "-f", str(DIR / "sshd_config"), "-E", str(DIR / "sshd.log")], check=True, timeout=20)
    if not r["tor"]:
        subprocess.run([TOR, "-f", str(DIR / "torrc"), "--RunAsDaemon", "1", "--PidFile", str(DIR / "tor.pid")],
                       check=True, timeout=60, capture_output=True)
    return "起動しました。" if not all(r.values()) else "動いています。"


def stop() -> str:
    """両方止める。入っている Muse の接続も切る（sshd の子＝接続ごとのプロセスも終わらせる）。"""
    for name in ("sshd.pid", "tor.pid"):
        pid = _pid_alive(name)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    subprocess.run(["pkill", "-f", f"^sshd: {USER}"], capture_output=True)   # 接続中のセッション
    return "止めました。"


def onion() -> str:
    try:
        return (DIR / "onion" / "hostname").read_text().strip()
    except OSError:
        return ""


def keys() -> list[str]:
    try:
        return [x for x in (DIR / "authorized_keys").read_text().splitlines() if x.strip()]
    except OSError:
        return []


def check_key(key: str) -> str:
    """まちがいの文（空ならよい）。鍵は1つだけ（改行があれば断る）。"""
    raw = str(key or "").strip()
    if "\n" in raw or "\r" in raw:
        return "公開鍵は1つだけ・1行で送ってください。"
    key = " ".join(raw.split())
    if not KEY_RE.match(key):
        return "公開鍵の形ではありません（`ssh-ed25519 AAAA… コメント` の1行。秘密鍵は送らないでください）。"
    return ""


def fingerprint(key: str) -> str:
    p = subprocess.run(["ssh-keygen", "-lf", "-"], input=key + "\n", capture_output=True, text=True, timeout=10)
    return p.stdout.strip() or "（指紋を出せませんでした）"


def add_key(key: str) -> str:
    key = " ".join(str(key or "").split())
    err = check_key(key)
    if err:
        return "⚠️ " + err
    _write_config()
    have = keys()
    if any(k.split()[:2] == key.split()[:2] for k in have):
        return "✅ その鍵はもう登録してあります。"
    with open(DIR / "authorized_keys", "a", encoding="utf-8") as f:
        f.write(key + "\n")
    return f"✅ 鍵を登録しました（{fingerprint(key)}）。"


def clear_keys() -> str:
    _write_config()
    (DIR / "authorized_keys").write_text("", encoding="utf-8")
    return "🗑 登録した鍵をすべて消しました（もう誰も入れません）。"


def how_to() -> str:
    """Muse に渡す入り方（結果ファイルに書く。秘密は入っていない：入るには登録した鍵が要る）。"""
    h = onion() or "（まだアドレスができていません。入口を開いて1〜2分待ってから、もう一度）"
    return (f"アドレス：{h}\nユーザー：{USER}\nポート：22（Tor の秘密のアドレス経由）\n\n"
            "入り方（Muse の端末で）：\n"
            "  1. Tor を入れて動かす（例：apt-get install -y tor netcat-openbsd && tor &）。SOCKS は 127.0.0.1:9050\n"
            f"  2. ssh -i <登録した鍵の秘密鍵> -o ProxyCommand='nc -X 5 -x 127.0.0.1:9050 %h %p' {USER}@{h}\n"
            "入ったら：お店の作業フォルダは ~/ClaudeProjects/catsdaiko5-beta（本番がそのまま動いている）。最初に CLAUDE.md を読む。\n"
            "再起動は touch ~/catsdaiko-host/restart.request。秘密（~/.catsdaiko5.env など）を外に出さない・コミットしない。")


def new_logins(offset: int) -> tuple[list[str], int]:
    """sshd のログの、前回の続きから「入った」行を拾う。戻り値は（行, 新しい位置）。"""
    p = DIR / "sshd.log"
    try:
        size = p.stat().st_size
    except OSError:
        return [], 0
    if offset > size:
        offset = 0
    with open(p, "rb") as f:
        f.seek(offset)
        data = f.read(200_000).decode("utf-8", "replace")
    out = [ln.strip() for ln in data.splitlines() if "Accepted publickey" in ln]
    return out[-5:], offset + len(data.encode("utf-8"))
