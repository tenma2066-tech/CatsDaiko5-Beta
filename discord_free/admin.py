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
import json
import re
import io
import datetime
import time

import discord

import admin_ops
import qa_bot
from discord_free import core, support

DENIED = "この操作は管理者だけができます。"
TITLES = {"admin_orders": "🧾 注文・売上", "admin_users": "👥 お客さん", "admin_server": "🛡 サーバー",
          "admin_info": "📡 対応状況・システム"}
SHOP_JA = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "ticket": "🎫 チケット", "support": "💝 支援",
           "source": "📦 ソース", "ai": "🤖 AIチャット", "kuji": "🎰 くじ"}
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
        return (head + "チャンネルの書き込み・見え方と、パネルの更新。\nいま：" + ("・".join(on) if on else "どちらもオフ")
                + f"\n認証の方式：**{mode}**" + (f"\n通知チャンネル：<#{nc}>" if nc else "\n通知チャンネル：なし（異常は DM）"))
    if kind == "admin_paypay":
        return head + paypay_summary()
    if kind == "admin_emergency":
        return head + EMERGENCY_TEXT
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
        _btn(self, "🎌 プロスピ作業待ち", "free:adm:psp", "psp_wait", row=1)
        _btn(self, "🎁 リセマラ垢を追加", "free:adm:psp:add", "psp_addstock", discord.ButtonStyle.success, row=2)
        _btn(self, "📦 プロスピ在庫", "free:adm:psp:stock", "psp_stock", row=2)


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


class InfoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🟢 対応可能", "free:admin:st:open", "st_open", discord.ButtonStyle.success, row=0)
        _btn(self, "🟡 遅れます", "free:admin:st:slow", "st_slow", row=0)
        _btn(self, "🔴 対応不可", "free:admin:st:closed", "st_closed", discord.ButtonStyle.danger, row=0)
        _btn(self, "🩺 Kyash・AI・Bot の状態", "free:adm:state", "state", discord.ButtonStyle.primary, row=1)
        _btn(self, "🎫 未読のチケット", "free:adm:tickets", "tickets", discord.ButtonStyle.primary, row=1)
        _btn(self, "📢 お知らせを書く", "free:adm:news:add", "news_add", discord.ButtonStyle.success, row=2)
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
        rows = db.execute(f"SELECT shop, amount FROM history WHERE created >= ? AND state IN ({','.join('?' * len(PAID_STATES))})",
                          (since, *PAID_STATES)).fetchall()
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
        await _thinking(interaction)
        text = await asyncio.to_thread(lookup_text, interaction.client, int(raw))
        await _send(interaction, text, title="🔎 お客さんの状況")


class ResetModal(discord.ui.Modal, title="無料をリセット"):
    uid = discord.ui.TextInput(label="ユーザーID（右クリック／長押し →「IDをコピー」）", max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.uid.value).strip().strip("<@!>")
        if not raw.isdigit():
            return await _send(interaction, "数字のユーザーIDを入れてください。")
        interaction.client.free.store.give_back(int(raw))
        await _send(interaction, f"<@{raw}> の今日の無料をリセットしました。")
        await interaction.client.refresh_panels({"admin_users"})


class BlockModal(discord.ui.Modal, title="ブロック・解除"):
    uid = discord.ui.TextInput(label="ユーザーID", max_length=25)
    action = discord.ui.TextInput(label="「ブロック」か「解除」", max_length=4, default="ブロック")

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.uid.value).strip().strip("<@!>")
        act = str(self.action.value).strip()
        if not raw.isdigit() or act not in ("ブロック", "解除"):
            return await _send(interaction, "ユーザーID（数字）と「ブロック」か「解除」を入れてください。")
        bot, uid = interaction.client, int(raw)
        if act == "ブロック" and uid in bot.cfg.owners:
            return await _send(interaction, "管理者はブロックできません。")
        set_blocked(bot, uid, act == "ブロック")
        await _send(interaction, f"<@{uid}> を{'🚫 ブロックしました（注文・購入・AI のお問い合わせができなくなります。チケットは使えます）' if act == 'ブロック' else '✅ ブロック解除しました'}。")
        await bot.refresh_panels({"admin_users"})


class CouponModal(discord.ui.Modal, title="無料クーポンを発行"):
    days = discord.ui.TextInput(label="有効な日数（1〜365）", max_length=3, default="30")
    note = discord.ui.TextInput(label="メモ（任意・だれに渡すかなど）", required=False, max_length=60)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.days.value).strip()
        if not raw.isdigit() or not 1 <= int(raw) <= 365:
            return await _send(interaction, "日数は 1〜365 の数字で入れてください。")
        await _thinking(interaction)
        G = interaction.client.free.A.paypay_gateway
        code = await asyncio.to_thread(G.coupon_issue_free, int(raw), str(self.note.value or ""))
        await _send(interaction, f"🎁 1回無料クーポン：`{code}`（{raw}日間・1回だけ・金額に関係なく0円）\n"
                                 "お客さんに伝えてください。支払い画面の「🎟 クーポンを使う」で使えます。")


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
            shops = [g for g in core.GAMES if admin_ops.paused_shop(g)]
            shops = [g for g in shops if g != game] if game in shops else shops + [game]
            menus = admin_ops.paused_menus()
            admin_ops.set_paused(shops, menus, admin_ops.paused_message(), known_menus=menus)
            await interaction.response.edit_message(content=pause_text(), view=PauseView())
            await interaction.client.refresh_panels(set(core.GAMES) | {"admin_orders", "admin_info"})
        return cb


def pause_text() -> str:
    return ("**ゲームごとの受付**（止めると、パネルに「⏸ 受付停止中」と出て、新しい注文を受けません。実行中の注文はそのまま進みます）\n"
            + "\n".join(f"{core.GAME_LABELS[g]}：{'⏸ 停止中' if admin_ops.paused_shop(g) else '▶️ 受付中'}" for g in core.GAMES))


# ---------------------------------------------------------------- ボタンの動き
async def _jobs(ia):
    await _send(ia, await asyncio.to_thread(jobs_text, ia.client.free.A), title="📋 実行中・順番待ち")


async def _recent(ia):
    await _send(ia, await asyncio.to_thread(recent_text, ia.client.free.A), title="🧾 最近の注文（新しい順に12件）")


async def _sales(ia):
    await _thinking(ia)
    await _send(ia, await asyncio.to_thread(sales_text, ia.client.free.A.paypay_gateway), title="💰 売上")


async def _pause(ia):
    await _send(ia, pause_text(), view=PauseView())


async def _today(ia):
    users = ia.client.free.store.users_today()
    body = "\n".join(f"・<@{u}>" for u in users[:40]) if users else "まだ誰も使っていません。"
    await _send(ia, body, title=f"📊 今日の無料利用：{len(users)}人（{core.today()}）")


async def _lookup(ia):
    await ia.response.send_modal(LookupModal())


