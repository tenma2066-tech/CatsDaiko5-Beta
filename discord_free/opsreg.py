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
import re
from dataclasses import dataclass, field

log = logging.getLogger("discord_free.opsreg")

KINDS = ("view", "change", "money", "console")
SECRET_ARGS = {"password", "trans_cd", "passcode", "phone", "link",    # 秘密の引数（画面の履歴でも伏せる）
               "request_token", "email", "url", "code", "otp", "token", "api_key"}   # 2026-12-06 追加（VPS の admin_link と揃える）
PASSWORD_ARGS = {"password", "passcode", "trans_cd"}   # VPS の入力欄を伏せ字（type=password）にする引数
# 監査ログに中身を残してよい引数（明示的に許可したものだけ。2026-12-03 セキュリティ修正3）。
# ここに無いもの（決済のURL・PayPay ID・コマンドの本文・メモ・パスワード・引き継ぎ情報など）は、名前も中身も残さない。
AUDIT_ARGS = frozenset({"game", "state", "key", "mode", "on", "action", "order", "ref", "user", "yen", "days", "pct", "hours",
                        "once", "day", "nyanko", "tsum", "puni", "agree", "inviter", "iss"})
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
    vps_auth: bool = False        # VPS から呼ぶときだけ二段構えを求める（PayPay のログインなど）

    @property
    def needs_auth(self) -> bool:
        return self.kind in ("money", "console")

    def auth_for(self, via: str) -> bool:
        return self.needs_auth or (self.vps_auth and via == "vps")


REG: dict[str, Op] = {}


class Fail(Exception):
    """操作が成り立たなかった（落ちたのではない）。text は画面に出す文、data は画面の続き（再試行のボタンなど）に使う値。"""

    def __init__(self, text: str, data: dict | None = None):
        super().__init__(text)
        self.text = text
        self.data = data or {}


# ---- 二段構えの「通行券」：Discord は入力フォームで暗証番号＋6桁を確かめ、その場で1回だけ使える券を出す。
# 「本当に？」のボタンで、その券を使って実行する（6桁は使い回せないので、ボタンの時点では確かめ直せないため）。
# 券は その人・その操作だけ・5分・1回きり。VPS は券を使わず、毎回 暗証番号＋6桁 を送ってくる。
import secrets as _secrets  # noqa: E402
import time as _time  # noqa: E402

TICKET_TTL = 300
_TICKETS: dict[str, tuple] = {}


def grant(uid: int, name: str, now: float | None = None) -> str:
    now = _time.time() if now is None else now
    for t, (_u, _n, exp) in list(_TICKETS.items()):
        if exp < now:
            _TICKETS.pop(t, None)
    t = _secrets.token_urlsafe(16)
    _TICKETS[t] = (int(uid), name, now + TICKET_TTL)
    return t


def _take(ticket: str, uid, name: str, now: float | None = None) -> bool:
    now = _time.time() if now is None else now
    rec = _TICKETS.pop(str(ticket or ""), None)
    return bool(rec) and rec[0] == int(uid or 0) and rec[1] == name and rec[2] >= now


def op(name: str, label: str, group: str, kind: str = "view", args: tuple = (), refresh=(), vps_auth: bool = False):
    """操作を台帳に登録するデコレーター。"""
    assert kind in KINDS and group in GROUPS, (name, kind, group)

    def deco(fn):
        REG[name] = Op(name, label, group, kind, fn, tuple(args), frozenset(refresh), vps_auth)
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
            if not re.fullmatch(r"-?[0-9]{1,15}", v2):   # 半角の数字だけ（"--5"・"²" などは int() で落ちるので通さない）
                return {}, f"「{a.label}」は数字で入れてください。"
            n = int(v2)
            if (a.lo is not None and n < a.lo) or (a.hi is not None and n > a.hi):
                lo, hi = ("" if a.lo is None else f"{a.lo:,}"), ("" if a.hi is None else f"{a.hi:,}")
                return {}, f"「{a.label}」は {lo}〜{hi} で入れてください。"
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


def _fail(title: str, text: str) -> dict:
    return {"ok": False, "title": title, "text": text, "kind": "", "refresh": set(), "data": {}}


async def call(bot, name: str, raw_args: dict | None = None, *, who: str | int = "", via: str = "discord",
               pin: str = "", code: str = "", ticket: str = "", refresh_later: bool = False, account: str = "",
               attachment=None) -> dict:
    """台帳の操作を実行する。戻り値は {ok, title, text, kind, refresh}。お金・遠隔操作は、ここで二段構えを確かめる。
    refresh_later=True なら、パネルの作り直しはせず refresh に入れて返す（Discord は先に返事をしてから作り直す＝3秒の制限に収める）。"""
    o = REG.get(name)
    if o is None:
        return _fail("操作", "その操作はありません。")
    owners = getattr(getattr(bot, "cfg", None), "owners", None)
    if via == "discord" and owners is not None and str(who).isdigit() and int(who) > 0 and int(who) not in owners:
        return _fail(o.label, "この操作は管理者だけができます。")   # 入口のボタン側でも確かめているが、ここでも（二重の守り）
    args, err = check_args(o, raw_args)
    if err:
        return _fail(o.label, err)
    from discord_free import console
    if o.auth_for(via):
        if not console.pin_set(bot.settings) or not console.totp_on(bot.settings):
            return _fail(o.label, "この操作には二段構え（暗証番号＋iPhone の6桁）の設定が要ります。")
        if ticket and via == "discord" and _take(ticket, who, name):
            pass   # 入力フォームで確かめ済み（その人・その操作・5分以内・1回きり）
        elif ticket and not pin:   # 確認の時間切れ・使い終わった確認：暗証番号のまちがいには数えない
            return _fail(o.label, "確認の時間が切れました。お手数ですが、もう一度はじめからお試しください。")
        else:
            ok, why = console.check_auth(bot.settings, pin, code, scope="vps" if via == "vps" else "")
            if not ok:
                console.audit(who or 0, f"操作[{via}] {o.name} → 二段構えを通りませんでした")   # 失敗も記録（総当たりに気づけるように）
                return _fail(o.label, why)
    who_label = f"<@{who}>" if str(who).isdigit() and int(who) > 0 else (str(who) or "管理者")
    run_args = {**args, "_who": who_label + ("（VPS から）" if via == "vps" else ""), "_uid": int(who) if str(who).isdigit() else 0}
    if name == "psp_done" and via == "discord":
        run_args["_attachment"] = attachment   # Discord のフォームからだけ受け取る。VPS の引数や監査ログには入れない。
    data: dict = {}
    # 口座の指定があるときは、この操作のあいだだけ、その口座に切りかえる。
    import paypay_gateway as _G
    acct = _G._norm_account(account)
    if acct and o.group == "paypay" and acct not in _G.connected_accounts():
        return _fail(o.label, "その PayPay アカウントは接続されていません。")
    run_args["_account"] = acct
    try:
        with _G.use_account(acct):
            text = await o.run(bot, run_args)
        if isinstance(text, tuple):
            text, data = text
    except Fail as exc:
        text, ok, data = exc.text, False, exc.data
    except ValueError as exc:   # 入れた値のまちがい（お店の本体の検査を含む）→ その文をそのまま返す
        text, ok = str(exc)[:300], False
    except Exception as exc:  # noqa: BLE001  画面には種類だけ返す（例外の文に URL・応答が混ざることがあるので、中身は出さない・残さない）
        log.error("op %s failed (%s)", name, type(exc).__name__)
        text, ok = f"うまくいきませんでした（{type(exc).__name__}）。少し待ってから、もう一度お試しください。", False
    else:
        ok = True
    if o.kind != "view":
        shown = {k: v for k, v in args.items() if v is not None and k in AUDIT_ARGS}
        console.audit(who or 0, f"操作[{via}] {o.name} {shown if shown else ''} → {'成功' if ok else '失敗'}"[:300])
    refresh = set(o.refresh) if ok else set()
    if refresh and not refresh_later:
        try:
            await bot.refresh_panels(refresh)
        except Exception:  # noqa: BLE001  パネルの作り直しの失敗で、操作の結果まで失敗にしない
            log.exception("refresh after %s", name)
        refresh = set()
    return {"ok": ok, "title": o.label, "text": str(text or ""), "kind": o.kind, "refresh": refresh, "data": data}


# VPS の管理画面から呼ぶときは二段構え（暗証番号＋6桁）を求める操作。Discord からは今までどおり（管理者のボタンだけ）。
# VPS は公開サーバーなので、乗っ取られても「入金済みにする・無料クーポン・料金・全員への通知・管理パネルの閲覧許可」などを
# 署名だけで動かせないようにする。起動時の操作（boot_ops）でも実行しない。
VPS_AUTH_OPS = frozenset({
    "order_action", "coupon_free", "invite_link", "free_reset", "block_set",
    "price_set", "sale_set", "min_order_set", "kyash_off_set", "free_rule_set", "paypay_min_set", "promo_price",
    "news_add", "private_viewers_set", "vps_admin_set", "force_restart",
    "pp_receive", "pp_link_cancel", "pp_link_accept", "pp_scan_cfg", "pp_try_link",
    "pp_login_sms", "pp_login_cancel", "pp_weblogin_cancel", "ky_login_verify", "ky_logout",
    "psp_done", "psp_addstock", "psp_run", "psp_bulk",
    "psp2_run",   # 新エンジンの手動再実行（お客さんの垢で代行を始めるため、旧 psp_run と同じ扱い）
    "phanpara_run",   # ファンパレの手動再実行（お客さんの垢で代行を始めるため、同じ扱い）
    "phanpara_stock_resume", "phanpara_stock_check",   # 石垢生産の再開・補充開始（新規垢作成を始めるため psp_bulk と同じ扱い）
})


def _harden() -> None:
    import dataclasses
    for name in VPS_AUTH_OPS:
        o = REG.get(name)
        if o is not None and not o.vps_auth:
            REG[name] = dataclasses.replace(o, vps_auth=True)


def catalog() -> list[dict]:
    """VPS の画面用：操作の一覧（形だけ）。"""
    out = []
    for o in REG.values():
        out.append({"name": o.name, "label": o.label, "group": o.group, "group_label": GROUPS[o.group], "kind": o.kind,
                    "auth": o.auth_for("vps"),
                    "args": [{"name": a.name, "label": a.label, "kind": a.kind, "required": a.required,
                              "choices": [list(c) for c in a.choices], "lo": a.lo, "hi": a.hi,
                              "secret": a.name in PASSWORD_ARGS} for a in o.args]})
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
    before = [x for x in core.GAMES if admin_ops.paused_shop(x)]
    admin_ops.set_paused(shops, menus, admin_ops.paused_message(), known_menus=menus)
    if set(before) != set(shops) and hasattr(bot, "x_shop_post"):   # X でも知らせる（止めた・再開した）
        from discord_free import xpromo
        await bot.x_shop_post("pause", xpromo.pause_text([core.GAME_LABELS[x] for x in shops], admin_ops.paused_message(),
                                                         bot.x_invite_url()))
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


# ---- 🤝 招待キャンペーン（discord_free/invite.py）
@op("invite_set", "🤝 招待キャンペーンの開始／お休み", "users", "change",
    args=(Arg("state", "どうする", "choice", choices=(("on", "🟢 開始"), ("off", "⚪ お休み"))),))
async def _invite_set(bot, a):
    from discord_free import invite
    first = not bot.invites.started
    bot.invites.set_on(a["state"] == "on")
    await bot.refresh_panels({"invite"})
    if a["state"] != "on":
        return "⚪ 招待キャンペーンをお休みにしました（作った招待リンクは使えますが、紐づけ・クーポンは止まります）。"
    return ("🟢 招待キャンペーンを始めました。" + ("（いまから後に入った人が対象です）" if first else "") +
            f"\n入った人が合計{invite.MIN_YEN}円以上買うと、2人に{invite.PCT}%引きクーポンを自動で渡します。")


@op("invite_list", "🤝 招待の一覧", "users")
async def _invite_list(bot, a):
    from discord_free import invite
    return invite.admin_text(bot.invites)


@op("invite_link", "🤝 招待を手動で紐づけ", "users", "change",
    args=(Arg("user", "入った人のユーザーID", max_len=25), Arg("inviter", "招待した人のユーザーID", max_len=25)))
