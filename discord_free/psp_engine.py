"""🎌 プロスピA Vロード代行エンジン（リポジトリ外 ~/catsdaiko-host/purosupi/）への橋渡し。

- エンジン本体（KONAMI の API を直接叩く）は**公開リポジトリに入れない**（前からの方針）。ここは、お店が預かった
  引き継ぎコード＋パスワードで「引き継ぎ→Vロード周回」を回し、進み具合を知らせ、途中で止める、だけのうすい層。
- Vロードの“代行”だけ。アカウントの量産（account_creator）・複製（clone_service）は**つながない**（規約・BAN・安全のため）。
- KONAMI と実際に通信する所は、この Mac で実機の垢を使わないと確かめられない。ここで確かめるのは橋渡しの形だけ。
"""
from __future__ import annotations

import logging
import os
import secrets
import sys
import threading

log = logging.getLogger("discord_free.psp_engine")
ENGINE_DIR = os.path.expanduser("~/catsdaiko-host/purosupi")
_engine = None
_lock = threading.Lock()
_jobs: dict[str, object] = {}   # ref → VroadStatus（走っているもの。止める・状況を見るため）


def available() -> bool:
    return os.path.isfile(os.path.join(ENGINE_DIR, "vroad_runner.py"))


def _load():
    """エンジンを読み込む（1回だけ）。無ければ OpError 相当の RuntimeError。"""
    global _engine
    with _lock:
        if _engine is not None:
            return _engine
        if not available():
            raise RuntimeError("プロスピのエンジンが入っていません（~/catsdaiko-host/purosupi/）。")
        if ENGINE_DIR not in sys.path:
            sys.path.insert(0, ENGINE_DIR)
        import device_profiles
        import psp_client
        import storage
        import vroad_runner
        _engine = (psp_client, vroad_runner, storage, device_profiles)
        return _engine


def _device_id() -> str:
    return "A02-" + secrets.token_hex(16)


def active(ref: str) -> bool:
    st = _jobs.get(ref)
    return bool(st and getattr(st, "running", False))


def stop(ref: str, reason: str = "manual") -> bool:
    """走っている周回を止める（いまの試合が区切りまで行ったら終わる）。"""
    st = _jobs.get(ref)
    if st is None or not getattr(st, "running", False):
        return False
    st.request_stop(reason)
    return True


def status(ref: str) -> dict | None:
    st = _jobs.get(ref)
    if st is None:
        return None
    s = st.stats
    return {"running": bool(st.running), "done": int(getattr(s, "matches_done", 0)),
            "won": int(getattr(s, "matches_won", 0)), "lost": int(getattr(s, "matches_lost", 0)),
            "reason": getattr(s, "stopped_reason", "") or ""}


async def run_vroad(ref: str, trans_cd: str, password: str, laps: int, use_energy: bool, note: str, on_event) -> dict:
    """引き継ぎ→Vロード周回を1本。on_event(kind, payload) で進み具合を知らせる。戻り値 {ok, error?, preview?, stats?}。
    同じ ref が走っていれば断る。KONAMI と実際に通信するのはここから先（実機でないと確かめられない）。"""
    if active(ref):
        return {"ok": False, "error": "この注文はもう実行中です。"}
    # 申告値（周回数）はここでも確かめる：数字でない・範囲外のままエンジンに渡すと、
    # 例外で落ちる／際限なく回り続ける事故になる（上限は psp.CUSTOM_MAX_LAPS と同じ100）。
    try:
        laps_n = int(laps or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "周回数が正しくありません。"}
    laps_n = max(0, min(laps_n, 100))
    try:
        psp_client, vroad_runner, storage, device_profiles = _load()
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}

    prof = device_profiles.pick()
    device_id = _device_id()
    # ① 引き継ぎ（お客さんの垢を、この端末プロファイルへ引き継ぐ＝代行の入口。にゃんこ等のログインと同じ位置づけ）
    try:
        async with psp_client.PspClient(login_id="", token="", device_unique_id=device_id,
                                        d9_val="error:empty uc.", user_agent=prof.user_agent()) as c:
            try:
                await c.get_system_info()
            except psp_client.PspApiError:
                pass
            res = await c.takeover_by_password(trans_cd, password)
    except Exception as exc:  # noqa: BLE001  通信・エンジンの失敗はここで止める（お店は落とさない）
        log.exception("psp takeover failed")
        return {"ok": False, "error": f"引き継ぎでエラー（{type(exc).__name__}）。"}
    if not res.get("ok"):
        return {"ok": False, "error": "引き継ぎに失敗（" + str(res.get("step") or "?") + "）：" + "; ".join(res.get("errors") or [])[:400]}

    # ② Vロード周回
    acc = storage.Account(discord_user_id=0, login_id=res["login_id"], token=res["token"], device_unique_id=device_id,
                          user_agent=prof.user_agent(), device_name=getattr(prof, "model", ""), note=str(note)[:120],
                          use_energy=bool(use_energy), target_laps=laps_n, job_active=True)
    st = vroad_runner.VroadStatus(account=acc, store=None)
    st.on_event = on_event
    _jobs[ref] = st
    try:
        await vroad_runner.VroadRunner(st).run()
    except Exception as exc:  # noqa: BLE001
        log.exception("psp vroad run failed")
        return {"ok": False, "error": f"周回中にエラー（{type(exc).__name__}）。途中まで回っている可能性があります。",
                "preview": res.get("preview") or {}}
    finally:
        st.running = False
    s = st.stats
    return {"ok": True, "preview": res.get("preview") or {},
            "stats": {"done": int(getattr(s, "matches_done", 0)), "won": int(getattr(s, "matches_won", 0)),
                      "lost": int(getattr(s, "matches_lost", 0)), "reason": getattr(s, "stopped_reason", "") or ""}}


# ── 量産（新規垢を作って在庫へ）────────────────────────────────────────────
# Vロード代行とは別のエンジン入口。account_creator.py / bulk.py を使って新規垢を払い出す。
# 「複製（clone_service）」はここでも使わない。新規作成＝チュートリアル済みの空の垢を作るだけ。
def bulk_available() -> bool:
    return (os.path.isfile(os.path.join(ENGINE_DIR, "account_creator.py"))
            and os.path.isfile(os.path.join(ENGINE_DIR, "bulk.py")))


def _load_bulk():
    """量産エンジン（account_creator）を読み込む。無ければ RuntimeError。"""
    if not bulk_available():
        raise RuntimeError("量産エンジンが入っていません（~/catsdaiko-host/purosupi/ に account_creator.py / bulk.py）。")
    if ENGINE_DIR not in sys.path:
        sys.path.insert(0, ENGINE_DIR)
    import account_creator
    return account_creator


async def run_bulk_create(count: int, *, interval=(4.0, 8.0), user_name: str = "プロスピA",
                          team_id: int = 9, on_progress=None) -> list:
    """新規垢を count 個、ジッター（interval 秒）付きで払い出す。
    戻り値は各垢の dict リスト（ok / login_id / trans_cd / trans_password / user_name / device_name / error?）。
    KONAMI と実際に通信するのはここから先（実機でないと確かめられない）。"""
    try:
        n = int(count)
    except (TypeError, ValueError):
        return []   # 数字でない個数は払い出さない（呼び出し側＝管理操作でも、例外で落とさない）
    account_creator = _load_bulk()
    return await account_creator.create_accounts_bulk(
        max(1, min(n, 200)), interval=interval, user_name=user_name, team_id=int(team_id), on_progress=on_progress)
