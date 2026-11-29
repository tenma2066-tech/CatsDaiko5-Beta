"""ボットの中身（Discord に依存しない部分）。権限の確認と、PayPay ログインの呼び出し。
パスワード・SMSコード・トークンは、返す文面にもログにも出さない。"""
from __future__ import annotations

import asyncio
import re
import time

import paypay_gateway as G
import paypay_mobile_login as M


def parse_owner_ids(text: str | None) -> set[int]:
    """「,」区切りの Discord ユーザーID（数字17〜20桁）。形の違うものは捨てる。"""
    out = set()
    for part in re.split(r"[,\s]+", text or ""):
        if re.fullmatch(r"[0-9]{15,22}", part):
            out.add(int(part))
    return out


def is_owner(user_id: int, owners: set[int]) -> bool:
    """許可したユーザーだけ。許可リストが空なら、だれも使えない。"""
    return bool(owners) and int(user_id) in owners


def _fmt(ts) -> str:
    return time.strftime("%m/%d %H:%M", time.localtime(ts)) if ts else "-"


def status_text() -> str:
    try:
        st = G.mobile_status()
    except Exception:  # noqa: BLE001
        return "状態を読めませんでした。"
    if st.get("error"):
        return "⚠️ " + st["error"]
    if not st.get("connected"):
        return "🔴 未接続（ログインしていません）"
    return (f"🟢 接続済み（Device …{st.get('device_tail', '')}）\n"
            f"最終更新: {_fmt(st.get('refreshed_at'))} ／ 取得: {_fmt(st.get('imported_at'))}")


async def start_login(phone: str, password: str) -> tuple[str, bool]:
    """電話番号＋パスワードでログインを始める。戻り値は（返す文面, SMSコード入力が必要か）。"""
    try:
        res = await asyncio.to_thread(M.begin_login, phone, password)
    except M.LoginError as exc:
        return "❌ " + exc.message, False
    except Exception:  # noqa: BLE001
        return "❌ ログインに失敗しました。少し待ってからやり直してください。", False
    if res.get("connected"):
        return "✅ ログインできました（SMSは不要でした）。「接続確認」を押してください。", False
    return "📩 SMSを送りました。届いたコードを「SMSコード」ボタンから入れてください。", True


async def finish_login(otp: str) -> str:
    try:
        await asyncio.to_thread(M.finish_login, otp)
    except M.LoginError as exc:
        return "❌ " + exc.message
    except Exception:  # noqa: BLE001
        return "❌ ログインに失敗しました。最初からやり直してください。"
    return "✅ ログインできました。「接続確認」を押して、残高が見えるか確かめてください。"


async def verify() -> str:
    """保存済みのトークンで残高を1回見るだけ（受け取り・送金はしない）。"""
    try:
        res = await G.mobile_verify()
    except Exception:  # noqa: BLE001
        return "❌ 確認できませんでした。"
    if not res.get("ok"):
        return "❌ 確認できません：" + str(res.get("reason") or "不明")
    bal = f"（残高 {res['balance']:,}円）" if res.get("balance") is not None else ""
    return f"✅ モバイルAPIにつながっています{bal}。自動受け取りのオン・オフは、お店の管理画面で行います。"