async def _invite_link(bot, a):
    uid, inviter = _uid(a["user"]), _uid(a["inviter"])
    try:
        bot.invites.link_manual(uid, inviter)
    except ValueError as exc:
        return str(exc)
    await bot.invite_reward_tick()   # もう買っていれば、すぐ渡す
    return f"<@{uid}> を <@{inviter}> の招待として紐づけました。合計の購入額が条件を満たせば、クーポンを自動で渡します。"


# ================================================================ 注文
_ORDER_ACTIONS = (("paid", "✅ 入金済みにして開始"), ("recheck", "🔁 入金を確認し直す"), ("start", "▶️ 実行を開始"),
                  ("hold", "⏸ 保留に戻す"), ("dead", "🛑 停止（要確認にする）"))


@op("order_detail", "🛠 注文の詳細", "orders", args=(Arg("order", "注文番号", max_len=80),))
async def _order_detail(bot, a):
    return await asyncio.to_thread(_admin().order_detail, bot, a["order"])


@op("order_action", "🛠 注文を操作", "orders", "change",
    args=(Arg("order", "注文番号", max_len=80), Arg("action", "操作", "choice", choices=_ORDER_ACTIONS)),
    refresh=("admin_orders",))
async def _order_action(bot, a):
    if not bot.free.order(a["order"]):
        return "その注文番号は見つかりません。"
    return await asyncio.to_thread(_admin()._do_order, bot, a["action"], a["order"])


# ================================================================ お客さん
def _uid(raw) -> int:
    t = str(raw or "").strip().strip("<@!>")
    if not t.isdigit():
        raise ValueError("数字のユーザーIDを入れてください。")
    return int(t)


@op("today_free", "📊 今日の無料利用", "users")
async def _today_free(bot, a):
    from discord_free import core
    users = bot.free.store.users_today()
    body = "\n".join(f"・<@{u}>" for u in users[:40]) if users else "まだ誰も使っていません。"
    return f"今日（{core.today()}）：{len(users)}人\n{body}"


@op("lookup", "🔎 お客さんを調べる", "users", args=(Arg("user", "ユーザーID", max_len=25),))
async def _lookup(bot, a):
    return await asyncio.to_thread(_admin().lookup_text, bot, _uid(a["user"]))


@op("user_orders", "🧾 その人の注文", "users", args=(Arg("user", "ユーザーID", max_len=25),))
async def _user_orders(bot, a):
    uid = _uid(a["user"])
    rows = await asyncio.to_thread(bot.free.recent_orders, uid, 15)
    if not rows:
        return f"<@{uid}> の注文はありません。"
    ad = _admin()
    out = []
    for r in rows:
        when = ad.datetime.datetime.fromtimestamp(r["created"], ad.core.JST).strftime("%m/%d %H:%M")
        pay = "無料" if not r["amount"] else f"{r['amount']:,}円"
        out.append(f"・{when}｜{ad.ORDER_STATES.get(r['state'], r['state'])}｜{pay}｜{(r['summary'] or '')[:40]}\n　注文番号 `{r['order']}`")
    return f"<@{uid}> の注文（新しい順に{len(rows)}件）\n" + "\n".join(out)


@op("free_reset", "♻️ 無料をリセット", "users", "change", args=(Arg("user", "ユーザーID", max_len=25),), refresh=("admin_users",))
async def _free_reset(bot, a):
    uid = _uid(a["user"])
    bot.free.store.give_back(uid)
    return f"<@{uid}> の今日の無料をリセットしました。"


@op("block_set", "🚫 ブロック・解除", "users", "change",
    args=(Arg("user", "ユーザーID", max_len=25), Arg("state", "どうする", "choice", choices=(("block", "🚫 ブロック"), ("unblock", "✅ 解除")))),
    refresh=("admin_users",))
async def _block_set(bot, a):
    uid = _uid(a["user"])
    on = a["state"] == "block"
    if on and uid in bot.cfg.owners:
        return "管理者はブロックできません。"
    _admin().set_blocked(bot, uid, on)
    return (f"<@{uid}> を🚫 ブロックしました（注文・購入・AI のお問い合わせができなくなります。チケットは使えます）。" if on
            else f"<@{uid}> を✅ ブロック解除しました。")


# ================================================================ サーバー
async def _guild(bot):
    gid = int(getattr(bot.cfg, "guild_id", 0) or 0)
    if not gid:
        raise ValueError("お店のサーバー（DISCORD_SHOP_GUILD_ID）が設定されていません。")
    return bot.get_guild(gid) or await bot.fetch_guild(gid)


@op("sub_guild_clone", "🏬 サブ店舗に本店と同じパネルを置く", "server", "change",
    args=(Arg("guild_id", "サブ店舗のサーバーID", max_len=25),))
async def _sub_guild_clone(bot, a):
    gid = str(a.get("guild_id") or "").strip()
    if not gid.isdigit():
        raise Fail("サーバーID（数字）を入れてください。")
    try:
        return await bot.clone_panels(int(gid))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("sub_guild_info", "🏬 サブ店舗に「本店のご案内」を置く", "server", "change",
    args=(Arg("guild_id", "サブ店舗のサーバーID", max_len=25),))
async def _sub_guild_info(bot, a):
    gid = str(a.get("guild_id") or "").strip()
    if not gid.isdigit():
        raise Fail("サーバーID（数字）を入れてください。")
    try:
        return await bot.sub_guild_info(int(gid))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("vegapro_token_set", "🔑 VEGA Pro のトークンを入れて再起動", "server", "console",
    args=(Arg("token", "ボットのトークン", max_len=120),))
async def _vegapro_token_set(bot, a):
    # 2026-12-09：オーナーがスマホから入れる（チャットに貼らない）。Discord で確かめてから ~/.catsdaiko5.env に書き、安全再起動を頼む。
    import os as _os
    from discord_free import vegapro
    me = getattr(getattr(bot, "user", None), "id", 0) or 0
    try:
        name = await asyncio.to_thread(vegapro.save_token, a["token"], me)
    except ValueError as e:
        raise Fail(str(e)) from None
    _os.environ["VEGA_PRO_TOKEN"] = "".join(str(a["token"]).split())
    open(_os.path.expanduser("~/catsdaiko-host/restart.request"), "a").close()
    return f"🔑 VEGA Pro（{name}）のトークンを入れました。安全に再起動して VEGA Pro を動かします（1〜2分）。そのあと `/vegapro` で招待リンクが出ます。"


@op("panel_place", "🧩 パネルをチャンネルに置き直す（チャンネルID・種類）", "server", "change",
    args=(Arg("channel", "チャンネルID", max_len=25), Arg("kind", "パネルの種類（管理パネルは admin）", max_len=30)))
async def _panel_place(bot, a):
    # 2026-12-09：一本化で消えた管理用パネルを、起動時の操作から置き直すため。管理用は非公開を確かめてから（ensure_private）。
    from discord_free import core
    cid, kind = str(a.get("channel") or "").strip(), str(a.get("kind") or "").strip()
    if not cid.isdigit() or (kind != "admin" and kind not in core.PANEL_KINDS):
        raise Fail("チャンネルID（数字）と、パネルの種類を入れてください。")
    ch = bot.get_channel(int(cid))
    if ch is None:
        raise Fail("そのチャンネルが見つかりません。")
    try:
        if kind == "admin":
            n = await bot.tidy_admin(ch)
            return f"<#{ch.id}> に管理パネルを {n}枚 置きました。"
        await bot._place(ch, kind)
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ == "PanelNotPrivate":
            raise Fail(f"<#{ch.id}> は非公開ではないので置きませんでした。") from None
        raise
    return f"<#{ch.id}> に {kind} のパネルを置きました。"


@op("refresh_all", "🔄 全パネルを今すぐ最新に", "server", "change")
async def _refresh_all(bot, a):
    n = await bot.refresh_panels()
    return f"🔄 パネル {n}枚を最新にしました。"


@op("safe_restart", "🛟 安全に再起動", "server", "change")
async def _safe_restart(bot, a):
    msg = await bot.request_restart(str(a.get("_who") or "管理者"))
    return "🛟 再起動を予約しました。" + msg + "\n待っているあいだ、新しい実行は始めません（お客さんには「数分で続きます」と出ます）。"


@op("cancel_restart", "✖ 再起動の予約をやめる", "server", "change")
async def _cancel_restart(bot, a):
    bot.cancel_restart()
    return "✖ 再起動の予約をやめました。新しい実行の受付も元に戻しました。"


@op("force_restart", "⚡ 強制再起動（実行中の注文は中断）", "server", "change")
async def _force_restart(bot, a):
    n = len(await asyncio.to_thread(bot.busy_now))
    # 自分を終わらせるので、結果の文は先に作っておく（この関数のあと、プロセスは15秒ほどで入れ替わる）
    asyncio.get_running_loop().call_later(1.0, lambda: asyncio.ensure_future(bot.force_restart(str(a.get("_who") or "管理者"), int(a.get("_uid") or 0))))
    return f"⚡ 再起動します（中断する注文 {n}件）。15秒ほどで戻ります。"


@op("vps_admin_set", "🌐 VPS の管理画面とのつながり", "server", "change",
    args=(Arg("state", "どうする", "choice", choices=(("on", "✅ つなぐ"), ("off", "⛔ 止める"))),), refresh=("admin_server",))
async def _vps_admin_set(bot, a):
    from discord_free import maclink, vpslink
    on = a["state"] == "on"
    bot.settings.set("vps_admin", on)
    if on:
        vpslink.refresh_sales_soon()
        maclink.kick()
        return "🌐 VPS の管理画面とつなぎました。売上と操作の一覧を送ります（1分ほどで画面に出ます）。"
    return "🌐 VPS の管理画面とのつながりを止めました（売上を送らず、VPS からの操作も実行しません）。"


@op("lock_public", "🔒 公開チャンネルを書き込み禁止", "server", "change", refresh=("admin_server",))
async def _lock_public(bot, a):
    changed, same, failed = await bot.lock_public(await _guild(bot))
    msg = f"🔒 公開チャンネルを書き込み禁止にしました：{changed}件（もともと禁止 {same}件）"
    return msg + ("\n⚠️ 変えられなかったチャンネル：" + "、".join(f"#{x}" for x in failed[:20]) if failed else "")


@op("gate", "🔐 未認証の人に隠す", "server", "change", refresh=("admin_server",))
async def _gate(bot, a):
    return await bot.gate(await _guild(bot))


@op("ungate", "🔓 隠すのをやめる", "server", "change", refresh=("admin_server",))
async def _ungate(bot, a):
    return await bot.ungate(await _guild(bot))


@op("promo_install", "📣 相互宣伝のカテゴリとパネルを用意", "server", "change")
async def _promo_install(bot, a):
    return await bot.promo_install(await _guild(bot))


@op("community_install", "💬 コミュニティ（雑談・自己紹介・売りたいもの・スクショ）を用意", "server", "change")
async def _community_install(bot, a):
    return await bot.community_install(await _guild(bot))


@op("market_refresh", "🛍️ 出品（売りたい・買いたい）を新しい見た目に書き直す", "server", "change")
async def _market_refresh(bot, a):
    return await bot.market_refresh(await _guild(bot))


@op("names_refresh", "🙋 投稿者の名前を出す形に、載っているもの（出品・自己紹介・宣伝）を書き直す", "server", "change")
async def _names_refresh(bot, a):
    return await bot.names_refresh(await _guild(bot))


@op("vend_install", "🥤 自販機のパネルを置く", "server", "change",
    args=(Arg("channel", "置くチャンネルの ID", max_len=25),), refresh=("admin_vend",))
async def _vend_install(bot, a):
    if not str(a["channel"]).isdigit():
        raise Fail("チャンネルの ID は数字で入れてください。")
    return await bot.vend_install(await _guild(bot), int(a["channel"]))


@op("vend_list", "🥤 自販機の中身", "orders", "view")
async def _vend_list(bot, a):
    from discord_free import vend
    return vend.admin_text(bot.vend.all())


@op("promo_price", "💰 有料宣伝の値段", "server", "change",
    args=(Arg("yen", "値段（円）", "int", lo=1, hi=50000),), refresh=("promo_paid",))
