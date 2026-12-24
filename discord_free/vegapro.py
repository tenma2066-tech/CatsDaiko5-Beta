"""🤝 VEGA Pro — ほかの人のサーバーに貸し出す、代行の自販機ボット（2026-12-09）。

- 別の Discord ボット（トークン `VEGA_PRO_TOKEN`）。TN SHOP のボットと**同じプロセス・同じイベントループ**で動き、
  代行（にゃんこ・ツムツム・ぷにぷに）の画面・注文・支払い・実行は TN SHOP と同じものを使う（FreeBot を引き継ぐ）。
- お金：お客さんの支払いはすべてお店（オーナー）の Kyash / PayPay に入る。基本料金はお店のもの。
  提携サーバーが決めた「上乗せ」（ゲームごとに % と 円）だけがそのサーバーの取り分。上乗せは app.py の _place_order が計算し、
  注文に vp（サーバーID）・vp_markup を残す。取り分は完了した注文で確定し、未受け取りが PAYOUT_MIN（1,000円）以上になると
  持ち主が出金を申請できる → TN SHOP 側にボタンつきで届く → オーナーが手で送金して「✅ 送金済み」（送金そのものは自動にしない）。
- 導入の流れ：ボットを入れる → あいさつと「🚀 はじめる」 → サーバーの管理者が申し込む → TN SHOP 側に「✅ 承認して設定」
  → 承認するとカテゴリ「🛒 VEGA Pro」に、ゲームごとのパネル・代行実績・持ち主だけの管理メニューのチャンネルを自動で作る。
- 持ち主の管理メニュー（AdminPanel）：💹 取り分・出金／⚙️ 上乗せ／📊 売上／🧩 チャンネル・パネルを直す／⏯ 受付を止める・再開。
- お客さんへの DM（開始・完了・失敗・画像認証）は、提携サーバーの注文だけこのボットが送る（TN SHOP のボットは送らない）。
- オーナー：TN SHOP 側の `/vegapro`（一覧・申し込み・出金申請）と、提携サーバーの中での `/vp-partner`。
くわしくは docs/VEGA_PRO.md。
"""
from __future__ import annotations

import asyncio
import dataclasses
import io
import logging
import os
import time
import unicodedata

import discord
from discord import app_commands

import vegapro_store
from discord_free import bot as B
from discord_free import core, qa, qubena, records, watch

log = logging.getLogger("discord_free.vegapro")

NAME = "VEGA Pro"
NOT_PARTNER = (f"このサーバーでは、まだ {NAME} の代行を受け付けていません。\n"
               "-# サーバーの管理者の方へ：提携の登録が必要です。")
DENIED = "この操作は、このサーバーの提携の持ち主（またはお店の管理者）だけができます。"
# 管理メニューのボタン → 押せる人（owner＝TN SHOP の管理者・partner＝このサーバーの持ち主・staff＝持ち主が決めたスタッフ）
PERMS = {"earn": ("owner", "partner"), "markup": ("owner", "partner"), "plan": ("owner", "partner"), "games": ("owner", "partner"),
         "staff": ("owner", "partner"), "withdraw": ("partner",),
         "sales": ("owner", "partner", "staff"), "coupon": ("owner", "partner", "staff"), "look": ("owner", "partner", "staff"),
         "repair": ("owner", "partner", "staff"), "toggle": ("owner", "partner", "staff"), "owner": ("owner",),
         "statement": ("owner", "partner"), "audit": ("owner", "partner"), "refund": ("owner", "partner"),
         "block": ("owner", "partner", "staff"), "close": ("partner",), "autopay": ("partner",), "ai": ("owner", "partner"),
         "guide": ("owner", "partner", "staff"), "joinlog": ("owner", "partner"), "pp": ("owner", "partner")}
ACTION_JA = {"markup": "上乗せ", "staff": "スタッフ", "coupon": "クーポンを作る", "coupon_del": "クーポンを消す", "look": "パネルの見た目",
             "games": "売るもの", "toggle": "受付の停止・再開", "plan": "契約", "suspend": "TN SHOP の停止", "withdraw": "出金の申請",
             "payout": "出金", "fee": "契約料", "autopay": "自動更新", "refund": "返金の依頼", "block": "ブロック", "close": "解約",
             "unblock": "ブロック解除", "ai": "AI の自動返信", "pp": "PayPay の接続"}
WHO = {"owner": "TN SHOP の管理者", "partner": "このサーバーの持ち主", "staff": "スタッフ"}


def denied_text(action: str, role: str | None) -> str:
    who = "・".join(WHO[r] for r in PERMS.get(action, ("owner", "partner")))
    return f"⛔ この操作は **{who}** だけができます（あなた：{vegapro_store.ROLES.get(role, '権限なし')}）。"
WATCH_EVERY = 20


CURRENT: dict = {"pro": None}   # 動いている VEGA Pro（TN SHOP 側のボタンから、提携サーバーの操作をするため）
CATEGORY = "🛒 VEGA Pro"
GAME_CH = {"nyanko": "🐱｜にゃんこ代行", "tsum": "🟢｜ツムツム代行", "puni": "👻｜ぷにぷに代行",
           "psp": "⚾｜プロスピ代行", "boku": "👹｜ボク殺3代行"}
LABELS = {**core.GAME_LABELS, "psp": "⚾ プロスピA", "boku": "👹 ボク殺3"}   # 上乗せ・売るものの単位の名前
NOT_SELLING = "このサーバーでは、いまこの代行を扱っていません。"
GAME_CHOICES = [app_commands.Choice(name=LABELS[g], value=g) for g in vegapro_store.KEYS]
RECORDS_CH = "📜｜代行実績"
JOINLOG_CH = "📥｜入退室ログ"   # 2026-12-09 入退室ログ（入った・抜けたを流す。みんな読める・書き込みは不可）
ADMIN_CH = "🔒｜vega-pro管理"
BLOCKED_TEXT = "🚫 このアカウントでは VEGA Pro を使えません。"


def token() -> str:
    return (os.environ.get("VEGA_PRO_TOKEN") or "").strip()


def markup_line(rule: dict | None) -> str:
    r = rule or {}
    pct, yen = int(r.get("pct") or 0), int(r.get("yen") or 0)
    if not pct and not yen:
        return "なし"
    parts = [x for x in ((f"{pct}%" if pct else ""), (f"{yen:,}円" if yen else "")) if x]
    return "".join(parts[:1] + [("" if x.startswith("-") else "＋") + x for x in parts[1:]])   # 値下げ（マイナス）は「-」で表す


def parse_rule(text: str, free: bool = False) -> tuple[int, int]:
    """「10%+50」「10%」「50円」「50」「なし」「0」 → (割合, 円)。読めなければ ValueError。
    free=True（買い切り直結のメニュー・2026-12-10）は値下げ「-20%」「-100円」「10%-50」や大きな値もよい。"""
    import re
    t = unicodedata.normalize("NFKC", str(text or "")).replace(" ", "").replace(",", "").replace("円", "").replace("＋", "+").replace("ー", "-").replace("−", "-")
    if t in ("", "0", "なし", "無し"):
        return 0, 0
    terms = re.findall(r"[+-]?\d+%?", t)
    if not terms or "".join(terms) != t.lstrip("+") and "".join(terms) != t:
        raise ValueError(t)
    pct = yen = 0
    for part in terms:
        if part.endswith("%"):
            pct += int(part[:-1])
        else:
            yen += int(part)
    lo_p, hi_p = vegapro_store.FREE_PCT if free else (0, vegapro_store.PCT_MAX)
    lo_y, hi_y = vegapro_store.FREE_YEN if free else (0, vegapro_store.YEN_MAX)
    if not (lo_p <= pct <= hi_p and lo_y <= yen <= hi_y):
        raise ValueError("max")
    return pct, yen


def status_text(p: dict, earn: dict) -> str:
    lines = [f"## 🤝 {NAME}｜{p.get('name') or 'このサーバー'}",
             f"状態：{'🟢 受付中' if p.get('active') else '⏸ お休み'}　持ち主：<@{int(p.get('owner') or 0)}>",
             vegapro_store.contract_text(p),
             *([f"⛔ **TN SHOP が受付を止めています**：{(p.get('suspended') or {}).get('why') or '理由は TN SHOP にお問い合わせください'}"]
               if p.get("suspended") else []),
             f"スタッフ：{'・'.join(f'<@{u}>' for u in p.get('staff') or []) or 'なし'}"
             f"　🤖 お問い合わせの AI 返信：{'オフ' if p.get('ticket_ai') is False else 'オン'}",
             vegapro_store.contract_text(p),
             "**上乗せ（1件あたり・割引のあとに足します）**"
             + {0: "　⚠️ 🆓 無料プランでは足されません", None: ""}.get(vegapro_store.markup_cap(p), f"　（➕ Plus：1件 {vegapro_store.markup_cap(p) or 0:,}円まで）")]
    sell = vegapro_store.selling(p)
    for g in vegapro_store.KEYS:
        lines.append(f"・{LABELS[g]}：{markup_line((p.get('markup') or {}).get(g)) if g in sell else '（扱わない）'}")
    ch = int(p.get("records_channel") or 0)
    lines.append(f"実績チャンネル：{f'<#{ch}>' if ch else '未設定'}")
    lines.append(earn_text(earn))
    return "\n".join(lines)


def earn_text(earn: dict) -> str:
    low = earn.get("payout_min", vegapro_store.PAYOUT_MIN)
    out = [f"**💹 取り分**：未受け取り **{earn['due']:,}円**"
           + (f"（出金は {low:,}円 から）" if low is not None else "（🆓 無料プランは取り分なし・Plus／Max／買い切りで上乗せできます）")
           + ("\n⚠️ マイナス分（サーバークーポンの値引き・お渡し後の返金）は、これからの取り分から差し引きます。" if earn["due"] < 0 else ""),
           f"-# 確定 {earn['total']:,}円（{earn['count']}件）・確定待ち {earn.get('waiting', 0):,}円・受け取り済み {earn['paid_out']:,}円"
           + (f"・紹介の報酬 {earn['referral']:,}円" if earn.get("referral") else "")]
    if earn.get("request"):
        out.append(f"⏳ 出金の申請中：{int(earn['request']['yen']):,}円（お店の送金待ち）")
    return "\n".join(out)


def sales_text(G, guild_id) -> str:
    now = time.time()
    rows = []
    for label, days in (("今日", 1), ("7日間", 7), ("30日間", 30)):
        s = vegapro_store.sales(G, guild_id, now - days * 86400)
        rows.append(f"**{label}**：{s['orders']}件・売上 {s['yen']:,}円（うち取り分 {s['markup']:,}円）")
    return "## 📊 このサーバーの売上\n" + "\n".join(rows) + "\n-# 支払い済み以降の注文を数えています（取り分の確定は完了したとき）。"


def record_embed(r: dict) -> discord.Embed:
    """実績チャンネルに流す1件（内容と値段だけ。お客さんの名前・入力は出さない）。"""
    key = order_key(r)
    e = discord.Embed(title=f"✅ {LABELS.get(key, '代行')} 完了", color=0x57F287,
                      description=str(r.get("summary") or "")[:300] or "代行")
    e.add_field(name="お値段", value=f"{int(r.get('amount') or 0):,}円")
    e.set_footer(text=NAME)
    return e


def order_key(r: dict) -> str:
    """注文 → 上乗せ・売るものの単位（nyanko / tsum / puni / psp / boku）。"""
    prod = r.get("product")
    if prod:
        return vegapro_store.PRODUCT_KEY.get(str(prod), str(prod))
    return B.order_game(r) or "nyanko"


def panel_for(key: str, pay: bool, shop: str = "") -> tuple[str, discord.ui.View]:
    """提携サーバーに置くパネル（文と、押すボタン）。先頭にお店の名前。"""
    head = f"### 🛒 {shop}\n" if shop else ""
    note = "\n-# 値段は基本料金です。このサーバーの手数料を足した合計は、確認の画面で出ます。"
    if key == "psp":
        return head + B.psp2_mod.panel_text() + note, B.Psp2Panel()
    if key == "boku":
        return head + B.boku_mod.panel_text() + note, B.BokuPanel()
    return head + B.panel_text(key, pay) + note, B.panel_view(key)


def panel_message(key: str, pay: bool, p: dict) -> tuple[str, discord.Embed | None, discord.ui.View]:
    """置くパネル：持ち主が見た目を決めていれば埋め込み（見出し・説明・画像・色）、無ければいつもの文。"""
    text, view = panel_for(key, pay, p.get("name") or "")
    stop = stop_reason(key, p)
    head = f"# ⏸ ただいま受付を停止しています\n-# {stop}\n" if stop else ""   # 止めているあいだは先頭に大きく出す（見た目を変えたパネルにも）
    look = (p.get("looks") or {}).get(key) or {}
    if not any(look.get(k) for k in ("title", "desc", "image", "thumb")) and look.get("color") is None:
        return head + text, None, view
    body = text.split("\n", 1)[-1] if p.get("name") else text   # お店の名前の行は content に出すので、説明からは外す
    e = discord.Embed(title=(look.get("title") or LABELS[key] + " 代行")[:256],
                      description=(look.get("desc") or body)[:4000],
                      color=int(look["color"]) if look.get("color") is not None else 0x5865F2)
    if look.get("image"):
        e.set_image(url=look["image"])
    if look.get("thumb"):
        e.set_thumbnail(url=look["thumb"])
    e.set_footer(text="値段は基本料金です。このサーバーの手数料を足した合計は、確認の画面で出ます。")
    return head + (f"### 🛒 {p['name']}" if p.get("name") else ""), e, view


def stop_reason(key: str, p: dict) -> str:
    """そのパネルの受付が止まっている理由（止まっていなければ空）。TN SHOP の一時停止・持ち主のお休み・TN SHOP の停止・契約切れ・扱わない。"""
    if p.get("suspended"):
        return "お店の都合で止めています。"
    if not p.get("active"):
        return "サーバーの管理者がお休みにしています。"
    if not vegapro_store.contract_ok(p):
        return "準備中です。"
    if key not in vegapro_store.selling(p):
        return "このサーバーでは扱っていません。"
    if B.admin_ops.paused_shop({"psp": "psp2"}.get(key, key)):
        return B.admin_ops.paused_message() or "一時停止中です。再開までお待ちください。"
    return ""


def welcome_text() -> str:
    return (f"## 👋 {NAME} を入れていただき、ありがとうございます\n"
            "このボットで、にゃんこ・ツムツム・ぷにぷに・プロスピA・ボク殺3の**代行の自販機**をこのサーバーに置けます。\n"
            "・注文・支払い・実行はすべて自動（お客さんにしか見えない画面で進みます）\n"
            "・**導入は無料**。有料プラン（Plus・Max・買い切り）なら**上乗せ**を決めて、その分をこのサーバーの取り分にできます\n"
            + vegapro_store.plans_text() + "\n"
            "**サーバーの管理者の方**は、下の「🚀 はじめる」から申し込んでください（お店の確認のあと、チャンネルとパネルを自動で作ります）。")


def can_manage(member) -> bool:
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and (perms.manage_guild or perms.administrator))


async def owner_post(main, text: str, view: discord.ui.View | None = None) -> bool:
    """TN SHOP 側のオーナーに、ボタンつきで知らせる（通知チャンネル。無ければオーナーに DM）。"""
    cid = int(main.settings.get("notify_channel") or 0)
    kw = {"view": view} if view else {}
    if cid:
        try:
            ch = main.get_channel(cid) or await main.fetch_channel(cid)
            await ch.send(text[:1900], allowed_mentions=discord.AllowedMentions.none(), **kw)
            return True
        except discord.HTTPException:
            log.warning("vegapro: owner post failed")
    sent = False
    for uid in main.cfg.owners:
        sent = await main.dm(int(uid), text[:1900], view) or sent
    return sent


# ---------------------------------------------------------------- ボタン・フォーム
class ApplyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vp:apply"):
    """導入したサーバーの「🚀 はじめる」（管理者が申し込む／登録済みなら管理メニューを出す）。"""

    def __init__(self):
        super().__init__(discord.ui.Button(label="🚀 はじめる", style=discord.ButtonStyle.success, custom_id="vp:apply"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, ia: discord.Interaction):
        await ia.client.start_flow(ia)


class ApplyModal(discord.ui.Modal, title=f"{NAME} の申し込み"):
    shop = discord.ui.TextInput(label="お店の名前（パネル・実績に出ます）", max_length=40)
    note = discord.ui.TextInput(label="ひとこと（任意）", style=discord.TextStyle.paragraph, required=False, max_length=200)
    ref = discord.ui.TextInput(label="紹介コード（任意・REF-……）", required=False, max_length=12)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.submit_application(ia, str(self.shop.value), str(self.note.value or ""), str(self.ref.value or ""))


class DecideButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vpd:(?P<a>ok|no):(?P<g>[0-9]{15,22})"):
    """（TN SHOP 側）導入の申し込みを承認・見送り。オーナーだけ。"""

    def __init__(self, action: str, gid: str):
        super().__init__(discord.ui.Button(label="✅ 承認して設定" if action == "ok" else "❌ 見送り",
                                           style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.secondary,
                                           custom_id=f"vpd:{action}:{gid}"))
        self.action, self.gid = action, gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], match["g"])

    async def callback(self, ia: discord.Interaction):
        await decide_application(ia, self.gid, self.action == "ok")


class PayoutButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vpp:(?P<a>ok|no):(?P<g>[0-9]{15,22}):(?P<r>[0-9a-f]{8})"):
    """（TN SHOP 側）出金の申請：送金したら「送金済み」／取り消し。オーナーだけ。"""

    def __init__(self, action: str, gid: str, rid: str):
        super().__init__(discord.ui.Button(label="✅ 送金済みにする" if action == "ok" else "↩️ 取り消し",
                                           style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.secondary,
                                           custom_id=f"vpp:{action}:{gid}:{rid}"))
        self.action, self.gid, self.rid = action, gid, rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], match["g"], match["r"])

    async def callback(self, ia: discord.Interaction):
        await decide_payout(ia, self.gid, self.rid, self.action == "ok")


def decide_view(gid) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(DecideButton("ok", str(gid)))
    v.add_item(DecideButton("no", str(gid)))
    return v


