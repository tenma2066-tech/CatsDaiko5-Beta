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


def _create_sync(mod, job: _Job, *, stone: bool) -> dict:
    """新規作成（同期・スレッドで実行）。stone=True なら作成後にギフト回収まで行う。"""
    out = mod.create_account()
    if not out.get("trans_cd"):
        return {"ok": False, "error": "アカウント作成に失敗しました：" + "／".join(out.get("errors") or [])[:400]}
    r = {"ok": True, "trans_cd": out.get("trans_cd"), "trans_password": out.get("trans_password"),
         "tutorial_phase": out.get("tutorial_phase")}
    if stone:
        client = mod.login_existing({"login_id": out["login_id"], "token": out["token"],
                                      "device_unique_id": out["device_unique_id"]})
        _st, resp = client.receive_gifts()
        got = mod.ProspiClient.result_of(resp)
        _st, resp = client.get_energy_info()
        energy = mod.ProspiClient.result_of(resp).get("energy")
        r.update({"gift_count": got.get("count"), "gift_energy": got.get("energy"), "energy": energy})
        job.progress = {"energy": energy}
    return r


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
        return await asyncio.to_thread(_create_sync, mod, job, stone=False)
    except Exception as exc:  # noqa: BLE001
        log.exception("psp2 create account failed")
        return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        job.running = False


async def create_stone(ref: str, on_event=None) -> dict:
    """石垢作成（新規作成→ギフト回収まで）。戻り値 {ok, trans_cd, trans_password, energy, ...}。"""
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
        return await asyncio.to_thread(_create_sync, mod, job, stone=True)
    except Exception as exc:  # noqa: BLE001
        log.exception("psp2 create stone failed")
        return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        job.running = False
