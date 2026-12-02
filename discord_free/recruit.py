"""📣 管理者募集（パネル「管理者募集」・/recruit-setup）。

- 募集の内容（必要要項・前金・仕事・特典・条件）は、オーナーがパネルの「✏️ 内容を編集」で自由に書く。設定 `recruit` に保存。
- 「📣 全員に通知」：パネルのあるチャンネルに @everyone で知らせる（確認つき）。全員への DM はしない
  （大量の DM は Discord にスパム扱いされ、お店のボットごと止められるおそれがあるため。2026-12-02 オーナーと決定）。
- 「📝 応募する」：自己紹介などを書いて送る → オーナーに DM と通知チャンネル。1人1件（送り直すと上書き）。設定 `recruit_apps`。
- 前金は募集文に書くだけ。支払いを集める仕組みは持たない。
- 採用しても、自動で管理者（DISCORD_OWNER_IDS）にはしない。管理者は全権限（お客さんの引き継ぎ情報・決済・Mac の遠隔操作）なので。
"""
from __future__ import annotations

import time

import discord

FIELDS = (("need", "📋 必要要項"), ("deposit", "💴 前金"), ("job", "🛠 仕事"), ("perk", "🎁 特典"), ("cond", "📝 条件"))
FIELD_MAX = 1000          # 1項目の長さ（埋め込みの1欄は1024文字まで）
APPS_MAX = 200            # 覚えておく応募の数（古いものから消す）
COLOR = 0xF39C12
DENIED = "この操作は管理者だけができます。"


# ---------------------------------------------------------------- データ（support.Settings に保存）
def post(settings) -> dict:
    p = settings.get("recruit") or {}
    return {"open": bool(p.get("open", False)), "fields": dict(p.get("fields") or {}), "updated": float(p.get("updated") or 0)}


def save_post(settings, fields: dict, open_: bool | None = None) -> dict:
    p = post(settings)
    p["fields"] = {k: str(fields.get(k) or "").strip()[:FIELD_MAX] for k, _ in FIELDS}
    if open_ is not None:
        p["open"] = bool(open_)
    p["updated"] = time.time()
    settings.set("recruit", p)
    return p


def set_open(settings, open_: bool) -> None:
    p = post(settings)
    p["open"] = bool(open_)
    settings.set("recruit", p)


def apps(settings) -> dict:
    return dict(settings.get("recruit_apps") or {})


def add_app(settings, uid: int, name: str, answers: dict) -> bool:
    """応募を保存する。戻り値は「前にも応募していた（上書き）」か。"""
    d = apps(settings)
    again = str(uid) in d
    d[str(uid)] = {"name": str(name)[:80], "at": time.time(), **{k: str(v or "").strip()[:1000] for k, v in answers.items()}}
    if len(d) > APPS_MAX:
        for k in sorted(d, key=lambda k: d[k].get("at", 0))[:len(d) - APPS_MAX]:
            del d[k]
    settings.set("recruit_apps", d)
    return again


# ---------------------------------------------------------------- 表示
def embed(settings) -> discord.Embed:
    p = post(settings)
    e = discord.Embed(title="📣 管理者募集", color=COLOR if p["open"] else 0x95A5A6)
    if not any(p["fields"].values()):
        e.description = "準備中です。内容が決まるまでお待ちください。"
        return e
    e.description = ("**🟢 募集中**：下の「📝 応募する」から応募できます。" if p["open"]
                     else "**🔒 現在は募集を締め切っています。**")
    for key, label in FIELDS:
        value = p["fields"].get(key)
        if value:
            e.add_field(name=label, value=value[:1024], inline=False)
    e.set_footer(text="応募の内容は管理者だけが見ます。")
    return e


def apps_text(settings, limit: int = 8) -> str:
    d = apps(settings)
    if not d:
        return "まだ応募はありません。"
    rows = sorted(d.items(), key=lambda kv: -kv[1].get("at", 0))[:limit]
    out = [f"📋 **応募 {len(d)}件**（新しい順・{len(rows)}件を表示）"]
    for uid, a in rows:
        when = time.strftime("%m/%d %H:%M", time.localtime(a.get("at", 0)))
        out.append(f"\n**<@{uid}>**（{a.get('name', '')}）`{when}`\n"
                   f"自己紹介：{a.get('intro', '')[:200]}\nできること：{a.get('skill', '')[:200]}\n"
                   f"活動時間：{a.get('time', '')[:80]}" + (f"\nひとこと：{a.get('note', '')[:120]}" if a.get("note") else ""))
    return "\n".join(out)[:1900]


def announce_text() -> str:
    return ("@everyone\n📣 **管理者を募集しています！**\n"
            "必要要項・仕事・特典・条件は、このチャンネルの募集パネルを見てください。「📝 応募する」から応募できます。")


# ---------------------------------------------------------------- 画面
def _owner(ia: discord.Interaction) -> bool:
    return ia.user.id in ia.client.cfg.owners