def payout_view(gid, rid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(PayoutButton("ok", str(gid), rid))
    v.add_item(PayoutButton("no", str(gid), rid))
    return v


async def approve_core(pro, gid: str, app_: dict) -> str:
    """申し込みを承認して設定する（オーナーの ✅ と、自動承認の両方から）。戻り値は設定の結果の文。"""
    store = vegapro_store.store()
    store.add(gid, int(app_["applicant"]), app_["name"])
    ref = str(app_.get("referrer") or "")
    refp = store.get(ref) if ref else None
    if refp and int(refp.get("owner") or 0) != int(app_["applicant"]):   # 自分で自分のサーバーを紹介しても報酬は出さない
        store.set_referrer(gid, ref)   # 紹介した側に、この先の注文から報酬
    if app_.get("agreed"):
        store.set_flag(gid, "agreed_at", float(app_.get("at") or time.time()))
    text = "（VEGA Pro が動いていないため、チャンネルは作れませんでした）"
    if pro:
        guild = pro.get_guild(int(gid))
        text = await pro.auto_setup(guild) if guild else "（ボットがそのサーバーにいません）"
        await pro.sync_guild(int(gid))
        await pro.dm(int(app_["applicant"]), f"🎉 **{NAME} の申し込みが承認されました**（{app_['name']}）\n{text}\n"
                                             "-# まずは管理メニューの「📖 はじめかた」をどうぞ。")
    return text


def auto_approve_on(main) -> bool:
    """申し込みを自動で承認するか（2026-12-09 オーナー「他の人が入れてもすぐ動くように」・既定オン）。
    最初は 🆓 無料プラン（上乗せ・取り分なし）なので、承認を待たずに始めても TN SHOP の損にならない。止めるのは設定 vp_auto_approve=False。"""
    return main.settings.get("vp_auto_approve") is not False


async def decide_application(ia: discord.Interaction, gid: str, ok: bool) -> None:
    if ia.user.id not in ia.client.cfg.owners:
        return await ia.response.send_message(B.DENIED, ephemeral=True)
    store = vegapro_store.store()
    app_ = store.application(gid)
    if not app_:
        return await ia.response.send_message("この申し込みは、もう処理済みです。", ephemeral=True)
    await ia.response.defer(ephemeral=True, thinking=True)
    pro = CURRENT.get("pro")
    store.drop_application(gid)
    if ok and store.get(gid):   # もう登録されている（別の経路で登録済み）→ 持ち主を入れかえない
        return await _done_buttons(ia, "このサーバーは、もう登録されています（申し込みは片づけました）。")
    if not ok:
        if pro:
            await pro.dm(int(app_["applicant"]), f"🙇 {NAME} の申し込み（{app_['name']}）は、今回は見送りになりました。")
        await _done_buttons(ia, f"❌ 見送りました（{app_['name']}）。")
        return
    text = await approve_core(pro, gid, app_)
    quote = vegapro_store.fee_quote(vegapro_store.KEYS)
    await _done_buttons(ia, f"✅ 承認しました（{app_['name']}）\n{text}\n"
                            f"-# 契約はいま「無料」です。そのサーバーで `/vp-partner` の「契約：月額／買い切り」で決められます（買い切りの目安 {quote:,}円・月額の目安 {vegapro_store.RENT_DEFAULT:,}円）。")


async def decide_payout(ia: discord.Interaction, gid: str, rid: str, ok: bool) -> None:
    if ia.user.id not in ia.client.cfg.owners:
        return await ia.response.send_message(B.DENIED, ephemeral=True)
    await ia.response.defer(ephemeral=True, thinking=True)
    req = vegapro_store.store().settle_payout(gid, rid, ok)
    if req:
        vegapro_store.store().audit(gid, ia.user.id, "owner", "payout", f"{'送金済み' if ok else '取り消し'} {int(req['yen']):,}円")
    if not req:
        return await ia.followup.send("この申請は、もう処理済みです。", ephemeral=True)
    p = vegapro_store.store().get(gid) or {}
    pro = CURRENT.get("pro")
    if pro:
        msg = (f"💸 **出金 {int(req['yen']):,}円 を送金しました**（受け取り先：{req['dest']}）。ご確認ください。" if ok else
               f"↩️ 出金の申請（{int(req['yen']):,}円）は取り消しになりました。内容を確かめて、もう一度申請してください。")
        await pro.dm(int(req["by"]), f"{NAME}｜{p.get('name') or ''}\n{msg}")
    await _done_buttons(ia, f"{'✅ 送金済みにしました' if ok else '↩️ 取り消しました'}（{p.get('name') or gid}・{int(req['yen']):,}円）")


async def _done_buttons(ia: discord.Interaction, text: str) -> None:
    """押したメッセージのボタンを消して、結果を書き足す。"""
    try:
        if ia.message:
            await ia.message.edit(content=(ia.message.content or "")[:1500] + "\n" + text, view=None)
    except discord.HTTPException:
        pass
    await ia.followup.send(text[:1900], ephemeral=True)


# ---------------------------------------------------------------- 📖 はじめかた（導入した人向けのチュートリアル・2026-12-09）
GUIDE_PAGES = (
    ("👋 ようこそ VEGA Pro へ",
     "このボットで、あなたのサーバーに**代行の自販機**を置けます（にゃんこ・ツムツム・ぷにぷに・プロスピA・ボク殺3）。\n\n"
     "・注文・お支払い・代行の実行・お客さんへのお届けは**すべて自動**です。\n"
     "・あなたがやることは「プランを選ぶ」「上乗せを決める」「宣伝する」だけ。\n\n"
     "下の ▶ で順番に読んでください（1〜2分）。この案内は管理メニューの「📖 はじめかた」でいつでも出せます。"),
    ("① プランを選ぶ（📅 契約・お支払い）",
     "{plans}\n\n"
     "・最初は **🆓 無料** です。無料でもお店は開けますが、上乗せ（あなたの取り分）はつきません。\n"
     "・取り分がほしいときは「📅 契約・お支払い」でプランを選び、そのまま PayPay / Kyash で払えます。\n"
     "・**先払い**です。お支払いを確認した時点でプランが始まります。月額は30日ごとで、期限の前に払えば続きます。\n"
     "・期限が来ると 🆓 無料に戻ります（お店は止まりません。上乗せが付かなくなるだけ）。取り分から払う・自動で更新する、もできます。"),
    ("② 上乗せを決める（⚙️ 上乗せを変える）",
     "上乗せ＝お店の料金に足す、あなたの取り分です。売るものごとに「%」と「円」で決めます。\n"
     "例：`10%+50` → 1,000円の代行なら、お客さんの支払いは **1,150円**（うち **150円** があなたの取り分）。\n\n"
     "・➕ Plus は1件 **200円まで**、🚀 Max・💎 買い切りは自由です。\n"
     "・💎 買い切りで**自分の PayPay に直結**したメニューは、売上が全部あなたに入るので、**値下げ（「-20%」「-100円」）も含めて値段は完全に自由**です。\n"
     "・高すぎると売れにくくなります。まずは 5〜10% くらいからがおすすめ。"),
    ("③ お店を整える",
     "・🛒 カテゴリに、代行のチャンネル・📜 代行実績・📩 お問い合わせ・🔒 この管理メニューができています。\n"
     "・**🎮 売るもの**：扱う代行をえらぶ　・**🖼 パネルの見た目**：見出し・説明・画像・色を変える\n"
     "・**🎟 クーポン**：お客さん向けの割引（値引きの分はあなたの取り分から）\n"
     "・**🧑‍💼 スタッフ**：手伝ってくれる人を10人まで（売上・クーポン・見た目などを任せられます）\n"
     "・チャンネルを消してしまったら **🧩 一括設置・直す** で元に戻ります。"),
    ("④ 注文が来たら",
     "**基本は何もしなくて大丈夫です。** 支払いが確認できたら自動で代行し、終わったらお客さんに DM が届きます。\n\n"
     "・完了した注文は 📜 代行実績 に1件ずつ流れます（宣伝になります）。\n"
     "・📩 お問い合わせには AI がまず答えます（オフにもできます）。答えられないものは TN SHOP が対応します。\n"
     "・返金が必要なときは **↩️ 返金の依頼** から TN SHOP に送ってください。"),
    ("⑤ 取り分を受け取る（💹 取り分・出金）",
     "・取り分は、注文が**完了したとき**に確定します（実行中は「確定待ち」）。\n"
     "・Plus は **2,000円**、Max・買い切りは **1,000円** たまると「💸 出金を申請」できます。受け取り先（PayPay ID など）を書いて申請 → TN SHOP が送金します。\n"
     "・**紹介コード**（💹 に表示）でほかのサーバーが VEGA Pro を始めると、そのお店の売上の5%が180日間あなたに入ります。"),
    ("⑥ 困ったときは",
     "・お休みしたい → **⏯ 受付を止める／再開**\n"
     "・荒らし・いたずら注文 → **🚫 ブロック**\n"
     "・何をしたか確かめたい → **📜 操作の記録**・**📒 明細**\n"
     "・やめたい → **🚪 解約**（残りの取り分は精算します）\n\n"
     "わからないことは、TN SHOP のサーバーのチケットで気軽に聞いてください。それでは、よい商売を！🎉"),
)


def guide_embed(page: int) -> discord.Embed:
    page = max(0, min(page, len(GUIDE_PAGES) - 1))
    title, body = GUIDE_PAGES[page]
    e = discord.Embed(title=f"📖 はじめかた {page + 1}/{len(GUIDE_PAGES)}｜{title}",
                      description=body.replace("{plans}", vegapro_store.plans_text()), color=0x57F287)
    e.set_footer(text=f"{NAME}｜管理メニューの「📖 はじめかた」でいつでも読めます")
    return e


def guide_view(page: int) -> discord.ui.View:
    v = discord.ui.View(timeout=1800)
    for label, to, off in (("◀ 前へ", page - 1, page <= 0), ("次へ ▶", page + 1, page >= len(GUIDE_PAGES) - 1)):
        b = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary if "前" in label else discord.ButtonStyle.primary, disabled=off)

        async def cb(ia: discord.Interaction, to=to):
            await ia.response.edit_message(embed=guide_embed(to), view=guide_view(to))
        b.callback = cb
        v.add_item(b)
    return v


class AdminPanel(discord.ui.View):
    """提携サーバーの持ち主だけが見る管理メニュー（非公開チャンネルに置く・再起動後も押せる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        for label, cid, style, row in (("💹 取り分・出金", "vp:adm:earn", discord.ButtonStyle.success, 0),
                                       ("📒 明細", "vp:adm:statement", discord.ButtonStyle.secondary, 0),
                                       ("📊 売上", "vp:adm:sales", discord.ButtonStyle.secondary, 0),
                                       ("⚙️ 上乗せを変える", "vp:adm:markup", discord.ButtonStyle.primary, 0),
                                       ("📅 契約・お支払い", "vp:adm:plan", discord.ButtonStyle.primary, 1),
                                       ("🎟 クーポン", "vp:adm:coupon", discord.ButtonStyle.secondary, 1),
                                       ("🖼 パネルの見た目", "vp:adm:look", discord.ButtonStyle.secondary, 1),
                                       ("🎮 売るもの", "vp:adm:games", discord.ButtonStyle.secondary, 1),
                                       ("🧩 一括設置・直す", "vp:adm:repair", discord.ButtonStyle.secondary, 2),
                                       ("⏯ 受付を止める／再開", "vp:adm:toggle", discord.ButtonStyle.secondary, 2),
                                       ("🧑‍💼 スタッフ", "vp:adm:staff", discord.ButtonStyle.secondary, 2),
                                       ("🚫 ブロック", "vp:adm:block", discord.ButtonStyle.secondary, 2),
                                       ("↩️ 返金の依頼", "vp:adm:refund", discord.ButtonStyle.secondary, 3),
                                       ("📜 操作の記録", "vp:adm:audit", discord.ButtonStyle.secondary, 3),
                                       ("📖 はじめかた", "vp:adm:guide", discord.ButtonStyle.success, 3),
                                       ("🚪 解約", "vp:adm:close", discord.ButtonStyle.danger, 3),
                                       ("🤖 AI 自動返信（オン／オフ）", "vp:adm:ai", discord.ButtonStyle.secondary, 4),
                                       ("📥 入退室ログ（オン／オフ）", "vp:adm:joinlog", discord.ButtonStyle.secondary, 4),
                                       ("💳 自分の PayPay を接続", "vp:adm:pp", discord.ButtonStyle.success, 4),
                                       ("👑 TN SHOP 管理者用", "vp:adm:owner", discord.ButtonStyle.danger, 4)):
            b = discord.ui.Button(label=label, style=style, custom_id=cid, row=row)
            b.callback = self._mk(cid.rsplit(":", 1)[1])
            self.add_item(b)

    @staticmethod
    def _mk(key):
        async def cb(ia: discord.Interaction):
            await ia.client.admin_action(ia, key)
        return cb


class MarkupModal(discord.ui.Modal, title="上乗せ（このサーバーの取り分）"):
    def __init__(self, markup: dict):
        super().__init__()
        self.boxes = {}
        for g in vegapro_store.KEYS:   # 5つまで（Discord のフォームの上限）
            box = discord.ui.TextInput(label=f"{LABELS[g]}（例：10%+50・50円・-20%・なし）"[:45], max_length=20, required=False,
                                       default=markup_line((markup or {}).get(g)).replace("なし", "0").replace(",", ""))
            self.boxes[g] = box
            self.add_item(box)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.save_markup(ia, {g: str(b.value or "") for g, b in self.boxes.items()})


class WithdrawModal(discord.ui.Modal, title="出金の申請"):
    dest = discord.ui.TextInput(label="受け取り先（PayPay ID など）", max_length=60)
    memo = discord.ui.TextInput(label="ひとこと（任意）", required=False, max_length=80)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.request_withdraw(ia, str(self.dest.value), str(self.memo.value or ""))


def games_view(current: list) -> discord.ui.View:
    """売るものを選ぶ（複数）。選んだら保存して、足りないチャンネル・パネルを作る。"""
    v = discord.ui.View(timeout=600)
    sel = discord.ui.Select(placeholder="このサーバーで売るものを選ぶ（複数OK）", min_values=1, max_values=len(vegapro_store.KEYS),
                            options=[discord.SelectOption(label=LABELS[k], value=k, default=k in current) for k in vegapro_store.KEYS])

    async def cb(ia: discord.Interaction):
        await ia.client.save_games(ia, list(sel.values))
    sel.callback = cb
    v.add_item(sel)
    return v


def withdraw_view(can: bool, low=None) -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    low = vegapro_store.PAYOUT_MIN if low is None else low
    b = discord.ui.Button(label=f"💸 出金を申請" if can else f"💸 出金は {low:,}円 から",
                          style=discord.ButtonStyle.success, disabled=not can)

    async def cb(ia: discord.Interaction):
        role = ia.client.role(ia.guild_id, ia.user.id)
        if role not in PERMS["withdraw"]:
            return await ia.response.send_message(denied_text("withdraw", role), ephemeral=True)
        await ia.response.send_modal(WithdrawModal())
    b.callback = cb
    v.add_item(b)
    return v



INQUIRY_CH = "📩｜お問い合わせ"
TERMS_HEAD = ("## 📜 このサーバーでのご利用について\n"
              "・このサーバーの代行は、**TN SHOP（運営）が行います**。お支払い先も TN SHOP です。\n"
              "・このサーバー（{name}）は窓口です。手数料の一部がサーバーに入ります。\n"
              "・困ったときは「📩 お問い合わせ」から。サーバーの管理者が受け、必要なら TN SHOP に回します。\n"
              "以下は TN SHOP の利用規約です（このサーバーでのご注文にも同じものが適用されます）。")


def parse_off(text: str) -> tuple[int, int]:
    """「100円」「10%」→ (円, %)。"""
    t = unicodedata.normalize("NFKC", str(text or "")).replace(" ", "").replace(",", "").replace("円", "")
    if t.endswith("%") and t[:-1].isdigit():
        return 0, int(t[:-1])
    if t.isdigit():
        return int(t), 0
    raise ValueError(t)


def parse_color(text: str) -> int | None:
    t = str(text or "").strip().lstrip("#")
    if not t:
        return None
    if len(t) == 6 and all(c in "0123456789abcdefABCDEF" for c in t):
        return int(t, 16)
    raise ValueError(t)


def coupon_lines(p: dict, used_of) -> str:
    cs = (p or {}).get("coupons") or {}
    if not cs:
        return "まだクーポンはありません。"
    out = []
    for code, c in sorted(cs.items(), key=lambda kv: -float(kv[1].get("created") or 0))[:15]:
        off = "＋".join(x for x in ((f"{c['yen']:,}円" if c.get("yen") else ""), (f"{c['pct']}%" if c.get("pct") else "")) if x)
        dead = float(c.get("until") or 0) < time.time()
        out.append(f"・`{code}` {off}引き　{used_of(code)}/{c.get('uses')}回　{time.strftime('%m/%d', time.localtime(c['until']))}まで"
                   + ("（期限切れ）" if dead else ""))
    return "\n".join(out)


class CouponModal(discord.ui.Modal, title="サーバークーポンを作る"):
    off = discord.ui.TextInput(label="値引き（例：100円・10%）", max_length=8)
    uses = discord.ui.TextInput(label="使える回数（全員で）", default="10", max_length=4)
    days = discord.ui.TextInput(label="使える日数", default="30", max_length=3)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.make_coupon(ia, str(self.off.value), str(self.uses.value), str(self.days.value))


def coupon_view() -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    b = discord.ui.Button(label="➕ クーポンを作る", style=discord.ButtonStyle.success)

    async def cb(ia: discord.Interaction):
        if not ia.client.can(ia.guild_id, ia.user.id, "coupon"):
            return await ia.response.send_message(denied_text("coupon", ia.client.role(ia.guild_id, ia.user.id)), ephemeral=True)
        await ia.response.send_modal(CouponModal())
    b.callback = cb
    v.add_item(b)
    d = discord.ui.Button(label="🗑 クーポンを消す", style=discord.ButtonStyle.secondary)

    async def cb2(ia: discord.Interaction):
        if not ia.client.can(ia.guild_id, ia.user.id, "coupon"):
            return await ia.response.send_message(denied_text("coupon", ia.client.role(ia.guild_id, ia.user.id)), ephemeral=True)
        await ia.response.send_modal(CouponDeleteModal())
    d.callback = cb2
    v.add_item(d)
    return v


class CouponDeleteModal(discord.ui.Modal, title="クーポンを消す"):
    code = discord.ui.TextInput(label="消すクーポン（VP-……）", max_length=12)

    async def on_submit(self, ia: discord.Interaction):
        ok = vegapro_store.store().delete_coupon(ia.guild_id, str(self.code.value).strip().upper())
        if ok:
            ia.client.audit(ia, "coupon_del", str(self.code.value).strip().upper())
        await ia.response.send_message("🗑 消しました。" if ok else "そのクーポンは見つかりませんでした。", ephemeral=True)


class LookModal(discord.ui.Modal):
    def __init__(self, key: str, look: dict):
        super().__init__(title=f"パネルの見た目：{LABELS[key]}"[:45])
        self.key = key
        self.head = discord.ui.TextInput(label="見出し（空欄＝いつもの）", max_length=100, required=False, default=look.get("title") or None)
        self.desc = discord.ui.TextInput(label="説明文（空欄＝いつもの）", style=discord.TextStyle.paragraph, max_length=1500,
                                         required=False, default=look.get("desc") or None)
        self.image = discord.ui.TextInput(label="画像のURL（https://…・任意）", max_length=400, required=False,
                                          default=look.get("image") or None)
        self.thumb = discord.ui.TextInput(label="右上の小さい画像のURL（https://…・任意）", max_length=400, required=False,
                                          default=look.get("thumb") or None)
        self.color = discord.ui.TextInput(label="色（例：#ff66aa・任意）", max_length=7, required=False,
                                          default=(f"#{int(look['color']):06x}" if look.get("color") is not None else None))
        for x in (self.head, self.desc, self.image, self.thumb, self.color):
            self.add_item(x)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.save_look(ia, self.key, str(self.head.value or ""), str(self.desc.value or ""),
                                  str(self.image.value or ""), str(self.color.value or ""), str(self.thumb.value or ""))


def look_view() -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    sel = discord.ui.Select(placeholder="見た目を変えるパネルを選ぶ", options=[discord.SelectOption(label=LABELS[k], value=k)
                                                                         for k in vegapro_store.KEYS])

    async def cb(ia: discord.Interaction):
        if not ia.client.can(ia.guild_id, ia.user.id, "look"):
            return await ia.response.send_message(denied_text("look", ia.client.role(ia.guild_id, ia.user.id)), ephemeral=True)
        p = vegapro_store.store().get(ia.guild_id) or {}
        if not vegapro_store.is_paid(p):
            return await ia.response.send_message("🖼 パネルの見た目を変えられるのは、お金を払ったプランだけです。", ephemeral=True)
        await ia.response.send_modal(LookModal(sel.values[0], (p.get("looks") or {}).get(sel.values[0]) or {}))
    sel.callback = cb
    v.add_item(sel)
    return v


def buy_games_view(games: list) -> discord.ui.View:
    """買い切りで買うメニューを選ぶ（いくつでも）。"""
    v = discord.ui.View(timeout=600)
    sel = discord.ui.Select(placeholder="買うメニューを選ぶ（いくつでも）", min_values=1, max_values=len(games), options=[
        discord.SelectOption(label=f"{LABELS.get(k, k)}　{vegapro_store.FEE_DEFAULT.get(k, vegapro_store.FEE_EACH):,}円", value=k) for k in games])

    async def cb(ia: discord.Interaction):
        await ia.client.buy_select(ia, list(sel.values))
    sel.callback = cb
    v.add_item(sel)
    return v


def can_switch_plan(p, now: float | None = None) -> bool:
    """持ち主が自分でプランを変えてよいか：無料のとき・月額の期限（猶予）が終わっている／まだ払っていないとき・買い切りを払う前。
    払った期間の途中で安いプランの日数を高いプランに持ち越す、を防ぐ（途中の変更は TN SHOP の /vp-partner で）。"""
    pl = vegapro_store.plan_of(p)
    now = time.time() if now is None else now
    if pl["kind"] == "free":
        return True
    if pl["monthly"]:
        return pl["until"] <= now   # 払った期間が終わっていれば（先払いなので猶予なし）
    return pl["kind"] == "buy" and not vegapro_store.bought_games(p)   # 買い切りは、まだ1つも買っていなければ


def plan_view(can_pay: bool, can_use_earn: bool, fee: int, can_switch: bool = False) -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    if can_switch:   # 2026-12-09：持ち主が自分でプランを選ぶ
        sel = discord.ui.Select(placeholder="プランを選ぶ（選んだあと、お支払いへ）", options=[
            discord.SelectOption(label=(f"{vegapro_store.PLANS[k]['label']} 1メニュー {vegapro_store.FEE_EACH:,}円（1回）" if k == "buy" else
                                        f"{vegapro_store.PLANS[k]['label']} {vegapro_store.PLANS[k]['fee']:,}円/月"),
                                 value=k, description=vegapro_store.PLANS[k]["desc"][:100]) for k in vegapro_store.SELF_PLANS])

        async def cb_sel(ia: discord.Interaction):
            await ia.client.choose_plan(ia, sel.values[0])
        sel.callback = cb_sel
        v.add_item(sel)
    if fee <= 0:
        return v
    pay = discord.ui.Button(label=f"💳 {fee:,}円 を払う", style=discord.ButtonStyle.success, disabled=not can_pay)
    earn = discord.ui.Button(label="💹 取り分から払う", style=discord.ButtonStyle.primary, disabled=not can_use_earn)

    async def cb_pay(ia: discord.Interaction):
        await ia.client.pay_fee(ia)

    async def cb_earn(ia: discord.Interaction):
        await ia.client.pay_fee_from_earnings(ia)
    pay.callback, earn.callback = cb_pay, cb_earn
    v.add_item(pay)
    v.add_item(earn)
    auto = discord.ui.Button(label="🔁 取り分から自動で更新（オン／オフ）", style=discord.ButtonStyle.secondary)

    async def cb_auto(ia: discord.Interaction):
        await ia.client.toggle_autopay(ia)
    auto.callback = cb_auto
    v.add_item(auto)
    return v


class InquiryPanel(discord.ui.View):
    """提携サーバーのお問い合わせ（持ち主が受ける。必要なら TN SHOP に回せる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        b = discord.ui.Button(label="📩 問い合わせる", style=discord.ButtonStyle.primary, custom_id="vp:inq")
        b.callback = self._go
        self.add_item(b)

    @staticmethod
    async def _go(ia: discord.Interaction):
        await ia.response.send_modal(InquiryModal())


