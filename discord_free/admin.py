"""管理パネル（管理者だけ）。役割ごとに4枚に分けて、管理者用チャンネルに置く（`/admin-setup`）。

  🧾 注文・売上      … 実行中の一覧／最近の注文／売上（今日・7日・30日）／部門の受付停止・再開
  👥 お客さん        … 今日の無料利用／無料のリセット／お客さんを調べる／ブロック・解除／無料クーポンの発行
  🛡 サーバー        … 書き込み禁止／未認証の人に隠す・やめる／全パネルを今すぐ最新に
  📡 対応状況・システム … 🟢🟡🔴 の切り替え／Kyash・AI・Bot の状態

ボタンは管理者以外が押すと断る。結果は押した人にだけ表示する。どのボタンにも押したときの処理を持たせる
（処理の無いボタンを置くと「応答しませんでした」になる。2026-11-29 の不具合）。
"""
from __future__ import annotations

import asyncio
import os
import logging
import re
import io
import datetime
import time

import discord

log = logging.getLogger("discord_free.admin")

import admin_ops
import qa_bot
from discord_free import core, support

DENIED = "この操作は管理者だけができます。"
TITLES = {"admin_orders": "🧾 注文・売上", "admin_users": "👥 お客さん", "admin_server": "🛡 サーバー",
          "admin_info": "📡 対応状況・システム"}
SHOP_JA = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "ticket": "🎫 チケット", "support": "💝 支援",
           "source": "📦 ソース", "ai": "🤖 AIチャット", "kuji": "🎰 くじ",
           # 2026-12-09：売上の内訳で内部の名前（boku など）のまま出ていたものを足した
           "boku": "👹 ボク殺3", "psp": "⚾ プロスピ", "psp2": "⚾ プロスピ（新）", "psp_acct": "⚾ プロスピ初期垢", "phanpara": "🌀 ファンパレ",
           "promo": "📣 有料宣伝", "vend": "🥤 自販機", "vp_fee": "🤝 VEGA Pro 契約"}
PAID_STATES = ("paid", "starting", "started", "done")


def section_text(kind: str, bot) -> str:
    head = f"## {TITLES[kind]}（管理者だけ）\n"
    if kind == "admin_orders":
        paused = [core.GAME_LABELS[g] for g in core.GAMES if admin_ops.paused_shop(g)]
        return (head + "実行中の注文・最近の注文・売上を見る／ゲームごとに受付を止める。\n"
                + ("⏸ **受付停止中**：" + "・".join(paused) if paused else "▶️ 3部門とも受付中"))
    if kind == "admin_users":
        users = len(bot.free.store.users_today())
        blocked = len(blocked_ids(bot))
        return (head + "無料の利用・お客さんの状況・ブロック・無料クーポンの発行。\n"
                + f"今日の無料利用：**{users}人**　／　ブロック中：**{blocked}人**")
    if kind == "admin_server":
        on = [label for flag, label in (("lock_public", "🔒 書き込み禁止"), ("verify_gate", "🔐 未認証の人に隠す"))
              if bot.settings.get(flag)]
        mode = "ベッドロック" if bot.settings.get("verify_external", False) else "このBotの4桁の数字"
        nc = bot.settings.get("notify_channel")
        from discord_free import vpslink
        vps = "✅ **つないでいる**（売上を送り、VPS からの操作を受ける）" if vpslink.enabled(bot.settings) else "⛔ 止めている"
        return (head + "チャンネルの書き込み・見え方と、パネルの更新。\nいま：" + ("・".join(on) if on else "どちらもオフ")
                + f"\n認証の方式：**{mode}**" + (f"\n通知チャンネル：<#{nc}>" if nc else "\n通知チャンネル：なし（異常は DM）")
                + f"\n🌐 VPS の管理画面：{vps}")
    if kind == "admin_paypay":
        return head + paypay_summary(bot.settings)
    if kind == "admin_psp":
        from discord_free import psp as P
        first = P.stock_summary(bot.psp_stock.items()).splitlines()[0]
        return (head + "プロスピ代行の作業待ち（手作業の代行）と、リセマラ垢の在庫。\n"
                + f"🎌 作業待ち：**{bot.psp_creds.count()}件**　／　{first}")
    if kind == "admin_phanpara":
        from discord_free import phanpara as PP
        live = "✅ 自動実行オン（PHANPARA_LIVE）" if PP.live_on() else "✋ 自動実行オフ（PHANPARA_LIVE=1 で有効・オーナー作業待ち）"
        stock = getattr(bot, "phanpara_stock", None)
        if stock is not None:
            producing = len(bot.phanpara_creds.pending_stock())
            summary = PP.stock_summary_text(
                stock.counts(), producing=producing,
                daily_started=stock.daily_started(), paused=stock.paused(),
                broken=bool(getattr(stock, "broken", False)))
        else:
            summary = "📦 石垢在庫：—"
        return (head + "ファンパレ代行の作業待ちと、石垢の在庫・毎日生産。\n"
                + f"🌀 作業待ち：**{bot.phanpara_creds.count()}件**　／　{live}\n"
                + summary)
    if kind == "admin_emergency":
        return head + EMERGENCY_TEXT
    if kind == "admin_vend":
        items = bot.vend.all()
        on = sum(1 for v in items if v.get("active"))
        sold = sum(int(v.get("sold") or 0) for v in items)
        return (head + "💻 ソースコードの自販機に並べる商品（ファイルかリンク）と値段。並べるとすぐパネルに出て買えます。\n"
                + f"🟢 並んでいる：**{on}件**　／　売れた数（合計）：**{sold}**")
    if kind == "xbot":
        from discord_free import xbotmac
        try:
            return head + xbotmac.panel_text(bool(bot.settings.get("xbot_on")))
        except Exception as exc:  # noqa: BLE001  台帳が読めなくてもパネルは出す
            return head + f"⚠️ 状態を読めませんでした（{type(exc).__name__}）。"
    if kind == "admin_prices":
        return head + "料金・セール・最低購入額・割引・無料のルールを変える（変えたらパネルの表示も自動で変わる）。\n" + money_summary()
    key, ts = bot.support_status()
    return head + f"いまの対応状況：{support.status_line(key, ts)}\n下の段で切り替え（対応状況の表示とチケットのパネルにすぐ反映）。"


# ---------------------------------------------------------------- ボタン（4枚）
def _guard(interaction) -> bool:
    return interaction.user.id in interaction.client.cfg.owners


def _btn(view: discord.ui.View, label: str, cid: str, action: str, style=discord.ButtonStyle.secondary, row: int | None = None):
    b = discord.ui.Button(label=label, style=style, custom_id=cid, row=row)

    async def cb(interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await ACTIONS[action](interaction)
    b.callback = cb
    view.add_item(b)


class OrdersView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "📋 実行中の一覧", "free:admin:jobs", "jobs", discord.ButtonStyle.primary)
        _btn(self, "🧾 最近の注文", "free:adm:recent", "recent", discord.ButtonStyle.primary)
        _btn(self, "💰 売上", "free:adm:sales", "sales", discord.ButtonStyle.success)
        _btn(self, "⏸ 受付の停止・再開", "free:adm:pause", "pause", discord.ButtonStyle.danger)
        _btn(self, "🛠 注文を操作", "free:adm:order", "order", discord.ButtonStyle.success)
        _btn(self, "📈 きょうの日報", "free:adm:report", "report", discord.ButtonStyle.primary, row=1)
        _btn(self, "🤖 AIの原価", "free:adm:aicost", "aicost", row=1)
        _btn(self, "🎰 くじの履歴", "free:adm:kujihist", "kujihist", row=1)


class UsersView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "📊 今日の無料利用", "free:admin:today", "today", discord.ButtonStyle.primary)
        _btn(self, "🔎 お客さんを調べる", "free:adm:lookup", "lookup", discord.ButtonStyle.primary)
        _btn(self, "♻️ 無料をリセット", "free:admin:reset", "reset")
        _btn(self, "🎁 無料クーポンを発行", "free:adm:coupon", "coupon", discord.ButtonStyle.success)
        _btn(self, "🚫 ブロック・解除", "free:adm:block", "block", discord.ButtonStyle.danger)


class ServerView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🔒 公開チャンネルを書き込み禁止", "free:admin:lock", "lock", row=0)
        _btn(self, "🔐 未認証の人に隠す", "free:admin:gate", "gate", row=1)
        _btn(self, "🔓 隠すのをやめる", "free:admin:ungate", "ungate", row=1)
        _btn(self, "🔄 全パネルを今すぐ最新に", "free:adm:refresh", "refresh", discord.ButtonStyle.primary, row=2)
        _btn(self, "🛟 安全に再起動", "free:adm:saferestart", "safe_restart", discord.ButtonStyle.danger, row=2)
        _btn(self, "✖ 再起動の予約をやめる", "free:adm:cancelrestart", "cancel_restart", row=2)
        _btn(self, "⚡ 強制再起動", "free:adm:forcerestart", "force_restart", discord.ButtonStyle.danger, row=2)
        _btn(self, "🔁 認証の方式（ベッドロック／このBot）", "free:adm:verifymode", "verify_mode", row=3)
        _btn(self, "🧹 管理パネルを並べ直す", "free:adm:tidy", "tidy", row=3)
        _btn(self, "📣 ここを通知チャンネルにする", "free:adm:notify", "notify_here", discord.ButtonStyle.success, row=4)
        _btn(self, "🌐 VPS の管理画面（つなぐ・止める）", "free:adm:vpsadmin", "vps_admin", row=4)


class InfoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🟢 対応可能", "free:admin:st:open", "st_open", discord.ButtonStyle.success, row=0)
        _btn(self, "🟡 遅れます", "free:admin:st:slow", "st_slow", row=0)
        _btn(self, "🔴 対応不可", "free:admin:st:closed", "st_closed", discord.ButtonStyle.danger, row=0)
        _btn(self, "🩺 Kyash・AI・Bot の状態", "free:adm:state", "state", discord.ButtonStyle.primary, row=1)
        _btn(self, "🎫 未読のチケット", "free:adm:tickets", "tickets", discord.ButtonStyle.primary, row=1)
        _btn(self, "💳 Kyash に接続（ログイン）", "free:adm:ky:login", "ky_login", discord.ButtonStyle.secondary, row=3)
        _btn(self, "💳 Kyash の接続状態", "free:adm:ky:status", "ky_status", discord.ButtonStyle.secondary, row=3)
        _btn(self, "📢 お知らせを書く", "free:adm:news:add", "news_add", discord.ButtonStyle.success, row=2)
        _btn(self, "🤖 管理AI（Sonnet 5.5）", "free:adm:aiadm:sonnet", "aiadm_sonnet", discord.ButtonStyle.primary, row=4)
        _btn(self, "🧠 管理AI（Opus 5.5）", "free:adm:aiadm:opus", "aiadm_opus", discord.ButtonStyle.primary, row=4)
        _btn(self, "🗑 お知らせを消す", "free:adm:news:del", "news_del", row=2)


VIEWS = {"admin_orders": OrdersView, "admin_users": UsersView, "admin_server": ServerView, "admin_info": InfoView}


# ---------------------------------------------------------------- 中身
async def _thinking(interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)


async def _send(interaction, text: str = "", *, title: str = "", **kw):
    if title:
        kw["embed"] = discord.Embed(title=title, description=text[:4000] or "（なし）", color=0x5865F2)
        text = ""
    if interaction.response.is_done():
        return await interaction.followup.send(text or None, ephemeral=True, **kw)
    return await interaction.response.send_message(text or None, ephemeral=True, **kw)


def jobs_text(A) -> str:
    with A._jobs_lock:
        rows = [dict(j) for j in A._jobs.values() if j.get("status") in ("running", "queued")]
    if not rows:
        return "実行中・順番待ちの注文はありません。"
    out = []
    for j in rows[:20]:
        mode = {"tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに"}.get(j.get("mode"), "🐱 にゃんこ")
        state = "⚙️ 実行中" if j.get("status") == "running" else "⏳ 順番待ち"
        last = str((j.get("log") or [""])[-1])[9:70] if j.get("log") else ""
        out.append(f"{state}　{mode}　{int(time.time() - float(j.get('created') or time.time())) // 60}分前から\n> {last}")
    return "\n".join(out)


def recent_text(A, limit: int = 12) -> str:
    with A._orders_lock:
        rows = sorted(((k, dict(v)) for k, v in A._orders.items()), key=lambda kv: -float(kv[1].get("created", 0)))[:limit]
    if not rows:
        return "まだ注文はありません。"
    out = []
    for _k, o in rows:
        when = time.strftime("%m/%d %H:%M", time.localtime(float(o.get("created", 0))))
        state = qa_bot.STATE_NAMES.get(o.get("state"), o.get("state"))
        pay = "🎁 無料" if not int(o.get("amount") or 0) else f"💳 {int(o['amount']):,}円"
        summary = str(o.get("summary") or "").replace("\n", " ")
        out.append(f"`{when}` **{state}**　{pay}\n> {summary[:70]}")
    return "\n".join(out)


def _day_start(days_ago: int = 0) -> float:
    now = datetime.datetime.now(core.JST)
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=days_ago)).timestamp()


def sales(G, since: float) -> dict:
    """台帳の記録（history）から、支払い済みの売上・件数と、無料で実行した件数を出す。"""
    with G._ledger() as db:
        rows = db.execute(f"SELECT shop, amount FROM history WHERE created >= ? AND COALESCE(direct,0)=0 "
                          f"AND state IN ({','.join('?' * len(PAID_STATES))})", (since, *PAID_STATES)).fetchall()
    paid = [(r["shop"], int(r["amount"] or 0)) for r in rows if int(r["amount"] or 0) > 0]
    per: dict[str, int] = {}
    for shop, amount in paid:
        per[shop] = per.get(shop, 0) + amount
    return {"yen": sum(a for _s, a in paid), "paid": len(paid), "free": sum(1 for r in rows if not int(r["amount"] or 0)), "per": per}


def sales_text(G) -> str:
    out = []
    for label, since in (("今日", _day_start(0)), ("7日間", _day_start(6)), ("30日間", _day_start(29))):
        s = sales(G, since)
        per = "・".join(f"{SHOP_JA.get(k, k)} {v:,}円" for k, v in sorted(s["per"].items(), key=lambda kv: -kv[1]))
        out.append(f"**{label}**：💰 **{s['yen']:,}円**（支払い {s['paid']}件）・🎁 無料 {s['free']}件" + (f"\n> {per}" if per else ""))
    return "\n".join(out) + "\n\n※ 日本時間。支払い済み・実行中・完了の注文を数えています（未払い・期限切れは含みません）。"


def blocked_ids(bot) -> list[int]:
    return [int(x) for x in (bot.settings.get("blocked") or []) if str(x).isdigit()]


def set_blocked(bot, uid: int, on: bool) -> None:
    ids = [i for i in blocked_ids(bot) if i != uid]
    if on:
        ids.append(uid)
    bot.settings.set("blocked", ids)


def lookup_text(bot, uid: int) -> str:
    free = bot.free
    lines = [f"**<@{uid}>**（ID `{uid}`）"]
    if free.unlimited(uid):
        lines.append("👑 管理者（いつでも無料）")
    lines.append("🎁 今日の無料：" + ("**使用済み**" if free.store.used_today(uid) else "まだ使える"))
    lines.append("🚫 ブロック：" + ("**ブロック中**" if uid in blocked_ids(bot) else "なし"))
    active = bot.active.get(uid)
    if active:
        kind, ident = active
        if kind == "job":
            st = free.status(uid, ident) or {}
            lines.append(f"⚙️ 進行中の実行：{st.get('status', '不明')}（{st.get('step', 0)}/{st.get('total', 0)}）")
        else:
            o = free.my_order(uid, ident) or {}
            lines.append(f"🧾 進行中の注文：{qa_bot.STATE_NAMES.get(o.get('state'), o.get('state', '不明'))}・{o.get('amount', 0)}円")
    else:
        lines.append("進行中の注文：なし（Bot の再起動より前のものは分かりません）")
    t = bot.tickets.open_for(uid)
    lines.append(f"🎫 チケット：<#{t}>" if t else "🎫 チケット：なし")
    return "\n".join(lines)


def state_text(bot) -> str:
    import kyash_gateway
    A = bot.free.A
    st = kyash_gateway.status()
    exp = datetime.datetime.fromtimestamp(st["expires_at"], core.JST).strftime("%m/%d %H:%M") if st.get("expires_at") else "不明"
    ky = ("✅ 接続中" if st.get("ready") else "⚠️ 要確認") if st.get("connected") else "❌ 未接続"
    with A._jobs_lock:
        running = sum(1 for j in A._jobs.values() if j.get("status") == "running")
        queued = sum(1 for j in A._jobs.values() if j.get("status") == "queued")
    up = int(time.time() - getattr(bot, "_started", time.time()))
    paused = [core.GAME_LABELS[g] for g in core.GAMES if admin_ops.paused_shop(g)]
    return "\n".join([
        f"💳 **Kyash**：{ky}（{st.get('user_name') or '名前なし'}・トークン期限 {exp}）" + (f"\n> {st['last_error']}" if st.get("last_error") else ""),
        f"🤖 **AI（お問い合わせ）**：{'✅ 使える' if qa_bot.enabled() else '❌ 鍵なし（固定文で案内）'}（{qa_bot.MODEL}）",
        f"🖥 **Bot**：起動から {up // 3600}時間{up % 3600 // 60}分・お店の版 {A.APP_VERSION}",
        f"⚙️ **実行**：実行中 {running}件・順番待ち {queued}件",
        f"🧩 **パネル**：{len(bot.panels.all())}枚を自動更新中",
        "⏸ **受付停止**：" + ("・".join(paused) if paused else "なし"),
    ])


# ---------------------------------------------------------------- 入力フォーム
class LookupModal(discord.ui.Modal, title="お客さんを調べる"):
    uid = discord.ui.TextInput(label="ユーザーID（右クリック／長押し →「IDをコピー」）", max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.uid.value).strip().strip("<@!>")
        if not raw.isdigit():
            return await _send(interaction, "数字のユーザーIDを入れてください。")
        await customer_card(interaction, int(raw))


class ResetModal(discord.ui.Modal, title="無料をリセット"):
    uid = discord.ui.TextInput(label="ユーザーID（右クリック／長押し →「IDをコピー」）", max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "free_reset", {"user": str(self.uid.value)})


class BlockModal(discord.ui.Modal, title="ブロック・解除"):
    uid = discord.ui.TextInput(label="ユーザーID", max_length=25)
    action = discord.ui.TextInput(label="「ブロック」か「解除」", max_length=4, default="ブロック")

    async def on_submit(self, interaction: discord.Interaction):
        act = str(self.action.value).strip()
        if act not in ("ブロック", "解除"):
            return await _send(interaction, "ユーザーID（数字）と「ブロック」か「解除」を入れてください。")
        await _run_op(interaction, "block_set", {"user": str(self.uid.value), "state": "block" if act == "ブロック" else "unblock"})


class CouponModal(discord.ui.Modal, title="無料クーポンを発行"):
    days = discord.ui.TextInput(label="有効な日数（1〜365）", max_length=3, default="30")
    note = discord.ui.TextInput(label="メモ（任意・だれに渡すかなど）", required=False, max_length=60)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "coupon_free", {"days": str(self.days.value), "note": str(self.note.value or "")})


class PauseView(discord.ui.View):
    """ゲームごとの受付の停止・再開（押した人にだけ見える）。"""

    def __init__(self):
        super().__init__(timeout=600)
        for g in core.GAMES:
            off = admin_ops.paused_shop(g)
            b = discord.ui.Button(label=f"{core.GAME_LABELS[g]}：{'⏸ 停止中 → 再開する' if off else '▶️ 受付中 → 止める'}",
                                  style=discord.ButtonStyle.success if off else discord.ButtonStyle.danger, row=core.GAMES.index(g))
            b.callback = self._mk(g)
            self.add_item(b)

    @staticmethod
    def _mk(game):
        async def cb(interaction: discord.Interaction):
            if not _guard(interaction):
                return await interaction.response.send_message(DENIED, ephemeral=True)
            from discord_free import opsreg
            await interaction.response.defer()
            await opsreg.call(interaction.client, "pause_set",
                              {"game": game, "state": "open" if admin_ops.paused_shop(game) else "stop"},
                              who=interaction.user.id)
            await interaction.edit_original_response(content=pause_text(), view=PauseView())
        return cb


def pause_text() -> str:
    return ("**ゲームごとの受付**（止めると、パネルに「⏸ 受付停止中」と出て、新しい注文を受けません。実行中の注文はそのまま進みます）\n"
            + "\n".join(f"{core.GAME_LABELS[g]}：{'⏸ 停止中' if admin_ops.paused_shop(g) else '▶️ 受付中'}" for g in core.GAMES))


# ---------------------------------------------------------------- ボタンの動き
async def _run_op(ia, name: str, args: dict | None = None, *, title: str = "", pin: str = "", code: str = "",
                  defer: bool | None = None, ticket: str = "", account: str = "", attachment: discord.Attachment | None = None):
    """操作の台帳（opsreg）を通して実行し、結果を押した人にだけ見せる。VPS の管理画面も同じ台帳を呼ぶ。
    見るだけの操作は見出しつき（埋め込み）、変える操作はふつうの文で返す。返事をしてから、パネルを作り直す。
    defer：先に「考え中」にするか（既定は見るだけの操作だけ。設定の変更はすぐ終わるので、そのまま返事をする）。"""
    from discord_free import opsreg
    o = opsreg.REG.get(name)
    if defer is None:
        defer = o is None or o.kind == "view"
    if defer and not ia.response.is_done():
        await _thinking(ia)
    r = await opsreg.call(ia.client, name, args, who=ia.user.id, via="discord", pin=pin, code=code, ticket=ticket,
                          refresh_later=True, account=account, attachment=attachment)
    if not r["ok"]:
        await _send(ia, "⚠️ " + r["text"])
        if o is not None and o.needs_auth and console.locked_minutes(ia.client.settings):
            await ia.client.alert("console_lock", f"🚨 **遠隔操作の暗証番号が続けてまちがえられたので、1時間ロックしました**（<@{ia.user.id}>）。"
                                                  "心当たりがなければ、Discord のパスワードを変えてください。", every=0)
    elif r["kind"] == "view" or title:
        await _send(ia, r["text"], title=title or r["title"])
    else:
        await _send(ia, r["text"])
    if r["refresh"]:
        await ia.client.refresh_panels(r["refresh"])


async def _jobs(ia):
    await _run_op(ia, "jobs", title="📋 実行中・順番待ち")


async def _recent(ia):
    await _run_op(ia, "recent", title="🧾 最近の注文（新しい順に12件）")


async def _sales(ia):
    await _run_op(ia, "sales", title="💰 売上")


async def _pause(ia):
    await _send(ia, pause_text(), view=PauseView())


async def _today(ia):
    await _run_op(ia, "today_free")


async def _lookup(ia):
    await ia.response.send_modal(LookupModal())


async def _reset(ia):
    await ia.response.send_modal(ResetModal())


async def _coupon(ia):
    await ia.response.send_modal(CouponModal())


async def _block(ia):
    await ia.response.send_modal(BlockModal())


async def _lock(ia):
    await _run_op(ia, "lock_public")


async def _gate(ia):
    await _run_op(ia, "gate")


async def _ungate(ia):
    await _run_op(ia, "ungate")


async def _refresh(ia):
    await _run_op(ia, "refresh_all", defer=True)   # 約21枚を書き換えるので先に「考え中」（3秒制限でタイムアウトしていた）


def _status(key):
    async def run(ia):
        await _run_op(ia, "support_status", {"key": key})
    return run


async def _verify_mode(ia):
    ext = not ia.client.settings.get("verify_external", False)
    await _run_op(ia, "verify_mode", {"mode": "bedrock" if ext else "bot"})


async def _state(ia):
    await _run_op(ia, "state")


ACTIONS = {"jobs": _jobs, "recent": _recent, "sales": _sales, "pause": _pause, "today": _today, "lookup": _lookup,
           "reset": _reset, "coupon": _coupon, "block": _block, "lock": _lock, "gate": _gate, "ungate": _ungate,
           "refresh": _refresh, "st_open": _status("open"), "st_slow": _status("slow"), "st_closed": _status("closed"),
           "state": _state, "verify_mode": _verify_mode}


# ================================================================ 💴 料金・割引（5枚目）
import payments  # noqa: E402

PRICE_GROUPS = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "boku": "👹 ボク殺3", "psp2": "🎌 プロスピ（新）", "phanpara": "🌀 ファンパレ", "other": "🎫 チケット・ソース"}
DEFAULT_KYASH_OFF = 20


