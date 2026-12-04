"""🎰 TNくじ：1回200円。賞品は、お店の中でだけ使えるチケット・割引クーポン（現金・PayPay残高は出さない＝賭博にしない）。

- 1つの賞品の価値は、景品表示法の上限（取引価額5,000円未満なら20倍＝200円×20＝4,000円）以下にする。
- 確率はパネルに出さない（オーナーの指示）。ここで決める。くじは注文ごとに1回だけ引く（引いた結果は注文に残す。
  クーポンの発行に失敗してやり直しても、引き直さない）。
- 乱数は secrets（予測できない）。
"""
from __future__ import annotations

import secrets

from discord_free.core import COUPON_HOWTO

PRICE = 200
DAY_MAX = 10        # 1人1日（日本時間）に引ける回数（使いすぎを防ぐ）
SCALE = 1_000_000   # 確率の分母（100万分のいくつ）
COUPON_DAYS = 30

# (等, 賞品名, 賞品の種類, 値（日数・個数）, 100万分のいくつ)。最後は「はずれなし」の確定枠（残り全部）。
PRIZES = (
    (1, "期間チケット 14日間（3,180円相当）", "period", 14, 100),       # 0.01%
    (2, "期間チケット 7日間（1,960円相当）", "period", 7, 500),         # 0.05%
    (3, "1回チケット（1,000円相当）", "free", 1, 2_000),                # 0.2%
    (4, "期間チケット 1日（500円相当）", "period", 1, 10_000),          # 1%
    (5, "10%割引クーポン", "kuji10", 0, 30_000),                        # 3%
    (6, "5%割引クーポン", "kuji5", 0, None),                            # 残り（約95.7%）
)
RANK_ICON = {1: "🥇", 2: "🥈", 3: "🥉", 4: "🏅", 5: "🎖", 6: "🎟"}   # 1等＝金メダル…と、等の順に合わせる


def draw(roll: int | None = None) -> int:
    """くじを引いて、等（1〜6）を返す。roll はテスト用（0〜SCALE-1）。"""
    roll = secrets.randbelow(SCALE) if roll is None else int(roll)
    edge = 0
    for rank, _name, _kind, _val, per in PRIZES:
        if per is None:
            return rank
        edge += per
        if roll < edge:
            return rank
    return PRIZES[-1][0]


def prize(rank: int) -> tuple:
    return next(p for p in PRIZES if p[0] == rank)


def panel_text() -> str:
    rows = "\n".join(f"{RANK_ICON[r]} **{r}等**：{name}" for r, name, *_ in PRIZES)
    return ("## 🎰 TNくじ\n"
            f"1回 **{PRICE}円**（1日{DAY_MAX}回まで）。はずれなし！必ずどれかが当たります。\n"
            f"{rows}\n"
            "-# 賞品は、このお店の代行で使えるチケット・割引クーポンです（現金・残高への交換や、人に譲ることはできません）。\n"
            f"-# クーポンの有効期限は{COUPON_DAYS}日（期間チケットは、当たった日から数えます）。各ゲームの支払い画面の「🎟 クーポンを使う」で選べます。")


def _until(res: dict) -> str:
    import datetime
    from zoneinfo import ZoneInfo
    exp = int(res.get("expires") or 0)
    return datetime.datetime.fromtimestamp(exp, ZoneInfo("Asia/Tokyo")).strftime("%Y-%m-%d") + " まで" if exp else ""


def result_line(res: dict) -> str:
    rank = int(res.get("rank") or 6)
    head = {1: "🎉🎉🎉 **大当たり！！**", 2: "🎉🎉 **大当たり！**", 3: "🎉 **当たり！**", 4: "🎊 **当たり！**"}.get(rank, "🎰 **結果**")
    return (f"{head}\n{RANK_ICON.get(rank, '🎟')} **{rank}等**：{res.get('prize', '')}\n"
            f"コード：`{res.get('coupon', '')}`（{_until(res)}）\n"
            + COUPON_HOWTO)
