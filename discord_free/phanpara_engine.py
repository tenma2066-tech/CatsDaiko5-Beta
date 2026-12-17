"""🌀 ファンパレ代行エンジンへの橋渡し。

クライアント本体は discord_free/phanpara_client/（CRYPT送受信・回収ランナー）。
秘密素材（ApiKey・EnvironmentData・マスタキャッシュ・注文ごとのトークン）は
リポジトリ外の作業フォルダ（PHANPARA_HOME、既定 ~/catsdaiko-host/phanpara/）。

- 安全の既定（お店の方針）:
  - 環境変数 **PHANPARA_LIVE=1 でない限り、ジョブは実行しない**（既定オフ。
    オフの間の注文はオーナー作業待ち）。
  - ジョブは ref 単位で1本だけ（多重起動防止）。stop() は項目の区切りで
    止まる協調停止。
  - お預かり型は Verify が通ってから Execute する（失敗したらアカウントは
    元のまま）。Execute 後は経過に実行済みフラグを残し、再開時は再実行しない
    （セッションの refresh から続ける）。
  - 制限系応答（AccountBan / IntegrityViolated / UserRestricted /
    NeedReCaptcha 系）で即停止し、自動再開はしない（管理者通知）。
  - AP回復の廻珠消費には上限（PHANPARA_AP_SPEND_CAP、既定1000）があり、
    消費量は結果に残して完了DMに明記する。
  - 初期垢の新規登録は同時1件＋間隔（PHANPARA_REGISTER_INTERVAL_SEC、
    既定600秒）のペースガード付き（同一IP連続登録の制限が未確認のため）。
  - 完了判定はサーバー実数（残高・進行）で検証してから返却用連携IDを
    再発行し、それまで含めて1注文の完了とする。途中失敗でも、預かり済み
    アカウントは返却用連携IDの発行を試みる。
- エンジンは同期処理なので、実行はスレッドへ逃がす（asyncio.to_thread）。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import secrets
import string
import threading
import time
from pathlib import Path

log = logging.getLogger("discord_free.phanpara_engine")
_jobs: dict[str, "_Job"] = {}   # ref → _Job（走っているもの。止める・状況を見るため）

# ジョブの上限時間（秒）。実測ではフルセットで数時間級。上限で止めても
# pending で経過から再開できる（サーバー状態が正のため二重実行にならない）。
JOB_TIME_LIMITS = {"full": 6 * 3600, "tower": 3 * 3600, "story": 3 * 3600,
                   "bosses": 2 * 3600, "initial": 7 * 3600}
JOB_TIMEOUT_GRACE = 300

# AP回復で使ってよい廻珠の上限（1注文あたり）。実測のフルセット消費は240。
AP_SPEND_CAP_DEFAULT = 1000
# 新規登録の間隔（秒）。同一IP連続登録の制限が未確認のため保守的に置く。
REGISTER_INTERVAL_DEFAULT = 600

_register_lock = threading.Lock()


def live_on() -> bool:
    """実通信ゲート（既定オフ）。オンでない限りジョブは実行しない。"""
    return os.environ.get("PHANPARA_LIVE", "") == "1"


def home() -> Path:
    from .phanpara_client.envdata import phanpara_home
    return phanpara_home()


def available() -> bool:
    """秘密素材（ApiKey・EnvironmentData）が作業フォルダに揃っているか。"""
    h = home()
    return (h / "api_key.bin").is_file() and (h / "environment_data.json").is_file()


def ap_spend_cap() -> int:
    try:
        return max(0, int(os.environ.get("PHANPARA_AP_SPEND_CAP", "") or AP_SPEND_CAP_DEFAULT))
    except ValueError:
        return AP_SPEND_CAP_DEFAULT


def register_interval() -> int:
    try:
        return max(0, int(os.environ.get("PHANPARA_REGISTER_INTERVAL_SEC", "")
                          or REGISTER_INTERVAL_DEFAULT))
    except ValueError:
        return REGISTER_INTERVAL_DEFAULT


class _StopRequested(Exception):
    """協調停止（項目の区切りで止まる）。"""


class _Job:
    """ref 単位のジョブ状態（こちら側の台帳）。"""

    def __init__(self, ref: str, kind: str):
        self.ref, self.kind = ref, kind
        self.running = False
        self.stopped = False
        self.stop_reason = ""
        self.progress: dict = {}
        self.on_event = None
        self.started_at = time.monotonic()
        self.deadline: float | None = None
        self.detached = False
        self.late_result: dict | None = None

    def request_stop(self, reason: str = "manual") -> None:
        self.stopped = True
        self.stop_reason = reason or "manual"

    def check_deadline(self) -> None:
        if self.deadline is not None and time.monotonic() >= self.deadline and not self.stopped:
            self.request_stop("timeout")
        if self.stopped:
            raise _StopRequested()


def active(ref: str) -> bool:
    st = _jobs.get(ref)
    return bool(st and st.running)


def stop(ref: str, reason: str = "manual") -> bool:
    """走っているジョブを止める（いまの項目が区切りまで行ったら終わる）。"""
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


async def _emit(job: _Job, kind: str, payload: dict) -> None:
    cb = job.on_event
    if cb is None:
        return
    r = cb(kind, payload)
    if inspect.iscoroutine(r):
        await r


def _gate(ref: str, kind: str, on_event) -> tuple[_Job | None, dict | None]:
    """多重起動防止＋LIVE ゲート。通れば (job, None)、断れば (None, エラー dict)。"""
    if active(ref):
        return None, {"ok": False, "code": "already_running", "error": "この注文はもう実行中です。"}
    if not live_on():
        return None, {"ok": False, "code": "not_live",
                      "error": "ファンパレエンジンは実通信オフです（PHANPARA_LIVE=1 で有効・既定オフ）。オーナー作業待ちにしてください。"}
    if not available():
        return None, {"ok": False, "code": "not_ready",
                      "error": "ファンパレエンジンの素材（api_key.bin / environment_data.json）が作業フォルダにありません。"}
    job = _Job(ref, kind)
    job.on_event = on_event
    job.running = True
    _jobs[ref] = job
    return job, None


def _save_progress(cb, payload: dict) -> None:
    if cb is None:
        return
    try:
        cb(dict(payload))
    except Exception:  # noqa: BLE001  経過保存の失敗で作業を止めない
        log.exception("phanpara progress save failed")


def _gen_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(12))


def _pace_register(job: _Job) -> None:
    """新規登録のペースガード：同時1件＋前回登録から間隔を空ける。

    前回時刻は作業フォルダに残す（再起動しても間隔を守る）。待ち時間中も
    停止指示・時間上限を確認する。"""
    interval = register_interval()
    pace_file = home() / "register_pace.json"
    while True:
        job.check_deadline()
        try:
            last = float(json.loads(pace_file.read_text()).get("last_register_at") or 0)
        except Exception:  # noqa: BLE001
            last = 0.0
        wait = interval - (time.time() - last)
        if wait <= 0:
            return
        time.sleep(min(wait, 5.0))


def _mark_registered() -> None:
    pace_file = home() / "register_pace.json"
    try:
        pace_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(pace_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"last_register_at": time.time()}, fh)
    except OSError:
        log.exception("phanpara register pace save failed")


def _build_client(ref: str):
    """注文ごとのトークンストア（0600・分離）でクライアントを作る。"""
    from .phanpara_client.client import PhanparaClient
    from .phanpara_client.envdata import EnvironmentData
    from .phanpara_client.token_store import TokenStore
    from .phanpara_client.transport import UrllibTransport

    h = home()
    env = EnvironmentData.load(h / "environment_data.json").with_platform(1)
    order_dir = h / "orders" / ref
    order_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(order_dir, 0o700)
    except OSError:
        pass
    store = TokenStore(order_dir / "tokens.json")
    api_key = (h / "api_key.bin").read_bytes()
    return PhanparaClient(env, store, transport=UrllibTransport(),
                          api_key=api_key)


def _issue_return(client) -> dict:
    """返却／納品用の連携ID＋パスワードを発行する（失敗しても例外にしない）。"""
    password = _gen_password()
    try:
        resp, transfer_id = client.update_password(password)
    except Exception as exc:  # noqa: BLE001
        return {"return_error": f"返却用連携IDの発行に失敗: {exc}"}
    if resp.status != 200 or not transfer_id:
        return {"return_error": f"返却用連携IDの発行に失敗 HTTP {resp.status}"}
    return {"return_transfer_id": transfer_id, "return_password": password}


def _api_error_detail(client) -> str:
    """直近応答の ApiError Code/Message だけを文字列にする（トークンは含めない）。"""
    payload = getattr(client, "last_payload", None)
    if isinstance(payload, dict) and ("Code" in payload or "code" in payload):
        return (f" errCode={payload.get('Code', payload.get('code'))}"
                f" errMessage={payload.get('Message', payload.get('message'))}")
    return ""


def _resume_session(client, job) -> dict | None:
    """refresh→login でセッションを再開する。成功なら None、失敗なら結果 dict。

    失敗理由（両方の HTTP ステータスと ApiError）は必ずログと error に残す。
    2026-12-15〜16、理由を捨てていたため v4.1.0 公開によるバージョン拒否
    （HTTP 426）に気づけず、20件が無言で再開を繰り返した。
    426 は code="version_outdated"・pending=True（更新後に再開できるので
    確定失敗にしない）。生産の一時停止と管理者通知はボット側が担う。"""
    resp = client.refresh()
    if resp.status == 200:
        return None
    refresh_detail = f"refresh HTTP {resp.status}{_api_error_detail(client)}"
    resp = client.login()
    if resp.status == 200:
        return None
    login_detail = f"login HTTP {resp.status}{_api_error_detail(client)}"
    detail = f"{refresh_detail} / {login_detail}"
    log.warning("phanpara session resume failed (%s): %s", job.ref, detail)
    if resp.status == 426 or "refresh HTTP 426" in refresh_detail:
        return {"ok": False, "code": "version_outdated", "pending": True,
                "error": ("アプリのバージョンが古く、サーバーに拒否されています"
                          f"（{detail}）。environment_data と鍵の更新が必要です。"
                          "経過は保存済みで、更新後に再開できます。")}
    return {"ok": False, "pending": True,
            "error": f"セッションの再開に失敗しました（{detail}）。管理者確認が必要です。"}


def _run_sync(job: _Job, menu: str, transfer_id: str, password: str,
              saved: dict | None, save_cb, loop=None) -> dict:
    """注文1件の実行（同期・スレッドで実行）。結果 dict を返す。

    pending=True は「経過保存済み・再開可能」（outcome を確定しない）。
    制限系は code="restriction" で pending=False（自動再開しない）。"""
    from .phanpara_client.masters import MasterCache
    from .phanpara_client.runner import (PHASE_LABELS, PhaseStop, Runner,
                                        StopAll, VersionStop)

    progress = dict(saved or {})
    client = None
    runner = None
    took_over = bool(progress.get("executed") or progress.get("registered"))

    def _progress_save(**updates):
        progress.update(updates)
        _save_progress(save_cb, progress)

    def _event(phase, info):
        payload = dict(info)
        payload["phase"] = phase
        payload["phase_label"] = PHASE_LABELS.get(phase, phase)
        job.progress = payload
        if loop is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    _emit(job, "progress", payload), loop)
                fut.result(timeout=10)
            except Exception:  # noqa: BLE001  進捗通知で作業は止めない
                pass

    try:
        client = _build_client(job.ref)
        if menu == "initial":
            if not progress.get("registered"):
                with _register_lock:
                    _pace_register(job)
                    name = os.environ.get("PHANPARA_PLAYER_NAME", "") or "てま"
                    resp = client.create_user(name)
                    if resp.status != 200:
                        return {"ok": False, "code": "register_failed",
                                "error": f"新規登録に失敗しました HTTP {resp.status}"}
                    _mark_registered()
                resp = client.login()
                if resp.status != 200:
                    return {"ok": False, "pending": True,
                            "error": f"登録後のログインに失敗しました HTTP {resp.status}"}
                took_over = True
                _progress_save(registered=True)
            else:
                failure = _resume_session(client, job)
                if failure is not None:
                    return failure
        else:
            if not progress.get("executed"):
                resp = client.verify_transfer(transfer_id, password)
                if resp.status != 200:
                    return {"ok": False, "code": "verify_failed",
                            "error": ("データ連携の確認（Verify）に失敗しました"
                                      f" HTTP {resp.status}。アカウントは元のままです。")}
                resp = client.execute_transfer(transfer_id, password)
                if resp.status != 200:
                    return {"ok": False, "code": "verify_failed",
                            "error": f"データ連携の実行（Execute）に失敗しました HTTP {resp.status}"}
                took_over = True
                _progress_save(executed=True)
                resp = client.login()
                if resp.status != 200:
                    return {"ok": False, "pending": True,
                            "error": f"引き継ぎ後のログインに失敗しました HTTP {resp.status}"}
            else:
                failure = _resume_session(client, job)
                if failure is not None:
                    return failure

        masters = MasterCache(home() / "masters")
        masters.ensure(client, log=lambda *a: log.info("phanpara %s", " ".join(map(str, a))))
        runner = Runner(
            client, masters,
            ap_spend_cap=ap_spend_cap(),
            spent_so_far=int(progress.get("currency_spent") or 0),
            on_event=_event,
            should_stop=lambda: _should_stop(job),
            log=lambda *a: log.info("phanpara[%s] %s", job.ref, " ".join(map(str, a))))
        if menu == "initial":
            # チュートリアルSkip＋初期プレゼント回収（実証済み手順）。
            # 失敗は PhaseStop として下の pending 処理に回る（再開可能）。
            runner.tutorial_init()
            _progress_save(tutorial_done=True,
                           currency_spent=runner.currency_spent)
        summary = runner.run_menu(menu)
        _progress_save(currency_spent=runner.currency_spent,
                       balance=summary.get("balance"))
        result = {"ok": True, "menu": menu,
                  "balance": summary.get("balance"),
                  "start_balance": summary.get("start_balance"),
                  "level": summary.get("level"),
                  "cleared_seq": summary.get("cleared_seq"),
                  "tower_max_floor": summary.get("tower_max_floor"),
                  "currency_spent": runner.currency_spent,
                  "phases": summary.get("phases") or {}}
        result.update(_issue_return(client))
        if result.get("return_error"):
            # 回収は終わったが返却IDが出せない＝完了とは言わない（管理者対応）
            result["ok"] = False
            result["pending"] = True
            result["error"] = result["return_error"]
        return result
    except _StopRequested:
        spent = runner.currency_spent if runner else int(progress.get("currency_spent") or 0)
        _progress_save(currency_spent=spent)
        return {"ok": False, "stopped": True, "pending": True,
                "reason": job.stop_reason or "manual",
                "currency_spent": spent,
                "error": "止めました（項目の区切りで停止）。経過は保存済みで、再開できます。"}
    except StopAll as exc:
        spent = runner.currency_spent if runner else int(progress.get("currency_spent") or 0)
        _progress_save(currency_spent=spent)
        result = {"ok": False, "code": "restriction", "pending": False,
                  "currency_spent": spent,
                  "error": f"制限系の応答で即停止しました: {exc}"}
        if took_over and client is not None:
            result.update(_issue_return(client))
        return result
    except VersionStop as exc:
        spent = runner.currency_spent if runner else int(progress.get("currency_spent") or 0)
        _progress_save(currency_spent=spent)
        log.warning("phanpara version outdated (%s): %s", job.ref, exc)
        return {"ok": False, "code": "version_outdated", "pending": True,
                "currency_spent": spent,
                "error": (f"{exc}。environment_data と鍵の更新が必要です。"
                          "経過は保存済みで、更新後に再開できます。")}
    except PhaseStop as exc:
        spent = runner.currency_spent if runner else int(progress.get("currency_spent") or 0)
        _progress_save(currency_spent=spent)
        if job.stopped:   # 停止指示・時間上限で止まった分
            return {"ok": False, "stopped": True, "pending": True,
                    "reason": job.stop_reason or "manual",
                    "currency_spent": spent,
                    "error": "止めました（項目の区切りで停止）。経過は保存済みで、再開できます。"}
        return {"ok": False, "pending": True, "currency_spent": spent,
                "error": str(exc)}
    except Exception as exc:  # noqa: BLE001  想定外も結果として返す（握りつぶさない）
        log.exception("phanpara job failed (%s %s)", menu, job.ref)
        spent = runner.currency_spent if runner else int(progress.get("currency_spent") or 0)
        _progress_save(currency_spent=spent)
        result = {"ok": False, "pending": True, "currency_spent": spent,
                  "error": f"想定外のエラー: {exc}"}
        if took_over and client is not None:
            result.update(_issue_return(client))
        return result


def _should_stop(job: _Job) -> bool:
    if job.deadline is not None and time.monotonic() >= job.deadline and not job.stopped:
        job.request_stop("timeout")
    return job.stopped


async def _emit_started(job: _Job, kind: str) -> None:
    try:
        await _emit(job, "started", {"kind": kind})
    except Exception:  # noqa: BLE001
        log.exception("phanpara started event failed (%s)", job.ref)


def _timeout_result(job: _Job, limit: float) -> dict:
    return {"ok": False, "code": "timeout", "stopped": True, "reason": "timeout",
            "pending": True,
            "error": (f"上限時間（{int(limit // 60)}分）を超えたため止めました。"
                      "経過は保存済みで、管理者に知らせました。")}


async def _run_with_limit(job: _Job, fn, *args, time_limit: float | None = None,
                          timeout_grace: float | None = None) -> dict:
    """同期エンジンをスレッドで実行し、上限時間を橋渡し側で守る（psp2 と同じ形）。"""
    limit = JOB_TIME_LIMITS.get(job.kind, 3600) if time_limit is None else float(time_limit)
    grace = JOB_TIMEOUT_GRACE if timeout_grace is None else float(timeout_grace)
    job.started_at = time.monotonic()
    job.deadline = job.started_at + limit
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=limit)
    except (asyncio.TimeoutError, TimeoutError):
        job.request_stop("timeout")
        log.warning("phanpara job timeout (%s %s, limit %ss)", job.kind, job.ref, limit)
        try:
            await _emit(job, "timeout", {"kind": job.kind, "time_limit": limit})
        except Exception:  # noqa: BLE001
            log.exception("phanpara timeout event failed (%s)", job.ref)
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
                log.warning("phanpara job finished after timeout (%s %s)", _job.kind, _job.ref)

            task.add_done_callback(_done)
            return _timeout_result(job, limit)


async def run_order(ref: str, menu: str, transfer_id: str = "", password: str = "",
                    on_event=None, *, saved: dict | None = None,
                    on_progress_save=None,
                    time_limit: float | None = None,
                    timeout_grace: float | None = None) -> dict:
    """注文1件を実行する。結果 dict（ok / error / code / pending / 残高など）。"""
    job, err = _gate(ref, menu, on_event)
    if err is not None:
        return err
    try:
        await _emit_started(job, menu)
        loop = asyncio.get_running_loop()
        return await _run_with_limit(
            job, _run_sync, job, menu, transfer_id, password, saved,
            on_progress_save, loop,
            time_limit=time_limit, timeout_grace=timeout_grace)
    finally:
        if not job.detached:
            job.running = False