async def _reset(ia):
    await ia.response.send_modal(ResetModal())


async def _coupon(ia):
    await ia.response.send_modal(CouponModal())


async def _block(ia):
    await ia.response.send_modal(BlockModal())


async def _lock(ia):
    if ia.guild is None:
        return await _send(ia, "サーバーの中で操作してください。")
    await _thinking(ia)
    changed, same, failed = await ia.client.lock_public(ia.guild)
    msg = (f"🔒 公開チャンネルを書き込み禁止にしました：**{changed}件**（もともと禁止 {same}件）\n"
           "パネルのボタンはそのまま使えます。これから作る公開チャンネルにも自動で効きます。")
    if failed:
        msg += "\n⚠️ 変えられなかったチャンネル：" + "、".join(f"#{n}" for n in failed[:20])
    await _send(ia, msg)
    await ia.client.refresh_panels({"admin_server"})


async def _gate(ia):
    await _thinking(ia)
    await _send(ia, await ia.client.gate(ia.guild))
    await ia.client.refresh_panels({"admin_server"})


async def _ungate(ia):
    await _thinking(ia)
    await _send(ia, await ia.client.ungate(ia.guild))
    await ia.client.refresh_panels({"admin_server"})


async def _refresh(ia):
    await _thinking(ia)
    n = await ia.client.refresh_panels()
    await _send(ia, f"🔄 パネル {n}枚を最新にしました。")


def _status(key):
    async def run(ia):
        await _thinking(ia)
        n = await ia.client.set_support_status(key)
        await _send(ia, f"対応状況を {support.status_line(key)} にしました（{n}件の表示を更新）。")
    return run


async def _verify_mode(ia):
    await _thinking(ia)
    bot = ia.client
    ext = not bot.settings.get("verify_external", False)
    bot.settings.set("verify_external", ext)
    await bot.refresh_panels({"verify", "admin_server"})
    if ext:
        await _send(ia, "🔁 認証を **ベッドロック** にしました。認証チャンネルの、このBotのパネルは案内と利用規約だけになります。\n"
                        "ベッドロックの `/button_boost` で、付けるロールに **「認証済み」** を選んでください"
                        "（このロールの人だけにチャンネルを見せる設定と、そのままつながります）。")
    else:
        await _send(ia, "🔁 認証を **このBot（4桁の数字）** に戻しました。")


async def _state(ia):
    await _thinking(ia)
    from discord_free import maclink
    text = await asyncio.to_thread(state_text, ia.client)
    await _send(ia, text + "\n" + maclink.status_text(), title="🩺 Kyash・AI・Bot の状態")


ACTIONS = {"jobs": _jobs, "recent": _recent, "sales": _sales, "pause": _pause, "today": _today, "lookup": _lookup,
           "reset": _reset, "coupon": _coupon, "block": _block, "lock": _lock, "gate": _gate, "ungate": _ungate,
           "refresh": _refresh, "st_open": _status("open"), "st_slow": _status("slow"), "st_closed": _status("closed"),
           "state": _state, "verify_mode": _verify_mode}


# ================================================================ 💴 料金・割引（5枚目）
import payments  # noqa: E402

PRICE_GROUPS = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "other": "🎫 チケット・ソース"}
DEFAULT_KYASH_OFF = 20


def price_group(key: str) -> str:
    if key.startswith("tsum_"):
        return "tsum"
    if key.startswith("puni_"):
        return "puni"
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
                      sale, f"🛒 最低購入額：{mn}"])


class PricesView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "📋 料金表", "free:adm:price:list", "price_list", discord.ButtonStyle.primary, row=0)
        _btn(self, "✏️ 料金を変える", "free:adm:price:edit", "price_edit", discord.ButtonStyle.success, row=0)
        _btn(self, "🏷 セール", "free:adm:price:sale", "price_sale", row=1)
        _btn(self, "🛒 最低購入額", "free:adm:price:min", "price_min", row=1)
        _btn(self, "💳 Kyash払いの割引", "free:adm:price:off", "price_off", row=1)
        _btn(self, "🎁 無料のルール", "free:adm:price:free", "price_free", row=2)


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
        from pricing import PRICE_LABELS
        raw = str(self.yen.value).strip().replace(",", "")
        before = self.A.PRICES[self.key]
        try:
            self.A._save_prices({self.key: raw})   # お店の本体と同じ保存（1〜100,000円・prices.json）。次の注文から反映
        except (ValueError, OSError) as exc:
            return await _send(interaction, f"⚠️ {exc}")
        await _send(interaction, f"✏️ 「{PRICE_LABELS.get(self.key, self.key)}」を **{before:,}円 → {self.A.PRICES[self.key]:,}円** にしました。"
                                 "これからの新しい注文から反映されます（作成済みの注文の金額は変わりません）。")
        await interaction.client.refresh_panels({"shop", "admin_prices", "qa"})


class SaleModal(discord.ui.Modal, title="セール"):
    pct = discord.ui.TextInput(label="割引（1〜50 %。0 でセールを終える）", max_length=2, default="10")
    hours = discord.ui.TextInput(label="期間（時間。1〜2160）", max_length=4, default="24")
    shops = discord.ui.TextInput(label="対象（にゃんこ・ツムツム・ぷにぷに）", max_length=30, default="にゃんこ,ツムツム,ぷにぷに")
    label = discord.ui.TextInput(label="セールの名前（任意）", required=False, max_length=40)

    async def on_submit(self, interaction: discord.Interaction):
        names = {"にゃんこ": "nyanko", "ツムツム": "tsum", "ツム": "tsum", "ぷにぷに": "puni", "ぷに": "puni"}
        shops = [v for k, v in names.items() if k in str(self.shops.value)]
        try:
            admin_ops.set_sale(str(self.pct.value).strip(), str(self.hours.value).strip(), shops, str(self.label.value or ""))
        except ValueError as exc:
            return await _send(interaction, f"⚠️ {exc}")
        s = admin_ops.sale()
        await _send(interaction, "🏷 セールを終えました。" if not s else
                    f"🏷 セールを始めました：**{s['pct']}%引き**（{'・'.join(SHOP_JA[x] for x in s['shops'])}）。Kyash で払う注文の金額から割り引きます。")
        await interaction.client.refresh_panels({"admin_prices"})


class MinOrderModal(discord.ui.Modal, title="最低購入額（0 でなし）"):
    def __init__(self):
        super().__init__()
        self.boxes = {}
        for g in core.GAMES:
            box = discord.ui.TextInput(label=f"{core.GAME_LABELS[g]}（円）", max_length=6, default=str(admin_ops.min_order(g)))
            self.add_item(box)
            self.boxes[g] = box

    async def on_submit(self, interaction: discord.Interaction):
        try:
            out = admin_ops.set_min_order({g: str(b.value) for g, b in self.boxes.items()})
        except ValueError as exc:
            return await _send(interaction, f"⚠️ {exc}")
        await _send(interaction, "🛒 最低購入額：" + ("・".join(f"{SHOP_JA[g]} {v:,}円〜" for g, v in out.items() if v) or "なし")
                    + "\n（クーポンを使う前の金額で比べます。無料クーポン・期間チケットの注文は対象外）")
        await interaction.client.refresh_panels({"admin_prices"})


