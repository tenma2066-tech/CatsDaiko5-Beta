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
import inspect
import logging
import os
import re
import secrets
import sys
import threading
import time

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

# 試練アイテム周回の目標：全試練アイテムを各この数まで貯める（psp2.py の TRIAL_TARGET と同じ値）
TRIAL_TARGET = 100
# エナジー予算の既定（psp2.py の TRIAL_ENERGY_BUDGET_DEFAULT と同じ値）と回復1回分のエナジー
TRIAL_ENERGY_BUDGET_DEFAULT = 100
TRIAL_RECOVERY_ENERGY = 5

# ジョブの上限時間（秒）。エンジンが固まっても「実行中」のまま残らないように、
# 橋渡し側で協調停止（試合の区切りで止める）＋管理者通知の材料にする。
# - vroad: farm_pennant は最大38試合・間隔22〜70秒で通常1時間前後。余裕を見て3時間。
# - account: チュートリアル全行程で通常1分未満。30分で十分。
# - stone: 育成は日数がかかるが、1回の実行（セッション群）が際限なく続くのは異常。
#   上限で止めても pending で経過から再開できるため、24時間で区切る。
# - trial: 大開放は5時間。クライアント側の上限4.5時間＋引き継ぎ等の余裕で5.5時間。
JOB_TIME_LIMITS = {"vroad": 3 * 3600, "account": 30 * 60,
                   "stone": 24 * 3600, "trial": int(5.5 * 3600)}
# 上限を超えて協調停止を頼んだあと、試合の区切りまで待つ猶予（秒）。
# これを過ぎてもスレッドが終わらなければ timeout として返し、実行中表示は
# スレッドが実際に終わるまで残す（同じ注文を二重に始めないため）。
JOB_TIMEOUT_GRACE = 300

# 試練の系統 → 対象アイテムID（実機確定の対応表。エンジン側 trial.py と同じ）。
TRIAL_GROUP_ITEM_IDS = {
    "all": None,
    "gouriki": [10011, 10012, 10013],
    "legerity": [10021, 10022, 10023],
    "finesse": [10031, 10032, 10033],
    "mind": [10041, 10042, 10043],
    "shirushi": [10001, 10002, 10003],
}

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
        self.started_at = time.monotonic()
        self.deadline: float | None = None   # 上限時間（monotonic）。超えたら協調停止
        self.detached = False                # timeout後もスレッドが残っている状態
        self.late_result: dict | None = None  # timeout後にスレッドが返した結果（管理者確認用）

    def request_stop(self, reason: str = "manual") -> None:
        self.stopped = True
        self.stop_reason = reason or "manual"

    def check_deadline(self) -> None:
        """上限時間を過ぎていたら協調停止にする（ログ・進捗コールバックから呼ぶ）。"""
        if self.deadline is not None and time.monotonic() >= self.deadline and not self.stopped:
            self.request_stop("timeout")
        if self.stopped:
            raise _StopRequested()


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
            "progress": dict(st.progress), "reason": st.stop_reason or "",
            "elapsed": max(0, int(time.monotonic() - st.started_at)),
            "time_limit": JOB_TIME_LIMITS.get(st.kind),
            "detached": bool(st.detached),
            "late_result": st.late_result}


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
        return None, {"ok": False, "code": "already_running", "error": "この注文はもう実行中です。"}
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
        job.check_deadline()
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
    if not isinstance(out, dict):   # エンジンが結果を返さなかったら、成功とは言わない
        return {"ok": False, "error": "周回の結果が返りませんでした。途中まで回っている可能性があります。"}
    job.progress = {k: out.get(k) for k in ("matches", "wins", "losses", "draws", "gift_energy")}
    return {"ok": True, "stats": out}


async def _emit_started(job: _Job, kind: str) -> None:
    """開始の通知。通知の失敗でジョブ自体は止めない（進捗通知と同じ方針）。"""
    try:
        await _emit(job, "started", {"kind": kind})
    except Exception:  # noqa: BLE001
        log.exception("psp2 started event failed (%s)", job.ref)