async def _promo_price(bot, a):
    bot.settings.set("promo_price", int(a["yen"]))
    return f"💰 有料宣伝の値段を {int(a['yen']):,}円 にしました（パネルも直します）。"


@op("verify_mode", "🔁 認証の方式", "server", "change",
    args=(Arg("mode", "方式", "choice", choices=(("bot", "このBot（4桁の数字）"), ("bedrock", "ベッドロック"))),),
    refresh=("verify", "admin_server"))
async def _verify_mode(bot, a):
    ext = a["mode"] == "bedrock"
    bot.settings.set("verify_external", ext)
    if ext:
        return ("🔁 認証を ベッドロック にしました。ベッドロックの `/button_boost` で、付けるロールに「認証済み」を選んでください。")
    return "🔁 認証を このBot（4桁の数字） に戻しました。"


# ================================================================ 状態・お知らせ・チケット
@op("tickets", "🎫 未読のチケット", "status")
async def _tickets(bot, a):
    from discord_free import support
    unread = support.unread_for_staff(bot.settings.get("ticket_unread") or {})
    open_ids = bot.tickets.ids()
    rows = [f"📩 <#{cid}>　未読 {n}件" for cid, n in sorted(unread.items(), key=lambda x: -x[1]) if cid in open_ids]
    return ("\n".join(rows) or "未読のチケットはありません。") + f"\n\n開いているチケット：{len(open_ids)}件（うち既読 {len(open_ids) - len(rows)}件）"


@op("news_list", "📢 いまのお知らせ", "status")
async def _news_list(bot, a):
    items = list(bot.settings.get("news") or [])
    if not items:
        return "いま載せているお知らせはありません。"
    return "\n".join(f"・{x.get('title') or 'お知らせ'}（ID `{x.get('at')}`）\n　{str(x.get('body') or '')[:80]}" for x in items[:25])


@op("news_add", "📢 お知らせを書く（@everyone に通知）", "status", "change",
    args=(Arg("title", "見出し", max_len=80), Arg("body", "本文", max_len=1000)))
async def _news_add(bot, a):
    from discord_free import support
    items = support.news_add(bot.settings.get("news") or [], a["title"], a["body"])
    if not bot.news_channel_ids():
        bot.settings.set("news", items)
        return "📢 お知らせを保存しました。まだお知らせパネルがありません。載せたいチャンネルで `/setup`（📢 お知らせ）を1回だけ実行してください。"
    sent = await bot.news_post(items[0], ping=True)   # 1件ずつの投稿・その投稿で全員に通知（2026-12-07〜）
    bot.settings.set("news", items)
    from discord_free import xpromo
    if hasattr(bot, "x_shop_post"):
        await bot.x_shop_post("news", xpromo.news_text(a["title"], a["body"], bot.x_invite_url()))
    return ("📢 お知らせを1件の投稿として載せて、全員に通知しました（@everyone）。" if sent
            else "⚠️ お知らせを保存しましたが、投稿できませんでした（ボットの権限を確かめてください）。")


@op("news_del", "🗑 お知らせを消す", "status", "change", args=(Arg("id", "お知らせの ID（「いまのお知らせ」に出る）", max_len=40),),
    refresh=("news",))
async def _news_del(bot, a):
    cur = list(bot.settings.get("news") or [])
    for i, x in enumerate(cur):
        if str(x.get("at")) == a["id"]:
            gone = cur.pop(i)
            bot.settings.set("news", cur)
            n = await bot.news_unpost(gone)   # チャンネルの投稿も消す
            return f"🗑 「{gone.get('title')}」を消しました" + ("（チャンネルの投稿も消しました）。" if n else "。")
    return "その ID のお知らせはありません（もう消えているかもしれません）。"


@op("aicost", "🤖 AIの原価（7日間）", "orders")
async def _aicost(bot, a):
    return bot.ai_store.cost_text(7) + "\n原価は Anthropic の料金表から計算した目安（1ドル＝AI_USD_JPY 円・既定155円）。"


@op("kujihist", "🎰 くじの履歴", "orders")
async def _kujihist(bot, a):
    from discord_free import ops
    rows = await asyncio.to_thread(bot.free.recent_orders, None, 500)
    return ops.kuji_history_text(rows)


# ================================================================ お金の設定（料金・セール・最低額・割引・無料のルール）
@op("price_list", "📋 料金表", "money")
async def _price_list(bot, a):
    from pricing import PRICE_LABELS
    ad = _admin()
    out = []
    for g, label in ad.PRICE_GROUPS.items():
        rows = [f"・{PRICE_LABELS.get(k, k).split('：', 1)[-1]}　{v:,}円（キー `{k}`）"
                for k, v in bot.free.A.PRICES.items() if ad.price_group(k) == g]
        out.append(f"{label}\n" + "\n".join(rows))
    return "\n\n".join(out) + "\n\n" + ad.money_summary()


@op("price_set", "✏️ 料金を変える", "money", "change",
    args=(Arg("key", "メニューのキー（料金表に出る）", max_len=60), Arg("yen", "新しい料金（円）", "int", lo=1, hi=100000)),
    refresh=("shop", "admin_prices", "qa"))
async def _price_set(bot, a):
    from pricing import PRICE_LABELS
    A = bot.free.A
    if a["key"] not in A.PRICES:
        return "そのキーのメニューはありません（料金表のキーを使ってください）。"
    before = A.PRICES[a["key"]]
    A._save_prices({a["key"]: str(a["yen"])})   # お店の本体と同じ保存（prices.json）。次の注文から反映
    return (f"✏️ 「{PRICE_LABELS.get(a['key'], a['key'])}」を {before:,}円 → {A.PRICES[a['key']]:,}円 にしました。"
            "これからの新しい注文から反映されます（作成済みの注文の金額は変わりません）。")


_SHOP_NAMES = {"にゃんこ": "nyanko", "ツムツム": "tsum", "ツム": "tsum", "ぷにぷに": "puni", "ぷに": "puni",
               "nyanko": "nyanko", "tsum": "tsum", "puni": "puni"}


@op("sale_set", "🏷 セール", "money", "change",
    args=(Arg("pct", "割引（%。0 でセールを終える）", "int", lo=0, hi=50), Arg("hours", "期間（時間）", "int", lo=1, hi=2160),
          Arg("shops", "対象（にゃんこ・ツムツム・ぷにぷに）", max_len=40), Arg("label", "セールの名前", required=False, max_len=40)),
    refresh=("admin_prices",))
async def _sale_set(bot, a):
    import admin_ops
    shops = sorted({v for k, v in _SHOP_NAMES.items() if k in a["shops"]})
    admin_ops.set_sale(str(a["pct"]), str(a["hours"]), shops, str(a.get("label") or ""))
    s = admin_ops.sale()
    if not s:
        return "🏷 セールを終えました。"
    return f"🏷 セールを始めました：{s['pct']}%引き（{'・'.join(_admin().SHOP_JA[x] for x in s['shops'])}）。Kyash で払う注文の金額から割り引きます。"


@op("min_order_set", "🛒 最低購入額", "money", "change",
    args=(Arg("nyanko", "にゃんこ（円・0 でなし）", "int", lo=0, hi=100000), Arg("tsum", "ツムツム（円）", "int", lo=0, hi=100000),
          Arg("puni", "ぷにぷに（円）", "int", lo=0, hi=100000)),
    refresh=("admin_prices",))
async def _min_order_set(bot, a):
    import admin_ops
    from discord_free import core
    out = admin_ops.set_min_order({g: str(a[g]) for g in core.GAMES})
    return "🛒 最低購入額：" + ("・".join(f"{_admin().SHOP_JA[g]} {v:,}円〜" for g, v in out.items() if v) or "なし")


@op("kyash_off_set", "💳 Kyash払いの割引", "money", "change", args=(Arg("pct", "割引（%。0 でなし）", "int", lo=0, hi=90),),
    refresh=("admin_prices",))
async def _kyash_off_set(bot, a):
    import payments
    payments.PAYPAY_OFF_PCT = int(a["pct"])
    bot.settings.set("kyash_off_pct", int(a["pct"]))
    return f"💳 Kyash 払いの割引を {a['pct']}% にしました。" if a["pct"] else "💳 Kyash 払いの割引をなくしました。"


def _panels_after_free():
    from discord_free import core
    return set(core.GAMES) | {"admin_prices", "qa"}


@op("free_rule_set", "🎁 無料のルール", "money", "change",
    args=(Arg("yen", "この金額以内の注文を1日1回無料（円。0 でお休み）", "int", lo=0, hi=100000),), refresh=_panels_after_free())
async def _free_rule_set(bot, a):
    from discord_free import core
    core.FREE_MAX = int(a["yen"])
    bot.settings.set("free_max", int(a["yen"]))
    return f"🎁 無料のルールを「{core.free_rule()}」にしました。"


def _panels_after_ppmin():
    from discord_free import core
    return set(core.GAMES) | {"admin_paypay", "admin_prices"}


@op("paypay_min_set", "🔻 PayPayの最低額", "money", "change",
    args=(Arg("yen", "この金額以上の注文だけ PayPay で払える（円。0 でなし）", "int", lo=0, hi=1000000),), refresh=_panels_after_ppmin())
async def _paypay_min_set(bot, a):
    from discord_free import core
    n = int(a["yen"])
    core.PAYPAY_MIN = n
    bot.settings.set("paypay_min", n)
    return (f"🔻 PayPay の最低額を {n:,}円 にしました。{n:,}円未満の注文は Kyash だけになります。" if n
            else "🔻 PayPay の最低額をなくしました（どの金額でも PayPay で払えます）。")


# ================================================================ PayPay（見る・受付・送金リンクの取り消しと受け取り・支払いリンクの設定）
async def _pp_tell(bot, who: str, text: str) -> None:
    """お金が動いた・動かそうとしたことを、通知チャンネルと管理者の DM に残す（監査ログは call() が残す）。"""
    try:
        await bot.notify(f"💸 **PayPay の操作**（{who}）：{text[:300]}")
        for o in bot.cfg.owners:
            await bot.dm(int(o), f"💸 **PayPay の操作**：{text[:300]}")
    except Exception:  # noqa: BLE001  知らせの失敗で操作の結果を変えない
        log.exception("pp tell")


@op("pp_balance", "💴 PayPayの残高", "paypay")
async def _pp_balance(bot, a):
    import paypay_gateway
    r = await paypay_gateway.mobile_balance_detail()
    if not r.get("ok") or r.get("balance") is None:
        raise Fail(f"残高を読めませんでした：{r.get('reason') or '項目が見つかりません'}")
    return _admin().balance_text(r)


@op("pp_recent", "📜 PayPay 最近の取引", "paypay")
async def _pp_recent(bot, a):
    return await asyncio.to_thread(_admin().paypay_recent_text)


@op("pp_check", "🔌 PayPayの接続を確かめる", "paypay")
async def _pp_check(bot, a):
    import paypay_gateway
    r = await paypay_gateway.mobile_verify()
    if not r.get("ok"):
        raise Fail(f"接続できません：{r.get('reason')}")
    bal = f"（残高 {r['balance']:,}円）" if r.get("balance") is not None else ""
    return f"🔌 接続できています{bal}。"


@op("pp_history", "🧾 PayPay の明細", "paypay")
async def _pp_history(bot, a):
    from discord_free import ppops
    try:
        rows = await ppops.history(3)
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    return ppops.history_text(rows, 15) + f"\n\n（最近の{len(rows)}件）"


@op("pp_find", "🔎 取引番号で照合", "paypay", args=(Arg("txn", "取引番号", max_len=80), Arg("yen", "金額（円）", "int", lo=1, hi=1000000)))
async def _pp_find(bot, a):
    import paypay_gateway
    try:
        r = await paypay_gateway.verify_by_history(a["txn"], int(a["yen"]))
    except paypay_gateway.PayPayError as exc:
        raise Fail(exc.message) from None
    return "✅ 取引履歴にあります（金額も一致・受け取り済み）。" if r.get("verified") else f"❌ 照合できませんでした：{r.get('reason')}"


def _panels_after_pp():
    from discord_free import core
    return set(core.GAMES) | {"admin_paypay", "admin_prices", "shop"}