class EditModal(discord.ui.Modal, title="管理者募集の内容"):
    def __init__(self, settings):
        super().__init__()
        cur = post(settings)["fields"]
        self.boxes = {}
        for key, label in FIELDS:
            box = discord.ui.TextInput(label=label.split(" ", 1)[1], style=discord.TextStyle.paragraph, required=False,
                                       max_length=FIELD_MAX, default=cur.get(key) or None)
            self.add_item(box)
            self.boxes[key] = box

    async def on_submit(self, interaction: discord.Interaction):
        first = not any(post(interaction.client.settings)["fields"].values())
        save_post(interaction.client.settings, {k: b.value for k, b in self.boxes.items()}, open_=True if first else None)
        await interaction.response.send_message("✏️ 募集の内容を保存しました。パネルに反映します。"
                                                + ("（はじめてなので「募集中」にしました）" if first else ""), ephemeral=True)
        await interaction.client.refresh_panels({"recruit"})


class ApplyModal(discord.ui.Modal, title="管理者募集に応募する"):
    intro = discord.ui.TextInput(label="自己紹介", style=discord.TextStyle.paragraph, max_length=1000)
    skill = discord.ui.TextInput(label="できること・経験", style=discord.TextStyle.paragraph, max_length=1000)
    when = discord.ui.TextInput(label="活動できる時間帯（例：平日20〜24時）", max_length=100)
    note = discord.ui.TextInput(label="ひとこと（任意）", style=discord.TextStyle.paragraph, required=False, max_length=500)

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        if not post(bot.settings)["open"]:
            return await interaction.response.send_message("🔒 現在は募集を締め切っています。", ephemeral=True)
        again = add_app(bot.settings, interaction.user.id, interaction.user.display_name,
                        {"intro": self.intro.value, "skill": self.skill.value, "time": self.when.value, "note": self.note.value})
        await interaction.response.send_message(
            ("📝 応募を更新しました。" if again else "📝 応募を受け付けました！") + "管理者が確認して、ご連絡します。", ephemeral=True)
        head = f"📝 **管理者募集に{'応募（更新）' if again else '応募'}がありました**：<@{interaction.user.id}>"
        detail = (f"\n自己紹介：{self.intro.value[:300]}\nできること：{self.skill.value[:300]}\n活動時間：{self.when.value[:100]}"
                  + (f"\nひとこと：{self.note.value[:200]}" if self.note.value else ""))
        for o in bot.cfg.owners:
            await bot.dm(int(o), head + detail)
        await bot.notify(head + "（管理者募集パネルの「📋 応募一覧」で見られます）")


class AnnounceConfirm(discord.ui.View):
    def __init__(self, channel):
        super().__init__(timeout=300)
        self.channel = channel

    @discord.ui.button(label="📣 @everyone で通知する", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        self.stop()
        try:
            await self.channel.send(announce_text(), allowed_mentions=discord.AllowedMentions(everyone=True))
        except discord.Forbidden:
            return await interaction.response.edit_message(
                content="⚠️ 通知できませんでした。このチャンネルで、ボットに「@everyone・@here・全てのロールにメンション」の権限を付けてください。",
                view=None)
        await interaction.response.edit_message(content="📣 全員に通知しました。", view=None)

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, _b):
        self.stop()
        await interaction.response.edit_message(content="やめました。", view=None)


class RecruitPanel(discord.ui.View):
    """募集パネル（置く用・常駐用で共通）。応募はだれでも、ほかは管理者だけ。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📝 応募する", style=discord.ButtonStyle.success, custom_id="recruit:apply", row=0)
    async def apply(self, interaction: discord.Interaction, _b):
        if not post(interaction.client.settings)["open"]:
            return await interaction.response.send_message("🔒 現在は募集を締め切っています。", ephemeral=True)
        await interaction.response.send_modal(ApplyModal())

    @discord.ui.button(label="✏️ 内容を編集", style=discord.ButtonStyle.secondary, custom_id="recruit:edit", row=1)
    async def edit(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_modal(EditModal(interaction.client.settings))

    @discord.ui.button(label="📣 全員に通知", style=discord.ButtonStyle.secondary, custom_id="recruit:announce", row=1)
    async def announce(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        if not any(post(interaction.client.settings)["fields"].values()):
            return await interaction.response.send_message("先に「✏️ 内容を編集」で募集の内容を書いてください。", ephemeral=True)
        await interaction.response.send_message("このチャンネルで **@everyone**（サーバーの全員）に通知します。よろしいですか？",
                                                view=AnnounceConfirm(interaction.channel), ephemeral=True)

    @discord.ui.button(label="📋 応募一覧", style=discord.ButtonStyle.secondary, custom_id="recruit:list", row=1)
    async def list_(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.send_message(apps_text(interaction.client.settings), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="🔒 締切／再開", style=discord.ButtonStyle.secondary, custom_id="recruit:toggle", row=1)
    async def toggle(self, interaction: discord.Interaction, _b):
        if not _owner(interaction):
            return await interaction.response.send_message(DENIED, ephemeral=True)
        now = not post(interaction.client.settings)["open"]
        set_open(interaction.client.settings, now)
        await interaction.response.send_message("🟢 募集を再開しました。" if now else "🔒 募集を締め切りました。", ephemeral=True)
        await interaction.client.refresh_panels({"recruit"})
