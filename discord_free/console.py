"""Mac の遠隔操作（管理パネル「🖥 遠隔操作」）：決まった操作のボタンと、自由なコマンドのコンソール。

安全のための決まり（オーナーが「ボタン＋自由なコマンド」を選んだ。Discord のアカウントが乗っ取られても被害を抑える）：
- 押せるのは管理者だけ（DISCORD_OWNER_IDS）。画面は押した本人にしか見えない。
- 自由なコマンドと Mac の再起動は、毎回「暗証番号」＋「本当に実行しますか？」の確認。暗証番号は Mac 側にハッシュだけを保存
  （最初の1回だけ、Discord から決める。変えるときは今の番号が要る）。
- 暗証番号を3回まちがえると1時間ロックし、管理者に知らせる。
- 実行したものは全部、記録（ログファイル）と通知チャンネルに残す。
- コマンドは Mac のふつうのユーザーとして動く。sudo は対話コンソールで使える（Mac のパスワードを聞かれたら、その1行は消して記録しない）。
  操作メニューのコマンドは60秒で打ち切る。
"""
from __future__ import annotations

import asyncio
import os
import hashlib
import hmac
import secrets
import time
from pathlib import Path

PIN_MIN, PIN_MAX = 6, 32
LOCK_AFTER, LOCK_FOR = 3, 3600
CMD_TIMEOUT = 60
OUT_MAX = 1800
KEEP_BYTES = 256 * 1024   # コマンドの出力は、最後のこれだけ持つ
HOST_DIR = Path.home() / "catsdaiko-host"
LOG_FILE = HOST_DIR / "logs" / "app.log"
AUDIT_FILE = HOST_DIR / "logs" / "console_audit.log"


# ---------------------------------------------------------------- 暗証番号（ハッシュだけ保存）
def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()


def pin_set(settings) -> bool:
    return bool((settings.get("console_pin") or {}).get("hash"))


def set_pin(settings, pin: str) -> str:
    pin = str(pin or "").strip()
    if not (PIN_MIN <= len(pin) <= PIN_MAX):
        return f"暗証番号は {PIN_MIN}〜{PIN_MAX} 文字にしてください。"
    if pin.isdigit() and len(set(pin)) == 1:
        return "同じ数字だけの番号は使えません。"
    salt = secrets.token_hex(16)
    settings.set("console_pin", {"salt": salt, "hash": _hash(pin, salt), "at": time.time()})
    settings.set("console_fails", [])
    return ""


def fails_key(scope: str = "") -> str:
    """まちがいの回数を数える場所。VPS から来たまちがいは別に数える（VPS 側でわざとまちがえ続けて、Discord 側の
    お金の操作・遠隔操作までロックさせる、をできなくする）。"""
    return "console_fails_vps" if scope == "vps" else "console_fails"