def _timeout_result(job: _Job, limit: float) -> dict:
    return {"ok": False, "code": "timeout", "stopped": True, "reason": "timeout",
            "pending": job.kind in ("stone", "trial"),
            "error": (f"上限時間（{int(limit // 60)}分）を超えたため止めました。"
                      "経過は保存済みで、管理者に知らせました。")}


async def _run_with_limit(job: _Job, fn, *args, time_limit: float | None = None,
                          timeout_grace: float | None = None) -> dict:
    """同期エンジンをスレッドで実行し、上限時間を橋渡し側で守る。

    上限を超えたら協調停止（試合の区切りで止まる）を頼み、猶予の間だけ待つ。
    猶予を過ぎても終わらなければ timeout として返し、job.running はスレッドが
    実際に終わるまで残す（同じ注文の二重実行を防ぐ。遅れて返った結果は
    job.late_result に控えて status() で見られる）。"""
    limit = JOB_TIME_LIMITS.get(job.kind, 3600) if time_limit is None else float(time_limit)
    grace = JOB_TIMEOUT_GRACE if timeout_grace is None else float(timeout_grace)
    job.started_at = time.monotonic()
    job.deadline = job.started_at + limit
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=limit)
    except (asyncio.TimeoutError, TimeoutError):
        job.request_stop("timeout")
        log.warning("psp2 job timeout (%s %s, limit %ss)", job.kind, job.ref, limit)
        try:
            await _emit(job, "timeout", {"kind": job.kind, "time_limit": limit})
        except Exception:  # noqa: BLE001  通知の失敗で停止処理は止めない
            log.exception("psp2 timeout event failed (%s)", job.ref)
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=grace)
        except (asyncio.TimeoutError, TimeoutError):
            job.detached = True

            def _done(t, _job=job):
                _job.running = False
                _job.detached = False
                try:
                    _job.late_result = t.result()
                except Exception:  # noqa: BLE001
                    _job.late_result = {"ok": False, "error": "timeout後の実行でエラー"}
                log.warning("psp2 job finished after timeout (%s %s)", _job.kind, _job.ref)

            task.add_done_callback(_done)
            return _timeout_result(job, limit)


async def run_vroad(ref: str, trans_cd: str, password: str, on_event=None, *,
                    time_limit: float | None = None, timeout_grace: float | None = None) -> dict:
    """引き継ぎ→Vロード周回を1本。戻り値 {ok, error?, code?, stats?}。
    上限時間（既定 JOB_TIME_LIMITS）を超えたら協調停止し、code="timeout" で返す。"""
    job, err = _gate(ref, "vroad", on_event)
    if err is not None:
        return err
    try:
        try:
            mod = _load()
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        await _emit_started(job, "vroad")
        try:
            loop = asyncio.get_running_loop()   # スレッド側から進捗イベントを戻すために渡す
            return await _run_with_limit(job, _farm_sync, mod, job, str(trans_cd), str(password), loop,
                                         time_limit=time_limit, timeout_grace=timeout_grace)
        except Exception as exc:  # noqa: BLE001  通信・エンジンの失敗はここで止める（お店は落とさない）
            log.exception("psp2 vroad run failed")
            return {"ok": False, "error": f"周回中にエラー（{type(exc).__name__}）。途中まで回っている可能性があります。"}
    finally:
        if not job.detached:   # timeout後もスレッドが残る間は「実行中」を残す（二重実行防止）
            job.running = False