class OffModal(discord.ui.Modal, title="Kyash 払いの割引"):
    def __init__(self):
        super().__init__()
        self.pct = discord.ui.TextInput(label="割引（0〜90 %。0 で割引なし）", max_length=2, default=str(payments.PAYPAY_OFF_PCT))
        self.add_item(self.pct)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.pct.value).strip()
        if not raw.isdigit() or not 0 <= int(raw) <= 90:
            return await _send(interaction, "⚠️ 0〜90 の数字で入れてください。")
        payments.PAYPAY_OFF_PCT = int(raw)
        interaction.client.settings.set("kyash_off_pct", int(raw))
        await _send(interaction, f"💳 Kyash 払いの割引を **{raw}%** にしました。" if int(raw) else "💳 Kyash 払いの割引をなくしました。")
        await interaction.client.refresh_panels({"admin_prices"})


class FreeRuleModal(discord.ui.Modal, title="無料のルール"):
    def __init__(self):
        super().__init__()
        self.yen = discord.ui.TextInput(label="この金額以内の注文を1日1回無料（円。0 でお休み）", max_length=6, default=str(core.FREE_MAX))
        self.add_item(self.yen)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.yen.value).strip().replace(",", "")
        if not raw.isdigit() or not 0 <= int(raw) <= 100000:
            return await _send(interaction, "⚠️ 0〜100,000 の数字で入れてください。")
        core.FREE_MAX = int(raw)
        interaction.client.settings.set("free_max", int(raw))
        await _send(interaction, f"🎁 無料のルールを「{core.free_rule()}」にしました。パネル・利用規約・AI の説明も、この内容に変わります。")
        await interaction.client.refresh_panels(set(core.GAMES) | {"admin_prices", "qa"})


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

    @staticmethod
    def _mk(action, oid):
        async def cb(ia: discord.Interaction):
            if not _guard(ia):
                return await ia.response.send_message(DENIED, ephemeral=True)
            await ia.response.defer(ephemeral=True, thinking=True)
            msg = await asyncio.to_thread(_do_order, ia.client, action, oid)
            await ia.followup.send(msg, embed=_order_embed(ia.client, oid), view=OrderActionsView(ia.client, oid), ephemeral=True)
            await ia.client.refresh_panels({"admin_orders"})
        return cb


async def _order(ia):
    await _send(ia, "操作する注文を選んでください。", view=OrderPickView(ia.client))


ACTIONS["order"] = _order


# ================================================================ 🟥 PayPay（6枚目）：請求リンク方式・Mac から直接通信
import paypay_gateway  # noqa: E402


def _ago(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, core.JST).strftime("%m/%d %H:%M") if ts else "—"


def paypay_summary() -> str:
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
    low = f"\n🔻 PayPay の最低額：**{core.PAYPAY_MIN:,}円**（これ未満の注文は Kyash だけ）" if core.PAYPAY_MIN > 0 else "\n🔻 PayPay の最低額：なし"
    return "\n".join([conn, recv]) + low + note + "\n残高・取引は Mac から直接 PayPay に問い合わせます（お金は動きません）。"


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
        _btn(self, "🔻 PayPayの最低額", "free:adm:pp:min", "pp_min", row=2)
        _btn(self, "✅ 受付をオン", "free:adm:pp:on", "pp_on", discord.ButtonStyle.success, row=2)
        _btn(self, "⛔ 受付をオフ", "free:adm:pp:off", "pp_off", discord.ButtonStyle.danger, row=2)


async def _pp_bal(ia):
    await _thinking(ia)
    r = await paypay_gateway.mobile_balance_detail()
    if not r.get("ok") or r.get("balance") is None:
        return await _send(ia, f"⚠️ 残高を読めませんでした：{r.get('reason') or '項目が見つかりません'}")
    await _send(ia, balance_text(r), title="💴 PayPay の残高")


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
    await _thinking(ia)
    await _send(ia, await asyncio.to_thread(paypay_recent_text), title="📜 PayPay 最近の取引（新しい順）")


async def _pp_check(ia):
    await _thinking(ia)
    r = await paypay_gateway.mobile_verify()
    bal = f"（残高 {r['balance']:,}円）" if r.get("balance") is not None else ""
    await _send(ia, f"🔌 接続できています{bal}。" if r.get("ok") else f"⚠️ 接続できません：{r.get('reason')}")
    await ia.client.refresh_panels({"admin_paypay"})


def _set_paypay(on: bool) -> None:
    payments.set_switches({**payments.switches(), "paypay": on}, paypay_billing_on=on)


async def _pp_on(ia):
    await _thinking(ia)
    r = await paypay_gateway.mobile_verify()   # オンにする前に、本当に使えるか確かめる
    if not r.get("ok"):
        return await _send(ia, f"⚠️ PayPay に接続できないので、オンにしませんでした：{r.get('reason')}")
    await asyncio.to_thread(_set_paypay, True)
    await _send(ia, "✅ PayPay の受付をオンにしました。支払い画面に「🟥 PayPayで支払う」が出ます。")
    await ia.client.refresh_panels(set(core.GAMES) | {"admin_paypay", "admin_prices", "shop"})


async def _pp_off(ia):
    await _thinking(ia)
    await asyncio.to_thread(_set_paypay, False)
    await _send(ia, "⛔ PayPay の受付をオフにしました（受け付け済みの注文はそのまま処理します）。")
    await ia.client.refresh_panels(set(core.GAMES) | {"admin_paypay", "admin_prices", "shop"})


class FindTxnModal(discord.ui.Modal, title="取引番号で照合"):
    txn = discord.ui.TextInput(label="取引番号", min_length=6, max_length=80)
    yen = discord.ui.TextInput(label="金額（円）", max_length=7)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        raw = str(self.yen.value).replace(",", "").strip()
        if not raw.isdigit():
            return await _send(interaction, "⚠️ 金額は数字で入れてください。")
        try:
            r = await paypay_gateway.verify_by_history(str(self.txn.value), int(raw))
        except paypay_gateway.PayPayError as exc:   # 通信の失敗・接続切れ
            return await _send(interaction, f"⚠️ {exc.message}")
        await _send(interaction, "✅ 取引履歴にあります（金額も一致・受け取り済み）。" if r.get("verified")
                    else f"❌ 照合できませんでした：{r.get('reason')}")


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
        await interaction.response.defer(ephemeral=True, thinking=True)
        flow = paypay_login.FLOW
        if not flow.start(paypay_login.clean_phone(str(self.phone.value)), str(self.password.value)):
            wait = flow.locked_minutes()
            if wait:
                return await _send(interaction, f"⚠️ パスワード違いが続いたので、あと約{wait}分は試せません"
                                                "（PayPay のアカウントがロックされないようにするためです）。")
            return await _send(interaction, "⏳ いまログインの途中です。SMS のリンクを入れるか、「やめる」を押してからやり直してください。",
                               view=SmsView() if flow.state == "sms" else discord.utils.MISSING)
        await _login_result(interaction, await paypay_login.FLOW.wait(150))


