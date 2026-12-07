"""👤 マイページ と 🎟 持っているクーポン（お客さん本人にだけ見せる）。

- マイページ：どのパネルからでも開ける1画面。注文と進み具合・持っているクーポン・AI の残り・招待の状況・チケットをまとめる。
  （前は「🔄 自分の状況」「🧾 購入履歴」「📊 残り回数」「📊 招待の状況」に分かれていた。それぞれのボタンは残してある）
- 持っているクーポン：支払い画面の「🎟 クーポンを使う」で、コードを打たずに選べるようにするための一覧。
  だれのクーポンかは、次の3つから集める（コード自体は「持っている人が使える」ものなので、手で入れることも今までどおりできる）。
    1. その人の注文（お店の注文の一覧。完了から数日で消える）に付いたコード：買ったチケット・支援のお礼・くじの賞品・完了時の10%引き
    2. 台帳の履歴（history）からたどったコード（注文が消えたあとも見つけられるように）。履歴の利用者の記号は短い（8桁）ので、
       ほかの利用者と記号が重なっているときは使わない（他人のクーポンを見せないため）
    3. 招待キャンペーンで受け取ったコード
  一度見つけたコードは discord_free_wallet.json（権限600）に覚えておく。使えるか・期限は、毎回クーポンの台帳で確かめる。
"""
from __future__ import annotations

import json
import os
import threading
import time

KIND_JA = {"period": "期間チケット（何度でも0円）", "free": "1回無料", "pct30": "30%引き", "pct10": "10%引き（200円以上の注文）",
           "kuji10": "10%引き", "inv10": "10%引き（招待）", "kuji5": "5%引き", "x5": "5%引き（X限定）"}
KIND_ORDER = ("period", "free", "pct30", "kuji10", "inv10", "pct10", "kuji5", "x5")   # 得なものから並べる
UNLIMITED = 3650 * 86400
PER_USER_MAX = 300