@op("pp_receive", "🟥 PayPayの受付（お客さんの支払い）", "paypay", "change",
    args=(Arg("state", "どうする", "choice", choices=(("on", "✅ オン"), ("off", "⛔ オフ"))),), refresh=_panels_after_pp())
async def _pp_receive(bot, a):
    import paypay_gateway
    ad = _admin()
    if a["state"] == "on":
        r = await paypay_gateway.mobile_verify()   # オンにする前に、本当に使えるか確かめる
        if not r.get("ok"):
            raise Fail(f"PayPay に接続できないので、オンにしませんでした：{r.get('reason')}")
        await asyncio.to_thread(ad._set_paypay, True)
        return "✅ PayPay の受付をオンにしました。支払い画面に「🟥 PayPayで支払う」が出ます。"
    await asyncio.to_thread(ad._set_paypay, False)
    return "⛔ PayPay の受付をオフにしました（受け付け済みの注文はそのまま処理します）。"


@op("pp_link_cancel", "↩️ 送金リンクを取り消す", "paypay", "change", args=(Arg("url", "送金リンク", max_len=300),))
async def _pp_link_cancel(bot, a):
    from discord_free import ppops
    try:
        info = await ppops.link_cancel(a["url"])
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    if isinstance(info["amount"], int) and info.get("order_id"):   # そのリンクの取引の番号と一致した記録だけ戻す
        ppops.undo_spend(bot.settings, "link", info["amount"], info["order_id"])
    await _pp_tell(bot, a["_who"], f"送金リンクを取り消し {info['amount']}円")
    return "✅ 送金リンクを取り消しました（お金はお店の残高に戻ります）。"


@op("pp_link_accept", "📥 もらった送金リンクを受け取る", "paypay", "change",
    args=(Arg("url", "送金リンク", max_len=300), Arg("passcode", "パスコード（付いていれば）", required=False, max_len=4)))
async def _pp_link_accept(bot, a):
    from discord_free import ppops
    try:
        r = await ppops.link_accept(a["url"], a.get("passcode") or "")
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    await _pp_tell(bot, a["_who"], f"送金リンクを受け取り {r['amount']:,}円")
    return f"✅ {r['sender'] or '相手'} からの {r['amount']:,}円 を受け取りました。"


@op("pp_scan_cfg", "🔀 支払いリンクの設定", "paypay", "change",
    args=(Arg("on", "機能", "choice", choices=(("on", "✅ 使う"), ("off", "⛔ 使わない")), required=False),
          Arg("mode", "モード", "choice", choices=(("dry", "🧪 確認だけ"), ("real", "💰 本番")), required=False)),
    refresh=("admin_paypay",))
async def _pp_scan_cfg(bot, a):
    from discord_free import ppops
    on = None if a.get("on") is None else a["on"] == "on"
    dry = None if a.get("mode") is None else a["mode"] == "dry"
    sc = ppops.set_scan(bot.settings, on=on, dry=dry)
    await _pp_tell(bot, a["_who"], "支払いリンクの設定：" + ("オン" if sc["on"] else "オフ") + "・" + ("確認だけ" if sc["dry"] else "本番"))
    return "支払いリンク：" + ("✅ オン" if sc["on"] else "⛔ オフ") + "・" + ("🧪 確認だけ" if sc["dry"] else "💰 本番（実際に払う）")


@op("pp_link_status", "🔎 送金リンクの詳しい状態（読むだけ）", "paypay", args=(Arg("url", "送金リンク", max_len=600),))
async def _pp_link_status(bot, a):
    from discord_free import ppops
    try:
        return await ppops.link_status_detail(a["url"])
    except ppops.OpError as exc:
        raise Fail(exc.message) from None


@op("pp_scan_preview", "💠 支払いリンク・請求リンクの中身を見る（払わない）", "paypay", args=(Arg("url", "支払いリンク", max_len=600),))
async def _pp_scan_preview(bot, a):
    from discord_free import ppops
    try:
        info = await ppops.scan_info(a["url"])
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    return ppops.scan_detail_text(info, header="🧪 中身の確認（まだ払っていません）"), {"info": info}


# ---- 🔗 外部サービスとのアカウント連携（discord_free/opa.py・paypay_gateway.opa_*）
def _shop_account_only(a, what: str) -> None:
    """連携用のウェブログイン・外部サービスとの連携は、お店（オーナー）の口座にしかない仕組み（ウェブのセッションは1つだけ）。
    「🔀 操作する口座」で提携サーバーの口座を選んでいるときは断る（2026-12-10・口座が混ざらないように）。"""
    if a.get("_account"):
        raise Fail(f"{what}は、お店の口座だけの機能です。「🔀 操作する口座」を「🏠 お店（自分）」に戻してから使ってください。")


@op("opa_preview", "🔗 連携リンクの中身を見る（連携しない）", "paypay", args=(Arg("url", "連携リンク", max_len=1200),))
async def _opa_preview(bot, a):
    _shop_account_only(a, "外部サービスとの連携")
    import paypay_gateway
    from discord_free import opa
    try:
        info = paypay_gateway.opa_decode(a["url"])   # ネットに出ない（JWT を読むだけ）
    except paypay_gateway.PayPayError as exc:
        raise Fail(exc.message) from None
    return opa.preview_text(info), {"info": info}


@op("pp_notices", "📢 PayPay のお知らせ", "paypay")
async def _pp_notices(bot, a):
    from discord_free import ppops
    try:
        rows = await ppops.notices()
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    return ppops.notices_text(rows)


@op("opa_diag", "🧪 連携の診断", "paypay")
async def _opa_diag(bot, a):
    _shop_account_only(a, "連携の診断")
    import paypay_gateway
    return paypay_gateway.opa_diag_text()


@op("opa_web_check", "🔗 連携ログインの状態", "paypay")
async def _opa_web_check(bot, a):
    _shop_account_only(a, "連携ログイン")
    import paypay_gateway
    if not paypay_gateway.web_session():
        return ("🔗 連携用の**ウェブログインは未設定**です。\n"
                "「🔑 PayPayに接続（ログイン）」でログインすると、連携（承認）まで通せるようになります。")
    r = await paypay_gateway.web_verify()
    return "🔗 連携用のウェブログイン：" + ("✅ **有効**（連携の承認ができます）" if r.get("ok")
                                            else f"⚠️ **切れています**（{r.get('reason')}）。ログインし直してください。")


@op("opa_list", "🔗 連携中のサービス", "paypay")
async def _opa_list(bot, a):
    _shop_account_only(a, "外部サービスとの連携")
    import paypay_gateway
    from discord_free import opa
    try:
        rows = await paypay_gateway.opa_list()
    except paypay_gateway.PayPayError as exc:
        raise Fail(exc.message) from None
    return opa.list_text(rows)


@op("opa_link", "🔗 外部サービスと連携する（承認）", "paypay", "money",
    args=(Arg("api_key", "連携先のキー", max_len=80), Arg("scope", "許可する権限（カンマ区切り）", max_len=400),
          Arg("iss", "連携先", required=False, max_len=120), Arg("request_token", "連携トークン", required=False, max_len=1300)))
async def _opa_link(bot, a):
    _shop_account_only(a, "外部サービスとの連携")
    import paypay_gateway
    from discord_free import opa
    scopes = [x.strip() for x in str(a.get("scope") or "").split(",") if x.strip()]
    if not str(a.get("api_key") or "").strip() or not scopes:
        raise Fail("連携リンクの中身（連携先・権限）が足りません。もう一度リンクを貼ってください。")
    r = await paypay_gateway.opa_authorize(a["api_key"], scopes, str(a.get("request_token") or ""))
    if not r.get("ok"):
        if r.get("needs_app"):
            web = "ウェブにログイン済み" if paypay_gateway.web_session() else "ウェブに未ログイン"
            raise Fail("連携の承認が、本人ログインの確認で止まりました（USER_NOT_FOUND）。\n"
                       f"いまの状態：{web}。管理パネル「🟥 PayPay」→「🔑 PayPayに接続（ログイン）」で、"
                       "PayPay の**ウェブにログイン**し直してから、もう一度お試しください。\n"
                       "-# ログインには電話番号・パスワードと、SMS に届くリンクが要ります。"
                       + ("\n-# PayPay 側の権限は付いています。" if r.get("granted") else "")
                       + "\n\n" + paypay_gateway.opa_diag_text())
        raise Fail((r.get("reason") or "連携できませんでした。") + "\n\n" + paypay_gateway.opa_diag_text())
    granted = (r.get("data") or {}).get("scopeList") or scopes
    who = str(a.get("iss") or a["api_key"])
    if not r.get("decided"):   # 権限は付いたが、相手に戻す承認（decision）まで行けていない（リンクが古い・セッション未確立）
        return ("⚠️ **PayPay 側で権限は付きましたが、連携を完了できませんでした。**\n"
                "連携リンクが古い可能性があります。相手のサービスで**新しい連携リンク**を発行して、もう一度貼ってください。\n"
                + opa.granted_text(who, granted)), {"ok": True, "partial": True}
    tail = "\n相手のサービスにも連携を知らせました。" if r.get("notified") else ""
    return "✅ **連携を承認しました。**" + tail + "\n" + opa.granted_text(who, granted), {"ok": True}


# ================================================================ PayPay（お金が出ていく：二段構え）
async def _spend(bot, kind: str, yen: int, run):
    """お金が出ていく操作の共通の流れ（2026-12-03 セキュリティ修正1）：
    PayPay に送る前に上限の確認と金額の予約を一度に行い（ppops.reserve）、
    成功 → 確定（取引の番号つき）／ はっきり失敗・こちらの確認で止めた → 予約を消す／ 結果不明・途中で落ちた → 予約を残す（照合まで数える）。
    run() は (結果, 取引の番号) を返す。"""
    from discord_free import ppops
    rid, over = ppops.reserve(bot.settings, kind, yen)
    if over:
        raise Fail(f"⛔ {over}（上限は「⚙️ 上限」で変えられます）")
    try:
        result, order_id = await run()
    except ppops.OpError as exc:
        (ppops.mark_unsure if exc.unsure else ppops.release)(bot.settings, rid)
        raise
    except Fail:
        ppops.release(bot.settings, rid)   # 送る前のこちらの確認で止めた（お金は動いていない）
        raise
    except BaseException:
        ppops.mark_unsure(bot.settings, rid)   # 想定外・取り消し：通ったか分からないので、数えたままにする
        raise
    ppops.commit(bot.settings, rid, order_id)
    return result


@op("pp_link_create", "💸 送金リンクを作る（返金など）", "paypay", "money",
    args=(Arg("yen", "金額（円）", "int", lo=1, hi=1000000), Arg("passcode", "パスコード（4桁・なしで空）", required=False, max_len=4)))
async def _pp_link_create(bot, a):
    import re
    from discord_free import ppops
    pc = a.get("passcode") or ""
    if pc and not re.fullmatch(r"\d{4}", pc):
        raise Fail("パスコードは数字4桁にしてください。")
    yen = int(a["yen"])

    async def run():
        r = await ppops.link_create(yen, pc)
        return r, r.get("order_id", "")
    try:
        r = await _spend(bot, "link", yen, run)
    except ppops.OpError as exc:
        await _pp_tell(bot, a["_who"], f"{'結果不明' if exc.unsure else '失敗'}（送金リンク {yen:,}円）")
        raise Fail(exc.message) from None
    await _pp_tell(bot, a["_who"], f"送金リンクを作成 {yen:,}円" + (f"（取引 {r.get('order_id')}）" if r.get("order_id") else ""))
    return (f"✅ {yen:,}円の送金リンクを作りました。相手に送ってください：\n{r['link']}"
            + ("\n（パスコードは別に伝えてください）" if pc else "") + "\n受け取られなければ「↩️ 送金リンクを取り消す」で戻せます。")


@op("pp_send", "👤 PayPay ID に送金", "paypay", "money",
    args=(Arg("paypay_id", "相手の PayPay ID", max_len=40), Arg("yen", "金額（円）", "int", lo=1, hi=1000000),
          Arg("name", "相手の表示名（確かめる用・任意）", required=False, max_len=40)))