class SmsModal(discord.ui.Modal, title="SMS のリンク"):
    link = discord.ui.TextInput(label="SMS に届いたリンク（まるごと貼る）", style=discord.TextStyle.paragraph, max_length=600)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = str(self.link.value).strip()
        if not paypay_login.link_ok(text):
            return await _send(interaction, "⚠️ SMS のリンクの形ではないようです。数字のコードではなく、**リンクをまるごと**貼ってください。",
                               view=SmsView())
        if not paypay_login.FLOW.give(text):
            return await _send(interaction, "⚠️ 期限が切れました。「🔑 PayPayに接続（ログイン）」からやり直してください。")
        await _login_result(interaction, await paypay_login.FLOW.wait(120))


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
        paypay_login.FLOW.cancel()
        await interaction.response.edit_message(content="ログインをやめました。やり直すときは「🔑 PayPayに接続（ログイン）」から。", view=None)


async def _pp_login(ia):
    flow = paypay_login.FLOW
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
TITLES["admin_paypay"] = "🟥 PayPay"
VIEWS["admin_paypay"] = PayPayView
ACTIONS.update({"pp_bal": _pp_bal, "pp_hist": _pp_hist, "pp_check": _pp_check, "pp_on": _pp_on, "pp_off": _pp_off,
                "pp_find": _pp_find})


# ---- 🧪 請求リンクを作ってみる（お客さんに出るのと同じリンク。だれも払わなければお金は動かない）
class TryLinkModal(discord.ui.Modal, title="請求リンクを作ってみる"):
    yen = discord.ui.TextInput(label="金額（円・1〜100,000）", max_length=7, default="1")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        n, err = core.parse_value(str(self.yen.value), 1, 100000)
        if err:
            return await _send(interaction, f"⚠️ 金額は {err}")
        try:
            res = await paypay_gateway.create_billing_link(n)
        except paypay_gateway.PayPayError as exc:
            return await _send(interaction, f"⚠️ 作れませんでした：{exc.message[:500]}")
        await _send(interaction, f"🧪 **{n:,}円**の請求リンクを作りました（お客さんに出るものと同じ形です）。\n{res['link']}\n"
                                 "開くと PayPay の支払い画面になります。払うと、本当にお店に入金されます（「📜 最近の取引」に出ます）。\n"
                                 "試すだけなら、払わずに閉じてください（お金は動きません）。")


async def _pp_try(ia):
    await ia.response.send_modal(TryLinkModal())


# ---- 🧹 管理パネルを並べ直す
async def _tidy(ia):
    await _thinking(ia)
    n = await ia.client.tidy_admin(ia.channel)
    await _send(ia, f"🧹 管理パネル {n}枚を、決まった順番で並べ直しました（"
                    + "／".join(TITLES[k] for k in core.ADMIN_KINDS) + "）。")


