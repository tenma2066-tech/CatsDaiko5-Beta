"""自宅Mac → VPS：「生きています」（1分ごと）と、暗号化したバックアップ（1日1回）を送る。

- VPS 側は main ブランチの mac_watch.py（/api/mac/heartbeat・/api/mac/backup）。届かなくなると VPS がオーナーに DM する。
- 設定（~/.catsdaiko5.env）：MAC_WATCH_URL（VPS の URL）・MAC_LINK_TOKEN（合言葉）・MAC_BACKUP_KEY（暗号化の鍵。Mac とオーナーだけが持つ）。
  どれかが無ければ、その機能だけ動かない（お店は普通に動く）。
- バックアップの中身：データのうち作り直せないもの（台帳・注文・接続・設定・引き継ぎの控え）と ~/.catsdaiko5.env。
  ゲームのマスタ・ログ・キャッシュは入れない（作り直せる・大きい）。VPS には暗号化したまま置く（VPS では開けない）。
- 復元は tools/mac_restore.py。
"""
from __future__ import annotations

import io
import json
import logging
import os
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("discord_free.maclink")
HEARTBEAT_EVERY = 60
BACKUP_EVERY = 24 * 3600
BACKUP_MAX = 1_900_000
ENV_FILE = Path.home() / ".catsdaiko5.env"
SKIP_NAMES = ("__pycache__", ".prepare.lock")


