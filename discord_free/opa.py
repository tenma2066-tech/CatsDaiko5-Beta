"""🔗 外部サービスとの PayPay アカウント連携（表示の文）。通信は paypay_gateway.opa_*（アプリ用トークンで承認）。

- 連携リンク（…/opa/user_authorization?apiKey=…&requestToken=…）を貼ると、連携先・権限・戻り先 を表示する（読むだけ）。
- 承認すると、その相手（例：Uber Eats）が お店の PayPay で決済できるようになる。取り消すまで続く・取り消せない操作なので、
  管理者だけ・二段構え（暗証番号＋iPhone の6桁）・承認の前に必ず中身を表示する（admin.py の OpaModal / OpaConfirm）。
"""
from __future__ import annotations

import hashlib

import paypay_gateway as G

WARN = ("⚠️ **承認すると、この相手がお店の PayPay から決済・引き落としできるようになります**（取り消すまで続きます）。\n"
        "自分で申し込んだ連携だけを承認してください。心当たりのないリンクは承認しないでください。")


def fingerprint(info: dict) -> str:
    """連携先（apiKey）と権限を1つの短いコードに（表示した内容と、承認する内容が同じか照合する用）。"""
    base = (info.get("apiKey") or "").upper() + "|" + ",".join(sorted(info.get("scopes") or []))
    return hashlib.sha256(base.encode()).hexdigest()[:10]


def _scopes_lines(scopes) -> str:
    if not scopes:
        return "（権限の指定なし）"
    return "\n".join(f"・{G.opa_scope_ja(s)}" for s in scopes)


def preview_text(info: dict, header: str = "") -> str:
    iss = info.get("iss") or "（提供元不明）"
    out = [header or "🔗 **連携リンクの中身**（まだ連携していません）", "",
           f"**連携先**：{iss}\n-# ※ これはリンクの中に書かれた名前です（PayPay が確認した登録名とは限りません）。自分で申し込んだ連携か確かめてください。",
           f"**許可する権限**：\n{_scopes_lines(info.get('scopes'))}"]
    if info.get("redirect"):
        out.append(f"**連携後に戻る先**：{info['redirect']}")
    out += ["", WARN]
    return "\n".join(out)


def granted_text(who: str, scopes) -> str:
    return (f"**連携先**：{who}\n**許可した権限**：\n{_scopes_lines(scopes)}\n\n"
            "-# これで、この相手がお店の PayPay で決済できます。やめるときは「🔗 連携中のサービス」から確認・取り消しできます。")


def list_text(rows: list) -> str:
    if not rows:
        return "🔗 いま連携しているサービスはありません。"
    out = [f"🔗 **連携中のサービス（{len(rows)}件）**"]
    for r in rows[:25]:
        name = r.get("clientName") or r.get("clientId") or "（名称不明）"
        sc = r.get("scope") or r.get("scopes") or []
        if isinstance(sc, str):
            sc = [x for x in sc.split(",") if x]
        out.append(f"・**{name}**" + (f"（{len(sc)}個の権限）" if sc else ""))
    return "\n".join(out)