async def _pp_send(bot, a):
    from discord_free import ppops
    yen = int(a["yen"])

    async def run():
        u = await ppops.search_user(a["paypay_id"])
        if a.get("name") and a["name"] != u["name"]:   # 確かめた相手と違ったら送らない
            raise Fail(f"相手の表示名が違います（いま：{u['name'] or '名前なし'}）。送っていません。")
        r = await ppops.send_money(u["external_id"], yen)
        return u, (r or {}).get("order_id", "")
    try:
        u = await _spend(bot, "send", yen, run)
    except ppops.OpError as exc:
        await _pp_tell(bot, a["_who"], f"{'結果不明' if exc.unsure else '失敗'}（送金 {yen:,}円）")
        raise Fail(exc.message) from None
    await _pp_tell(bot, a["_who"], f"PayPay ID 宛てに送金 {yen:,}円")
    return f"✅ {u['name'] or u['term']} に {yen:,}円 を送金しました。"


@op("pp_payout", "🏦 出金（PayPay銀行）", "paypay", "money", args=(Arg("yen", "金額（円）", "int", lo=1, hi=1000000),))
async def _pp_payout(bot, a):
    from discord_free import ppops
    yen = int(a["yen"])

    async def run():
        banks = [b for b in await ppops.payout_targets() if "PayPay銀行" in b["bank"]]
        if not banks:
            raise Fail("出金先に PayPay銀行が登録されていません（ほかの銀行への出金は未対応）。")
        await ppops.payout(banks[0]["id"], yen)
        return banks[0], ""
    try:
        b = await _spend(bot, "payout", yen, run)
    except ppops.OpError as exc:
        await _pp_tell(bot, a["_who"], f"{'結果不明' if exc.unsure else '失敗'}（出金 {yen:,}円）")
        raise Fail(exc.message) from None
    await _pp_tell(bot, a["_who"], f"PayPay銀行に出金 {yen:,}円")
    return f"✅ {b['bank']} に {yen:,}円 を出金しました（反映まで時間がかかることがあります）。"


@op("pp_limits_set", "⚙️ 送金・出金の上限", "paypay", "money",
    args=(Arg("once", "1回の上限（円）", "int", lo=1, hi=1000000), Arg("day", "1日の上限（円）", "int", lo=1, hi=1000000)))
async def _pp_limits_set(bot, a):
    if a["once"] > a["day"]:
        raise Fail("1回の上限は、1日の上限以下にしてください。")
    bot.settings.set("pp_limits", {"once": a["once"], "day": a["day"]})
    await _pp_tell(bot, a["_who"], f"上限を変更（1回 {a['once']:,}円・1日 {a['day']:,}円）")
    return f"⚙️ 上限を 1回 {a['once']:,}円・1日 {a['day']:,}円 にしました。"


@op("pp_scan_pay", "💠 支払いリンク・請求リンクで払う", "paypay", "money",
    args=(Arg("url", "支払いリンク", max_len=600), Arg("yen", "払う金額（確認した金額。違えば払わない）", "int", lo=1, hi=10000000),
          Arg("check", "確認コード（「中身を見る」で出る。支払い先と金額の照合用）", max_len=20),
          Arg("agree", "『同じような支払い』の確認に同意", "choice", choices=(("no", "しない"), ("yes", "同意する")), required=False)))
async def _pp_scan_pay(bot, a):
    from discord_free import ppops
    try:
        info = await ppops.scan_info(a["url"])   # 払う直前に読み直す（期限切れ・金額の差し替えを止める）
    except ppops.OpError as exc:
        raise Fail(exc.message) from None
    yen = int(info["amount"])
    if yen != int(a["yen"]):
        raise Fail(f"金額が変わっています（確認 {int(a['yen']):,}円 → いま {yen:,}円）。払っていません。もう一度中身を確かめてください。")
    fp = ppops.scan_fingerprint(info)   # 払う直前に読み直した支払い先・金額が、確認したものと同じか（セキュリティ修正5）
    if not fp or fp != str(a.get("check") or "").strip():
        raise Fail("支払い先か金額が、確認したときと違うか、照合できません。払っていません。"
                   "もう一度「中身を見る」で確かめてから、やり直してください。")
    over = ppops.scan_guard(bot.settings, yen)
    if over:
        raise Fail(over)
    if ppops.scan(bot.settings)["dry"]:
        raise Fail("いまは「🧪 確認だけ」です。払っていません（「🔀 支払いリンクの設定」で本番にできます）。")
    agree = a.get("agree") == "yes"
    store = info.get("store") or "お店"
    try:
        r = await ppops.scan_pay(info, agree=agree)
    except ppops.HalfSheetError as hs:
        await _pp_tell(bot, a["_who"], f"支払い・請求リンク：追加確認で保留 {yen:,}円" + ("（同意後も保留）" if agree else ""))
        raise Fail(hs.message + hs.detail, {"half": True, "can_agree": bool(hs.can_agree), "raw": hs.raw}) from None
    except ppops.OpError as exc:
        await _pp_tell(bot, a["_who"], f"{'結果不明' if exc.unsure else '失敗'}（支払いリンク {yen:,}円）")
        raise Fail(exc.message) from None
    await _pp_tell(bot, a["_who"], f"支払いリンクで支払い {r['amount']:,}円" + (f"（取引 {r['order_id']}）" if r.get("order_id") else "")
                   + ("／追加確認に同意" if agree else ""))
    return (f"✅ {r['merchant_name'] or store} に {r['amount']:,}円 を支払いました。" + ("（追加確認に同意）" if agree else "")
            + (f"\n取引番号 `{r['order_id']}`" if r.get("order_id") else "")
            + (f"\n🔙 購入後の戻り先：{r['return_url']}" if r.get("return_url") else ""))


# ================================================================ 遠隔操作（Mac のコマンド）
async def _con_notify(bot, who: str, what: str) -> None:
    try:
        await bot.notify(f"🖥 **遠隔操作**（{who}）：`{what[:300]}`")
    except Exception:  # noqa: BLE001
        log.exception("console notify")


async def _con_exec(bot, who: str, label: str, cmd: str, shown: str = "") -> str:
    """コマンドを動かす。知らせには shown（無ければ label）だけを出す。出力は頼んだ人にだけ返す（通知には出さない）。"""
    from discord_free import console
    await _con_notify(bot, who, shown or label)
    code, out = await console.run_shell(cmd)
    head = "✅" if code == 0 else "⚠️" if code is not None else "⏱"
    return f"{head} {label[:80]}（終了コード {code if code is not None else '打ち切り'}）\n```\n{console.clip(out)}\n```"


def _register_fixed():
    from discord_free import console
    for key, (label, cmd, guarded) in console.FIXED.items():
        name = f"con_{key}"

        async def run(bot, a, key=key, label=label, cmd=cmd):
            if key in console.DETACHED:   # ボット・Mac の再起動：実行中の注文が終わるのを待ってから
                await _con_notify(bot, a["_who"], label + "（予約）")
                msg = await bot.request_restart(a["_who"], "mac" if key == "reboot" else "bot")
                return f"🛟 {label} を予約しました。{msg}\n待っているあいだ、新しい実行は始めません。やめるときは「✖ 再起動の予約をやめる」。"
            return await _con_exec(bot, a["_who"], label, cmd)
        op(name, "🖥 " + label, "console", "console" if guarded else "change")(run)


_register_fixed()


@op("con_cmd", "⌨️ コマンドを実行（Mac）", "console", "console", args=(Arg("cmd", "コマンド（60秒まで）", max_len=1000),))
async def _con_cmd(bot, a):
    return await _con_exec(bot, a["_who"], "⌨️ 自由なコマンド", a["cmd"],
                           shown=f"⌨️ 自由なコマンドを実行（{len(a['cmd'])}文字・本文は記録しない）")


# ================================================================ Mac の状態
@op("mac_health", "🖥 Mac の状態（電源・CPU・ディスク等）", "status")
async def _mac_health(bot, a):
    from discord_free import machealth
    found = await bot.mac_check()                 # 押したときに測り直す
    return machealth.report(bot.health, found, bool(bot.settings.get("health_paused")))


# ================================================================ プロスピ
# お客さんの引き継ぎ情報を見る操作は、台帳に載せない（Discord の管理者だけ・VPS には出さない）。
@op("psp_wait", "🎌 プロスピ作業待ち", "orders")
async def _psp_wait(bot, a):
    import time as t
    from discord_free import psp as P
    rows = await asyncio.to_thread(bot.free.recent_orders, None, 300)
    out = []
    for r in rows:
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        if r.get("product") != "psp" or res.get("product") != "psp" or not bot.psp_creds.get(res.get("ref", "")):
            continue
        when = t.strftime("%m/%d %H:%M", t.localtime(float(r.get("created") or 0)))
        out.append(f"・{when} {P.product_label(res.get('product_key', ''), int(res.get('laps') or 0))}"
                   + ("・エナジー有" if res.get("energy") else "") + f"（受付番号 `{res.get('ref')}`）")
    return "\n".join(out[:30]) or "作業待ちのプロスピ代行はありません。"


async def _psp_cred(bot, ref: str):
    c = await asyncio.to_thread(bot.psp_creds.get, ref)
    if not c:
        raise Fail("この受付番号は見つかりません（完了済みかもしれません）。")
    return c


@op("psp_start", "▶️ プロスピ：開始をお客さんにDM", "orders", "change", args=(Arg("ref", "受付番号", max_len=60),))
async def _psp_start(bot, a):
    from discord_free import psp as P
    c = await _psp_cred(bot, a["ref"])
    sent = await bot.dm(int(c["uid"]), P.started_text(c.get("product", ""), int(c.get("laps") or 0)))
    return "▶️ お客さんに開始の連絡を送りました。" if sent else "⚠️ お客さんがDMを閉じているため、連絡を送れませんでした。"


@op("psp_run", "▶️ プロスピ：エンジンで自動で回す", "orders", "change", args=(Arg("ref", "受付番号", max_len=60),))
async def _psp_run(bot, a):
    return await bot.psp_run_vroad(a["ref"])


@op("psp_stop", "⏹ プロスピ：周回を止める", "orders", "change", args=(Arg("ref", "受付番号", max_len=60),))
async def _psp_stop(bot, a):
    from discord_free import psp_engine
    return "⏹ 止めます（いまの試合が区切りまで行ったら終わります）。" if psp_engine.stop(a["ref"]) else "いま動いている周回はありません。"


@op("psp_done", "✅ プロスピ：完了にする（情報を消す）", "orders", "change", args=(Arg("ref", "受付番号", max_len=60),),
    refresh=("admin_psp",))
async def _psp_done(bot, a):
    import discord
    from discord_free import psp as P
    from discord_free import records

    lock = getattr(bot.psp_creds, "_completion_lock", None)
    if lock is None:
        lock = bot.psp_creds._completion_lock = asyncio.Lock()
    async with lock:   # 入れ物を共有するボットからも、同じ注文を二重に送らない。
        c = await _psp_cred(bot, a["ref"])
        product, laps, uid = c.get("product", ""), int(c.get("laps") or 0), int(c["uid"])
        attachment = a.get("_attachment")
        if attachment is not None or P.completion_attachment_required(getattr(bot, "settings", {}), product):
            error = P.completion_attachment_error(attachment)
            if error:
                raise Fail(error)
        file = None
        if attachment is not None:
            try:
                file = await attachment.to_file()
            except discord.HTTPException:
                raise Fail("添付ファイルを読み込めませんでした。もう一度付けてください。") from None
        try:
            key = "dc:" + a["ref"]
            text = P.done_text(product, laps)
            # 感想ボタンは納品 DM に同封し、実績用の注文内容は送信後に記録する。
            rv = await bot.optional_review_view(uid, key, "psp")
            if file is None:
                sent = await bot.dm(uid, text, rv)
            else:
                sent = await bot.dm_file(uid, text, file, rv)
                if not sent:
                    raise Fail("添付つきの完了DMを送れませんでした。お客さんのDM設定を確認して、もう一度お試しください。")
        finally:
            if file is not None:
                file.close()
        tail = "お客さんに完了DMを送りました。" if sent else "（お客さんがDMを閉じているため、完了DMは届いていません。）"
        if sent:
            try:
                await asyncio.to_thread(records.note_item, key, P.product_label(product, laps))
            except Exception as exc:  # noqa: BLE001  送信済みの注文は完了にして、誤って再送しない。
                log.error("psp completion review item save failed (%s)", type(exc).__name__)
                tail += "（感想用の注文内容は記録できませんでした。）"
        await asyncio.to_thread(bot.psp_creds.forget, a["ref"])
    return "✅ 完了にしました。預かっていた引き継ぎ情報を消しました。" + tail