class InquiryModal(discord.ui.Modal, title="お問い合わせ"):
    body = discord.ui.TextInput(label="内容（引継ぎコード・パスワードは書かないでください）", style=discord.TextStyle.paragraph, max_length=800)

    def __init__(self, gid: str = "", order_id: str = ""):
        super().__init__()
        self.gid, self.order_id = gid, order_id   # DM から開いたとき：どのサーバーの注文か

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.inquiry(ia, str(self.body.value), self.gid, self.order_id)


class ForwardButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vpf:(?P<g>[0-9]{15,22})"):
    """（提携サーバーの管理チャンネル）お問い合わせを TN SHOP に回す。"""

    def __init__(self, gid: str):
        super().__init__(discord.ui.Button(label="🔁 TN SHOP に回す", style=discord.ButtonStyle.secondary, custom_id=f"vpf:{gid}"))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["g"])

    async def callback(self, ia: discord.Interaction):
        await ia.client.forward_inquiry(ia, self.gid)


def staff_view(current: list) -> discord.ui.View:
    """スタッフを選ぶ（選んだ人だけがスタッフになる）。スタッフは管理チャンネルが見え、売上・クーポン・見た目・直す・受付の停止ができる。
    お金のこと（取り分・出金・契約・上乗せ）とスタッフの変更は持ち主だけ。"""
    v = discord.ui.View(timeout=600)
    sel = discord.ui.UserSelect(placeholder="スタッフにする人を選ぶ（選んだ人だけになる）", min_values=0, max_values=vegapro_store.STAFF_MAX)

    async def cb(ia: discord.Interaction):
        await ia.client.save_staff(ia, [u.id for u in sel.values if not getattr(u, "bot", False)])
    sel.callback = cb
    v.add_item(sel)
    clear = discord.ui.Button(label="🧹 スタッフを全員外す", style=discord.ButtonStyle.secondary)

    async def cb2(ia: discord.Interaction):
        await ia.client.save_staff(ia, [])
    clear.callback = cb2
    v.add_item(clear)
    return v


class PlanModal(discord.ui.Modal, title="契約を変える（TN SHOP の管理者）"):
    kind = discord.ui.TextInput(label="種類（無料・月額・買い切り）", max_length=6)
    fee = discord.ui.TextInput(label="金額（円・無料なら空欄）", required=False, max_length=7)
    days = discord.ui.TextInput(label="足す日数（任意・お試しなど）", required=False, max_length=4)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.owner_plan(ia, str(self.kind.value), str(self.fee.value or ""), str(self.days.value or ""))


class SuspendModal(discord.ui.Modal, title="TN SHOP として受付を止める"):
    why = discord.ui.TextInput(label="理由（持ち主に見えます・空欄で解除）", required=False, max_length=200)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.owner_suspend(ia, str(self.why.value or ""))


class FloorModal(discord.ui.Modal, title="上乗せの下限（全サーバー共通）"):
    def __init__(self, floor: dict):
        super().__init__()
        self.boxes = {}
        for g in vegapro_store.KEYS:
            box = discord.ui.TextInput(label=f"{LABELS[g]}（例：10%・50円・なし）"[:45], max_length=20, required=False,
                                       default=markup_line((floor or {}).get(g)).replace("なし", "0").replace(",", ""))
            self.boxes[g] = box
            self.add_item(box)

    async def on_submit(self, ia: discord.Interaction):
        await save_floor(ia, {g: str(b.value or "") for g, b in self.boxes.items()})


async def save_floor(ia: discord.Interaction, texts: dict) -> None:
    if ia.user.id not in ia.client.cfg.owners:
        return await ia.response.send_message(denied_text("owner", None), ephemeral=True)
    try:
        rules = {g: parse_rule(t) for g, t in texts.items()}
    except ValueError:
        return await ia.response.send_message("⚠️ 「10%+50」「50円」「なし」のように書いてください。", ephemeral=True)
    for g, (pct, yen) in rules.items():
        vegapro_store.store().set_floor(g, pct, yen)
    fl = vegapro_store.store().floor()
    await ia.response.send_message("✅ 上乗せの下限（全サーバー）：\n" + "\n".join(f"・{LABELS[g]}：{markup_line(fl.get(g))}" for g in vegapro_store.KEYS)
                                   + "\n-# 持ち主の上乗せがこれより低いと、下限の額を足します。", ephemeral=True)


def owner_view() -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    for label, key, style in (("📅 契約を変える", "plan", discord.ButtonStyle.primary), ("⛔ 受付を止める・解除", "suspend", discord.ButtonStyle.danger),
                              ("📏 上乗せの下限（全体）", "floor", discord.ButtonStyle.secondary)):
        b = discord.ui.Button(label=label, style=style)

        async def cb(ia: discord.Interaction, _k=key):
            if ia.user.id not in ia.client.cfg.owners:
                return await ia.response.send_message(denied_text("owner", ia.client.role(ia.guild_id, ia.user.id)), ephemeral=True)
            if _k == "plan":
                return await ia.response.send_modal(PlanModal())
            if _k == "suspend":
                return await ia.response.send_modal(SuspendModal())
            await ia.response.send_modal(FloorModal(vegapro_store.store().floor()))
        b.callback = cb
        v.add_item(b)
    return v


def owner_detail(p: dict, earn: dict) -> str:
    """TN SHOP の管理者だけに見せる、このサーバーの詳しいこと。"""
    ref = p.get("referrer")
    refp = vegapro_store.store().get(ref) if ref else None
    return "\n".join([
        "## 👑 TN SHOP 管理者用",
        vegapro_store.contract_text(p) + (f"（{vegapro_store.plan_of(p)['kind']}）"),
        f"受付：{'⛔ TN SHOP が停止中' if p.get('suspended') else ('🟢' if p.get('active') else '⏸ 持ち主がお休み')}",
        f"持ち主 <@{p.get('owner')}>・スタッフ {len(p.get('staff') or [])}人・クーポン {len(p.get('coupons') or {})}件",
        f"紹介：{(refp or {}).get('name') or ref or 'なし'}" + (f"（{time.strftime('%m/%d', time.localtime(float(p.get('ref_at') or 0)))}〜）" if ref else ""),
        f"取り分：確定 {earn['total']:,}円・未受け取り {earn['due']:,}円・受け取り済み {earn['paid_out']:,}円",
        f"買い切りの目安 {vegapro_store.fee_quote(vegapro_store.selling(p)):,}円（売るもの {len(vegapro_store.selling(p))}つ）・月額の目安 {vegapro_store.RENT_DEFAULT:,}円",
    ])


def audit_text(p: dict, n: int = 20) -> str:
    rows = list((p or {}).get("audit") or [])[-n:][::-1]
    if not rows:
        return "まだ記録はありません。"
    lines = [f"`{time.strftime('%m/%d %H:%M', time.localtime(r['at']))}` {vegapro_store.ROLES.get(r.get('role'), '').split(' ')[0]}"
             f"<@{r['uid']}> **{ACTION_JA.get(r['action'], r['action'])}** {r.get('detail') or ''}"[:120] for r in rows]
    return _fit(lines)


def _fit(lines: list, limit: int = 1700) -> str:
    """1通（2,000字）に収まるだけ、上から並べる（あふれた分は件数だけ）。"""
    out, size = [], 0
    for i, line in enumerate(lines):
        if size + len(line) + 1 > limit:
            out.append(f"…ほか {len(lines) - i}件")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


def statement_text(rows: list[dict]) -> str:
    if not rows:
        return "まだ注文はありません。"
    out = []
    for r in rows[:20]:
        tag = "✅" if r["state"] in vegapro_store.DONE_STATES else ("⏳" if r["state"] in vegapro_store.PAID_STATES else "・")
        out.append(f"{tag} `{time.strftime('%m/%d %H:%M', time.localtime(r['created']))}` {r['summary'][:30]}　"
                   f"{r['amount']:,}円（取り分 {r['markup']:+,}円・{vegapro_store.STATE_JA.get(r['state'], r['state'])}）")
    return _fit(out)


class RefundModal(discord.ui.Modal, title="返金の依頼"):
    why = discord.ui.TextInput(label="理由（お客さんとのやり取りなど）", style=discord.TextStyle.paragraph, max_length=400)

    def __init__(self, order_id: str):
        super().__init__()
        self.order_id = order_id

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.request_refund(ia, self.order_id, str(self.why.value))


def refund_view(rows: list[dict]) -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    opts = [discord.SelectOption(label=f"{time.strftime('%m/%d', time.localtime(r['created']))} {r['summary'][:40]}"[:100],
                                 description=f"{r['amount']:,}円・{vegapro_store.STATE_JA.get(r['state'], r['state'])}"[:100], value=r["order"])
            for r in rows if r["state"] in vegapro_store.PAID_STATES][:25]
    if not opts:
        return v
    sel = discord.ui.Select(placeholder="返金してほしい注文を選ぶ", options=opts)

    async def cb(ia: discord.Interaction):
        if not ia.client.can(ia.guild_id, ia.user.id, "refund"):
            return await ia.response.send_message(denied_text("refund", ia.client.role(ia.guild_id, ia.user.id)), ephemeral=True)
        await ia.response.send_modal(RefundModal(sel.values[0]))
    sel.callback = cb
    v.add_item(sel)
    return v


class RefundDoneButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vpr:(?P<a>ok|no):(?P<g>[0-9]{15,22}):(?P<o>[A-Za-z0-9_-]{6,40})"):
    """（TN SHOP 側）返金の依頼：返金した／しない を持ち主に知らせる。返金そのものは TN SHOP の管理パネル（注文→返金）で。"""

    def __init__(self, action: str, gid: str, oid: str):
        super().__init__(discord.ui.Button(label="✅ 返金した" if action == "ok" else "❌ 返金しない",
                                           style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.secondary,
                                           custom_id=f"vpr:{action}:{gid}:{oid}"[:100]))
        self.action, self.gid, self.oid = action, gid, oid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], match["g"], match["o"])

    async def callback(self, ia: discord.Interaction):
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        p = vegapro_store.store().get(self.gid) or {}
        vegapro_store.store().audit(self.gid, ia.user.id, "owner", "refund", f"{'返金した' if self.action == 'ok' else '返金しない'} {self.oid[:8]}")
        pro = CURRENT.get("pro")
        if pro and p.get("owner"):
            await pro.dm(int(p["owner"]), f"↩️ {NAME}（{p.get('name') or self.gid}）：返金の依頼（注文 {self.oid[:8]}）は"
                                          + ("**返金しました**。その注文の取り分は自動で消えます。" if self.action == "ok" else "**返金しないことになりました**。"))
        await _done_buttons(ia, "✅ 返金したと伝えました。" if self.action == "ok" else "❌ 返金しないと伝えました。")


def block_view() -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    add = discord.ui.UserSelect(placeholder="ブロックする人を選ぶ（このサーバーで注文できなくなる）", min_values=1, max_values=5)
    rem = discord.ui.UserSelect(placeholder="ブロックを解く人を選ぶ", min_values=1, max_values=5)

    async def cb_add(ia: discord.Interaction):
        await ia.client.save_block(ia, [u.id for u in add.values], True)

    async def cb_rem(ia: discord.Interaction):
        await ia.client.save_block(ia, [u.id for u in rem.values], False)
    add.callback, rem.callback = cb_add, cb_rem
    v.add_item(add)
    v.add_item(rem)
    return v


class CloseModal(discord.ui.Modal, title="解約する"):
    confirm = discord.ui.TextInput(label="解約するなら「解約」と入れてください", max_length=4)
    dest = discord.ui.TextInput(label="残りの取り分の受け取り先（PayPay ID など・任意）", required=False, max_length=60)

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.close_partner(ia, str(self.confirm.value), str(self.dest.value or ""))


def terms_view() -> discord.ui.View:
    v = discord.ui.View(timeout=900)
    b = discord.ui.Button(label="✅ 同意して申し込む", style=discord.ButtonStyle.success)

    async def cb(ia: discord.Interaction):
        await ia.response.send_modal(ApplyModal())
    b.callback = cb
    v.add_item(b)
    return v


class NoticeModal(discord.ui.Modal, title="提携サーバーへの一斉お知らせ"):
    body = discord.ui.TextInput(label="お知らせ（全サーバーの管理チャンネルに届きます）", style=discord.TextStyle.paragraph, max_length=1500)

    async def on_submit(self, ia: discord.Interaction):
        pro = CURRENT.get("pro")
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        if not pro:
            return await ia.response.send_message("いま VEGA Pro は動いていません。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        n = await pro.broadcast(f"📢 **TN SHOP からのお知らせ**\n{self.body.value}")
        await ia.followup.send(f"✅ {n}つのサーバーに送りました。", ephemeral=True)


def invite_url(client_id: int) -> str:
    """VEGA Pro を入れる招待リンク（必要な権限を最初から付ける）。URL は discord.py に作らせる。"""
    perms = discord.Permissions(view_channel=True, send_messages=True, embed_links=True, attach_files=True, read_message_history=True,
                                manage_channels=True, manage_roles=True, change_nickname=True, use_external_emojis=True,
                                create_instant_invite=True)   # 2026-12-09 導入されたサーバーの招待リンクをオーナーに渡すため
    return discord.utils.oauth_url(client_id, permissions=perms, scopes=("bot", "applications.commands"))


async def guild_invite(main, guild) -> str:
    """導入されたサーバーの招待リンク（無期限・何回でも）。一度作ったら覚えて使い回す（設定 vp_invites）。作れなければ ""。
    2026-12-09 オーナー「導入された鯖の招待リンクを俺に渡すようにして」。"""
    known = dict(main.settings.get("vp_invites") or {})
    if known.get(str(guild.id)):
        return str(known[str(guild.id)])
    me = getattr(guild, "me", None)
    chans = [c for c in [getattr(guild, "system_channel", None), getattr(guild, "rules_channel", None),
                         *(getattr(guild, "text_channels", None) or [])] if c is not None]
    for ch in chans:
        try:
            if me is not None and not ch.permissions_for(me).create_instant_invite:
                continue
            inv = await ch.create_invite(max_age=0, max_uses=0, unique=False, reason=f"{NAME}: 運営（TN SHOP）が様子を見るための入口")
        except (discord.HTTPException, AttributeError):
            continue
        known[str(guild.id)] = inv.url
        main.settings.set("vp_invites", known)
        return inv.url
    return ""


def invite_line(url: str) -> str:
    return f"\n🔗 サーバーの招待リンク：{url}" if url else "\n🔗 招待リンクは作れませんでした（ボットに「招待を作成」の権限がありません）。"


PIXEL_NOTICE = ("⚠️ **接続のときのお願い**\n"
                "・接続は TN SHOP の Mac を通して行います（お店の既存の仕組みと同じ）。\n"
                "・PayPay のログインのとき、画面に **Pixel（確認用の端末）** が表示されることがあります。驚かないでください。\n"
                "・電話番号・パスワードは**保存しません**（接続に使うだけ）。SMS のリンクはそのとき入れてください。\n"
                "・接続できると、**買い切りで買ったメニューの売上（基本料金＋上乗せの全額）**は、お店ではなく**あなたの PayPay に直接**入ります。\n"
                "・値段は「⚙️ 上乗せを変える」で決めます（基本料金に足した額がお客さんの支払い）。接続するまでは、お店が受け取り、上乗せ分があなたの取り分になります。")


def pay_connect_text(p: dict, G, guild_id) -> str:
    aid = vegapro_store.pp_account_id(guild_id)
    connected = bool(p.get("pp_connected")) and G.mobile_saved(aid)
    head = ("✅ **接続済み**：買い切りメニューの売上（上乗せ込みの全額）は、あなたの PayPay に直接入ります。" if connected
            else "🔌 **未接続**：下の「🔑 ログインして接続」から、あなたの PayPay をつないでください。")
    menus = "・".join(LABELS[k] for k in vegapro_store.bought_games(p)) or "（なし）"
    return head + f"\n買い切りで持っているメニュー：{menus}\n\n" + PIXEL_NOTICE


class PayConnectModal(discord.ui.Modal, title="PayPay に接続（ログイン）"):
    phone = discord.ui.TextInput(label="PayPay の電話番号", max_length=13)
    password = discord.ui.TextInput(label="PayPay のパスワード（保存しません）", max_length=256)

    def __init__(self, guild_id):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.pp_connect_start(ia, self.guild_id, str(self.phone.value), str(self.password.value))


class PaySmsModal(discord.ui.Modal, title="SMS のリンクを入れる"):
    link = discord.ui.TextInput(label="SMS に届いたリンク（まるごと）", max_length=600)

    def __init__(self, guild_id):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, ia: discord.Interaction):
        await ia.client.pp_connect_sms(ia, self.guild_id, str(self.link.value))


class PayConnectView(discord.ui.View):
    def __init__(self, guild_id):
        super().__init__(timeout=600)
        self.guild_id = str(guild_id)
        for label, key, style in (("🔑 ログインして接続", "start", discord.ButtonStyle.success),
                                  ("📩 SMS のリンクを入れる", "sms", discord.ButtonStyle.primary),
                                  ("🔌 接続を確かめる", "verify", discord.ButtonStyle.secondary),
                                  ("✖ 接続を解除", "clear", discord.ButtonStyle.danger)):
            b = discord.ui.Button(label=label, style=style)

            async def cb(ia, _k=key):
                await ia.client.pp_connect_action(ia, self.guild_id, _k)
            b.callback = cb
            self.add_item(b)


