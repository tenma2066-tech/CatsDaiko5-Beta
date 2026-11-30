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
           "source": "📦 ソース"}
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
        return head + "チャンネルの書き込み・見え方と、パネルの更新。\nいま：" + ("・".join(on) if on else "どちらもオフ")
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


class InfoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        _btn(self, "🟢 対応可能", "free:admin:st:open", "st_open", discord.ButtonStyle.success, row=0)
        _btn(self, "🟡 遅れます", "free:admin:st:slow", "st_slow", row=0)
        _btn(self, "🔴 対応不可", "free:admin:st:closed", "st_closed", discord.ButtonStyle.danger, row=0)
        _btn(self, "🩺 Kyash・AI・Bot の状態", "free:adm:state", "state", discord.ButtonStyle.primary, row=1)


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


async def _state(ia):
    await _thinking(ia)
    await _send(ia, await asyncio.to_thread(state_text, ia.client), title="🩺 Kyash・AI・Bot の状態")


ACTIONS = {"jobs": _jobs, "recent": _recent, "sales": _sales, "pause": _pause, "today": _today, "lookup": _lookup,
           "reset": _reset, "coupon": _coupon, "block": _block, "lock": _lock, "gate": _gate, "ungate": _ungate,
           "refresh": _refresh, "st_open": _status("open"), "st_slow": _status("slow"), "st_closed": _status("closed"),
           "state": _state}