@op("psp_stock", "📦 プロスピ在庫", "orders")
async def _psp_stock(bot, a):
    from discord_free import psp as P
    return P.stock_summary(await asyncio.to_thread(bot.psp_stock.items))


@op("psp_addstock", "🎁 リセマラ垢を在庫に追加", "orders", "change",
    args=(Arg("rank", "ランク・内容", max_len=40), Arg("price", "値段（円）", "int", lo=1, hi=1000000),
          Arg("note", "メモ（お客さんにも見えます）", required=False, max_len=120),
          Arg("trans_cd", "引き継ぎコード（英数字8文字）", max_len=8), Arg("password", "引き継ぎパスワード", max_len=64)),
    refresh=("psp", "admin_psp"))
async def _psp_addstock(bot, a):
    from discord_free import psp as P
    if a["price"] > P.ACCT_MAX_PRICE:
        raise Fail(f"値段は 1〜{P.ACCT_MAX_PRICE:,} の数字で入れてください。")
    if not P.TRANS_CD_RE.match(a["trans_cd"]):
        raise Fail("引き継ぎコードは英数字8文字です。")
    await asyncio.to_thread(bot.psp_stock.add, a["rank"], a.get("note") or "", int(a["price"]), a["trans_cd"], a["password"])
    from discord_free import xpromo
    if hasattr(bot, "x_shop_post"):
        await bot.x_shop_post("stock", xpromo.stock_text(f"⚾ プロスピ初期アカウント（{a['rank'] or '在庫'}）", int(a["price"]), bot.x_invite_url()))
    return f"✅ 在庫に追加しました：{a['rank'] or '垢'}（{int(a['price']):,}円）。パネルの「🎁 初期アカウント」からお客さんが買えます。"


@op("psp_bulk", "🏭 プロスピ：新規垢を量産して在庫へ", "orders", "change",
    args=(Arg("count", "作る数（1〜200）", "int", lo=1, hi=200), Arg("price", "在庫の値段（円）", "int", lo=1, hi=1000000),
          Arg("rank", "ランク・内容の表示（任意）", required=False, max_len=40),
          Arg("gap", "作成間隔の最小秒（任意・空欄で4）", required=False, max_len=3)),
    refresh=("psp", "admin_psp"))
async def _psp_bulk(bot, a):
    from discord_free import psp as P
    if int(a["price"]) > P.ACCT_MAX_PRICE:
        raise Fail(f"値段は 1〜{P.ACCT_MAX_PRICE:,} の数字で入れてください。")
    try:
        gap = float(a.get("gap") or 4)
    except (TypeError, ValueError):
        gap = 4.0
    return await bot.psp_bulk_create(int(a["count"]), int(a["price"]),
                                     rank=(a.get("rank") or "新規（チュートリアル済）"), gap=gap)


# ---- プロスピ（新エンジン psp2）の管理導線。引き継ぎ情報そのものは台帳に載せない
# （Discord の管理者だけのボタンで見る。旧 psp と同じ方針）。
@op("psp2_wait", "🎌 プロスピ（新）作業待ち", "orders")
async def _psp2_wait(bot, a):
    return await bot.psp2_wait_text()


@op("psp2_run", "▶️ プロスピ（新）：手動で再実行", "orders", "change",
    args=(Arg("ref", "受付番号", max_len=60),))
async def _psp2_run(bot, a):
    return await bot.psp2_manual_run(a["ref"])


@op("psp2_stop", "⏹ プロスピ（新）：ジョブを止める", "orders", "change",
    args=(Arg("ref", "受付番号", max_len=60),))
async def _psp2_stop(bot, a):
    return await bot.psp2_manual_stop(a["ref"])


# ---- ファンパレ代行の管理導線。連携情報そのものは台帳に載せない
# （Discord の管理者だけのボタンで見る。psp2 と同じ方針）。
@op("phanpara_install", "🌀 ファンパレ代行の注文チャンネルを作ってパネルを置く", "server", "change",
    args=(Arg("guild_id", "サーバーID（空なら本店）", required=False, max_len=25),))
async def _phanpara_install(bot, a):
    gid = str(a.get("guild_id") or "").strip()
    try:
        guild = bot.get_guild(int(gid)) if gid.isdigit() else await _guild(bot)
        if gid and not gid.isdigit():
            raise ValueError("サーバーID（数字）を入れてください。")
        return await bot.phanpara_install(guild)
    except ValueError as e:
        raise Fail(str(e)) from None


@op("phanpara_wait", "🌀 ファンパレ作業待ち", "orders")
async def _phanpara_wait(bot, a):
    return await bot.phanpara_wait_text()


@op("phanpara_run", "▶️ ファンパレ：手動で再実行", "orders", "change",
    args=(Arg("ref", "受付番号", max_len=60),))
async def _phanpara_run(bot, a):
    return await bot.phanpara_manual_run(a["ref"])


@op("phanpara_stock", "📦 ファンパレ石垢在庫", "orders")
async def _phanpara_stock(bot, a):
    return await bot.phanpara_stock_summary_text()


@op("phanpara_stock_resume", "▶️ ファンパレ：石垢生産を再開", "orders", "change",
    refresh=("phanpara", "admin_phanpara"))
async def _phanpara_stock_resume(bot, a):
    return await bot.phanpara_stock_resume()


@op("phanpara_stock_check", "🔄 ファンパレ：石垢の補充確認", "orders", "change",
    refresh=("phanpara", "admin_phanpara"))
async def _phanpara_stock_check(bot, a):
    return await bot.phanpara_stock_check()


@op("phanpara_stop", "⏹ ファンパレ：ジョブを止める", "orders", "change",
    args=(Arg("ref", "受付番号", max_len=60),))
async def _phanpara_stop(bot, a):
    return await bot.phanpara_manual_stop(a["ref"])


# ================================================================ PayPay のログイン（電話番号＋パスワード → SMS のリンク）・請求リンクの試し
def login_state_text(state: str) -> str:
    """ログインの流れのいまの段階を、次にすることと一緒に。"""
    from discord_free import paypay_login
    import payments
    flow = paypay_login.FLOW
    if state == "sms":
        return ("📩 PayPay から、その電話番号に SMS が届きます。SMS の中のリンクを長押ししてコピーし（開かなくてOK）、"
                "「SMS のリンクを入れる」から貼ってください（10分以内）。")
    if state == "done":
        bal = f"（残高 {flow.balance:,}円）" if isinstance(flow.balance, int) else ""
        return f"✅ PayPay に接続しました{bal}。" + ("受付はオンのままです。" if payments.paypay_billing()
                                                   else "お客さんに出すには、PayPay の受付をオンにしてください。")
    if state == "failed":
        return f"⚠️ {flow.message}\nもう一度ログインからやり直せます（お金は動きません）。"
    return "⏳ まだ処理中です。1分ほど待って、もう一度「ログインの状態」を見てください（続きから進めます）。"


@op("pp_login_state", "🔑 PayPay ログインの状態", "paypay")
async def _pp_login_state(bot, a):
    from discord_free import paypay_login
    flow = paypay_login.FLOW
    if flow.busy() and not flow.mine(""):
        return "いまは別の PayPay の接続の途中です。少し待ってから見てください。", {"state": "other"}
    if flow.state == "starting":
        return login_state_text(await flow.wait(120)), {"state": flow.state}
    return (login_state_text(flow.state) if flow.state in ("sms", "done", "failed") else "ログインは始まっていません。"), {"state": flow.state}


@op("pp_login_start", "🔑 PayPay に接続（ログイン）", "paypay", "change", vps_auth=True,
    args=(Arg("phone", "PayPay の電話番号", max_len=13), Arg("password", "PayPay のパスワード（保存しません）", max_len=256)),
    refresh=_panels_after_pp())
async def _pp_login_start(bot, a):
    from discord_free import paypay_login
    flow = paypay_login.FLOW
    # 2026-12-10：「🔀 操作する口座」で選んだ口座にログインする（前はいつもお店の口座＝持ち主の番号で入るとお店の口座が置き換わった）
    if not flow.start(paypay_login.clean_phone(a["phone"]), a["password"], a.get("_account") or ""):
        wait = flow.locked_minutes()
        if wait:
            raise Fail(f"パスワード違いが続いたので、あと約{wait}分は試せません（PayPay のアカウントがロックされないようにするためです）。")
        raise Fail("いまログインの途中です。SMS のリンクを入れるか、ログインをやめてからやり直してください。", {"state": flow.state})
    state = await flow.wait(150)
    return login_state_text(state), {"state": state}


@op("pp_login_sms", "📩 SMS のリンクを入れる", "paypay", "change", vps_auth=True,
    args=(Arg("link", "SMS に届いたリンク（まるごと）", max_len=600),), refresh=_panels_after_pp())
async def _pp_login_sms(bot, a):
    from discord_free import paypay_login
    if not paypay_login.link_ok(a["link"]):
        raise Fail("SMS のリンクの形ではないようです。数字のコードではなく、リンクをまるごと貼ってください。", {"state": "sms"})
    if not paypay_login.FLOW.give(a["link"], a.get("_account") or ""):   # いま選んでいる口座のログインだけ（ほかの口座のログインに入れない）
        raise Fail("期限が切れました。ログインからやり直してください。")
    state = await paypay_login.FLOW.wait(120)
    return login_state_text(state), {"state": state}


@op("pp_login_cancel", "✖ PayPay ログインをやめる", "paypay", "change")
async def _pp_login_cancel(bot, a):
    from discord_free import paypay_login
    paypay_login.FLOW.cancel(a.get("_account") or "")
    return "ログインをやめました。やり直すときはログインから。"


# ---- 連携用のウェブログイン（別クライアント・SMS は数字コード・decision を本人として通すため）
def web_diag_text() -> str:
    """直近のウェブログインの足あと（HTTP 状態・結果コード・メッセージだけ。秘密は含まない）。"""
    from discord_free import paypay_login
    try:
        diag = list(paypay_login._mint_module().LAST_WEB_DIAG)
    except Exception:  # noqa: BLE001
        diag = []
    if not diag:
        return "（診断の記録はまだありません。連携ログインを試すと、ここに各ステップの状態が残ります。）"
    lines = []
    for d in diag[-8:]:
        bits = [f"HTTP {d['http']}" if d.get("http") != "" else "", d.get("code") or "", d.get("msg") or ""]
        extra = ("・トークン取得" if d.get("token") else "") + ("・コード要求" if d.get("otp") else "")
        lines.append(f"・**{d['step']}**：" + " / ".join(b for b in bits if b) + extra)
    return "🧪 **連携ログインの足あと**（秘密は含みません）\n" + "\n".join(lines)


def web_login_text(state: str) -> str:
    from discord_free import paypay_login
    if state == "sms":
        return ("📩 PayPay から、その電話番号に **SMS（数字コード）** が届きます。その数字を「数字コードを入れる」から入れてください（10分以内）。\n"
                "-# ※ これは連携用の『ウェブ』ログインです。モバイルのログイン（リンク）とは別物です。")
    if state == "done":
        return "✅ 連携用のウェブログインができました。これで「🔗 外部サービスと連携」の承認が本人として通ります。"
    if state == "failed":
        return f"⚠️ {paypay_login.WEBFLOW.message}\nもう一度やり直せます（お金は動きません）。\n\n" + web_diag_text()
    return "⏳ まだ処理中です。少し待って、もう一度「連携ログインの状態」を見てください。"


@op("pp_weblogin_start", "🔑 連携用にウェブもログイン", "paypay", "change", vps_auth=True,
    args=(Arg("phone", "PayPay の電話番号", max_len=13), Arg("password", "PayPay のパスワード（保存しません）", max_len=256)))
async def _pp_weblogin_start(bot, a):
    _shop_account_only(a, "連携用のウェブログイン")
    from discord_free import paypay_login
    flow = paypay_login.WEBFLOW
    if not flow.start(paypay_login.clean_phone(a["phone"]), a["password"]):
        wait = flow.locked_minutes()
        if wait:
            raise Fail(f"パスワード違いが続いたので、あと約{wait}分は試せません。")
        raise Fail("いまログインの途中です。数字コードを入れるか、やめてからやり直してください。", {"state": flow.state})
    state = await flow.wait(120)
    return web_login_text(state), {"state": state}


