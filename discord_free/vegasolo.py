"""🤝 VEGA の一本化モード（2026-12-09）— TN SHOP のボットをやめて、VEGA のボット1つで全部を動かす。

- スイッチ：`~/.catsdaiko5.env` の `VEGA_SOLO=1`（既定はオフ）。トークンは `VEGA_PRO_TOKEN`（無ければ `DISCORD_SHOP_TOKEN`）。
  オンにすると TN SHOP のボット（DISCORD_SHOP_TOKEN）は起動せず、VEGA のボットが
  ・本店・サブ店舗（`DISCORD_SHOP_GUILD_ID`・設定 `sub_guilds`）では、いままでの TN SHOP のボットと同じこと（全パネル・管理・チケット・X・Muse など）
  ・それ以外のサーバーでは、提携サーバー（VEGA Pro）としてのこと
  をする。戻すときは `VEGA_SOLO` を消して再起動（TN SHOP のボットが戻る）。
- 置いてあるパネルは前のボットのメッセージなので書きかえられない → 起動時に1回、同じチャンネルに置き直して古いものを消す
  （`migrate_panels`。やり直しは `/vp-migrate`）。VEGA のボットには、本店で前のボットと同じ権限（管理者）を付けておくこと。
- スラッシュコマンド：`vp-` で始まるものだけ全サーバーに出し、TN SHOP の管理用は本店・サブ店舗にだけ出す。
- 中身は VegaProBot を引き継ぎ、「本店かどうか」で FreeBot（TN SHOP）のやり方と提携サーバーのやり方を切りかえるだけ。
くわしくは docs/VEGA_PRO.md「TN SHOP から VEGA への移行」。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

import discord

import vegapro_store
from discord_free import bot as B
from discord_free import vegapro

log = logging.getLogger("discord_free.vegasolo")


def enabled() -> bool:
    return (os.environ.get("VEGA_SOLO") or "").strip().lower() in ("1", "true", "on", "yes")


def solo_token(cfg_token: str) -> str:
    return vegapro.token() or cfg_token


def bot_id_from_token(token: str) -> int:
    """Discord のボットのトークンの先頭（「.」の前）は、ボットの ID を base64 にしたもの。読めなければ 0。"""
    import base64
    head = str(token or "").split(".", 1)[0]
    try:
        raw = base64.b64decode(head + "=" * (-len(head) % 4)).decode()
        return int(raw) if raw.isdigit() else 0
    except Exception:  # noqa: BLE001
        return 0


class VegaSoloBot(vegapro.VegaProBot):
    """VEGA のボット1つで、本店（TN SHOP のやり方）と提携サーバー（VEGA Pro のやり方）の両方を受け持つ。"""

    IS_PRO = True     # TN SHOP 側の「VEGA Pro に回す」分岐を通らない（自分が両方だから）
    SOLO = True

    def __init__(self, free, cfg, panels, tickets, settings):
        B.FreeBot.__init__(self, free, cfg, panels, tickets, settings)   # 入れ物は自分のもの（VegaProBot の「借りる」はしない）
        self.main = self
        self.partners = vegapro_store.store()
        # 2026-12-09：前の TN SHOP のボットは、管理パネルを見てもよいボットにする（外すまで管理チャンネルにいるので、
        # 入れておかないと「非公開でない」と判定されて管理パネルを置けない）
        prev = bot_id_from_token(os.environ.get("DISCORD_SHOP_TOKEN") or "")
        cur = [int(x) for x in settings.get("private_panel_bots") or []]
        if prev and prev not in cur:
            settings.set("private_panel_bots", [*cur, prev])

    # ---- 本店かどうか
    def is_home(self, guild_id) -> bool:
        """本店・サブ店舗・DM（サーバーなし）は TN SHOP のやり方。それ以外は提携サーバー。"""
        if not guild_id:
            return True
        gid = int(guild_id)
        return gid == int(self.cfg.guild_id or 0) or gid in self.sub_guild_ids()

    def _home_ids(self) -> list[int]:
        return [g for g in [int(self.cfg.guild_id or 0), *self.sub_guild_ids()] if g]

    # ---- 注文の受け持ち：全部
    def owns_order(self, r: dict) -> bool:
        return True

    def _rows(self) -> list[dict]:
        return B.FreeBot._rows(self)

    def _vp_order(self, key: str) -> bool:
        o = self.free.order(str(key).removeprefix("dc:"))
        return bool(o and o.get("vp"))

    def pending_review(self, uid: int):
        r = B.FreeBot.pending_review(self, uid)   # 感想の関門は本店の注文だけ
        return None if r and self._vp_order(r[0]) else r

    def boku_pending_review(self, uid: int):
        r = B.FreeBot.boku_pending_review(self, uid)
        return None if r and self._vp_order(r[0]) else r

    # ---- 起動
    async def setup_hook(self):
        await B.FreeBot.setup_hook(self)   # TN SHOP の全部。途中で extra_setup、最後に solo_sync を呼んでくれる

    def extra_setup(self) -> None:
        """FreeBot.setup_hook から（コマンドを同期する前に）：VEGA Pro のボタン・コマンドを足す。"""
        self.add_view(vegapro.AdminPanel())
        self.add_view(vegapro.InquiryPanel())
        self.add_dynamic_items(vegapro.ApplyButton, vegapro.ForwardButton)
        self._commands()
        vegapro.install_main(self)   # 申し込み・出金・返金のボタンと /vegapro（自分が TN SHOP 側でもある）

        @self.tree.command(name="vp-migrate", description="VEGA への移行：前のボットが置いたパネルを置き直す（お店の管理者だけ）")
        async def vp_migrate(ia: discord.Interaction):
            if ia.user.id not in self.cfg.owners:
                return await ia.response.send_message(B.DENIED, ephemeral=True)
            await ia.response.defer(ephemeral=True, thinking=True)
            moved, failed = await self.migrate_panels()
            await ia.followup.send(f"✅ 置き直したパネル：{moved}枚" + (f"\n⚠️ 置き直せなかったもの：{failed}枚（権限・チャンネルを確かめてください）" if failed else ""),
                                   ephemeral=True)

    async def solo_sync(self) -> None:
        """`vp-` で始まるコマンドは全サーバー、それ以外（TN SHOP の管理用）は本店・サブ店舗だけに出す。"""
        homes = [discord.Object(id=g) for g in self._home_ids()]
        if homes:
            for cmd in list(self.tree.get_commands()):
                if not cmd.name.startswith("vp-"):
                    self.tree.remove_command(cmd.name)
                    self.tree.add_command(cmd, guilds=homes)
        await self.tree.sync()
        for g in homes:
            try:
                await self.tree.sync(guild=g)
            except discord.HTTPException:
                log.exception("vegasolo: command sync failed (%s)", g.id)

    async def sync_guild(self, gid: int) -> None:
        return None   # 提携サーバーには全体のコマンドがそのまま出る（サーバーごとに写すと二重に見える）

    async def on_ready(self):
        first = not self._refreshed
        if first:
            vegapro.CURRENT["pro"] = self
            try:   # パネルを書きかえる前に：前のボットのパネルを置き直す（1回だけ）
                if int(self.settings.get("solo_migrated") or 0) != int(self.user.id):
                    moved, failed = await self.migrate_panels()
                    self.settings.set("solo_migrated", int(self.user.id))
                    log.warning("vegasolo: パネルを置き直しました（%d枚・失敗 %d枚）", moved, failed)
            except Exception:  # noqa: BLE001
                log.exception("vegasolo: migrate failed")
        await B.FreeBot.on_ready(self)
        if first:
            self._pro_task = asyncio.create_task(self.pro_loop())
            asyncio.create_task(self.announce_invites())   # 導入されたサーバーの招待リンクを、まだ渡していなければオーナーへ
            asyncio.create_task(self.ensure_join_logs())   # 入退室ログのチャンネル（前からの提携サーバーにも）

    async def pro_loop(self) -> None:
        """提携サーバーの見回り（パネルの反映・契約・週報・点検）。注文の見張りは TN SHOP の watch_loop がする。"""
        while not self.is_closed():
            try:
                if time.time() - getattr(self, "_sync_at", 0) > 60:
                    self._sync_at = time.time()
                    await self.sync_panels()
                if time.time() - getattr(self, "_house_at", 0) > 600:
                    self._house_at = time.time()
                    await self.housekeeping()
            except Exception:  # noqa: BLE001
                log.exception("vegasolo: pro loop failed")
            await asyncio.sleep(vegapro.WATCH_EVERY)

    async def watch_loop(self) -> None:
        await B.FreeBot.watch_loop(self)

    async def migrate_panels(self) -> tuple[int, int]:
        """前のボットが置いたパネル（自分のメッセージでないもの）を、同じチャンネルに置き直す。戻り値 (置き直した数, 失敗した数)。"""
        moved = failed = 0
        ready = await asyncio.to_thread(self.free.pay_ready)
        for key, cid, mid, kind in list(self.panels.entries()):
            ch = self.get_channel(cid)
            if ch is None:
                continue
            try:
                try:
                    msg = await ch.fetch_message(mid)
                except discord.NotFound:
                    msg = None
                if msg is not None and msg.author.id == self.user.id:
                    continue
                self.ensure_private(ch, kind)   # 置けない（非公開でない）なら、古いパネルを消さずに残す（2026-12-09 管理パネルが消えたため）
                if msg is not None:
                    try:
                        await msg.delete()
                    except discord.HTTPException:
                        pass   # 消せなくても、新しいパネルは置く
                self.panels.drop(key)
                await self._place(ch, kind, ready)
                moved += 1
            except (B.PanelNotPrivate, discord.HTTPException):
                failed += 1
                log.warning("vegasolo: panel migrate failed (%s %s)", cid, kind)
        return moved, failed

    # ---- サーバーの出入り・メッセージ：本店は TN SHOP のやり方
    async def on_guild_join(self, guild):
        if not self.is_home(guild.id):
            await vegapro.VegaProBot.on_guild_join(self, guild)

    async def on_guild_remove(self, guild):
        if not self.is_home(guild.id):
            await vegapro.VegaProBot.on_guild_remove(self, guild)

    async def on_message(self, message):
        if self.is_home(getattr(message.guild, "id", None)):
            await B.FreeBot.on_message(self, message)

    async def on_message_edit(self, before, after):
        if self.is_home(getattr(after.guild, "id", None)):
            await B.FreeBot.on_message_edit(self, before, after)

    async def on_typing(self, channel, user, when):
        if self.is_home(getattr(getattr(channel, "guild", None), "id", None)):
            await B.FreeBot.on_typing(self, channel, user, when)

    async def on_guild_channel_create(self, channel):
        if self.is_home(channel.guild.id):
            await B.FreeBot.on_guild_channel_create(self, channel)

    async def on_guild_channel_delete(self, channel):
        if self.is_home(channel.guild.id):
            await B.FreeBot.on_guild_channel_delete(self, channel)

    async def on_guild_role_create(self, role):
        if self.is_home(role.guild.id):
            await B.FreeBot.on_guild_role_create(self, role)

    async def on_interaction(self, interaction: discord.Interaction):
        if self.is_home(interaction.guild_id):
            return await B.FreeBot.on_interaction(self, interaction)
        await vegapro.VegaProBot.on_interaction(self, interaction)

    # ---- 注文
    async def _refuse(self, interaction, key: str) -> bool:
        if self.is_home(self.ctx_gid(interaction)):   # DM は、本人のいちばん新しい注文が提携サーバーのものならそのサーバー扱い
            return False
        return await vegapro.VegaProBot._refuse(self, interaction, key)

    async def quote_and_confirm(self, interaction: discord.Interaction, wizard, body: dict):
        if self.is_home(self.ctx_gid(interaction)):
            return await B.FreeBot.quote_and_confirm(self, interaction, wizard, body)
        await vegapro.VegaProBot.quote_and_confirm(self, interaction, wizard, body)

    async def show_terms(self, interaction: discord.Interaction):
        if self.is_home(interaction.guild_id):
            return await B.FreeBot.show_terms(self, interaction)
        await vegapro.VegaProBot.show_terms(self, interaction)

    async def ticket_begin(self, interaction: discord.Interaction, order_id: str = ""):
        vp_dm = False
        if not interaction.guild_id and order_id:   # DM の「この注文について相談」：提携サーバーの注文なら、そのサーバーへ
            o = self.free.order(order_id)
            vp_dm = bool(o and o.get("vp"))
        if self.is_home(interaction.guild_id) and not vp_dm:
            return await B.FreeBot.ticket_begin(self, interaction, order_id)
        await vegapro.VegaProBot.ticket_begin(self, interaction, order_id)   # 提携サーバーにチケットは作らない（お問い合わせへ）

    # ---- 知らせ・DM・パネル：自分が TN SHOP 側でもあるので、そのまま
    async def notify(self, text: str) -> bool:
        return await B.FreeBot.notify(self, text)

    async def alert(self, key: str, text: str, every: float = 6 * 3600) -> None:
        await B.FreeBot.alert(self, key, text, every)

    async def dm(self, uid: int, text: str, view: discord.ui.View | None = None, fallback: bool = True) -> bool:
        return await B.FreeBot.dm(self, uid, text, view, fallback=False)

    async def refresh_panels(self, kinds=None) -> int:
        return await B.FreeBot.refresh_panels(self, kinds)

    async def x_shop_post(self, kind: str, text: str) -> None:
        await B.FreeBot.x_shop_post(self, kind, text)

    async def give_customer_role(self, uid: int) -> None:
        await B.FreeBot.give_customer_role(self, uid)

    async def post_review(self, key: str) -> bool:
        if self._vp_order(key):
            return await vegapro.VegaProBot.post_review(self, key)   # 提携サーバーの注文の感想は、そのサーバーの実績へ
        return await B.FreeBot.post_review(self, key)

    async def on_order_change(self, kind: str, r: dict) -> None:
        if r.get("vp"):
            return await vegapro.VegaProBot.on_order_change(self, kind, r)
        await B.FreeBot.on_order_change(self, kind, r)