def _create_sync(mod, job: _Job) -> dict:
    """新規作成（同期・スレッドで実行）。お渡しに必要な引き継ぎコード＋パスワードの両方が
    揃ったときだけ成功にする（片方だけでは、お客さんがログインできない垢を渡してしまう）。"""
    if job.stopped:   # 始める前に止められていたら作らない（作成中は区切りが無い）
        return {"ok": False, "stopped": True, "reason": job.stop_reason or "manual",
                "error": "止めました（アカウントは作っていません）。"}
    out = mod.create_account()
    if not out.get("trans_cd") or not out.get("trans_password"):
        detail = "／".join(out.get("errors") or [])[:400] or "引き継ぎ情報（コード／パスワード）が返りませんでした"
        return {"ok": False, "error": "アカウント作成に失敗しました：" + detail}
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
    state = {"energy": saved.get("energy")}

    def _pending(exc: Exception) -> dict:
        # 資格情報がある（＝垢は作れている）段階での一時的な失敗は、失敗で確定させず
        # 「育成中（再開できる）」で返す。確定させると outcome が付いて二度と再開されなくなる。
        return {"ok": False, "pending": True, "energy": state["energy"], "target": target,
                "error": f"一時的なエラー（{type(exc).__name__}）で育成を中断しました。経過は保存済みで、再開できます。"}

    try:
        if creds.get("login_id"):
            client = mod.login_existing({"login_id": creds["login_id"], "token": creds["token"],
                                         "device_unique_id": creds["device_unique_id"]})
        else:
            out = mod.create_account()
            if not out.get("trans_cd") or not out.get("trans_password"):
                detail = "／".join(out.get("errors") or [])[:400] or "引き継ぎ情報（コード／パスワード）が返りませんでした"
                return {"ok": False, "error": "アカウント作成に失敗しました：" + detail}
            creds = {"login_id": out.get("login_id"), "token": out.get("token"),
                     "device_unique_id": out.get("device_unique_id"),
                     "trans_cd": out.get("trans_cd"), "trans_password": out.get("trans_password")}
            _save_progress(save_cb, {**creds, "energy": None, "stats": {}})   # 作った直後に控える（ここで落ちても再開できる）
            client = mod.login_existing({"login_id": creds["login_id"], "token": creds["token"],
                                         "device_unique_id": creds["device_unique_id"]})
    except Exception as exc:  # noqa: BLE001  ログイン等の失敗：垢が作れているなら再開できる形で返す
        if creds.get("login_id"):
            return _pending(exc)
        return {"ok": False, "error": f"アカウント作成でエラー（{type(exc).__name__}）。"}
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
        job.check_deadline()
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
        job.check_deadline()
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
    except Exception as exc:  # noqa: BLE001  セッション切れ・通信エラー等は失敗で確定させず、再開できる形で返す
        return _pending(exc)
    if not isinstance(out, dict):   # エンジンが結果を返さなかったら、成功とは言わない
        return {"ok": False, "pending": True, "energy": state["energy"], "target": target,
                "error": "育成の結果が返りませんでした。経過は保存済みで、再開できます。"}
    final = {k: int(out.get(k) or 0) for k in ("matches", "wins", "losses", "draws", "gift_energy")}
    try:
        energy = int(out.get("energy"))
    except (TypeError, ValueError):
        energy = None
    job.progress = {**final, "energy": energy, "target": target}
    # お渡し条件は橋渡し側でも確かめる：エンジンの reached 申告だけを信じず、
    # 実際のエナジーが目標以上で、引き継ぎ情報も揃っているときだけ完了にする
    # （目標未達の垢・ログインできない垢をお渡しする事故を防ぐ）。
    if out.get("reached") and energy is not None and energy >= target:
        if not creds.get("trans_cd") or not creds.get("trans_password"):
            return {"ok": False, "error": "目標には届きましたが、引き継ぎ情報が保存されていません。管理者にご連絡ください。"}
        return {"ok": True, "trans_cd": creds["trans_cd"], "trans_password": creds["trans_password"],
                "energy": energy, "target": target, "stats": final, "sessions": out.get("sessions")}
    return {"ok": False, "pending": True, "energy": energy, "target": target, "stats": final,
            "stopped_reason": out.get("stopped_reason") or "",
            "error": f"エナジー{target}にはまだ届きませんでした（現在 {energy}）。育成の経過は保存済みです。"}


def trial_ready(mod, trial_group: str = "all") -> bool:
    """試練周回が実行できる状態か。

    終了形式（ordeal.FinishOrdeal）と報酬量は2026-12-13に実機で確定済みで、
    以前の not_ready ゲートは解除した。残すのは能力確認だけ：エンジンに
    エナジー予算対応の farm_trial_items（energy_budget 引数）があり、
    TRIAL_FINISH_VERIFIED が開いていること。系統指定のときは item_ids 引数も
    要る（無いエンジンで全部集めてしまう事故を防ぐ）。古いエンジンのままでは
    予算・系統を守れないため、その場合は実行を断る（Mac本番エンジン反映待ち）。"""
    fn = getattr(mod, "farm_trial_items", None)
    if not callable(fn) or not bool(getattr(mod, "TRIAL_FINISH_VERIFIED", False)):
        return False
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    has_kwargs = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    if "energy_budget" not in params and not has_kwargs:
        return False
    if trial_group != "all" and "item_ids" not in params and not has_kwargs:
        return False
    return True


