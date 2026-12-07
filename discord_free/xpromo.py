"""🐦 X とお店をつなぐ（2026-12-07）：X限定クーポン・X限定の招待リンク・お店の出来事を X にも投稿。

- **X限定クーポン**：X に載せる共通のコード（XC-…・5%引き）。お店の割引クーポンは「1枚1回」の仕組み（支払いの安全がこれで守られている）なので、
  お客さんが Discord の「🎟 クーポンを使う」に共通コードを入れたら、その人専用の 5%引きクーポン（種類 x5・XU-…）に引き換える（1人1回）。
  引き換えた人と使った数を数える。設定 `x_coupon`：{code, pct, until, on, claims:{uid: 個別コード}}。
- **X限定の招待リンク**：X からの入り口になる Discord の招待（期限なし）。使われた回数を数える。URL はその場で作る（コードに書かない）。
  設定 `x_invite`：{code, url, channel, at}。
- **お店の出来事を X に**：お知らせ・入荷（リセマラ垢・自販機）・実績（感想。Discord と同じ内容）・受付の停止/再開。
  xbot の予約に「今すぐ」の投稿として入れる（source=shop:種類）。どれを出すかは xbot の設定 `auto_shop`。
"""
from __future__ import annotations

import secrets
import time

import paypay_gateway as G

PCT = 5
KIND = "x5"
DEFAULT_DAYS = 30
SHOP_KINDS = {"news": "📢 お知らせ", "stock": "🎁 入荷", "review": "⭐ 実績（感想）", "pause": "⏸ 受付の停止・再開",
              "coupon": "🎟 X限定クーポンの告知"}


# ---------------------------------------------------------------- X限定クーポン
def new_code() -> str:
    alpha = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 見まちがえやすい文字（0/O・1/I）は使わない
    return "XC-" + "".join(secrets.choice(alpha) for _ in range(6))


def coupon(settings) -> dict:
    return dict(settings.get("x_coupon") or {})


def coupon_active(c: dict, now: float | None = None) -> bool:
    return bool(c.get("on") and c.get("code") and float(c.get("until") or 0) > (now or time.time()))


def coupon_create(settings, days: int = DEFAULT_DAYS) -> dict:
    """新しい共通コードを作る（前のコードは使えなくなる。前のコードで引き換えた個別クーポンは使えるまま）。"""
    if not 1 <= int(days) <= 365:
        raise ValueError("期限は 1〜365 日で入れてください。")
    old = coupon(settings)
    c = {"code": new_code(), "pct": PCT, "until": time.time() + int(days) * 86400, "on": True, "claims": {},
         "at": time.time(), "past": (old.get("past") or [])[-5:] + ([{"code": old["code"], "claims": len(old.get("claims") or {})}]
                                                                     if old.get("code") else [])}
    settings.set("x_coupon", c)
    return c


def coupon_stop(settings) -> dict:
    c = coupon(settings)
    c["on"] = False
    settings.set("x_coupon", c)
    return c


def is_shared(settings, code: str) -> bool:
    c = coupon(settings)
    return bool(c.get("code")) and str(code or "").strip().upper().replace(" ", "") == c["code"]


def claim(settings, uid: int) -> tuple[str, str]:
    """共通コードを入れた人に、その人専用の 5%引きクーポンを出す（1人1回。もう引き換えていれば、同じ個別コードを返す）。
    戻り値 (個別コード, エラーの文)。"""
    c = coupon(settings)
    mine = (c.get("claims") or {}).get(str(uid))
    if mine:
        ok, _why = G.coupon_check(mine)
        if ok:
            return mine, ""
        return "", "X限定クーポンは1人1回までです（もう使っています）。"
    if not coupon_active(c):
        return "", "このX限定クーポンは、もう使えません（期限切れ・受付終了）。"
    days = max(1, int((float(c["until"]) - time.time()) // 86400) + 1)
    code, _exp = G.coupon_issue_kind(KIND, days, f"xcoupon:{c['code']}", note=f"X限定（{c['code']}）")
    c.setdefault("claims", {})[str(uid)] = code
    settings.set("x_coupon", c)
    return code, ""


def coupon_stats(settings) -> dict:
    c = coupon(settings)
    codes = list((c.get("claims") or {}).values())
    used = sum(1 for x in G.coupon_info(codes) if x["state"] == "used") if codes else 0
    return {"code": c.get("code"), "on": coupon_active(c), "until": c.get("until"), "claims": len(codes), "used": used}


def coupon_post_text(c: dict, invite_url: str = "") -> str:
    import datetime
    until = datetime.datetime.fromtimestamp(float(c["until"]), datetime.timezone(datetime.timedelta(hours=9))).strftime("%-m/%-d")
    return (f"🎟 X限定クーポン配布中！\n\nコード：{c['code']}\nご注文が{c.get('pct', PCT)}%引き（1人1回・{until}まで）\n\n"
            "使い方：Discord のお店で注文 → 支払い画面の「🎟 クーポンを使う」→ コードを入力"
            + (f"\n\n▶ お店（Discord）はこちら\n{invite_url}" if invite_url else ""))


# ---------------------------------------------------------------- お店の出来事 → X の投稿文
def _tail(invite_url: str) -> str:
    return f"\n\n▶ ご注文・詳しくは Discord で\n{invite_url}" if invite_url else ""


def news_text(title: str, body: str, invite_url: str = "") -> str:
    return f"📢 {title}\n\n{body}".strip() + _tail(invite_url)


def stock_text(what: str, price: int, invite_url: str = "") -> str:
    return f"🎁 入荷しました！\n\n{what}　{int(price):,}円\n数に限りがあります。お早めに！" + _tail(invite_url)


def review_text(stars: str, n: int, text: str, name: str, item: str, when: str, invite_url: str = "") -> str:
    """Discord の実績の投稿と同じ内容（星・感想・ご依頼者・内容・日時）。"""
    return (f"{stars}（{n}/5）\n\n「{text}」\n\n👤 {name}\n🛒 {item}\n🕒 {when}\n#TNSHOP実績" + _tail(invite_url))


def pause_text(paused: list[str], message: str = "", invite_url: str = "") -> str:
    if paused:
        return f"⏸ ただいま {'・'.join(paused)} の受付を一時停止しています。" + (f"\n{message}" if message else "") + \
            "\n再開したら、またお知らせします。"
    return "▶️ 受付を再開しました！ご注文お待ちしています。" + _tail(invite_url)
