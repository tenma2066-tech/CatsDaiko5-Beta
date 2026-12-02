"""操作の台帳：管理者の操作を1か所に登録して、Discord のボタンからも VPS の管理画面からも同じ中身を呼ぶ。

- 操作ごとに「名前・表示名・分類・種類・引数・実行する関数」を持つ。関数は (bot, 引数) を受け取り、結果の文を返す。
  画面（Discord のボタン・モーダル／VPS のブラウザ）には触らない。画面の側は call() を呼んで、返った文を出すだけ。
- 種類：view（見るだけ）・change（設定を変える）・money（お金が出ていく）・console（遠隔操作）。
  money と console は、call() が遠隔操作の暗証番号＋iPhone の6桁（二段構え）を確かめてから実行する（呼ぶ側に任せない）。
- change・money・console は、だれが何をしたかを監査ログ（console.audit）に残す。
- catalog() は VPS の画面を組み立てるための一覧（名前・表示名・引数の形だけ。関数や秘密は入れない）。
- 計画は docs/PLAN_PANELS_VPS.md。操作は少しずつここへ移す（いまは見るだけの操作・受付停止・対応状況・無料クーポン）。
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

log = logging.getLogger("discord_free.opsreg")

KINDS = ("view", "change", "money", "console")
GROUPS = {"orders": "📋 注文・売上", "users": "👥 お客さん", "status": "📡 状態", "money": "💴 お金の設定",
          "paypay": "🟥 PayPay", "server": "🛡 サーバー", "console": "🖥 遠隔操作"}


@dataclass(frozen=True)
class Arg:
    name: str
    label: str
    kind: str = "text"            # text・int・choice
    choices: tuple = ()           # choice のとき：((値, 表示), …)
    required: bool = True
    lo: int | None = None         # int の下限・上限
    hi: int | None = None
    max_len: int = 200


@dataclass(frozen=True)
class Op:
    name: str
    label: str
    group: str
    kind: str
    run: object                   # async def run(bot, args) -> str
    args: tuple = ()
    refresh: frozenset = field(default_factory=frozenset)   # 実行後に作り直すパネル

    @property
    def needs_auth(self) -> bool:
        return self.kind in ("money", "console")


REG: dict[str, Op] = {}


def op(name: str, label: str, group: str, kind: str = "view", args: tuple = (), refresh=()):
    """操作を台帳に登録するデコレーター。"""
    assert kind in KINDS and group in GROUPS, (name, kind, group)

    def deco(fn):
        REG[name] = Op(name, label, group, kind, fn, tuple(args), frozenset(refresh))
        return fn
    return deco


def check_args(o: Op, raw: dict | None) -> tuple[dict, str]:
    """引数の形を確かめて整える。戻り値は (整えた引数, まちがいの文)。"""
    raw = dict(raw or {})
    out: dict = {}
    for a in o.args:
        v = raw.get(a.name)
        v = "" if v is None else str(v).strip()
        if not v:
            if a.required:
                return {}, f"「{a.label}」を入れてください。"
            out[a.name] = None
            continue
        if a.kind == "int":
            v2 = v.replace(",", "")
            if not v2.lstrip("-").isdigit():
                return {}, f"「{a.label}」は数字で入れてください。"
            n = int(v2)
            if (a.lo is not None and n < a.lo) or (a.hi is not None and n > a.hi):
                return {}, f"「{a.label}」は {a.lo}〜{a.hi} で入れてください。"
            out[a.name] = n
        elif a.kind == "choice":
            ok = {str(c[0]) for c in a.choices}
            if v not in ok:
                return {}, f"「{a.label}」の選び方がまちがっています。"
            out[a.name] = v
        else:
            if len(v) > a.max_len:
                return {}, f"「{a.label}」は {a.max_len}文字までです。"
            out[a.name] = v
    return out, ""


async def call(bot, name: str, raw_args: dict | None = None, *, who: str | int = "", via: str = "discord",
               pin: str = "", code: str = "") -> dict:
    """台帳の操作を実行する。戻り値は {ok, title, text}。お金・遠隔操作は、ここで二段構えを確かめる。"""
    o = REG.get(name)
    if o is None:
        return {"ok": False, "title": "操作", "text": "その操作はありません。"}
    args, err = check_args(o, raw_args)
    if err:
        return {"ok": False, "title": o.label, "text": err}
    from discord_free import console
    if o.needs_auth:
        if not console.pin_set(bot.settings) or not console.totp_on(bot.settings):
            return {"ok": False, "title": o.label, "text": "この操作には二段構え（暗証番号＋iPhone の6桁）の設定が要ります。"}
        ok, why = console.check_auth(bot.settings, pin, code)
        if not ok:
            return {"ok": False, "title": o.label, "text": why}
    try:
        text = await o.run(bot, args)
    except Exception as exc:  # noqa: BLE001  画面には理由だけ返す（落とさない）
        log.exception("op %s failed", name)
        text, ok = f"うまくいきませんでした：{str(exc)[:200]}", False
    else:
        ok = True
    if o.kind != "view":
        shown = {k: v for k, v in args.items() if v is not None}
        console.audit(who or 0, f"操作[{via}] {o.label} {shown if shown else ''} → {'成功' if ok else '失敗'}"[:300])
    if ok and o.refresh:
        try:
            await bot.refresh_panels(set(o.refresh))
        except Exception:  # noqa: BLE001  パネルの作り直しの失敗で、操作の結果まで失敗にしない
            log.exception("refresh after %s", name)
    return {"ok": ok, "title": o.label, "text": str(text or "")}


def catalog() -> list[dict]:
    """VPS の画面用：操作の一覧（形だけ）。"""
    out = []
    for o in REG.values():
        out.append({"name": o.name, "label": o.label, "group": o.group, "group_label": GROUPS[o.group], "kind": o.kind,
                    "auth": o.needs_auth,
                    "args": [{"name": a.name, "label": a.label, "kind": a.kind, "required": a.required,
                              "choices": [list(c) for c in a.choices], "lo": a.lo, "hi": a.hi} for a in o.args]})
    return out


# ================================================================ 登録（見るだけ）
def _admin():
    from discord_free import admin
    return admin


@op("jobs", "📋 実行中の一覧", "orders")
async def _jobs(bot, a):
    return await asyncio.to_thread(_admin().jobs_text, bot.free.A)


@op("recent", "🧾 最近の注文", "orders")
async def _recent(bot, a):
    return await asyncio.to_thread(_admin().recent_text, bot.free.A)


@op("sales", "💰 売上", "orders")
async def _sales(bot, a):
    return await asyncio.to_thread(_admin().sales_text, bot.free.A.paypay_gateway)


@op("report", "📈 きょうの日報", "orders")
async def _report(bot, a):
    return await asyncio.to_thread(bot.report_now)


@op("state", "🩺 Kyash・AI・Bot の状態", "status")
async def _state(bot, a):
    from discord_free import maclink
    return await asyncio.to_thread(_admin().state_text, bot) + "\n" + maclink.status_text()


# ================================================================ 登録（設定を変える）
def _games():
    from discord_free import core
    return tuple((g, core.GAME_LABELS[g]) for g in core.GAMES)


def _panels_after_pause():
    from discord_free import core
    return set(core.GAMES) | {"admin_orders", "admin_info"}


@op("pause_set", "⏸ 受付の停止・再開", "orders", "change",
    args=(Arg("game", "ゲーム", "choice", choices=_games()),
          Arg("state", "どうする", "choice", choices=(("stop", "⏸ 止める"), ("open", "▶️ 再開する")))),
    refresh=_panels_after_pause())
async def _pause_set(bot, a):
    import admin_ops
    from discord_free import core
    g = a["game"]
    shops = [x for x in core.GAMES if admin_ops.paused_shop(x)]
    if a["state"] == "stop" and g not in shops:
        shops.append(g)
    elif a["state"] == "open":
        shops = [x for x in shops if x != g]
    menus = admin_ops.paused_menus()
    admin_ops.set_paused(shops, menus, admin_ops.paused_message(), known_menus=menus)
    return _admin().pause_text()


@op("support_status", "📡 対応状況", "status", "change",
    args=(Arg("key", "対応状況", "choice", choices=(("open", "🟢 対応可能"), ("slow", "🟡 遅れます"), ("closed", "🔴 対応不可"))),))
async def _support_status(bot, a):
    from discord_free import support
    n = await bot.set_support_status(a["key"])
    return f"対応状況を {support.status_line(a['key'])} にしました（{n}件の表示を更新）。"


@op("coupon_free", "🎁 無料クーポンを発行", "users", "change",
    args=(Arg("days", "有効な日数", "int", lo=1, hi=365), Arg("note", "メモ（だれに渡すか等）", required=False, max_len=60)))
async def _coupon_free(bot, a):
    G = bot.free.A.paypay_gateway
    code = await asyncio.to_thread(G.coupon_issue_free, int(a["days"]), str(a.get("note") or ""))
    return (f"🎁 1回無料クーポン：`{code}`（{a['days']}日間・1回だけ・金額に関係なく0円）\n"
            "お客さんに伝えてください。支払い画面の「🎟 クーポンを使う」で使えます。")