@op("pp_weblogin_otp", "📩 数字コードを入れる", "paypay", "change", vps_auth=True,
    args=(Arg("code", "SMS に届いた数字コード", max_len=10),))
async def _pp_weblogin_otp(bot, a):
    _shop_account_only(a, "連携用のウェブログイン")
    from discord_free import paypay_login
    if not paypay_login.otp_ok(a["code"]):
        raise Fail("数字コードの形ではないようです（4〜8桁の数字）。SMS の数字を入れてください。", {"state": "sms"})
    if not paypay_login.WEBFLOW.give("".join(ch for ch in str(a["code"]) if ch.isdigit())):
        raise Fail("期限が切れました。連携ログインからやり直してください。")
    state = await paypay_login.WEBFLOW.wait(120)
    return web_login_text(state), {"state": state}


@op("pp_weblogin_cancel", "✖ 連携ログインをやめる", "paypay", "change")
async def _pp_weblogin_cancel(bot, a):
    _shop_account_only(a, "連携用のウェブログイン")
    from discord_free import paypay_login
    paypay_login.WEBFLOW.cancel()
    return "連携ログインをやめました。"


@op("pp_weblogin_state", "🔑 連携ログインの状態", "paypay")
async def _pp_weblogin_state(bot, a):
    from discord_free import paypay_login
    flow = paypay_login.WEBFLOW
    if flow.state == "starting":
        return web_login_text(await flow.wait(120)), {"state": flow.state}
    return (web_login_text(flow.state) if flow.state in ("sms", "done", "failed") else "連携ログインは始まっていません。"), {"state": flow.state}


@op("pp_weblogin_diag", "🧪 連携ログインの診断", "paypay")
async def _pp_weblogin_diag(bot, a):
    return web_diag_text()


# ---- 💳 Kyash のログイン（メール＋パスワード →（必要なら）確認リンク）。同期APIで速いので Flow は使わない
@op("ky_login_start", "💳 Kyash に接続（ログイン）", "status", "change", vps_auth=True,
    args=(Arg("email", "Kyash のメールアドレス", max_len=200), Arg("password", "Kyash のパスワード", max_len=256)))
async def _ky_login_start(bot, a):
    import kyash_gateway
    try:
        r = await asyncio.to_thread(kyash_gateway.begin_login, a["email"], a["password"])
    except kyash_gateway.PayPayError as exc:
        raise Fail(exc.message) from None
    if r.get("verify_required"):
        return ("📩 Kyash から確認のメール（または SMS）が届きます。その中の**確認リンク**を「📩 確認リンクを入れる」から、"
                "まるごと貼ってください（30分以内）。", {"state": "verify"})
    return ("✅ Kyash に接続しました。", {"state": "done"})


@op("ky_login_verify", "📩 Kyash の確認リンクを入れる", "status", "change", vps_auth=True,
    args=(Arg("link", "Kyash から届いた確認リンク", max_len=600),))
async def _ky_login_verify(bot, a):
    import kyash_gateway
    try:
        await asyncio.to_thread(kyash_gateway.finish_login, a["link"])
    except kyash_gateway.PayPayError as exc:
        raise Fail(exc.message, {"state": "verify"}) from None
    return ("✅ Kyash に接続しました。", {"state": "done"})


@op("ky_logout", "✖ Kyash の接続を切る", "status", "change")
async def _ky_logout(bot, a):
    import kyash_gateway
    await asyncio.to_thread(kyash_gateway.logout)
    return "💳 Kyash の接続を切りました（保存したトークンを消しました。端末とメールは残します）。"


@op("ky_status", "💳 Kyash の接続状態", "status")
async def _ky_status(bot, a):
    import kyash_gateway
    st = kyash_gateway.status()
    if st.get("verify_waiting"):
        return "💳 Kyash：確認リンク待ちです。「📩 確認リンクを入れる」から貼ってください。"
    if not st.get("connected"):
        return "💳 Kyash：未接続です。「💳 Kyash に接続（ログイン）」からログインしてください。"
    exp = st.get("expires_at") or 0
    import datetime
    when = datetime.datetime.fromtimestamp(exp).strftime("%m/%d %H:%M") if exp else "—"
    head = "✅ 接続あり" if st.get("ready") else "⚠️ 接続はあるが要確認"
    return (f"💳 Kyash：{head}（{st.get('user_name') or st.get('email') or '名前なし'}・トークン期限 {when}）"
            + (f"\n> {st['last_error']}" if st.get("last_error") else ""))


@op("pp_try_link", "🧪 請求リンクを作ってみる（お金は動かない）", "paypay", "change",
    args=(Arg("yen", "金額（円）", "int", lo=1, hi=100000),))
async def _pp_try_link(bot, a):
    import paypay_gateway
    try:
        res = await paypay_gateway.create_billing_link(int(a["yen"]))
    except paypay_gateway.PayPayError as exc:
        raise Fail(f"作れませんでした：{exc.message[:500]}") from None
    return (f"🧪 {int(a['yen']):,}円の請求リンクを作りました（お客さんに出るものと同じ形です）。\n{res['link']}\n"
            "払うと本当にお店に入金されます。試すだけなら、払わずに閉じてください（お金は動きません）。")


# ================================================================ 管理パネル・遠隔操作の非公開（2026-12-03 セキュリティ修正2）
@op("private_check", "🔐 管理パネルの非公開チェック", "server")
async def _private_check(bot, a):
    from discord_free import core
    kinds = set(core.ADMIN_KINDS) | {"console", "admin"}
    seen, lines = set(), []
    for _key, cid, _mid, kind in bot.panels.entries():
        if kind not in kinds or cid in seen:
            continue
        seen.add(cid)
        ch = bot.get_channel(cid)
        if ch is None:
            lines.append(f"・チャンネル {cid}：見つかりません")
            continue
        problems = bot.private_problems(ch)
        lines.append(f"・#{ch.name}：" + ("✅ 非公開（管理者とボットだけ）" if not problems else "⛔ " + "・".join(problems[:12])))
    allowed = (f"\n許可しているロール：{len(bot.settings.get('private_panel_roles') or [])}個　"
               f"許可しているボット：{len(bot.settings.get('private_panel_bots') or [])}個")
    return ("\n".join(lines) or "管理パネル・遠隔操作は、まだ置いていません。") + allowed


def _private_refresh():
    from discord_free import core
    return set(core.ADMIN_KINDS) | {"console"}


@op("private_viewers_set", "🔐 管理パネルを見てよいロール・ボット", "server", "change",
    args=(Arg("role", "ロールの ID（管理者だけが持つもの）", required=False, max_len=25),
          Arg("bot", "ボットの ID", required=False, max_len=25),
          Arg("state", "どうする", "choice", choices=(("allow", "✅ 許可する"), ("remove", "⛔ 外す")))),
    refresh=_private_refresh())
async def _private_viewers_set(bot, a):
    out = []
    for key, val, label in (("private_panel_roles", a.get("role"), "ロール"), ("private_panel_bots", a.get("bot"), "ボット")):
        if not val:
            continue
        if not str(val).isdigit():
            raise Fail(f"{label}の ID は数字で入れてください。")
        cur = [int(x) for x in bot.settings.get(key) or []]
        if a["state"] == "allow" and int(val) not in cur:
            cur.append(int(val))
        elif a["state"] == "remove":
            cur = [x for x in cur if x != int(val)]
        bot.settings.set(key, cur)
        out.append(f"{label} {val} を{'許可しました' if a['state'] == 'allow' else '外しました'}")
    if not out:
        raise Fail("ロールかボットを選んでください。")
    return "🔐 " + "・".join(out) + "。管理パネルの更新を、もう一度試します。"


# ================================================================ VPS の管理画面のターミナル（webterm.py）
@op("con_web_open", "🖥 ターミナルを開く（VPS の画面）", "console", "console",
    args=(Arg("rows", "行の数", "int", lo=5, hi=200, required=False), Arg("cols", "1行の文字数", "int", lo=20, hi=400, required=False)))
async def _con_web_open(bot, a):
    from discord_free import maclink, webterm
    if not maclink.ready():
        raise Fail("VPS とつなぐ設定（MAC_WATCH_URL・MAC_LINK_TOKEN）がありません。")
    sid = await asyncio.to_thread(webterm.open_session, int(a.get("rows") or 30), int(a.get("cols") or 100))
    await _con_notify(bot, a["_who"], "🖥 ターミナルを開いた（VPS の画面）")
    return f"🖥 ターミナルを開きました（ID {sid[:6]}）。VPS の管理画面の「🖥 ターミナル」に出ます。15分さわらなければ閉じます。"


@op("con_web_close", "⏹ ターミナルを閉じる（VPS の画面）", "console", "change")
async def _con_web_close(bot, a):
    from discord_free import webterm
    closed = await asyncio.to_thread(webterm.close_session)
    if closed:
        await _con_notify(bot, a["_who"], "⏹ ターミナルを閉じた（VPS の画面）")
    return "⏹ ターミナルを閉じました。" if closed else "開いているターミナルはありません。"



# ---------------------------------------------------------------- 🐦 X 自動化（xbot。Mac で動かす。中身は xbotmac.py）
def _xb():
    from discord_free import xbotmac
    return xbotmac


async def _xb_run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except ValueError as e:
        raise Fail(str(e)) from None


_XB_TOGGLES = (("paused", "⏸ 一時停止"), ("dry_run", "📝 下書きモード"), ("dm_enabled", "💬 DM自動返信"),
               ("dm_full_auto", "🤖 DM の全自動"), ("dm_accept_requests", "📨 リクエストの自動許可"), ("ai_reply", "🤖 AI返信"), ("ai_rewrite", "✍️ 宣伝文の言い換え"),
               ("mention_reply", "💬 リプライへの返事"), ("shadow_autopause", "🕵️ シャドウバンで自動停止"))


@op("xbot_status", "🐦 X自動化：状態", "status")
async def _xbot_status(bot, a):
    return await asyncio.to_thread(_xb().panel_text, bool(bot.settings.get("xbot_on")))


@op("xbot_toggle", "🐦 X自動化：切り替え（一時停止・下書き・DM返信・リクエスト）", "status", "change",
    args=(Arg("key", "項目", "choice", choices=_XB_TOGGLES), Arg("on", "オン／オフ", "choice", choices=(("on", "オン"), ("off", "オフ")))),
    refresh=("xbot",))
async def _xbot_toggle(bot, a):
    x = _xb()
    if not await asyncio.to_thread(x.installed):
        raise Fail("xbot はまだ Mac に移していません。")
    await _xb_run(x.set_flag, a["key"], a["on"] == "on")
    text = x.TOGGLES[a["key"]][0 if a["on"] == "on" else 1]
    if a["key"] == "dry_run" and a["on"] == "off":
        text += "：予約どおり、実際に投稿・返信します。"
    return f"✅ {text} にしました。"


@op("xbot_power", "🐦 X自動化：Mac で動かす／止める", "status", "change",
    args=(Arg("on", "動かす／止める", "choice", choices=(("on", "動かす"), ("off", "止める"))),), refresh=("xbot",))
async def _xbot_power(bot, a):
    x = _xb()
    if not await asyncio.to_thread(x.installed):
        raise Fail("xbot はまだ Mac に移していません。")
    bot.settings.set("xbot_on", a["on"] == "on")
    if a["on"] == "on":
        pid = await asyncio.to_thread(x.start_worker)
        return f"🟢 Mac で動かしました（番号 {pid}）。止まっても自動で起動し直します。"
    login = await asyncio.to_thread(x.worker_pid) and await asyncio.to_thread(x.login_busy)
    if await asyncio.to_thread(x.stop_worker):
        return "🔴 止めました（予約投稿・DM返信も止まります）。" + ("\nログインの作業の途中でした。次に動かしたら、ログインできているかを確かめてください。" if login else "")
    return (f"⚠️ 止めるよう伝えましたが、まだ動いています（{'ログインの作業の途中です' if login else '投稿の途中かもしれません'}）。区切りがついたら止まります。"
            f"{x.STALE_SEC // 60}分返事がないままなら、自動で強く止めます。")