def locked_minutes(settings, now: float | None = None, scope: str = "") -> int:
    now = time.time() if now is None else now
    fails = [t for t in settings.get(fails_key(scope)) or [] if now - t < LOCK_FOR]
    if len(fails) < LOCK_AFTER:
        return 0
    return max(1, int((fails[-LOCK_AFTER] + LOCK_FOR - now) // 60) + 1)


def check_pin(settings, pin: str, now: float | None = None, reset: bool = True, scope: str = "") -> tuple[bool, str]:
    """戻り値 (合っているか, まちがえたときの文)。ロック中は合っていても通さない。"""
    now = time.time() if now is None else now
    key = fails_key(scope)
    mins = locked_minutes(settings, now, scope)
    if mins:
        return False, f"暗証番号を続けてまちがえたため、あと約{mins}分は使えません。"
    rec = settings.get("console_pin") or {}
    if not rec.get("hash"):
        return False, "先に暗証番号を決めてください（「🔑 暗証番号を決める」）。"
    if hmac.compare_digest(_hash(str(pin or "").strip(), rec["salt"]), rec["hash"]):
        if reset:   # 2段目があるときは、2段目まで通ってから数え直す（暗証番号だけ合っても、6桁のまちがいは消さない）
            settings.set(key, [])
        return True, ""
    fails = [t for t in settings.get(key) or [] if now - t < LOCK_FOR] + [now]
    settings.set(key, fails)
    left = LOCK_AFTER - len(fails)
    return False, ("暗証番号がちがいます。" + (f"あと{left}回まちがえると1時間ロックします。" if left > 0 else "1時間ロックしました。"))


# ---------------------------------------------------------------- 2段階目：iPhone の認証コード（TOTP・30秒ごとに変わる6桁）
# iPhone の「パスワード」アプリ（認証コード）や Google Authenticator に登録して使う。秘密の鍵は Mac の設定にだけ置く。
import base64  # noqa: E402
import struct  # noqa: E402

TOTP_STEP, TOTP_DIGITS, TOTP_WINDOW = 30, 6, 1


def totp_code(secret: str, counter: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS).zfill(TOTP_DIGITS)


def totp_on(settings) -> bool:
    return bool((settings.get("console_totp") or {}).get("secret"))


def totp_begin(settings) -> str:
    """登録を始める（まだ有効にしない）。戻り値は新しい鍵（iPhone に登録してもらう）。"""
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    settings.set("console_totp_pending", {"secret": secret, "at": time.time()})
    return secret


def totp_uri(secret: str) -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote('TN SHOP:Mac遠隔操作')}?secret={secret}&issuer={quote('TN SHOP')}&digits=6&period=30"


def totp_qr_png(secret: str) -> bytes | None:
    try:
        import io

        import segno
    except ImportError:
        return None
    buf = io.BytesIO()
    segno.make(totp_uri(secret), error="m").save(buf, kind="png", scale=8, border=3)
    return buf.getvalue()


def _match(secret: str, code: str, now: float, last: int) -> int | None:
    """合っていればその時刻の番号（同じコードの使い回しは不可＝last 以下は通さない）。"""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != TOTP_DIGITS:
        return None
    c0 = int(now // TOTP_STEP)
    for c in range(c0 - TOTP_WINDOW, c0 + TOTP_WINDOW + 1):
        if c > last and hmac.compare_digest(totp_code(secret, c), code):
            return c
    return None


def totp_activate(settings, code: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    pend = settings.get("console_totp_pending") or {}
    if not pend.get("secret") or now - float(pend.get("at") or 0) > 900:
        return False
    c = _match(pend["secret"], code, now, -1)
    if c is None:
        return False
    settings.set("console_totp", {"secret": pend["secret"], "at": now, "last": c})
    settings.set("console_totp_pending", {})
    return True


def totp_off(settings) -> None:
    settings.set("console_totp", {})


UNLOCK_FOR = 30 * 60   # コンソールを開くのに一度通したら、この時間は暗証番号なしで開き直せる（本人だけ）


def unlock(settings, uid: int, now: float | None = None) -> None:
    now = time.time() if now is None else now
    settings.set("console_unlock", {"uid": int(uid), "until": now + UNLOCK_FOR})


def unlocked(settings, uid: int, now: float | None = None) -> int:
    """暗証番号なしで開き直せる残りの分（0 なら要る）。通した本人だけ。"""
    now = time.time() if now is None else now
    rec = settings.get("console_unlock") or {}
    if int(rec.get("uid") or 0) != int(uid) or now >= float(rec.get("until") or 0):
        return 0
    return max(1, int((float(rec["until"]) - now) // 60))


def lock(settings) -> None:
    settings.set("console_unlock", {})


def check_auth(settings, pin: str, code: str = "", now: float | None = None, scope: str = "") -> tuple[bool, str]:
    """暗証番号（1段目）＋認証コード（2段目。登録しているときだけ）。どちらのまちがいもロックの回数に数える。
    scope="vps"：VPS から来た分は、まちがいの回数を別に数える。"""
    now = time.time() if now is None else now
    key = fails_key(scope)
    two = totp_on(settings)
    ok, why = check_pin(settings, pin, now, reset=not two, scope=scope)
    if not ok or not two:
        return ok, why
    rec = settings.get("console_totp") or {}
    c = _match(rec["secret"], code, now, int(rec.get("last", -1)))
    if c is None:
        if _match(rec["secret"], code, now, -1) is not None:   # 正しいが、もう使ったコード → まちがいには数えない（続けて操作する人をロックしない）
            return False, "この認証コード（6桁）は、もう使いました。次のコードに変わるまで（最大30秒）待って、新しい6桁を入れてください。"
        fails = [t for t in settings.get(key) or [] if now - t < LOCK_FOR] + [now]
        settings.set(key, fails)
        left = LOCK_AFTER - len(fails)
        return False, ("認証コード（iPhone の6桁）がちがうか、もう使ったコードです。"
                       + (f"あと{left}回まちがえると1時間ロックします。" if left > 0 else "1時間ロックしました。"))
    settings.set("console_totp", {**rec, "last": c})   # 同じコードはもう使えない
    settings.set(key, [])
    return True, ""


# ---------------------------------------------------------------- 実行
def audit(who: int, what: str) -> None:
    try:
        AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(AUDIT_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)   # 新しく作るときから本人だけ読める
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{who}\t{what}\n")
    except OSError:
        pass


LOG_ROTATE_BYTES = 5 * 1024 * 1024   # これを超えたら古い分を .1 に退避（1世代だけ残す）


def secure_logs() -> list[str]:
    """起動時に1回：ログを本人だけ読める形にし（ファイル600・フォルダ700）、大きいものは .1 に退避して空にする。
    退避は「写してから中身を空にする」（launchd が開いたままの app.log にも効く）。戻り値は行ったことの一覧（秘密は含まない）。"""
    import shutil
    done = []
    logs = LOG_FILE.parent
    try:
        logs.mkdir(parents=True, exist_ok=True)
        os.chmod(logs, 0o700)
    except OSError:
        pass
    for f in sorted(logs.glob("*.log")):
        try:
            if f.stat().st_size > LOG_ROTATE_BYTES:
                old = f.with_suffix(f.suffix + ".1")
                shutil.copyfile(f, old)
                os.chmod(old, 0o600)
                with open(f, "r+b") as h:
                    h.truncate(0)
                done.append(f"rotate:{f.name}")
            os.chmod(f, 0o600)
        except OSError:
            continue
    for f in logs.glob("*.log.*"):
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    return done


async def run_shell(cmd: str, timeout: int = CMD_TIMEOUT) -> tuple[int | None, str]:
    """コマンドを動かして (終了コード, 出力) を返す。時間切れなら打ち切って None。
    出力は最後の KEEP_BYTES だけ持つ（見せるのはもともと最後の OUT_MAX 文字だけ。`yes` のように出し続けるコマンドでも、
    全部をメモリに溜めてボットごと落ちる、を起こさない）。"""
    proc = await asyncio.create_subprocess_shell(cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                 cwd=str(Path.home()), stdin=asyncio.subprocess.DEVNULL,
                                                 start_new_session=True)
    buf = bytearray()
    cut = False

    async def pump():
        nonlocal cut
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > KEEP_BYTES:
                del buf[:len(buf) - KEEP_BYTES]
                cut = True
        await proc.wait()

    try:
        await asyncio.wait_for(pump(), timeout=timeout)
    except asyncio.TimeoutError:
        import os
        import signal
        try:   # シェルだけでなく、その子（パイプの先など）もまとめて止める
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        await proc.wait()
        return None, f"（{timeout}秒で打ち切りました）"
    out = bytes(buf).decode("utf-8", "replace")
    return proc.returncode, ("…（出力が多いので前を省きました）\n" + out if cut else out)


def clip(text: str, limit: int = OUT_MAX) -> str:
    text = text.strip() or "（出力なし）"
    return text if len(text) <= limit else "…（前を省略）\n" + text[-limit:]


# 決まった操作（ボタン）。値は (説明, コマンド, 確認・暗証番号が要るか)
FIXED = {
    "log": ("📜 ログの最後40行", f"tail -n 40 '{LOG_FILE}'", False),
    "disk": ("💾 ディスクの内訳", f"df -h ~ | tail -1; du -sh '{HOST_DIR}'/data/* '{HOST_DIR}'/logs ~/Library/Caches 2>/dev/null", False),
    "procs": ("⚙️ 重いプログラム上位10", "ps -Ao pid,pcpu,pmem,comm -r | head -11", False),
    "tor": ("🧅 Tor を再起動", "brew services restart tor", False),
    "trim": ("🧹 ログを小さくする（最後の5000行だけ残す）",
             f"tail -n 5000 '{LOG_FILE}' > '{LOG_FILE}.tmp' && cat '{LOG_FILE}.tmp' > '{LOG_FILE}' && rm '{LOG_FILE}.tmp' && echo 完了", False),
    "restart_bot": ("🔄 お店のボットを再起動",  # 無人起動（LaunchDaemon com.tnshop.boot.shop・KeepAlive）なので、プロセスを止めれば launchd が15秒で起動し直す。
                    # 以前は旧 LaunchAgent の kickstart を先に試していたが、無い環境で launchctl が終了0を返し pkill に進まず「再起動したつもりで変わらない」事故が起きたため pkill に一本化。
                    # ^ で先頭一致にする（付けないと、この再起動を切り離して動かす sh ラッパー自身にもマッチして、本体を取り逃がす）
                    "pkill -f '^/Users/nakayamatoshirou/ClaudeProjects/catsdaiko5-beta/.venv/bin/python app.py'", True),
    "reboot": ("🔁 Mac を再起動", "osascript -e 'tell application \"System Events\" to restart'", True),
}
DETACHED = ("restart_bot", "reboot")   # 自分（ボット）も止まる操作：返事をしてから、少し待って別のプロセスで動かす


def detach(cmd: str, delay: int = 3) -> None:
    """返事を送り終えてから動くように、切り離して実行する（ボット自身が止まっても続く）。"""
    import subprocess
    subprocess.Popen(["/bin/sh", "-c", f"sleep {int(delay)}; {cmd}"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
