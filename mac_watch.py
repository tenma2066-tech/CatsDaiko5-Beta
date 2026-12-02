"""自宅Mac（Discord のお店）の見張りと、バックアップの受け取り口（VPS 側）。

- Mac のお店は1分ごとに「生きています」（heartbeat）を送ってくる。MAC_ALERT_AFTER 秒届かなければ、
  オーナーに Discord の DM で「Mac のお店が止まっています」と知らせる。また届き始めたら「復旧しました」と知らせる。
- Mac のお店は1日1回、暗号化したバックアップを送ってくる。ここでは**中身を開けずに**そのまま保存する（鍵は Mac とオーナーだけが持つ）。
  新しい順に BACKUP_KEEP 個だけ残す。復元するときは /api/mac/backup/latest で取り出す。
- 認証は MAC_LINK_TOKEN（GitHub Secrets → .env）。空なら全部の入口が 404（使わない設定）。
- DM は MAC_WATCH_BOT_TOKEN（Discord ボットのトークン）で REST だけを使う（ここでボットを起動はしない＝Mac のボットとぶつからない）。
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("mac_watch")
MAC_ALERT_AFTER = 5 * 60      # これだけ heartbeat が来なければ「止まっている」
CHECK_EVERY = 60
BACKUP_KEEP = 30
BACKUP_MAX = 1_900_000        # 1つのバックアップの上限（お店全体の受け取り上限 2MB の内側）
_lock = threading.Lock()
_started = False


def _dir() -> Path:
    base = Path(os.environ.get("MAC_WATCH_DIR") or os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "..", "mac"))
    base.mkdir(parents=True, exist_ok=True)
    return base


def enabled() -> bool:
    return len(os.environ.get("MAC_LINK_TOKEN", "")) >= 32


def token_ok(given: str) -> bool:
    want = os.environ.get("MAC_LINK_TOKEN", "")
    return len(want) >= 32 and hmac.compare_digest(str(given or ""), want)


def _state_file() -> Path:
    return _dir() / "state.json"


def state() -> dict:
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    p = _state_file()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


SNAP_MAX = 50_000


def _clean_snap(snap) -> dict | None:
    """Mac が送るお店の見取り図（パネル・チケット・管理者）。形と大きさだけ確かめる。"""
    if not isinstance(snap, dict) or len(json.dumps(snap)) > SNAP_MAX:
        return None
    try:
        return {"guild": int(snap.get("guild") or 0),
                "owners": [int(x) for x in snap.get("owners") or []][:20],
                "panels": [[int(c), int(m), str(k)[:20]] for c, m, k in (snap.get("panels") or [])][:100],
                "tickets": {str(int(c)): int(u) for c, u in (snap.get("tickets") or {}).items()}}
    except (TypeError, ValueError):
        return None


def heartbeat(info: dict | None = None, now: float | None = None) -> dict:
    """Mac から「生きています」。止まっていたなら、緊急用ボットを止め、復旧の知らせを送る（戻り値の recovered）。
    戻り値の handoff：緊急用ボットが作ったチケット（Mac のボットに引き継ぐ）。Mac が受け取ったら消す。"""
    now = time.time() if now is None else now
    info = dict(info or {})
    snap = _clean_snap(info.pop("snap", None))
    admin_in = info.pop("admin", None)   # VPS の管理画面とのやり取り（admin_link.py）。下の「200文字に切る」に入れない
    with _lock:
        st = state()
        was_down = bool(st.get("down"))
        st.update(last=now, down=False, info={k: str(v)[:200] for k, v in list(info.items())[:20]})
        if snap is not None:
            st["snap"] = snap
        if was_down:
            st["recovered_at"] = now
        handoff = {"tickets": list(st.get("handoff_tickets") or [])}
        st["handoff_tickets"] = []
        waiters = list(st.get("waiters") or [])
        st["waiters"] = []
        _save_state(st)
    if was_down or _emergency_running():
        _emergency_stop()          # 先に緊急用ボットを切る（同じトークンで2つ同時につながらないように）
    if was_down:
        down_for = int((now - float(st.get("down_at") or now)) // 60)
        notify_owner(f"✅ **自宅Macのお店が復旧しました**（止まっていた時間：約{down_for}分）。緊急用ボットは交代しました。\n"
                     f"中断された注文のお客さんには、Mac のボットが「続きから実行できます」と DM します。"
                     f"メンテ中にボタンを押したお客さん {len(waiters)}人には、復旧を DM します。")
        threading.Thread(target=notify_users, args=(waiters, "✅ **お店が復旧しました！** お待たせしました。"
                                                    "パネルからご注文・状況の確認ができます。"), daemon=True).start()
    out = {"ok": True, "recovered": was_down, "handoff": handoff}
    try:
        import admin_link
        out["admin"] = admin_link.receive(admin_in if isinstance(admin_in, dict) else {}, now)
    except Exception:  # noqa: BLE001  管理画面のやり取りで失敗しても、見張りの応答は必ず返す
        log.exception("admin link receive failed")
    return out


def add_waiter(uid: int) -> None:
    with _lock:
        st = state()
        w = set(int(x) for x in st.get("waiters") or [])
        w.add(int(uid))
        st["waiters"] = sorted(w)[-1000:]
        _save_state(st)


def add_handoff_ticket(channel_id: int, user_id: int) -> None:
    with _lock:
        st = state()
        st["handoff_tickets"] = [*(st.get("handoff_tickets") or []), {"channel": int(channel_id), "user": int(user_id)}][-100:]
        _save_state(st)


def drop_handoff_ticket(channel_id: int) -> None:
    with _lock:
        st = state()
        st["handoff_tickets"] = [t for t in st.get("handoff_tickets") or [] if int(t["channel"]) != int(channel_id)]
        _save_state(st)


def _emergency_running() -> bool:
    try:
        import emergency_bot
        return emergency_bot.running()
    except Exception:  # noqa: BLE001
        return False


def _emergency_start() -> None:
    try:
        import emergency_bot
        import mac_watch
        emergency_bot.start(mac_watch)
    except Exception:  # noqa: BLE001  緊急用ボットが動かなくても、見張り・DM は続ける
        log.exception("mac_watch: emergency start failed")


def _emergency_stop() -> None:
    try:
        import emergency_bot
        emergency_bot.stop()
    except Exception:  # noqa: BLE001
        log.exception("mac_watch: emergency stop failed")


def notify_users(uids, text: str) -> int:
    """お客さんに DM（REST だけ）。送れた数。"""
    token = os.environ.get("MAC_WATCH_BOT_TOKEN", "")
    n = 0
    for uid in uids or []:
        try:
            ch = _api(token, "POST", "/users/@me/channels", {"recipient_id": str(uid)})
            _api(token, "POST", f"/channels/{ch['id']}/messages", {"content": text[:1900]})
            n += 1
        except Exception:  # noqa: BLE001  DM を閉じている人には送れない
            pass
        time.sleep(0.5)
    return n


def check(now: float | None = None) -> bool:
    """heartbeat が途切れていないか見る。途切れて初めて気づいたときだけ知らせる（戻り値 True）。"""
    now = time.time() if now is None else now
    with _lock:
        st = state()
        last = float(st.get("last") or 0)
        if not last or st.get("down") or now - last < MAC_ALERT_AFTER:
            return False
        st.update(down=True, down_at=last)
        _save_state(st)
    mins = int((now - last) // 60)
    notify_owner(f"🚨 **自宅Macのお店が止まっています**（{mins}分間、応答がありません）。\n"
                 "Mac の電源・ネット・スリープを確認してください。いまから VPS の緊急用ボットが代わりに入ります。")
    if state().get("down"):   # 知らせを送っているあいだに Mac が戻っていたら、入らない（同じトークンで2つつながない）
        _emergency_start()
    return True


def save_backup(blob: bytes, now: float | None = None) -> str:
    """暗号化済みのバックアップを保存する（中身は開けない）。戻り値はファイル名。"""
    if not blob or len(blob) > BACKUP_MAX:
        raise ValueError("size")
    if not blob.startswith(b"gAAAA"):   # Fernet で暗号化したものだけ受け取る（平文を置かない）
        raise ValueError("not_encrypted")
    now = time.time() if now is None else now
    d = _dir() / "backups"
    d.mkdir(exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + ".bin"
    tmp = d / (name + ".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, d / name)
    for old in sorted(d.glob("*.bin"))[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    with _lock:
        st = state()
        st["backup_at"], st["backup_name"], st["backup_size"] = now, name, len(blob)
        _save_state(st)
    return name


def latest_backup() -> tuple[str, bytes] | None:
    d = _dir() / "backups"
    files = sorted(d.glob("*.bin")) if d.exists() else []
    if not files:
        return None
    return files[-1].name, files[-1].read_bytes()


def notify_owner(text: str) -> bool:
    """オーナーに Discord の DM を送る（REST だけ。ボットは起動しない）。"""
    token = os.environ.get("MAC_WATCH_BOT_TOKEN", "")
    owners = [x for x in re.split(r"[,\s]+", os.environ.get("MAC_WATCH_OWNER_IDS", "")) if x.isdigit()]
    if not token or not owners:
        log.warning("mac_watch: 通知先が未設定（%s）", text[:40])
        return False
    ok = False
    for uid in owners:
        try:
            ch = _api(token, "POST", "/users/@me/channels", {"recipient_id": uid})
            _api(token, "POST", f"/channels/{ch['id']}/messages", {"content": text[:1900]})
            ok = True
        except Exception:  # noqa: BLE001  通知の失敗でお店は止めない
            log.exception("mac_watch: DM failed")
    return ok


def _api(token: str, method: str, path: str, body: dict) -> dict:
    req = urllib.request.Request("https://discord.com/api/v10" + path, method=method, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bot " + token, "Content-Type": "application/json",
                                          "User-Agent": "DiscordBot (tnshop-macwatch, 1)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def start() -> None:
    """見張りのスレッドを1本だけ動かす（MAC_LINK_TOKEN があるときだけ）。"""
    global _started
    if _started or not enabled():
        return
    _started = True

    def loop():
        while True:
            try:
                check()
                if state().get("down") and not _emergency_running():   # 起動に失敗していたら、やり直す（止まっているあいだ毎分）
                    _emergency_start()
            except Exception:  # noqa: BLE001
                log.exception("mac_watch: check failed")
            time.sleep(CHECK_EVERY)
    if state().get("down"):          # VPS が再起動したとき、まだ Mac が止まっていれば、緊急用ボットを動かし直す
        _emergency_start()
    threading.Thread(target=loop, daemon=True, name="mac-watch").start()