@op("xbot_request", "🐦 X自動化：今すぐ確認（DM・ログイン・画面）", "status", "change",
    args=(Arg("action", "確認", "choice", choices=(("check_dm", "💬 DM"), ("dm_retry", "🔁 DM を 1 回だけ確かめる"),
                                                  ("x_retry", "🔁 X を 1 回だけ確かめる"), ("check_login", "🔑 ログイン"), ("snapshot", "📸 画面"),
                                                  ("check_mentions", "💬 リプライ"), ("shadow_check", "🕵️ シャドウバン"),
                                                  ("collect_stats", "📊 数字"), ("learn", "📈 学び"), ("check_profile", "🔗 プロフィールの招待"))),))
async def _xbot_request(bot, a):
    x = _xb()
    if not await asyncio.to_thread(x.worker_pid):
        raise Fail("常駐が止まっています（「🔌 動かす」で起動）。")
    await _xb_run(x.request, a["action"])
    return "⏳ 頼みました。1〜2分で結果が出ます（結果は「最近の記録」に出ます。止まった・要対応などは X自動化のチャンネルに届きます）。"


@op("xbot_posts", "🐦 X自動化：予約の一覧", "status")
async def _xbot_posts(bot, a):
    x = _xb()
    rows = await asyncio.to_thread(x.posts, 15)
    return "\n".join(x.post_text(p) for p in rows) or "予約はありません。"


@op("xbot_post_op", "🐦 X自動化：予約の取り消し・もう一度・削除", "status", "change",
    args=(Arg("ref", "予約の番号", "int", lo=1, hi=10**9),
          Arg("action", "どうする", "choice", choices=(("cancel", "⛔ 取り消す"), ("retry", "🔁 もう一度予約"), ("delete", "🗑 削除")))),
    refresh=("xbot",))
async def _xbot_post_op(bot, a):
    return "✅ " + await _xb_run(_xb().post_op, int(a["ref"]), a["action"])


@op("xbot_rules", "🐦 X自動化：DM の返信ルール", "status")
async def _xbot_rules(bot, a):
    x = _xb()
    rows = await asyncio.to_thread(x.rules)
    return "\n".join(x.rule_text(r) for r in rows) or "ルールはありません（「➕ ルール」で追加）。"


@op("xbot_rule_op", "🐦 X自動化：ルールのオン・オフ／削除", "status", "change",
    args=(Arg("ref", "ルールの番号", "int", lo=1, hi=10**9),
          Arg("action", "どうする", "choice", choices=(("toggle", "🔁 オン・オフ"), ("delete", "🗑 削除")))),
    refresh=("xbot",))
async def _xbot_rule_op(bot, a):
    return "✅ " + await _xb_run(_xb().rule_op, int(a["ref"]), a["action"])


@op("xbot_handoffs", "🐦 X自動化：要対応・自動では返していない DM", "status")
async def _xbot_handoffs(bot, a):
    x = _xb()
    rows = await asyncio.to_thread(x.open_items)
    return "\n".join((f"`#{r['key'][2:]}` " if r["key"][0] == "h" else "") + x.item_text(r) for r in rows) or "要対応・未対応の DM はありません。"


@op("xbot_handoff_done", "🐦 X自動化：要対応を対応済みに", "status", "change",
    args=(Arg("ref", "要対応の番号", "int", lo=1, hi=10**9),), refresh=("xbot",))
async def _xbot_handoff_done(bot, a):
    return "✅ " + await _xb_run(_xb().handoff_done, int(a["ref"]))


@op("boku_install", "👹 ボク殺3代行の注文チャンネルを作ってパネルを置く", "server", "change")
async def _boku_install(bot, a):
    try:
        return await bot.boku_install(await _guild(bot))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("guide_install", "📖 利用方法のチャンネルを「はじめに」に作ってパネルを置く", "server", "change")
async def _guide_install(bot, a):
    try:
        return await bot.guide_install(await _guild(bot))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("muse_install", "🤝 Muse の連絡口（muse-bridge）を取ってきて、専用チャンネルにパネルを置く", "server", "change")
async def _muse_install(bot, a):
    try:
        return await bot.muse_install(await _guild(bot))
    except Exception as e:  # noqa: BLE001
        raise Fail(f"できませんでした：{e}") from None


@op("muse_power", "🤝 Muse の連絡口を動かす／止める", "server", "change",
    args=(Arg("on", "動かす／止める", "choice", choices=(("on", "動かす"), ("off", "止める"))),), refresh=("muse",))
async def _muse_power(bot, a):
    bot.settings.set("muse_on", a["on"] == "on")
    return ("🟢 Muse の連絡口を動かしました（1分ごとに muse-bridge を見ます）。" if a["on"] == "on"
            else "🔴 Muse の連絡口を止めました（お願いは取り込みません。承認待ちのカードは押せます）。")


@op("muse_free_on", "🔓 Muse の承認なしモードを入れる", "server", "console", refresh=("muse",))
async def _muse_free_on(bot, a):
    # 2026-12-08 オーナーの指示：Muse に Mac を直接操作させる。入れると、コマンド・変える操作・反映を承認カードなしで実行する。
    # 入れるのは遠隔操作と同じ二段構え（暗証番号＋6桁）。切るのはいつでも（muse_free_off）。
    bot.settings.set("muse_free", True)
    return "🔓 Muse の承認なしモードを入れました。Mac のコマンド・変える操作・反映を、承認なしですぐ実行します（実行したことは「🤝｜muse」に流れます）。"


@op("muse_free_off", "🔒 Muse の承認なしモードを切る", "server", "change", refresh=("muse",))
async def _muse_free_off(bot, a):
    bot.settings.set("muse_free", False)
    return "🔒 承認なしモードを切りました。これまで通り承認カードを出します。"


@op("muse_ssh_on", "🔑 Muse の SSH の入口を開く", "server", "console", refresh=("muse",))
async def _muse_ssh_on(bot, a):
    # 2026-12-08 オーナーの指示：Muse が Mac の Claude のように直接 Mac に入って操作できるように（discord_free/musessh.py）
    from discord_free import musessh
    bot.settings.set("muse_ssh_on", True)
    await asyncio.to_thread(musessh.start)
    n = len(await asyncio.to_thread(musessh.keys))
    return ("🔑 SSH の入口を開きました（Tor の秘密のアドレス経由・鍵でしか入れない）。"
            + (f"登録した鍵：{n}個。" if n else "まだ鍵がありません。Muse の `register_ssh_key` の承認カードで登録してください。")
            + "\n入ってきたら「🤝｜muse」に知らせます。")


@op("muse_ssh_off", "🔒 Muse の SSH の入口を閉じる（入っている接続も切る）", "server", "change", refresh=("muse",))
async def _muse_ssh_off(bot, a):
    from discord_free import musessh
    bot.settings.set("muse_ssh_on", False)
    await asyncio.to_thread(musessh.stop)
    return "🔒 SSH の入口を閉じました（入っていた接続も切りました）。鍵は残しています。"


@op("muse_ssh_keys_clear", "🗑 Muse の SSH の鍵をすべて消す", "server", "change", refresh=("muse",))
async def _muse_ssh_keys_clear(bot, a):
    from discord_free import musessh
    return await asyncio.to_thread(musessh.clear_keys)


@op("files_install", "📁 Mac のファイルの専用チャンネルを作ってパネルを置く", "server", "change")
async def _files_install(bot, a):
    try:
        return await bot.files_install(await _guild(bot))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("xbot_install", "🐦 X自動化：専用のチャンネルを作ってパネルを置く", "server", "change")
async def _xbot_install(bot, a):
    try:
        return await bot.xbot_install(await _guild(bot))
    except ValueError as e:
        raise Fail(str(e)) from None


@op("xbot_hold_clear", "🐦 X自動化：止めていた投稿を再開", "status", "change", refresh=("xbot",))
async def _xbot_hold_clear(bot, a):
    return await _xb_run(_xb().hold_clear)


@op("xbot_shop", "🐦 X自動化：お店の自動投稿のオン・オフ", "status", "change",
    args=(Arg("key", "種類", "choice", choices=(("news", "📢 お知らせ"), ("stock", "🎁 入荷"), ("review", "⭐ 実績"),
                                              ("pause", "⏸ 受付の停止・再開"), ("coupon", "🎟 クーポンの告知"))),
          Arg("on", "オン／オフ", "choice", choices=(("on", "オン"), ("off", "オフ")))), refresh=("xbot",))
async def _xbot_shop(bot, a):
    await _xb_run(_xb().set_shop, a["key"], a["on"] == "on")
    return f"✅ お店の自動投稿（{_xb().SHOP_JA[a['key']]}）を{'オン' if a['on'] == 'on' else 'オフ'}にしました。"


@op("xbot_insights", "🐦 X自動化：学び・よく見られた投稿", "status")
async def _xbot_insights(bot, a):
    return await asyncio.to_thread(_xb().insights_text)


@op("xbot_coupon_new", "🎟 X限定クーポンを作る（5%引き・共通コード）", "status", "change",
    args=(Arg("days", "使える日数（1〜365）", "int", lo=1, hi=365),), refresh=("xbot",))
async def _xbot_coupon_new(bot, a):
    from discord_free import xpromo
    c = xpromo.coupon_create(bot.settings, int(a["days"]))
    try:
        await bot.x_invite_make(await _guild(bot))   # 告知にリンクを付けるため
    except Exception:  # noqa: BLE001
        pass
    await bot.x_shop_post("coupon", xpromo.coupon_post_text(c, bot.x_invite_url()))
    on = await asyncio.to_thread(_xb().shop_on, "coupon")
    return (f"🎟 X限定クーポンを作りました：**`{c['code']}`**（{xpromo.PCT}%引き・1人1回・{int(a['days'])}日）\n"
            + ("X に告知を投稿します（1分以内）。" if on else "X への告知はオフです（「⚙️ 設定」でオン）。")
            + "\nお客さんが Discord の「🎟 クーポンを使う」にこのコードを入れると、その人専用の5%引きクーポンに引き換わります。")


@op("xbot_coupon_stop", "🎟 X限定クーポンを止める", "status", "change", refresh=("xbot",))
async def _xbot_coupon_stop(bot, a):
    from discord_free import xpromo
    c = xpromo.coupon_stop(bot.settings)
    return f"⛔ X限定クーポン `{c.get('code') or '—'}` の受付を止めました（もう引き換えた人の分は、そのまま使えます）。"


@op("xbot_promo_status", "🎟 X限定クーポン・招待リンクの状況", "status")
async def _xbot_promo_status(bot, a):
    import datetime
    from discord_free import xpromo
    st = await asyncio.to_thread(xpromo.coupon_stats, bot.settings)
    uses = await bot.x_invite_uses(await _guild(bot))
    url = bot.x_invite_url()
    until = (datetime.datetime.fromtimestamp(float(st["until"]), datetime.timezone(datetime.timedelta(hours=9))).strftime("%m/%d")
             if st.get("until") else "—")
    return ("**🎟 X限定クーポン**\n" + (f"コード `{st['code']}`（{'受付中' if st['on'] else '止めています'}・{until}まで）\n"
                                       f"引き換えた人 **{st['claims']}人**・使われた **{st['used']}回**" if st.get("code") else "まだありません")
            + "\n\n**🔗 X限定の招待リンク**\n" + (f"{url}\nX限定リンクから入った人（いま X に出ているリンクが別なら、その分は入りません）：**{uses if uses is not None else '—'}人**" if url else "まだありません"))


@op("xbot_invite", "🔗 X限定の招待リンクを作る", "status", "change")
async def _xbot_invite(bot, a):
    try:
        cur = await bot.x_invite_make(await _guild(bot))
    except ValueError as e:
        raise Fail(str(e)) from None
    return f"🔗 X限定の招待リンク：{cur['url']}\nX のプロフィールや投稿に貼ってください。お店の自動投稿にも付けます。"


@op("xbot_events", "🐦 X自動化：最近の記録", "status")
async def _xbot_events(bot, a):
    x = _xb()
    return await asyncio.to_thread(x.history_text)

_harden()   # すべての登録が済んでから（このファイルの最後）