# ---- 📢 お知らせ
class NewsModal(discord.ui.Modal, title="お知らせを書く"):
    head = discord.ui.TextInput(label="見出し（例：年末年始の対応について）", max_length=80)
    text = discord.ui.TextInput(label="本文", style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot = interaction.client
        bot.settings.set("news", support.news_add(bot.settings.get("news") or [], str(self.head.value), str(self.text.value)))
        n = await bot.refresh_panels({"news"})
        pinged = await bot.news_ping(str(self.head.value)) if n else 0
        await _send(interaction, ("📢 お知らせを載せて、全員に通知しました（@everyone）。" if pinged
                                  else "📢 お知らせを載せました（⚠️ 通知は送れませんでした。ボットに「@everyone にメンション」の権限が要ります）。") if n else
                    "📢 お知らせを保存しました。まだお知らせパネルがありません。載せたいチャンネルで `/news-setup` を1回だけ実行してください。")


class NewsDeleteView(discord.ui.View):
    def __init__(self, items):
        super().__init__(timeout=600)
        sel = discord.ui.Select(placeholder="消すお知らせを選ぶ", options=[
            discord.SelectOption(label=(x.get("title") or "お知らせ")[:100], description=(x.get("body") or "")[:100], value=str(i))
            for i, x in enumerate(items[:25])])

        async def cb(ia: discord.Interaction):
            await ia.response.defer(ephemeral=True, thinking=True)
            cur = list(ia.client.settings.get("news") or [])
            idx = int(sel.values[0])
            if idx < len(cur) and cur[idx].get("at") == items[idx].get("at"):   # 開いた後に並びが変わっていたら消さない
                gone = cur.pop(idx)
                ia.client.settings.set("news", cur)
                await ia.client.refresh_panels({"news"})
                return await _send(ia, f"🗑 「{gone.get('title')}」を消しました。")
            await _send(ia, "⚠️ お知らせが変わっていました。もう一度「🗑 お知らせを消す」から選んでください。")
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
    bot = ia.client
    unread = support.unread_for_staff(bot.settings.get("ticket_unread") or {})
    open_ids = bot.tickets.ids()
    rows = [f"📩 <#{cid}>　未読 **{n}件**" for cid, n in sorted(unread.items(), key=lambda x: -x[1]) if cid in open_ids]
    rest = len(open_ids) - len(rows)
    await _send(ia, ("\n".join(rows) or "未読のチケットはありません。") + f"\n\n開いているチケット：{len(open_ids)}件（うち既読 {rest}件）",
                title="🎫 未読のチケット")


ACTIONS["tickets"] = _tickets


# ---- 🔻 PayPay の最低額（これ未満の注文には PayPay のボタンを出さない。Kyash はそのまま使える）
class PayPayMinModal(discord.ui.Modal, title="PayPay の最低額"):
    def __init__(self):
        super().__init__()
        self.yen = discord.ui.TextInput(label="この金額以上の注文だけ PayPay で払える（円。0 でなし）", max_length=7,
                                        default=str(core.PAYPAY_MIN))
        self.add_item(self.yen)

    async def on_submit(self, interaction: discord.Interaction):
        n, err = core.parse_value(str(self.yen.value), 0, 1000000)
        if err:
            return await _send(interaction, f"⚠️ 金額は {err}")
        core.PAYPAY_MIN = n
        interaction.client.settings.set("paypay_min", n)
        await _send(interaction, f"🔻 PayPay の最低額を **{n:,}円** にしました。{n:,}円未満の注文は Kyash だけになります。" if n
                    else "🔻 PayPay の最低額をなくしました（どの金額でも PayPay で払えます）。")
        await interaction.client.refresh_panels(set(core.GAMES) | {"admin_paypay"})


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


# ---- 📈 日報・🤖 AIの原価・🎰 くじの履歴・🛟 安全に再起動（2026-12-01）
async def _report(ia):
    await _thinking(ia)
    await _send(ia, await asyncio.to_thread(ia.client.report_now), title=f"📈 きょうの日報（{core.today()}・いままで）")


async def _aicost(ia):
    await _send(ia, ia.client.ai_store.cost_text(7) + "\n-# 原価は Anthropic の料金表から計算した目安（1ドル＝AI_USD_JPY 円・既定155円）。",
                title="🤖 AIチャットの原価（7日間）")


async def _kujihist(ia):
    await _thinking(ia)
    from discord_free import ops
    rows = await asyncio.to_thread(ia.client.free.recent_orders, None, 500)
    await _send(ia, ops.kuji_history_text(rows), title="🎰 くじの履歴（新しい20件）")


async def _safe_restart(ia):
    await _thinking(ia)
    msg = await ia.client.request_restart(f"<@{ia.user.id}>")
    await _send(ia, "🛟 再起動を予約しました。" + msg + "\n待っているあいだ、新しい実行は始めません（お客さんには「数分で続きます」と出ます）。")


async def _cancel_restart(ia):
    ia.client.cancel_restart()
    await _send(ia, "✖ 再起動の予約をやめました。新しい実行の受付も元に戻しました。")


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
    await _send(ia, "\n".join(out[:15]) + "\n-# 🔑 引き継ぎ情報・▶️ 開始をDM・✅ 完了（お客さんに完了DM＋情報を消す）。",
                title="🎌 プロスピ作業待ち", view=v)


def psp_start_button(ref: str) -> discord.ui.Button:
    """作業待ちの注文で、お客さんに「開始しました」の定型DMを送る（手作業の代行のとき）。"""
    b = discord.ui.Button(label="▶️ 開始をDM", style=discord.ButtonStyle.primary)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        from discord_free import psp as P
        c = await asyncio.to_thread(ia.client.psp_creds.get, ref)
        if not c:
            return await ia.response.send_message("この注文は見つかりません（完了済みかもしれません）。", ephemeral=True)
        sent = await ia.client.dm(int(c["uid"]), P.started_text(c.get("product", ""), int(c.get("laps") or 0)))
        await ia.response.send_message("▶️ お客さんに開始の連絡を送りました。" if sent
                                       else "⚠️ お客さんがDMを閉じているため、連絡を送れませんでした。", ephemeral=True)
    b.callback = cb
    return b


def psp_done_button(ref: str) -> discord.ui.Button:
    b = discord.ui.Button(label="✅ 完了にする", style=discord.ButtonStyle.success)

    async def cb(ia):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        from discord_free import psp as P
        c = await asyncio.to_thread(ia.client.psp_creds.get, ref)   # 情報を消す前に、お客さんへ完了を知らせる
        sent = False
        if c:
            sent = await ia.client.dm(int(c["uid"]), P.done_text(c.get("product", ""), int(c.get("laps") or 0)))
        await asyncio.to_thread(ia.client.psp_creds.forget, ref)
        tail = ("お客さんに完了DMを送りました。" if sent
                else "（お客さんがDMを閉じているため、完了DMは届いていません。）" if c else "")
        await ia.response.send_message("✅ 完了にしました。預かっていた引き継ぎ情報を消しました。" + tail, ephemeral=True)
    b.callback = cb
    return b


async def _psp_addstock(ia):
    await ia.response.send_modal(PspStockModal())


async def _psp_stock(ia):
    await _thinking(ia)
    from discord_free import psp as P
    items = await asyncio.to_thread(ia.client.psp_stock.items)
    await _send(ia, P.stock_summary(items), title="📦 プロスピ 初期アカウント在庫")


class PspStockModal(discord.ui.Modal, title="リセマラ垢を在庫に追加"):
    rank = discord.ui.TextInput(label="ランク・内容（例：Sランク○○所持）", max_length=40)
    price = discord.ui.TextInput(label="値段（円）", max_length=6)
    note = discord.ui.TextInput(label="メモ（任意・お客さんにも見えます）", required=False, max_length=120)
    trans_cd = discord.ui.TextInput(label="引き継ぎコード（英数字8文字）", min_length=8, max_length=8)
    password = discord.ui.TextInput(label="引き継ぎパスワード", max_length=64)

    async def on_submit(self, interaction: discord.Interaction):
        from discord_free import psp as P
        raw = str(self.price.value).replace(",", "").strip()
        if not raw.isdigit() or not (1 <= int(raw) <= P.ACCT_MAX_PRICE):
            return await _send(interaction, f"⚠️ 値段は 1〜{P.ACCT_MAX_PRICE:,} の数字で入れてください。")
        if not P.TRANS_CD_RE.match(str(self.trans_cd.value).strip()):
            return await _send(interaction, "⚠️ 引き継ぎコードは英数字8文字です。")
        await asyncio.to_thread(interaction.client.psp_stock.add, str(self.rank.value).strip(),
                                str(self.note.value).strip(), int(raw), str(self.trans_cd.value).strip(),
                                str(self.password.value))
        await _send(interaction, f"✅ 在庫に追加しました：**{str(self.rank.value).strip() or '垢'}**（{int(raw):,}円）。"
                                 "パネルの「🎁 初期アカウント」からお客さんが買えます。")


ACTIONS.update({"report": _report, "aicost": _aicost, "kujihist": _kujihist, "safe_restart": _safe_restart,
                "cancel_restart": _cancel_restart, "force_restart": _force_restart, "psp_wait": _psp_wait,
                "psp_addstock": _psp_addstock, "psp_stock": _psp_stock})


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
    await _thinking(ia)
    from discord_free import machealth
    found = await ia.client.mac_check()                 # 押したときに測り直す
    paused = bool(ia.client.settings.get("health_paused"))
    await _send(ia, machealth.report(ia.client.health, found, paused), title="🖥 Mac の状態")


TITLES["admin_emergency"] = "🛟 緊急用"
VIEWS["admin_emergency"] = EmergencyView
ACTIONS.update({"emg_status": _emg_status, "emg_notice": _news_add, "emg_red": _status("closed"), "emg_tickets": _tickets,
                "emg_health": _emg_health, "emg_menu": _emg_menu})


# ================================================================ 🖥 遠隔操作（8枚目）：Mac をボタンと自由なコマンドで操作する（console.py の決まりで守る）
from discord_free import console  # noqa: E402


def console_panel_text(bot) -> str:
    pin = ("✅ 暗証番号＋📱 iPhone の6桁（二段構え）" if console.totp_on(bot.settings)
           else "✅ 暗証番号だけ（「🔑」から iPhone の6桁を足せます）" if console.pin_set(bot.settings)
           else "⚠️ まだ（先に「🔑 暗証番号」）")
    live = bot.console_live()
    typing = "このチャンネルにそのまま打つ" if bot.content_intent else "画面の「⌨️ 入力」から入れる"
    return ("## 🖥 Mac の遠隔操作\n"
            + ("🟢 **コンソールが開いています**（下の画面のボタンで操作）\n" if live else "⚪ コンソールは閉じています\n")
            + "**使い方**\n"
            "1️⃣「▶️ 開く」→ 暗証番号\n"
            f"2️⃣ {typing}（python や質問してくるプログラムにも答えられます）\n"
            "3️⃣ 画面の下のボタン：⛔ 止める（Ctrl+C）・↩️ Enter・📄 全部の出力・⏹ 閉じる\n"
            "よく使う操作（ログ・ディスク・再起動など）は「🧰 操作メニュー」から選ぶだけ。\n"
            f"-# 守り：{pin}・15分さわらないと自動で閉じる・sudo も使える（パスワードを聞かれたら、打った1行はすぐ消して記録しない）・操作は全部記録"
            "・iPhone の自動変換（“ ” や — など）は自動で戻します")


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


class ScreenView(discord.ui.View):
    """コンソールの画面のすぐ下に出すボタン（出力を見ながら押せる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "⛔ 止める", "free:adm:con:ctrlc", "con_ctrlc", discord.ButtonStyle.danger, row=0)
        _btn(self, "↩️ Enter", "free:adm:con:enter", "con_enter", row=0)
        _btn(self, "⌨️ 入力", "free:adm:con:input", "con_input", discord.ButtonStyle.primary, row=0)
        _btn(self, "🔐 パスワード", "free:adm:con:pw", "con_pw", row=1)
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
    console.audit(ia.user.id, what)
    await ia.client.notify(f"🖥 **遠隔操作**（<@{ia.user.id}>）：`{what[:300]}`")


async def _con_run(ia, label: str, cmd: str) -> None:
    """実行して結果を見せる（interaction は defer 済みであること）。"""
    await _con_record(ia, label if label != cmd else cmd)
    code, out = await console.run_shell(cmd)
    head = "✅" if code == 0 else "⚠️" if code is not None else "⏱"
    await _send(ia, f"{head} **{label[:80]}**（終了コード {code if code is not None else '打ち切り'}）\n```\n{console.clip(out)}\n```")


def _fixed(key: str):
    label, cmd, guarded = console.FIXED[key]

    async def run(ia):
        if guarded:
            return await ia.response.send_modal(PinModal(key, ia.client.settings))
        await _thinking(ia)
        await _con_run(ia, label, cmd)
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
        label, cmd, _g = console.FIXED[self.key]
        await _send(interaction, f"⚠️ **{label}** を実行します。よろしいですか？", view=ConfirmRun(label, cmd, self.key))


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
        c = str(self.cmd.value).strip()
        await _send(interaction, f"⚠️ 次のコマンドを実行します。よろしいですか？\n```\n{c[:1500]}\n```", view=ConfirmRun(c, c, ""))


async def _con_fail(ia, why: str) -> None:
    await _send(ia, f"⛔ {why}")
    if console.locked_minutes(ia.client.settings):
        await ia.client.alert("console_lock", f"🚨 **遠隔操作の暗証番号が続けてまちがえられたので、1時間ロックしました**（<@{ia.user.id}>）。"
                                              "心当たりがなければ、Discord のパスワードを変えてください。", every=0)


class ConfirmRun(discord.ui.View):
    """「本当に実行しますか？」。押せるのは、確認を出した本人だけ（5分で無効）。"""

    def __init__(self, label: str, cmd: str, key: str):
        super().__init__(timeout=300)
        self.label, self.cmd, self.key = label, cmd, key

    @discord.ui.button(label="実行する", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, _b):
        if not _guard(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await interaction.response.edit_message(content=f"▶️ 実行します：{self.label[:200]}", view=None)
        if self.key in console.DETACHED:   # ボット・Mac の再起動：実行中の注文が終わるのを待ってから（すぐには止めない）
            await _con_record(interaction, self.label + "（予約）")
            msg = await interaction.client.request_restart(f"<@{interaction.user.id}>", "mac" if self.key == "reboot" else "bot")
            await interaction.followup.send(f"🛟 **{self.label}** を予約しました。{msg}\n"
                                            "待っているあいだ、新しい実行は始めません。やめるときは管理パネル「✖ 再起動の予約をやめる」。",
                                            ephemeral=True)
            return
        await _con_run(interaction, self.label, self.cmd)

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
        await interaction.client.console_open(interaction)


class InputModal(discord.ui.Modal, title="コンソールに入力"):
    text = discord.ui.TextInput(label="入力（複数行は1行ずつ送る。^C・^D も使える）", style=discord.TextStyle.paragraph, max_length=1500)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.console_input(interaction, str(self.text.value))


async def _con_open(ia):
    if not console.pin_set(ia.client.settings):
        return await _send(ia, "⚠️ 先に「🔑 暗証番号を決める」を押してください。")
    if ia.client.console_live():
        return await _send(ia, "🟢 もう開いています。このチャンネルに打つか「⌨️ 入力」からどうぞ。")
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
        return await _send(ia, "⚠️ メッセージを消す権限がありません（このチャンネルで `/console-setup` をもう一度打つと直ります）。")
    console.audit(ia.user.id, f"チャンネルを片付け（{len(gone)}件）")
    await _send(ia, f"🧹 {len(gone)}件のメッセージを消しました（パネルと、開いているコンソールの画面は残しています）。")


async def _con_menu(ia):
    await _send(ia, "🧰 **操作メニュー**（選ぶだけ）", view=OpsMenu())


async def _con_full(ia):
    await _thinking(ia)
    text = ia.client.screen.transcript or "（まだ出力はありません）"
    await _send(ia, "📄 このコンソールの全部の出力です（最後の約40万文字まで）。",
                file=discord.File(io.BytesIO(text.encode()), "console.txt"))


async def _con_close(ia):
    await _thinking(ia)
    await ia.client.console_close("管理者が閉じました")
    await _send(ia, "⏹ コンソールを閉じました。")


ACTIONS.update({f"con_{k}": _fixed(k) for k in console.FIXED})
ACTIONS.update({"con_cmd": _con_cmd, "con_pin": _con_pin, "con_open": _con_open, "con_input": _con_input,
                "con_ctrlc": _con_ctrlc, "con_close": _con_close, "con_enter": _con_enter, "con_menu": _con_menu,
                "con_full": _con_full, "con_pw": _con_pw, "con_clean": _con_clean})


# ================================================================ 💸 PayPay の操作（iPhone でログインせずに済むように。ppops.py）
from discord_free import ppops  # noqa: E402


async def _pp_tell(ia, text: str) -> None:
    """お金が動いた・動かそうとしたことを、監査ログ・通知チャンネル・管理者の DM に残す。"""
    console.audit(ia.user.id, "PayPay：" + text[:200])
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
        scan_lbl = "💠 支払いリンクで払う" + ("（🧪確認だけ）" if sc["on"] and sc["dry"] else "" if sc["on"] else "（⛔オフ）")
        for label, fn, style, row in (("💸 送金リンクを作る（返金など）", self._link, discord.ButtonStyle.primary, 0),
                                      ("👤 PayPay ID に送金", self._send, discord.ButtonStyle.primary, 0),
                                      ("🏦 出金（PayPay銀行）", self._payout, discord.ButtonStyle.primary, 1),
                                      ("↩️ 送金リンクを取り消す", self._cancel, discord.ButtonStyle.secondary, 1),
                                      ("📥 もらったリンクを受け取る", self._accept, discord.ButtonStyle.success, 2),
                                      ("🧾 明細", self._history, discord.ButtonStyle.secondary, 2),
                                      (f"⚙️ 上限（1回{lim['once']:,}円・1日{lim['day']:,}円）", self._limits, discord.ButtonStyle.secondary, 3),
                                      ("🔀 支払いリンクの設定", self._scan_cfg, discord.ButtonStyle.secondary, 3),
                                      (scan_lbl, self._scan, discord.ButtonStyle.danger, 4)):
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

    async def _accept(self, ia):
        await ia.response.send_modal(LinkModal("accept"))

    async def _history(self, ia):
        await _thinking(ia)
        try:
            rows = await ppops.history(3)
        except ppops.OpError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        v = discord.ui.View(timeout=900)
        b = discord.ui.Button(label="🔎 取引番号で詳しく見る", style=discord.ButtonStyle.primary)

        async def detail(i2):
            await i2.response.send_modal(DetailModal(rows))
        b.callback = detail
        v.add_item(b)
        await _send(ia, ppops.history_text(rows, 15) + f"\n\n（最近の{len(rows)}件。全部は添付の CSV）", title="🧾 PayPay の明細",
                    view=v, file=discord.File(io.BytesIO(ppops.history_csv(rows)), "paypay_meisai.csv"))

    async def _limits(self, ia):
        await self._money(ia, LimitModal(self.settings))

    async def _scan(self, ia):
        await self._money(ia, ScanModal(self.settings))

    async def _scan_cfg(self, ia):
        await _send(ia, scan_cfg_text(self.settings), title="🔀 支払いリンクの設定", view=ScanCfgView(self.settings))


class MoneyModal(AuthModal):
    """金額（＋相手）と二段構え。kind：link（送金リンク）・send（直接送金）・payout（出金）。"""
    TITLES = {"link": "送金リンクを作る", "send": "PayPay ID に送金", "payout": "出金（PayPay銀行）"}

    def __init__(self, kind: str, settings):
        super().__init__(self.TITLES[kind], settings)
        self.kind = kind
        self.yen = discord.ui.TextInput(label="金額（円）", max_length=7)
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
        await _send(interaction, "⚠️ " + text + "\nよろしいですか？", view=MoneyConfirm(self.kind, n, target))


class MoneyConfirm(discord.ui.View):
    def __init__(self, kind: str, yen: int, target: dict):
        super().__init__(timeout=180)
        self.kind, self.yen, self.target = kind, yen, target

    @discord.ui.button(label="実行する", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 実行しています…", view=None)
        st = ia.client.settings
        over = ppops.check_limit(st, self.yen)          # 確認のあいだに別の操作があった場合に備えて、もう一度
        if over:
            return await ia.followup.send(f"⛔ {over}", ephemeral=True)
        try:
            if self.kind == "link":
                r = await ppops.link_create(self.yen, self.target.get("passcode", ""))
                ppops.record_spend(st, "link", self.yen, order_id=r.get("order_id", ""))
                await ia.followup.send(f"✅ **{self.yen:,}円**の送金リンクを作りました。相手に送ってください：\n{r['link']}"
                                       + ("\n（パスコードは別に伝えてください）" if self.target.get("passcode") else "")
                                       + "\n受け取られなければ、「↩️ 送金リンクを取り消す」で戻せます。", ephemeral=True)
                await _pp_tell(ia, f"送金リンクを作成 {self.yen:,}円")
            elif self.kind == "send":
                await ppops.send_money(self.target["external_id"], self.yen)
                ppops.record_spend(st, "send", self.yen)
                await ia.followup.send(f"✅ {self.target['name']} に **{self.yen:,}円** を送金しました。", ephemeral=True)
                await _pp_tell(ia, f"{self.target['name']}（{self.target['term']}）に送金 {self.yen:,}円")
            else:
                await ppops.payout(self.target["id"], self.yen)
                ppops.record_spend(st, "payout", self.yen)
                await ia.followup.send(f"✅ {self.target['bank']} に **{self.yen:,}円** を出金しました（反映まで時間がかかることがあります）。",
                                       ephemeral=True)
                await _pp_tell(ia, f"{self.target['bank']} に出金 {self.yen:,}円")
        except ppops.OpError as exc:
            if exc.unsure:   # 通っているかもしれない → 今日の合計には数えておく（上限を超えて二重に出ないように）
                ppops.record_spend(st, self.kind, self.yen)
            await ia.followup.send(f"⚠️ {exc.message}", ephemeral=True)
            await _pp_tell(ia, f"{'結果不明' if exc.unsure else '失敗'}（{self.kind} {self.yen:,}円）：{exc.message[:120]}")

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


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
        try:
            if self.kind == "cancel":
                info = await ppops.link_cancel(self.url)
                if isinstance(info["amount"], int):
                    ppops.undo_spend(ia.client.settings, "link", info["amount"], info.get("order_id", ""))
                await ia.followup.send("✅ 送金リンクを取り消しました（お金はお店の残高に戻ります）。", ephemeral=True)
                await _pp_tell(ia, f"送金リンクを取り消し {info['amount']}円")
            else:
                r = await ppops.link_accept(self.url, self.passcode)
                await ia.followup.send(f"✅ {r['sender'] or '相手'} からの **{r['amount']:,}円** を受け取りました。", ephemeral=True)
                await _pp_tell(ia, f"送金リンクを受け取り {r['amount']:,}円（{r['sender']}）")
        except ppops.OpError as exc:
            await ia.followup.send(f"⚠️ {exc.message}", ephemeral=True)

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


class LimitModal(AuthModal):
    def __init__(self, settings):
        super().__init__("上限を変える", settings)
        lim = ppops.limits(settings)
        self.once = discord.ui.TextInput(label="1回の上限（円）", max_length=7, default=str(lim["once"]))
        self.day = discord.ui.TextInput(label="1日の上限（円）", max_length=7, default=str(lim["day"]))
        self.add_item(self.once)
        self.add_item(self.day)

    async def on_submit(self, ia: discord.Interaction):
        a, e1 = core.parse_value(str(self.once.value), 1, 1_000_000)
        b, e2 = core.parse_value(str(self.day.value), 1, 1_000_000)
        if e1 or e2 or a > b:
            return await _send(ia, "⚠️ 1〜1,000,000 の数字で、1回の上限は1日の上限以下にしてください。")
        ok, why = self.auth(ia)
        if not ok:
            return await _con_fail(ia, why)
        ia.client.settings.set("pp_limits", {"once": a, "day": b})
        await _send(ia, f"⚙️ 上限を 1回 {a:,}円・1日 {b:,}円 にしました。")
        await _pp_tell(ia, f"上限を変更（1回 {a:,}円・1日 {b:,}円）")


async def _pp_ops(ia):
    await _send(ia, "💸 **PayPay の操作**（iPhone でログインせずに済むように）\n"
                    "お金が出ていく操作（送金リンク・送金・出金）は、毎回 暗証番号＋iPhone の6桁 と確認が要ります。上限つき。",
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
        ppops.set_scan(ia.client.settings, on=on, dry=dry)
        await _pp_tell(ia, "支払いリンクの設定：" + msg)
        await ia.response.edit_message(content=None, embed=discord.Embed(
            title="🔀 支払いリンクの設定", description=scan_cfg_text(ia.client.settings), color=0x5865F2),
            view=ScanCfgView(ia.client.settings))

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
        self.url = discord.ui.TextInput(label="支払いリンク（…webcashier?code=… か QR の URL）",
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
                                   "`…webcashier?code=https://qr.paypay.ne.jp/…` の形・その QR の URL・購入後に飛ぶリンクのどれかを貼ってください。")
        ok, why = self.auth(ia)
        if not ok:
            return await _con_fail(ia, why)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            info = await ppops.scan_info(text)
        except ppops.OpError as exc:
            return await _send(ia, f"⚠️ {exc.message}")
        over = ppops.scan_guard(st, int(info["amount"]))
        if over:
            return await _send(ia, f"⛔ {over}")
        try:   # 中身を Mac のログに残す（リポジトリ外。支払いが断られたとき、何が違うかを確かめる材料）
            print("pp scan info:", json.dumps(info.pop("raw", None), ensure_ascii=False)[:6000], flush=True)
        except Exception:  # noqa: BLE001
            pass
        try:   # 残高が足りるかを、払う前に見せる（読めなくても先へ進める）
            bal = await paypay_gateway.mobile_balance_detail()
            if bal.get("ok") and isinstance(bal.get("balance"), int):
                info["balance"] = bal["balance"]
        except Exception:  # noqa: BLE001
            pass
        if ppops.scan(st)["dry"]:
            body = ppops.scan_detail_text(info, header="🧪 **確認だけモードです（まだ払っていません）**")
            return await _send(ia, body + "\n\nこの内容で良ければ「🔀 支払いリンクの設定」で「本番」にして、もう一度どうぞ。",
                               title="🧪 支払いリンクの中身（確認だけ）")
        body = ppops.scan_detail_text(info, header="⚠️ この内容で支払います。**すぐに支払われ、取り消せません。**")
        await _send(ia, body + "\n\nよろしいですか？", title="💠 支払いの確認", view=ScanConfirm(info))


class ScanConfirm(discord.ui.View):
    def __init__(self, info: dict):
        super().__init__(timeout=180)
        self.info = info

    @discord.ui.button(label="支払う", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 支払っています…", view=None)
        await _scan_execute(ia, self.info, agree=False)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


class ScanAgree(discord.ui.View):
    """S9999（ハーフシート）で『同じような支払い』等の確認が出たとき、同意して払い直す。"""

    def __init__(self, info: dict):
        super().__init__(timeout=180)
        self.info = info

    @discord.ui.button(label="同意して払う", style=discord.ButtonStyle.danger)
    async def go(self, ia: discord.Interaction, _b):
        if not _guard(ia):
            return await ia.response.send_message(DENIED, ephemeral=True)
        self.stop()
        await ia.response.edit_message(content="▶️ 同意して支払っています…", view=None)
        await _scan_execute(ia, self.info, agree=True)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, ia: discord.Interaction, _b):
        self.stop()
        await ia.response.edit_message(content="やめました。", view=None)


async def _scan_execute(ia, info: dict, agree: bool) -> None:
    """支払いリンクの支払いを実行して、結果を返す。S9999（ハーフシート）は中身を見せ、同意で再試行できるときはボタンを出す。"""
    st = ia.client.settings
    yen = int(info["amount"])
    over = ppops.scan_guard(st, yen)   # 確認のあいだに設定（オフ等）が変わっているかもしれないので、もう一度
    if over:
        return await ia.followup.send(f"⛔ {over}", ephemeral=True)
    store = info.get("store") or "お店"
    try:
        r = await ppops.scan_pay(info, agree=agree)
        await ia.followup.send(f"✅ **{r['merchant_name'] or store}** に **{r['amount']:,}円** を支払いました。"
                               + ("（追加確認に同意）" if agree else "")
                               + (f"\n取引番号 `{r['order_id']}`" if r.get("order_id") else "")
                               + (f"\n🔙 購入後の戻り先：{r['return_url']}" if r.get("return_url") else ""), ephemeral=True)
        await _pp_tell(ia, f"支払いリンクで支払い {r['amount']:,}円（{r['merchant_name'] or store}）" + ("／追加確認に同意" if agree else ""))
    except ppops.HalfSheetError as hs:
        if hs.can_agree:
            tail = "\n\n『同じような支払い』等の確認のようです。下の「同意して払う」で、もう一度試せます（まだ支払われていません）。"
            view = ScanAgree(info)
        else:
            tail = "\n\n同意して進める種類の確認ではなく、PayPay 側が断っています。残高・時間をおいての再試行を確かめてください。"
            view = None
        try:   # 中身を Mac のログに残す（リポジトリ外。次に同じことが起きたとき、何を求められたかを確かめられる）
            print("pp scan halfsheet:", json.dumps(hs.raw, ensure_ascii=False)[:3000], flush=True)
        except Exception:  # noqa: BLE001
            pass
        kw = {"view": view} if view is not None else {}   # view=None は discord.py が受け付けない
        await ia.followup.send(("⚠️ " + hs.message + hs.detail + tail)[:1900], ephemeral=True, **kw)
        await _pp_tell(ia, f"支払いリンク：S9999ハーフシートで保留 {yen:,}円" + ("（同意後も保留）" if agree else ""))
    except ppops.OpError as exc:
        await ia.followup.send(f"⚠️ {exc.message}", ephemeral=True)
        await _pp_tell(ia, f"{'結果不明' if exc.unsure else '失敗'}（支払いリンク {yen:,}円）：{exc.message[:120]}")