def price_group(key: str) -> str:
    if key.startswith("tsum_"):
        return "tsum"
    if key.startswith("puni_"):
        return "puni"
    if key.startswith("boku_"):
        return "boku"
    if key.startswith("psp2_"):
        return "psp2"
    if key.startswith("phanpara_"):
        return "phanpara"
    if key.startswith(("ticket_", "source_")):
        return "other"
    return "nyanko"


def apply_settings(settings) -> None:
    """保存してある無料のルール・Kyash 払いの割引を、起動時に反映する。"""
    v = settings.get("free_max")
    if isinstance(v, int) and 0 <= v <= 100000:
        core.FREE_MAX = v
    low = settings.get("paypay_min")
    if isinstance(low, int) and 0 <= low <= 1000000:
        core.PAYPAY_MIN = low
    off = settings.get("kyash_off_pct")
    if isinstance(off, int) and 0 <= off <= 90:
        payments.PAYPAY_OFF_PCT = off


def prices_text(A) -> str:
    from pricing import PRICE_LABELS
    out = []
    for g, label in PRICE_GROUPS.items():
        rows = [f"{PRICE_LABELS.get(k, k).split('：', 1)[-1]}　**{v:,}円**" for k, v in A.PRICES.items() if price_group(k) == g]
        out.append(f"**{label}**\n" + "\n".join(f"・{r}" for r in rows))
    return "\n\n".join(out)


def money_summary() -> str:
    s = admin_ops.sale()
    sale = (f"🏷 セール **{s['pct']}%引き**（{'・'.join(SHOP_JA.get(x, x) for x in s['shops'])}・"
            f"{datetime.datetime.fromtimestamp(s['until'], core.JST).strftime('%m/%d %H:%M')} まで）") if s else "🏷 セール：なし"
    mins = {g: admin_ops.min_order(g) for g in core.GAMES}
    mn = "・".join(f"{SHOP_JA[g]} {v:,}円〜" for g, v in mins.items() if v) or "なし"
    off = payments.PAYPAY_OFF_PCT
    return "\n".join([f"🎁 無料：{core.free_rule()}", f"💳 Kyash 払いの割引：**{off}%引き**" if off else "💳 Kyash 払いの割引：なし",
                      sale, f"🛒 最低購入額：{mn}",
                      f"🔻 PayPay の最低額：{core.PAYPAY_MIN:,}円（これ未満は Kyash だけ）" if core.PAYPAY_MIN > 0 else "🔻 PayPay の最低額：なし"])


class PricesView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "📋 料金表", "free:adm:price:list", "price_list", discord.ButtonStyle.primary, row=0)
        _btn(self, "✏️ 料金を変える", "free:adm:price:edit", "price_edit", discord.ButtonStyle.success, row=0)
        _btn(self, "🏷 セール", "free:adm:price:sale", "price_sale", row=1)
        _btn(self, "🛒 最低購入額", "free:adm:price:min", "price_min", row=1)
        _btn(self, "💳 Kyash払いの割引", "free:adm:price:off", "price_off", row=1)
        _btn(self, "🎁 無料のルール", "free:adm:price:free", "price_free", row=2)
        _btn(self, "🔻 PayPayの最低額", "free:adm:pp:min", "pp_min", row=2)   # 最低額は、ここに1か所にまとめる（もとは 🟥 PayPay）


class PriceEditView(discord.ui.View):
    """料金を変える：部門 → メニュー → 新しい料金（押した人にだけ見える）。"""

    def __init__(self, A, group: str | None = None):
        super().__init__(timeout=600)
        from pricing import PRICE_LABELS
        self.A = A
        if group is None:
            sel = discord.ui.Select(placeholder="どの部門の料金を変えますか？",
                                    options=[discord.SelectOption(label=v, value=k) for k, v in PRICE_GROUPS.items()])

            async def pick_group(ia: discord.Interaction):
                if not _guard(ia):
                    return await ia.response.send_message(DENIED, ephemeral=True)
                await ia.response.edit_message(content=f"{PRICE_GROUPS[sel.values[0]]}：変えるメニューを選んでください。",
                                               view=PriceEditView(self.A, sel.values[0]))
            sel.callback = pick_group
        else:
            keys = [k for k in A.PRICES if price_group(k) == group][:25]
            sel = discord.ui.Select(placeholder="変えるメニュー", options=[
                discord.SelectOption(label=PRICE_LABELS.get(k, k).split("：", 1)[-1][:100], value=k,
                                     description=f"いま {A.PRICES[k]:,}円") for k in keys])

            async def pick_item(ia: discord.Interaction):
                if not _guard(ia):
                    return await ia.response.send_message(DENIED, ephemeral=True)
                await ia.response.send_modal(PriceModal(self.A, sel.values[0]))
            sel.callback = pick_item
        self.add_item(sel)


class PriceModal(discord.ui.Modal, title="料金を変える"):
    def __init__(self, A, key: str):
        super().__init__()
        from pricing import PRICE_LABELS
        self.A, self.key = A, key
        self.yen = discord.ui.TextInput(label=f"{PRICE_LABELS.get(key, key)}（円）"[:45], default=str(A.PRICES[key]), max_length=6)
        self.add_item(self.yen)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "price_set", {"key": self.key, "yen": str(self.yen.value)})


class SaleModal(discord.ui.Modal, title="セール"):
    pct = discord.ui.TextInput(label="割引（1〜50 %。0 でセールを終える）", max_length=2, default="10")
    hours = discord.ui.TextInput(label="期間（時間。1〜2160）", max_length=4, default="24")
    shops = discord.ui.TextInput(label="対象（にゃんこ・ツムツム・ぷにぷに）", max_length=30, default="にゃんこ,ツムツム,ぷにぷに")
    label = discord.ui.TextInput(label="セールの名前（任意）", required=False, max_length=40)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "sale_set", {"pct": str(self.pct.value), "hours": str(self.hours.value),
                                                "shops": str(self.shops.value), "label": str(self.label.value or "")})


class MinOrderModal(discord.ui.Modal, title="最低購入額（0 でなし）"):
    def __init__(self):
        super().__init__()
        self.boxes = {}
        for g in core.GAMES:
            box = discord.ui.TextInput(label=f"{core.GAME_LABELS[g]}（円）", max_length=6, default=str(admin_ops.min_order(g)))
            self.add_item(box)
            self.boxes[g] = box

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "min_order_set", {g: str(b.value) for g, b in self.boxes.items()})


class OffModal(discord.ui.Modal, title="Kyash 払いの割引"):
    def __init__(self):
        super().__init__()
        self.pct = discord.ui.TextInput(label="割引（0〜90 %。0 で割引なし）", max_length=2, default=str(payments.PAYPAY_OFF_PCT))
        self.add_item(self.pct)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "kyash_off_set", {"pct": str(self.pct.value)})


class FreeRuleModal(discord.ui.Modal, title="無料のルール"):
    def __init__(self):
        super().__init__()
        self.yen = discord.ui.TextInput(label="この金額以内の注文を1日1回無料（円。0 でお休み）", max_length=6, default=str(core.FREE_MAX))
        self.add_item(self.yen)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "free_rule_set", {"yen": str(self.yen.value)})


async def _price_list(ia):
    await _send(ia, prices_text(ia.client.free.A), title="📋 料金表（いまの料金）")


async def _price_edit(ia):
    await _send(ia, "どの部門の料金を変えますか？", view=PriceEditView(ia.client.free.A))


async def _price_sale(ia):
    await ia.response.send_modal(SaleModal())


async def _price_min(ia):
    await ia.response.send_modal(MinOrderModal())


async def _price_off(ia):
    await ia.response.send_modal(OffModal())


async def _price_free(ia):
    await ia.response.send_modal(FreeRuleModal())


TITLES["admin_prices"] = "💴 料金・割引"
VIEWS["admin_prices"] = PricesView
ACTIONS.update({"price_list": _price_list, "price_edit": _price_edit, "price_sale": _price_sale, "price_min": _price_min,
                "price_off": _price_off, "price_free": _price_free})


# ================================================================ 🛠 注文を操作（🧾 注文・売上の中）
ORDER_STATES = {"unpaid": "💳 お支払い待ち", "paying": "⏳ 確認中", "hold": "⏳ 保留中", "paid": "🔁 支払い済み・実行待ち",
                "starting": "⚙️ 開始中", "started": "⚙️ 実行中", "done": "✅ 完了", "dead": "⚠️ 要確認（停止）"}


def order_detail(bot, oid: str) -> str:
    o = bot.free.order(oid)
    if not o:
        return "注文が見つかりません（期限切れで消えた可能性）。"
    when = datetime.datetime.fromtimestamp(o["created"], core.JST).strftime("%Y/%m/%d %H:%M")
    shop = {"tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに"}.get(o["shop"], "🐱 にゃんこ" if not o["product"] else SHOP_JA.get(o["product"], o["product"]))
    lines = [f"**注文番号**：`{oid}`",
             f"**状態**：{ORDER_STATES.get(o['state'], o['state'])}" + ("（前回止まった・やり直し可）" if o["retry"] else ""),
             f"**日時**：{when}", f"**部門**：{shop}",
             "**金額**：" + ("🎁 無料" if not o["amount"] else f"{o['amount']:,}円") + (f"（{o['pay']}）" if o["pay"] else ""),
             "**お客さん**：" + (f"<@{o['user']}>" if o["user"] else "不明（この仕組みを入れる前の注文など）"),
             f"**内容**：{o['summary'][:300] or '（なし）'}"]
    if o["diag"]:
        lines.append(f"**メモ**：{o['diag'][:200]}")
    if o["coupon_issued"]:
        lines.append(f"**発行したクーポン**：`{o['coupon_issued']}`")
    return "\n".join(lines)


def _do_order(bot, action: str, oid: str) -> str:
    """お店の本体の処理（Web の管理画面と同じ）を呼ぶ。返り値は結果の一言。"""
    A = bot.free.A
    with A.app.test_request_context("/"):   # 本体の処理は Flask の応答（jsonify）を使うので、その文脈を用意する
        if action == "start":
            with A._orders_lock:
                o = A._orders.get(oid)
            if not o or o["state"] != "paid":
                return "この注文は支払い済みではありません。"
            resp = A._start_paid_order(o)
            rc = resp[1] if isinstance(resp, tuple) else 200
            A._persist_orders()
            return "▶️ 実行を開始しました。" if rc == 200 else "いま待機枠がいっぱいです。少し待ってからもう一度押してください。"
        if action == "recheck":
            r = A._recheck_and_start(oid, "admin")
            return {"started": "🔁 入金を確認できたので、実行を開始しました。",
                    "paid": "🔁 入金を確認しました（支払い済み）。待機枠がいっぱいのため、あとで「▶️ 実行を開始」を押してください。",
                    "skip": "この注文は確認し直せません（送金リンクがない、または開始済み）。"}.get(
                r, f"まだ入金を確認できません（{r}）。Kyash アプリで着金を確認できたときだけ「✅ 入金済みにして開始」を押してください。")
        return A._admin_change_order({"paid": "order_paid", "hold": "order_hold", "dead": "order_dead"}[action], oid)


class OrderPickView(discord.ui.View):
    """最近の注文（全員分・新しい順）から1件選ぶ。"""

    def __init__(self, bot):
        super().__init__(timeout=900)
        rows = bot.free.recent_orders(None, 25)
        opts = []
        for r in rows:
            when = datetime.datetime.fromtimestamp(r["created"], core.JST).strftime("%m/%d %H:%M")
            pay = "無料" if not r["amount"] else f"{r['amount']:,}円"
            opts.append(discord.SelectOption(label=f"{when}｜{ORDER_STATES.get(r['state'], r['state'])}｜{pay}"[:100],
                                             description=(r["summary"] or "（内容なし）")[:100], value=r["order"]))
        if not opts:
            opts = [discord.SelectOption(label="注文はまだありません", value="-")]
        sel = discord.ui.Select(placeholder="操作する注文を選ぶ（新しい順に25件）", options=opts)

        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            if sel.values[0] == "-":
                return await ia.response.send_message("注文はまだありません。", ephemeral=True)
            await ia.response.send_message(embed=_order_embed(ia.client, sel.values[0]), view=OrderActionsView(ia.client, sel.values[0]),
                                           ephemeral=True)
        sel.callback = cb
        self.add_item(sel)


def _order_embed(bot, oid: str) -> discord.Embed:
    return discord.Embed(title="🛠 注文の詳細", description=order_detail(bot, oid), color=0x5865F2)


ORDER_BUTTONS = (("paid", "✅ 入金済みにして開始", discord.ButtonStyle.success, ("unpaid", "hold", "dead", "paying")),
                 ("recheck", "🔁 入金を確認し直す", discord.ButtonStyle.primary, ("unpaid", "hold", "dead")),
                 ("start", "▶️ 実行を開始", discord.ButtonStyle.success, ("paid",)),
                 ("hold", "⏸ 保留に戻す", discord.ButtonStyle.secondary, ("dead", "paid", "unpaid")),
                 ("dead", "🛑 停止（要確認にする）", discord.ButtonStyle.danger, ("unpaid", "hold", "paid")))


class OrderActionsView(discord.ui.View):
    """その注文の状態でできる操作だけを出す。"""

    def __init__(self, bot, oid: str):
        super().__init__(timeout=900)
        o = bot.free.order(oid) or {}
        for action, label, style, states in ORDER_BUTTONS:
            if o.get("state") not in states:
                continue
            if action == "recheck" and not o.get("pay"):
                continue   # 送金リンクがない注文は確認し直せない
            b = discord.ui.Button(label=label, style=style)
            b.callback = self._mk(action, oid)
            self.add_item(b)
        # ここから、その注文のお客さん・返金へ（パネルを行き来して ID を打ち直さずに済むように）
        if o.get("user"):
            c = discord.ui.Button(label="🔎 このお客さん", style=discord.ButtonStyle.primary, row=1)
            c.callback = self._customer(int(o["user"]))
            self.add_item(c)
        if o.get("amount") and o.get("state") in ("paid", "done", "dead", "hold"):
            r = discord.ui.Button(label=f"💸 返金の送金リンク（{int(o['amount']):,}円）", style=discord.ButtonStyle.danger, row=1)
            r.callback = self._refund(int(o["amount"]))
            self.add_item(r)

    @staticmethod
    def _customer(uid: int):
        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await customer_card(ia, uid)
        return cb

    @staticmethod
    def _refund(yen: int):
        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            why = _ops_ready(ia.client.settings)
            if why:
                return await _send(ia, "⚠️ " + why)
            await ia.response.send_modal(MoneyModal("link", ia.client.settings, yen_default=yen))
        return cb

    @staticmethod
    def _mk(action, oid):
        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            from discord_free import opsreg
            await ia.response.defer(ephemeral=True, thinking=True)
            r = await opsreg.call(ia.client, "order_action", {"order": oid, "action": action}, who=ia.user.id)
            await ia.followup.send(r["text"] if r["ok"] else "⚠️ " + r["text"], embed=_order_embed(ia.client, oid),
                                   view=OrderActionsView(ia.client, oid), ephemeral=True)
        return cb


async def _order(ia):
    await _send(ia, "操作する注文を選んでください。", view=OrderPickView(ia.client))


# ---- 👥 お客さんのカード：調べた結果から、その人の注文・無料のリセット・ブロックへ（注文・チケットからも開ける）
async def customer_card(ia, uid: int) -> None:
    from discord_free import opsreg
    if not ia.response.is_done():
        await _thinking(ia)
    r = await opsreg.call(ia.client, "lookup", {"user": str(uid)}, who=ia.user.id)
    await _send(ia, r["text"] if r["ok"] else "⚠️ " + r["text"], title="🔎 お客さんの状況" if r["ok"] else "",
                view=CustomerView(ia.client, uid))


class CustomerView(discord.ui.View):
    """1人のお客さんについて、続けてできること。"""

    def __init__(self, bot, uid: int):
        super().__init__(timeout=900)
        self.uid = uid
        rows = bot.free.recent_orders(uid, 25)
        if rows:
            opts = []
            for r in rows:
                when = datetime.datetime.fromtimestamp(r["created"], core.JST).strftime("%m/%d %H:%M")
                pay = "無料" if not r["amount"] else f"{r['amount']:,}円"
                opts.append(discord.SelectOption(label=f"{when}｜{ORDER_STATES.get(r['state'], r['state'])}｜{pay}"[:100],
                                                 description=(r["summary"] or "（内容なし）")[:100], value=r["order"]))
            sel = discord.ui.Select(placeholder=f"🧾 この人の注文（{len(rows)}件）を開く", options=opts, row=0)

            async def pick(ia: discord.Interaction):
                if not _guard(ia):
                    return await ia.response.send_message(DENIED, ephemeral=True)
                await ia.response.send_message(embed=_order_embed(ia.client, sel.values[0]),
                                               view=OrderActionsView(ia.client, sel.values[0]), ephemeral=True)
            sel.callback = pick
            self.add_item(sel)
        blocked = uid in blocked_ids(bot)
        for label, style, fn in (("♻️ 今日の無料をリセット", discord.ButtonStyle.secondary, self._reset),
                                 ("✅ ブロックを解除" if blocked else "🚫 ブロックする",
                                  discord.ButtonStyle.success if blocked else discord.ButtonStyle.danger, self._block(not blocked))):
            b = discord.ui.Button(label=label, style=style, row=1)
            b.callback = self._wrap(fn)
            self.add_item(b)

    @staticmethod
    def _wrap(fn):
        async def cb(ia):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await fn(ia)
        return cb

    async def _reset(self, ia):
        await _run_op(ia, "free_reset", {"user": str(self.uid)})

    def _block(self, on: bool):
        async def run(ia):
            await _run_op(ia, "block_set", {"user": str(self.uid), "state": "block" if on else "unblock"})
        return run


ACTIONS["order"] = _order


# ================================================================ 🟥 PayPay（6枚目）：請求リンク方式・Mac から直接通信
import paypay_gateway  # noqa: E402


def _ago(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, core.JST).strftime("%m/%d %H:%M") if ts else "—"


def paypay_summary(settings=None) -> str:
    """管理パネルの見出し：接続・受付・割引の関係（トークンそのものは出さない）。"""
    st = paypay_gateway.mobile_status()
    if st.get("connected"):
        life = f"・トークンの残り **{st['days_left']}日**" if st.get("days_left") is not None else ""
        conn = f"🔌 接続：**あり**（最後の更新 {_ago(st.get('refreshed_at') or st.get('imported_at'))}{life}）"
    else:
        conn = "🔌 接続：**なし**（下の「🔑 PayPayに接続（ログイン）」から接続できます）"
    on = payments.paypay_billing() and payments.switches().get("paypay")
    recv = ("✅ 受付：**オン**（支払い画面に「🟥 PayPayで支払う」が出ます）" if on
            else "⛔ 受付：**オフ**（お客さんには PayPay を出していません）")
    off = payments.PAYPAY_OFF_PCT
    note = (f"\n💡 受付オン・接続ありのあいだは「Kyash 払いの割引（{off}%）」は自動で止まります（PayPay休止中の割引のため）。" if off else "")
    low = ((f"\n🔻 PayPay の最低額：**{core.PAYPAY_MIN:,}円**（これ未満の注文は Kyash だけ）" if core.PAYPAY_MIN > 0 else "\n🔻 PayPay の最低額：なし")
           + "（変えるのは「💴 料金・割引」）")
    sc = ppops.scan(settings) if settings is not None else None
    pay = "" if sc is None else ("\n💠 支払いリンクで払う：" + ("⛔ オフ" if not sc["on"] else "🧪 確認だけ" if sc["dry"] else "💰 **本番**（上限なし）"))
    return "\n".join([conn, recv]) + low + pay + note + "\n残高・取引は Mac から直接 PayPay に問い合わせます（お金は動きません）。"


def paypay_recent_text(limit: int = 15) -> str:
    r = asyncio.run(paypay_gateway.mobile_recent_payments(limit))
    if not r.get("ok"):
        return f"⚠️ {r.get('reason')}"
    rows = []
    for it in r["items"]:
        amt, incoming = it.get("amount"), it.get("incoming")
        if incoming is None:
            incoming = amt is not None and amt > 0
        sign = "金額不明" if amt is None else (f"🟢 ＋{abs(amt):,}円（受け取り）" if incoming else f"🔴 －{abs(amt):,}円（送金・支払い）")
        ok = "" if it.get("status") in ("SUCCESS", "COMPLETED", "") else f"　{it.get('status')}"
        rows.append(f"`{it.get('when') or '—':>11}` {sign}{ok}\n　取引番号 `{it.get('id') or '—'}`")
    return "\n".join(rows) or "取引はまだありません。"


def _acct_of(ia) -> str:
    """いま選んでいる PayPay アカウント（空＝お店）。"""
    return getattr(ia.client, "_pp_acct", {}).get(ia.user.id, "")


def _acct_label(account: str) -> str:
    if not account:
        return "🏠 お店（自分）"
    try:
        from discord_free import vegapro
        p = vegapro.vegapro_store.store().get(account.split(":", 1)[1]) if account.startswith("vp:") else None
        return f"🤝 {(p or {}).get('name') or account}"
    except Exception:  # noqa: BLE001
        return account


class AccountSelect(discord.ui.Select):
    """PayPay の口座を選ぶ。"""

    def __init__(self, current: str):
        import paypay_gateway as G
        opts = [discord.SelectOption(label="🏠 お店（自分）", value="__self__", default=not current)]
        for aid in G.connected_accounts()[:24]:
            opts.append(discord.SelectOption(label=_acct_label(aid)[:100], value=aid, default=aid == current))
        super().__init__(placeholder="操作する口座を選ぶ…", options=opts, min_values=1, max_values=1)

    async def callback(self, ia: discord.Interaction):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        acct = "" if self.values[0] == "__self__" else self.values[0]
        store = getattr(ia.client, "_pp_acct", None)
        if store is None:
            store = ia.client._pp_acct = {}
        if acct:
            store[ia.user.id] = acct
        else:
            store.pop(ia.user.id, None)
        await ia.response.send_message(f"🔀 これからの PayPay の操作は **{_acct_label(acct)}** で行います（残高・送金・明細など）。", ephemeral=True)


async def _pp_account(ia):
    import paypay_gateway as G
    if not G.connected_accounts():
        return await ia.response.send_message("ほかの人の PayPay は、まだ1つも接続されていません。"
                                              "（接続されると、ここに出ます。）", ephemeral=True)
    v = discord.ui.View(timeout=300)
    v.add_item(AccountSelect(_acct_of(ia)))
    await ia.response.send_message(f"いまの口座：**{_acct_label(_acct_of(ia))}**\n操作する口座を選んでください。", view=v, ephemeral=True)


class PayPayView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "💴 残高", "free:adm:pp:bal", "pp_bal", discord.ButtonStyle.primary, row=0)
        _btn(self, "📜 最近の取引", "free:adm:pp:hist", "pp_hist", discord.ButtonStyle.primary, row=0)
        _btn(self, "🔌 接続を確かめる", "free:adm:pp:check", "pp_check", row=0)
        _btn(self, "🔎 取引番号で照合", "free:adm:pp:find", "pp_find", row=1)
        _btn(self, "🔑 PayPayに接続（ログイン）", "free:adm:pp:login", "pp_login", discord.ButtonStyle.primary, row=1)
        _btn(self, "🧪 請求リンクを作ってみる", "free:adm:pp:try", "pp_try", row=1)
        _btn(self, "💸 送金・出金・受け取り・明細", "free:adm:pp:ops", "pp_ops", discord.ButtonStyle.success, row=3)
        _btn(self, "✅ 受付をオン", "free:adm:pp:on", "pp_on", discord.ButtonStyle.success, row=2)
        _btn(self, "⛔ 受付をオフ", "free:adm:pp:off", "pp_off", discord.ButtonStyle.danger, row=2)
        _btn(self, "🔀 操作する口座", "free:adm:pp:acct", "pp_account", discord.ButtonStyle.secondary, row=2)
        _btn(self, "🔗 連携用にウェブもログイン", "free:adm:pp:weblogin", "pp_weblogin", discord.ButtonStyle.secondary, row=1)
        _btn(self, "🧪 連携ログインの診断", "free:adm:pp:webdiag", "pp_webdiag", discord.ButtonStyle.secondary, row=2)


async def _pp_bal(ia):
    await _run_op(ia, "pp_balance", title=f"💴 PayPay の残高（{_acct_label(_acct_of(ia))}）", account=_acct_of(ia))


def balance_text(r: dict) -> str:
    """残高（マネー＋マネーライト）を大きく、ポイントは別に（ポイントは残高に入れない）。"""
    lines = [f"**残高：{r['balance']:,}円**"]
    if len(r.get("money") or []) > 1:
        lines.append("　" + "／".join(f"{n} {v:,}円" for n, v in r["money"]))
    if r.get("use"):
        lines.append("　" + "／".join(f"{n} {v:,}円" for n, v in r["use"]))
    pts = r.get("points") or []
    if pts:
        lines.append("\n🅿️ " + "／".join(f"{n} {v:,}pt" for n, v in pts) + "\n-# ポイントは残高とは別です（送金・出金はできません）。")
    return "\n".join(lines)


