"""🎌 プロスピA 新エンジン（prospi_client・リポジトリ外 ~/catsdaiko-host/prospi-v2/）への橋渡し。

- 新エンジンはゼロから実装した同期ライブラリ `prospi_client`（垢作成→チュートリアル全行程→
  引き継ぎ発行／Vロード周回＋ギフト回収／指定キャラ抽選まで実証済み）。本体は**公開リポジトリに
  入れない**（psp_engine と同じ方針）。ここは、その入口を呼ぶだけのうすい層。
- 安全の既定（お店の方針）:
  - 環境変数 **PROSPI2_LIVE=1 でない限り、ジョブは実行しない**（その旨のエラーを返す。既定オフ）。
  - 周回はエンジンの安全既定に固定する：mode="auto"（通常モード）・wait_range=(22, 70)
    （試合間隔 22〜70 秒）。即時完了の連打は BAN の実例があるため、ここからは選べない。
  - ジョブは ref 単位で1本だけ（多重起動防止）。stop() は試合の区切りで止まる協調停止。
- エンジンは同期ライブラリなので、実行はスレッドへ逃がす（asyncio.to_thread）。
  KONAMI と実際に通信する所は、この Mac で実機の垢を使わないと確かめられない。
  ここで確かめるのは橋渡しの形だけ（テストは偽エンジンを差し込む）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import sys
import threading

log = logging.getLogger("discord_free.psp2_engine")
ENGINE_DIR = os.path.expanduser("~/catsdaiko-host/prospi-v2")
_engine = None
_lock = threading.Lock()
_jobs: dict[str, "_Job"] = {}   # ref → _Job（走っているもの。止める・状況を見るため）

# 周回の安全既定（固定。BAN 対策として橋渡し側からは変えられない）
FARM_MODE = "auto"
FARM_WAIT_RANGE = (22, 70)

# 石垢のお渡し条件：エナジーが目標以上になるまで育成してから渡す。
# 目標は注文ごとに 1000〜5000 で指定できる（psp2.py の STONE_TARGET_*）。これは未指定のときの既定。
STONE_TARGET_ENERGY = 5000
STONE_TARGET_MIN = 1000

# 進捗イベントの間隔（試合数）。farm のログ（"match N: result=R score=…"／"gifts: count=C energy=+E"）から拾う
PROGRESS_EVERY = 5
_MATCH_LOG = re.compile(r"^match (\d+): result=(\d+)")
_GIFT_LOG = re.compile(r"^gifts: count=\d+ energy=\+(\d+)")


def live_on() -> bool:
    """実通信ゲート（既定オフ）。オンでない限りジョブは実行しない。"""
    return os.environ.get("PROSPI2_LIVE", "") == "1"


def available() -> bool:
    return os.path.isfile(os.path.join(ENGINE_DIR, "prospi_client", "__init__.py"))


def _load():
    """エンジン（prospi_client）を読み込む（1回だけ）。無ければ RuntimeError。"""
    global _engine
    with _lock:
        if _engine is not None:
            return _engine
        if not available():
            raise RuntimeError("プロスピ新エンジンが入っていません（~/catsdaiko-host/prospi-v2/）。")
        if ENGINE_DIR not in sys.path:
            sys.path.insert(0, ENGINE_DIR)
        import prospi_client
        _engine = prospi_client
        return _engine


class _StopRequested(Exception):
    """協調停止（farm のログコールバックから上げる。試合の区切りで止まる）。"""


class _Job:
    """ref 単位のジョブ状態（psp_engine の VroadStatus に相当する、こちら側の台帳）。"""

    def __init__(self, ref: str, kind: str):
        self.ref, self.kind = ref, kind
        self.running = False
        self.stopped = False
        self.stop_reason = ""
        self.progress: dict = {}
        self.on_event = None

    def request_stop(self, reason: str = "manual") -> None:
        self.stopped = True
        self.stop_reason = reason or "manual"


def active(ref: str) -> bool:
    st = _jobs.get(ref)
    return bool(st and st.running)


def stop(ref: str, reason: str = "manual") -> bool:
    """走っているジョブを止める（いまの試合が区切りまで行ったら終わる）。"""
    st = _jobs.get(ref)
    if st is None or not st.running:
        return False
    st.request_stop(reason)
    return True


def status(ref: str) -> dict | None:
    st = _jobs.get(ref)
    if st is None:
        return None
    return {"running": bool(st.running), "kind": st.kind,
            "progress": dict(st.progress), "reason": st.stop_reason or ""}


def _device_id() -> str:
    return secrets.token_hex(8)


async def _emit(job: _Job, kind: str, payload: dict) -> None:
    cb = job.on_event
    if cb is None:
        return
    r = cb(kind, payload)
    if asyncio.iscoroutine(r):
        await r


def _gate(ref: str, kind: str, on_event) -> tuple[_Job | None, dict | None]:
    """多重起動防止＋LIVE ゲート。通れば (job, None)、断れば (None, エラー dict)。"""
    if active(ref):
        return None, {"ok": False, "error": "この注文はもう実行中です。"}
    if not live_on():
        return None, {"ok": False, "code": "not_live",
                      "error": "プロスピ新エンジンは実通信オフです（PROSPI2_LIVE=1 で有効・既定オフ）。オーナー作業待ちにしてください。"}
    job = _Job(ref, kind)
    job.on_event = on_event
    job.running = True
    _jobs[ref] = job
    return job, None


def _takeover(mod, trans_cd: str, password: str, device_unique_id: str):
    """引き継ぎコード＋パスワード → ログイン済みクライアント（代行の入口）。
    2026-12-08 実証済みの形: trans.TransitionData が unique_cd と new_token を
    返し、その2つで Authorize する（ライブラリの transition_to_device）。
    GetTransitionData はプロフィール情報のみでログイン情報は含まない点に注意。
    引き継ぎ回数には上限がある（応答の remaining）。"""
    client, _creds = mod.transition_to_device(
        trans_cd, password, device_unique_id=device_unique_id)
    return client


def _farm_sync(mod, job: _Job, trans_cd: str, password: str, loop=None) -> dict:
    """Vロード周回（同期・スレッドで実行）。引き継ぎ→ farm_pennant（安全既定固定）→ 結果 dict。
    farm のログから進捗を拾い、PROGRESS_EVERY 試合ごとに "progress" イベントを出す（loop は実行中のイベントループ）。"""
    try:
        client = _takeover(mod, trans_cd, password, _device_id())
    except Exception as exc:  # noqa: BLE001  引き継ぎの失敗は、周回の失敗と分けて返す
        return {"ok": False, "error": f"引き継ぎに失敗：{exc}"}

    stats = {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "gift_energy": 0}
    emitted = 0   # 進捗を出した試合数（同じ試合数で二度出さない）

    def _log(*args):
        nonlocal emitted
        if job.stopped:
            raise _StopRequested()
        line = str(args[0]) if args else ""
        m = _MATCH_LOG.match(line)
        if m:
            stats["matches"] = int(m.group(1))
            key = {1: "wins", 2: "losses", 3: "draws"}.get(int(m.group(2)))
            if key:
                stats[key] += 1
        elif line.startswith("match "):
            stats["matches"] += 1
        g = _GIFT_LOG.match(line)
        if g:
            stats["gift_energy"] += int(g.group(1))
        if (loop is not None and stats["matches"] >= PROGRESS_EVERY
                and stats["matches"] % PROGRESS_EVERY == 0 and stats["matches"] != emitted):
            emitted = stats["matches"]
            job.progress = dict(stats)
            try:
                fut = asyncio.run_coroutine_threadsafe(_emit(job, "progress", dict(stats)), loop)
                fut.result(timeout=10)
            except Exception:  # noqa: BLE001  進捗の通知で周回は止めない
                pass

    try:
        out = mod.farm_pennant(client, mode=FARM_MODE, wait_range=FARM_WAIT_RANGE, log=_log)
    except _StopRequested:
        return {"ok": False, "stopped": True, "reason": job.stop_reason or "manual",
                "error": "止めました（試合の区切りで停止）。途中まで回っている可能性があります。"}
    job.progress = {k: out.get(k) for k in ("matches", "wins", "losses", "draws", "gift_energy")}
    return {"ok": True, "stats": out}


async def run_vroad(ref: str, trans_cd: str, password: str, on_event=None) -> dict:
    """引き継ぎ→Vロード周回を1本。戻り値 {ok, error?, code?, stats?}。"""
    job, err = _gate(ref, "vroad", on_event)
    if err is not None:
        return err
    try:
        mod = _load()
    except RuntimeError as exc:
        job.running = False
        return {"ok": False, "error": str(exc)}
    await _emit(job, "started", {"kind": "vroad"})
    try:
        loop = asyncio.get_running_loop()   # スレッド側から進捗イベントを戻すために渡す
        r = await asyncio.to_thread(_farm_sync, mod, job, str(trans_cd), str(password), loop)
    except Exception as exc:  # noqa: BLE001  通信・エンジンの失敗はここで止める（お店は落とさない）
        log.exception("psp2 vroad run failed")
        return {"ok": False, "error": f"周回中にエラー（{type(exc).__name__}）。途中まで回っている可能性があります。"}
    finally:
        job.running = False
    return r


def _create_sync(mod, job: _Job) -> dict:
    """新規作成（同期・スレッドで実行）。"""
    out = mod.create_account()
    if not out.get("trans_cd"):
        return {"ok": False, "error": "アカウント作成に失敗しました：" + "／".join(out.get("errors") or [])[:400]}
    return {"ok": True, "trans_cd": out.get("trans_cd"), "trans_password": out.get("trans_password"),
            "tutorial_phase": out.get("tutorial_phase")}


def _save_progress(cb, payload: dict) -> None:
    """育成経過の保存（失敗しても育成は止めない）。"""
    if cb is None:
        return
    try:
        cb(payload)
    except Exception:  # noqa: BLE001
        log.exception("psp2 stone progress save failed")


def _stone_sync(mod, job: _Job, saved: dict | None, save_cb, loop=None, target: int = STONE_TARGET_ENERGY) -> dict:
    """石垢（同期・スレッドで実行）。作成→ farm_until_energy（目標 target）。

    saved に資格情報があれば、アカウントは作り直さずログインして続きから育てる（再開）。
    作った直後とセッションごとに経過（資格情報・現在エナジー・集計）を save_cb へ渡す。
    目標に届いたときだけ ok=True。未達は pending=True（結果にせず、再開できる形で返す）。
    進捗イベント（"progress"）の payload には energy と target を必ず含める。
    戻り値にも target を入れる（DMの文言で使う）。"""
    saved = saved or {}
    creds = {k: saved.get(k) for k in
             ("login_id", "token", "device_unique_id", "trans_cd", "trans_password")}
    if creds.get("login_id"):
        client = mod.login_existing({"login_id": creds["login_id"], "token": creds["token"],
                                     "device_unique_id": creds["device_unique_id"]})
    else:
        out = mod.create_account()
        if not out.get("trans_cd"):
            return {"ok": False, "error": "アカウント作成に失敗しました：" + "／".join(out.get("errors") or [])[:400]}
        creds = {"login_id": out.get("login_id"), "token": out.get("token"),
                 "device_unique_id": out.get("device_unique_id"),
                 "trans_cd": out.get("trans_cd"), "trans_password": out.get("trans_password")}
        _save_progress(save_cb, {**creds, "energy": None, "stats": {}})   # 作った直後に控える（ここで落ちても再開できる）
        client = mod.login_existing({"login_id": creds["login_id"], "token": creds["token"],
                                     "device_unique_id": creds["device_unique_id"]})

    state = {"energy": saved.get("energy")}
    stats = {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "gift_energy": 0}
    emitted = 0   # 進捗を出した試合数

    def _emit_progress():
        payload = {**stats, "energy": state["energy"], "target": target}
        job.progress = dict(payload)
        if loop is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(_emit(job, "progress", payload), loop)
                fut.result(timeout=10)
            except Exception:  # noqa: BLE001  進捗の通知で育成は止めない
                pass

    def _log(*args):
        nonlocal emitted
        if job.stopped:
            raise _StopRequested()
        line = str(args[0]) if args else ""
        m = _MATCH_LOG.match(line)
        if m:
            stats["matches"] = int(m.group(1))
            key = {1: "wins", 2: "losses", 3: "draws"}.get(int(m.group(2)))
            if key:
                stats[key] += 1
        elif line.startswith("match "):
            stats["matches"] += 1
        g = _GIFT_LOG.match(line)
        if g:
            stats["gift_energy"] += int(g.group(1))
        if (stats["matches"] >= PROGRESS_EVERY and stats["matches"] % PROGRESS_EVERY == 0
                and stats["matches"] != emitted):
            emitted = stats["matches"]
            _emit_progress()

    def _session(p: dict):
        # farm_until_energy のセッション進捗：エナジー確定値で経過を保存し、進捗を出す
        state["energy"] = p.get("energy")
        for k in stats:
            stats[k] = int(p.get(k) or 0)
        _save_progress(save_cb, {**creds, "energy": state["energy"], "stats": dict(stats)})
        _emit_progress()

    try:
        out = mod.farm_until_energy(client, target_energy=target,
                                    on_progress=_session, log=_log)
    except _StopRequested:
        return {"ok": False, "stopped": True, "reason": job.stop_reason or "manual",
                "energy": state["energy"], "target": target,
                "error": "止めました（試合の区切りで停止）。育成の経過は保存済みです。"}
    final = {k: int(out.get(k) or 0) for k in ("matches", "wins", "losses", "draws", "gift_energy")}
    job.progress = {**final, "energy": out.get("energy"), "target": target}
    if out.get("reached"):
        return {"ok": True, "trans_cd": creds["trans_cd"], "trans_password": creds["trans_password"],
                "energy": out.get("energy"), "target": target, "stats": final, "sessions": out.get("sessions")}
    return {"ok": False, "pending": True, "energy": out.get("energy"), "target": target, "stats": final,
            "stopped_reason": out.get("stopped_reason") or "",
            "error": f"エナジー{target}にはまだ届きませんでした（現在 {out.get('energy')}）。育成の経過は保存済みです。"}


async def create_account(ref: str, on_event=None) -> dict:
    """新規アカウント作成（チュートリアル全行程→引き継ぎ発行まで）。戻り値 {ok, trans_cd, trans_password, ...}。"""
    job, err = _gate(ref, "account", on_event)
    if err is not None:
        return err
    try:
        mod = _load()
    except RuntimeError as exc:
        job.running = False
        return {"ok": False, "error": str(exc)}
    await _emit(job, "started", {"kind": "account"})
    try:
        return await asyncio.to_thread(_create_sync, mod, job)
    except Exception as exc:  # noqa: BLE001
        log.exception("psp2 create account failed")
        return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        job.running = False


async def create_stone(ref: str, on_event=None, *, saved: dict | None = None, on_progress_save=None,
                       target_energy: int | None = None) -> dict:
    """石垢作成（新規作成→目標エナジーまで育成→達成したら初めて完了）。

    target_energy は注文で指定された目標（1000〜5000）。未指定・範囲外は既定5000。
    saved（預かりに保存済みの育成経過）に資格情報があれば、アカウントは作り直さず
    ログインして続きから育てる。on_progress_save は経過保存用の同期コールバック
    （エンジンのスレッドから呼ばれる）。目標未達の間は ok=False / pending=True で
    返し、結果（お渡し）にはしない。"""
    target = target_energy if isinstance(target_energy, int) and STONE_TARGET_MIN <= target_energy <= STONE_TARGET_ENERGY \
        else STONE_TARGET_ENERGY
    job, err = _gate(ref, "stone", on_event)
    if err is not None:
        return err
    try:
        mod = _load()
    except RuntimeError as exc:
        job.running = False
        return {"ok": False, "error": str(exc)}
    await _emit(job, "started", {"kind": "stone"})
    try:
        loop = asyncio.get_running_loop()   # スレッド側から進捗イベントを戻すために渡す
        return await asyncio.to_thread(_stone_sync, mod, job, saved, on_progress_save, loop, target)
    except Exception as exc:  # noqa: BLE001
        log.exception("psp2 create stone failed")
        return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        job.running = False
