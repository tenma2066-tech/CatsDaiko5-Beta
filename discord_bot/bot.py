"""PayPay（モバイル）ログイン用の Discord ボット。スマホの Discord から、電話番号＋パスワード＋SMSでログインする。

環境変数:
  DISCORD_BOT_TOKEN   ボットのトークン（Discord Developer Portal）
  DISCORD_OWNER_IDS   使ってよい Discord ユーザーID（,区切り）。空なら誰も使えない
  DISCORD_GUILD_ID    コマンドを出すサーバーID（任意。入れると反映が早い）
パスワード・SMSコードは、公開のメッセージには出ない入力欄（モーダル）で受け取り、返事も本人だけに見える形で出す。
"""
from __future__ import annotations

import logging
import os
import sys

import discord
from discord import app_commands

from discord_bot import logic

log = logging.getLogger("paypay-bot")
OWNERS = logic.parse_owner_ids(os.environ.get("DISCORD_OWNER_IDS"))
DENIED = "このボットは、許可されたユーザーだけが使えます。"


class PhoneModal(discord.ui.Modal, title="PayPay ログイン"):
    phone = discord.ui.TextInput(label="電話番号", placeholder="09012345678", min_length=10, max_length=11)
    password = discord.ui.TextInput(label="パスワード", min_length=1, max_length=256)

    async def on_submit(self, interaction: discord.Interaction):
        if not logic.is_owner(interaction.user.id, OWNERS):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)   # 処理に数十秒かかる
        text, sms = await logic.start_login(str(self.phone.value), str(self.password.value))
        await interaction.followup.send(text, ephemeral=True, view=Panel() if sms else None)


class OtpModal(discord.ui.Modal, title="SMSコード"):
    otp = discord.ui.TextInput(label="SMSで届いたコード", min_length=4, max_length=8)

    async def on_submit(self, interaction: discord.Interaction):
        if not logic.is_owner(interaction.user.id, OWNERS):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await logic.finish_login(str(self.otp.value)), ephemeral=True)


class Panel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=900)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if logic.is_owner(interaction.user.id, OWNERS):
            return True
        await interaction.response.send_message(DENIED, ephemeral=True)
        return False

    @discord.ui.button(label="① ログイン", style=discord.ButtonStyle.primary)
    async def login(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if await self._guard(interaction):
            await interaction.response.send_modal(PhoneModal())

    @discord.ui.button(label="② SMSコード", style=discord.ButtonStyle.secondary)
    async def sms(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if await self._guard(interaction):
            await interaction.response.send_modal(OtpModal())

    @discord.ui.button(label="接続確認", style=discord.ButtonStyle.success)
    async def check(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await logic.verify(), ephemeral=True)

    @discord.ui.button(label="状態", style=discord.ButtonStyle.secondary)
    async def state(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if await self._guard(interaction):
            await interaction.response.send_message(logic.status_text(), ephemeral=True)


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())   # 特権インテントは使わない
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        guild_id = os.environ.get("DISCORD_GUILD_ID", "").strip()

        @self.tree.command(name="paypay", description="PayPay（モバイル）のログインと接続確認")
        async def paypay(interaction: discord.Interaction):
            if not logic.is_owner(interaction.user.id, OWNERS):
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await interaction.response.send_message("PayPay（モバイル）の操作パネル\n" + logic.status_text(), ephemeral=True, view=Panel())

        if guild_id.isdigit():
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        log.info("ready as %s（許可ユーザー %d人）", self.user, len(OWNERS))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("DISCORD_BOT_TOKEN が未設定です。")
    if not OWNERS:
        log.warning("DISCORD_OWNER_IDS が空です。だれも使えません。")
    Bot().run(token, log_handler=None)


if __name__ == "__main__":
    main()