def _data_root() -> Path:
    # PAYPAY_DATA_DIR は …/data/paypay。その親が data（paypay・tsum・puni が並ぶ）
    return Path(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")).resolve().parent


def _keep(path: Path) -> bool:
    """バックアップに入れるか（作り直せる大きいもの・ログ・プログラムは入れない）。"""
    name = path.name
    if any(s in path.parts for s in SKIP_NAMES) or name in SKIP_NAMES:
        return False
    if name.startswith("ywp_mst_") or name.endswith((".py", ".pyc", ".log", ".png", ".tmp")):
        return False
    if path.parts[:2] == ("paypay", "boku_jobs"):   # ボク殺3：お客さんの元のセーブの控え（注文ごとに増える・大きい）。2026-12-08
        return False                                  # バックアップの上限（1.9MB）を超えて毎回送れなくなるのを防ぐ（鍵 boku.key と預かり情報は入れる）
    if path.parts[:2] == ("paypay", "vend"):   # 自販機の商品ファイル（オーナーが元を持っている・大きい）。商品の一覧（discord_free_vend.json）は入れる
        return False                             # 2026-12-06：1MB の zip で上限（1.9MB）を超え、バックアップが毎回送れなくなったため
    return True


XBOT_SNAP_MAX = 1_500_000   # 圧縮前の上限（圧縮すると1/5ほど）。大きすぎるときは入れない（ほかのデータのバックアップを止めないため）


def _xbot_db() -> Path:
    return Path(os.environ.get("XBOT_MAC_DATA") or (Path.home() / "catsdaiko-host" / "xbot" / "data")) / "xbot.sqlite3"


def _xbot_snapshot(db: Path | None = None) -> bytes | None:
    """X自動化のデータベースを、動いている最中でも壊れない形で写す（sqlite の backup）。
    写したあと、たまる一方の記録（events・スクショの記録）は消して小さくする。失敗したら入れない（None）。"""
    import sqlite3
    import tempfile
    db = db or _xbot_db()
    if not db.is_file():
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "x.sqlite3"
            src = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            dst = sqlite3.connect(out)
            try:
                src.backup(dst)
                if dst.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone():
                    dst.execute("DELETE FROM events")
                dst.commit()
                dst.execute("VACUUM")
            finally:
                src.close()
                dst.close()
            raw = out.read_bytes()
        return raw if len(raw) <= XBOT_SNAP_MAX else None
    except Exception:
        return None


def build_archive(root: Path | None = None, env_file: Path | None = None, xbot_db: Path | None = None) -> bytes:
    """データ（作り直せないもの）と設定ファイルを tar.gz にまとめる。"""
    if xbot_db is None and root is None:   # 本番の呼び出しだけ X のデータも入れる（テストで場所を渡したときは渡したものだけ）
        xbot_db = _xbot_db()
    root = root or _data_root()
    env_file = env_file or ENV_FILE
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for sub in ("paypay", "tsum", "puni"):
            base = root / sub
            if not base.exists():
                continue
            for p in sorted(base.rglob("*")):
                if p.is_file() and _keep(p.relative_to(root)):
                    tar.add(p, arcname=f"data/{p.relative_to(root)}")
        snap = _xbot_snapshot(xbot_db) if xbot_db else None   # X自動化の予約・ルール・返信済みの記録（2026-12-08。それまでバックアップに入っていなかった）
        if snap:
            info = tarfile.TarInfo("xbot/xbot.sqlite3")
            info.size, info.mtime = len(snap), int(time.time())
            tar.addfile(info, io.BytesIO(snap))
        if env_file.exists():
            tar.add(env_file, arcname="catsdaiko5.env")
        meta = json.dumps({"made_at": time.time(), "host": os.uname().nodename}).encode()
        info = tarfile.TarInfo("backup.json")
        info.size, info.mtime = len(meta), int(time.time())
        tar.addfile(info, io.BytesIO(meta))
    return buf.getvalue()


def encrypt(raw: bytes, key: str) -> bytes:
    from cryptography.fernet import Fernet
    return Fernet(key.encode()).encrypt(raw)


def decrypt(blob: bytes, key: str) -> bytes:
    from cryptography.fernet import Fernet
    return Fernet(key.encode()).decrypt(blob)


def _post(path: str, body: bytes, ctype: str) -> dict:
    url = os.environ["MAC_WATCH_URL"].rstrip("/") + path
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"X-Mac-Token": os.environ["MAC_LINK_TOKEN"], "Content-Type": ctype,
                                          "User-Agent": "tnshop-mac/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def ready() -> bool:
    return bool(os.environ.get("MAC_WATCH_URL") and len(os.environ.get("MAC_LINK_TOKEN", "")) >= 32)


_handoff_fn = None   # VPS の緊急用ボットが作ったチケットを受け取る関数（bot.py が入れる）


def send_heartbeat(info: dict) -> dict | None:
    """VPS に「生きています」。応答（recovered・handoff）を返す。届かなければ None。"""
    try:
        res = _post("/api/mac/heartbeat", json.dumps(info).encode(), "application/json")
        _state["vps_ok"] = True
    except Exception as exc:  # noqa: BLE001  VPS に届かなくても Mac のお店は止めない
        log.warning("maclink: heartbeat failed (%s)", type(exc).__name__)
        _state["vps_ok"] = False
        return None
    if not isinstance(res, dict):   # VPS やプロキシが 200 で dict でない JSON（配列・文字列）を返しても、heartbeat を止めない
        return None
    tickets = (res.get("handoff") or {}).get("tickets") or []
    if tickets:   # VPS はもう消しているので、受け取る側の用意ができるまで・失敗したら、ここで持っておく
        _pending_handoff.extend(tickets)
    _flush_handoff()
    return res


_pending_handoff: list = []


def _flush_handoff() -> None:
    if not _pending_handoff or not _handoff_fn:
        return
    batch = list(_pending_handoff)
    try:
        _handoff_fn(batch)
    except Exception:  # noqa: BLE001
        log.exception("maclink: handoff failed（次の送信でもう一度）")
        return
    del _pending_handoff[:len(batch)]


def first_beat(info: dict) -> None:
    """Discord につなぐ前に1回送る。VPS の緊急用ボットが動いていたら、先に切ってもらう（同じボットで2つ同時につながらないように）。"""
    if not ready():
        return
    res = send_heartbeat(info)
    if res and res.get("recovered"):
        log.warning("maclink: VPS の緊急用ボットと交代します（数秒待ってから接続）")
        time.sleep(8)


def send_backup() -> str:
    """バックアップを作って送る。戻り値は結果の一文（管理パネル・ログ用）。"""
    key = os.environ.get("MAC_BACKUP_KEY", "")
    if not ready() or not key:
        return "バックアップの設定がありません（MAC_WATCH_URL・MAC_LINK_TOKEN・MAC_BACKUP_KEY）。"
    blob = encrypt(build_archive(), key)
    if len(blob) > BACKUP_MAX:
        return f"バックアップが大きすぎて送れません（{len(blob):,}バイト）。"
    res = _post("/api/mac/backup", blob, "application/octet-stream")
    return f"バックアップを送りました（{len(blob):,}バイト・{res.get('name', '')}）。"


_state = {"last_backup": 0.0, "last_result": "", "started": False, "vps_ok": None}
_wake = threading.Event()   # kick() で、待たずに次の heartbeat を送る（VPS の操作の結果を早く返すため）


def kick() -> None:
    _wake.set()


def vps_ok() -> bool | None:
    return _state["vps_ok"] if ready() else None


def _stamp() -> Path:
    return Path(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")) / ".maclink_last_backup"


def _load_last() -> float:
    """前回バックアップを送った時刻（再起動しても覚えておく。再起動のたびに送ると、古いバックアップが押し出されるため）。"""
    try:
        return float(_stamp().read_text().strip() or 0)
    except (OSError, ValueError):
        return 0.0


def start(info_fn, handoff_fn=None, recovered_fn=None, response_fn=None, sleep_fn=None) -> None:
    """見張りへの送信を、別スレッドで動かす（設定が無ければ何もしない）。info_fn は heartbeat に添える状態（dict）。
    recovered_fn：動いている途中で VPS が「止まっていた→戻った」と判断したとき（通信だけ切れていた）に呼ぶ
    （緊急用ボットがパネルをメンテ表示にしているので、元に戻すため）。
    response_fn：VPS の応答をそのまま渡す（VPS の管理画面からの操作の受け取り。vpslink.py）。
    sleep_fn：次の送信までの秒数（VPS の操作が動いているあいだは短くする）。無ければ HEARTBEAT_EVERY。"""
    global _handoff_fn
    if handoff_fn is not None:
        _handoff_fn = handoff_fn
        _flush_handoff()   # つなぐ前（first_beat）に受け取っていた分
    if _state["started"] or not ready():
        return
    _state["started"] = True

    def loop():
        while True:
            try:
                info = info_fn() if info_fn else {}
            except Exception:  # noqa: BLE001
                info = {}
            res = send_heartbeat(info)
            if res and response_fn:
                try:
                    response_fn(res)
                except Exception:  # noqa: BLE001  操作の受け取りで失敗しても、見張りは止めない
                    log.exception("maclink: response handler failed")
            if res and res.get("recovered") and recovered_fn:
                try:
                    recovered_fn()
                except Exception:  # noqa: BLE001
                    log.exception("maclink: recovered handler failed")
            if not _state["last_backup"]:
                _state["last_backup"] = _load_last()
            if time.time() - _state["last_backup"] > BACKUP_EVERY and time.time() >= _state.get("backup_retry", 0):
                try:
                    _state["last_result"] = send_backup()
                    ok = _state["last_result"].startswith("バックアップを送りました")
                except Exception as exc:  # noqa: BLE001
                    _state["last_result"], ok = f"バックアップに失敗しました（{type(exc).__name__}）。", False
                if ok:   # 送れたときだけ「送った」と覚える（失敗した日は、1時間おきにやり直す）
                    _state["last_backup"] = time.time()
                    try:
                        _stamp().write_text(str(_state["last_backup"]))
                    except OSError:
                        pass
                else:
                    _state["backup_retry"] = time.time() + 3600
                log.warning("maclink: %s", _state["last_result"])
            try:
                wait = float(sleep_fn()) if sleep_fn else HEARTBEAT_EVERY
            except Exception:  # noqa: BLE001
                wait = HEARTBEAT_EVERY
            _wake.wait(max(1.0, wait))
            _wake.clear()
    threading.Thread(target=loop, daemon=True, name="maclink").start()


def status_text() -> str:
    if not ready():
        return "🔗 VPS の見張り・バックアップ：**未設定**"
    when = time.strftime("%m/%d %H:%M", time.localtime(_state["last_backup"])) if _state["last_backup"] else "まだ"
    return f"🔗 VPS の見張り：送信中（1分ごと）\n💾 最後のバックアップ：{when}　{_state['last_result']}"
