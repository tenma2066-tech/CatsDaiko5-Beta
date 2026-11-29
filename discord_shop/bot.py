"""お店の注文を Discord で受ける（お店の本体の中で動く）。

- /shop-setup（管理者だけ）… いまのチャンネルに「注文パネル」を置く。お客さんはボタンで注文する。
- 注文ごとに、お客さんと管理者だけが見える非公開スレッドを作り、そこで支払いのリンクを受け取り、結果を渡す。
- 入金の確認が要る注文は、スタッフ用チャンネルにボタン付きで知らせる（「支払い済みにする」）。
- 注文・支払い・実行・クーポン・停止などは、お店のウェブと同じ処理（discord_shop.shop 経由）。ここでは作り直さない。

環境変数（お店の本体に渡る）:
  DISCORD_SHOP_TOKEN      ボットのトークン（これが無ければ、何も起動しない）
  DISCORD_OWNER_IDS       管理者の Discord ユーザーID（,区切り）。パネルの設置・スタッフのボタンを使える人
  DISCORD_SHOP_GUILD_ID   コマンドを出すサーバーID（任意。入れると反映が早い）
  DISCORD_STAFF_CHANNEL_ID  スタッフ用チャンネルのID（入金確認の通知先）
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field

import discord
from discord import app_commands

from discord_shop import events
from discord_shop.shop import Created, Shop
from discord_shop.store import Store

log = logging.getLogger("discord-shop")
DENIED = "この操作は、お店の管理者だけが使えます。"
MAX_OPEN_PER_USER = 3          # 1人が同時に開ける注文スレッドの数（スレッドの作りすぎを止める）
WATCH_EVERY = 5                # 注文の状態を見る間隔（秒）
FILE_LIMIT = 9 * 1024 * 1024   # Discord に添付できる大きさの目安（これを超えたらウェブでの受け取りを案内する）


@dataclass
class Config:
    token: str
    owners: set = field(default_factory=set)
    guild_id: int | None = None
    staff_channel: int | None = None


def parse_ids(text) -> set:
    return {int(p) for p in re.split(r"[,\s]+", text or "") if re.fullmatch(r"[0-9]{15,22}", p)}


def load_config(env=None) -> Config | None:
    env = os.environ if env is None else env
    token = (env.get("DISCORD_SHOP_TOKEN") or "").strip()
    if not token:
        return None
    gid = (env.get("DISCORD_SHOP_GUILD_ID") or "").strip()
    sc = (env.get("DISCORD_STAFF_CHANNEL_ID") or "").strip()
    return Config(token, parse_ids(env.get("DISCORD_OWNER_IDS")), int(gid) if gid.isdigit() else None, int(sc) if sc.isdigit() else None)


def order_text(created: Created, title: str) -> str:
    return (f"## 🧾 ご注文\n**{title}**\n金額：**{created.amount:,}円**\n\n"
            f"**お支払いの手順**\n"
            f"1. PayPay で **{created.amount:,}円ちょうど** の「送金リンク」を作ります（パスコードなし）。\n"
            f"2. 下の「🔗 リンクを貼る」を押して、リンクを送ってください。\n"
            f"3. お店で入金を確認でき次第、ここに結果をお知らせします。\n\n"
            f"⚠️ 送金し直し・リンクの作り直しはしないでください（二重払いになります）。\n"
            f"⏱ 30分以内にお願いします（過ぎると注文が消えます）。")


# ------------------------------------------------------------------ お客さんの画面
class LinkModal(discord.ui.Modal, title="PayPay の送金リンク"):
    link = discord.ui.TextInput(label="送金リンク（https://pay.paypay.ne.jp/…）", max_length=300)

    def __init__(self, order: str):
        super().__init__()
        self.order = order

    async def on_submit(self, interaction: discord.Interaction):
        bot: ShopBot = interaction.client
        rec = bot.store.get(self.order)
        if not rec or rec["user"] != interaction.user.id:
            return await interaction.response.send_message("この注文は、あなたの注文ではありません。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)     # PayPay への確認に数秒〜数十秒かかる
        res = await asyncio.to_thread(bot.shop.submit_link, interaction.user.id, self.order, str(self.link.value))
        if res.kind == "error":
            return await interaction.followup.send("❌ " + res.message, ephemeral=True)
        await interaction.followup.send("✅ リンクを受け付けました。結果はこのスレッドにお知らせします。" if res.kind == "waiting"
                                        else "✅ お支払いを確認しました。", ephemeral=True)
        await bot.process_order(self.order)


class DaysModal(discord.ui.Modal, title="期間チケット"):
    days = discord.ui.TextInput(label="日数（1〜30。0 で無制限）", max_length=3, default="7")

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.days.value).strip()
        if not raw.isdigit():
            return await interaction.response.send_message("日数は数字で入れてください。", ephemeral=True)
        days = int(raw)
        await interaction.response.defer(ephemeral=True, thinking=True)
        label = "期間チケット（無制限）" if days == 0 else f"期間チケット（{days}日間）"
        created = await asyncio.to_thread(interaction.client.shop.ticket_period, interaction.user.id, days)
        await interaction.client.open_order(interaction, created, "ticket_period", label)


class AmountModal(discord.ui.Modal, title="支援BOX"):
    amount = discord.ui.TextInput(label="支援する金額（円・100円から）", max_length=7, default="100")

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.amount.value).replace(",", "").strip()
        if not raw.isdigit():
            return await interaction.response.send_message("金額は数字で入れてください。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        created = await asyncio.to_thread(interaction.client.shop.support, interaction.user.id, int(raw))
        await interaction.client.open_order(interaction, created, "support", f"支援BOX（{int(raw):,}円）")


class PanelView(discord.ui.View):
    """注文パネル（置きっぱなし。再起動しても同じボタンが効く）。"""
    def __init__(self):
        super().__init__(timeout=None)

    async def _start(self, interaction: discord.Interaction, kind: str, title: str, make):
        await interaction.response.defer(ephemeral=True, thinking=True)
        created = await asyncio.to_thread(make, interaction.user.id)
        await interaction.client.open_order(interaction, created, kind, title)

    @discord.ui.button(label="🎫 チケット（1回なんでも無料）", style=discord.ButtonStyle.primary, custom_id="shop:t1")
    async def ticket_once(self, interaction: discord.Interaction, _b: discord.ui.Button):
        await self._start(interaction, "ticket_once", "チケット（1回なんでも無料）", interaction.client.shop.ticket_once)

    @discord.ui.button(label="📅 期間チケット", style=discord.ButtonStyle.primary, custom_id="shop:tp")
    async def ticket_period(self, interaction: discord.Interaction, _b: discord.ui.Button):
        await interaction.response.send_modal(DaysModal())

    @discord.ui.button(label="💝 支援BOX", style=discord.ButtonStyle.success, custom_id="shop:sp")
    async def support(self, interaction: discord.Interaction, _b: discord.ui.Button):
        await interaction.response.send_modal(AmountModal())

    @discord.ui.button(label="📦 ソースコード", style=discord.ButtonStyle.secondary, custom_id="shop:src")
    async def source(self, interaction: discord.Interaction, _b: discord.ui.Button):
        await self._start(interaction, "source", "ソースコード購入", interaction.client.shop.source)


class OrderView(discord.ui.View):
    """注文スレッドのボタン。どの注文かは、スレッドから引く。"""
    def __init__(self):
        super().__init__(timeout=None)

    def _mine(self, interaction: discord.Interaction):
        found = interaction.client.store.by_thread(interaction.channel_id)
        if not found or found[1]["user"] != interaction.user.id or found[1].get("closed"):
            return None
        return found[0]

    @discord.ui.button(label="🔗 リンクを貼る", style=discord.ButtonStyle.primary, custom_id="shop:link")
    async def link(self, interaction: discord.Interaction, _b: discord.ui.Button):
        order = self._mine(interaction)
        if not order:
            return await interaction.response.send_message("この注文は、あなたの注文ではないか、すでに終わっています。", ephemeral=True)
        await interaction.response.send_modal(LinkModal(order))

    @discord.ui.button(label="✖ 注文をやめる", style=discord.ButtonStyle.secondary, custom_id="shop:cancel")
    async def cancel(self, interaction: discord.Interaction, _b: discord.ui.Button):
        order = self._mine(interaction)
        if not order:
            return await interaction.response.send_message("この注文は、あなたの注文ではないか、すでに終わっています。", ephemeral=True)
        bot: ShopBot = interaction.client
        snap = await asyncio.to_thread(bot.shop.snapshot, order)
        if snap and snap["state"] != "unpaid":
            return await interaction.response.send_message("すでにお支払いのリンクを受け付けています。やめるときは、お店にご連絡ください。", ephemeral=True)
        await asyncio.to_thread(bot.shop.forget, interaction.user.id, order)
        await interaction.response.send_message("注文をやめました。", ephemeral=True)
        bot.store.update(order, closed=True, closed_at=time.time())
        await bot.archive(interaction.channel)


# ------------------------------------------------------------------ スタッフの画面
class StaffView(discord.ui.View):
    """入金確認の通知についているボタン（管理者だけ）。"""
    def __init__(self, link_url: str = ""):
        super().__init__(timeout=None)
        if link_url:
            self.add_item(discord.ui.Button(label="PayPayで開く", style=discord.ButtonStyle.link, url=link_url))

    async def _order(self, interaction: discord.Interaction):
        bot: ShopBot = interaction.client
        if interaction.user.id not in bot.cfg.owners:
            await interaction.response.send_message(DENIED, ephemeral=True)
            return None
        found = bot.store.by_staff_message(interaction.message.id)
        if not found:
            await interaction.response.send_message("この通知の注文が見つかりません。", ephemeral=True)
            return None
        return found[0]

    @discord.ui.button(label="✅ 入金を確認した（支払い済みにする）", style=discord.ButtonStyle.success, custom_id="shop:paid")
    async def paid(self, interaction: discord.Interaction, _b: discord.ui.Button):
        order = await self._order(interaction)
        if not order:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot: ShopBot = interaction.client
        msg = await asyncio.to_thread(bot.shop.mark_paid, order)
        await interaction.followup.send(msg, ephemeral=True)
        await bot.finish_staff_message(interaction.message, f"✅ {interaction.user.mention} が支払い済みにしました")
        await bot.process_order(order)

    @discord.ui.button(label="⛔ 停止する", style=discord.ButtonStyle.danger, custom_id="shop:stop")
    async def stop(self, interaction: discord.Interaction, _b: discord.ui.Button):
        order = await self._order(interaction)
        if not order:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot: ShopBot = interaction.client
        msg = await asyncio.to_thread(bot.shop.stop_order, order)
        await interaction.followup.send(msg, ephemeral=True)
        await bot.finish_staff_message(interaction.message, f"⛔ {interaction.user.mention} が停止しました")
        await bot.process_order(order)


# ------------------------------------------------------------------ ボット本体
class ShopBot(discord.Client):
    def __init__(self, shop: Shop, store: Store, cfg: Config):
        super().__init__(intents=discord.Intents.default())          # 特権インテントは使わない
        self.shop, self.store, self.cfg = shop, store, cfg
        self.tree = app_commands.CommandTree(self)
        self._locks: dict = {}

    async def setup_hook(self):
        self.add_view(PanelView())
        self.add_view(OrderView())
        self.add_view(StaffView())

        @self.tree.command(name="shop-setup", description="注文パネルを、いまのチャンネルに置く（管理者だけ）")
        async def shop_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if not isinstance(interaction.channel, discord.TextChannel):
                return await interaction.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
            await interaction.channel.send("## 🛒 TN SHOP — ご注文はこちら\nボタンを押すと、あなた専用の非公開スレッドができます。そこでお支払いと受け取りをします。",
                                           view=PanelView())
            await interaction.response.send_message("パネルを置きました。", ephemeral=True)

        if self.cfg.guild_id:
            guild = discord.Object(id=self.cfg.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        self._watcher = asyncio.create_task(self._watch())

    async def on_ready(self):
        log.info("ready as %s（管理者 %d人）", self.user, len(self.cfg.owners))

    # ---- 注文を開く
    def _open_count(self, user_id: int) -> int:
        return sum(1 for _o, r in self.store.open_orders() if r["user"] == user_id)

    async def open_order(self, interaction: discord.Interaction, created: Created, kind: str, title: str):
        """注文ができたら、非公開スレッドを作って案内する。（呼ぶ前に interaction を defer 済みにしておく）"""
        if not created.ok:
            return await interaction.followup.send("❌ " + created.error, ephemeral=True)
        if self._open_count(interaction.user.id) >= MAX_OPEN_PER_USER:
            await asyncio.to_thread(self.shop.forget, interaction.user.id, created.order)
            return await interaction.followup.send(f"同時に開ける注文は{MAX_OPEN_PER_USER}件までです。いまの注文が終わってからお試しください。", ephemeral=True)
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return await interaction.followup.send("このチャンネルでは注文できません。パネルのあるチャンネルから注文してください。", ephemeral=True)
        try:
            thread = await channel.create_thread(name=f"注文-{created.order[:6]}", type=discord.ChannelType.private_thread,
                                                 invitable=False, auto_archive_duration=1440)
            await thread.add_user(interaction.user)
            for oid in self.cfg.owners:
                member = interaction.guild.get_member(oid) if interaction.guild else None
                if member:
                    try:
                        await thread.add_user(member)
                    except discord.HTTPException:
                        pass
            self.store.add(created.order, thread.id, interaction.user.id, kind)
            await thread.send(order_text(created, title), view=OrderView())
        except discord.HTTPException:
            log.exception("could not open order thread")
            await asyncio.to_thread(self.shop.forget, interaction.user.id, created.order)
            return await interaction.followup.send("❌ 注文用のスレッドを作れませんでした。お店にご連絡ください。", ephemeral=True)
        await interaction.followup.send(f"{thread.mention} で続けてください。", ephemeral=True)

    # ---- 状態の変化を Discord に反映する
    async def _thread(self, thread_id: int):
        ch = self.get_channel(thread_id)
        if ch is None:
            try:
                ch = await self.fetch_channel(thread_id)
            except discord.HTTPException:
                return None
        return ch

    async def archive(self, thread):
        try:
            await thread.edit(archived=True, locked=True)
        except (discord.HTTPException, AttributeError):
            pass

    async def finish_staff_message(self, message: discord.Message, note: str):
        try:
            await message.edit(content=f"{message.content}\n{note}", view=None)
        except discord.HTTPException:
            pass

    async def process_order(self, order: str):
        lock = self._locks.setdefault(order, asyncio.Lock())
        async with lock:
            rec = self.store.get(order)
            if not rec or rec.get("closed"):
                return
            snap = await asyncio.to_thread(self.shop.snapshot, order)
            acts = events.plan(snap, rec)
            if not acts:
                return
            thread = await self._thread(rec["thread"])
            for kind, text, mark in acts:
                try:
                    if kind == "say" and thread:
                        await thread.send(text)
                    elif kind == "deliver" and thread:
                        await thread.send(text, file=await self._delivery_file(rec, order, snap))
                    elif kind == "staff":
                        mid = await self._notify_staff(order, rec, snap)
                        mark = {"staff_msg": mid} if mid else {}
                    elif kind == "staff_dead":
                        await self._notify_staff_text(f"⚠️ 注文 `{order[:8]}…` が自動では確認できませんでした（<@{rec['user']}>）。管理画面の「注文」タブで確認してください。")
                    elif kind == "close":
                        self.store.update(order, closed=True, closed_at=time.time())
                        if thread:
                            await self.archive(thread)
                except discord.HTTPException:
                    log.exception("discord action failed (%s)", kind)
                    continue
                if mark:
                    self.store.update(order, **mark)

    async def _delivery_file(self, rec: dict, order: str, snap: dict):
        if snap.get("product") != "source":
            return None
        data = await asyncio.to_thread(self.shop.download_source, rec["user"], order)
        if not data or len(data) > FILE_LIMIT:
            return None
        return discord.File(io.BytesIO(data), filename="shop-source.zip")

    async def _notify_staff(self, order: str, rec: dict, snap: dict):
        """入金確認の通知を、スタッフ用チャンネルに出す。戻り値は、そのメッセージのID（ボタンから注文を引くため）。"""
        ch = self.get_channel(self.cfg.staff_channel) if self.cfg.staff_channel else None
        if ch is None:
            log.warning("スタッフ用チャンネルが未設定です（DISCORD_STAFF_CHANNEL_ID）。入金確認の通知を出せません")
            return None
        text = (f"💰 **入金の確認待ち**　<@{rec['user']}>\n{snap['summary']}　**{snap['amount']:,}円**\n"
                f"PayPay アプリで受け取れたら「入金を確認した」を押してください。")
        msg = await ch.send(text, view=StaffView(snap.get("link_url", "")))
        return msg.id

    async def _notify_staff_text(self, text: str):
        ch = self.get_channel(self.cfg.staff_channel) if self.cfg.staff_channel else None
        if ch is not None:
            await ch.send(text)

    async def _watch(self):
        await self.wait_until_ready()
        n = 0
        while not self.is_closed():
            try:
                for order, _rec in self.store.open_orders():
                    await self.process_order(order)
                n += 1
                if n % 720 == 0:
                    self.store.forget_old()
            except Exception:  # noqa: BLE001  見張りは止めない
                log.exception("watcher error")
            await asyncio.sleep(WATCH_EVERY)


# ------------------------------------------------------------------ お店の本体から起動する
def start(app_module) -> threading.Thread | None:
    """DISCORD_SHOP_TOKEN があるときだけ、別スレッドでボットを動かす。失敗してもお店の本体には影響しない。"""
    cfg = load_config()
    if not cfg:
        return None
    path = os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "discord_shop.json")
    shop, store = Shop(app_module), Store(path)

    def run():
        delay = 5
        while True:
            try:
                asyncio.run(_serve(shop, store, cfg))
                return
            except discord.LoginFailure:
                log.error("Discord のトークンが正しくありません（DISCORD_SHOP_TOKEN）。ボットは起動しません")
                return
            except Exception:  # noqa: BLE001
                log.exception("discord shop bot stopped; retry in %ss", delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)

    t = threading.Thread(target=run, name="discord-shop", daemon=True)
    t.start()
    return t


async def _serve(shop: Shop, store: Store, cfg: Config):
    bot = ShopBot(shop, store, cfg)
    async with bot:
        await bot.start(cfg.token)