async def _pp_hist(ia):
    await _run_op(ia, "pp_recent", title=f"📜 最近の取引（{_acct_label(_acct_of(ia))}）", account=_acct_of(ia))


async def _pp_check(ia):
    await _run_op(ia, "pp_check", account=_acct_of(ia))
    await ia.client.refresh_panels({"admin_paypay"})


def _set_paypay(on: bool) -> None:
    payments.set_switches({**payments.switches(), "paypay": on}, paypay_billing_on=on)


async def _pp_on(ia):
    await _run_op(ia, "pp_receive", {"state": "on"}, defer=True)   # 接続の確認に数秒かかる


async def _pp_off(ia):
    await _run_op(ia, "pp_receive", {"state": "off"})


class FindTxnModal(discord.ui.Modal, title="取引番号で照合"):
    txn = discord.ui.TextInput(label="取引番号", min_length=6, max_length=80)
    yen = discord.ui.TextInput(label="金額（円）", max_length=7)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "pp_find", {"txn": str(self.txn.value), "yen": str(self.yen.value)}, defer=True, account=_acct_of(interaction))


async def _pp_find(ia):
    await ia.response.send_modal(FindTxnModal())


# ---- ログイン（電話番号＋パスワード → SMS のリンク → 取り込み）。全部このパネルの中で終わる
from . import paypay_login  # noqa: E402


async def _login_result(ia, state: str):
    flow = paypay_login.FLOW
    if state == "sms":
        return await _send(ia, "📩 PayPay から、その電話番号に **SMS** が届きます。\n"
                               "SMS の中の**リンクを長押ししてコピー**し（開かなくてOK）、下のボタンから貼ってください（10分以内）。",
                           view=SmsView())
    if state == "done":
        bal = f"（残高 {flow.balance:,}円）" if isinstance(flow.balance, int) else ""
        on = payments.paypay_billing()
        await _send(ia, f"✅ PayPay に接続しました{bal}。\n"
                        + ("受付はオンのままです。" if on else "お客さんに出すには、「✅ 受付をオン」を押してください。"))
        return await ia.client.refresh_panels(set(core.GAMES) | {"admin_paypay", "admin_prices", "shop"})
    if state == "failed":
        return await _send(ia, f"⚠️ {flow.message}\nもう一度「🔑 PayPayに接続（ログイン）」からやり直せます（お金は動きません）。")
    await _send(ia, "⏳ まだ処理中です。1分ほど待って、もう一度「🔑 PayPayに接続（ログイン）」を押してください（続きから進めます）。")


class LoginModal(discord.ui.Modal, title="PayPay に接続（ログイン）"):
    phone = discord.ui.TextInput(label="PayPay の電話番号（例 09012345678）", min_length=10, max_length=13)
    password = discord.ui.TextInput(label="PayPay のパスワード（保存しません）", max_length=256)

    async def on_submit(self, interaction: discord.Interaction):
        await _login_op(interaction, "pp_login_start", {"phone": str(self.phone.value), "password": str(self.password.value)})


class SmsModal(discord.ui.Modal, title="SMS のリンク"):
    link = discord.ui.TextInput(label="SMS に届いたリンク（まるごと貼る）", style=discord.TextStyle.paragraph, max_length=600)

    async def on_submit(self, interaction: discord.Interaction):
        await _login_op(interaction, "pp_login_sms", {"link": str(self.link.value).strip()})


class SmsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=paypay_login.SMS_WAIT)

    @discord.ui.button(label="📩 SMSのリンクを入れる", style=discord.ButtonStyle.success)
    async def enter(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_modal(SmsModal())

    @discord.ui.button(label="やめる（最初からやり直す）", style=discord.ButtonStyle.secondary)
    async def stop(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        from discord_free import opsreg
        await opsreg.call(interaction.client, "pp_login_cancel", who=interaction.user.id)
        await interaction.response.edit_message(content="ログインをやめました。やり直すときは「🔑 PayPayに接続（ログイン）」から。", view=None)


async def _login_op(ia, name: str, args: dict) -> None:
    """ログインの操作を台帳で実行し、SMS 待ちなら「SMS のリンクを入れる」ボタンを添える。"""
    from discord_free import opsreg
    await ia.response.defer(ephemeral=True, thinking=True)
    r = await opsreg.call(ia.client, name, args, who=ia.user.id, refresh_later=True)
    state = (r.get("data") or {}).get("state")
    kw = {"view": SmsView()} if state == "sms" else {}
    await _send(ia, r["text"] if r["ok"] else "⚠️ " + r["text"], **kw)
    if r["refresh"] and state == "done":
        await ia.client.refresh_panels(r["refresh"])


async def _pp_login(ia):
    flow = paypay_login.FLOW
    if flow.busy() and not flow.mine(""):
        return await _send(ia, "いまは別の PayPay の接続の途中です。少し待ってからお試しください。")
    if flow.state == "sms":
        return await _send(ia, "📩 SMS のリンク待ちです。下のボタンから貼ってください。", view=SmsView())
    if flow.state == "starting":   # 前の操作の続き（時間がかかっている）→ 終わるまで待って結果を見せる
        await _thinking(ia)
        return await _login_result(ia, await flow.wait(120))
    wait = flow.locked_minutes()
    if wait:
        return await _send(ia, f"⚠️ パスワード違いが続いたので、あと約{wait}分は試せません。")
    await ia.response.send_modal(LoginModal())


ACTIONS["pp_login"] = _pp_login


# ---- 連携用のウェブログイン（別ログイン・SMS は数字コード）
class WebLoginModal(discord.ui.Modal, title="連携用にウェブもログイン"):
    phone = discord.ui.TextInput(label="PayPay の電話番号（例 09012345678）", min_length=10, max_length=13)
    password = discord.ui.TextInput(label="PayPay のパスワード（保存しません）", max_length=256)

    async def on_submit(self, interaction: discord.Interaction):
        await _web_login_op(interaction, "pp_weblogin_start",
                            {"phone": str(self.phone.value), "password": str(self.password.value)})


class WebOtpModal(discord.ui.Modal, title="SMS の数字コード"):
    code = discord.ui.TextInput(label="SMS に届いた数字コード（4〜8桁）", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        await _web_login_op(interaction, "pp_weblogin_otp", {"code": str(self.code.value).strip()})


class WebOtpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=paypay_login.SMS_WAIT)

    @discord.ui.button(label="📩 数字コードを入れる", style=discord.ButtonStyle.success)
    async def enter(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_modal(WebOtpModal())

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def stop(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        from discord_free import opsreg
        await opsreg.call(interaction.client, "pp_weblogin_cancel", who=interaction.user.id)
        await interaction.response.edit_message(content="連携ログインをやめました。", view=None)


async def _web_login_op(ia, name: str, args: dict) -> None:
    from discord_free import opsreg
    await ia.response.defer(ephemeral=True, thinking=True)
    r = await opsreg.call(ia.client, name, args, who=ia.user.id)
    state = (r.get("data") or {}).get("state")
    kw = {"view": WebOtpView()} if state == "sms" else {}
    await _send(ia, r["text"] if r["ok"] else "⚠️ " + r["text"], **kw)


async def _pp_weblogin(ia):
    flow = paypay_login.WEBFLOW
    if flow.state == "sms":
        return await _send(ia, "📩 SMS の数字コード待ちです。下のボタンから入れてください。", view=WebOtpView())
    if flow.state == "starting":
        await _thinking(ia)
        from discord_free import opsreg
        r = await opsreg.call(ia.client, "pp_weblogin_state", who=ia.user.id)
        return await _send(ia, r["text"])
    wait = flow.locked_minutes()
    if wait:
        return await _send(ia, f"⚠️ パスワード違いが続いたので、あと約{wait}分は試せません。")
    await ia.response.send_modal(WebLoginModal())


ACTIONS["pp_weblogin"] = _pp_weblogin


async def _pp_webdiag(ia):
    await _run_op(ia, "pp_weblogin_diag")


ACTIONS["pp_webdiag"] = _pp_webdiag


# ---- 💳 Kyash のログイン（メール＋パスワード →（必要なら）確認リンク）
class KyLoginModal(discord.ui.Modal, title="Kyash に接続（ログイン）"):
    email = discord.ui.TextInput(label="Kyash のメールアドレス", max_length=200)
    password = discord.ui.TextInput(label="Kyash のパスワード", max_length=256)

    async def on_submit(self, interaction: discord.Interaction):
        await _ky_login_op(interaction, "ky_login_start",
                           {"email": str(self.email.value).strip(), "password": str(self.password.value)})


class KyVerifyModal(discord.ui.Modal, title="Kyash の確認リンク"):
    link = discord.ui.TextInput(label="届いた確認リンク（まるごと貼る）", style=discord.TextStyle.paragraph, max_length=600)

    async def on_submit(self, interaction: discord.Interaction):
        await _ky_login_op(interaction, "ky_login_verify", {"link": str(self.link.value).strip()})


class KyVerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=1800)

    @discord.ui.button(label="📩 確認リンクを入れる", style=discord.ButtonStyle.success)
    async def enter(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_modal(KyVerifyModal())

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def stop(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        from discord_free import opsreg
        await opsreg.call(interaction.client, "ky_logout", who=interaction.user.id)
        await interaction.response.edit_message(content="Kyash のログインをやめました。", view=None)


async def _ky_login_op(ia, name: str, args: dict) -> None:
    from discord_free import opsreg
    await ia.response.defer(ephemeral=True, thinking=True)
    r = await opsreg.call(ia.client, name, args, who=ia.user.id, refresh_later=True)
    state = (r.get("data") or {}).get("state")
    kw = {"view": KyVerifyView()} if state == "verify" else {}
    await _send(ia, r["text"] if r["ok"] else "⚠️ " + r["text"], **kw)
    if r["refresh"] and state == "done":
        await ia.client.refresh_panels(r["refresh"])


async def _ky_login(ia):
    import kyash_gateway
    if kyash_gateway.status().get("verify_waiting"):
        return await _send(ia, "📩 Kyash の確認リンク待ちです。下のボタンから貼ってください。", view=KyVerifyView())
    await ia.response.send_modal(KyLoginModal())


ACTIONS["ky_login"] = _ky_login


async def _ky_status(ia):
    await _run_op(ia, "ky_status")


ACTIONS["ky_status"] = _ky_status
TITLES["admin_paypay"] = "🟥 PayPay"
VIEWS["admin_paypay"] = PayPayView
ACTIONS.update({"pp_bal": _pp_bal, "pp_hist": _pp_hist, "pp_check": _pp_check, "pp_on": _pp_on, "pp_off": _pp_off, "pp_account": _pp_account,
                "pp_find": _pp_find})


# ---- 🧪 請求リンクを作ってみる（お客さんに出るのと同じリンク。だれも払わなければお金は動かない）
class TryLinkModal(discord.ui.Modal, title="請求リンクを作ってみる"):
    yen = discord.ui.TextInput(label="金額（円・1〜100,000）", max_length=7, default="1")

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "pp_try_link", {"yen": str(self.yen.value)}, defer=True)


async def _pp_try(ia):
    await ia.response.send_modal(TryLinkModal())


# ---- 🧹 管理パネルを並べ直す
async def _tidy(ia):
    from discord_free.bot import PanelNotPrivate
    await _thinking(ia)
    try:
        n = await ia.client.tidy_admin(ia.channel)
    except PanelNotPrivate as exc:
        return await _send(ia, exc.text())
    await _send(ia, f"🧹 管理パネル {n}枚を、決まった順番で並べ直しました（"
                    + "／".join(TITLES[k] for k in core.ADMIN_KINDS) + "）。")


# ---- 📢 お知らせ
class NewsModal(discord.ui.Modal, title="お知らせを書く"):
    head = discord.ui.TextInput(label="見出し（例：年末年始の対応について）", max_length=80)
    text = discord.ui.TextInput(label="本文", style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "news_add", {"title": str(self.head.value), "body": str(self.text.value)})


class NewsDeleteView(discord.ui.View):
    def __init__(self, items):
        super().__init__(timeout=600)
        sel = discord.ui.Select(placeholder="消すお知らせを選ぶ", options=[
            discord.SelectOption(label=(x.get("title") or "お知らせ")[:100], description=(x.get("body") or "")[:100], value=str(i))
            for i, x in enumerate(items[:25])])

        async def cb(ia: discord.Interaction):
            await _run_op(ia, "news_del", {"id": str(items[int(sel.values[0])].get("at"))})   # ID（作った時刻）で消す＝並びが変わっても取り違えない
        sel.callback = cb
        self.add_item(sel)


async def _news_add(ia):
    await ia.response.send_modal(NewsModal())


async def _news_del(ia):
    items = list(ia.client.settings.get("news") or [])
    if not items:
        return await _send(ia, "いま載せているお知らせはありません。")
    await _send(ia, "どのお知らせを消しますか？", view=NewsDeleteView(items))


ACTIONS.update({"pp_try": _pp_try, "tidy": _tidy, "news_add": _news_add, "news_del": _news_del})


# ---- 🎫 未読のチケット（管理者がまだ見ていないメッセージがあるチケット）
async def _tickets(ia):
    await _run_op(ia, "tickets")


ACTIONS["tickets"] = _tickets


# ---- 🔻 PayPay の最低額（これ未満の注文には PayPay のボタンを出さない。Kyash はそのまま使える）
class PayPayMinModal(discord.ui.Modal, title="PayPay の最低額"):
    def __init__(self):
        super().__init__()
        self.yen = discord.ui.TextInput(label="この金額以上の注文だけ PayPay で払える（円。0 でなし）", max_length=7,
                                        default=str(core.PAYPAY_MIN))
        self.add_item(self.yen)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "paypay_min_set", {"yen": str(self.yen.value)})


async def _pp_min(ia):
    await ia.response.send_modal(PayPayMinModal())


ACTIONS["pp_min"] = _pp_min


# ---- 📣 管理者の通知チャンネル（有料の注文・失敗・チケット・異常が流れる）
async def _notify_here(ia):
    await _thinking(ia)
    bot = ia.client
    if bot.settings.get("notify_channel") == ia.channel_id:
        bot.settings.set("notify_channel", 0)
        await _send(ia, "📣 通知チャンネルをやめました（異常は管理者への DM で知らせます）。")
        return await bot.refresh_panels({"admin_server"})
    bot.settings.set("notify_channel", ia.channel_id)
    await _send(ia, "📣 このチャンネルを通知チャンネルにしました。有料の注文・失敗・チケット・異常（接続切れ・ログイン失敗の連続など）が流れます。\n"
                    "※ お客さんに見えないチャンネルにしてください。もう一度押すとやめます。")
    await bot.notify("📣 通知のテストです。ここに届いていれば設定できています。")
    await bot.refresh_panels({"admin_server"})


ACTIONS["notify_here"] = _notify_here


async def _vps_admin(ia):
    from discord_free import vpslink
    await _run_op(ia, "vps_admin_set", {"state": "off" if vpslink.enabled(ia.client.settings) else "on"})


ACTIONS["vps_admin"] = _vps_admin


async def _aiadm_sonnet(ia):
    await ia.client.admin_ai_open(ia, "sonnet")


async def _aiadm_opus(ia):
    await ia.client.admin_ai_open(ia, "opus")


ACTIONS.update({"aiadm_sonnet": _aiadm_sonnet, "aiadm_opus": _aiadm_opus})


# ---- 📈 日報・🤖 AIの原価・🎰 くじの履歴・🛟 安全に再起動（2026-12-01）
async def _report(ia):
    await _run_op(ia, "report", title=f"📈 きょうの日報（{core.today()}・いままで）")


async def _aicost(ia):
    await _run_op(ia, "aicost")


async def _kujihist(ia):
    await _run_op(ia, "kujihist", title="🎰 くじの履歴（新しい20件）")


async def _safe_restart(ia):
    await _run_op(ia, "safe_restart")


async def _cancel_restart(ia):
    await _run_op(ia, "cancel_restart")


class ForceRestartConfirm(discord.ui.View):
    """⚡ 強制再起動の確認。実行中の注文は中断されるので、件数を見せてから押してもらう（5分で無効）。"""

    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="⚡ 今すぐ再起動する", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await interaction.response.edit_message(content="⚡ 再起動します。15秒ほどで戻ります。", view=None)
        await interaction.client.force_restart(f"<@{interaction.user.id}>", interaction.user.id)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, _b):
        self.stop()
        await interaction.response.edit_message(content="やめました。", view=None)


async def _force_restart(ia):
    await _thinking(ia)
    n = len(await asyncio.to_thread(ia.client.busy_now))
    warn = (f"⚠️ いま **実行中・入金確認中の注文が {n}件** あります。**中断されます**"
            "（2時間以内の注文は、起動後に自動で続きから再開を試みます。うまくいかなければお客さんに「もう一度実行」の DM が届きます）。"
            if n else "いま実行中の注文はありません。")
    await _send(ia, "⚡ **強制再起動**：注文の終わりを待たずに、すぐボットを再起動します。\n" + warn +
                "\n-# 待てるときは「🛟 安全に再起動」を使ってください。", view=ForceRestartConfirm())


async def _psp_wait(ia):
    """プロスピ代行で、入金済み・まだ引き継ぎ情報を消していない注文の一覧（管理者が手作業で代行するとき）。"""
    await _thinking(ia)
    from discord_free import bot as B
    from discord_free import psp as P
    rows = await asyncio.to_thread(ia.client.free.recent_orders, None, 300)
    out, v = [], discord.ui.View(timeout=900)
    for r in rows:
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        if r.get("product") != "psp" or res.get("product") != "psp":
            continue
        ref = res.get("ref", "")
        if not ia.client.psp_creds.get(ref):   # 完了して消した注文は出さない
            continue
        when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
        who = f"<@{r['user']}>" if r.get("user") else "（不明）"
        out.append(f"`{when}` {P.product_label(res.get('product_key',''), int(res.get('laps') or 0))}"
                   + ("・エナジー有" if res.get("energy") else "") + f"　{who}")
        if len(v.children) < 21:   # 1注文=3ボタン（Discord の上限25以内に収める）
            v.add_item(B.psp_cred_button(ref))
            v.add_item(psp_start_button(ref))
            v.add_item(psp_done_button(ref))
    if not out:
        return await _send(ia, "🎌 作業待ちのプロスピ代行はありません。", title="🎌 プロスピ作業待ち")
    await _send(ia, "\n".join(out[:15]) + "\n-# 🔑 引き継ぎ情報・▶️ 開始をDM・✅ 完了（対象メニューは添付を確認してから完了DM）。",
                title="🎌 プロスピ作業待ち", view=v)


def psp_start_button(ref: str) -> discord.ui.Button:
    """作業待ちの注文で、お客さんに「開始しました」の定型DMを送る（手作業の代行のとき）。"""
    b = discord.ui.Button(label="▶️ 開始をDM", style=discord.ButtonStyle.primary)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "psp_start", {"ref": ref}, defer=True)
    b.callback = cb
    return b


def psp_run_button(ref: str) -> discord.ui.Button:
    """エンジンがあるとき：自動で Vロードを回す（管理者だけ）。"""
    b = discord.ui.Button(label="▶️ 自動で回す", style=discord.ButtonStyle.success)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "psp_run", {"ref": ref}, defer=True)
    b.callback = cb
    return b


def psp_stop_button(ref: str) -> discord.ui.Button:
    b = discord.ui.Button(label=f"⏹ 止める {ref[:10]}", style=discord.ButtonStyle.danger)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "psp_stop", {"ref": ref}, defer=True)
    b.callback = cb
    return b


def psp_done_button(ref: str) -> discord.ui.Button:
    b = discord.ui.Button(label="✅ 完了にする", style=discord.ButtonStyle.success)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        from discord_free import psp
        cred = await asyncio.to_thread(ia.client.psp_creds.get, ref)
        if cred and psp.completion_attachment_required(ia.client.settings, cred.get("product", "")):
            return await ia.response.send_modal(PspCompletionModal(ref))
        await _run_op(ia, "psp_done", {"ref": ref}, defer=True)
    b.callback = cb
    return b


class PspCompletionModal(discord.ui.Modal, title="プロスピの納品前チェック"):
    upload = discord.ui.Label(text="作業結果のファイル（1つ・10MB以下）",
                              component=discord.ui.FileUpload(custom_id="psp:done:file", required=False, min_values=0, max_values=1))

    def __init__(self, ref: str):
        super().__init__()
        self.ref = ref

    async def on_submit(self, ia: discord.Interaction):
        if not _guard(ia):
            return await _send(ia, DENIED)
        from discord_free import psp
        files = self.upload.component.values
        attachment = files[0] if files else None
        manual = "**目で確認**\n送る相手と注文、ファイルの中身が合っているか、余計な情報が写っていないかを確認してください。"
        error = psp.completion_attachment_error(attachment)
        if error:
            return await _send(ia, f"**自動チェック**\n⚠️ {error}\n\n{manual}")
        cred = await asyncio.to_thread(ia.client.psp_creds.get, self.ref)
        if not cred:
            return await _send(ia, "この受付番号は見つかりません（完了済みかもしれません）。")

        view = discord.ui.View(timeout=300)
        send = discord.ui.Button(label="✅ 確認して完了DMを送る", style=discord.ButtonStyle.success)

        async def confirm(confirm_ia):
            if not _guard(confirm_ia):
                return await _send(confirm_ia, DENIED)
            view.stop()
            await confirm_ia.response.edit_message(view=None)
            await _run_op(confirm_ia, "psp_done", {"ref": self.ref}, defer=False, attachment=attachment)

        send.callback = confirm
        view.add_item(send)
        filename = discord.utils.escape_markdown(attachment.filename)
        label = psp.product_label(cred.get("product", ""), int(cred.get("laps") or 0))
        await _send(ia, f"**自動チェック**\n✅ 添付1件・10MB以下（{filename}）\n\n"
                    f"{manual}\n送信先 <@{cred['uid']}>\n注文 {label}（受付番号 `{self.ref}`）",
                    view=view, allowed_mentions=discord.AllowedMentions.none())


def psp2_run_button(ref: str) -> discord.ui.Button:
    """新エンジン作業待ちの注文を、手動で再実行する（管理者だけ）。"""
    b = discord.ui.Button(label=f"▶️ 再実行 {ref[:10]}", style=discord.ButtonStyle.success)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "psp2_run", {"ref": ref}, defer=True)
    b.callback = cb
    return b


def psp2_stop_button(ref: str) -> discord.ui.Button:
    b = discord.ui.Button(label=f"⏹ 止める {ref[:10]}", style=discord.ButtonStyle.danger)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "psp2_stop", {"ref": ref}, defer=True)
    b.callback = cb
    return b


async def _psp2_wait(ia):
    """プロスピ（新エンジン）で、支払い済み・結果なしの注文の一覧＋再実行／停止ボタン。"""
    await _thinking(ia)
    from discord_free import bot as B
    from discord_free import psp2 as P2
    rows = await ia.client.psp2_wait_rows()
    if not rows:
        return await _send(ia, "🎌 作業待ちのプロスピ代行（新）はありません。", title="🎌 プロスピ（新）作業待ち")
    out, v = [], discord.ui.View(timeout=900)
    for r in rows[:15]:
        when = time.strftime("%m/%d %H:%M", time.localtime(r["at"])) if r["at"] else "--/--"
        who = f"<@{r['uid']}>" if r["uid"] else ("🏭石垢生産" if r.get("kind") == "stock" else "（不明）")
        state = f"実行中（{r['elapsed'] // 60}分）" if r["running"] else "作業待ち"
        out.append(f"`{when}` {P2.menu_label(r['menu'])}　{who}／{state}"
                   + (f"／{r['detail']}" if r["detail"] else "")
                   + f"（受付番号 `{r['ref']}`）")
        if len(v.children) < 24:   # 1注文=3ボタン（Discord の上限25以内に収める）
            v.add_item(B.psp2_cred_button(r["ref"]))
            v.add_item(psp2_run_button(r["ref"]))
            v.add_item(psp2_stop_button(r["ref"]))
    await _send(ia, "\n".join(out) + "\n-# 🔑 引き継ぎ情報・▶️ 再実行・⏹ 止める（試合の区切りで止まります）。",
                title="🎌 プロスピ（新）作業待ち", view=v)


def phanpara_run_button(ref: str) -> discord.ui.Button:
    """ファンパレ作業待ちの注文を、手動で再実行する（管理者だけ）。"""
    b = discord.ui.Button(label=f"▶️ 再実行 {ref[:12]}", style=discord.ButtonStyle.success)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "phanpara_run", {"ref": ref}, defer=True)
    b.callback = cb
    return b