def _trial_sync(mod, job: _Job, trans_cd: str, password: str, save_cb, loop=None,
                energy_budget: int = TRIAL_ENERGY_BUDGET_DEFAULT,
                energy_used: int = 0, trial_group: str = "all") -> dict:
    """試練アイテム周回（同期・スレッドで実行）。エナジー予算指定型。

    引き継ぎ→ farm_trial_items（対象アイテム100個、または予算使い切りまで）。
    trial_group で系統を指定すると、その系統のアイテムだけを対象にする。
    前提は「試練大開放が有効なアカウント」であること（チケットは代行では使わない）。
    大開放が有効でなければ stopped_reason="not_all_open" の確定失敗にする。
    完了は橋渡し側でも確かめる：サーバー実数の所持数が全アイテム100以上か、
    予算を使い切った（使用量が予算以内で、次の回復1回分5が残っていない）か、
    アカウント残高不足で止まった場合だけ完了にする。エンジンの申告だけは信じない。
    一時的な通信エラー等は pending=True（再開可能。energy_used を引き継ぐので
    予算はリセットされない）。経過は save_cb へ渡す。"""
    budget = int(energy_budget)
    used_start = max(0, int(energy_used or 0))
    group = trial_group if trial_group in TRIAL_GROUP_ITEM_IDS else "all"
    target_ids = TRIAL_GROUP_ITEM_IDS[group]
    try:
        client = _takeover(mod, trans_cd, password, _device_id())
    except Exception as exc:  # noqa: BLE001  引き継ぎの失敗は、周回の失敗と分けて返す
        return {"ok": False, "error": f"引き継ぎに失敗：{exc}",
                "energy_budget": budget, "energy_used": used_start, "trial_group": group}

    state = {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "counts": {},
             "below": None, "energy_used": used_start, "stamina": None}

    def _payload() -> dict:
        return {"matches": state["matches"], "wins": state["wins"],
                "losses": state["losses"], "draws": state["draws"],
                "gift_energy": 0, "target": TRIAL_TARGET,
                "below": state["below"], "counts": dict(state["counts"]),
                "min_count": min(state["counts"].values()) if state["counts"] else 0,
                "energy_budget": budget, "energy_used": state["energy_used"],
                "trial_group": group, "stamina": state["stamina"]}

    def _emit_progress():
        payload = _payload()
        job.progress = dict(payload)
        if loop is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(_emit(job, "progress", payload), loop)
                fut.result(timeout=10)
            except Exception:  # noqa: BLE001  進捗の通知で周回は止めない
                pass

    def _log(*args):
        job.check_deadline()
        line = str(args[0]) if args else ""
        m = _MATCH_LOG.match(line)
        if m:
            state["matches"] = int(m.group(1))

    def _progress(p: dict):
        # farm_trial_items の進捗：所持数・使用エナジーを経過として保存し、進捗イベントを出す
        job.check_deadline()
        state["counts"] = {int(k): int(v) for k, v in (p.get("counts") or {}).items()}
        state["below"] = p.get("below")
        for k in ("matches", "wins", "losses", "draws"):
            if p.get(k) is not None:
                state[k] = int(p[k])
        if p.get("energy_used") is not None:
            state["energy_used"] = int(p["energy_used"])
        if p.get("stamina") is not None:
            state["stamina"] = int(p["stamina"])
        _save_progress(save_cb, {"counts": dict(state["counts"]), "matches": state["matches"],
                                 "below": state["below"], "target": TRIAL_TARGET,
                                 "energy_budget": budget, "trial_group": group,
                                 "energy_used": state["energy_used"]})
        _emit_progress()

    def _pending(error: str, **extra) -> dict:
        return {"ok": False, "pending": True, "target": TRIAL_TARGET,
                "below": state["below"], "counts": dict(state["counts"]),
                "energy_budget": budget, "energy_used": state["energy_used"],
                "trial_group": group, "error": error, **extra}

    try:
        farm_kwargs = {}
        if target_ids is not None:
            farm_kwargs["item_ids"] = list(target_ids)
        out = mod.farm_trial_items(client, target=TRIAL_TARGET,
                                   energy_budget=budget, energy_used=used_start,
                                   reward_multi=3,
                                   on_progress=_progress, log=_log, **farm_kwargs)
    except _StopRequested:
        return {**_pending("止めました（試合の区切りで停止）。集めた分の経過は保存済みです。"),
                "stopped": True, "reason": job.stop_reason or "manual"}
    except Exception as exc:  # noqa: BLE001  セッション切れ・通信エラー等は失敗で確定させず、再開できる形で返す
        if type(exc).__name__ == "TrialFinishUnverified":
            return {"ok": False, "code": "not_ready",
                    "energy_budget": budget, "energy_used": state["energy_used"],
                    "trial_group": group,
                    "error": "試練エンジンが未対応のため、まだ実行できません。オーナー作業待ちにしてください。"}
        return _pending(f"一時的なエラー（{type(exc).__name__}）で周回を中断しました。"
                        "経過は保存済みで、再開できます（予算は引き継がれます）。")
    if not isinstance(out, dict):   # エンジンが結果を返さなかったら、成功とは言わない
        return _pending("周回の結果が返りませんでした。経過は保存済みで、再開できます。")
    counts = {}
    for k, v in (out.get("counts") or {}).items():
        try:
            counts[int(k)] = int(v)
        except (TypeError, ValueError):
            continue
    if target_ids is not None:
        # 系統指定のときは対象アイテムだけで完了判定する（対象外の不足で完了にしない／
        # 対象外が揃っていても完了にしない）。行が無い対象は0として数える。
        counts = {i: int(counts.get(i, 0)) for i in target_ids}
    try:
        used = int(out.get("energy_used"))
    except (TypeError, ValueError):
        used = state["energy_used"]
    reason = str(out.get("stopped_reason") or "")
    below = sum(1 for v in counts.values() if v < TRIAL_TARGET) if counts else out.get("below")
    stats = {"matches": int(out.get("matches") or state["matches"]),
             "wins": int(out.get("wins") or 0), "losses": int(out.get("losses") or 0),
             "draws": int(out.get("draws") or 0), "kinds": len(counts),
             "below": below,
             "min_count": min(counts.values()) if counts else 0,
             "energy_budget": budget, "energy_used": used, "trial_group": group,
             "stopped_reason": reason}
    base = {"stats": stats, "counts": counts, "target": TRIAL_TARGET,
            "below": below, "energy_budget": budget, "energy_used": used,
            "trial_group": group, "stopped_reason": reason}
    if reason == "not_all_open":
        # 前提条件（大開放）が無かった：再開しても同じ結果になるので、理由を返して確定させる
        return {"ok": False, "code": "not_all_open", **base,
                "error": "試練大開放が有効ではありませんでした。ゲーム内で試練大開放を有効にしてから、もう一度ご注文ください。"}
    if used > budget:
        # 予算を超えた申告は完了にしない（回復は5ずつで、残り5未満では回復しない設計）
        return {**_pending("使用エナジーが予算を超えたため、完了にしませんでした。管理者にご連絡ください。"),
                **base, "pending": True}
    # 完了条件1：サーバー実数で全アイテム目標以上
    if counts and all(v >= TRIAL_TARGET for v in counts.values()):
        return {"ok": True, **base}
    # 完了条件2：予算を使い切った（次の回復1回分が残っていない）
    if reason == "budget_exhausted" and counts and budget - used < TRIAL_RECOVERY_ENERGY:
        return {"ok": True, **base}
    # 完了条件3：アカウントのエナジー残高自体が尽きた（これ以上は回せない）
    if reason == "energy_shortage" and counts:
        return {"ok": True, **base}
    return {**_pending(f"対象アイテム{TRIAL_TARGET}個にはまだ届きませんでした。"
                        "経過は保存済みで、再開できます（予算は引き継がれます）。"),
            **base, "pending": True}