class Wallet:
    """利用者（Discord ID）→ 見つけたクーポンコード。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.Lock()
        self._d: dict[str, list] = {}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._d = {str(k): [str(c) for c in v] for k, v in raw.items() if isinstance(v, list)}
            except (OSError, ValueError):
                pass

    def get(self, uid: int) -> list[str]:
        with self._lock:
            return list(self._d.get(str(uid)) or [])

    def add(self, uid: int, codes) -> None:
        with self._lock:
            cur = self._d.get(str(uid)) or []
            new = [c for c in dict.fromkeys(str(c) for c in codes if c) if c not in cur]
            if not new:
                return
            self._d[str(uid)] = (cur + new)[-PER_USER_MAX:]
            if not self.path:
                return
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._d, f)
            os.replace(tmp, self.path)


def _history_user(free, uid: int) -> str | None:
    """台帳の履歴での、この人の記号。ほかの利用者と重なっているときは None（使わない）。"""
    A = free.A
    owner = free.shop.owner_of(uid)
    mine = A._uid(owner)
    with free.users._lock:
        owners = list(free.users._data)
    if any(o != owner and A._uid(o) == mine for o in owners):
        return None
    return mine


def collect_codes(bot, uid: int) -> list[str]:
    """この人のクーポンコードを集めて、覚える（止まる処理。別スレッドで呼ぶ）。"""
    free = bot.free
    codes: list[str] = list(bot.wallet.get(uid))
    for o in free.recent_orders(uid, 300):
        res = o.get("result") if isinstance(o.get("result"), dict) else {}
        codes += [o.get("coupon_issued"), res.get("coupon")]
    try:
        hist = _history_user(free, uid)
        if hist:
            codes += free.A.paypay_gateway.coupons_of_history_user(hist)
    except Exception:  # noqa: BLE001  履歴から読めなくても、ほかの分は出す
        pass
    me = bot.invites.link_of(uid)
    if me:
        codes.append((me.get("coupons") or {}).get("new"))
    codes += [(v.get("coupons") or {}).get("by") for _k, v in bot.invites.of_inviter(uid)]
    codes = [c for c in dict.fromkeys(str(c) for c in codes if c)]
    bot.wallet.add(uid, codes)
    return codes


def coupons(bot, uid: int, now: float | None = None) -> list[dict]:
    """使えるクーポン（未使用・期限内）。得なもの・期限の近いものから。"""
    now = time.time() if now is None else now
    again, held = _reusable(bot.free, uid)
    rows = bot.free.A.paypay_gateway.coupon_info(list(dict.fromkeys(collect_codes(bot, uid) + sorted(again))))
    ok = [dict(r, again=r["code"] in again) for r in rows
          if (r["expires"] > now and (r["state"] == "active" or (r["state"] == "reserved" and r.get("used_order") in held)))
          or r["code"] in again]
    rank = {k: i for i, k in enumerate(KIND_ORDER)}
    return sorted(ok, key=lambda r: (not r["again"], rank.get(r["kind"], 99), r["expires"]))


def _reusable(free, uid: int) -> tuple[set, set]:
    """(もう一度入れられる無料クーポンのコード, 自分の未払いの注文の番号)。
    ・前者：使用済みだが、それを使った注文が実行できずに残っている（お店の本体が、同じコードの入れ直しをその注文に充てる）。
    ・後者：クーポンを選んだあと払わずにやめた注文。その注文が押さえているクーポンは、次の注文で使うとお店の本体が移してくれるので、
      「使用中」でも一覧に出す（出さないと、やめただけでクーポンが消えたように見える）。"""
    A = free.A
    owner = free.shop.owner_of(uid)
    with A._orders_lock:
        mine = [(k, o) for k, o in A._orders.items() if o.get("owner") == owner]
    again = {str(o["coupon"]) for _k, o in mine
             if o.get("state") == "paid" and o.get("retry") and o.get("coupon")
             and o.get("coupon_used") and o.get("free_coupon") and o.get("coupon_kind") != "period"}
    held = {k for k, o in mine if o.get("state") == "unpaid" and o.get("coupon") and not o.get("coupon_used")}
    return again, held


def until(c: dict, now: float | None = None) -> str:
    now = time.time() if now is None else now
    if c.get("again"):
        return "前回実行できなかった分（もう一度使えます）"
    if c["expires"] - now > UNLIMITED:
        return "無制限"
    return time.strftime("%m/%d まで", time.localtime(c["expires"]))


def coupon_label(c: dict) -> str:
    return f"{KIND_JA.get(c['kind'], 'クーポン')}｜{until(c)}"


def coupons_text(rows: list[dict], limit: int = 10) -> str:
    if not rows:
        return "なし"
    out = [f"・`{c['code']}` {coupon_label(c)}" for c in rows[:limit]]
    if len(rows) > limit:
        out.append(f"・…ほか {len(rows) - limit}枚")
    return "\n".join(out)


def page_text(bot, uid: int, state_ja: dict, guild=None, now: float | None = None) -> tuple[str, list[dict]]:
    """マイページの文と、選べる注文の一覧（止まる処理。別スレッドで呼ぶ）。"""
    from discord_free import aichat, invite
    now = time.time() if now is None else now
    out = ["## 👤 マイページ\n-# あなたにしか見えません。"]
    orders = [r for r in bot.free.recent_orders(uid, 15) if r["state"] in state_ja]
    stuck = [r for r in orders if r["state"] == "paid"]
    out.append(f"**🧾 注文**（最近の{len(orders)}件）" if orders else "**🧾 注文**：最近の注文はありません。")
    for r in orders[:5]:
        when = time.strftime("%m/%d %H:%M", time.localtime(r["created"]))
        pay = "無料" if not r["amount"] else f"{r['amount']:,}円"
        out.append(f"・`{when}` {state_ja[r['state']]}｜{pay}｜{str(r['summary'] or '').replace(chr(10), ' ')[:36]}")
    if stuck:
        out.append(f"⚠️ **まだ実行できていない注文が {len(stuck)}件あります**（払い直しは不要です）。下の一覧から選ぶと、やり直し・内容の直し・ご相談ができます。")
    try:
        cs = coupons(bot, uid, now)
        out.append(f"**🎟 持っているクーポン**（使えるもの {len(cs)}枚）\n" + coupons_text(cs)
                   + ("\n-# 支払い画面の「🎟 クーポンを使う」で、ここから選べます（1回の注文に1枚）。" if cs else ""))
    except Exception:  # noqa: BLE001
        out.append("**🎟 持っているクーポン**：いまは確認できません。少し待ってからお試しください。")
    try:
        bot.ai_sync(uid)
    except Exception:  # noqa: BLE001
        pass
    turns, files = bot.ai_store.left(uid)
    if turns or files:
        turns = {k: v for k, v in turns.items() if k in aichat.PLANS}   # いまは無い種類が残っていても、落ちない
        out.append("**🤖 AIに相談の残り**：" + "・".join(f"{aichat.plan_label(k)} {v}回" for k, v in turns.items())
                   + (("・" if turns else "") + f"ファイル {files}個" if files else ""))
    me, mine = bot.invites.link_of(uid), bot.invites.of_inviter(uid)
    if bot.invites.on or me or mine:
        done = sum(1 for _k, v in mine if v.get("state") == "done")
        line = f"**🤝 招待**：あなたの招待で入った人 {len(mine)}人" + (f"（クーポン済み {done}人）" if mine else "")
        if me:
            line += f"／あなたを招待した人 <@{me['inviter']}>（{invite.STATE_JA.get(me['state'], me['state'])}）"
        out.append(line)
    cid = bot.tickets.open_for(uid)
    if cid and (guild is None or guild.get_channel(cid) is not None):
        out.append(f"**🎫 チケット**：開いています → <#{cid}>")
    return "\n".join(out)[:1950], orders