def phanpara_stop_button(ref: str) -> discord.ui.Button:
    b = discord.ui.Button(label=f"⏹ 止める {ref[:12]}", style=discord.ButtonStyle.danger)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await _run_op(ia, "phanpara_stop", {"ref": ref}, defer=True)
    b.callback = cb
    return b


async def _phanpara_wait(ia):
    """ファンパレで、支払い済み・結果なしの注文の一覧＋再実行／停止ボタン。"""
    await _thinking(ia)
    from discord_free import bot as B
    from discord_free import phanpara as PP
    rows = await ia.client.phanpara_wait_rows()
    if not rows:
        return await _send(ia, "🌀 作業待ちのファンパレ代行はありません。", title="🌀 ファンパレ作業待ち")
    out, v = [], discord.ui.View(timeout=900)
    for r in rows[:15]:
        when = time.strftime("%m/%d %H:%M", time.localtime(r["at"])) if r["at"] else "--/--"
        who = f"<@{r['uid']}>" if r["uid"] else "（不明）"
        state = f"実行中（{r['elapsed'] // 60}分）" if r["running"] else "作業待ち"
        out.append(f"`{when}` {PP.menu_label(r['menu'])}　{who}／{state}"
                   + (f"／{r['detail']}" if r["detail"] else "")
                   + f"（受付番号 `{r['ref']}`）")
        if len(v.children) < 24:   # 1注文=3ボタン（Discord の上限25以内に収める）
            v.add_item(B.phanpara_cred_button(r["ref"]))
            v.add_item(phanpara_run_button(r["ref"]))
            v.add_item(phanpara_stop_button(r["ref"]))
    await _send(ia, "\n".join(out) + "\n-# 🔑 連携情報・▶️ 再実行・⏹ 止める（項目の区切りで止まります）。",
                title="🌀 ファンパレ作業待ち", view=v)


async def _psp_addstock(ia):
    await ia.response.send_modal(PspStockModal())


async def _psp_stock(ia):
    await _run_op(ia, "psp_stock", title="📦 プロスピ 初期アカウント在庫")


class PspStockModal(discord.ui.Modal, title="リセマラ垢を在庫に追加"):
    rank = discord.ui.TextInput(label="ランク・内容（例：Sランク○○所持）", max_length=40)
    price = discord.ui.TextInput(label="値段（円）", max_length=6)
    note = discord.ui.TextInput(label="メモ（任意・お客さんにも見えます）", required=False, max_length=120)
    trans_cd = discord.ui.TextInput(label="引き継ぎコード（英数字8文字）", min_length=8, max_length=8)
    password = discord.ui.TextInput(label="引き継ぎパスワード", max_length=64)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "psp_addstock", {"rank": str(self.rank.value), "price": str(self.price.value),
                                                    "note": str(self.note.value or ""), "trans_cd": str(self.trans_cd.value),
                                                    "password": str(self.password.value)})


async def _psp_bulk(ia):
    await ia.response.send_modal(PspBulkModal())


class PspBulkModal(discord.ui.Modal, title="新規垢を量産して在庫へ"):
    count = discord.ui.TextInput(label="作る数（1〜200）", max_length=3)
    price = discord.ui.TextInput(label="在庫の値段（円）", max_length=6)
    rank = discord.ui.TextInput(label="ランク・内容の表示（任意）", required=False, max_length=40,
                                default="新規（チュートリアル済）")
    gap = discord.ui.TextInput(label="作成間隔の最小秒（任意・空欄で4）", required=False, max_length=3)

    async def on_submit(self, interaction: discord.Interaction):
        await _run_op(interaction, "psp_bulk", {"count": str(self.count.value), "price": str(self.price.value),
                                                "rank": str(self.rank.value or ""), "gap": str(self.gap.value or "")})


async def _phanpara_stock(ia):
    await _run_op(ia, "phanpara_stock", title="📦 ファンパレ石垢在庫")


async def _phanpara_stock_resume(ia):
    await _run_op(ia, "phanpara_stock_resume", title="▶️ 石垢生産を再開", defer=True)


async def _phanpara_stock_check(ia):
    await _run_op(ia, "phanpara_stock_check", title="🔄 石垢の補充確認", defer=True)


ACTIONS.update({"report": _report, "aicost": _aicost, "kujihist": _kujihist, "safe_restart": _safe_restart,
                "cancel_restart": _cancel_restart, "force_restart": _force_restart, "psp_wait": _psp_wait,
                "psp2_wait": _psp2_wait, "phanpara_wait": _phanpara_wait,
                "psp_addstock": _psp_addstock, "psp_stock": _psp_stock, "psp_bulk": _psp_bulk,
                "phanpara_stock": _phanpara_stock,
                "phanpara_stock_resume": _phanpara_stock_resume,
                "phanpara_stock_check": _phanpara_stock_check})


# ================================================================ 🛟 緊急用（7枚目）：Mac が止まっても、同じボタンが VPS の緊急用ボットで動く
# ボタンの custom_id（emg:*）は VPS の緊急用ボット（main の emergency_bot.py）と同じ。Mac が動いているときはこちらが受ける。
EMERGENCY_TEXT = ("🟢 いまは **Mac のボット** が動いています。\n"
                  "Mac が止まると、VPS の**緊急用ボット**が自動で入り、このパネルの見出しが「🛟 緊急用ボット稼働中」に変わります。\n"
                  "そのあいだも下のボタンはそのまま使えます（お客さんへの案内・パネルのメンテ表示・復旧時の DM は自動）。"
                  "「🧰 操作メニュー」で、メンテ文に一言・待っている人に DM・メッセージ削除・書き込み停止・タイムアウト・BAN もできます。\n"
                  "🖥 Mac の状態（電源・充電・スリープ・CPU・メモリ・ディスク・熱）は10分ごとに自動で診断し、危ないときは知らせます。"
                  "電池切れ寸前・ディスク不足のときは、新しい注文を自動で止めて、直ったら再開します。")


class EmergencyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "📊 状態", "emg:status", "emg_status", discord.ButtonStyle.primary)
        _btn(self, "📢 お知らせ（@everyone）", "emg:notice", "emg_notice", discord.ButtonStyle.success)
        _btn(self, "🔴 対応不可にする", "emg:red", "emg_red", discord.ButtonStyle.danger)
        _btn(self, "🎫 チケット", "emg:tickets", "emg_tickets")
        _btn(self, "🖥 Mac の状態", "emg:health", "emg_health", discord.ButtonStyle.primary, row=1)
        _btn(self, "🧰 操作メニュー", "emg:menu", "emg_menu", discord.ButtonStyle.success, row=1)
        _btn(self, "🤝 取引（相手の入力）", "emg:deals", "emg_deals", discord.ButtonStyle.primary, row=2)


async def _emg_status(ia):
    await _thinking(ia)
    from discord_free import maclink
    await _send(ia, "🟢 **Mac のボットが動いています**（緊急用ボットは休み）。\n" + maclink.status_text(), title="📊 状態")


async def _emg_menu(ia):
    """緊急用ボット（VPS）が入っているときの操作メニュー。Mac が動いているいまは、ふつうの管理パネルで同じことができる。"""
    await _send(ia, "🟢 いまは **Mac のボット** が動いているので、ふつうの管理パネル・🖥 遠隔操作を使ってください。\n"
                    "Mac が止まって緊急用ボット（VPS）が入ると、このボタンで次の操作ができます：\n"
                    "状態・Mac の最後の状態・チケット・お知らせ（@everyone）・メンテ文に一言・待っている人に DM・対応不可にする・"
                    "このチャンネルのメッセージを消す・書き込みを止める/戻す・タイムアウト・BAN。",
                title="🧰 操作メニュー（緊急用）")


async def _emg_health(ia):
    await _run_op(ia, "mac_health", title="🖥 Mac の状態")