async def run_trial(ref: str, trans_cd: str, password: str, on_event=None, *,
                    on_progress_save=None,
                    energy_budget: int = TRIAL_ENERGY_BUDGET_DEFAULT,
                    energy_used: int = 0, trial_group: str = "all",
                    time_limit: float | None = None, timeout_grace: float | None = None) -> dict:
    """試練アイテム周回（エナジー予算指定型・系統指定可）。

    戻り値 {ok, error?, code?, pending?, stats?, counts?, energy_budget, energy_used, trial_group}。
    終了形式・報酬量は実機確定済みで not_ready ゲートは解除済み。ただし
    エナジー予算（系統指定時は item_ids も）対応エンジンが入っていない場合は
    code="not_ready" で断る（料金が未設定の間は注文自体が作れないので、二重の安全弁になる）。
    上限時間（既定5.5時間。大開放5時間を踏まえた値）を超えたら協調停止する。"""
    job, err = _gate(ref, "trial", on_event)
    if err is not None:
        return err
    try:
        try:
            mod = _load()
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        group = trial_group if trial_group in TRIAL_GROUP_ITEM_IDS else "all"
        if not trial_ready(mod, group):
            return {"ok": False, "code": "not_ready",
                    "energy_budget": int(energy_budget), "energy_used": int(energy_used or 0),
                    "trial_group": group,
                    "error": "試練アイテム周回はエンジン反映が終わるまで実行できません。オーナー作業待ちにしてください。"}
        await _emit_started(job, "trial")
        try:
            loop = asyncio.get_running_loop()   # スレッド側から進捗イベントを戻すために渡す
            result = await _run_with_limit(job, _trial_sync, mod, job, str(trans_cd), str(password),
                                           on_progress_save, loop,
                                           int(energy_budget), int(energy_used or 0), group,
                                           time_limit=time_limit, timeout_grace=timeout_grace)
            if result.get("code") == "timeout":
                result = {**result, "energy_budget": int(energy_budget),
                          "energy_used": int((job.progress or {}).get("energy_used") or energy_used or 0),
                          "trial_group": group,
                          "below": (job.progress or {}).get("below")}
            return result
        except Exception as exc:  # noqa: BLE001  通信・エンジンの失敗はここで止める（お店は落とさない）
            log.exception("psp2 trial run failed")
            return {"ok": False, "error": f"周回中にエラー（{type(exc).__name__}）。途中まで回っている可能性があります。"}
    finally:
        if not job.detached:
            job.running = False


