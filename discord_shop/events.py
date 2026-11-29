"""注文の状態の変化を、Discord でやること（メッセージ・スタッフ通知・受け渡し・閉じる）に直す。Discord には依存しない。
入力は、お店の注文の状態（shop.snapshot）と、対応表の1件（store の記録）。出力は「やること」のリスト。"""
from __future__ import annotations

import datetime

JST = datetime.timezone(datetime.timedelta(hours=9))

WAIT_TEXT = {
    "manual": "🧾 お支払いのリンクを受け付けました。**お店で入金を確認しています**。確認でき次第、ここにお知らせします。",
    "check": "🕒 お支払いの受け取りを確認しています（保留ではありません。操作は不要です）。確認でき次第、ここにお知らせします。",
    "hold": ("⏸ PayPay 側で送金が**保留**になっています。**送金した方の PayPay アプリ**で、この送金の通知か取引履歴を開き、"
             "画面の案内に沿って確認（承認）すると、自動で先へ進みます。\n"
             "同じリンクを貼り直したり、送金し直したりしないでください（二重払いになります）。"),
}


def jst(ts) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts), JST).strftime("%Y/%m/%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return "-"


def delivery_text(snap: dict) -> str:
    """完了した注文の受け渡しの文面（クーポンのコード・ダウンロードの案内）。"""
    res = snap.get("result") or {}
    product = snap.get("product")
    if product == "source":
        return "📦 ソースコードをお渡しします。下のファイルをダウンロードしてください。"
    code = res.get("coupon")
    if not code:
        return "✅ 完了しました。"
    exp = f"\n有効期限：{jst(res['expires'])}" if res.get("expires") and not res.get("unlimited") else ("\n有効期限：なし（無制限）" if res.get("unlimited") else "")
    how = {"ticket_once": "1回だけ、どの注文も無料になります。",
           "ticket_period": "期間中は、どの注文も何回でも無料になります。",
           "support": "支援のお礼として、次の注文が30%引きになるクーポンです。"}.get(product, "")
    return f"🎟 コードを発行しました。\n## `{code}`\n{how}{exp}\n注文の画面の「クーポン」欄にこのコードを入れてください。"


def plan(snap: dict | None, rec: dict) -> list:
    """やることのリスト。各要素は (種類, 文面, 記録に残すこと)。種類：
    say（スレッドに書く）／staff（スタッフ用チャンネルに入金確認の通知）／staff_dead（要確認の通知）／deliver（受け渡し）／close（スレッドを閉じる）
    「記録に残すこと」は、同じ通知を二度出さないための印（実行したあとに store へ書く）。"""
    acts: list = []
    if snap is None:
        if not rec.get("notified_expired"):
            acts.append(("say", "⌛ この注文は期限切れで、お店から消えました。まだ買いたいときは、パネルからもう一度注文してください。",
                         {"notified_expired": True}))
        acts.append(("close", "expired", {}))
        return acts
    state, wait = snap["state"], snap.get("wait")
    if state == "done":
        if not rec.get("delivered"):
            acts.append(("deliver", delivery_text(snap), {"delivered": True}))
        acts.append(("close", "done", {}))
    elif state == "dead":
        if not rec.get("dead_notice"):
            acts.append(("say", "⚠️ この注文は、自動では確認できませんでした。**お店に連絡が行きました**。お支払い済みの場合は、再送金せずにお待ちください。",
                         {"dead_notice": True}))
            acts.append(("staff_dead", "", {}))
    elif state == "hold":
        if rec.get("last_wait") != wait:
            acts.append(("say", WAIT_TEXT.get(wait or "hold", WAIT_TEXT["hold"]), {"last_wait": wait}))
        if wait == "manual" and not rec.get("staff_msg"):
            acts.append(("staff", "", {}))
    return acts