# ---- 🤝 取引（相手の入力）：VPS の取引ページ（deals）を、Mac から認証付きで取ってくる
def _vps_deals(action: str, **body) -> dict:
    """VPS の /api/mac/deals を叩く（X-Mac-Token）。止まる処理なので別スレッドで呼ぶ。"""
    import json
    import os
    import urllib.request
    base = (os.environ.get("MAC_WATCH_URL") or "").rstrip("/")
    if not base or not os.environ.get("MAC_LINK_TOKEN"):
        raise RuntimeError("VPS との連携が設定されていません（MAC_WATCH_URL / MAC_LINK_TOKEN）。")
    req = urllib.request.Request(base + "/api/mac/deals", data=json.dumps({"action": action, **body}).encode(),
                                 headers={"X-Mac-Token": os.environ["MAC_LINK_TOKEN"], "Content-Type": "application/json",
                                          "User-Agent": "tnshop-mac/1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def _deals_text(rows: list) -> str:
    if not rows:
        return "🤝 いま取引はありません。VPS の「🤝 取引」で作れます。"
    out = ["🤝 **取引（相手の入力）**（新しい順）"]
    for r in rows[:12]:
        when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
        line = f"・{r.get('state_ja') or r.get('state')}｜{int(r.get('price') or 0):,}円｜`{when}`"
        if r.get("note"):
            line += f"｜{str(r['note'])[:30]}"
        if r.get("pay_to"):
            line += f"\n　受け取り先：{str(r['pay_to'])[:80]}"
        out.append(line)
    out.append("-# コードを受け取るには、下から取引を選んでください（「払った」扱いになり、コードが出ます）。")
    return "\n".join(out)[:1900]


class DealsRevealView(discord.ui.View):
    """取引を選ぶ → 相手に払った扱いにして、コードを出す（自分にだけ）。"""

    def __init__(self, rows: list):
        super().__init__(timeout=900)
        opts = []
        for r in rows[:25]:
            if r.get("state") in ("ready", "done"):
                when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
                label = f"{int(r.get('price') or 0):,}円｜{r.get('state_ja') or ''}｜{when}"
                opts.append(discord.SelectOption(label=label[:100], value=str(r["id"]),
                                                 description=(str(r.get("note") or "")[:100] or None)))
        if not opts:
            return
        sel = discord.ui.Select(placeholder="コードを受け取る取引を選ぶ", options=opts)
        by_id = {str(r["id"]): r for r in rows}

        async def pick(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            r = by_id.get(sel.values[0]) or {}
            if r.get("state") == "done":   # 受け取り済み：もう一度見るだけ（確認は要らない）
                await _thinking(ia)
                return await _deal_reveal(ia, sel.values[0])
            await ia.response.send_message(   # 押し間違い防止：払ったかを確かめてから
                f"⚠️ 相手に **{int(r.get('price') or 0):,}円** を払いましたか？\n"
                "払っていないのに進むと、払った扱いになってコードが出ます。",
                view=DealConfirmView(sel.values[0]), ephemeral=True)
        sel.callback = pick
        self.add_item(sel)


class DealConfirmView(discord.ui.View):
    def __init__(self, did: str):
        super().__init__(timeout=300)
        self.did = did

    @discord.ui.button(label="✅ 払った（コードを受け取る）", style=discord.ButtonStyle.success)
    async def yes(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 受け取っています…", view=None)
        await _deal_reveal(ia, self.did)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました（払った扱いにしていません）。", view=None)


async def _deal_reveal(ia, did: str) -> None:
    try:
        r = await asyncio.to_thread(_vps_deals, "reveal", id=did)
    except Exception as exc:  # noqa: BLE001
        return await _send(ia, f"⚠️ VPS に届きませんでした（{type(exc).__name__}）。少し待ってお試しください。")
    if not r.get("ok"):
        return await _send(ia, f"⚠️ {r.get('error') or '受け取れませんでした。'}")
    d = r.get("deal") or {}
    await _send(ia, f"✅ **コードを受け取りました**（{int(d.get('price') or 0):,}円の取引）\n"
                    f"```\n{d.get('code') or ''}\n```\n-# 相手に払った扱いにしました。控えてください。",
                title="🤝 取引のコード")


async def _emg_deals(ia):
    await _thinking(ia)
    try:
        r = await asyncio.to_thread(_vps_deals, "list")
    except Exception as exc:  # noqa: BLE001
        return await _send(ia, f"⚠️ VPS に届きませんでした（{type(exc).__name__}）。VPS の「🤝 取引」から見てください。")
    rows = r.get("deals") or []
    await _send(ia, _deals_text(rows), title="🤝 取引", view=DealsRevealView(rows) if rows else None)


class PspAdminView(discord.ui.View):
    """🎌 プロスピ（管理）：作業待ち・在庫（もとは 🧾 注文・売上 の中。ボタンの custom_id はそのまま）。"""

    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🎌 作業待ち", "free:adm:psp", "psp_wait", discord.ButtonStyle.primary)
        _btn(self, "🎌 新エンジン作業待ち", "free:adm:psp2", "psp2_wait", discord.ButtonStyle.primary)
        _btn(self, "📦 在庫", "free:adm:psp:stock", "psp_stock", discord.ButtonStyle.primary)
        _btn(self, "🎁 リセマラ垢を追加", "free:adm:psp:add", "psp_addstock", discord.ButtonStyle.success)
        _btn(self, "🏭 量産して在庫へ", "free:adm:psp:bulk", "psp_bulk", discord.ButtonStyle.success)


TITLES["admin_psp"] = "🎌 プロスピ"
VIEWS["admin_psp"] = PspAdminView

class PhanparaAdminView(discord.ui.View):
    """🌀 ファンパレ（管理）：作業待ち・石垢在庫・生産再開・補充確認。"""

    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🌀 ファンパレ作業待ち", "free:adm:phanpara", "phanpara_wait", discord.ButtonStyle.primary)
        _btn(self, "📦 石垢在庫", "free:adm:phanpara:stock", "phanpara_stock", discord.ButtonStyle.primary)
        _btn(self, "▶️ 石垢生産を再開", "free:adm:phanpara:resume", "phanpara_stock_resume", discord.ButtonStyle.success)
        _btn(self, "🔄 今すぐ補充確認", "free:adm:phanpara:check", "phanpara_stock_check")


TITLES["admin_phanpara"] = "🌀 ファンパレ"
VIEWS["admin_phanpara"] = PhanparaAdminView



# ================================================================ 🥤 自販機（ソースコードなどを並べて売る。くわしくは vend.py）
class VendAdminView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "➕ 商品を追加", "free:adm:vend:add", "vend_add", discord.ButtonStyle.success)
        _btn(self, "📋 中身", "free:adm:vend:list", "vend_list", discord.ButtonStyle.primary)
        _btn(self, "✏️ 値段を変える", "free:adm:vend:price", "vend_price")
        _btn(self, "🗑 外す", "free:adm:vend:del", "vend_del", discord.ButtonStyle.danger)


async def _vend_add(ia):
    from discord_free import vend
    await ia.response.send_modal(vend.AddModal())


async def _vend_list(ia):
    from discord_free import vend
    await _send(ia, vend.admin_text(ia.client.vend.all()), title="🥤 自販機の中身")


async def _vend_price(ia):
    from discord_free import vend
    items = ia.client.vend.active()
    if not items:
        return await _send(ia, "🈳 並んでいる商品がありません。")

    async def pick(i2, iid):
        await i2.response.send_modal(vend.PriceModal(iid))
    await _send(ia, "値段を変える商品を選んでください。", view=vend.pick_view(items, "値段を変える商品", pick))


async def _vend_del(ia):
    from discord_free import vend
    items = ia.client.vend.active()
    if not items:
        return await _send(ia, "🈳 並んでいる商品がありません。")

    async def pick(i2, iid):
        await i2.client.vend_remove(i2, iid)
    await _send(ia, "自販機から外す商品を選んでください（買った人は、外したあとも受け取れます）。",
                view=vend.pick_view(items, "外す商品", pick))


TITLES["admin_vend"] = "🥤 自販機"
VIEWS["admin_vend"] = VendAdminView
ACTIONS.update({"vend_add": _vend_add, "vend_list": _vend_list, "vend_price": _vend_price, "vend_del": _vend_del})
TITLES["admin_emergency"] = "🛟 緊急用"
VIEWS["admin_emergency"] = EmergencyView
ACTIONS.update({"emg_status": _emg_status, "emg_notice": _news_add, "emg_red": _status("closed"), "emg_tickets": _tickets,
                "emg_health": _emg_health, "emg_menu": _emg_menu, "emg_deals": _emg_deals})


# ================================================================ 🖥 遠隔操作（8枚目）：Mac をボタンと自由なコマンドで操作する（console.py の決まりで守る）
from discord_free import console  # noqa: E402


def console_panel_text(bot) -> str:
    pin = ("✅ 暗証番号＋📱 iPhone の6桁（二段構え）" if console.totp_on(bot.settings)
           else "✅ 暗証番号だけ（「🔑」から iPhone の6桁を足せます）" if console.pin_set(bot.settings)
           else "⚠️ まだ（先に「🔑 暗証番号」）")
    live = bot.console_live()
    typing = "このチャンネルにそのまま打つ" if bot.content_intent else "画面の「⌨️ 入力」から入れる"
    from discord_free import shell as _sh
    return ("## 🖥 Mac の遠隔操作\n"
            + ("🟢 **コンソールが開いています**（下の画面のボタンで操作）\n" if live else "⚪ コンソールは閉じています\n")
            + "**使い方**\n"
            "1️⃣「▶️ 開く」→ 暗証番号（一度通したら30分は入れずに開き直せる・「🔒 ロック」で今すぐ要るように）\n"
            f"2️⃣ {typing}（何行でも貼れる＝まとめて1つの台本として実行。python や質問してくるプログラムにも答えられる）\n"
            "3️⃣ 画面には**直前のコマンドの結果だけ**（✅ 完了・❌ 終了コード・⚙️ 実行中）。"
            "前の出力は「🖥 画面全体」、全部は「📄 全部」（ファイル）、長い結果は「⬆️ もっと前」\n"
            "4️⃣ 「🔁 さっきの」で前に打ったコマンドを選んでもう一度。⛔ 止める（Ctrl+C）・↩️ Enter・⏹ 閉じる\n"
            "よく使う操作（ログ・ディスク・再起動など）は「🧰 操作メニュー」から選ぶだけ。\n"
            f"-# 守り：{pin}・{_sh.IDLE_CLOSE // 60}分さわらないと閉じる（動いている途中は閉じない）・ボットの安全再起動は、"
            "動いているコマンドが終わるまで待つ・sudo も使える（パスワードの1行はすぐ消して記録しない）・操作は全部記録"
            "・打ったメッセージは自動で消える・iPhone の自動変換（“ ” や — など）は自動で戻します")


class ConsoleView(discord.ui.View):
    """パネル：開く（開いているときは閉じる）・操作メニュー・暗証番号の3つだけ（iPhone で押しやすいように）。"""

    def __init__(self, live: bool = False):
        super().__init__(timeout=None)
        if live:
            _btn(self, "⏹ 閉じる", "free:adm:con:close", "con_close", discord.ButtonStyle.danger, row=0)
        else:
            _btn(self, "▶️ 開く", "free:adm:con:open", "con_open", discord.ButtonStyle.success, row=0)
        _btn(self, "🧰 操作メニュー", "free:adm:con:menu", "con_menu", discord.ButtonStyle.primary, row=0)
        _btn(self, "🔑 暗証番号", "free:adm:con:pin", "con_pin", row=0)
        _btn(self, "🧹 チャンネルを綺麗に", "free:adm:con:clean", "con_clean", row=1)
        _btn(self, "🔒 ロック", "free:adm:con:lock", "con_lock", row=1)


class ScreenView(discord.ui.View):
    """コンソールの画面のすぐ下に出すボタン（出力を見ながら押せる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "⛔ 止める", "free:adm:con:ctrlc", "con_ctrlc", discord.ButtonStyle.danger, row=0)
        _btn(self, "↩️ Enter", "free:adm:con:enter", "con_enter", row=0)
        _btn(self, "⌨️ 入力", "free:adm:con:input", "con_input", discord.ButtonStyle.primary, row=0)
        _btn(self, "🔁 さっきの", "free:adm:con:hist", "con_hist", discord.ButtonStyle.primary, row=0)
        _btn(self, "🔐 パスワード", "free:adm:con:pw", "con_pw", row=0)
        _btn(self, "⬆️ もっと前", "free:adm:con:more", "con_more", row=1)
        _btn(self, "🖥 画面全体", "free:adm:con:screen", "con_screen", row=1)
        _btn(self, "📄 全部", "free:adm:con:full", "con_full", row=1)
        _btn(self, "⏹ 閉じる", "free:adm:con:close2", "con_close", discord.ButtonStyle.danger, row=1)


class OpsMenu(discord.ui.View):
    """よく使う操作：選ぶだけ。見るだけのものはすぐ動き、再起動は暗証番号と確認が要る。"""

    def __init__(self):
        super().__init__(timeout=600)
        opts = [discord.SelectOption(label=label[:100], value=key,
                                     description="暗証番号と確認が要ります" if guarded else "すぐ動きます（見るだけ・軽い操作）")
                for key, (label, _cmd, guarded) in console.FIXED.items()]
        sel = discord.ui.Select(placeholder="操作を選ぶ", options=opts)

        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await _fixed(sel.values[0])(ia)
        sel.callback = cb
        self.add_item(sel)


async def _con_record(ia, what: str) -> None:
    """遠隔操作の記録と知らせ。what には決まった操作の名前だけを渡す（コマンドの本文を渡さない）。"""
    console.audit(ia.user.id, what)
    await ia.client.notify(f"🖥 **遠隔操作**（<@{ia.user.id}>）：`{what[:300]}`")


async def _con_run(ia, label: str, cmd: str) -> None:
    """実行して結果を見せる（interaction は defer 済みであること）。"""
    await _con_record(ia, label if label != cmd else f"⌨️ 自由なコマンド（{len(cmd)}文字・本文は記録しない）")
    code, out = await console.run_shell(cmd)
    head = "✅" if code == 0 else "⚠️" if code is not None else "⏱"
    await _send(ia, f"{head} **{label[:80]}**（終了コード {code if code is not None else '打ち切り'}）\n```\n{console.clip(out)}\n```")


def _fixed(key: str):
    label, cmd, guarded = console.FIXED[key]

    async def run(ia):
        if guarded:
            return await ia.response.send_modal(PinModal(key, ia.client.settings))
        await _run_op(ia, f"con_{key}", defer=True)
    return run


class AuthModal(discord.ui.Modal):
    """1段目：暗証番号・2段目：iPhone の認証コード（登録しているときだけ欄が出る）。"""

    def __init__(self, title: str, settings):
        super().__init__(title=title)
        self.pin = discord.ui.TextInput(label="① 遠隔操作の暗証番号", min_length=console.PIN_MIN, max_length=console.PIN_MAX)
        self.add_item(self.pin)
        self.code = None
        if console.totp_on(settings):
            self.code = discord.ui.TextInput(label="② iPhone の認証コード（6桁）", min_length=6, max_length=7)
            self.add_item(self.code)

    def auth(self, interaction) -> tuple[bool, str]:
        return console.check_auth(interaction.client.settings, str(self.pin.value), str(self.code.value) if self.code else "")


class PinModal(AuthModal):
    def __init__(self, key: str, settings=None):
        super().__init__("確認", settings or {})
        self.key = key

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = self.auth(interaction)
        if not ok:
            await _con_fail(interaction, why)
            return
        from discord_free import opsreg
        label, cmd, _g = console.FIXED[self.key]
        await _send(interaction, f"⚠️ **{label}** を実行します。よろしいですか？",
                    view=ConfirmRun(label, cmd, self.key, opsreg.grant(interaction.user.id, f"con_{self.key}")))


class CmdModal(discord.ui.Modal, title="コマンドを実行"):
    cmd = discord.ui.TextInput(label="コマンド（Mac のふつうのユーザーで動く・60秒まで）", style=discord.TextStyle.paragraph,
                               max_length=1000)
    pin = discord.ui.TextInput(label="遠隔操作の暗証番号", min_length=console.PIN_MIN, max_length=console.PIN_MAX)
    code = discord.ui.TextInput(label="認証コード（iPhone の6桁。登録していれば）", required=False, max_length=8)

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = console.check_auth(interaction.client.settings, str(self.pin.value), str(self.code.value))   # 2段目も必ず見る
        if not ok:
            await _con_fail(interaction, why)
            return
        from discord_free import opsreg
        c = str(self.cmd.value).strip()
        await _send(interaction, f"⚠️ 次のコマンドを実行します。よろしいですか？\n```\n{c[:1500]}\n```",
                    view=ConfirmRun(c, c, "", opsreg.grant(interaction.user.id, "con_cmd")))


async def _con_fail(ia, why: str) -> None:
    await _send(ia, f"⛔ {why}")
    if console.locked_minutes(ia.client.settings):
        await ia.client.alert("console_lock", f"🚨 **遠隔操作の暗証番号が続けてまちがえられたので、1時間ロックしました**（<@{ia.user.id}>）。"
                                              "心当たりがなければ、Discord のパスワードを変えてください。", every=0)


class ConfirmRun(discord.ui.View):
    """「本当に実行しますか？」。押せるのは、確認を出した本人だけ（5分で無効）。"""

    def __init__(self, label: str, cmd: str, key: str, ticket: str = ""):
        super().__init__(timeout=300)
        self.label, self.cmd, self.key, self.ticket = label, cmd, key, ticket

    @discord.ui.button(label="実行する", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await interaction.response.edit_message(content=f"▶️ 実行します：{self.label[:200]}", view=None)
        from discord_free import opsreg   # 実行は操作の台帳を通す（入力フォームで出した通行券を使う）
        name, args = (f"con_{self.key}", {}) if self.key else ("con_cmd", {"cmd": self.cmd})
        r = await opsreg.call(interaction.client, name, args, who=interaction.user.id, ticket=self.ticket)
        await interaction.followup.send((r["text"] if r["ok"] else "⚠️ " + r["text"])[:1990], ephemeral=True)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, _b):
        self.stop()
        await interaction.response.edit_message(content="やめました。", view=None)


class SetPinModal(discord.ui.Modal, title="遠隔操作の暗証番号"):
    def __init__(self, has_old: bool, totp_settings=None):
        super().__init__()
        self.old = self.code = None
        if has_old:
            self.old = discord.ui.TextInput(label="いまの暗証番号", min_length=console.PIN_MIN, max_length=console.PIN_MAX)
            self.add_item(self.old)
            if totp_settings is not None and console.totp_on(totp_settings):
                self.code = discord.ui.TextInput(label="iPhone の認証コード（6桁）", min_length=6, max_length=7)
                self.add_item(self.code)
        self.new = discord.ui.TextInput(label=f"新しい暗証番号（{console.PIN_MIN}〜{console.PIN_MAX}文字）",
                                        min_length=console.PIN_MIN, max_length=console.PIN_MAX)
        self.again = discord.ui.TextInput(label="もう一度", min_length=console.PIN_MIN, max_length=console.PIN_MAX)
        self.add_item(self.new)
        self.add_item(self.again)

    async def on_submit(self, interaction: discord.Interaction):
        st = interaction.client.settings
        if self.old is not None:
            ok, why = console.check_auth(st, str(self.old.value), str(self.code.value) if self.code else "")
            if not ok:
                return await _con_fail(interaction, why)
        if str(self.new.value) != str(self.again.value):
            return await _send(interaction, "⚠️ 2回の入力が同じではありません。もう一度どうぞ。")
        err = console.set_pin(st, str(self.new.value))
        if err:
            return await _send(interaction, f"⚠️ {err}")
        console.audit(interaction.user.id, "暗証番号を決めた／変えた")
        await _send(interaction, "🔑 暗証番号を決めました（Mac にはハッシュだけを保存しています）。メモなど安全な場所に控えてください。")
        await interaction.client.refresh_panels({"console"})


async def _con_cmd(ia):
    if not console.pin_set(ia.client.settings):
        return await _send(ia, "⚠️ 先に「🔑 暗証番号を決める」を押してください。")
    await ia.response.send_modal(CmdModal())


class SecurityMenu(discord.ui.View):
    """🔑：暗証番号（1段目）と iPhone の認証コード（2段目）の設定。"""

    def __init__(self, settings):
        super().__init__(timeout=600)
        self.settings = settings
        b1 = discord.ui.Button(label="🔑 暗証番号を決める・変える", style=discord.ButtonStyle.primary)
        b1.callback = self._pin
        self.add_item(b1)
        if console.totp_on(settings):
            b2 = discord.ui.Button(label="📱 2段階目を解除する", style=discord.ButtonStyle.danger)
            b2.callback = self._off
        else:
            b2 = discord.ui.Button(label="📱 2段階目（iPhone の認証コード）を設定", style=discord.ButtonStyle.success)
            b2.callback = self._on
        self.add_item(b2)

    async def _pin(self, ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await ia.response.send_modal(SetPinModal(console.pin_set(self.settings), self.settings))

    async def _on(self, ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        if not console.pin_set(self.settings):
            return await _send(ia, "⚠️ 先に暗証番号（1段目）を決めてください。")
        await ia.response.send_modal(TotpStartModal(self.settings))

    async def _off(self, ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await ia.response.send_modal(TotpOffModal(self.settings))


class TotpStartModal(AuthModal):
    def __init__(self, settings):
        super().__init__("2段階目を設定（まず暗証番号）", settings)

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = self.auth(interaction)
        if not ok:
            return await _con_fail(interaction, why)
        secret = console.totp_begin(interaction.client.settings)
        png = console.totp_qr_png(secret)
        key = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        v = discord.ui.View(timeout=900)
        b = discord.ui.Button(label="✅ 登録した（コードを入れて確認）", style=discord.ButtonStyle.success)

        async def done(ia):
            await ia.response.send_modal(TotpConfirmModal())
        b.callback = done
        v.add_item(b)
        text = ("📱 **iPhone に登録してください**（15分以内）\n"
                "・iPhone の「パスワード」アプリ → ＋ →「設定キーを入力」、または Google Authenticator などで、"
                + ("下の QR コードを読み取る（長押しで「QR コードを読み取る」も可）か、" if png else "")
                + f"この設定キーを入れます：\n`{key}`\n"
                "・登録できたら、表示された6桁を「✅ 登録した」から入れてください。それで2段階目がオンになります。\n"
                "-# この画面はあなたにしか見えません。設定キーは人に見せないでください。")
        kw = {"file": discord.File(io.BytesIO(png), "totp.png")} if png else {}
        await _send(interaction, text, view=v, **kw)


class TotpConfirmModal(discord.ui.Modal, title="iPhone の認証コード"):
    code = discord.ui.TextInput(label="いま表示されている6桁", min_length=6, max_length=7)

    async def on_submit(self, interaction: discord.Interaction):
        if not console.totp_activate(interaction.client.settings, str(self.code.value)):
            return await _send(interaction, "⚠️ コードが合いません（時間切れの可能性も）。もう一度「🔑」→「📱 設定」からやり直してください。")
        console.audit(interaction.user.id, "2段階目（iPhone の認証コード）をオンにした")
        await interaction.client.notify(f"🔐 **遠隔操作の2段階目（iPhone の認証コード）がオンになりました**（<@{interaction.user.id}>）")
        await _send(interaction, "✅ 2段階目をオンにしました。これからは、コンソールを開く・再起動・暗証番号の変更のたびに、"
                                 "暗証番号と iPhone の6桁の両方が要ります。")
        await interaction.client.refresh_panels({"console"})


class TotpOffModal(AuthModal):
    def __init__(self, settings):
        super().__init__("2段階目を解除（暗証番号と6桁）", settings)

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = self.auth(interaction)
        if not ok:
            return await _con_fail(interaction, why)
        console.totp_off(interaction.client.settings)
        console.audit(interaction.user.id, "2段階目を解除した")
        await interaction.client.notify(f"⚠️ **遠隔操作の2段階目が解除されました**（<@{interaction.user.id}>）")
        await _send(interaction, "2段階目を解除しました（暗証番号だけになります）。")
        await interaction.client.refresh_panels({"console"})


async def _con_pin(ia):
    await _send(ia, "🔑 **暗証番号と2段階認証**\n① 暗証番号（あなたが覚える）＋② iPhone の6桁（30秒ごとに変わる）の二段構えにできます。",
                view=SecurityMenu(ia.client.settings))


class OpenModal(AuthModal):
    def __init__(self, settings):
        super().__init__("コンソールを開く", settings)

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = self.auth(interaction)
        if not ok:
            return await _con_fail(interaction, why)
        console.unlock(interaction.client.settings, interaction.user.id)   # 30分は暗証番号なしで開き直せる
        await interaction.client.console_open(interaction)


class UnlockModal(AuthModal):
    """管理AI の Mac の作業の前に：暗証番号（＋6桁）を通す。通したら30分は、承認ボタンだけで動く。"""

    def __init__(self, settings):
        super().__init__("🔓 暗証番号（30分有効）", settings)

    async def on_submit(self, interaction: discord.Interaction):
        ok, why = self.auth(interaction)
        if not ok:
            return await _con_fail(interaction, why)
        console.unlock(interaction.client.settings, interaction.user.id)
        console.audit(interaction.user.id, "管理AI の Mac の作業のために暗証番号を通した（30分）")
        await _send(interaction, f"🔓 通しました。{console.UNLOCK_FOR // 60}分のあいだは、承認ボタンだけで動きます。もう一度「✅ 実行」を押してください。")


def unlock_view() -> discord.ui.View:
    """「🔓 暗証番号を通す」ボタン（押した本人がオーナーのときだけフォームを出す）。"""
    v = discord.ui.View(timeout=600)
    b = discord.ui.Button(label="🔓 暗証番号を通す", style=discord.ButtonStyle.primary)

    async def cb(ia: discord.Interaction):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        if not console.pin_set(ia.client.settings):
            return await _send(ia, "⚠️ 先に遠隔操作のパネルで「🔑 暗証番号」を決めてください。")
        await ia.response.send_modal(UnlockModal(ia.client.settings))
    b.callback = cb
    v.add_item(b)
    return v


class InputModal(discord.ui.Modal, title="コンソールに入力"):
    text = discord.ui.TextInput(label="入力（何行でも＝まとめて実行。^C・^D も使える）", style=discord.TextStyle.paragraph, max_length=4000)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.console_input(interaction, str(self.text.value))


async def _con_open(ia):
    if not console.pin_set(ia.client.settings):
        return await _send(ia, "⚠️ 先に「🔑 暗証番号を決める」を押してください。")
    if ia.client.console_live():
        return await _send(ia, "🟢 もう開いています。このチャンネルに打つか「⌨️ 入力」からどうぞ。")
    if console.unlocked(ia.client.settings, ia.user.id) and not console.locked_minutes(ia.client.settings):
        console.audit(ia.user.id, "コンソールを開き直す（30分以内・暗証番号なし）")
        return await ia.client.console_open(ia)
    await ia.response.send_modal(OpenModal(ia.client.settings))


async def _con_input(ia):
    if not ia.client.console_live():
        return await _send(ia, "⚪ コンソールは閉じています。「▶️ コンソールを開く」からどうぞ。")
    await ia.response.send_modal(InputModal())


async def _con_ctrlc(ia):
    await ia.client.console_input(ia, "^C")


async def _con_enter(ia):
    await ia.client.console_input(ia, "")


class PasswordModal(discord.ui.Modal, title="Mac のパスワード（sudo 用）"):
    pw = discord.ui.TextInput(label="パスワード（チャンネルには出ません・保存しません）", max_length=200)

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        if not bot.console_live() or interaction.user.id != bot.console.owner:
            return await _send(interaction, "⚪ コンソールが開いていないか、開いた本人ではありません。")
        bot.console.write(str(self.pw.value) + "\n")       # 中身は記録しない
        console.audit(interaction.user.id, "パスワードを入力（中身は記録しない）")
        await interaction.response.defer()


async def _con_pw(ia):
    if not ia.client.console_live():
        return await _send(ia, "⚪ コンソールは閉じています。")
    await ia.response.send_modal(PasswordModal())


async def _con_clean(ia):
    """遠隔操作のチャンネルの古いメッセージ（画面・打った入力・結果）を消す。パネルと、開いているコンソールの画面は残す。"""
    await _thinking(ia)
    bot, ch = ia.client, ia.channel
    keep = {m["message"] for k, m in bot.panels._data.items() if k.split("#", 1)[0] == str(ch.id)}
    if bot.console_live() and bot.screen.message is not None:
        keep.add(bot.screen.message.id)
    try:
        gone = await ch.purge(limit=500, check=lambda m: m.id not in keep and not m.pinned, bulk=True,
                              reason="TN SHOP: 遠隔操作のチャンネルを片付け")
    except discord.Forbidden:
        return await _send(ia, "⚠️ メッセージを消す権限がありません（このチャンネルで `/setup`（Mac の遠隔操作）をもう一度打つと直ります）。")
    console.audit(ia.user.id, f"チャンネルを片付け（{len(gone)}件）")
    await _send(ia, f"🧹 {len(gone)}件のメッセージを消しました（パネルと、開いているコンソールの画面は残しています）。")


async def _con_menu(ia):
    await _send(ia, "🧰 **操作メニュー**（選ぶだけ）", view=OpsMenu())


async def _con_full(ia):
    await _thinking(ia)
    sess = ia.client.console
    text = (await asyncio.to_thread(sess.full_text) if sess is not None and hasattr(sess, "full_text")
            else ia.client.screen.transcript) or "（まだ出力はありません）"
    await _send(ia, "📄 このコンソールの全部の出力です（最後の約40万文字まで）。",
                file=discord.File(io.BytesIO(text.encode()), "console.txt"))


async def _con_close(ia):
    await _thinking(ia)
    await ia.client.console_close("管理者が閉じました")
    await _send(ia, "⏹ コンソールを閉じました。")


ACTIONS.update({f"con_{k}": _fixed(k) for k in console.FIXED})
def _con_owner(ia) -> bool:
    bot = ia.client
    return bool(bot.console_live() and ia.user.id == bot.console.owner)


async def _con_hist(ia):
    """🔁 さっきの：前に打ったコマンド（直近10件・メモリだけ）を選んで、もう一度送る。"""
    if not _con_owner(ia):
        return await _send(ia, "⚪ コンソールが開いていないか、開いた本人ではありません。")
    hist = list(reversed(ia.client.console.history))
    if not hist:
        return await _send(ia, "まだ打ったコマンドがありません。")
    sel = discord.ui.Select(placeholder="もう一度送るコマンドを選ぶ", options=[
        discord.SelectOption(label=(h["label"] or "（空）")[:100], value=str(i)) for i, h in enumerate(hist[:25])])

    async def cb(i2: discord.Interaction):
        if not _guard(i2) or not _con_owner(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        h = hist[int(sel.values[0])]
        i2.client.console_send(i2.user.id, h["payload"])
        await i2.response.edit_message(content=f"🔁 送りました：`{h['label'][:150].replace('`', 'ˋ')}`", view=None)
    sel.callback = cb
    v = discord.ui.View(timeout=300)
    v.add_item(sel)
    await _send(ia, "🔁 **さっきのコマンド**（新しい順）", view=v)


class _Pager(discord.ui.View):
    """⬆️ もっと前：直前の結果を、後ろから1画面ずつ前へ（本人にだけ見える）。"""

    def __init__(self, cmd: str, parts: list[str]):
        super().__init__(timeout=600)
        self.cmd, self.parts, self.i = cmd, parts, min(1, len(parts) - 1)

    def text(self) -> str:
        from discord_free import shell as _sh
        return (f"⬆️ **直前の結果**（{self.i + 1}/{len(self.parts)}・1が最後）`$ {self.cmd}`\n"
                + _sh._fence(self.parts[self.i]))

    async def _move(self, ia, d: int):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.i = max(0, min(len(self.parts) - 1, self.i + d))
        await ia.response.edit_message(content=self.text(), view=self)

    @discord.ui.button(label="⬆️ もっと前", style=discord.ButtonStyle.primary)
    async def older(self, ia, _b):
        await self._move(ia, 1)

    @discord.ui.button(label="⬇️ 後ろへ", style=discord.ButtonStyle.secondary)
    async def newer(self, ia, _b):
        await self._move(ia, -1)


async def _con_more(ia):
    from discord_free import shell as _sh
    if not ia.client.console_live():
        return await _send(ia, "⚪ コンソールは閉じています。")
    res = ia.client.console.last_result()
    if res is None or not (res.get("out") or "").strip():
        return await _send(ia, "直前の結果はまだありません（出力なし）。")
    parts = _sh.pages(res["out"])
    if len(parts) == 1:
        return await _send(ia, "直前の結果は、画面に出ているぶんで全部です。")
    pager = _Pager(str(res.get("cmd") or "").replace("`", "ˋ")[:150], parts)
    await _send(ia, pager.text(), view=pager)


async def _con_screen(ia):
    """🖥 画面全体：前の出力も含めた最後の行（直前の結果だけの画面とは別）。"""
    from discord_free import shell as _sh
    if not ia.client.console_live():
        return await _send(ia, "⚪ コンソールは閉じています。")
    sess = ia.client.console
    if hasattr(sess, "screen_text"):   # tmux 版：tmux の画面から（再起動の前の分も）
        text = await asyncio.to_thread(sess.screen_text)
    else:
        sess.take_into(ia.client.screen)
        text = ia.client.screen.view()
    await _send(ia, _sh.Screen.render(text[-1800:] or "（まだ出力はありません）"))


async def _con_lock(ia):
    console.lock(ia.client.settings)
    console.audit(ia.user.id, "コンソールをロック（次は暗証番号が要る）")
    await _send(ia, "🔒 ロックしました。次にコンソールを開くときは、暗証番号が要ります。")


ACTIONS.update({"con_cmd": _con_cmd, "con_pin": _con_pin, "con_open": _con_open, "con_input": _con_input,
                "con_ctrlc": _con_ctrlc, "con_close": _con_close, "con_enter": _con_enter, "con_menu": _con_menu,
                "con_full": _con_full, "con_pw": _con_pw, "con_clean": _con_clean, "con_hist": _con_hist,
                "con_more": _con_more, "con_screen": _con_screen, "con_lock": _con_lock})


# ================================================================ 💸 PayPay の操作（iPhone でログインせずに済むように。ppops.py）
from discord_free import ppops  # noqa: E402


async def _pp_tell(ia, text: str) -> None:
    """お金が動いた・動かそうとしたことを、監査ログ・通知チャンネル・管理者の DM に残す。"""
    console.audit(ia.user.id, "PayPay：" + text[:200])   # text は操作の種類・金額だけ（相手・URL・PayPay の文は入れない）
    await ia.client.notify(f"💸 **PayPay の操作**（<@{ia.user.id}>）：{text[:300]}")
    for o in ia.client.cfg.owners:
        await ia.client.dm(int(o), f"💸 **PayPay の操作**：{text[:300]}")


def _ops_ready(settings) -> str:
    if not console.pin_set(settings) or not console.totp_on(settings):
        return ("お金が動く操作には、二段構え（暗証番号＋iPhone の6桁）が要ります。"
                "遠隔操作パネルの「🔑 暗証番号」で、暗証番号と「📱 2段階目」を設定してください。")
    return ""


class PPOpsView(discord.ui.View):
    def __init__(self, settings):
        super().__init__(timeout=900)
        self.settings = settings
        lim = ppops.limits(settings)
        sc = ppops.scan(settings)
        scan_lbl = "💠 支払いリンク・請求リンクで払う" + ("（🧪確認だけ）" if sc["on"] and sc["dry"] else "" if sc["on"] else "（⛔オフ）")
        for label, fn, style, row in (("💸 送金リンクを作る（返金など）", self._link, discord.ButtonStyle.primary, 0),
                                      ("👤 PayPay ID に送金", self._send, discord.ButtonStyle.primary, 0),
                                      ("🏦 出金（PayPay銀行）", self._payout, discord.ButtonStyle.primary, 1),
                                      ("↩️ 送金リンクの取消・保留解除", self._cancel, discord.ButtonStyle.secondary, 1),
                                      ("🔎 送金リンクの状態", self._link_status, discord.ButtonStyle.secondary, 1),
                                      ("📥 もらったリンクを受け取る", self._accept, discord.ButtonStyle.success, 2),
                                      ("🧾 明細", self._history, discord.ButtonStyle.secondary, 2),
                                      ("📢 お知らせ", self._notices, discord.ButtonStyle.secondary, 2),
                                      (f"⚙️ 上限（1回{lim['once']:,}円・1日{lim['day']:,}円）", self._limits, discord.ButtonStyle.secondary, 3),
                                      ("🔀 支払いリンクの設定", self._scan_cfg, discord.ButtonStyle.secondary, 3),
                                      (scan_lbl, self._scan, discord.ButtonStyle.danger, 4),
                                      ("🔗 外部サービスと連携", self._opa, discord.ButtonStyle.danger, 4),
                                      ("🔗 連携中", self._opa_list, discord.ButtonStyle.secondary, 4),
                                      ("🔗 連携ログイン", self._opa_web, discord.ButtonStyle.secondary, 4),
                                      ("🧪 連携診断", self._opa_diag, discord.ButtonStyle.secondary, 4)):
            b = discord.ui.Button(label=label, style=style, row=row)
            b.callback = self._wrap(fn)
            self.add_item(b)

    def _wrap(self, fn):
        async def cb(ia):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await fn(ia)
        return cb

    async def _money(self, ia, modal):
        why = _ops_ready(self.settings)
        if why:
            return await _send(ia, "⚠️ " + why)
        await ia.response.send_modal(modal)

    async def _link(self, ia):
        await self._money(ia, MoneyModal("link", self.settings))

    async def _send(self, ia):
        await self._money(ia, MoneyModal("send", self.settings))

    async def _payout(self, ia):
        await self._money(ia, MoneyModal("payout", self.settings))

    async def _cancel(self, ia):
        await ia.response.send_modal(LinkModal("cancel"))

    async def _link_status(self, ia):
        await ia.response.send_modal(LinkStatusModal())

    async def _accept(self, ia):
        await ia.response.send_modal(LinkModal("accept"))

    async def _history(self, ia):
        await _thinking(ia)
        try:
            with paypay_gateway.use_account(_acct_of(ia)):   # 2026-12-10 選んでいる口座の明細（前はいつもお店の明細だった）
                rows = await ppops.history(3)
        except ppops.OpError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        v = discord.ui.View(timeout=900)
        b = discord.ui.Button(label="🔎 取引番号で詳しく見る", style=discord.ButtonStyle.primary)

        async def detail(i2):
            await i2.response.send_modal(DetailModal(rows))
        b.callback = detail
        v.add_item(b)
        await _send(ia, ppops.history_text(rows, 15) + f"\n\n（最近の{len(rows)}件。全部は添付の CSV）", title=f"🧾 PayPay の明細（{_acct_label(_acct_of(ia))}）",
                    view=v, file=discord.File(io.BytesIO(ppops.history_csv(rows)), "paypay_meisai.csv"))

    async def _limits(self, ia):
        await self._money(ia, LimitModal(self.settings))

    async def _scan(self, ia):
        await self._money(ia, ScanModal(self.settings))

    async def _opa(self, ia):
        await ia.response.send_modal(OpaModal(self.settings))

    async def _opa_list(self, ia):
        await _run_op(ia, "opa_list")

    async def _opa_web(self, ia):
        await _run_op(ia, "opa_web_check")

    async def _notices(self, ia):
        await _run_op(ia, "pp_notices")

    async def _opa_diag(self, ia):
        await _run_op(ia, "opa_diag")

    async def _scan_cfg(self, ia):
        await _send(ia, scan_cfg_text(self.settings), title="🔀 支払いリンクの設定", view=ScanCfgView(self.settings))


class MoneyModal(AuthModal):
    """金額（＋相手）と二段構え。kind：link（送金リンク）・send（直接送金）・payout（出金）。"""
    TITLES = {"link": "送金リンクを作る", "send": "PayPay ID に送金", "payout": "出金（PayPay銀行）"}

    def __init__(self, kind: str, settings, yen_default: int | None = None):
        super().__init__(self.TITLES[kind], settings)
        self.kind = kind
        self.yen = discord.ui.TextInput(label="金額（円）", max_length=7,
                                        default=str(yen_default) if yen_default else None)
        self.add_item(self.yen)
        self.extra = None
        if kind == "link":
            self.extra = discord.ui.TextInput(label="パスコード（4桁・なしで空）", required=False, max_length=4)
        elif kind == "send":
            self.extra = discord.ui.TextInput(label="相手の PayPay ID", max_length=40)
        if self.extra is not None:
            self.add_item(self.extra)

    async def on_submit(self, interaction: discord.Interaction):
        st = interaction.client.settings
        n, err = core.parse_value(str(self.yen.value), 1, 1_000_000)
        if err:
            return await _send(interaction, f"⚠️ 金額は {err}")
        acct = _acct_of(interaction)
        with paypay_gateway.use_account(acct):   # 2026-12-10 上限・相手の検索・出金先は、選んでいる口座で（実行も同じ口座）
            await self._submit(interaction, st, n, acct)

    async def _submit(self, interaction, st, n: int, acct: str):
        over = ppops.check_limit(st, n)
        if over:
            return await _send(interaction, f"⛔ {over}（上限は「⚙️ 上限」で変えられます）")
        ok, why = self.auth(interaction)
        if not ok:
            return await _con_fail(interaction, why)
        await interaction.response.defer(ephemeral=True, thinking=True)
        extra = str(self.extra.value).strip() if self.extra is not None else ""
        try:
            if self.kind == "link":
                if extra and not re.fullmatch(r"\d{4}", extra):
                    return await _send(interaction, "⚠️ パスコードは数字4桁にしてください。")
                text = f"**{n:,}円**の送金リンクを作ります" + ("（パスコードつき）" if extra else "") + "。相手が受け取るまでお金は保留され、取り消せます。"
                target = {"passcode": extra}
            elif self.kind == "send":
                u = await ppops.search_user(extra)
                text = f"**{u['name'] or '（名前なし）'}**（PayPay ID：{u['term']}）に **{n:,}円** を送金します。**すぐに相手に届き、取り消せません。**"
                target = u
            else:
                banks = [b for b in await ppops.payout_targets() if "PayPay銀行" in b["bank"]]
                if not banks:
                    return await _send(interaction, "⚠️ 出金先に PayPay銀行が登録されていません（ほかの銀行への出金は未対応）。")
                b = banks[0]
                fee = f"・手数料 {b['fee']:,}円" if isinstance(b.get("fee"), int) else ""
                text = f"**{b['bank']}**（口座 末尾{b['tail'] or '?'}・{b['name'] or ''}{fee}）に **{n:,}円** を出金します。"
                target = b
        except ppops.OpError as exc:
            return await _send(interaction, f"⚠️ {exc.message}")
        from discord_free import opsreg
        name = MoneyConfirm.OPS[self.kind]
        text += f"\n💳 **口座：{_acct_label(acct)}**" + ("（サーバー主の PayPay から出ます）" if acct else "")
        await _send(interaction, "⚠️ " + text + "\nよろしいですか？",
                    view=MoneyConfirm(self.kind, n, target, opsreg.grant(interaction.user.id, name)))


class MoneyConfirm(discord.ui.View):
    """お金が出ていく操作の「本当に？」。実行は操作の台帳（opsreg）を通す（入力フォームで出した通行券を使う）。"""
    OPS = {"link": "pp_link_create", "send": "pp_send", "payout": "pp_payout"}

    def __init__(self, kind: str, yen: int, target: dict, ticket: str = ""):
        super().__init__(timeout=180)
        self.kind, self.yen, self.target, self.ticket = kind, yen, target, ticket

    @discord.ui.button(label="実行する", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 実行しています…", view=None)
        from discord_free import opsreg
        args = {"yen": str(self.yen)}
        if self.kind == "link":
            args["passcode"] = self.target.get("passcode", "")
        elif self.kind == "send":
            args.update(paypay_id=self.target["term"], name=self.target.get("name", ""))
        r = await opsreg.call(ia.client, self.OPS[self.kind], args, who=ia.user.id, ticket=self.ticket, account=_acct_of(ia))
        await ia.followup.send(r["text"] if r["ok"] else "⚠️ " + r["text"], ephemeral=True)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


class LinkStatusModal(discord.ui.Modal, title="送金リンクの状態を見る"):
    url = discord.ui.TextInput(label="送金リンク（https://pay.paypay.ne.jp/…）", max_length=200)

    async def on_submit(self, ia: discord.Interaction):
        await _run_op(ia, "pp_link_status", {"url": str(self.url.value).strip()})


class LinkModal(discord.ui.Modal):
    def __init__(self, kind: str):
        super().__init__(title="送金リンクを取り消す" if kind == "cancel" else "もらった送金リンクを受け取る")
        self.kind = kind
        self.url = discord.ui.TextInput(label="送金リンク（https://pay.paypay.ne.jp/…）", max_length=200)
        self.add_item(self.url)
        self.pc = None
        if kind == "accept":
            self.pc = discord.ui.TextInput(label="パスコード（付いていれば）", required=False, max_length=4)
            self.add_item(self.pc)

    async def on_submit(self, ia: discord.Interaction):
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            with paypay_gateway.use_account(_acct_of(ia)):   # 選んでいる口座で調べる（取り消し・受け取りも同じ口座で動く）
                info = await ppops.link_info(str(self.url.value))
        except ppops.OpError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        amt = f"{info['amount']:,}円" if isinstance(info["amount"], int) else "金額不明"
        if self.kind == "cancel":
            text = f"この送金リンク（{amt}・状態 {info['status'] or '不明'}）を**取り消し**ます。お金はお店の残高に戻ります。"
        else:
            text = f"**{info['sender'] or '（名前なし）'}** からの **{amt}** を受け取ります。"
        await _send(ia, "⚠️ " + text + "\nよろしいですか？",
                    view=LinkConfirm(self.kind, str(self.url.value), str(self.pc.value) if self.pc else "", info))


class LinkConfirm(discord.ui.View):
    def __init__(self, kind: str, url: str, passcode: str, info: dict):
        super().__init__(timeout=180)
        self.kind, self.url, self.passcode, self.info = kind, url, passcode, info

    @discord.ui.button(label="実行する", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 実行しています…", view=None)
        from discord_free import opsreg
        if self.kind == "cancel":
            r = await opsreg.call(ia.client, "pp_link_cancel", {"url": self.url}, who=ia.user.id, account=_acct_of(ia))
        else:
            r = await opsreg.call(ia.client, "pp_link_accept", {"url": self.url, "passcode": self.passcode}, who=ia.user.id, account=_acct_of(ia))
        await ia.followup.send(r["text"] if r["ok"] else "⚠️ " + r["text"], ephemeral=True)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


class DetailModal(discord.ui.Modal, title="取引の詳細"):
    txn = discord.ui.TextInput(label="取引番号", max_length=40)

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    async def on_submit(self, ia: discord.Interaction):
        await _send(ia, ppops.detail_text(self.rows, str(self.txn.value)))


class VegaTokenModal(AuthModal):
    """🤝 VEGA Pro のトークンを入れる（2026-12-09）。台帳 vegapro_token_set（二段構え）を通す。"""

    def __init__(self, settings):
        super().__init__("VEGA Pro のトークン", settings)
        self.token = discord.ui.TextInput(label="ボットのトークン（Reset Token で出たもの）", max_length=120, min_length=50)
        self.add_item(self.token)

    async def on_submit(self, ia: discord.Interaction):
        await _run_op(ia, "vegapro_token_set", {"token": str(self.token.value)}, defer=True,
                      pin=str(self.pin.value), code=str(self.code.value) if self.code else "")


class LimitModal(AuthModal):
    def __init__(self, settings):
        super().__init__("上限を変える", settings)
        lim = ppops.limits(settings)
        self.once = discord.ui.TextInput(label="1回の上限（円）", max_length=7, default=str(lim["once"]))
        self.day = discord.ui.TextInput(label="1日の上限（円）", max_length=7, default=str(lim["day"]))
        self.add_item(self.once)
        self.add_item(self.day)

    async def on_submit(self, ia: discord.Interaction):
        await _run_op(ia, "pp_limits_set", {"once": str(self.once.value), "day": str(self.day.value)},
                      pin=str(self.pin.value), code=str(self.code.value) if self.code else "")


async def _pp_ops(ia):
    await _send(ia, "💸 **PayPay の操作**（iPhone でログインせずに済むように）\n"
                    "お金が出ていく操作（送金リンク・送金・出金・支払いリンク）は、毎回 暗証番号＋iPhone の6桁 と確認が要ります。\n"
                    "送金リンク・送金・出金は上限つき。支払いリンクは上限なし（「🔀 支払いリンクの設定」でオン/オフ・確認だけ/本番）。",
                view=PPOpsView(ia.client.settings))


ACTIONS["pp_ops"] = _pp_ops


# ---------------------------------------------------------------- 支払いリンク（お店のQR）で支払う
def scan_cfg_text(settings) -> str:
    sc = ppops.scan(settings)
    on = "✅ **オン**（使える）" if sc["on"] else "⛔ **オフ**（使えない）"
    dry = "🧪 **確認だけ**（金額と店を見るだけ・実際には払わない）" if sc["dry"] else "💰 **本番**（実際にお金が出ていく）"
    return (f"お店の PayPay 支払いリンク（…webcashier?code=… の QR）を、iPhone で読む代わりに Mac から払います。\n\n"
            f"・機能：{on}\n・モード：{dry}\n・上限・天井：**なし**（金額はリンク側に決まっていて、払う前に店名・金額を見て確認します）\n\n"
            "💡 まず「使う（オン）」＋「確認だけ」で、金額と店名が正しく出るか試してください。"
            "大丈夫なら「本番」にすると、実際に払えます。お金が動く操作なので、払うたびに 暗証番号＋iPhone の6桁 と確認が要ります。")


class ScanCfgView(discord.ui.View):
    def __init__(self, settings):
        super().__init__(timeout=900)
        sc = ppops.scan(settings)
        for label, fn, style in ((("☑️ 使う（オン）" if sc["on"] else "✅ 使う（オン）にする"), self._on,
                                  discord.ButtonStyle.secondary if sc["on"] else discord.ButtonStyle.success),
                                 (("☑️ 使わない（オフ）" if not sc["on"] else "⛔ 使わない（オフ）にする"), self._off,
                                  discord.ButtonStyle.secondary if not sc["on"] else discord.ButtonStyle.danger),
                                 (("☑️ 確認だけ" if sc["dry"] else "🧪 確認だけにする"), self._dry,
                                  discord.ButtonStyle.secondary if sc["dry"] else discord.ButtonStyle.primary),
                                 (("☑️ 本番" if not sc["dry"] else "💰 本番にする（実際に払う）"), self._real,
                                  discord.ButtonStyle.secondary if not sc["dry"] else discord.ButtonStyle.danger)):
            b = discord.ui.Button(label=label, style=style)
            b.callback = self._wrap(fn)
            self.add_item(b)

    def _wrap(self, fn):
        async def cb(ia):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await fn(ia)
        return cb

    async def _apply(self, ia, *, on=None, dry=None, msg: str):
        from discord_free import opsreg
        await opsreg.call(ia.client, "pp_scan_cfg", {"on": None if on is None else ("on" if on else "off"),
                                                     "mode": None if dry is None else ("dry" if dry else "real")},
                          who=ia.user.id, refresh_later=True)
        await ia.response.edit_message(content=None, embed=discord.Embed(
            title="🔀 支払いリンクの設定", description=scan_cfg_text(ia.client.settings), color=0x5865F2),
            view=ScanCfgView(ia.client.settings))
        await ia.client.refresh_panels({"admin_paypay"})   # 管理パネルの見出し（支払いリンクの状態）も合わせる

    async def _on(self, ia):
        await self._apply(ia, on=True, msg="オン")

    async def _off(self, ia):
        await self._apply(ia, on=False, msg="オフ")

    async def _dry(self, ia):
        await self._apply(ia, dry=True, msg="確認だけ")

    async def _real(self, ia):
        await self._apply(ia, dry=False, msg="本番（実際に払う）")


class ScanModal(AuthModal):
    """支払いリンクの URL ＋ 二段構え。読み取り（金額・店）→ 確認 → 支払い。"""

    def __init__(self, settings):
        super().__init__("支払いリンクで支払う", settings)
        self.url = discord.ui.TextInput(label="支払いリンク・請求リンク（PayPay の URL）",
                                        style=discord.TextStyle.paragraph, max_length=400)
        self.add_item(self.url)

    async def on_submit(self, ia: discord.Interaction):
        st = ia.client.settings
        if not ppops.scan(st)["on"]:
            return await _send(ia, "⛔ 支払いリンクでの支払いは、いまオフです。「🔀 支払いリンクの設定」でオンにしてください。")
        text = str(self.url.value)
        # 文字列の中に支払いリンクが無く、辿れる https URL でもなければ、ここで弾く（ネットに行く前の速いチェック）。
        if not ppops.scan_code_url(text) and not text.strip().lower().startswith("https://"):
            return await _send(ia, "⚠️ PayPay の支払いリンクが見つかりませんでした。"
                                   "`…webcashier?code=https://qr.paypay.ne.jp/…` の形・QR の URL・個人の請求リンク（`qr.paypay.ne.jp/p2p01_…`）・購入後に飛ぶリンクのどれかを貼ってください。")
        ok, why = self.auth(ia)
        if not ok:
            return await _con_fail(ia, why)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            with paypay_gateway.use_account(_acct_of(ia)):   # 選んでいる口座で調べる（支払いも同じ口座で動く）
                info = await ppops.scan_info(text)
        except ppops.OpError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        over = ppops.scan_guard(st, int(info["amount"]))
        if over:
            return await _send(ia, f"⛔ {over}")
        if ppops.scan(st)["dry"]:
            body = ppops.scan_detail_text(info, header="🧪 **確認だけモードです（まだ払っていません）**")
            return await _send(ia, body + "\n\nこの内容で良ければ「🔀 支払いリンクの設定」で「本番」にして、もう一度どうぞ。",
                               title="🧪 支払いリンクの中身（確認だけ）")
        from discord_free import opsreg
        body = ppops.scan_detail_text(info, header="⚠️ この内容で支払います。**すぐに支払われ、取り消せません。**")
        await _send(ia, body + "\n\nよろしいですか？", title="💠 支払いの確認",
                    view=ScanConfirm(info, opsreg.grant(ia.user.id, "pp_scan_pay")))


class ScanConfirm(discord.ui.View):
    def __init__(self, info: dict, ticket: str = ""):
        super().__init__(timeout=180)
        self.info, self.ticket = info, ticket

    @discord.ui.button(label="支払う", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 支払っています…", view=None)
        await _scan_execute(ia, self.info, agree=False, ticket=self.ticket)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


class ScanAgree(discord.ui.View):
    """S9999（ハーフシート）で『同じような支払い』等の確認が出たとき、同意して払い直す。"""

    def __init__(self, info: dict, ticket: str = ""):
        super().__init__(timeout=180)
        self.info, self.ticket = info, ticket

    @discord.ui.button(label="同意して払う", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 同意して支払っています…", view=None)
        await _scan_execute(ia, self.info, agree=True, ticket=self.ticket)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


# ---------------------------------------------------------------- 🔗 外部サービスとのアカウント連携
class OpaModal(AuthModal):
    """連携リンク ＋ 二段構え。読み取り（連携先・権限）→ 確認 → 承認。承認は取り消すまで続くので、必ず中身を見せてから。"""

    def __init__(self, settings):
        super().__init__("外部サービスと連携する", settings)
        self.url = discord.ui.TextInput(label="連携リンク（…/opa/user_authorization?apiKey=…）",
                                        style=discord.TextStyle.paragraph, max_length=1200)
        self.add_item(self.url)

    async def on_submit(self, ia: discord.Interaction):
        import paypay_gateway
        from discord_free import opa
        ok, why = self.auth(ia)
        if not ok:
            return await _con_fail(ia, why)
        try:
            info = paypay_gateway.opa_decode(str(self.url.value))   # ネットに出ない（JWT を読むだけ）
        except paypay_gateway.PayPayError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        if not info.get("apiKey") or not info.get("scopes"):
            return await _send(ia, "⚠️ このリンクからは連携先・権限を読み取れませんでした。"
                                   "`…/opa/user_authorization?apiKey=…&requestToken=…` の形のリンクを貼ってください。")
        from discord_free import opsreg
        await _send(ia, opa.preview_text(info, header="🔗 **この内容で連携します。承認すると取り消すまで続きます。**")
                    + "\n\nよろしいですか？", title="🔗 連携の確認",
                    view=OpaConfirm(info, opsreg.grant(ia.user.id, "opa_link")))


class OpaConfirm(discord.ui.View):
    def __init__(self, info: dict, ticket: str = ""):
        super().__init__(timeout=180)
        self.info, self.ticket = info, ticket

    @discord.ui.button(label="連携する（承認）", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 連携しています…", view=None)
        from discord_free import opsreg
        r = await opsreg.call(ia.client, "opa_link",
                              {"api_key": self.info["apiKey"], "scope": ",".join(self.info["scopes"]),
                               "iss": self.info.get("iss") or "", "request_token": self.info.get("requestToken") or ""},
                              who=ia.user.id, ticket=self.ticket)
        await ia.followup.send((r["text"] if r["ok"] else "⚠️ " + r["text"])[:1900], ephemeral=True)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました（連携していません）。", view=None)


async def _scan_execute(ia, info: dict, agree: bool, ticket: str = "") -> None:
    """支払いリンクの支払いを、操作の台帳（pp_scan_pay）で実行して結果を返す。
    S9999（ハーフシート）で同意すれば通りそうなときは、同じ人にだけ使える新しい通行券で「同意して払う」を出す。"""
    from discord_free import opsreg
    r = await opsreg.call(ia.client, "pp_scan_pay", {"url": info.get("resolved_url") or "", "yen": str(int(info["amount"])),
                                                     "check": ppops.scan_fingerprint(info),   # 確認した支払い先・金額にひもづける
                                                     "agree": "yes" if agree else "no"}, who=ia.user.id, ticket=ticket)
    if r["ok"]:
        return await ia.followup.send(r["text"][:1900], ephemeral=True)
    d = r.get("data") or {}
    if d.get("half"):
        try:   # 中身を Mac のログに残す（リポジトリ外。次に同じことが起きたとき、何を求められたかを確かめられる）
            raw = d.get("raw") if isinstance(d.get("raw"), dict) else {}   # 生の応答は残さない。結果のコードだけ（2026-12-03 修正3）
            err = raw.get("error") if isinstance(raw.get("error"), dict) else {}
            log.warning("pp scan halfsheet: %s %s", (raw.get("header") or {}).get("resultCode"), err.get("backendResultCode"))
        except Exception:  # noqa: BLE001
            pass
    if d.get("can_agree") and not agree:
        tail = "\n\n『同じような支払い』等の確認のようです。下の「同意して払う」で、もう一度試せます（まだ支払われていません）。"
        return await ia.followup.send(("⚠️ " + r["text"] + tail)[:1900], ephemeral=True,
                                      view=ScanAgree(info, opsreg.grant(ia.user.id, "pp_scan_pay")))
    if d.get("half"):
        r["text"] += "\n\n同意して進める種類の確認ではなく、PayPay 側が断っています。残高・時間をおいての再試行を確かめてください。"
    await ia.followup.send(("⚠️ " + r["text"])[:1900], ephemeral=True)



# ================================================================ 🐦 X 自動化（xbot。くわしくは xbotmac.py）
class XAdminView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "⏯ 一時停止／再開", "free:adm:x:pause", "x_pause", discord.ButtonStyle.primary, row=0)
        _btn(self, "📝 下書き⇔本番", "free:adm:x:dry", "x_dry", row=0)
        _btn(self, "💬 DM返信 オン／オフ", "free:adm:x:dm", "x_dm", row=0)
        _btn(self, "🔄 今すぐDM確認", "free:adm:x:checkdm", "x_checkdm", row=0)
        _btn(self, "➕ 予約投稿", "free:adm:x:add", "x_add", discord.ButtonStyle.success, row=1)
        _btn(self, "📋 予約の一覧・操作", "free:adm:x:posts", "x_posts", discord.ButtonStyle.primary, row=1)
        _btn(self, "📜 返信ルール", "free:adm:x:rules", "x_rules", discord.ButtonStyle.primary, row=1)
        _btn(self, "📮 要対応・未対応", "free:adm:x:handoff", "x_handoff", row=1)
        _btn(self, "🔑 ログイン（Cookie）", "free:adm:x:login", "x_login", row=2)
        _btn(self, "🔢 チャットの暗証番号", "free:adm:x:pin", "x_pin", row=2)
        _btn(self, "📸 画面を見る", "free:adm:x:shot", "x_shot", row=2)
        _btn(self, "🔁 1 回だけ確かめる", "free:adm:x:retry", "x_retry", row=2)
        _btn(self, "🧾 記録", "free:adm:x:events", "x_events", row=2)
        _btn(self, "🤖 AI（返信・投稿）", "free:adm:x:ai", "x_ai", discord.ButtonStyle.success, row=3)
        _btn(self, "🎟 クーポン・招待", "free:adm:x:promo", "x_promo", discord.ButtonStyle.success, row=3)
        _btn(self, "📈 学び・数字", "free:adm:x:learn", "x_learn", discord.ButtonStyle.primary, row=3)
        _btn(self, "🕵️ シャドウバン確認", "free:adm:x:shadow", "x_shadow", row=3)
        _btn(self, "⚙️ 設定", "free:adm:x:settings", "x_settings", row=4)
        _btn(self, "💬 今すぐリプライ確認", "free:adm:x:mentions", "x_mentions", row=4)
        _btn(self, "❓ 出たか答える", "free:adm:x:unsure", "x_unsure", row=4)
        _btn(self, "🔌 Mac で動かす／止める", "free:adm:x:power", "x_power", discord.ButtonStyle.danger, row=4)


def x_notice_view(events) -> discord.ui.View | None:
    """お知らせに付けるボタン（パネルの同じボタンと同じ番号なので、ボットが再起動しても押せる）。"""
    v = discord.ui.View(timeout=None)
    if any(e["kind"] == "handoff" for e in events):
        _btn(v, "📮 要対応・未対応", "free:adm:x:handoff", "x_handoff", discord.ButtonStyle.primary)
    if any(e["kind"] == "post" and "出ていた／出ていない" in e["msg"] for e in events):
        _btn(v, "❓ 出たか答える", "free:adm:x:unsure", "x_unsure", discord.ButtonStyle.primary)
    if any(e["kind"] == "health" and e["level"] == "error" for e in events):
        _btn(v, "🔁 1 回だけ確かめる", "free:adm:x:retry", "x_retry")
    return v if v.children else None


def _x_buttons(items, timeout: float = 600) -> discord.ui.View:
    """(名前, 見た目, 押したときの処理) の並びから、管理者だけが押せるボタンを作る。"""
    v = discord.ui.View(timeout=timeout)
    for label, style, fn in items:
        b = discord.ui.Button(label=label, style=style)

        async def cb(i2, fn=fn):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await fn(i2)
        b.callback = cb
        v.add_item(b)
    return v


async def _x_do(ia, fn, *args, view=None) -> None:
    """xbotmac の操作を 1 つして、結果の文を返す（だめなわけは ⚠️ で）。パネルも書きかえる。"""
    try:
        msg = await asyncio.to_thread(fn, *args)
    except ValueError as e:
        return await _send(ia, f"⚠️ {e}")
    await _send(ia, "✅ " + msg, **({"view": view} if view else {}))
    await ia.client.refresh_panels({"xbot"})


def _x():
    from discord_free import xbotmac
    return xbotmac


async def _x_ready(ia) -> bool:
    if await asyncio.to_thread(_x().installed):
        return True
    await _send(ia, "xbot はまだ Mac に移していません。")
    return False


def _x_toggle(key: str):
    async def run(ia):
        if not await _x_ready(ia):
            return
        cur = bool((await asyncio.to_thread(_x().settings)).get(key))
        if key == "dry_run" and cur:   # 本番にする前に、もう一度だけ確かめる
            v = discord.ui.View(timeout=120)
            b = discord.ui.Button(label="🚀 本番モードにする（実際に投稿・返信する）", style=discord.ButtonStyle.danger)

            async def go(i2):
                if not _guard(i2):
                    return await i2.response.send_message(DENIED, ephemeral=True)
                await _run_op(i2, "xbot_toggle", {"key": "dry_run", "on": "off"})
            b.callback = go
            v.add_item(b)
            return await _send(ia, "いまは **📝 下書きモード**（投稿・送信ボタンを押さない）です。本番にしますか？", view=v)
        await _run_op(ia, "xbot_toggle", {"key": key, "on": "off" if cur else "on"})
    return run


# ---- 待たせない表示：押したらすぐ返事をして、同じメッセージを数秒ごとに書き換える（2026-12-06）
_LIVE_TASKS: set = set()
LIVE_EVERY = 3.0


def _bar(step: int, total: int) -> str:
    step = max(0, min(int(step or 0), total))
    return "▰" * step + "▱" * (total - step)


async def _live(ia, first: str, step, *, limit: float = 180.0, every: float = LIVE_EVERY, view=None) -> None:
    """step(経過秒) -> (文, 終わったか, 書き換えに足す引数)。返事はすぐ・続きは裏で（押した人は待たない）。"""
    if ia.response.is_done():
        msg = await ia.followup.send(first, ephemeral=True, wait=True, **({"view": view} if view else {}))
        edit = msg.edit
    else:
        await ia.response.send_message(first, ephemeral=True, **({"view": view} if view else {}))
        edit = ia.edit_original_response

    async def run():
        t0, last = time.time(), first
        while True:
            await asyncio.sleep(every)
            el = time.time() - t0
            try:
                text, done, kw = await step(el)
            except Exception as exc:  # noqa: BLE001
                text, done, kw = f"⚠️ 確かめられませんでした（{type(exc).__name__}）。", True, {}
            if not done and el > limit:
                text += "\n-# 時間がかかっています。終わったら「🧾 記録」に出ます。"
                done = True
            if text != last or kw:
                try:
                    await edit(content=text[:1990], **kw)
                except discord.HTTPException:
                    return
                last = text
            if done:
                return
    t = asyncio.create_task(run())
    _LIVE_TASKS.add(t)
    t.add_done_callback(_LIVE_TASKS.discard)


def _sec(el: float) -> str:
    return f"{int(el)}秒"


def _x_request_live(action: str):
    """「今すぐ」：頼みごとを 1 つ足し、その結果（終わった・何もしていない・だめだった）を、同じメッセージにそのまま出す。"""
    async def run(ia):
        if not await _x_ready(ia):
            return
        x = _x()
        if not await asyncio.to_thread(x.worker_pid):
            return await _send(ia, "⚠️ 常駐が止まっています（「🔌」で動かす）。")
        t0 = time.time()
        cid = await asyncio.to_thread(x.request, action)

        async def step(el):
            c = await asyncio.to_thread(x.command, cid)
            alive = c["state"] in x.COMMAND_MARK or bool(await asyncio.to_thread(x.worker_pid))
            text, done = x.command_line(c, alive)
            kw = {}
            if action == "snapshot" and c["state"] == "ok":
                shots = await asyncio.to_thread(x.latest_shots, t0)
                kw = {"attachments": [discord.File(str(p), filename=p.name) for p in shots]} if shots else {}
            return text + ("" if done else f"（{_sec(el)}）"), done, kw
        await _live(ia, f"⏳ {x.REQUESTS[action]}を頼みました…", step, limit=X_LIVE_MAX)
    return run


X_LIVE_MAX = 840      # 押した人への返事を書きかえられるのは 15 分まで（Discord の決まり）


async def _x_retry(ia):
    """「1 回だけ確かめる」：休んでいる・止まっている仕事を、いま 1 回だけためす。"""
    if not await _x_ready(ia):
        return
    x = _x()
    h = await asyncio.to_thread(lambda: x.load("health").all())
    lines = [f"**{ja}**：{x.gate_text(k, h) or '🟢 休んでいません'}" for k, ja in (("x", "X につなぐこと"), ("dm", "DM"))]
    await _send(ia, "\n".join(lines) + "\n\nためすと、いま 1 回だけ X を開きます。うまくいけば、そのまま元の動きに戻ります。"
                "続けて何度も押すと、X に断られやすくなります。", title="🔁 1 回だけ確かめる",
                view=_x_buttons([("🐦 X を 1 回だけ", discord.ButtonStyle.primary, _x_request_live("x_retry")),
                                 ("💬 DM を 1 回だけ", discord.ButtonStyle.primary, _x_request_live("dm_retry"))]))


async def _x_power(ia):
    if not await _x_ready(ia):
        return
    on = bool(ia.client.settings.get("xbot_on"))
    alive = bool(await asyncio.to_thread(_x().worker_pid))
    v = discord.ui.View(timeout=120)
    want = "off" if (on or alive) else "on"
    b = discord.ui.Button(label="🔴 止める" if want == "off" else "🟢 Mac で動かす",
                          style=discord.ButtonStyle.danger if want == "off" else discord.ButtonStyle.success)

    async def go(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        await _run_op(i2, "xbot_power", {"on": want}, defer=True)
    b.callback = go
    v.add_item(b)
    await _send(ia, ("いま：" + ("🟢 動いています" if alive else "🔴 止まっています") + "\n"
                     + ("止めると、予約投稿・DM返信も止まります。" if want == "off" else "動かすと、予約どおりに投稿・返信を始めます。")), view=v)


# ---- 🤖 AI（Haiku）：返信・ふつうの投稿
class XAIModal(discord.ui.Modal, title="AI（Haiku）の設定"):
    def __init__(self, s: dict, ai):
        super().__init__()
        self.per_day = discord.ui.TextInput(label="ふつうの投稿の数（1日・0＝しない・最大12）", max_length=2,
                                            default=str(int(s.get("ai_posts_per_day") or 0)))
        self.hours = discord.ui.TextInput(label="投稿する時間帯（例 9-23）", max_length=7, default=str(s.get("ai_hours") or "9-23"))
        self.persona = discord.ui.TextInput(label="人柄・口調（空欄で既定）", style=discord.TextStyle.paragraph, required=False,
                                            max_length=1000, default=(s.get("ai_persona") or ai.DEFAULT_PERSONA)[:1000])
        self.topics = discord.ui.TextInput(label="話題の候補（空欄で既定）", style=discord.TextStyle.paragraph, required=False,
                                           max_length=1000, default=(s.get("ai_topics") or ai.DEFAULT_TOPICS)[:1000])
        self.facts = discord.ui.TextInput(label="お店の事実（ここに無いことは書かせない）", style=discord.TextStyle.paragraph,
                                          required=False, max_length=3000, default=(s.get("ai_facts") or ai.DEFAULT_FACTS)[:3000])
        for item in (self.per_day, self.hours, self.persona, self.topics, self.facts):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        try:
            msg = await asyncio.to_thread(_x().set_ai, str(self.per_day.value), str(self.hours.value), str(self.persona.value or ""),
                                          str(self.topics.value or ""), str(self.facts.value or ""))
        except ValueError as e:
            return await _send(interaction, f"⚠️ {e}")
        await _send(interaction, "✅ " + msg)
        await interaction.client.refresh_panels({"xbot"})


def _x_preview_view(text: str) -> discord.ui.View:
    v = discord.ui.View(timeout=900)
    ok = discord.ui.Button(label="📅 この文を今すぐ投稿", style=discord.ButtonStyle.success)
    again = discord.ui.Button(label="🔄 書き直す", style=discord.ButtonStyle.secondary)

    async def post(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        try:
            r = await asyncio.to_thread(_x().add_ai_post, text)
        except ValueError as e:
            return await _send(i2, f"⚠️ {e}")
        await _send(i2, f"✅ 予約しました（`#{r['id']}`・今すぐ）。常駐が1分以内に投稿します。")
        await i2.client.refresh_panels({"xbot"})

    async def redo(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        await _x_ai_preview(i2)
    ok.callback, again.callback = post, redo
    v.add_item(ok)
    v.add_item(again)
    return v


async def _x_ai_preview(ia):
    x = _x()
    task = asyncio.ensure_future(asyncio.to_thread(x.ai_preview))

    async def step(el):
        if not task.done():
            return f"✍️ AI（Haiku）が書いています…（{_sec(el)}）", False, {}
        try:
            text, yen = task.result()
        except ValueError as e:
            return f"⚠️ {e}", True, {}
        return (f"✍️ **AI の案**（約{yen:.2f}円・まだ投稿していません）\n>>> {text}"), True, {"view": _x_preview_view(text)}
    await _live(ia, "✍️ AI（Haiku）が書いています…", step, every=1.5, limit=90)


async def _x_ai(ia):
    if not await _x_ready(ia):
        return
    x = _x()
    s = await asyncio.to_thread(x.settings)
    ai = await asyncio.to_thread(x.load, "ai")
    v = discord.ui.View(timeout=900)

    def add(label, style, fn):
        b = discord.ui.Button(label=label, style=style)

        async def cb(i2):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await fn(i2)
        b.callback = cb
        v.add_item(b)
    on = bool(s.get("ai_reply"))
    add("💬 AI返信をやめる" if on else "💬 AI返信を使う", discord.ButtonStyle.danger if on else discord.ButtonStyle.success,
        lambda i2: _run_op(i2, "xbot_toggle", {"key": "ai_reply", "on": "off" if on else "on"}))
    add("⚙️ 設定を変える", discord.ButtonStyle.primary, lambda i2: i2.response.send_modal(XAIModal(s, ai)))
    add("✍️ 試しに1件書かせる", discord.ButtonStyle.secondary, _x_ai_preview)
    await _send(ia, await asyncio.to_thread(x.ai_settings_text), title="🤖 AI（Claude Haiku）", view=v)


class XPostModal(discord.ui.Modal, title="予約投稿"):
    text = discord.ui.TextInput(label="本文（{日付}{曜日}{時刻} で置きかえ）", style=discord.TextStyle.paragraph,
                                required=False, max_length=4000)
    when = discord.ui.TextInput(label="日時（例 12/7 9:00・9:00・今すぐ）", max_length=30, default="今すぐ")
    repeat = discord.ui.TextInput(label="くり返し（空欄＝1回・毎日・毎週 月水金・3時間ごと）", required=False, max_length=30)
    images = discord.ui.Label(text="画像（4枚まで・任意）",
                              component=discord.ui.FileUpload(custom_id="x:post:img", required=False, max_values=4))

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await _thinking(interaction)
        x = _x()
        files = list(getattr(self.images.component, "values", None) or [])
        try:
            for f in files:
                x.check_image(f.filename, int(f.size or 0))
            imgs = [(f.filename, await f.read()) for f in files]
            r = await asyncio.to_thread(x.add_post, str(self.text.value or ""), str(self.when.value or ""),
                                        str(self.repeat.value or ""), imgs)
        except ValueError as e:
            return await _send(interaction, f"⚠️ {e}")
        logic = await asyncio.to_thread(x.load, "logic")
        dry = bool((await asyncio.to_thread(x.settings)).get("dry_run"))
        await _send(interaction, f"✅ 予約しました（`#{r['id']}`・{'🔁 ' + logic.describe_repeat(r['repeat']) + '・初回 ' if r['repeat'] else ''}"
                                 f"{logic.fmt_jst(r['at'])}）。" + ("\n📝 いまは下書きモードなので、実際には投稿されません。" if dry else ""))
        await interaction.client.refresh_panels({"xbot"})


async def _x_add(ia):
    if not await _x_ready(ia):
        return
    await ia.response.send_modal(XPostModal())


class XEditModal(discord.ui.Modal, title="予約を変える"):
    text = discord.ui.TextInput(label="本文（空欄なら変えない）", style=discord.TextStyle.paragraph, required=False, max_length=4000)
    when = discord.ui.TextInput(label="日時（空欄なら変えない）", required=False, max_length=30)
    repeat = discord.ui.TextInput(label="くり返し（空欄なら変えない・なし＝1回）", required=False, max_length=30)

    def __init__(self, pid: int):
        super().__init__()
        self.pid = pid

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        x = _x()
        rep = str(self.repeat.value or "").strip()
        try:
            msg = await asyncio.to_thread(x.edit_post, self.pid, str(self.text.value or ""), str(self.when.value or ""),
                                          "なし" if rep == "なし" else (rep or None))
        except ValueError as e:
            return await _send(interaction, f"⚠️ {e}")
        await _send(interaction, "✅ " + msg)
        await interaction.client.refresh_panels({"xbot"})


def _x_post_view(p: dict) -> discord.ui.View:
    pid, st, items = int(p["id"]), p["state"], []

    def op(action):
        return lambda i2: _run_op(i2, "xbot_post_op", {"ref": pid, "action": action})
    if st in ("scheduled", "posting", "canceled", "failed", "dry") and not p.get("parent"):
        items.append(("✏️ 変える", discord.ButtonStyle.primary, lambda i2: i2.response.send_modal(XEditModal(pid))))
    if st in ("scheduled", "posting"):
        items.append(("⛔ 取り消す", discord.ButtonStyle.secondary, op("cancel")))
    if st in ("failed", "canceled", "dry"):
        items.append(("🔁 もう一度予約", discord.ButtonStyle.success, op("retry")))
    if st != "posting":
        items.append(("🗑 削除", discord.ButtonStyle.danger, op("delete")))
    return _x_buttons(items)


def _x_pick(rows: list[dict], placeholder: str, label_fn, on_pick) -> discord.ui.View:
    v = discord.ui.View(timeout=600)
    sel = discord.ui.Select(placeholder=placeholder, options=[
        discord.SelectOption(label=label_fn(r)[:100], value=str(r["id"])) for r in rows[:25]])

    async def cb(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        await on_pick(i2, int(sel.values[0]))
    sel.callback = cb
    v.add_item(sel)
    return v


def _x_posts(what: str = "plan"):
    """予約の一覧（plan＝これから出るもの・results＝出した結果・failed＝失敗だけ）。定期の 1 回ごとの結果と失敗も出る。"""
    title, empty = {"plan": ("📋 これから出る予約", "これから出る予約はありません（「➕ 予約投稿」で追加）。"),
                    "results": ("📋 出した結果（新しい順）", "まだ何も出していません。"),
                    "failed": ("📋 失敗した投稿（新しい順）", "失敗した投稿はありません。")}[what]

    async def run(ia):
        if not await _x_ready(ia):
            return
        x = _x()
        rows = ([p for p in await asyncio.to_thread(x.posts, 25) if p["state"] in ("scheduled", "posting")] if what == "plan"
                else await asyncio.to_thread(x.results, 25, what == "failed"))

        async def pick(i2, pid):
            p = await asyncio.to_thread(x.post, pid)
            if not p:
                return await _send(i2, "見つかりません。")
            head = "\n".join(x.post_text(p).split("\n")[:-1])      # 本文の短い行のかわりに、全部を出す
            await _send(i2, head + "\n\n" + (x.one_line(p["text"], 1500) or "（画像だけ）"), title=f"🐦 予約 #{pid}", view=_x_post_view(p))
        v = _x_buttons([(label, discord.ButtonStyle.secondary, _x_posts(k)) for k, label in
                        (("plan", "⏳ これから"), ("results", "🧾 出した結果"), ("failed", "⚠️ 失敗だけ")) if k != what])
        if rows:
            for item in _x_pick(rows, "操作するものを選ぶ", lambda r: f"#{r['id']} {x.STATE_JA.get(r['state'], '')} {x.one_line(r['text'], 50)}", pick).children:
                v.add_item(item)
        await _send(ia, "\n".join(x.post_text(p, 60) for p in rows) or empty, title=title, view=v)
    return run


async def _x_unsure(ia):
    """押したあと、X に出たか確かめられなかった投稿。オーナーの答えで結果を決める（自動では出し直さない）。"""
    if not await _x_ready(ia):
        return
    x = _x()
    rows = await asyncio.to_thread(x.unsure)
    if not rows:
        return await _send(ia, "出たか分からない投稿はありません。")
    me = str((await asyncio.to_thread(x.settings)).get("my_handle") or "")

    async def pick(i2, rid):
        r = next(r for r in rows if r["id"] == rid)
        await _send(i2, x.unsure_text(r) + "\n\nX のプロフィールで、この時刻の投稿があるかを見てください。"
                    + (f"\nhttps://x.com/{me}" if me else ""), title="❓ この投稿は X に出ていましたか？",
                    view=_x_buttons([("✅ 出ていた", discord.ButtonStyle.success, lambda i3: _x_do(i3, x.resolve, rid, True)),
                                     ("❌ 出ていない", discord.ButtonStyle.danger, lambda i3: _x_do(i3, x.resolve, rid, False))]))
    await _send(ia, "\n".join(x.unsure_text(r) for r in rows), title="❓ 出たか分からない投稿",
                view=_x_pick(rows, "答える投稿を選ぶ", lambda r: f"#{r['post_id']} {x.one_line(r['text'], 60)}", pick))


class XRuleModal(discord.ui.Modal, title="DM の返信ルールを追加"):
    kind = discord.ui.TextInput(label="種類（キーワード／すべて／はじめて／要対応）", max_length=10, default="キーワード")
    keywords = discord.ui.TextInput(label="キーワード（, や改行で区切る。キーワード・要対応のとき）", required=False, max_length=500)
    reply = discord.ui.TextInput(label="返信する文（{name} で相手の名前。要対応は空欄可）", style=discord.TextStyle.paragraph,
                                 required=False, max_length=2000)
    name = discord.ui.TextInput(label="ルールの名前（任意）", required=False, max_length=60)

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        try:
            msg = await asyncio.to_thread(_x().add_rule, str(self.kind.value), str(self.name.value or ""),
                                          str(self.keywords.value or ""), str(self.reply.value or ""))
        except ValueError as e:
            return await _send(interaction, f"⚠️ {e}")
        await _send(interaction, "✅ " + msg)
        await interaction.client.refresh_panels({"xbot"})


async def _x_rules(ia):
    if not await _x_ready(ia):
        return
    x = _x()
    rows = await asyncio.to_thread(x.rules)
    v = discord.ui.View(timeout=600)
    b = discord.ui.Button(label="➕ ルールを追加", style=discord.ButtonStyle.success)

    async def add(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        await i2.response.send_modal(XRuleModal())
    b.callback = add
    v.add_item(b)
    if rows:
        async def pick(i2, rid):
            v2 = discord.ui.View(timeout=600)
            for label, action, style in (("🔁 オン・オフ", "toggle", discord.ButtonStyle.primary), ("🗑 削除", "delete", discord.ButtonStyle.danger)):
                bb = discord.ui.Button(label=label, style=style)

                async def cb(i3, action=action):
                    if not _guard(i3):
                        return await i3.response.send_message(DENIED, ephemeral=True)
                    await _run_op(i3, "xbot_rule_op", {"ref": rid, "action": action})
                bb.callback = cb
                v2.add_item(bb)
            await _send(i2, f"ルール #{rid} をどうしますか？", view=v2)
        for item in _x_pick(rows, "オン・オフ／削除するルールを選ぶ", lambda r: f"#{r['id']} {r['name']}", pick).children:
            v.add_item(item)
    await _send(ia, "\n".join(x.rule_text(r) for r in rows) or "ルールはありません。", title="📜 DM の返信ルール（上から順に見る）", view=v)


async def _x_handoff(ia):
    """要対応と、自動では返していない DM の一覧。まとめて「対応ずみ」にできる。"""
    if not await _x_ready(ia):
        return
    x = _x()
    rows = await asyncio.to_thread(x.open_items)
    if not rows:
        return await _send(ia, "要対応・未対応の DM はありません。")
    v = discord.ui.View(timeout=600)
    sel = discord.ui.Select(placeholder="対応ずみにするものを選ぶ（いくつでも）", min_values=1, max_values=len(rows), options=[
        discord.SelectOption(label=f"{'📮' if r['key'][0] == 'h' else '✉️'} {x.one_line(r['who'] or '名前なし', 24)}"[:100], value=r["key"],
                             description=x.one_line(r["snippet"], 80) or None) for r in rows])

    async def cb(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        keys = list(sel.values)
        await _x_do(i2, x.items_done, keys, view=_x_buttons([
            ("🤖 自動返信に戻す", discord.ButtonStyle.secondary, lambda i3: _x_do(i3, x.back_to_auto, keys))]))
    sel.callback = cb
    v.add_item(sel)
    sm = await asyncio.to_thread(x.summary)
    more = sm["handoffs"] + sm["dm_items"] - len(rows)
    await _send(ia, "\n".join(x.item_text(r) for r in rows)[:3700] + (f"\n…ほか {more}件（対応ずみにすると、続きが出ます）" if more > 0 else ""),
                title="📮 X で返事をするもの（返したら「対応ずみ」に）", view=v)


class XLoginModal(discord.ui.Modal, title="X のログイン情報（Cookie）を貼る"):
    raw = discord.ui.TextInput(label="A. Cookie-Editor の Export → JSON（おすすめ）", style=discord.TextStyle.paragraph,
                               required=False, max_length=4000)
    auth_token = discord.ui.TextInput(label="B. auth_token の値（A の代わり）", required=False, max_length=100)
    ct0 = discord.ui.TextInput(label="B. ct0 の値", required=False, max_length=200)

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        x = _x()
        try:
            ck = await asyncio.to_thread(x.login_cookies, str(self.raw.value or ""), str(self.auth_token.value or ""), str(self.ct0.value or ""))
            await asyncio.to_thread(x.worker_call, "cookies", ck)
            ck = None   # 入力はここで手放す（Mac のブラウザの中だけに残る）
        except ValueError as e:
            return await _send(interaction, f"⚠️ {e}")
        except Exception as e:  # noqa: BLE001
            return await _send(interaction, f"⚠️ 常駐につながりませんでした（{type(e).__name__}）。「🔌」で動かしてからもう一度。")
        await _live(interaction, "🔑 受け付けました。確かめています…", _x_job_step(x, "cookie_status", "🔑 ログイン"))


def _x_job_step(x, op: str, title: str):
    """常駐の中の作業（ログインの取り込み・暗証番号）の進み具合を、段階の棒で見せる。"""
    async def step(el):
        try:
            st = await asyncio.to_thread(x.worker_call, op)
        except Exception:  # noqa: BLE001
            return f"{title}：⏳ 常駐の返事を待っています…（{_sec(el)}）", False, {}
        state = st.get("state")
        total = len(st.get("steps") or []) or 4
        if state in ("running", "busy"):
            return f"{title}：{_bar(st.get('step') or 1, total)} {st.get('label') or '進めています'}…（{_sec(el)}）", False, {}
        ok = state == "done"
        return f"{title}：{'✅' if ok else '⚠️'} {st.get('label') or '結果が分かりませんでした。'}", True, {}
    return step


async def _x_login(ia):
    if not await _x_ready(ia):
        return
    await ia.response.send_modal(XLoginModal())


class XPinModal(discord.ui.Modal, title="X のチャットの暗証番号（4桁）"):
    pin = discord.ui.TextInput(label="暗証番号（保存しません）", min_length=4, max_length=4)

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        pin = str(self.pin.value or "").strip()
        if not (pin.isascii() and pin.isdigit() and len(pin) == 4):
            return await _send(interaction, "⚠️ 4桁の数字で入れてください。")
        x = _x()
        try:
            await asyncio.to_thread(x.worker_call, "pin", pin)
            pin = None
        except Exception as e:  # noqa: BLE001
            return await _send(interaction, f"⚠️ 常駐につながりませんでした（{type(e).__name__}）。")
        await _live(interaction, "🔢 受け付けました。チャットを開いています…", _x_job_step(x, "pin_status", "🔢 暗証番号"))


async def _x_pin(ia):
    if not await _x_ready(ia):
        return
    await ia.response.send_modal(XPinModal())


async def _x_events(ia):
    if await _x_ready(ia):
        await _send(ia, await asyncio.to_thread(_x().history_text), title="🧾 X自動化の記録")


async def _x_promo(ia):
    if not await _x_ready(ia):
        return
    v = discord.ui.View(timeout=900)

    def add(label, style, fn):
        b = discord.ui.Button(label=label, style=style)

        async def cb(i2):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await fn(i2)
        b.callback = cb
        v.add_item(b)
    add("🎟 新しいクーポンを作る（30日）", discord.ButtonStyle.success, lambda i2: _run_op(i2, "xbot_coupon_new", {"days": 30}, defer=True))
    add("⛔ クーポンを止める", discord.ButtonStyle.danger, lambda i2: _run_op(i2, "xbot_coupon_stop", {}))
    add("🔗 招待リンクを作る・見る", discord.ButtonStyle.primary, lambda i2: _run_op(i2, "xbot_invite", {}, defer=True))
    await _run_op(ia, "xbot_promo_status", title="🎟 X限定クーポン・招待リンク")
    note = await asyncio.to_thread(_x().invite_note, ia.client.x_invite_url())
    await _send(ia, (note + "\n" if note else "") + "操作を選んでください。", view=v)


async def _x_learn(ia):
    if not await _x_ready(ia):
        return
    await _run_op(ia, "xbot_insights", title="📈 X：学び・よく見られた投稿")
    await _send(ia, "-# 数字も学びも、自動でも集めています。",
                view=_x_buttons([("📊 いま数字を集める", discord.ButtonStyle.secondary, _x_request_live("collect_stats")),
                                 ("📈 いま学びをまとめる", discord.ButtonStyle.secondary, _x_request_live("learn"))], timeout=900))


async def _x_settings(ia):
    if not await _x_ready(ia):
        return
    x = _x()
    s = await asyncio.to_thread(x.settings)
    v = discord.ui.View(timeout=900)
    for key in ("dm_full_auto", "ai_rewrite", "mention_reply", "shadow_autopause"):
        on = bool(s.get(key))
        b = discord.ui.Button(label=x.TOGGLES[key][0 if on else 1][:80], style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary)

        async def cb(i2, key=key, on=on):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await _run_op(i2, "xbot_toggle", {"key": key, "on": "off" if on else "on"})
        b.callback = cb
        v.add_item(b)
    shop = s.get("auto_shop") or {}
    sel = discord.ui.Select(placeholder="🏪 お店の自動投稿（選んだものをオン・外したものをオフ）", min_values=0, max_values=len(x.SHOP_JA),
                            options=[discord.SelectOption(label=f"{label}を X にも投稿", value=k, default=bool(shop.get(k, True)))
                                     for k, label in x.SHOP_JA.items()])

    async def picked(i2):
        if not _guard(i2):
            return await i2.response.send_message(DENIED, ephemeral=True)
        for k in x.SHOP_JA:
            await asyncio.to_thread(x.set_shop, k, k in sel.values)
        await _send(i2, "✅ お店の自動投稿：" + ("・".join(x.SHOP_JA[k] for k in sel.values) or "すべてオフ"))
        await i2.client.refresh_panels({"xbot"})
    sel.callback = picked
    v.add_item(sel)
    if s.get("post_hold"):
        b = discord.ui.Button(label="▶️ 投稿を再開", style=discord.ButtonStyle.danger)

        async def resume(i2):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await _run_op(i2, "xbot_hold_clear", {})
        b.callback = resume
        v.add_item(b)
    await _send(ia, "⚙️ **X自動化の設定**（押すと切り替わります）" + (f"\n⛔ 投稿を止めています：{x.one_line(s['post_hold'], 150)}" if s.get("post_hold") else ""),
                view=v)


TITLES["xbot"] = "🐦 X自動化"
VIEWS["xbot"] = XAdminView
ACTIONS.update({"x_pause": _x_toggle("paused"), "x_dry": _x_toggle("dry_run"), "x_dm": _x_toggle("dm_enabled"),
                "x_checkdm": _x_request_live("check_dm"), "x_add": _x_add, "x_posts": _x_posts(), "x_unsure": _x_unsure, "x_retry": _x_retry, "x_rules": _x_rules, "x_handoff": _x_handoff,
                "x_login": _x_login, "x_pin": _x_pin, "x_shot": _x_request_live("snapshot"), "x_events": _x_events, "x_power": _x_power,
                "x_ai": _x_ai, "x_promo": _x_promo, "x_learn": _x_learn, "x_settings": _x_settings,
                "x_shadow": _x_request_live("shadow_check"),
                "x_mentions": _x_request_live("check_mentions")})


# ================================================================ 📁 Mac のファイル（中身は files.py・2026-12-07）
FILES_TEXT = ("## 📁 Mac のファイル（管理者だけ）\n"
              "ホームの中のフォルダ・ファイルを **見る・ダウンロード・アップロード・書き換え・名前を変える・ごみ箱へ**。押した人にだけ表示します。\n"
              "・書き換え系は、遠隔操作と同じ **暗証番号＋iPhone の6桁**（30分に1回）。上書きの前の中身とごみ箱は `~/catsdaiko-host/trash` に残ります（戻せます）。\n"
              "・秘密（.env・鍵・トークン・ログイン情報）と、macOS の保護がかかる場所（デスクトップ・書類・ダウンロード・Library）は開けません。\n"
              "-# 操作は記録に残ります（~/catsdaiko-host/logs/console_audit.log）。")
FS_TIMEOUT = 25


def _fs_mod():
    from discord_free import files
    return files


async def _fs(fn, *args):
    """ファイルの操作を裏で（固まっても画面は止めない）。失敗は FileError の文にそろえる。"""
    files = _fs_mod()
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn, *args), FS_TIMEOUT)
    except asyncio.TimeoutError:
        raise files.FileError("応答がありません（macOS の保護か、とても大きいフォルダかもしれません）。") from None
    except PermissionError:
        raise files.FileError("権限がないので読めません・書けません。") from None
    except FileNotFoundError:
        raise files.FileError("見つかりません（消された・名前が変わった可能性）。") from None
    except OSError as e:
        raise files.FileError(f"できませんでした（{type(e).__name__}）。") from None


async def _fs_reply(ia, text: str, view=None, edit: bool = False, **kw):
    """同じメッセージを書き換える（edit）か、本人にだけ新しく返す。"""
    kw = {**kw, **({"view": view} if view is not None else {})}
    if edit:
        if ia.response.is_done():
            return await ia.edit_original_response(content=text[:1990], **kw)
        return await ia.response.edit_message(content=text[:1990], **kw)
    return await _send(ia, text[:1990], **kw)


async def _fs_need_unlock(ia) -> bool:
    """書き換え系の前に：暗証番号＋6桁（30分）を通しているか。通していなければ案内して True。"""
    if not _guard(ia):
        await ia.response.send_message(DENIED, ephemeral=True)
        return True
    if console.unlocked(ia.client.settings, ia.user.id):
        return False
    await _send(ia, "🔒 書き換え・アップロード・名前の変更・ごみ箱は、先に **暗証番号＋iPhone の6桁** を通してください（30分有効）。"
                    "通したら、もう一度押してください。", view=unlock_view())
    return True


def _fs_btn(view, label, style, fn, row=None, disabled=False):
    b = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        await fn(ia)
    b.callback = cb
    view.add_item(b)
    return b


async def fs_open(ia, path, page: int = 0, hidden: bool = False, edit: bool = False):
    """フォルダを開く（中身はファイル・フォルダを選ぶとそちらへ）。ファイルを指していれば、ファイルの画面。"""
    files = _fs_mod()
    try:
        p = await _fs(files.resolve, path)
        if (await _fs(os.path.isfile, p)):
            return await fs_file(ia, p, 0, edit=edit)
        entries = await _fs(files.listdir, p, hidden)
    except files.FileError as e:
        return await _fs_reply(ia, f"⚠️ {e}", edit=False)
    pages = max(1, -(-len(entries) // files.PAGE))
    page = max(0, min(page, pages - 1))
    cur = entries[page * files.PAGE:(page + 1) * files.PAGE]
    text = (f"📁 **{files.show(p)}**　{len(entries)}件" + ("（隠しファイルも）" if hidden else "") + f"　{page + 1}/{pages}ページ\n"
            + ("\n".join(files.entry_line(e) for e in cur) or "（空のフォルダ）"))
    v = discord.ui.View(timeout=900)
    if cur:
        sel = discord.ui.Select(placeholder="開くもの（フォルダ・ファイル）を選ぶ", row=0, options=[
            discord.SelectOption(label=(("🔒 " if e["blocked"] else "📁 " if e["dir"] else "📄 ") + e["name"])[:100], value=str(i),
                                 description=(("フォルダ" if e["dir"] else files.human(e["size"])) + "・" + files.when(e["mtime"]))[:100])
            for i, e in enumerate(cur)])

        async def picked(i2):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            e = cur[int(sel.values[0])]
            if e["blocked"]:
                why = files.why_blocked(p / e["name"]) or "開けない場所です。"
                return await i2.response.send_message(f"🔒 {why}", ephemeral=True)
            await fs_open(i2, p / e["name"], 0, hidden, edit=True)
        sel.callback = picked
        v.add_item(sel)
    _fs_btn(v, "⬆️ 上へ", discord.ButtonStyle.secondary, lambda i2: fs_open(i2, p.parent, 0, hidden, edit=True), row=1, disabled=p == files.HOME)
    _fs_btn(v, "◀", discord.ButtonStyle.secondary, lambda i2: fs_open(i2, p, page - 1, hidden, edit=True), row=1, disabled=page <= 0)
    _fs_btn(v, "▶", discord.ButtonStyle.secondary, lambda i2: fs_open(i2, p, page + 1, hidden, edit=True), row=1, disabled=page >= pages - 1)
    _fs_btn(v, "👁 隠しファイル " + ("を隠す" if hidden else "も見る"), discord.ButtonStyle.secondary,
            lambda i2: fs_open(i2, p, 0, not hidden, edit=True), row=1)
    _fs_btn(v, "🔄", discord.ButtonStyle.secondary, lambda i2: fs_open(i2, p, page, hidden, edit=True), row=1)
    _fs_btn(v, "🔍 ここで探す", discord.ButtonStyle.primary, lambda i2: i2.response.send_modal(FsFindModal(p, hidden)), row=2)
    _fs_btn(v, "🧭 場所を入れる", discord.ButtonStyle.primary, lambda i2: i2.response.send_modal(FsGotoModal()), row=2)
    _fs_btn(v, "🔀 git の状態", discord.ButtonStyle.secondary, lambda i2: fs_git(i2, p), row=2)

    async def up(i2):
        if await _fs_need_unlock(i2):
            return
        await i2.response.send_modal(FsUploadModal(p))

    async def newdir(i2):
        if await _fs_need_unlock(i2):
            return
        await i2.response.send_modal(FsMkdirModal(p))
    _fs_btn(v, "📤 アップロード", discord.ButtonStyle.success, up, row=3)
    _fs_btn(v, "📁 新しいフォルダ", discord.ButtonStyle.success, newdir, row=3)
    await _fs_reply(ia, text, v, edit=edit)


def _fence(text: str) -> str:
    return "```\n" + text.replace("```", "ˋˋˋ") + "\n```"


async def fs_file(ia, path, page: int = 0, edit: bool = False):
    files = _fs_mod()
    try:
        i = await _fs(files.info, path)
        body, pages = (await _fs(files.read_page, i["path"], page)) if i["text"] else ("", 1)
    except files.FileError as e:
        return await _fs_reply(ia, f"⚠️ {e}", edit=False)
    p = i["path"]
    page = max(0, min(page, pages - 1))
    text = (f"📄 **{files.show(p)}**\n{files.human(i['size'])}・{files.when(i['mtime'])}" + (f"　{page + 1}/{pages}ページ" if i["text"] else "（文字のファイルではありません）")
            + ("\n" + _fence(body) if i["text"] and body else ("\n（空のファイル）" if i["text"] else "")))
    v = discord.ui.View(timeout=900)
    _fs_btn(v, "⬅️ フォルダへ", discord.ButtonStyle.secondary, lambda i2: fs_open(i2, p.parent, 0, False, edit=True), row=0)
    _fs_btn(v, "◀", discord.ButtonStyle.secondary, lambda i2: fs_file(i2, p, page - 1, edit=True), row=0, disabled=page <= 0)
    _fs_btn(v, "▶", discord.ButtonStyle.secondary, lambda i2: fs_file(i2, p, page + 1, edit=True), row=0, disabled=page >= pages - 1)
    _fs_btn(v, "⬇️ ダウンロード", discord.ButtonStyle.primary, lambda i2: fs_download(i2, p), row=0)

    async def edit_(i2):
        if await _fs_need_unlock(i2):
            return
        try:
            cur = await _fs(files.read_all, p)
        except files.FileError as e:
            return await _send(i2, f"⚠️ {e}")
        if len(cur) > files.EDIT_MAX:
            return await _send(i2, f"⚠️ 長いファイル（{len(cur):,}文字）は、ここでは書き換えられません（{files.EDIT_MAX:,}文字まで）。"
                                   "直したものを「📤 置き換え」でアップロードしてください。")
        await i2.response.send_modal(FsEditModal(p, cur))

    async def replace_(i2):
        if await _fs_need_unlock(i2):
            return
        await i2.response.send_modal(FsUploadModal(p.parent, replace_name=p.name))

    async def rename_(i2):
        if await _fs_need_unlock(i2):
            return
        await i2.response.send_modal(FsRenameModal(p))

    async def trash_(i2):
        if await _fs_need_unlock(i2):
            return
        cv = discord.ui.View(timeout=300)
        _fs_btn(cv, "🗑 ごみ箱へ移す", discord.ButtonStyle.danger, lambda i3: fs_do(i3, "ごみ箱へ", files.trash, p), row=0)
        await _send(i2, f"🗑 **{files.show(p)}** をごみ箱（~/catsdaiko-host/trash）へ移しますか？（消しはしません・あとで戻せます）", view=cv)
    _fs_btn(v, "✏️ 書き換え", discord.ButtonStyle.success, edit_, row=1, disabled=not i["text"])
    _fs_btn(v, "📤 置き換え", discord.ButtonStyle.success, replace_, row=1)
    _fs_btn(v, "🏷 名前を変える・移す", discord.ButtonStyle.secondary, rename_, row=1)
    _fs_btn(v, "🗑 ごみ箱へ", discord.ButtonStyle.danger, trash_, row=1)
    await _fs_reply(ia, text, v, edit=edit)


async def fs_download(ia, p):
    files = _fs_mod()
    try:
        path = await _fs(files.for_download, p)
    except files.FileError as e:
        return await _send(ia, f"⚠️ {e}")
    await ia.response.defer(ephemeral=True, thinking=True)
    console.audit(ia.user.id, f"📁 ダウンロード：{files.show(path)}")
    await ia.followup.send(f"⬇️ {files.show(path)}", file=discord.File(str(path), filename=path.name), ephemeral=True)


async def fs_do(ia, label: str, fn, *args):
    """書き換え系をひとつ実行（暗証番号＋6桁を、送るときにももう一度確かめる）して、結果と記録。"""
    files = _fs_mod()
    if not _guard(ia):
        return await ia.response.send_message(DENIED, ephemeral=True)
    if not console.unlocked(ia.client.settings, ia.user.id):
        return await _send(ia, "🔒 暗証番号の有効時間（30分）が切れました。もう一度通してください。", view=unlock_view())
    try:
        msg = await _fs(fn, *args)
    except files.FileError as e:
        return await _send(ia, f"⚠️ {e}")
    console.audit(ia.user.id, f"📁 {label}：{msg[:200]}")
    await _send(ia, "✅ " + msg)


async def fs_git(ia, p):
    files = _fs_mod()
    try:
        text = await _fs(files.git_status, p)
    except files.FileError as e:
        return await _send(ia, f"⚠️ {e}")
    await _send(ia, _fence(text) if text else "ここは git の管理の外です。")


class FsEditModal(discord.ui.Modal, title="ファイルを書き換える"):
    def __init__(self, path, current: str):
        super().__init__()
        self.path = path
        self.body = discord.ui.TextInput(label=str(path.name)[:45], style=discord.TextStyle.paragraph, default=current,
                                         required=False, max_length=4000)
        self.add_item(self.body)

    async def on_submit(self, interaction: discord.Interaction):
        await fs_do(interaction, "書き換え", _fs_mod().write_text, self.path, str(self.body.value or ""))


class FsUploadModal(discord.ui.Modal, title="アップロード"):
    def __init__(self, folder, replace_name: str = ""):
        super().__init__(title=("置き換え：" + replace_name)[:45] if replace_name else "このフォルダにアップロード")
        self.folder, self.replace_name = folder, replace_name
        self.upload = discord.ui.Label(text="ファイル（10MB まで）" + ("・1つ" if replace_name else "・5つまで"),
                                       component=discord.ui.FileUpload(custom_id="fs:up", required=True,
                                                                       max_values=1 if replace_name else 5))
        self.add_item(self.upload)

    async def on_submit(self, interaction: discord.Interaction):
        files = _fs_mod()
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        if not console.unlocked(interaction.client.settings, interaction.user.id):
            return await _send(interaction, "🔒 暗証番号の有効時間（30分）が切れました。もう一度通してください。", view=unlock_view())
        await interaction.response.defer(ephemeral=True, thinking=True)
        out = []
        for att in list(getattr(self.upload.component, "values", None) or []):
            try:
                data = await att.read()
                msg = await _fs(files.save_upload, self.folder, self.replace_name or att.filename, data, bool(self.replace_name))
                console.audit(interaction.user.id, f"📁 アップロード：{msg[:200]}")
                out.append("✅ " + msg)
            except files.FileError as e:
                out.append(f"⚠️ {att.filename}：{e}")
            except discord.HTTPException:
                out.append(f"⚠️ {att.filename}：受け取れませんでした")
        await _send(interaction, "\n".join(out) or "ファイルがありませんでした。")


class FsMkdirModal(discord.ui.Modal, title="新しいフォルダ"):
    name = discord.ui.TextInput(label="フォルダの名前", max_length=200)

    def __init__(self, folder):
        super().__init__()
        self.folder = folder

    async def on_submit(self, interaction: discord.Interaction):
        await fs_do(interaction, "フォルダを作る", _fs_mod().mkdir, self.folder, str(self.name.value))


class FsRenameModal(discord.ui.Modal, title="名前を変える・移す"):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.new = discord.ui.TextInput(label="新しい名前（~/… や a/b なら、そこへ移す）", default=path.name[:200], max_length=400)
        self.add_item(self.new)

    async def on_submit(self, interaction: discord.Interaction):
        await fs_do(interaction, "名前の変更・移動", _fs_mod().rename, self.path, str(self.new.value))


class FsFindModal(discord.ui.Modal, title="名前で探す"):
    q = discord.ui.TextInput(label="名前の一部（* ? も使える）", max_length=100)

    def __init__(self, folder, hidden: bool = False):
        super().__init__()
        self.folder, self.hidden = folder, hidden

    async def on_submit(self, interaction: discord.Interaction):
        files = _fs_mod()
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            hits = await _fs(files.search, self.folder, str(self.q.value), self.hidden)
        except files.FileError as e:
            return await _send(interaction, f"⚠️ {e}")
        if not hits:
            return await _send(interaction, f"🔍 {files.show(self.folder)} の中に「{self.q.value}」は見つかりませんでした。")
        v = discord.ui.View(timeout=900)
        sel = discord.ui.Select(placeholder="開くものを選ぶ", options=[
            discord.SelectOption(label=files.show(h)[-100:], value=str(i)) for i, h in enumerate(hits[:25])])

        async def picked(i2):
            if not _guard(i2):
                return await i2.response.send_message(DENIED, ephemeral=True)
            await fs_open(i2, hits[int(sel.values[0])], 0, self.hidden)
        sel.callback = picked
        v.add_item(sel)
        await _send(interaction, f"🔍 「{self.q.value}」：{len(hits)}件" + ("（多いので最初の25件）" if len(hits) >= files.SEARCH_MAX_HITS else "")
                    + "\n" + "\n".join(files.show(h) for h in hits[:25]), view=v)


class FsGotoModal(discord.ui.Modal, title="場所を入れて開く"):
    path = discord.ui.TextInput(label="場所（例 ~/catsdaiko-host/logs）", default="~/", max_length=400)

    async def on_submit(self, interaction: discord.Interaction):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await fs_open(interaction, str(self.path.value))


class FilesPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🏠 ホーム", "free:adm:files:home", "fs_home", discord.ButtonStyle.primary)
        _btn(self, "🛒 お店のコード", "free:adm:files:repo", "fs_repo", discord.ButtonStyle.primary)
        _btn(self, "📦 データ・ログ", "free:adm:files:host", "fs_host", discord.ButtonStyle.primary)
        _btn(self, "🔍 名前で探す", "free:adm:files:find", "fs_find")
        _btn(self, "🧭 場所を入れる", "free:adm:files:goto", "fs_goto")
        _btn(self, "🗑 ごみ箱", "free:adm:files:trash", "fs_trash", row=1)
        _btn(self, "🔀 git の状態", "free:adm:files:git", "fs_git", row=1)


async def _fs_home(ia):
    await fs_open(ia, "~")


async def _fs_repo(ia):
    await fs_open(ia, "~/ClaudeProjects/catsdaiko5-beta")


async def _fs_host(ia):
    await fs_open(ia, "~/catsdaiko-host")


async def _fs_find(ia):
    await ia.response.send_modal(FsFindModal(_fs_mod().HOME))


async def _fs_goto(ia):
    await ia.response.send_modal(FsGotoModal())


async def _fs_trash(ia):
    files = _fs_mod()
    await asyncio.to_thread(files.TRASH_DIR.mkdir, parents=True, exist_ok=True)
    await fs_open(ia, files.TRASH_DIR)


async def _fs_git_panel(ia):
    await fs_git(ia, _fs_mod().resolve("~/ClaudeProjects/catsdaiko5-beta"))


VIEWS["files"] = FilesPanel
TITLES["files"] = "📁 Mac のファイル"
ACTIONS.update({"fs_home": _fs_home, "fs_repo": _fs_repo, "fs_host": _fs_host, "fs_find": _fs_find, "fs_goto": _fs_goto,
                "fs_trash": _fs_trash, "fs_git": _fs_git_panel})



# ================================================================ 🤝 Muse Bridge（中身は musebridge.py・2026-12-07）
def muse_panel_text(bot) -> str:
    from discord_free import musebridge as M
    on = bool(bot.settings.get("muse_on"))
    free = bool(bot.settings.get("muse_free"))
    ssh_on = bool(bot.settings.get("muse_ssh_on"))
    from discord_free import musessh
    try:
        ssh_run, ssh_keys, ssh_host = all(musessh.running().values()), len(musessh.keys()), musessh.onion()
    except OSError:
        ssh_run, ssh_keys, ssh_host = False, 0, ""
    synced = float(bot.settings.get("muse_synced") or 0)
    try:
        wait = M.waiting_count() if M.ready() else 0
    except OSError:
        wait = 0
    return ("## 🤝 Muse の連絡口（管理者だけ）\n"
            "リモートの AI「Muse」が、非公開リポジトリ `muse-bridge` に置いたお願いを、1分ごとに取り込みます。\n"
            "・見るだけ（状態・ログ・コード・git・テスト・見るだけの操作）は、すぐ実行して結果を返します。\n"
            + ("・🔓 **承認なしモード**：変える操作・Mac のコマンド・反映（deploy）も、承認なしですぐ実行します（やったことはここに流れます）。\n"
               if free else
               "・変える操作・Mac のコマンド・反映（deploy）は、ここに承認カード → ✅ のときだけ（コマンドと反映は暗証番号＋6桁も）。\n")
            + "・台帳のお金・ログイン・遠隔操作は受け付けません。コードの変更は Codex と同じく PR で（マージはあなた）。\n\n"
            + ("🟢 **動いています**" if on else "🔴 **止めています**")
            + ("　🔓 **承認なし**" if free else "")
            + "\n🔑 **SSH の入口**（Muse が直接 Mac に入る）："
            + (("🟢 開いています" if ssh_run else "🟡 開く設定・起動中") if ssh_on else "🔴 閉じています")
            + f"　鍵：{ssh_keys}個"
            + (f"\n-# アドレス：`{ssh_host}`（Tor 経由・鍵がないと入れません）" if ssh_on and ssh_host else "")
            + (f"　最後の取り込み：{time.strftime('%m/%d %H:%M', time.localtime(synced))}" if synced else "")
            + f"　⏳ 承認待ち：**{wait}件**")


class MusePanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "⏯ 動かす／止める", "free:adm:muse:power", "muse_power", discord.ButtonStyle.primary)
        _btn(self, "🔄 今すぐ取り込む", "free:adm:muse:sync", "muse_sync", discord.ButtonStyle.secondary)
        _btn(self, "🔓 承認なしモード 入れる／切る", "free:adm:muse:free", "muse_free", discord.ButtonStyle.danger)
        _btn(self, "🔑 SSH の入口 開く／閉じる", "free:adm:muse:ssh", "muse_ssh", discord.ButtonStyle.danger)
        _btn(self, "🗑 SSH の鍵を全部消す", "free:adm:muse:sshclear", "muse_sshclear", discord.ButtonStyle.secondary)


async def _muse_power(ia):
    on = bool(ia.client.settings.get("muse_on"))
    await _run_op(ia, "muse_power", {"on": "off" if on else "on"})


async def _muse_sync(ia):
    if not ia.client.settings.get("muse_on"):
        return await _send(ia, "🔴 いまは止めています。先に「⏯ 動かす」を。")
    await _thinking(ia)
    n = await ia.client.muse_cycle()
    await _send(ia, f"🔄 取り込みました（お願い {n}件）。")
    await ia.client.refresh_panels({"muse"})


async def _muse_free(ia):
    """承認なしモード（2026-12-08）：切るのはいつでも。入れるのは暗証番号＋6桁を30分以内に通しているときだけ。"""
    from discord_free import opsreg
    if ia.client.settings.get("muse_free"):
        return await _run_op(ia, "muse_free_off")
    if not console.unlocked(ia.client.settings, ia.user.id) or console.locked_minutes(ia.client.settings):
        return await ia.response.send_message("🔒 承認なしモードを入れるには、先に暗証番号（＋iPhone の6桁）が要ります。通したら、もう一度押してください。",
                                              ephemeral=True, view=unlock_view())
    await _run_op(ia, "muse_free_on", ticket=opsreg.grant(ia.user.id, "muse_free_on"))


async def _muse_ssh(ia):
    """SSH の入口（2026-12-08）：閉じるのはいつでも。開くのは暗証番号＋6桁を30分以内に通しているときだけ。"""
    from discord_free import opsreg
    if ia.client.settings.get("muse_ssh_on"):
        return await _run_op(ia, "muse_ssh_off", defer=True)
    if not console.unlocked(ia.client.settings, ia.user.id) or console.locked_minutes(ia.client.settings):
        return await ia.response.send_message("🔒 SSH の入口を開くには、先に暗証番号（＋iPhone の6桁）が要ります。通したら、もう一度押してください。",
                                              ephemeral=True, view=unlock_view())
    await _run_op(ia, "muse_ssh_on", ticket=opsreg.grant(ia.user.id, "muse_ssh_on"), defer=True)


async def _muse_sshclear(ia):
    await _run_op(ia, "muse_ssh_keys_clear")


VIEWS["muse"] = MusePanel
TITLES["muse"] = "🤝 Muse"
ACTIONS.update({"muse_power": _muse_power, "muse_sync": _muse_sync, "muse_free": _muse_free,
                "muse_ssh": _muse_ssh, "muse_sshclear": _muse_sshclear})