async def create_account(ref: str, on_event=None, *,
                         time_limit: float | None = None, timeout_grace: float | None = None) -> dict:
    """新規アカウント作成（チュートリアル全行程→引き継ぎ発行まで）。戻り値 {ok, trans_cd, trans_password, ...}。
    上限時間（既定30分）を超えたら協調停止し、code="timeout" で返す。"""
    job, err = _gate(ref, "account", on_event)
    if err is not None:
        return err
    try:
        try:
            mod = _load()
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        await _emit_started(job, "account")
        try:
            return await _run_with_limit(job, _create_sync, mod, job,
                                         time_limit=time_limit, timeout_grace=timeout_grace)
        except Exception as exc:  # noqa: BLE001
            log.exception("psp2 create account failed")
            return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        if not job.detached:
            job.running = False


async def create_stone(ref: str, on_event=None, *, saved: dict | None = None, on_progress_save=None,
                       target_energy: int | None = None,
                       time_limit: float | None = None, timeout_grace: float | None = None) -> dict:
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
        try:
            mod = _load()
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        await _emit_started(job, "stone")
        try:
            loop = asyncio.get_running_loop()   # スレッド側から進捗イベントを戻すために渡す
            result = await _run_with_limit(job, _stone_sync, mod, job, saved, on_progress_save, loop, target,
                                           time_limit=time_limit, timeout_grace=timeout_grace)
            if result.get("code") == "timeout":
                result = {**result, "target": target,
                          "energy": (job.progress or {}).get("energy")}
            return result
        except Exception as exc:  # noqa: BLE001
            log.exception("psp2 create stone failed")
            return {"ok": False, "error": f"作成中にエラー（{type(exc).__name__}）。"}
    finally:
        if not job.detached:
            job.running = False