class VegaProBot(B.FreeBot):
    """TN SHOP のボット（FreeBot）の代行・支払いの流れをそのまま使い、提携サーバー向けに絞ったもの。"""

    IS_PRO = True

    def __init__(self, main: B.FreeBot, cfg):
        saved = B.CONTENT_INTENT["on"]
        B.CONTENT_INTENT["on"] = False   # 特権インテント（メッセージの中身）は使わない（Developer Portal で何もオンにしなくてよい）
        try:
            super().__init__(main.free, cfg, main.panels, main.tickets, main.settings)
        finally:
            B.CONTENT_INTENT["on"] = saved
        self.content_intent = False
        self.main = main
        self.partners = vegapro_store.store()
        # 同じファイルを2つの入れ物で持つと、後から書いた方が上書きしてしまう → TN SHOP のボットの入れ物を使う
        for name in ("ai_store", "psp_creds", "psp_stock", "boku_creds", "psp2_creds", "wallet", "invites", "promos",
                     "community", "vend", "login_guard"):
            setattr(self, name, getattr(main, name))

    # ---- 受け持つ注文：提携サーバーの注文だけ
    def owns_order(self, r: dict) -> bool:
        return bool(r.get("vp"))

    def _rows(self) -> list[dict]:
        return [r for r in super()._rows() if r.get("vp")]

    def pending_review(self, uid: int):
        """「前回の感想を書くまで次に進めない」は TN SHOP だけ（感想は TN SHOP の実績に載るので、提携サーバーのお客さんには求めない）。"""
        return None

    def role(self, guild_id, uid: int) -> str | None:
        """押した人の立場：owner（TN SHOP の管理者）／partner（このサーバーの持ち主）／staff（スタッフ）／None。"""
        return self.partners.role(guild_id, uid, self.cfg.owners)

    def is_partner_admin(self, guild_id, uid: int) -> bool:
        return self.role(guild_id, uid) in ("owner", "partner")

    def can(self, guild_id, uid: int, action: str) -> bool:
        return self.role(guild_id, uid) in PERMS.get(action, ("owner", "partner"))

    def audit(self, ia, action: str, detail: str = "") -> None:
        """操作の記録（だれが・いつ・何を）。失敗しても操作は止めない。"""
        try:
            self.partners.audit(ia.guild_id, ia.user.id, self.role(ia.guild_id, ia.user.id), action, detail)
        except Exception:  # noqa: BLE001
            log.exception("vegapro: audit failed")

    # ---- 起動
    async def setup_hook(self):
        self.add_view(B.PersistentPanel())   # 「🎮 注文する」「🔄 自分の状況」「👤 マイページ」「📜 利用規約」
        self.add_view(AdminPanel())           # 提携サーバーの持ち主の管理メニュー
        self.add_view(B.Psp2Panel())          # ⚾ プロスピ（新エンジン）
        self.add_view(B.BokuPanel())          # 👹 ボク殺3
        self.add_view(InquiryPanel())         # 📩 お問い合わせ
        self.add_dynamic_items(B.ReviewButton, B.RetryButton, B.FixButton, B.OrderTicketButton, ApplyButton, ForwardButton)
        self._commands()
        await self.tree.sync()   # 全サーバー共通で出す（サーバーごとにも写すと、同じコマンドが2つずつ見える）

    async def on_ready(self):
        log.warning("vegapro: ready as %s（提携 %d）", self.user, len(self.partners.all()))
        if not self._refreshed:
            self._refreshed = True
            try:
                await self.resume_watches()
            except Exception:  # noqa: BLE001
                log.exception("vegapro: resume failed")
            self._watch_task = asyncio.create_task(self.watch_loop())
            asyncio.create_task(self.announce_invites())
            asyncio.create_task(self.ensure_join_logs())
            # 🎓 Qubena 統合（2026-12-24）: 保存済み /qubena_subscribe を再開
            try:
                qubena.resume_subscriptions(self)
            except Exception:  # noqa: BLE001
                log.exception("vegapro: qubena resume failed")

    async def announce_invites(self) -> int:
        """起動時：まだ招待リンクを渡していない、導入されたサーバー（本店・サブ店舗以外）のリンクをまとめてオーナーに送る。"""
        home = {int(self.cfg.guild_id or 0), *getattr(self.main, "sub_guild_ids", lambda: [])()}
        known = dict(self.main.settings.get("vp_invites") or {})
        lines = []
        for g in self.guilds:
            if g.id in home or str(g.id) in known:
                continue
            url = await guild_invite(self.main, g)
            lines.append(f"・{g.name}（{g.id}・{g.member_count or '?'}人）" + (f"：{url}" if url else "：（作れませんでした）"))
        if lines:
            await owner_post(self.main, f"🔗 **{NAME} が入っているサーバーの招待リンク**\n" + "\n".join(lines))
        return len(lines)

    # ---- 📥 入退室ログ（2026-12-09・Developer Portal の SERVER MEMBERS INTENT が要る）
    async def ensure_join_log(self, guild):
        """提携サーバーに入退室ログのチャンネルが無ければ作る（オフのサーバー・権限が無いときは何もしない）。戻り値はチャンネル。"""
        p = self.partners.get(guild.id)
        if not p or p.get("join_log") is False:
            return None
        st = p.get("setup") or {}
        ch = guild.get_channel(int(st.get("join_log") or 0))
        if isinstance(ch, discord.TextChannel):
            return ch
        cat = guild.get_channel(int(st.get("category") or 0))
        ro = {guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=False),
              guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True)}
        self._joinlog_fail = getattr(self, "_joinlog_fail", {})
        if time.time() - self._joinlog_fail.get(guild.id, 0) < 6 * 3600:   # 作れなかったサーバーは6時間あけて試す（入退室のたびに失敗を繰り返さない）
            return None
        try:
            ch = await guild.create_text_channel(JOINLOG_CH, category=cat if isinstance(cat, discord.CategoryChannel) else None,
                                                 overwrites=ro, reason=f"{NAME}: 入退室ログ")
        except discord.HTTPException as exc:
            self._joinlog_fail[guild.id] = time.time()
            log.warning("vegapro: join log channel create failed (%s・%s・6時間あけて再試行)", guild.id, type(exc).__name__)
            return None
        self._joinlog_fail.pop(guild.id, None)
        self.partners.set_setup(guild.id, join_log=ch.id)
        return ch

    async def _join_log_post(self, member, joined: bool) -> None:
        guild = member.guild
        p = self.partners.get(guild.id) if guild else None
        if not p or p.get("join_log") is False:
            return
        ch = await self.ensure_join_log(guild)
        if ch is None:
            return
        created = int(member.created_at.timestamp()) if getattr(member, "created_at", None) else 0
        if joined:
            e = discord.Embed(color=0x57F287, description=f"📥 {member.mention} さんが入りました")
            if created:
                e.add_field(name="アカウント作成", value=f"<t:{created}:D>（<t:{created}:R>）", inline=True)
        else:
            e = discord.Embed(color=0xED4245, description=f"📤 **{member}**（{member.mention}）さんが抜けました")
            j = getattr(member, "joined_at", None)
            if j:
                e.add_field(name="入っていた期間", value=f"<t:{int(j.timestamp())}:R> に入った", inline=True)
        e.add_field(name="メンバー数", value=f"{guild.member_count or '?'}人", inline=True)
        try:
            e.set_thumbnail(url=member.display_avatar.url)
        except Exception:  # noqa: BLE001
            pass
        try:
            await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("vegapro: join log post failed (%s)", guild.id)

    async def on_member_join(self, member):
        await self._join_log_post(member, True)

    async def on_member_remove(self, member):
        await self._join_log_post(member, False)

    async def ensure_join_logs(self) -> int:
        """起動時：提携サーバーで入退室ログのチャンネルが無ければ作る（あとから足した機能なので、前からの提携サーバーにも）。"""
        n = 0
        for gid in list(self.partners.all()):
            g = self.get_guild(int(gid))
            if g is not None and await self.ensure_join_log(g) is not None:
                n += 1
        return n

    async def on_guild_join(self, guild):
        """入れてもらったら：あいさつと「🚀 はじめる」を置き、オーナーに知らせる。"""
        known = self.partners.get(guild.id)
        log.warning("vegapro: サーバーに入りました（%s・%s）", guild.id, "提携済み" if known else "未登録")
        if not known:
            await self.welcome(guild)
        try:
            url = await guild_invite(self.main, guild)
            await owner_post(self.main, f"🤝 **{NAME}** がサーバー「{guild.name}」（{guild.id}・{guild.member_count or '?'}人）に入りました。"
                                        + ("" if known else "管理者が「🚀 はじめる」から申し込むと、ここに知らせが届きます。") + invite_line(url))
        except Exception:  # noqa: BLE001
            log.exception("vegapro: join notify failed")

    async def on_guild_remove(self, guild):
        log.warning("vegapro: サーバーから外されました（%s）", guild.id)
        if self.partners.get(guild.id):
            self.partners.set_active(guild.id, False)
            self.partners.set_flag(guild.id, "closing", time.time())
            self.partners.audit(guild.id, 0, "", "close", "ボットが外された")
            await owner_post(self.main, f"⚠️ **{NAME}** が提携サーバー「{guild.name}」（{guild.id}）から外されました（受付を止めました）。"
                                        "取り分の精算が済んだら `/vp-partner 解除` で記録を消せます。")

    def _writable(self, guild):
        chans = ([guild.system_channel] if guild.system_channel else []) + list(guild.text_channels)
        return next((c for c in chans if c and c.permissions_for(guild.me).send_messages), None)

    async def welcome(self, guild) -> bool:
        ch = self._writable(guild)
        if not ch:
            return False
        v = discord.ui.View(timeout=None)
        v.add_item(ApplyButton())
        try:
            await ch.send(welcome_text(), view=v, allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.HTTPException:
            return False

    # ---- 申し込み → オーナーの承認 → 自動の設定
    async def start_flow(self, ia: discord.Interaction) -> None:
        if not ia.guild:
            return await ia.response.send_message("サーバーの中で押してください。", ephemeral=True)
        if self.is_blocked(ia.user.id):   # 2026-12-10 TN SHOP でブロックした人は VEGA Pro も使えない（新しいサーバーで申し込み直しても）
            return await ia.response.send_message(BLOCKED_TEXT, ephemeral=True)
        if self.partners.get(ia.guild_id):
            if self.role(ia.guild_id, ia.user.id):
                return await self.send_menu(ia)
            return await ia.response.send_message("このサーバーは、もう使い始めています。", ephemeral=True)
        if not (can_manage(ia.user) or ia.user.id in self.cfg.owners):
            return await ia.response.send_message("申し込みは、サーバーの管理者（サーバー管理の権限がある人）だけができます。", ephemeral=True)
        if self.partners.application(ia.guild_id):
            return await ia.response.send_message("⏳ 申し込み済みです。お店の確認をお待ちください（承認されると DM でお知らせします）。", ephemeral=True)
        await ia.response.send_message(vegapro_store.LEND_TERMS + "\n\n読んだら、下のボタンから申し込んでください（同意した記録が残ります）。",
                                       view=terms_view(), ephemeral=True)

    async def submit_application(self, ia: discord.Interaction, shop: str, note: str, ref: str = "") -> None:
        if not ia.guild or not (can_manage(ia.user) or ia.user.id in self.cfg.owners):
            return await ia.response.send_message("申し込みは、サーバーの管理者だけができます。", ephemeral=True)
        if self.is_blocked(ia.user.id):
            return await ia.response.send_message(BLOCKED_TEXT, ephemeral=True)
        referrer = self.partners.by_ref_code(ref) if ref.strip() else None
        if ref.strip() and not referrer:
            return await ia.response.send_message("⚠️ その紹介コードは見つかりませんでした。確かめてもう一度お試しください（空欄でも申し込めます）。", ephemeral=True)
        if self.partners.get(ia.guild_id):   # 開いたままのフォームから、登録のあとに送られた → 持ち主を入れかえない
            return await ia.response.send_message("このサーバーは、もう登録されています。", ephemeral=True)
        await asyncio.to_thread(self.partners.apply, ia.guild_id, shop.strip() or ia.guild.name, ia.user.id, note,
                                referrer or "", True)
        if ia.user.id in self.cfg.owners:   # オーナー自身が自分で入れたサーバー：そのまま承認して設定
            await ia.response.defer(ephemeral=True, thinking=True)
            self.partners.drop_application(ia.guild_id)
            self.partners.add(ia.guild_id, ia.user.id, shop.strip() or ia.guild.name)
            text = await self.auto_setup(ia.guild)
            await self.sync_guild(ia.guild_id)
            return await ia.followup.send("✅ 登録しました（お店の管理者なので承認は省きました）。\n" + text, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        if auto_approve_on(self.main):   # 自動で承認 → すぐにチャンネルとパネルを作る（オーナーには知らせるだけ）
            app_ = self.partners.application(ia.guild_id) or {"applicant": ia.user.id, "name": shop.strip() or ia.guild.name}
            self.partners.drop_application(ia.guild_id)
            text = await approve_core(self, str(ia.guild_id), app_)
            await owner_post(self.main, f"🆕 **{NAME} に新しいお店**（自動で承認）\nサーバー：{ia.guild.name}（{ia.guild_id}・{ia.guild.member_count or '?'}人）\n"
                                        f"お店の名前：{shop[:40]}\n申し込んだ人：{ia.user}（{ia.user.id}）\nひとこと：{note[:200] or 'なし'}"
                                        + (f"\n🤝 紹介：{(self.partners.get(referrer) or {}).get('name') or referrer}" if referrer else "")
                                        + invite_line(await guild_invite(self.main, ia.guild))
                                        + "\n-# 🆓 無料プランで始まります。止めるときはそのサーバーで「👑 TN SHOP 管理者用」→ 受付を止める。")
            return await ia.followup.send("✅ 登録しました！\n" + text + "\n-# まずは管理メニューの「📖 はじめかた」をどうぞ。", ephemeral=True)
        sent = await owner_post(
            self.main, f"📝 **{NAME} の申し込み**\nサーバー：{ia.guild.name}（{ia.guild_id}・{ia.guild.member_count or '?'}人）\n"
                       f"お店の名前：{shop[:40]}\n申し込んだ人：{ia.user}（{ia.user.id}）\nひとこと：{note[:200] or 'なし'}"
                       + (f"\n🤝 紹介：{(self.partners.get(referrer) or {}).get('name') or referrer}" if referrer else "")
                       + invite_line(await guild_invite(self.main, ia.guild)),
            decide_view(ia.guild_id))
        await ia.followup.send(
            "✅ 申し込みました。お店の確認のあと、**チャンネルとパネルを自動で作り**、DM でお知らせします。" if sent else
            "⚠️ 申し込みは受け付けましたが、お店に届けられませんでした。少し待ってから、もう一度お試しください。", ephemeral=True)

    async def sync_guild(self, gid: int) -> None:
        return None   # コマンドは全サーバー共通で出している（サーバーごとに写すと二重に見える）

    async def auto_setup(self, guild) -> str:
        """カテゴリ・ゲームごとのパネル・実績・管理用（持ち主だけ）のチャンネルを作る（あるものは使い直す）。戻り値は結果の文。"""
        p = self.partners.get(guild.id)
        if not p:
            return "提携の登録がありません。"
        st = p.get("setup") or {}
        owner = guild.get_member(int(p["owner"])) or await self._member(guild, int(p["owner"]))
        everyone = guild.default_role
        ro = {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=False),
              guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True)}
        private = {everyone: discord.PermissionOverwrite(view_channel=False),
                   guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True)}
        if owner:
            private[owner] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        made, kept = [], []
        try:
            cat = guild.get_channel(int(st.get("category") or 0))
            if not isinstance(cat, discord.CategoryChannel):
                cat = await guild.create_category(CATEGORY, reason=f"{NAME}: 初期設定")
                self.partners.set_setup(guild.id, category=cat.id)   # 作るたびに覚える（途中で失敗しても、やり直しで重複して作らない）
                made.append(CATEGORY)
            chans = dict(st.get("channels") or {})
            pay = await asyncio.to_thread(self.free.pay_ready)
            for g in vegapro_store.selling(p):
                ch = guild.get_channel(int(chans.get(g) or 0))
                if isinstance(ch, discord.TextChannel):
                    kept.append(ch.mention)
                    continue
                ch = await guild.create_text_channel(GAME_CH[g], category=cat, overwrites=ro, reason=f"{NAME}: 代行のパネル")
                chans[g] = ch.id
                self.partners.set_setup(guild.id, channels=dict(chans))
                await self.send_panel(ch, g, pay, p, guild.id)
                made.append(ch.mention)
            rec = guild.get_channel(int(p.get("records_channel") or 0))
            if not isinstance(rec, discord.TextChannel):
                rec = await guild.create_text_channel(RECORDS_CH, category=cat, overwrites=ro, reason=f"{NAME}: 代行実績")
                self.partners.set_records_channel(guild.id, rec.id)
                made.append(rec.mention)
            if p.get("join_log") is not False and not isinstance(guild.get_channel(int(st.get("join_log") or 0)), discord.TextChannel):
                jl = await guild.create_text_channel(JOINLOG_CH, category=cat, overwrites=ro, reason=f"{NAME}: 入退室ログ")
                self.partners.set_setup(guild.id, join_log=jl.id)
                made.append(jl.mention)
            inq = guild.get_channel(int(st.get("inquiry_channel") or 0))
            if not isinstance(inq, discord.TextChannel):
                inq = await guild.create_text_channel(INQUIRY_CH, category=cat, overwrites=ro, reason=f"{NAME}: お問い合わせ")
                self.partners.set_setup(guild.id, inquiry_channel=inq.id)
                await inq.send("## 📩 お問い合わせ\nご注文・お支払い・進み具合で困ったときは、下のボタンからどうぞ（あなたにしか見えないフォームです）。",
                               view=InquiryPanel())
                made.append(inq.mention)
            adm = guild.get_channel(int(st.get("admin_channel") or 0))
            if not isinstance(adm, discord.TextChannel):
                adm = await guild.create_text_channel(ADMIN_CH, category=cat, overwrites=private, reason=f"{NAME}: 持ち主の管理メニュー")
                self.partners.set_setup(guild.id, admin_channel=adm.id)
                await self.post_admin_panel(adm, guild.id)
                try:   # 📖 はじめての人向けに、案内の1枚目を置いておく（続きは「📖 はじめかた」）
                    await adm.send(embed=guide_embed(0).add_field(name="▶ 続きは", value="上の管理メニューの「📖 はじめかた」を押してください（全7ページ）。"))
                except discord.HTTPException:
                    pass
                made.append(adm.mention)
            self.partners.set_setup(guild.id, category=cat.id, admin_channel=adm.id, inquiry_channel=inq.id, channels=chans)
            await self.set_nick(guild, p.get("name") or "")
        except discord.Forbidden:
            return ("⚠️ チャンネルを作る権限がありませんでした。ボットに「チャンネルの管理」「ロールの管理」を付けて、"
                    "管理メニューの「🧩 チャンネル・パネルを直す」を押してください（または `/vp-panel` で手で置けます）。")
        except discord.HTTPException as exc:
            log.warning("vegapro: auto setup failed (%s)", type(exc).__name__)
            return "⚠️ チャンネルの作成に失敗しました。少し待ってから「🧩 チャンネル・パネルを直す」を押してください。"
        return (("作ったもの：" + "・".join(made) + "\n" if made else "") + ("そのまま：" + "・".join(kept) + "\n" if kept else "")
                + f"管理メニューは {adm.mention}（持ち主だけに見えます）。上乗せはそこで決められます（最初は上乗せなし）。")

    async def _member(self, guild, uid: int):
        try:
            return await guild.fetch_member(uid)
        except discord.HTTPException:
            return None

    async def post_admin_panel(self, ch, gid) -> None:
        p = self.partners.get(gid) or {}
        earn = await asyncio.to_thread(vegapro_store.earnings, self.free.A.paypay_gateway, gid)
        await ch.send(status_text(p, earn) + "\n-# このメニューは持ち主だけが押せます。", view=AdminPanel(),
                      allowed_mentions=discord.AllowedMentions.none())

    async def send_menu(self, ia: discord.Interaction) -> None:
        p = self.partners.get(ia.guild_id) or {}
        earn = await asyncio.to_thread(vegapro_store.earnings, self.free.A.paypay_gateway, ia.guild_id)
        badge = vegapro_store.ROLES.get(self.role(ia.guild_id, ia.user.id), "")
        await ia.response.send_message(f"-# あなた：{badge}\n" + status_text(p, earn), view=AdminPanel(), ephemeral=True,
                                       allowed_mentions=discord.AllowedMentions.none())

    # ---- 管理メニューのボタン
    async def admin_action(self, ia: discord.Interaction, key: str) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS.get(key, ("owner", "partner")):
            return await ia.response.send_message(denied_text(key, role), ephemeral=True)
        p = self.partners.get(ia.guild_id)
        if not p:
            return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
        G = self.free.A.paypay_gateway
        if key == "pp":   # ①買い切りメニューの売上を、自分の PayPay に直接受ける（接続）
            if not vegapro_store.bought_games(p):
                return await ia.response.send_message(
                    "💎 **買い切りメニュー**を1つでも買うと、そのメニューの売上を**あなたの PayPay に直接**入れられます。\n"
                    "まず「📅 契約・お支払い」で買い切りのメニューを買ってください。", ephemeral=True)
            return await ia.response.send_message(pay_connect_text(p, G, ia.guild_id), view=PayConnectView(ia.guild_id),
                                                  ephemeral=True)
        if key == "joinlog":
            on = p.get("join_log") is False   # 既定はオン（False のときだけオフ）
            self.partners.set_flag(ia.guild_id, "join_log", None if on else False)
            self.audit(ia, "joinlog", "オン" if on else "オフ")
            if on and ia.guild:
                await self.ensure_join_log(ia.guild)
            return await ia.response.send_message("📥 入退室ログを **オン** にしました（入った・抜けたを「📥｜入退室ログ」に流します）。"
                                                  if on else "📥 入退室ログを **オフ** にしました（チャンネルは残しています）。", ephemeral=True)
        if key == "guide":
            return await ia.response.send_message(embed=guide_embed(0), view=guide_view(0), ephemeral=True)
        if key == "markup":
            return await ia.response.send_modal(MarkupModal(p.get("markup") or {}))
        if key == "earn":
            earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
            code = await asyncio.to_thread(self.partners.ref_code, ia.guild_id)
            return await ia.response.send_message(
                earn_text(earn) + f"\n\n🤝 **紹介コード** `{code}`：このコードで {NAME} を始めたサーバーの注文の基本料金の "
                f"{vegapro_store.REFERRAL_PCT}% が、{vegapro_store.REFERRAL_DAYS}日間あなたの取り分に入ります（お店が出します）。",
                view=withdraw_view(earn["can_withdraw"] and role == "partner", earn.get("payout_min")), ephemeral=True)
        if key == "statement":
            rows = await asyncio.to_thread(vegapro_store.statement, G, ia.guild_id, 1000)
            data = vegapro_store.statement_csv(rows).encode("utf-8")
            return await ia.response.send_message("## 📒 明細（新しい順・20件）\n" + statement_text(rows)
                                                  + "\n-# ✅＝取り分が確定・⏳＝確定待ち。全部はファイル（CSV・Excel で開けます）。",
                                                  file=discord.File(io.BytesIO(data), f"vegapro_{ia.guild_id}.csv"), ephemeral=True)
        if key == "audit":
            return await ia.response.send_message("## 📜 操作の記録（新しい順）\n" + audit_text(p), ephemeral=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
        if key == "refund":
            rows = await asyncio.to_thread(vegapro_store.statement, G, ia.guild_id, 50)
            v = refund_view(rows)
            return await ia.response.send_message(
                "↩️ **返金の依頼**：注文を選んで理由を書くと、TN SHOP に届きます。返金するかは TN SHOP が決めます（返金した注文の取り分は消えます）。"
                if v.children else "返金を依頼できる（支払い済みの）注文がありません。", view=v if v.children else discord.utils.MISSING, ephemeral=True)
        if key == "block":
            n = len(p.get("blocked") or [])
            return await ia.response.send_message(f"🚫 **このサーバーでのブロック**（いま {n}人）：選んだ人は、このサーバーのパネルから注文できなくなります。"
                                                  "ブロックすると TN SHOP にも知らせます。", view=block_view(), ephemeral=True)
        if key == "close":
            return await ia.response.send_modal(CloseModal())
        if key == "ai":
            on = p.get("ticket_ai") is False   # 既定はオン（False のときだけオフ）
            self.partners.set_flag(ia.guild_id, "ticket_ai", None if on else False)
            self.audit(ia, "ai", "オン" if on else "オフ")
            return await ia.response.send_message("🤖 お問い合わせへの AI の自動返信を **オン** にしました（送った人にすぐ答え、ここにも残します）。"
                                                  if on else "🤖 お問い合わせへの AI の自動返信を **オフ** にしました。", ephemeral=True)
        if key == "plan":
            earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
            pl = vegapro_store.plan_of(p)
            cart = vegapro_store.buy_cart(p)
            need = pl["monthly"] or (pl["kind"] == "buy" and bool(cart))
            rest = [k for k in vegapro_store.KEYS if k not in vegapro_store.bought_games(p)]
            if pl["kind"] == "buy" and rest and not cart:   # 買い切り：まだ買っていないメニューを買い足す
                return await ia.response.send_message(
                    vegapro_store.contract_text(p) + f"\n\n➕ **メニューを買い足す**（1つ {vegapro_store.FEE_EACH:,}円・先払い）",
                    view=buy_games_view(rest), ephemeral=True)
            return await ia.response.send_message(
                vegapro_store.contract_text(p) + ("\n-# 月額は払うと30日延びます（期限の前に払っても、残りの日数に足します）。" if pl["monthly"] else "")
                + "\n\n**プラン**\n" + vegapro_store.plans_text()
                + ("\n-# プランを変えられるのは、いまの有料期間が終わっているとき（または無料のとき）です。" if not can_switch_plan(p) else ""),
                view=(plan_view(need and pl["fee"] > 0, need and pl["fee"] > 0 and earn["due"] >= pl["fee"], pl["fee"], can_switch_plan(p))
                      if (need or can_switch_plan(p)) else discord.utils.MISSING),
                ephemeral=True)
        if key == "coupon":
            text = await asyncio.to_thread(coupon_lines, p, lambda c: vegapro_store.coupon_used(G, ia.guild_id, c))
            return await ia.response.send_message(
                "## 🎟 サーバークーポン\nお客さんが支払い画面の「🎟 クーポンを使う」で入れると値引きされます（にゃんこ・ツムツム・ぷにぷに）。\n"
                f"**値引きの分は、このサーバーの取り分から引きます**（お支払い額の {vegapro_store.COUPON_MAX_OFF}% まで）。\n" + text,
                view=coupon_view(), ephemeral=True)
        if key == "look":
            if not vegapro_store.is_paid(p):
                return await ia.response.send_message(
                    "🖼 パネルの見た目（見出し・説明・画像・色）を自由に変えられるのは、**お金を払ったプラン**だけです。\n"
                    "➕Plus・🚀Max・💎買い切り のいずれかで使えます（「📅 契約・お支払い」から）。", ephemeral=True)
            return await ia.response.send_message("🖼 見た目を変えるパネルを選んでください（見出し・説明文・画像・右上の画像・色）。",
                                                  view=look_view(), ephemeral=True)
        if key == "games":
            return await ia.response.send_message("🎮 このサーバーで売るものを選んでください。外したものはパネルから注文できなくなります。",
                                                  view=games_view(vegapro_store.selling(p)), ephemeral=True)
        if key == "sales":
            return await ia.response.send_message(await asyncio.to_thread(sales_text, G, ia.guild_id), ephemeral=True)
        if key == "staff":
            return await ia.response.send_message(
                "🧑‍💼 **スタッフ**：管理チャンネルが見え、売上・クーポン・パネルの見た目・直す・受付の停止ができます。\n"
                "お金のこと（取り分・出金・契約・上乗せ）とスタッフの変更は、持ち主だけです。\n"
                f"いま：{'・'.join(f'<@{u}>' for u in p.get('staff') or []) or 'なし'}",
                view=staff_view(p.get("staff") or []), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        if key == "owner":
            earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
            return await ia.response.send_message(owner_detail(p, earn), view=owner_view(), ephemeral=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
        if key == "toggle":
            if p.get("suspended") and role != "owner":
                return await ia.response.send_message("⛔ TN SHOP が受付を止めているため、再開できません。TN SHOP にお問い合わせください。", ephemeral=True)
            on = not p.get("active")
            self.partners.set_active(ia.guild_id, on)
            self.audit(ia, "toggle", "再開" if on else "停止")
            await ia.response.send_message("🟢 受付を再開しました。" if on else "⏸ 受付を止めました（パネルから新しい注文ができなくなります）。", ephemeral=True)
            await self.refresh_menu(ia)
            return await self.sync_panels(only=ia.guild_id)
        if key == "repair":
            await ia.response.defer(ephemeral=True, thinking=True)
            return await ia.followup.send(await self.auto_setup(ia.guild), ephemeral=True)

    async def save_games(self, ia: discord.Interaction, games: list) -> None:
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        try:
            keep = await asyncio.to_thread(self.partners.set_games, ia.guild_id, games)
        except ValueError:
            return await ia.response.send_message("1つ以上選んでください。", ephemeral=True)
        if keep is None:
            return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
        self.audit(ia, "games", "・".join(LABELS[k] for k in keep))
        await ia.response.defer(ephemeral=True, thinking=True)
        text = await self.auto_setup(ia.guild) if ia.guild else ""
        await ia.followup.send("✅ 売るもの：" + "・".join(LABELS[k] for k in keep) + "\n" + text
                               + "\n-# 外したものの代行チャンネルは残しています（いらなければ消してください）。", ephemeral=True)

    # ---- 契約料（月額・買い切り）
    async def pay_fee(self, ia: discord.Interaction) -> None:
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        if not await asyncio.to_thread(self.free.pay_ready):
            return await ia.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(ia.user.id)
        s_, d, _r = await asyncio.to_thread(self.free.shop._call, ia.user.id, "post", "/api/vp/fee/order", {"gid": str(ia.guild_id)})
        if s_ != 200 or not d.get("order"):
            return await ia.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        amount = int(d.get("amount") or 0)
        await ia.followup.send(f"📅 **{NAME} の契約**：**{amount:,}円**\n" + B.pay_steps(self.free, amount, "入金を確認でき次第、契約を更新します。"),
                               ephemeral=True, view=B.PayView(self, str(d["order"]), amount))

    async def choose_plan(self, ia: discord.Interaction, kind: str) -> None:
        """持ち主がプランを選ぶ（Plus・Max・買い切り）。選んだら、そのままお支払いのボタンを出す。"""
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        p = self.partners.get(ia.guild_id) or {}
        if kind not in vegapro_store.SELF_PLANS or not can_switch_plan(p):
            return await ia.response.send_message("いまはプランを変えられません（払った期間の途中です）。期間が終わってから選んでください。", ephemeral=True)
        self.partners.set_plan(ia.guild_id, kind, 0)
        p = self.partners.get(ia.guild_id) or {}
        pl = vegapro_store.plan_of(p)
        self.audit(ia, "plan", vegapro_store.contract_text(p))
        if kind == "buy":   # 2026-12-09 買い切りはメニューごと：まず買うメニューを選ぶ
            return await ia.response.send_message(
                f"💎 **買い切り**：買うメニューを選んでください（1つ {vegapro_store.FEE_EACH:,}円・全部で {vegapro_store.fee_quote(vegapro_store.KEYS):,}円）。\n"
                "買ったメニューは上乗せが自由になります。買っていないメニューは 🆓 無料と同じ（上乗せなし）で売れます。あとから買い足せます。",
                view=buy_games_view(list(vegapro_store.KEYS)), ephemeral=True)
        G = self.free.A.paypay_gateway
        earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
        await ia.response.send_message(f"✅ **{pl['label']}** を選びました（先払い）。\n" + vegapro_store.contract_text(p)
                                       + "\n下の「💳 払う」でお支払いが確認できた時点で切り替わります。それまでは 🆓 無料のまま、お店はふつうに動きます。",
                                       view=plan_view(True, earn["due"] >= pl["fee"], pl["fee"]), ephemeral=True)
        await owner_post(self.main, f"📅 {NAME}：{p.get('name') or ia.guild_id} が **{pl['label']}** を選びました（先払い・お支払い待ち）。")
        await self.sync_panels(only=ia.guild_id)

    async def buy_select(self, ia: discord.Interaction, games: list) -> None:
        """買い切り：選んだメニューをカートに入れて、お支払いのボタンを出す。"""
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        try:
            pl = self.partners.set_buy_cart(ia.guild_id, games)
        except ValueError:
            return await ia.response.send_message("買えるメニューを選んでください（もう買ってあるものは選べません）。", ephemeral=True)
        if pl is None:
            return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
        p = self.partners.get(ia.guild_id) or {}
        self.audit(ia, "plan", vegapro_store.contract_text(p))
        earn = await asyncio.to_thread(vegapro_store.earnings, self.free.A.paypay_gateway, ia.guild_id)
        await ia.response.send_message(vegapro_store.contract_text(p) + "\n下の「💳 払う」でお支払いが確認できた時点で、選んだメニューが使えるようになります。",
                                       view=plan_view(True, earn["due"] >= pl["fee"], pl["fee"]), ephemeral=True)
        await owner_post(self.main, f"💎 {NAME}：{p.get('name') or ia.guild_id} が買い切りで "
                                    f"{'・'.join(vegapro_store.LABEL_JA.get(k, k) for k in vegapro_store.buy_cart(p))} を選びました（{pl['fee']:,}円・お支払い待ち）。")

    async def pay_fee_from_earnings(self, ia: discord.Interaction) -> None:
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        G = self.free.A.paypay_gateway
        self._fee_lock = getattr(self, "_fee_lock", None) or asyncio.Lock()
        async with self._fee_lock:   # 確かめる〜引く〜延ばす を1つずつ（二度押しで2回引かない）
            p = self.partners.get(ia.guild_id) or {}
            pl = vegapro_store.plan_of(p)
            cart = vegapro_store.buy_cart(p)
            if not (pl["monthly"] or (pl["kind"] == "buy" and cart)):
                return await ia.response.send_message("いま払う契約料はありません。", ephemeral=True)
            if pl["kind"] == "buy":
                pl["fee"] = vegapro_store.fee_quote(cart)   # 買い切りはカートの金額（台帳が正）
            earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
            if pl["fee"] <= 0 or earn["due"] < pl["fee"] or earn["request"]:
                return await ia.response.send_message("取り分が足りないか、出金の申請中です。", ephemeral=True)
            await asyncio.to_thread(self.partners.record_payout, ia.guild_id, pl["fee"], "契約料に充当")
            new = await asyncio.to_thread(self.partners.extend, ia.guild_id, vegapro_store.RENT_DAYS, "取り分から",
                                          cart if pl["kind"] == "buy" else None)
        self.audit(ia, "fee", f"取り分から {pl['fee']:,}円")
        await ia.response.send_message("✅ 取り分から払いました。\n" + vegapro_store.contract_text({**p, "plan": new}), ephemeral=True)
        await self.send_receipt(ia.guild_id, pl["fee"], "取り分から", f"earn{int(time.time())}")
        await owner_post(self.main, f"📅 {NAME}：{p.get('name') or ia.guild_id} が契約料 {pl['fee']:,}円 を取り分から払いました。")

    async def send_product(self, interaction: discord.Interaction, order_id: str, result: dict):
        if result.get("product") == "vp_fee":   # 契約料を払った直後
            p = self.partners.get(result.get("gid")) or {}
            if await self.send_receipt(result.get("gid"), vegapro_store.plan_of(p)["fee"], "お支払い", order_id):
                await owner_post(self.main, f"📅 {NAME}：{p.get('name') or result.get('gid')} が契約料を払いました（{vegapro_store.contract_text(p)}）。")
            return await self._reply(interaction, "✅ お支払いを確認しました。\n" + vegapro_store.contract_text(p), ephemeral=True)
        return await super().send_product(interaction, order_id, result)

    # ---- サーバークーポン
    async def make_coupon(self, ia: discord.Interaction, off: str, uses: str, days: str) -> None:
        if not self.can(ia.guild_id, ia.user.id, "coupon"):
            return await ia.response.send_message(denied_text("coupon", self.role(ia.guild_id, ia.user.id)), ephemeral=True)
        try:
            yen, pct = parse_off(off)
            code = await asyncio.to_thread(self.partners.create_coupon, ia.guild_id, yen, pct, int(uses), int(days))
        except ValueError:
            return await ia.response.send_message(f"⚠️ 書き方を確かめてください（値引きは「100円」か「10%」・{vegapro_store.COUPON_MAX_OFF}%まで、回数と日数は数字）。",
                                                  ephemeral=True)
        self.audit(ia, "coupon", f"{code} {off}引き {uses}回 {days}日")
        await ia.response.send_message(f"✅ クーポン `{code}` を作りました。お客さんに配ってください（支払い画面の「🎟 クーポンを使う」で入れます）。",
                                       ephemeral=True)

    # ---- パネルの見た目
    async def send_panel(self, ch, key: str, pay: bool, p: dict, gid):
        content, embed, view = panel_message(key, pay, p)
        msg = await ch.send(content or None, embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        self.partners.set_panel_msg(gid, key, ch.id, msg.id)
        return msg

    async def render_panel(self, guild, key: str) -> str:
        """置いてあるパネルを、いまの見た目に書きかえる（見つからなければ、そのゲームのチャンネルに置き直す）。"""
        p = self.partners.get(guild.id) or {}
        st = p.get("setup") or {}
        pay = await asyncio.to_thread(self.free.pay_ready)
        content, embed, view = panel_message(key, pay, p)
        cid, mid = (st.get("msgs") or {}).get(key) or (0, 0)
        ch = guild.get_channel(int(cid or (st.get("channels") or {}).get(key) or 0))
        if not isinstance(ch, discord.TextChannel):
            return "パネルのチャンネルが見つかりません。「🧩 チャンネル・パネルを直す」を押してください。"
        try:
            if mid:
                await ch.get_partial_message(int(mid)).edit(content=content or None, embed=embed, view=view)
                return f"✅ {ch.mention} のパネルを書きかえました。"
        except discord.HTTPException:
            pass
        await self.send_panel(ch, key, pay, p, guild.id)
        return f"✅ {ch.mention} にパネルを置き直しました。"

    async def save_look(self, ia: discord.Interaction, key: str, title: str, desc: str, image: str, color: str, thumb: str = "") -> None:
        if not self.can(ia.guild_id, ia.user.id, "look"):
            return await ia.response.send_message(denied_text("look", self.role(ia.guild_id, ia.user.id)), ephemeral=True)
        if not vegapro_store.is_paid(self.partners.get(ia.guild_id)):
            return await ia.response.send_message("🖼 パネルの見た目を変えられるのは、**お金を払ったプラン**（➕Plus・🚀Max・💎買い切り）だけです。", ephemeral=True)
        try:
            await asyncio.to_thread(self.partners.set_look, ia.guild_id, key, title, desc, image, parse_color(color), thumb)
            self.audit(ia, "look", LABELS[key])
        except ValueError:
            return await ia.response.send_message("⚠️ 画像は https:// で始まるURL、色は #ff66aa のように書いてください。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        await ia.followup.send(await self.render_panel(ia.guild, key) if ia.guild else "保存しました。", ephemeral=True)

    async def set_nick(self, guild, shop: str) -> None:
        """このサーバーでのボットの名前を「お店の名前｜自販機」にする（権限が無ければそのまま）。"""
        if not shop:
            return
        try:
            await guild.me.edit(nick=f"{shop}｜自販機"[:32])
        except (discord.HTTPException, AttributeError, TypeError):
            pass

    # ---- お問い合わせ
    async def ticket_begin(self, interaction: discord.Interaction, order_id: str = ""):
        """提携サーバーにチケットは作らない：「この注文について相談」などは、そのサーバーのお問い合わせへ（DM からは注文のサーバーへ）。"""
        gid = str(interaction.guild_id or "")
        if not gid and order_id:
            o = self.free.order(order_id)
            if o and o.get("user") and int(o["user"]) == interaction.user.id:   # 本人の注文のときだけ
                gid = str(o.get("vp") or "")
        await interaction.response.send_modal(InquiryModal(gid, order_id))

    async def inquiry(self, ia: discord.Interaction, body: str, gid: str = "", order_id: str = "") -> None:
        gid = str(ia.guild_id or gid or "")
        p = self.partners.get(gid) if gid else None
        cid = int(((p or {}).get("setup") or {}).get("admin_channel") or 0)
        if not cid:
            return await ia.response.send_message("いまはお問い合わせを受け付けていません。", ephemeral=True)
        self._inq_at = getattr(self, "_inq_at", {})
        if time.time() - self._inq_at.get(ia.user.id, 0) < 60:   # 連投よけ（AI の費用・管理チャンネルが埋まるのを防ぐ）
            return await ia.response.send_message("お問い合わせは1分に1回までです。少し待ってからお試しください。", ephemeral=True)
        self._inq_at[ia.user.id] = time.time()
        if len(self._inq_at) > 2000:
            self._inq_at = dict(list(self._inq_at.items())[-500:])
        if order_id:
            body = f"（注文 {order_id[:8]} について）\n{body}"
        v = discord.ui.View(timeout=None)
        v.add_item(ForwardButton(gid))
        try:
            ch = self.get_channel(cid) or await self.fetch_channel(cid)
            await ch.send(f"📩 **お問い合わせ**：{ia.user.mention}（{ia.user}）\n>>> {body[:800]}", view=v,
                          allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            return await ia.response.send_message("⚠️ 送れませんでした。少し待ってからお試しください。", ephemeral=True)
        ai = (p or {}).get("ticket_ai") is not False
        await ia.response.send_message("✅ 送りました。サーバーの管理者から DM などでご連絡します。"
                                       + ("\n🤖 AI がまずお答えします（少しお待ちください）…" if ai else ""), ephemeral=True)
        if ai:   # 🤖 AI（Haiku）がまず答える：本人にだけ見える返事＋管理チャンネルにも残す
            text = await asyncio.to_thread(qa.ticket_reply, self.free.A, self.free, ia.user.id, "お問い合わせ", body,
                                           self.active.get(ia.user.id), "partner", (p or {}).get("name") or "")
            if text:
                try:
                    await ia.followup.send(f"{qa.TICKET_HEAD}\n{text}\n{qa.TICKET_TAIL}", ephemeral=True)
                    await ch.send(f"{qa.TICKET_HEAD}（{ia.user} に答えた内容）\n{text[:1500]}", allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    log.warning("vegapro: inquiry ai reply failed")

    async def forward_inquiry(self, ia: discord.Interaction, gid: str) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in ("owner", "partner", "staff"):
            return await ia.response.send_message(denied_text("repair", role), ephemeral=True)
        p = self.partners.get(gid) or {}
        text = (ia.message.content if ia.message else "")[:1500]
        await ia.response.defer(ephemeral=True, thinking=True)   # お店への知らせに時間がかかっても「失敗」にしない
        ok = await owner_post(self.main, f"📩 **{NAME}（{p.get('name') or gid}）から回ってきたお問い合わせ**\n{text}")
        if ok and ia.message:
            try:
                await ia.message.edit(content=text + "\n-# 🔁 TN SHOP に回しました。", view=None)
            except discord.HTTPException:
                pass
        await ia.followup.send("🔁 TN SHOP に回しました。" if ok else "⚠️ 回せませんでした。", ephemeral=True)

    async def show_terms(self, interaction: discord.Interaction):
        """利用規約：先頭に「このサーバーでは TN SHOP が代行する」ことを書き足す。"""
        p = self.partners.get(interaction.guild_id) if interaction.guild_id else None
        parts = [TERMS_HEAD.format(name=(p or {}).get("name") or "このサーバー")] + B.terms.chunks()
        embeds = [discord.Embed(title=B.terms.TITLE if i == 1 else None, description=t[:4000], color=0x5865F2) for i, t in enumerate(parts)]
        embeds[-1].set_footer(text=B.terms.UPDATED)
        await interaction.response.send_message(embeds=embeds[:10], ephemeral=True)

    # ---- 定期の見回り（契約の期限・週1の売上レポート）
    async def housekeeping(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        G = self.free.A.paypay_gateway
        jst = time.gmtime(now + 9 * 3600)
        week = time.strftime("%G-W%V", jst)
        try:
            await self.price_watch()
        except Exception:  # noqa: BLE001
            log.exception("vegapro: price watch failed")
        for gid, p in self.partners.all().items():
            pl = vegapro_store.plan_of(p)
            owner = int(p.get("owner") or 0)
            try:
                if p.get("closing"):
                    continue
                if pl["monthly"] and pl["until"] > 0:
                    left = pl["until"] - now
                    if p.get("autopay") and 0 < left <= 86400 and pl["fee"] > 0:   # 自動更新：期限の前日に取り分から
                        self._fee_lock = getattr(self, "_fee_lock", None) or asyncio.Lock()
                        paid = False
                        async with self._fee_lock:   # ボタンの「取り分から払う」と同時に引かない
                            cur = vegapro_store.plan_of(self.partners.get(gid))
                            earn = await asyncio.to_thread(vegapro_store.earnings, G, gid)
                            if cur["until"] == pl["until"] and earn["due"] >= pl["fee"] and not earn["request"]:
                                self.partners.record_payout(gid, pl["fee"], "契約料に充当（自動更新）")
                                self.partners.extend(gid, vegapro_store.RENT_DAYS, "自動更新")
                                self.partners.audit(gid, 0, "", "fee", f"自動更新 {pl['fee']:,}円")
                                paid = True
                        if paid:
                            await self.send_receipt(gid, pl["fee"], "取り分から自動更新", f"auto{gid}{int(pl['until'])}")
                            continue
                    if 0 < left <= vegapro_store.REMIND_DAYS * 86400 and not (p.get("plan") or {}).get("reminded"):
                        self.partners.mark(gid, "reminded", now)
                        await self.dm(owner, f"📅 **{NAME}（{p.get('name') or gid}）の月額の期限が近づいています**\n"
                                             f"{vegapro_store.contract_text(p, now)}\n管理メニューの「📅 契約・お支払い」から払えます（取り分からも払えます）。")
                    if pl["until"] <= now and not (p.get("plan") or {}).get("expired_told"):   # 先払い：期限が来たら無料に戻る（受付は止めない）
                        self.partners.mark(gid, "expired_told", now)
                        await self.dm(owner, f"📅 **{NAME}（{p.get('name') or gid}）の月額の期限が切れたので、🆓 無料プランに戻りました。**\n"
                                             "お店はそのまま動いていますが、上乗せ（取り分）は付きません。"
                                             "管理メニューの「📅 契約・お支払い」から払うと、すぐ元のプランに戻ります（たまっている取り分は出金できます）。")
                        await owner_post(self.main, f"📅 {NAME}：{p.get('name') or gid} の月額が切れて 🆓 無料に戻りました。")
                day = time.strftime("%Y-%m-%d", jst)
                if p.get("checked") != day and owner:   # 1日1回の点検
                    self.partners.set_flag(gid, "checked", day)
                    probs = await self.daily_check(gid, p)
                    if probs:
                        await self.dm(owner, f"🩺 **{NAME}（{p.get('name') or gid}）の点検で見つかったこと**\n" + "\n".join(f"・{x}" for x in probs)
                                             + "\n管理メニューの「🧩 一括設置・直す」で直せます（権限はサーバーの設定から）。")
                if jst.tm_wday == 0 and jst.tm_hour >= 9 and p.get("last_report") != week and owner:   # 月曜の朝9時すぎ
                    self.partners.mark(gid, "last_report", week)
                    earn = await asyncio.to_thread(vegapro_store.earnings, G, gid)
                    await self.dm(owner, f"📰 **{NAME} 週のまとめ（{p.get('name') or gid}）**\n"
                                         + await asyncio.to_thread(sales_text, G, gid) + "\n" + earn_text(earn))
            except Exception:  # noqa: BLE001  1つのサーバーの失敗でほかを止めない
                log.exception("vegapro: housekeeping failed (%s)", gid)

    async def save_staff(self, ia: discord.Interaction, uids: list) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["staff"]:
            return await ia.response.send_message(denied_text("staff", role), ephemeral=True)
        before = set((self.partners.get(ia.guild_id) or {}).get("staff") or [])
        keep = await asyncio.to_thread(self.partners.set_staff, ia.guild_id, uids)
        if keep is None:
            return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        await self.staff_access(ia.guild, set(keep), before - set(keep))
        self.audit(ia, "staff", "・".join(str(u) for u in keep) or "なし")
        await ia.followup.send("✅ スタッフ：" + ("・".join(f"<@{u}>" for u in keep) or "なし"), ephemeral=True,
                               allowed_mentions=discord.AllowedMentions.none())

    async def staff_access(self, guild, add: set, remove: set) -> None:
        """管理チャンネルを、スタッフにも見えるようにする／外した人から隠す（権限が無ければ何もしない）。"""
        if guild is None:
            return
        p = self.partners.get(guild.id) or {}
        ch = guild.get_channel(int((p.get("setup") or {}).get("admin_channel") or 0))
        if not isinstance(ch, discord.TextChannel):
            return
        for uid, on in [(u, True) for u in add] + [(u, False) for u in remove]:
            m = guild.get_member(int(uid))
            if m is None:
                continue
            try:
                if on:
                    await ch.set_permissions(m, view_channel=True, send_messages=True, read_message_history=True, reason=f"{NAME}: スタッフ")
                else:
                    await ch.set_permissions(m, overwrite=None, reason=f"{NAME}: スタッフから外す")
            except discord.HTTPException:
                pass

    async def owner_plan(self, ia: discord.Interaction, kind: str, fee: str, days: str) -> None:
        if ia.user.id not in self.cfg.owners:
            return await ia.response.send_message(denied_text("owner", self.role(ia.guild_id, ia.user.id)), ephemeral=True)
        k = {"無料": "free", "月額": "rent", "買い切り": "buy", "plus": "plus", "max": "max", "Plus": "plus", "Max": "max",
             "free": "free", "rent": "rent", "buy": "buy"}.get(kind.strip())
        try:
            if not k:
                raise ValueError
            self.partners.set_plan(ia.guild_id, k, int(unicodedata.normalize("NFKC", fee).replace(",", "").replace("円", "") or 0))
            if days.strip():
                self.partners.extend(ia.guild_id, int(unicodedata.normalize("NFKC", days)), note="TN SHOP が追加")
        except ValueError:
            return await ia.response.send_message("⚠️ 種類は「無料・Plus・Max・買い切り」（金額を空にするとプランの値段）。", ephemeral=True)
        p = self.partners.get(ia.guild_id) or {}
        self.audit(ia, "plan", vegapro_store.contract_text(p))
        await ia.response.send_message("✅ " + vegapro_store.contract_text(p), ephemeral=True)
        await self.sync_panels(only=ia.guild_id)

    async def owner_suspend(self, ia: discord.Interaction, why: str) -> None:
        if ia.user.id not in self.cfg.owners:
            return await ia.response.send_message(denied_text("owner", self.role(ia.guild_id, ia.user.id)), ephemeral=True)
        self.partners.suspend(ia.guild_id, why.strip() or None)
        self.audit(ia, "suspend", why.strip() or "解除")
        p = self.partners.get(ia.guild_id) or {}
        await ia.response.send_message(f"⛔ 受付を止めました（理由：{why.strip()}）。持ち主は解除できません。" if why.strip() else "✅ 停止を解除しました。",
                                       ephemeral=True)
        if p.get("owner"):
            await self.dm(int(p["owner"]), f"⛔ **{NAME}（{p.get('name') or ia.guild_id}）：TN SHOP が受付を止めました**\n理由：{why.strip()}"
                          if why.strip() else f"✅ **{NAME}（{p.get('name') or ia.guild_id}）：TN SHOP による停止が解除されました。**")
        await self.sync_panels(only=ia.guild_id)

    async def sync_panels(self, only=None) -> int:
        """受付の状態（TN SHOP の一時停止・お休み・停止・契約）が変わったパネルを書きかえる。戻り値は書きかえた数。"""
        self._panel_sig = getattr(self, "_panel_sig", {})
        n = 0
        for gid, p in self.partners.all().items():
            if only is not None and str(gid) != str(only):
                continue
            sig = tuple(stop_reason(k, p) for k in vegapro_store.KEYS)
            if self._panel_sig.get(gid) == sig and only is None:
                continue
            first = gid not in self._panel_sig
            self._panel_sig[gid] = sig
            if first and only is None:   # 起動して最初の1回は覚えるだけ（再起動のたびに全部書きかえない）
                continue
            guild = self.get_guild(int(gid))
            if guild is None:
                continue
            for k in vegapro_store.selling(p) + [x for x in vegapro_store.KEYS if x not in vegapro_store.selling(p)]:
                if ((p.get("setup") or {}).get("msgs") or {}).get(k):
                    try:
                        await self.render_panel(guild, k)
                        n += 1
                    except Exception:  # noqa: BLE001
                        log.exception("vegapro: panel sync failed (%s %s)", gid, k)
        return n

    # ---- 自動更新・返金の依頼・ブロック・解約・一斉お知らせ・領収書
    async def toggle_autopay(self, ia: discord.Interaction) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["autopay"]:
            return await ia.response.send_message(denied_text("autopay", role), ephemeral=True)
        on = not (self.partners.get(ia.guild_id) or {}).get("autopay")
        self.partners.set_flag(ia.guild_id, "autopay", True if on else None)
        self.audit(ia, "autopay", "オン" if on else "オフ")
        await ia.response.send_message("🔁 自動更新を**オン**にしました：月額の期限の前日に、取り分が足りていれば取り分から払います。"
                                       if on else "🔁 自動更新を**オフ**にしました。", ephemeral=True)

    async def request_refund(self, ia: discord.Interaction, order_id: str, why: str) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["refund"]:
            return await ia.response.send_message(denied_text("refund", role), ephemeral=True)
        o = await asyncio.to_thread(self.free.order, order_id)
        if not o or str(o.get("vp")) != str(ia.guild_id):
            return await ia.response.send_message("その注文は、このサーバーの注文ではありません。", ephemeral=True)
        p = self.partners.get(ia.guild_id) or {}
        v = discord.ui.View(timeout=None)
        v.add_item(RefundDoneButton("ok", str(ia.guild_id), order_id))
        v.add_item(RefundDoneButton("no", str(ia.guild_id), order_id))
        await ia.response.defer(ephemeral=True, thinking=True)   # お店への知らせに時間がかかっても「失敗」にしない
        sent = await owner_post(self.main, f"↩️ **{NAME} 返金の依頼**：{p.get('name') or ia.guild_id}（{vegapro_store.ROLES.get(role)} {ia.user}）\n"
                                           f"注文 `{order_id}`：{str(o.get('summary') or '')[:80]}・{int(o.get('amount') or 0):,}円"
                                           f"（取り分 {int(o.get('vp_markup') or 0):+,}円）\n理由：{why[:400]}\n"
                                           "-# 返金は管理パネル「🧾 注文・売上」から。終わったら下のボタンで持ち主に知らせます。", v)
        self.audit(ia, "refund", f"{order_id[:8]} {why[:60]}")
        await ia.followup.send("✅ TN SHOP に返金の依頼を送りました。結果は DM でお知らせします。" if sent else "⚠️ 送れませんでした。", ephemeral=True)

    async def save_block(self, ia: discord.Interaction, uids: list, on: bool) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["block"]:
            return await ia.response.send_message(denied_text("block", role), ephemeral=True)
        for u in uids:
            if on and (int(u) in {int(o) for o in self.cfg.owners} or self.role(ia.guild_id, u) in ("partner", "staff")):
                continue   # TN SHOP の管理者・持ち主・スタッフはブロックしない
            self.partners.set_blocked(ia.guild_id, u, on)
        self.audit(ia, "block" if on else "unblock", "・".join(str(u) for u in uids))
        await ia.response.defer(ephemeral=True, thinking=True)   # お店への知らせに時間がかかっても「失敗」にしない
        if on:
            p = self.partners.get(ia.guild_id) or {}
            await owner_post(self.main, f"🚫 {NAME}（{p.get('name') or ia.guild_id}）で、{ia.user} が " + "・".join(f"<@{u}>（{u}）" for u in uids)
                             + " をブロックしました（そのサーバーだけ。全体で止めるなら TN SHOP の管理パネルから）。")
        await ia.followup.send(("🚫 ブロックしました：" if on else "✅ ブロックを解きました：") + "・".join(f"<@{u}>" for u in uids),
                                       ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def close_partner(self, ia: discord.Interaction, confirm: str, dest: str) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["close"]:
            return await ia.response.send_message(denied_text("close", role), ephemeral=True)
        if confirm.strip() != "解約":
            return await ia.response.send_message("解約しませんでした（「解約」と入れると解約します）。", ephemeral=True)
        G = self.free.A.paypay_gateway
        self.partners.set_active(ia.guild_id, False)
        self.partners.set_flag(ia.guild_id, "closing", time.time())
        self.audit(ia, "close", dest or "")
        earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
        line = ""
        await ia.response.defer(ephemeral=True, thinking=True)   # お店への知らせに時間がかかっても「失敗」にしない
        if earn["due"] > 0 and dest.strip() and not earn["request"]:
            req = self.partners.request_payout(ia.guild_id, earn["due"], dest, ia.user.id, final=True)
            await owner_post(self.main, f"💸 **{NAME} 解約の精算**：{earn['due']:,}円 → `{req['dest']}`", payout_view(ia.guild_id, req["id"]))
            line = f"\n残りの取り分 **{earn['due']:,}円** の精算を申請しました（{dest}）。"
        elif earn["due"] > 0:
            line = f"\n残りの取り分 {earn['due']:,}円 があります。受け取り先を書いて、もう一度「🚪 解約」を押すと精算を申請します。"
        p = self.partners.get(ia.guild_id) or {}
        await owner_post(self.main, f"🚪 **{NAME} 解約**：{p.get('name') or ia.guild_id}（{ia.user}）。受付を止めました。{line}")
        await ia.followup.send("🚪 解約しました。受付を止めました（パネルは「停止中」になります）。" + line
                                       + "\n-# ボットはサーバーから外してかまいません。また使うときは TN SHOP にご連絡ください。", ephemeral=True)
        await self.sync_panels(only=ia.guild_id)

    async def broadcast(self, text: str) -> int:
        """全提携サーバーの管理チャンネルにお知らせを送る。戻り値は送れた数。"""
        n = 0
        for gid, p in self.partners.all().items():
            cid = int((p.get("setup") or {}).get("admin_channel") or 0)
            if not cid or p.get("closing"):
                continue
            try:
                ch = self.get_channel(cid) or await self.fetch_channel(cid)
                await ch.send(text[:1900], allowed_mentions=discord.AllowedMentions.none())
                n += 1
            except discord.HTTPException:
                log.warning("vegapro: broadcast failed (%s)", gid)
        return n

    async def send_receipt(self, gid, yen: int, how: str, key: str) -> bool:
        """契約料の領収書を持ち主に DM（同じ支払いは1回だけ）。"""
        mark = f"rcpt:{key}"
        if not gid or self.partners.posted(mark):
            return False
        self.partners.mark_posted(mark)
        p = self.partners.get(gid) or {}
        if p.get("owner"):
            await self.dm(int(p["owner"]), f"🧾 **{NAME} 領収書**\nお店：{p.get('name') or gid}\n日時：{time.strftime('%Y-%m-%d %H:%M')}\n"
                                           f"金額：{int(yen):,}円（{how}）\n内容：契約料\n{vegapro_store.contract_text(p)}\n番号：{str(key)[:12]}\n-# 発行：TN SHOP")
        return True

    async def daily_check(self, gid: str, p: dict) -> list[str]:
        """設定の点検（1日1回）：ボットの権限・パネル・管理チャンネル。問題の一覧を返す。"""
        guild = self.get_guild(int(gid))
        if guild is None:
            return ["ボットがサーバーにいません"]
        probs = []
        me = guild.me
        perms = getattr(me, "guild_permissions", None)
        if perms is not None:
            for name, ja in (("manage_channels", "チャンネルの管理"), ("manage_roles", "ロールの管理"), ("send_messages", "メッセージを送信"),
                             ("embed_links", "埋め込みリンク")):
                if not getattr(perms, name, True):
                    probs.append(f"権限「{ja}」がありません")
        st = p.get("setup") or {}
        if not isinstance(guild.get_channel(int(st.get("admin_channel") or 0)), discord.TextChannel):
            probs.append("管理チャンネルが見つかりません")
        for k in vegapro_store.selling(p):
            if not isinstance(guild.get_channel(int((st.get("channels") or {}).get(k) or 0)), discord.TextChannel):
                probs.append(f"{LABELS[k]} のチャンネルが見つかりません")
        return probs

    async def price_watch(self) -> bool:
        """TN SHOP の基本料金が変わったら、全提携サーバーに知らせる（最初の1回は覚えるだけ）。"""
        import pricing
        now = {k: v for k, v in pricing.PRICES.items() if isinstance(v, (int, float))}
        before = self.partners.meta("prices")
        if before is None:
            self.partners.meta("prices", now)
            return False
        diff = [(k, before.get(k), v) for k, v in now.items() if before.get(k) != v]
        if not diff:
            return False
        self.partners.meta("prices", now)
        lines = "\n".join(f"・{k}：{(b or 0):,}円 → **{v:,}円**" for k, b, v in diff[:15])
        await self.broadcast(f"💴 **TN SHOP の基本料金が変わりました**（{len(diff)}件）\n{lines}\n"
                             "-# このサーバーでの値段は「基本料金＋上乗せ」なので、同じように変わります。")
        return True

    # ---- ①自分の PayPay を接続（買い切りメニューの売上を直接受ける）
    async def pp_connect_action(self, ia: discord.Interaction, gid: str, key: str) -> None:
        if not self.is_partner_admin(gid, ia.user.id):
            return await ia.response.send_message(denied_text("pp", self.role(gid, ia.user.id)), ephemeral=True)
        from discord_free import paypay_login
        G = self.free.A.paypay_gateway
        aid = vegapro_store.pp_account_id(gid)
        if key == "start":
            if paypay_login.FLOW.busy():
                return await ia.response.send_message("いま別のログインの途中です。少し待ってからお試しください。", ephemeral=True)
            return await ia.response.send_modal(PayConnectModal(gid))
        if key == "sms":
            return await ia.response.send_modal(PaySmsModal(gid))
        if key == "clear":
            await asyncio.to_thread(G.clear_mobile_account, aid)
            self.partners.set_flag(gid, "pp_connected", None)
            self.audit_gid(gid, ia, "pp", "接続を解除")
            return await ia.response.send_message("✖ PayPay の接続を解除しました（買い切りの売上は、接続し直すまでお店で受けます）。", ephemeral=True)
        # verify
        await ia.response.defer(ephemeral=True, thinking=True)
        r = await G.mobile_verify(account=aid)
        if r.get("ok"):
            self.partners.set_flag(gid, "pp_connected", True)
            self.audit_gid(gid, ia, "pp", "接続を確認")
            return await ia.followup.send(f"✅ 接続できています（残高 {r.get('balance', 0):,}円）。買い切りメニューの売上は、あなたの PayPay に入ります。", ephemeral=True)
        self.partners.set_flag(gid, "pp_connected", None)
        return await ia.followup.send(f"⚠️ まだ接続できていません：{r.get('reason') or ''}", ephemeral=True)

    async def pp_connect_start(self, ia: discord.Interaction, gid: str, phone: str, password: str) -> None:
        if not self.is_partner_admin(gid, ia.user.id):
            return await ia.response.send_message(denied_text("pp", self.role(gid, ia.user.id)), ephemeral=True)
        from discord_free import paypay_login
        aid = vegapro_store.pp_account_id(gid)
        if not paypay_login.FLOW.start(paypay_login.clean_phone(phone), password, account=aid):
            return await ia.response.send_message("いまログインの途中か、少し待つ必要があります。あとでお試しください。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        state = await paypay_login.FLOW.wait(150)
        if state == "done" and paypay_login.FLOW.mine(aid):   # SMS なしで終わったときも、つながったことにする
            self.partners.set_flag(gid, "pp_connected", True)
            self.audit_gid(gid, ia, "pp", "接続した")
        await ia.followup.send(self._pp_connect_state(gid, state), ephemeral=True, view=PayConnectView(gid))

    async def pp_connect_sms(self, ia: discord.Interaction, gid: str, link: str) -> None:
        if not self.is_partner_admin(gid, ia.user.id):
            return await ia.response.send_message(denied_text("pp", self.role(gid, ia.user.id)), ephemeral=True)
        from discord_free import paypay_login
        if not paypay_login.link_ok(link):
            return await ia.response.send_message("SMS のリンクの形ではないようです。リンクをまるごと貼ってください。", ephemeral=True)
        aid = vegapro_store.pp_account_id(gid)
        if not paypay_login.FLOW.give(link, aid):   # このサーバーのログインにだけ渡す
            return await ia.response.send_message("期限が切れました。「🔑 ログインして接続」からやり直してください。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        state = await paypay_login.FLOW.wait(120)
        if state == "done" and paypay_login.FLOW.mine(aid):
            self.partners.set_flag(gid, "pp_connected", True)
            self.audit_gid(gid, ia, "pp", "接続した")
        await ia.followup.send(self._pp_connect_state(gid, state), ephemeral=True, view=PayConnectView(gid))

    def _pp_connect_state(self, gid: str, state: str) -> str:
        from discord_free import paypay_login
        if state == "sms":
            return "📩 PayPay から **SMS** が届きます。リンクを長押しコピーして「📩 SMS のリンクを入れる」から貼ってください（10分以内）。"
        if state == "done":
            return "✅ **接続できました**。買い切りで買ったメニューの売上は、あなたの PayPay に直接入ります。"
        if state == "failed":
            return f"⚠️ 接続できませんでした：{paypay_login.FLOW.message or ''}\nもう一度お試しください（お金は動きません）。"
        return "⏳ まだ処理中です。少し待って「🔌 接続を確かめる」を押してください。"

    def audit_gid(self, gid, ia, action: str, detail: str = "") -> None:
        try:
            self.partners.audit(gid, ia.user.id, self.role(gid, ia.user.id), action, detail)
        except Exception:  # noqa: BLE001
            log.exception("vegapro: audit failed")

    async def refresh_menu(self, ia: discord.Interaction) -> None:
        """押された管理メニュー（置いてあるもの）の表示を新しくする。"""
        msg = ia.message
        if not msg or msg.flags.ephemeral:
            return
        p = self.partners.get(ia.guild_id) or {}
        earn = await asyncio.to_thread(vegapro_store.earnings, self.free.A.paypay_gateway, ia.guild_id)
        try:
            await msg.edit(content=status_text(p, earn) + "\n-# このメニューは持ち主だけが押せます。", view=AdminPanel(),
                           allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def save_markup(self, ia: discord.Interaction, texts: dict) -> None:
        if not self.is_partner_admin(ia.guild_id, ia.user.id):
            return await ia.response.send_message(DENIED, ephemeral=True)
        p0 = self.partners.get(ia.guild_id) or {}
        direct = {g for g in vegapro_store.KEYS if vegapro_store.pp_direct_account(p0, g, ia.guild_id)}   # 買い切り直結＝値段は自由
        try:
            rules = {g: parse_rule(t, g in direct) for g, t in texts.items()}
        except ValueError:
            return await ia.response.send_message(
                f"⚠️ 書き方が読めませんでした。「10%+50」「50円」「なし」のように書いてください（上限 {vegapro_store.PCT_MAX}%・{vegapro_store.YEN_MAX:,}円）。"
                + ("\n-# 💎 自分の PayPay に直結しているメニュー（" + "・".join(LABELS[g] for g in direct) + "）は自由：値下げ「-20%」「-100円」もできます。" if direct else ""),
                ephemeral=True)
        for g, (pct, yen) in rules.items():
            await asyncio.to_thread(self.partners.set_markup, ia.guild_id, g, pct, yen)
        p = self.partners.get(ia.guild_id) or {}
        self.audit(ia, "markup", "・".join(f"{LABELS[g]} {markup_line((p.get('markup') or {}).get(g))}" for g in vegapro_store.KEYS))
        lines = [f"・{LABELS[g]}：{markup_line((p.get('markup') or {}).get(g))}"
                 f"（1,000円 → {1000 + vegapro_store.markup_of((p.get('markup') or {}).get(g), 1000, g in direct):,}円）"
                 + ("　💎 直結＝自由" if g in direct else "") for g in vegapro_store.KEYS]
        fl = self.partners.floor()
        low = [LABELS[g] for g in vegapro_store.KEYS if g not in direct and vegapro_store.markup_of((p.get('markup') or {}).get(g), 1000)
               < vegapro_store.markup_of(fl.get(g), 1000)]
        cap = vegapro_store.markup_cap(p)
        capnote = ("\n⚠️ いまは **🆓 無料プラン** なので、上乗せは足されません（取り分なし）。「📅 契約・お支払い」で Plus／Max／買い切りを選ぶと効きます。" if cap == 0
                   else f"\n-# ➕ Plus プランなので、1件の上乗せは **{cap:,}円まで**（超えた分は足しません）。" if cap else "")
        await ia.response.send_message("✅ 上乗せを保存しました（このあとの新しい注文から）。\n" + "\n".join(lines) + capnote
                                       + (f"\n⚠️ {'・'.join(low)} は TN SHOP が決めた下限より低いため、下限の額を足します"
                                          f"（{'・'.join(markup_line(fl.get(g)) for g in vegapro_store.KEYS if LABELS[g] in low)}）。" if low else ""),
                                       ephemeral=True)
        await self.refresh_menu(ia)

    async def request_withdraw(self, ia: discord.Interaction, dest: str, memo: str) -> None:
        role = self.role(ia.guild_id, ia.user.id)
        if role not in PERMS["withdraw"]:
            return await ia.response.send_message(denied_text("withdraw", role), ephemeral=True)
        G = self.free.A.paypay_gateway
        earn = await asyncio.to_thread(vegapro_store.earnings, G, ia.guild_id)
        try:
            req = await asyncio.to_thread(self.partners.request_payout, ia.guild_id, earn["due"], dest, ia.user.id)
        except ValueError as exc:
            return await ia.response.send_message(f"⚠️ {exc}", ephemeral=True)
        p = self.partners.get(ia.guild_id) or {}
        await ia.response.defer(ephemeral=True, thinking=True)   # お店への知らせに時間がかかっても「失敗」にしない
        sent = await owner_post(
            self.main, f"💸 **{NAME} の出金申請**：{p.get('name') or ia.guild_id}\n金額：**{req['yen']:,}円**\n"
                       f"受け取り先：`{req['dest']}`\n申請した人：{ia.user}（{ia.user.id}）" + (f"\nひとこと：{memo[:80]}" if memo else "")
                       + "\n-# 送金はお店の PayPay から手で行い、終わったら「✅ 送金済みにする」を押してください。",
            payout_view(ia.guild_id, req["id"]))
        self.audit(ia, "withdraw", f"{req['yen']:,}円 → {req['dest']}")
        if not sent:
            await asyncio.to_thread(self.partners.settle_payout, ia.guild_id, req["id"], False)
            return await ia.followup.send("⚠️ お店に届けられませんでした。少し待ってから、もう一度お試しください。", ephemeral=True)
        await ia.followup.send(f"✅ **{req['yen']:,}円** の出金を申請しました（受け取り先：{req['dest']}）。送金したら DM でお知らせします。",
                                       ephemeral=True)

    # TN SHOP のサーバー向けの自動の処理（チャンネル・ロールの締め付け、コンソール、自己紹介など）は、提携サーバーではしない
    async def on_message(self, message):
        return

    async def on_message_edit(self, _before, after):
        return

    async def on_typing(self, channel, user, when):
        return

    async def on_guild_channel_create(self, channel):
        return

    async def on_guild_channel_delete(self, channel):
        return

    async def on_guild_role_create(self, role):
        return

    async def watch_loop(self) -> None:
        while not self.is_closed():
            try:
                await self.watch_once()
                if time.time() - getattr(self, "_sync_at", 0) > 60:   # 1分ごと：TN SHOP の一時停止などをパネルに反映
                    self._sync_at = time.time()
                    await self.sync_panels()
                if time.time() - getattr(self, "_house_at", 0) > 600:   # 10分ごと
                    self._house_at = time.time()
                    await self.housekeeping()
            except Exception:  # noqa: BLE001
                log.exception("vegapro: watch failed")
            await asyncio.sleep(WATCH_EVERY)

    async def on_interaction(self, interaction: discord.Interaction):   # 招待キャンペーンは TN SHOP だけ
        if interaction.type not in (discord.InteractionType.component, discord.InteractionType.modal_submit):
            return
        if self._handled(interaction) or interaction.response.is_done():
            return
        try:
            v = discord.ui.View(timeout=None)
            v.add_item(B.status_button())
            await interaction.response.send_message(self.EXPIRED, ephemeral=True, view=v)
        except (discord.HTTPException, discord.InteractionResponded):   # 本来の処理が同時に返事をしたときは何もしない
            pass

    # ---- 注文：提携サーバーだけ・サーバーIDを付けて出す（上乗せはお店の本体が足す）
    def ctx_gid(self, interaction) -> str:
        """この操作がどのサーバーのものか。サーバーの中ならそのサーバー。DM（失敗の知らせの「直して注文し直す」など）なら、
        本人のいちばん新しい注文のサーバー（提携サーバーの注文でなければ空）。"""
        if interaction.guild_id:
            return str(interaction.guild_id)
        try:
            rows = self.free.recent_orders(interaction.user.id, 5)
        except Exception:  # noqa: BLE001
            return ""
        return str(rows[0].get("vp") or "") if rows else ""

    def sell_problem(self, guild_id, key: str) -> str:
        """そのサーバーで、その代行を受け付けられないときの理由（受け付けられるなら空）。"""
        p = self.partners.active(guild_id) if guild_id else None
        if not p:
            return NOT_PARTNER
        return "" if key in vegapro_store.selling(p) else NOT_SELLING

    async def _refuse(self, interaction, key: str) -> bool:
        gid = self.ctx_gid(interaction)
        why = self.sell_problem(gid, key)
        if not why and gid and self.partners.blocked(gid, interaction.user.id):
            why = B.BLOCKED_MSG.replace("「🎫 チケット」から管理者に", "「📩 お問い合わせ」から")
        if why:
            await interaction.response.send_message(why, ephemeral=True)
        return bool(why)

    async def begin(self, interaction: discord.Interaction, game: str):
        if await self._refuse(interaction, game):
            return
        await super().begin(interaction, game)

    async def psp2_buy(self, interaction: discord.Interaction, menu: str):
        if await self._refuse(interaction, "psp"):
            return
        await super().psp2_buy(interaction, menu)

    async def psp_buy(self, interaction: discord.Interaction, product: str):
        if await self._refuse(interaction, "psp"):
            return
        await super().psp_buy(interaction, product)

    async def boku_begin(self, interaction: discord.Interaction):
        if await self._refuse(interaction, "boku"):
            return
        await super().boku_begin(interaction)

    async def boku_kind(self, interaction: discord.Interaction, menus: list):
        if await self._refuse(interaction, "boku"):
            return
        await super().boku_kind(interaction, menus)

    def order_extra(self, interaction) -> dict:
        """プロスピ・ボク殺3の注文にもサーバーIDを付ける（上乗せはお店の本体が足す）。"""
        gid = self.ctx_gid(interaction)
        return {"vp": gid} if gid and self.partners.active(gid) else {}

    def boku_pending_review(self, uid: int):
        return None   # 感想の関門は TN SHOP だけ

    # ---- 管理者（オーナー）向けのもの・TN SHOP のパネルは、TN SHOP のボットから
    async def notify(self, text: str) -> bool:
        return await self.main.notify(text)

    async def alert(self, key: str, text: str, every: float = 6 * 3600) -> None:
        await self.main.alert(key, text, every)

    async def dm(self, uid: int, text: str, view: discord.ui.View | None = None, fallback: bool = True) -> bool:
        if int(uid) in {int(o) for o in self.cfg.owners}:   # オーナーへの作業の知らせ（ボタンつき）は TN SHOP のボットから
            if await self.main.dm(uid, text, view, fallback=False):
                return True
        return await super().dm(uid, text, view, fallback=False)

    async def refresh_panels(self, kinds=None) -> int:
        return await self.main.refresh_panels(kinds)   # パネルの記録は TN SHOP のもの（こちらから消したり置き直したりしない）

    async def x_shop_post(self, kind: str, text: str) -> None:
        return None   # 提携サーバーの感想は TN SHOP の X に流さない

    async def give_customer_role(self, uid: int) -> None:
        return None   # 「お客さん」ロールは TN SHOP のサーバーのもの

    async def post_review(self, key: str) -> bool:
        """感想は、その注文の提携サーバーの実績チャンネルに出す（TN SHOP の実績には出さない）。"""
        ident = key.removeprefix("dc:")
        o = await asyncio.to_thread(lambda: self.free.order(ident) or self.free.order_of_job(ident))
        p = self.partners.get(o.get("vp")) if o and o.get("vp") else None
        cid = int((p or {}).get("records_channel") or 0)
        r = await asyncio.to_thread(records.get, key)
        m = await asyncio.to_thread(records.meta, key)
        if r is None or m["posted"] or not p:
            return False
        where = f"🤝 {p.get('name') or '提携サーバー'}（{NAME}）"
        st = await asyncio.to_thread(records.summary)
        posted_id = 0
        if cid:   # そのサーバーの実績
            try:
                ch = self.get_channel(cid) or await self.fetch_channel(cid)
                posted_id = (await ch.send(embed=B.record_post_embed(r, m, st, where), allowed_mentions=discord.AllowedMentions.none())).id
            except discord.HTTPException:
                pass
        # 2026-12-09 オーナー「実績では、どこの鯖で買われたかも出るように」：TN SHOP の実績にも、買われたサーバーの名前つきで流す
        home = getattr(self.main, "_panel_channel", lambda k: None)("record")
        if home is not None:
            try:
                posted_id = (await home.send(embed=B.record_post_embed(r, m, st, where), allowed_mentions=discord.AllowedMentions.none())).id
            except discord.HTTPException:
                log.warning("vegapro: home record post failed")
        if not posted_id:
            return False
        await asyncio.to_thread(records.mark_posted, key, posted_id)
        return True

    async def quote_and_confirm(self, interaction: discord.Interaction, wizard, body: dict):
        gid = self.ctx_gid(interaction)
        if not gid or not self.partners.active(gid):
            return await interaction.response.send_message(NOT_PARTNER, ephemeral=True)
        body["vp"] = gid   # 同じ dict が支払い画面・クーポンの再見積もりにも渡る
        await super().quote_and_confirm(interaction, wizard, body)

    # ---- 注文の変化：お客さんへの DM と、完了の実績（管理者への通知は TN SHOP のボットがする）
    async def on_order_change(self, kind: str, r: dict) -> None:
        uid = int(r["user"]) if r.get("user") else None
        if kind == "paid_new" and r.get("product") == "vp_fee":   # 契約料：あとから入金が分かったとき
            p = self.partners.get(r.get("vp")) or {}
            if await self.send_receipt(r.get("vp"), int(r.get("amount") or 0), "お支払い", r["order"]):
                await owner_post(self.main, f"📅 {NAME}：{p.get('name') or r.get('vp')} が契約料を払いました（{vegapro_store.contract_text(p)}）。")
            return
        if kind == "paid_new":   # プロスピ・ボク殺3など：受付・自動実行（中身は TN SHOP と同じ。DM はこのボットから）
            await super().on_order_change(kind, r)
            await self.partner_notice(r, "💰 **新しい注文（支払い済み）**")
            return
        if kind == "done" and not r.get("product"):
            await self.partner_notice(r, "✅ **代行が完了**")
        if kind == "done":
            if uid:
                v = discord.ui.View(timeout=None)
                v.add_item(B.status_button())
                await self.dm(uid, watch.done_text(r), v)
            await self.post_record(r)
        elif kind == "failed":
            if uid:
                await self.dm(uid, watch.failed_text(r) + B.failed_help(r.get("amount") or 0, B.order_game(r)),
                              B.failed_view(self, r["order"], B.order_game(r)))
        elif kind == "started":
            if uid:
                v = discord.ui.View(timeout=None)
                v.add_item(B.status_button())
                await self.dm(uid, watch.started_text(r), v)

    async def partner_notice(self, r: dict, head: str) -> bool:
        """持ち主の管理チャンネルに、注文の知らせ（内容・お値段・取り分）。お客さんの名前は出さない。"""
        p = self.partners.get(r.get("vp")) if r.get("vp") else None
        cid = int(((p or {}).get("setup") or {}).get("admin_channel") or 0)
        if not cid:
            return False
        mk = int(r.get("vp_markup") or 0)
        text = (f"{head}：{LABELS.get(order_key(r), '代行')}　{str(r.get('summary') or '')[:80]}\n"
                f"お値段 {int(r.get('amount') or 0):,}円" + (f"・取り分 **+{mk:,}円**" if mk else "")
                + ("（完了したときに確定）" if mk and head.startswith("💰") else ""))
        try:
            ch = self.get_channel(cid) or await self.fetch_channel(cid)
            await ch.send(text, allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.HTTPException:
            return False

    async def post_record(self, r: dict) -> bool:
        oid = str(r.get("order") or "")
        p = self.partners.get(r.get("vp")) if r.get("vp") else None
        cid = int((p or {}).get("records_channel") or 0)
        if not oid or not cid or self.partners.posted(oid):
            return False
        try:
            ch = self.get_channel(cid) or await self.fetch_channel(cid)
            await ch.send(embed=record_embed(r), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("vegapro: record post failed (%s)", r.get("vp"))
            return False
        self.partners.mark_posted(oid)
        return True

    # ---- コマンド
    def _commands(self) -> None:
        @self.tree.command(name="vp-partner", description=f"{NAME}：このサーバーの提携を登録・お休み・再開・一覧・渡した額の記録（お店の管理者だけ）")
        @app_commands.describe(action="すること", member="提携の持ち主（登録のとき）", yen="渡した額・契約の金額",
                               days="足す日数（期間を足すとき）")
        @app_commands.choices(action=[app_commands.Choice(name="このサーバーを登録", value="add"),
                                      app_commands.Choice(name="お休み", value="pause"),
                                      app_commands.Choice(name="再開", value="resume"),
                                      app_commands.Choice(name="一覧", value="list"),
                                      app_commands.Choice(name="渡した額を記録（手で渡したとき）", value="payout"),
                                      app_commands.Choice(name="契約：➕ Plus（月額1,500円・上乗せ200円まで）", value="plan_plus"),
                                      app_commands.Choice(name="契約：🚀 Max（月額3,500円・上乗せ自由）", value="plan_max"),
                                      app_commands.Choice(name="契約：月額（旧・yen＝1か月の金額）", value="plan_rent"),
                                      app_commands.Choice(name="契約：買い切り（yen＝金額）", value="plan_buy"),
                                      app_commands.Choice(name="契約：無料", value="plan_free"),
                                      app_commands.Choice(name="契約：期間を足す（days・試用など）", value="plan_days"),
                                      app_commands.Choice(name="解除（記録を消す）", value="remove")])
        async def vp_partner(ia: discord.Interaction, action: app_commands.Choice[str],
                             member: discord.Member | None = None, yen: int | None = None, days: int | None = None):
            if ia.user.id not in self.cfg.owners:
                return await ia.response.send_message(B.DENIED, ephemeral=True)
            await ia.response.send_message(await asyncio.to_thread(self.partner_action, ia.guild, action.value, member, yen, days),
                                           ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            if action.value == "add" and ia.guild and member is not None:
                await self.sync_guild(ia.guild_id)   # このサーバーにコマンドをすぐ出す
                await ia.followup.send(await self.auto_setup(ia.guild), ephemeral=True)   # チャンネル・パネル・管理メニューを作る

        @self.tree.command(name="vp-start", description=f"{NAME}：使い始める（申し込み）／管理メニューを開く")
        async def vp_start(ia: discord.Interaction):
            await self.start_flow(ia)

        @self.tree.command(name="vp-menu", description=f"{NAME}：管理メニュー（取り分・出金・上乗せ・売上）を開く（提携の持ち主）")
        async def vp_menu(ia: discord.Interaction):
            if self.role(ia.guild_id, ia.user.id) is None:
                return await ia.response.send_message(denied_text("sales", None), ephemeral=True)
            if not self.partners.get(ia.guild_id):
                return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
            await self.send_menu(ia)

        @self.tree.command(name="vp-panel", description=f"{NAME}：代行のパネルを、いまのチャンネルに置く（提携の持ち主）")
        @app_commands.describe(game="このチャンネルで受け付けるゲーム")
        @app_commands.choices(game=GAME_CHOICES)
        async def vp_panel(ia: discord.Interaction, game: app_commands.Choice[str]):
            if not self.is_partner_admin(ia.guild_id, ia.user.id):
                return await ia.response.send_message(DENIED, ephemeral=True)
            if not self.partners.get(ia.guild_id):
                return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
            if not isinstance(ia.channel, discord.TextChannel):
                return await ia.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
            await ia.response.defer(ephemeral=True, thinking=True)
            p = self.partners.get(ia.guild_id) or {}
            text, view = panel_for(game.value, await asyncio.to_thread(self.free.pay_ready), p.get("name") or "")
            try:
                await ia.channel.send(text, view=view, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                return await ia.followup.send("⚠️ 置けませんでした。ボットにこのチャンネルの「メッセージを送信」の権限が要ります。", ephemeral=True)
            await ia.followup.send(f"✅ {LABELS[game.value]} のパネルを置きました。", ephemeral=True)

        @self.tree.command(name="vp-markup", description=f"{NAME}：代行の料金に足す上乗せ（このサーバーの取り分）を決める（提携の持ち主）")
        @app_commands.describe(game="ゲーム", pct=f"割合（0〜{vegapro_store.PCT_MAX}%）", yen=f"1件あたりの円（0〜{vegapro_store.YEN_MAX:,}円）")
        @app_commands.choices(game=GAME_CHOICES)
        async def vp_markup(ia: discord.Interaction, game: app_commands.Choice[str],
                            pct: app_commands.Range[int, 0, vegapro_store.PCT_MAX] = 0,
                            yen: app_commands.Range[int, 0, vegapro_store.YEN_MAX] = 0):
            if not self.is_partner_admin(ia.guild_id, ia.user.id):
                return await ia.response.send_message(DENIED, ephemeral=True)
            rule = await asyncio.to_thread(self.partners.set_markup, ia.guild_id, game.value, pct, yen)
            if rule is None:
                return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
            ex = vegapro_store.markup_of(rule, 1000)
            await ia.response.send_message(f"✅ {LABELS[game.value]} の上乗せ：**{markup_line(rule)}**\n"
                                           f"-# 例：割引後 1,000円 の注文 → お客さんの支払い {1000 + ex:,}円（うち取り分 {ex:,}円）。"
                                           "このあとの新しい注文から反映します。", ephemeral=True)

        @self.tree.command(name="vp-records", description=f"{NAME}：完了した注文（内容と値段）を、いまのチャンネルに流す／やめる（提携の持ち主）")
        @app_commands.describe(off="流すのをやめるとき True")
        async def vp_records(ia: discord.Interaction, off: bool = False):
            if not self.is_partner_admin(ia.guild_id, ia.user.id):
                return await ia.response.send_message(DENIED, ephemeral=True)
            ok = await asyncio.to_thread(self.partners.set_records_channel, ia.guild_id, 0 if off else ia.channel_id)
            if not ok:
                return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
            await ia.response.send_message("✅ 実績を流すのをやめました。" if off else
                                           "✅ 完了した注文を、このチャンネルに1件ずつ流します（お客さんの名前は出しません）。", ephemeral=True)

        @self.tree.command(name="vp-status", description=f"{NAME}：上乗せ・実績チャンネル・取り分を見る（提携の持ち主）")
        async def vp_status(ia: discord.Interaction):
            if not self.is_partner_admin(ia.guild_id, ia.user.id):
                return await ia.response.send_message(DENIED, ephemeral=True)
            p = self.partners.get(ia.guild_id)
            if not p:
                return await ia.response.send_message(NOT_PARTNER, ephemeral=True)
            earn = await asyncio.to_thread(vegapro_store.earnings, self.free.A.paypay_gateway, ia.guild_id)
            await ia.response.send_message(status_text(p, earn), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

        # 🎓 Qubena 統合（2026-12-24）: autoqb の HTTP API を呼ぶ 14 コマンドをこのツリーに足す。
        qubena.register(self)

    def partner_action(self, guild, action: str, member, yen, days=None) -> str:
        if action == "list":
            return owner_summary(self.free.A.paypay_gateway)
        if guild is None:
            return "サーバーの中で実行してください。"
        if action == "add":
            if member is None:
                return "提携の持ち主（member）を選んでください。"
            self.partners.add(guild.id, member.id, guild.name)
            return (f"✅ このサーバー（{guild.name}）を提携として登録しました。持ち主：{member.mention}\n"
                    "持ち主は `/vp-panel` でパネルを置き、`/vp-markup` で上乗せ、`/vp-records` で実績チャンネルを決められます。")
        if action in ("pause", "resume"):
            if not self.partners.set_active(guild.id, action == "resume"):
                return "このサーバーは提携の登録がありません。"
            return "⏸ お休みにしました（新しい注文を受け付けません）。" if action == "pause" else "🟢 再開しました。"
        if action in ("plan_rent", "plan_buy", "plan_free", "plan_plus", "plan_max"):
            kind = action.split("_", 1)[1]
            try:
                pl = self.partners.set_plan(guild.id, kind, int(yen or 0))
            except ValueError:
                return "金額（yen）を入れてください。"
            if pl is None:
                return "このサーバーは提携の登録がありません。"
            p = self.partners.get(guild.id)
            return f"✅ 契約を変えました：{vegapro_store.contract_text(p)}" + (
                "\n-# 持ち主が管理メニューの「📅 契約・お支払い」から払うと受付が始まります。" if not vegapro_store.contract_ok(p) else "")
        if action == "plan_days":
            if not days or days <= 0:
                return "足す日数（days）を入れてください。"
            if self.partners.extend(guild.id, int(days), note="オーナーが追加") is None:
                return "このサーバーは提携の登録がありません。"
            return "✅ " + vegapro_store.contract_text(self.partners.get(guild.id))
        if action == "remove":
            e = vegapro_store.earnings(self.free.A.paypay_gateway, guild.id)
            if e["due"] > 0 or e["requested"]:   # こちらが払う分が残っているときだけ止める（マイナス＝相手の未払いは解除してよい）
                return f"⚠️ まだ渡していない取り分（{max(0, e['due']) + e['requested']:,}円）があります。先に精算してください。"
            return "🗑 提携を解除しました。" if self.partners.remove(guild.id) else "このサーバーは提携の登録がありません。"
        if action == "payout":
            if not yen or yen <= 0:
                return "渡した額（yen）を入れてください。"
            total = self.partners.record_payout(guild.id, yen)
            if total is None:
                return "このサーバーは提携の登録がありません。"
            e = vegapro_store.earnings(self.free.A.paypay_gateway, guild.id)
            return f"✅ {yen:,}円 を渡したと記録しました（受け取り済み 合計 {total:,}円・未受け取り {e['due']:,}円）。\n-# 送金そのものは別に行ってください。"
        return "わからない操作です。"


async def run(main: B.FreeBot) -> None:
    """TN SHOP のボットと同じイベントループで VEGA Pro を動かす（落ちても TN SHOP は止めない・間をあけてつなぎ直す）。"""
    tok = token()
    if not tok:
        return
    cfg = dataclasses.replace(main.cfg, token=tok, guild_id=None)
    delay = 10
    while not main.is_closed():
        pro = VegaProBot(main, cfg)
        CURRENT["pro"] = pro
        try:
            async with pro:
                await pro.start(tok)
            return
        except discord.LoginFailure:
            log.error("vegapro: トークンが正しくありません（VEGA_PRO_TOKEN）。VEGA Pro は起動しません")
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("vegapro: stopped; retry in %ss", delay)
        finally:
            CURRENT["pro"] = None
        await asyncio.sleep(delay)
        delay = min(delay * 2, 300)


# ---------------------------------------------------------------- トークンを入れる（2026-12-09・オーナーはスマホから・チャットに貼らない）
TOKEN_RE = __import__("re").compile(r"^[A-Za-z0-9_-]{20,40}\.[A-Za-z0-9_-]{4,10}\.[A-Za-z0-9_-]{20,60}$")
ENV_FILE = os.path.expanduser("~/.catsdaiko5.env")


def _whoami(token: str) -> dict:
    """そのトークンのボット（Discord に聞く）。だめなら ValueError。トークンは画面・ログに出さない。"""
    import json
    import urllib.error
    import urllib.request
    req = urllib.request.Request("https://discord.com/api/v10/users/@me",
                                 headers={"Authorization": "Bot " + token, "User-Agent": "DiscordBot (tnshop, 1)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            me = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ValueError("Discord がこのトークンを受け付けませんでした（貼り間違い・リセット済みかも）。" if e.code == 401
                         else f"Discord に確かめられませんでした（HTTP {e.code}）。") from None
    except OSError:
        raise ValueError("Discord に確かめられませんでした（通信）。少し待ってもう一度。") from None
    if not me.get("bot"):
        raise ValueError("ボットのトークンではありません。Developer Portal の「Bot」→「Reset Token」で出るものを貼ってください。")
    return me


def save_token(token: str, shop_bot_id: int = 0, env_file: str | None = None) -> str:
    """形と Discord で確かめてから ~/.catsdaiko5.env の VEGA_PRO_TOKEN を書く（権限600・置き換え）。戻り値はボットの名前。"""
    token = "".join(str(token or "").split())
    if not TOKEN_RE.match(token):
        raise ValueError("トークンの形ではありません（「.」で3つに区切られた長い文字列）。")
    me = _whoami(token)
    if shop_bot_id and int(me.get("id") or 0) == int(shop_bot_id):
        raise ValueError("それは TN SHOP のボットのトークンです。VEGA Pro 用に作った別のボットのトークンを貼ってください。")
    path = env_file or ENV_FILE
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    lines = [ln for ln in lines if not ln.strip().removeprefix("export ").startswith("VEGA_PRO_TOKEN=")]
    lines.append("VEGA_PRO_TOKEN=" + token)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    os.chmod(path, 0o600)
    return str(me.get("username") or "VEGA Pro")


class TokenButtonView(discord.ui.View):
    def __init__(self, main):
        super().__init__(timeout=900)
        self.main = main
        b = discord.ui.Button(label="🔑 VEGA Pro のトークンを入れる", style=discord.ButtonStyle.danger)
        b.callback = self._open
        self.add_item(b)

    async def _open(self, ia: discord.Interaction):
        from discord_free import admin
        if ia.user.id not in self.main.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.send_modal(admin.VegaTokenModal(self.main.settings))


# ---------------------------------------------------------------- TN SHOP 側（オーナーのメニュー）
def owner_summary(G) -> str:
    """提携サーバー・申し込み・出金申請の一覧（オーナー用）。"""
    st = vegapro_store.store()
    out = [f"## 🤝 {NAME}｜オーナーのメニュー"]
    apps = st.applications()
    reqs = []
    for gid, p in st.all().items():
        e = vegapro_store.earnings(G, gid)
        ok = p.get("active") and vegapro_store.contract_ok(p)
        out.append(f"・{'🟢' if ok else '⏸'} **{p.get('name') or gid}**（{gid}）持ち主 <@{p.get('owner')}>　"
                   f"確定 {e['total']:,}円・確定待ち {e['waiting']:,}円・未受け取り **{e['due']:,}円**\n"
                   f"　{vegapro_store.contract_text(p)}・売るもの {len(vegapro_store.selling(p))}つ"
                   f"（買い切りの目安 {vegapro_store.fee_quote(vegapro_store.selling(p)):,}円）")
        if e["request"]:
            reqs.append((gid, p, e["request"]))
    if len(out) == 1:
        out.append("提携サーバーはまだありません。")
    if apps:
        out.append(f"\n**📝 申し込み（{len(apps)}件）**")
        out += [f"・{a['name']}（{gid}）申し込んだ人 <@{a['applicant']}>" for gid, a in apps.items()]
    if reqs:
        out.append(f"\n**💸 出金申請（{len(reqs)}件）**")
        out += [f"・{p.get('name') or gid}：{int(r['yen']):,}円 → `{r['dest']}`" for gid, p, r in reqs]
    out.append(f"\n-# プラン：🆓無料（上乗せなし）・➕Plus 1,500円/月（上乗せ200円まで・出金2,000円〜）・🚀Max 3,500円/月（上乗せ自由・出金1,000円〜）・💎買い切り {vegapro_store.PLANS['buy']['fee']:,}円。"
               + ("" if CURRENT.get("pro") else "　⚠️ いま VEGA Pro は動いていません（VEGA_PRO_TOKEN）。"))
    return "\n".join(out)[:1900]


def servers_report(pro, G, now: float | None = None) -> str:
    """🌐 VEGA が入っているサーバー（本店・サブ店舗を除く）の様子（オーナー用・2026-12-09）。
    人数・入った日・状態（未登録／申し込み中／提携中・プラン）・売上（今週／全部）・最後の注文・招待リンク。"""
    now = time.time() if now is None else now
    main = getattr(pro, "main", pro)
    home = {int(getattr(main.cfg, "guild_id", 0) or 0), *getattr(main, "sub_guild_ids", lambda: [])()}
    st = vegapro_store.store()
    invites = dict(main.settings.get("vp_invites") or {})
    rows = []
    for g in sorted(getattr(pro, "guilds", []) or [], key=lambda g: -(g.member_count or 0)):
        if g.id in home:
            continue
        p = st.get(g.id)
        joined = getattr(getattr(g, "me", None), "joined_at", None)
        head = (f"**{g.name}**（{g.member_count or '?'}人・{g.id}）"
                + (f"・{joined.astimezone().strftime('%m/%d')} に導入" if joined else ""))
        if p:
            state = ("🟢 提携中" if p.get("active") and vegapro_store.contract_ok(p, now) else "⏸ 止まっている")
            if p.get("suspended"):
                state = "⛔ TN SHOP が停止中"
            week = vegapro_store.sales(G, g.id, now - 7 * 86400)
            total = vegapro_store.sales(G, g.id, 0)
            last = vegapro_store.statement(G, g.id, 1)
            body = (f"{state}・{vegapro_store.contract_text(p, now)}\n"
                    f"　売上：今週 {week['orders']}件 {week['yen']:,}円／全部 {total['orders']}件 {total['yen']:,}円（うち上乗せ {total['markup']:,}円）"
                    + (f"\n　最後の注文：{time.strftime('%m/%d %H:%M', time.localtime(last[0]['created']))}（{vegapro_store.STATE_JA.get(last[0]['state'], last[0]['state'])}）"
                       if last else "\n　まだ注文はありません")
                    + f"\n　持ち主 <@{p.get('owner')}>・お店の名前「{p.get('name') or '-'}」")
        elif st.application(g.id):
            body = "📝 申し込み中（承認待ち）"
        else:
            body = "🆕 未登録（まだ「🚀 はじめる」を押していない）"
        url = invites.get(str(g.id))
        rows.append(f"・{head}\n　{body}" + (f"\n　🔗 {url}" if url else ""))
    if not rows:
        return f"## 🌐 {NAME} が入っているサーバー\nまだ、ほかのサーバーには入っていません。"
    return f"## 🌐 {NAME} が入っているサーバー（{len(rows)}）\n" + "\n".join(rows)


def install_main(main) -> None:
    """TN SHOP のボットに、申し込み・出金のボタンと /vegapro（オーナー用）を付ける（setup_hook から。sync の前）。"""
    main.add_dynamic_items(DecideButton, PayoutButton, RefundDoneButton)

    @main.tree.command(name="vegapro-notice", description=f"{NAME}：全提携サーバーの管理チャンネルに一斉にお知らせ（お店の管理者だけ）")
    async def vegapro_notice(ia: discord.Interaction):
        if ia.user.id not in main.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.send_modal(NoticeModal())

    @main.tree.command(name="vegapro-floor", description=f"{NAME}：上乗せの下限（全サーバー共通・安売り合戦を防ぐ）を決める（お店の管理者だけ）")
    async def vegapro_floor(ia: discord.Interaction):
        if ia.user.id not in main.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.send_modal(FloorModal(vegapro_store.store().floor()))

    @main.tree.command(name="vegapro-servers", description=f"{NAME}：入っているサーバーの様子（人数・状態・売上・招待リンク・お店の管理者だけ）")
    async def vegapro_servers(ia: discord.Interaction):
        if ia.user.id not in main.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        pro = CURRENT.get("pro")
        if not pro:
            return await ia.followup.send(f"いま {NAME} は動いていません。", ephemeral=True)
        text = await asyncio.to_thread(servers_report, pro, main.free.A.paypay_gateway)
        for i in range(0, len(text), 1900):   # 長いときは分けて送る
            await ia.followup.send(text[i:i + 1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @main.tree.command(name="vegapro", description=f"{NAME}：提携サーバー・申し込み・出金申請（お店の管理者だけ）")
    async def vegapro_cmd(ia: discord.Interaction):
        if ia.user.id not in main.cfg.owners:
            return await ia.response.send_message(B.DENIED, ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        G = main.free.A.paypay_gateway
        await ia.followup.send(await asyncio.to_thread(owner_summary, G), ephemeral=True,
                               allowed_mentions=discord.AllowedMentions.none())
        pro = CURRENT.get("pro")
        if not pro:   # まだ動いていない → トークンを入れる入口（暗証番号＋6桁・入力欄はチャットに残らない）
            await ia.followup.send(f"🔑 **{NAME} を動かすには、ボットのトークンが要ります**（Developer Portal → アプリ → Bot → Reset Token）。\n"
                                   "下のボタンの入力欄に貼ってください（チャットには残りません・暗証番号＋iPhone の6桁が要ります）。",
                                   view=TokenButtonView(main), ephemeral=True)
        if pro and pro.user:   # 相手に渡す招待リンク（必要な権限つき）
            await ia.followup.send(f"🔗 **{NAME} の招待リンク**（必要な権限つき・相手にそのまま渡せます）\n<{invite_url(pro.user.id)}>", ephemeral=True)
        st = vegapro_store.store()
        for gid, a in list(st.applications().items())[:5]:   # 処理待ちには、その場で押せるボタンを付けて出す
            await ia.followup.send(f"📝 申し込み：{a['name']}（{gid}）<@{a['applicant']}>", view=decide_view(gid), ephemeral=True,
                                   allowed_mentions=discord.AllowedMentions.none())
        for gid, p in st.all().items():
            r = p.get("request")
            if r:
                await ia.followup.send(f"💸 出金申請：{p.get('name') or gid} {int(r['yen']):,}円 → `{r['dest']}`",
                                       view=payout_view(gid, r["id"]), ephemeral=True)
